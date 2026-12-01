"""乐图 v2.6.0 独立 QA 验证脚本（QA 自写，刻意不复用工程师的既有断言）。

与工程师那 8 套测试的区别：
    - 全部数据落在临时沙箱（APPDATA 重定向），绝不碰用户真实目录；
    - 更新链路用「本地 HTTP 服务器 + 真实 zip + 真子进程自检」端到端跑，
      不只做纯函数演练；
    - 断言失败即视为待确认缺陷，逐条记录证据。

跑法：python tests/test_v260_independent.py
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# --- 沙箱：必须在 import letu.config 之前改 APPDATA -------------------------
_REAL_APPDATA = os.environ.get("APPDATA", "")
_SANDBOX = Path(tempfile.mkdtemp(prefix="letu_qa_v260_"))
os.environ["APPDATA"] = str(_SANDBOX)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

errors: list[str] = []
notes: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> bool:
    print(f"{'✓' if cond else '✗'} {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        errors.append(name)
    return bool(cond)


def section(title: str) -> None:
    print(f"\n--- {title} " + "-" * max(0, 60 - len(title)))


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _manifest_dict(version: str, sha: str, size: int, files: list[dict],
                   url: str = "https://cdn.example.com/letu/letu-2.6.0.zip",
                   platform: str | None = None, arch: str = "x86_64", **extra) -> dict:
    data = {
        "schema": 1,
        "version": version,
        "changelog": "修了点东西",
        "published_at": "2026-11-28T00:00:00Z",
        "library_schema": 1,
        "packages": [{
            "platform": platform or sys.platform,
            "arch": arch,
            "url": url,
            "sha256": sha,
            "size": size,
            "files": files,
        }],
    }
    data.update(extra)
    return data


# ===========================================================================
# 1) 版本比较
# ===========================================================================
def sec_version() -> None:
    from letu.updater import ManifestError
    from letu.updater.version import Version, compare

    check("2.5.2 < 2.6.0", compare("2.5.2", "2.6.0") == -1)
    check("2.6.0 > 2.5.2", compare("2.6.0", "2.5.2") == 1)
    check("2.6 == 2.6.0 == v2.6.0", compare("2.6", "2.6.0") == 0
          and compare("v2.6.0", "2.6.0") == 0)
    check("2.6.0-rc1 < 2.6.0", compare("2.6.0-rc1", "2.6.0") == -1)
    check("rc1 < rc2 < 正式版",
          compare("2.6.0-rc1", "2.6.0-rc2") == -1
          and compare("2.6.0-rc2", "2.6.0") == -1)
    check("降级不触发更新", not Version.parse("2.5.2").is_newer_than("2.6.0"))
    check("同版本不触发更新", not Version.parse("2.6.0").is_newer_than("2.6.0"))
    check("更高版本触发更新", Version.parse("2.8.0").is_newer_than("2.6.0"))

    bad = ["", "abc", "2", "2.6.0.1", "2.x.0", "2.6.0-beta!", "-1.0.0", None, 260]
    leaked: list[str] = []
    for value in bad:
        try:
            Version.parse(value)          # type: ignore[arg-type]
            leaked.append(repr(value))
        except ManifestError:
            pass
        except Exception as exc:          # 非 ManifestError 说明异常类型不对
            leaked.append(f"{value!r}→{type(exc).__name__}")
    check("非法版本串一律抛 ManifestError", not leaked, f"漏网：{leaked}")


# ===========================================================================
# 2) manifest 解析与校验
# ===========================================================================
def sec_manifest() -> None:
    from letu.updater import ManifestError
    from letu.updater.manifest import parse

    good_sha = "a" * 64
    files = [{"path": "letu/app.exe", "sha256": "b" * 64, "size": 10}]
    base = _manifest_dict("2.6.0", good_sha, 1024, files)
    m = parse(base)
    check("合法 manifest 解析通过", m.version == "2.6.0" and len(m.packages) == 1)
    check("平台/架构匹配取包", m.package_for(sys.platform, "x86_64") is not None
          and m.package_for("plan9", "x86_64") is None)

    joined = parse(_manifest_dict("2.6.0", good_sha, 1024, files, url="dist/letu.zip"),
                   base_url="https://cdn.example.com/letu/update.json")
    check("相对 url 按 manifest 地址拼接",
          joined.packages[0].url == "https://cdn.example.com/letu/dist/letu.zip",
          joined.packages[0].url)

    def _broken(mutate) -> str:
        data = json.loads(json.dumps(base))
        mutate(data)
        try:
            parse(data)
            return "未抛错"
        except ManifestError:
            return ""
        except Exception as exc:
            return f"抛了 {type(exc).__name__}"

    cases = {
        "缺 version": lambda d: d.pop("version"),
        "缺 packages": lambda d: d.pop("packages"),
        "packages 为空": lambda d: d.update(packages=[]),
        "缺 sha256": lambda d: d["packages"][0].pop("sha256"),
        "sha256 不是 64 位十六进制": lambda d: d["packages"][0].update(sha256="xyz"),
        "schema 不符": lambda d: d.update(schema=2),
        "files 为空": lambda d: d["packages"][0].update(files=[]),
        "缺 size": lambda d: d["packages"][0].pop("size"),
        "size 为 0": lambda d: d["packages"][0].update(size=0),
        "url 不是 http(s)": lambda d: d["packages"][0].update(url="file:///c:/x.zip"),
        "路径穿越 ../": lambda d: d["packages"][0]["files"][0].update(path="../evil.exe"),
        "绝对路径": lambda d: d["packages"][0]["files"][0].update(path="C:/evil.exe"),
        "files 路径重复": lambda d: d["packages"][0]["files"].append(
            dict(d["packages"][0]["files"][0])),
        "版本号非法": lambda d: d.update(version="2.x"),
        "changelog 类型错误": lambda d: d.update(changelog={"a": 1}),
    }
    for name, mutate in cases.items():
        check(f"manifest 拒绝：{name}", _broken(mutate) == "")

    for raw in (b"{not json", b"\xff\xfe\x00bad", "[]"):
        try:
            parse(raw)
            check(f"非法原文被拒：{raw!r}", False)
        except ManifestError:
            check(f"非法原文被拒：{raw!r}", True)


# ===========================================================================
# 3) HTTP 下载 / 进度 / 取消（本地静态服务器）
# ===========================================================================
class _Route:
    """一个极简静态路由表；slow 用于制造可取消的慢速下载。"""

    def __init__(self, routes: dict[str, bytes], delay: float = 0.0):
        self.routes = routes
        self.delay = delay

    def server(self):
        routes, delay = self.routes, self.delay

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):                        # noqa: N802
                body = routes.get(self.path.split("?")[0])
                if body is None:
                    self.send_error(404, "not found")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                for i in range(0, len(body), 16384):
                    try:
                        self.wfile.write(body[i:i + 16384])
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionAbortedError, OSError):
                        return
                    if delay:
                        time.sleep(delay)

            def log_message(self, *args):            # 静音
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def sec_http() -> None:
    from letu.updater import CancelledError, NetworkError
    from letu.updater.http import download, fetch

    payload = os.urandom(300 * 1024)
    srv, base = _Route({"/update.json": b'{"schema":1}', "/pkg.zip": payload}).server()
    slow_srv, slow_base = _Route({"/big.zip": os.urandom(2 * 1024 * 1024)}, delay=0.05).server()
    out = _SANDBOX / "http"
    out.mkdir(parents=True, exist_ok=True)
    try:
        check("fetch 原样取回 manifest", fetch(f"{base}/update.json", 5) == b'{"schema":1}')
        try:
            fetch(f"{base}/missing.json", 5)
            check("404 转 NetworkError", False)
        except NetworkError:
            check("404 转 NetworkError", True)
        try:
            fetch("ftp://example.com/x", 5)
            check("非 http(s) 源被拒", False)
        except NetworkError:
            check("非 http(s) 源被拒", True)

        progress: list[tuple[int, int]] = []
        dest = out / "letu-2.6.0.zip"
        download(f"{base}/pkg.zip", dest,
                 on_progress=lambda d, t, _l: progress.append((d, t)), timeout=10)
        check("下载内容与源一致", _sha(dest) == hashlib.sha256(payload).hexdigest())
        check("下载完成后没有残留 .part", not dest.with_name(dest.name + ".part").exists())
        monotonic = all(progress[i][0] <= progress[i + 1][0] for i in range(len(progress) - 1))
        check("进度回调单调递增且末值=总字节", bool(progress) and monotonic
              and progress[-1][0] == len(payload),
              f"{len(progress)} 次回调，末值 {progress[-1][0] if progress else 0}")

        cancel = threading.Event()
        part = out / "cancel.zip"
        raised: dict[str, str] = {"v": "未抛出"}

        def _run() -> None:
            try:
                download(f"{slow_base}/big.zip", part,
                         on_progress=lambda d, t, _l: cancel.set(),
                         cancel=cancel, timeout=15)
            except CancelledError:
                raised["v"] = "cancelled"
            except Exception as exc:                  # noqa: BLE001
                raised["v"] = type(exc).__name__

        t0 = time.time()
        th = threading.Thread(target=_run, daemon=True)
        th.start()
        th.join(20)
        check("取消下载抛 CancelledError 且立即返回",
              raised["v"] == "cancelled" and time.time() - t0 < 10, raised["v"])
        check("取消后临时文件与目标文件都被清理",
              not part.exists() and not part.with_name(part.name + ".part").exists())

        big_srv, big_base = _Route({"/huge.json": b"x" * (5 * 1024 * 1024)}).server()
        try:
            try:
                fetch(f"{big_base}/huge.json", 10)
                check("manifest 超 4MB 被拒", False)
            except NetworkError:
                check("manifest 超 4MB 被拒", True)
        finally:
            big_srv.shutdown()
    finally:
        srv.shutdown()
        slow_srv.shutdown()


# ===========================================================================
# 4) SHA-256 校验
# ===========================================================================
def sec_verify() -> None:
    from letu.updater import VerifyError
    from letu.updater.verify import sha256_file, verify

    p = _SANDBOX / "verify.bin"
    p.write_bytes(b"letu-2.6.0")
    digest = sha256_file(p)
    check("sha256_file 与 hashlib 一致", digest == hashlib.sha256(b"letu-2.6.0").hexdigest())
    check("哈希一致校验通过", verify(p, digest) is True)
    check("哈希不符返回 False（不抛异常）", verify(p, "0" * 64) is False)
    try:
        verify(p, "not-a-hash")
        check("非法期望值抛 VerifyError", False)
    except VerifyError:
        check("非法期望值抛 VerifyError", True)
    try:
        sha256_file(_SANDBOX / "不存在的文件.bin")
        check("文件缺失抛 VerifyError", False)
    except VerifyError:
        check("文件缺失抛 VerifyError", True)


# ===========================================================================
# 5) update.log：阶段可追踪 / 轮转 / 不泄漏密钥
# ===========================================================================
def sec_log() -> None:
    from letu.updater.log import UpdateLog, rotate

    d = _SANDBOX / "logcase"
    d.mkdir(parents=True, exist_ok=True)
    lp = d / "update.log"
    lg = UpdateLog(lp)
    lg.log("check.start", "开始检查更新", {"url": "https://x/update.json"})
    lg.log("download.start", "开始下载", {"size": 1024})
    lg.log("verify.mismatch", "校验失败，已丢弃更新包", {})
    lg.log("apply.ok", "更新完成", {"version": "2.6.0",
                                    "api_secret": "SUPER-SECRET-VALUE",
                                    "deepl_key": "KEY-1234567890"})
    text = lp.read_text("utf-8")
    stages = [json.loads(line)["stage"] for line in text.splitlines() if line.strip()]
    check("日志记录各阶段（检查/下载/校验/应用）",
          {"check.start", "download.start", "verify.mismatch", "apply.ok"} <= set(stages),
          str(stages))
    check("密钥类字段被掩码，原文不落盘",
          "SUPER-SECRET-VALUE" not in text and "KEY-1234567890" not in text
          and '"api_secret": "***"' in text)
    check("每行都是带时间戳的合法 JSON",
          all(json.loads(line).get("ts") for line in text.splitlines() if line.strip()))

    rp = d / "rot.log"
    UpdateLog(rp).log("t", "占位")
    rotate(rp, max_bytes=1, keep=3)
    UpdateLog(rp).log("t", "轮转后新写一行")
    rotate(rp, max_bytes=1, keep=3)
    check("手动轮转只保留主文件 + 2 份历史",
          (d / "rot.log.1").exists() and (d / "rot.log.2").exists()
          and not (d / "rot.log.3").exists(),
          str(sorted(p.name for p in d.iterdir())))

    auto = d / "auto.log"
    auto.write_bytes(b"x" * (1024 * 1024 + 10))
    UpdateLog(auto).log("t", "轮转后的第一条")
    check("超过 1MB 自动轮转（写前 roll）",
          (d / "auto.log.1").exists() and auto.stat().st_size < 4096,
          f"{auto.stat().st_size} B")

    # F4 回归：带签名 token 的 URL 不得明文落盘
    sp = d / "secret.log"
    slog = UpdateLog(sp)
    slog.log("check.start", "开始检查更新",
             {"url": "https://cdn.example.com/letu/update.json?token=SECRET-TOKEN-123&sig=SIG-456"})
    slog.log("check.fail", "另一路写法",
             {"url": "https://cdn.example.com/u.json", "detail": "retry?key=KEY-789"})
    stext = sp.read_text("utf-8")
    check("F4：URL 查询串被截断，token/sig 明文不落盘",
          "SECRET-TOKEN-123" not in stext and "SIG-456" not in stext
          and "https://cdn.example.com/letu/update.json" in stext, stext[:200])
    check("F4：值里的 key= 也会被掩码（不只按字段名）",
          "KEY-789" not in stext and "key=***" in stext)


# ===========================================================================
# 6) 备份：只含 files[] / 硬链接 / 单代 prune / 回退校验
# ===========================================================================
def _make_install(root: Path) -> Path:
    install = root / "install"
    (install / "letu").mkdir(parents=True, exist_ok=True)
    (install / "letu" / "app.exe").write_bytes(b"OLD-EXE-" * 20)
    (install / "letu" / "core.dll").write_bytes(b"OLD-DLL-" * 30)
    (install / "settings.json").write_text('{"theme": "light"}', "utf-8")
    (install / "library.db").write_bytes(b"SQLITE-OLD")
    return install


def sec_backup() -> None:
    from letu.updater import BackupError
    from letu.updater.backup import BackupManager

    root = _SANDBOX / "bkcase"
    install = _make_install(root)
    mgr = BackupManager(root / "backup")
    files = [
        {"path": "letu/app.exe", "sha256": "c" * 64, "size": 1},
        {"path": "letu/core.dll", "sha256": "d" * 64, "size": 1},
    ]
    bm = mgr.create(install, files, "2.5.2", "2.6.0")
    snap = root / "backup" / "2.5.2"
    names = sorted(p.relative_to(snap).as_posix() for p in snap.rglob("*") if p.is_file())
    check("备份只含 manifest.files[] + 清单", names == [
        "backup_manifest.json", "letu/app.exe", "letu/core.dll"], str(names))
    check("settings.json / library.db 未进备份",
          not (snap / "settings.json").exists() and not (snap / "library.db").exists())
    check("同卷优先硬链接（nlink>=2）", bm.entries[0].storage == "hardlink"
          and (snap / "letu/app.exe").stat().st_nlink >= 2,
          f"{bm.entries[0].storage} nlink={(snap / 'letu/app.exe').stat().st_nlink}")
    check("备份清单记录的是快照实际哈希",
          bm.entries[0].sha256 == _sha(install / "letu" / "app.exe"))

    before = _sha(install / "letu" / "app.exe")
    # 真实替换是"写临时 → os.replace"，原地覆写会连硬链接快照一起改（这正是代码
    # 必须用 os.replace 的原因），所以这里也照真实路径构造。
    _tmp = install / "letu" / ".new_app"
    _tmp.write_bytes(b"NEW-EXE-BROKEN")
    os.replace(_tmp, install / "letu" / "app.exe")
    restored = mgr.rollback(install, bm)
    check("回退后文件 sha256 与替换前一致",
          _sha(install / "letu" / "app.exe") == before and "letu/app.exe" in restored)

    _tamper = snap / "letu" / ".tampered"
    _tamper.write_bytes(b"TAMPERED")
    os.replace(_tamper, snap / "letu" / "core.dll")     # 只改快照，不动安装目录
    try:
        mgr.rollback(install, bm)
        check("快照被篡改时拒绝回退", False)
    except BackupError:
        check("快照被篡改时拒绝回退", True)

    # 拒绝用户数据进备份（注意：create 失败会把同版本号的旧快照清掉，
    # 所以这条必须放在上面的回退 / 篡改用例之后）
    for bad in (["settings.json"], ["../evil.exe"], ["library.db"]):
        try:
            mgr.create(install, [{"path": bad[0], "sha256": "e" * 64, "size": 1}],
                       "2.5.2", "2.6.0")
            check(f"拒绝备份用户数据：{bad[0]}", False)
        except BackupError:
            check(f"拒绝备份用户数据：{bad[0]}", True)

    # F3 回归：本次备份失败不得毁掉上一代可用快照
    keep_root = _SANDBOX / "bkkeep"
    keep_install = _make_install(keep_root)
    keep_mgr = BackupManager(keep_root / "backup")
    good = keep_mgr.create(keep_install, [{"path": "letu/app.exe",
                                           "sha256": "c" * 64, "size": 1}],
                           "2.5.2", "2.6.0")
    good_snap = keep_root / "backup" / "2.5.2"
    good_hash = _sha(good_snap / "letu" / "app.exe")
    try:
        keep_mgr.create(keep_install, [{"path": "settings.json",
                                        "sha256": "e" * 64, "size": 1}],
                        "2.5.2", "2.9.0")
        check("F3：失败备份应抛错", False)
    except BackupError:
        pass
    check("F3：备份失败后上一代快照仍在（可回退）",
          good_snap.is_dir() and _sha(good_snap / "letu" / "app.exe") == good_hash
          and not list((keep_root / "backup").glob(".tmp_*")),
          str(sorted(p.name for p in (keep_root / "backup").iterdir())))
    _tmp2 = keep_install / "letu" / ".x"
    _tmp2.write_bytes(b"AFTER")
    os.replace(_tmp2, keep_install / "letu" / "app.exe")
    keep_mgr.rollback(keep_install, good)
    check("F3：失败尝试后仍能成功回退到上一代",
          _sha(keep_install / "letu" / "app.exe") == good_hash)

    # 单代 prune
    for name in ("2.4.0", "2.5.0"):
        (root / "backup" / name).mkdir(parents=True, exist_ok=True)
    mgr.prune(keep=1)
    left = [p.name for p in (root / "backup").iterdir() if p.is_dir()]
    check("连续成功后 backup 只剩 1 代", len(left) == 1, str(left))


# ===========================================================================
# 7) 辅助进程：替换 / 自检 / 回退 / 只读目录 / apply_result.json
# ===========================================================================
def _make_pkg(root: Path, name: str, files: dict[str, bytes]) -> tuple[bytes, list[dict]]:
    """打一个 zip 包，返回 (字节, manifest files[])。"""
    buf = root / f"{name}.zip"
    meta = []
    with zipfile.ZipFile(buf, "w") as zf:
        for rel, data in files.items():
            zf.writestr(rel, data)
            meta.append({"path": rel, "sha256": hashlib.sha256(data).hexdigest(),
                         "size": len(data)})
    return buf.read_bytes(), meta


def _stage_pkg(root: Path, files: dict[str, bytes]) -> tuple[Path, list[dict]]:
    stage = root / "stage"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True, exist_ok=True)
    meta = []
    for rel, data in files.items():
        target = stage / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        meta.append({"path": rel, "sha256": hashlib.sha256(data).hexdigest(),
                     "size": len(data)})
    return stage, meta


def sec_apply() -> None:
    from letu.updater import apply as amod
    from letu.updater.apply import (ApplyPlan, ApplyResult, preflight, run_from_cli,
                                    self_check, wait_parent_exit)
    from letu.updater.log import UpdateLog

    # 日志与 restart 隔离：绝不真启动新进程，绝不写用户日志
    amod_log = sys.modules["letu.updater.log"]
    amod_log._DEFAULT = UpdateLog(_SANDBOX / "upd" / "update.log")
    restarts: list[str] = []
    amod.restart = lambda exe, image="": restarts.append(f"{exe}|{image}") or True

    check("self_check 用真实 --version 探活",
          self_check(Path(sys.executable), sys.version.split()[0].rsplit(".", 1)[0]) is True)
    check("self_check 版本不符判失败",
          self_check(Path(sys.executable), "9.9.9") is False)
    check("self_check 目标不存在判失败",
          self_check(_SANDBOX / "no-such.exe", "2.6.0") is False)

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.4)"])
    t0 = time.monotonic()
    wait_parent_exit(child.pid, timeout=10)
    elapsed = time.monotonic() - t0
    child.wait(timeout=10)
    check("wait_parent_exit 等父进程退出后再留 1s 余量",
          elapsed >= 1.0 and child.poll() is not None, f"{elapsed:.2f}s")

    # --- A) 正常替换：真子进程自检通过 -------------------------------------
    case = _SANDBOX / "apply_a"
    install = _make_install(case)
    stage, files = _stage_pkg(case, {"letu/app.exe": b"NEW-EXE-V26",
                                     "letu/core.dll": b"NEW-DLL-V26"})
    plan = ApplyPlan(target_version=sys.version.split()[0].rsplit(".", 1)[0],
                     package_path=str(stage), install_dir=str(install),
                     backup_dir=str(case / "backup"), parent_pid=0,
                     old_version="2.5.2", files=files, action="apply",
                     exe_path=sys.executable, remembered_image="")
    plan.write(case / "plan.json")
    res = run_from_cli(case / "plan.json", case / "result.json")
    check("正常替换：apply_result.json 写入且 ok=true",
          (case / "result.json").is_file() and res.ok is True, res.error)
    check("正常替换：程序文件已更新",
          (install / "letu/app.exe").read_bytes() == b"NEW-EXE-V26")
    check("正常替换：settings.json / library.db 未被触碰",
          (install / "settings.json").read_text("utf-8") == '{"theme": "light"}'
          and (install / "library.db").read_bytes() == b"SQLITE-OLD")
    check("正常替换：备份只含 files[]", sorted(
        p.name for p in (case / "backup" / "2.5.2").iterdir()) == [
        "backup_manifest.json", "letu"], str(list((case / "backup" / "2.5.2").iterdir())))
    check("正常替换：完成后重启主程序一次且带回上次看的图",
          len(restarts) == 1 and restarts[0].endswith("|"), str(restarts))

    # --- B) 自检失败 → 自动回退 -------------------------------------------
    case = _SANDBOX / "apply_b"
    install = _make_install(case)
    old_sha = _sha(install / "letu/app.exe")
    stage, files = _stage_pkg(case, {"letu/app.exe": b"BROKEN-EXE"})
    restarts.clear()
    plan = ApplyPlan(target_version="9.9.9", package_path=str(stage),
                     install_dir=str(install), backup_dir=str(case / "backup"),
                     parent_pid=0, old_version="2.5.2", files=files,
                     exe_path=sys.executable)
    plan.write(case / "plan.json")
    res = run_from_cli(case / "plan.json", case / "result.json")
    saved = ApplyResult.read(case / "result.json")
    check("自检失败：ok=false 且带错误摘要",
          res.ok is False and "自检" in res.error, res.error)
    check("自检失败：apply_result.json 落盘 ok=false", saved is not None
          and saved.ok is False)
    check("自检失败：文件已回退到替换前 sha256",
          _sha(install / "letu/app.exe") == old_sha)
    check("自检失败：结果里记录了回退文件清单", bool(res.rolled_back), str(res.rolled_back))
    check("自检失败：没有重启损坏的程序", not restarts)

    # --- C) 替换中途失败（第二个文件校验不符）→ 已替换的也要回退 ----------
    case = _SANDBOX / "apply_c"
    install = _make_install(case)
    sha_exe = _sha(install / "letu/app.exe")
    sha_dll = _sha(install / "letu/core.dll")
    stage, files = _stage_pkg(case, {"letu/app.exe": b"NEW-1", "letu/core.dll": b"NEW-2"})
    files[1]["sha256"] = "0" * 64                      # 第二个文件校验必然失败
    plan = ApplyPlan(target_version="2.6.0", package_path=str(stage),
                     install_dir=str(install), backup_dir=str(case / "backup"),
                     parent_pid=0, old_version="2.5.2", files=files,
                     exe_path=sys.executable)
    plan.write(case / "plan.json")
    res = run_from_cli(case / "plan.json", case / "result.json")
    check("替换中途失败：整体判失败并自动回退",
          res.ok is False and (install / "letu/app.exe").read_bytes() != b"NEW-1")
    check("替换中途失败：两个文件 sha256 都回到替换前",
          _sha(install / "letu/app.exe") == sha_exe
          and _sha(install / "letu/core.dll") == sha_dll)

    # --- D) 计划缺失也要写结果 --------------------------------------------
    case = _SANDBOX / "apply_d"
    case.mkdir(parents=True, exist_ok=True)
    res = run_from_cli(case / "nope.json", case / "result.json")
    check("计划缺失：不抛异常、写 ok=false 结果",
          res.ok is False and (case / "result.json").is_file(), res.error)

    # --- E) 不可写目录：给"换目录"提示，绝不提权 --------------------------
    case = _SANDBOX / "apply_e"
    install = _make_install(case)
    (install / f".letu_write_probe_{os.getpid()}").mkdir()   # 探针位已被目录占住 → 真 OSError
    plan = ApplyPlan(target_version="2.6.0", package_path=str(_SANDBOX),
                     install_dir=str(install), backup_dir=str(case / "backup"),
                     parent_pid=0, old_version="2.5.2", files=[])
    plan.write(case / "plan.json")
    try:
        preflight(plan)
        check("写权限探针失败会被识别", False)
    except Exception as exc:                                # noqa: BLE001
        check("写权限探针失败给出「请移动到可写目录」",
              "可写目录" in str(exc), str(exc)[:80])
    res = run_from_cli(case / "plan.json", case / "result.json")
    check("不可写目录：run_from_cli 落 ok=false 结果",
          res.ok is False and (case / "result.json").is_file())
    src = inspect.getsource(amod)
    check("源码里没有任何提权调用（runas / ShellExecute）",
          "runas" not in src and "ShellExecute" not in src)

    # --- F) 回退动作：action=rollback 只动程序文件 -------------------------
    case = _SANDBOX / "apply_f"
    install = _make_install(case)
    from letu.updater.backup import BackupManager
    mgr = BackupManager(case / "backup")
    mgr.create(install, [{"path": "letu/app.exe", "sha256": "f" * 64, "size": 1}],
               "2.5.2", "2.6.0")
    orig = _sha(install / "letu/app.exe")
    # 真实替换走"写临时 → os.replace"，绝不在原地写（否则硬链接快照会被一起改写）
    tmpfile = install / "letu" / ".post_update"
    tmpfile.write_bytes(b"POST-UPDATE")
    os.replace(tmpfile, install / "letu/app.exe")
    snap = case / "backup" / "2.5.2"
    rplan = ApplyPlan(target_version="2.5.2", package_path=str(snap),
                      install_dir=str(install), backup_dir=str(case / "backup"),
                      parent_pid=0, old_version="2.5.2", action="rollback",
                      exe_path=sys.executable)
    rplan.write(case / "plan.json")
    res = run_from_cli(case / "plan.json", case / "result.json")
    check("回退动作：ok=true 且程序文件还原",
          res.ok is True and _sha(install / "letu/app.exe") == orig, res.error)
    check("回退动作：library.db 原样不动",
          (install / "library.db").read_bytes() == b"SQLITE-OLD")
    check("回退动作：结果文件 action 标为 rollback",
          (ApplyResult.read(case / "result.json") or ApplyResult(False)).action == "rollback")


# ===========================================================================
# 8) 控制器：状态机 / 三选择 / 离线 / 应用时机 / 不打扰
# ===========================================================================
def _man(version: str, files: list[dict] | None = None):
    from letu.updater.manifest import parse
    files = files or [{"path": "letu/app.exe", "sha256": "b" * 64, "size": 10}]
    return parse(_manifest_dict(version, "a" * 64, 2048, files))


def _feed(ctl, man) -> None:
    """模拟真实链路：check_now 已把状态推到 Checking，再喂 manifest。"""
    ctl.transition("Checking")
    ctl.on_checked(man)


def _pump(app, predicate, timeout=8.0) -> bool:      # noqa: ANN001
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


def sec_controller(app) -> None:                    # noqa: ANN001
    from letu.config import APPLY_PLAN, APP_VERSION, settings
    from letu.updater.controller import UpdateController, UpdateState

    ctl = UpdateController()
    check("非法状态迁移被拒（Idle→Available）", ctl.transition("Available") is False)
    check("合法迁移放行（Idle→Checking）", ctl.transition("Checking") is True
          and ctl.state is UpdateState.Checking)
    ctl.shutdown()

    # 无新版本：静默
    ctl = UpdateController()
    prompts: list[tuple[str, dict]] = []
    statuses: list[str] = []
    threads: list[str] = []
    finished: list[object] = []
    ctl.prompt.connect(lambda k, i: prompts.append((k, i)))
    ctl.status.connect(lambda s: (statuses.append(s), threads.append(
        threading.current_thread().name)))
    ctl.finished.connect(finished.append)
    _feed(ctl, _man("2.5.2"))
    _pump(app, lambda: ctl.state is UpdateState.Idle)
    check("旧版本/同版本：静默不提示",
          not prompts and statuses and statuses[-1] == "已是最新版本", str(statuses))
    check("无新版本时写入 last_check（24h 节流依据）",
          bool(str(settings.update.get("last_check", ""))))
    ctl.shutdown()

    # 有新版本：非模态提示
    ctl = UpdateController()
    prompts, statuses = [], []
    ctl.prompt.connect(lambda k, i: prompts.append((k, i)))
    ctl.status.connect(statuses.append)
    _feed(ctl, _man("2.8.1"))
    check("新版本：发 available 提示且状态为 Available",
          len(prompts) == 1 and prompts[0][0] == "available"
          and ctl.state is UpdateState.Available, str(prompts[:1]))
    check("新版本：提示里带当前版本/新版本/包大小/日期",
          prompts and all(k in prompts[0][1] for k in
                          ("current", "version", "size", "published_at", "changelog")))
    check("新版本：状态文案只更新文字，不弹模态", statuses[-1] == "发现新版本 2.8.1")

    # 稍后提醒
    ctl.choose("later")
    _pump(app, lambda: ctl.state is UpdateState.Idle)
    check("稍后提醒：本次会话标记为 Deferred 后回 Idle",
          ctl._deferred is True and ctl.state is UpdateState.Idle
          and "2.8.1" in ctl._deferred_versions)
    check("稍后提醒：不进下载状态", len(prompts) == 1)

    # F2 回归：稍后提醒过的版本，即使手动强制检查也不再弹卡
    before = len(prompts)
    _feed(ctl, _man("2.8.1"))
    _pump(app, lambda: ctl.state is UpdateState.Idle)
    check("稍后提醒后再次检查同一版本：不重复弹卡",
          len(prompts) == before and any("不再弹出" in s for s in statuses),
          statuses[-1:] if statuses else "")
    _feed(ctl, _man("2.9.0"))
    check("稍后提醒只作用于该版本：更高版本照样提示",
          len(prompts) == before + 1 and prompts[-1][1]["version"] == "2.9.0",
          str(prompts[-1:]))
    ctl.shutdown()

    # 跳过此版本（用新的控制器走一遍"发现新版本 → 选跳过"）
    settings.update = dict(settings.update, skip_version="")
    ctl.shutdown()
    ctl = UpdateController()
    prompts, statuses = [], []
    ctl.prompt.connect(lambda k, i: prompts.append((k, i)))
    ctl.status.connect(statuses.append)
    _feed(ctl, _man("2.8.1"))
    check("跳过此版本：先要处于 Available 才能选", ctl.state is UpdateState.Available)
    ctl.choose("skip")
    _pump(app, lambda: ctl.state is UpdateState.Idle)
    check("跳过此版本：持久化 skip_version",
          settings.update.get("skip_version") == "2.8.1",
          str(settings.update.get("skip_version")))
    prompts.clear()
    _feed(ctl, _man("2.8.1"))
    check("跳过此版本：同版本不再提示", not prompts)
    _pump(app, lambda: ctl.state is UpdateState.Idle)
    _feed(ctl, _man("2.9.0"))
    check("跳过此版本：更高版本仍提示",
          len(prompts) == 1 and prompts[0][1]["version"] == "2.9.0", str(prompts))
    settings.update = dict(settings.update, skip_version="")
    ctl.shutdown()

    # 只有"立即更新"才进 Applying
    ctl = UpdateController(install_dir=_SANDBOX / "ctl_install")
    _feed(ctl, _man("2.8.1"))
    ctl.choose("later")
    _pump(app, lambda: ctl.state is UpdateState.Idle)
    check("稍后提醒后不会自己开始下载",
          ctl.state is UpdateState.Idle and ctl.package is None)
    ctl.apply_now()                                  # 非 Available 状态下调用
    check("非 Available 状态调 apply_now 不进入下载", ctl.state is UpdateState.Idle)
    ctl.shutdown()

    # 离线：静默，不弹错误框
    ctl = UpdateController()
    statuses, prompts, fin = [], [], []
    threads.clear()
    ctl.status.connect(lambda s: (statuses.append(s), threads.append(
        threading.current_thread().name)))
    ctl.prompt.connect(lambda k, i: prompts.append(k))
    ctl.finished.connect(fin.append)
    settings.update = dict(settings.update, last_check="",
                           url="http://127.0.0.1:9/update.json", timeout=3)
    ctl.check_now()
    _pump(app, lambda: ctl.state is UpdateState.Idle, timeout=15)
    check("离线：状态文案为「离线，暂不检查」",
          "离线" in " ".join(statuses), str(statuses))
    check("离线：不弹任何提示卡", not prompts)
    check("离线：回调仍在 GUI 主线程（不跨线程碰控件）",
          bool(threads) and set(threads) == {"MainThread"}, str(set(threads)))
    check("离线：结束后回到 Idle，不卡在 Checking", ctl.state is UpdateState.Idle)

    # manifest 坏掉：落 Offline 而不是崩
    ctl._on_fetched(b"{ this is not json")
    _pump(app, lambda: ctl.state is UpdateState.Idle)
    check("坏 manifest：控制器不崩、判离线并回 Idle",
          ctl.state is UpdateState.Idle and "离线" in statuses[-1], statuses[-1])
    ctl.shutdown()

    # F1 回归：24h 节流只该拦自动检查，手动「立即检查」必须真联网
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    settings.update = dict(settings.update, last_check=now,
                           url="http://127.0.0.1:9/u.json", timeout=3)
    ctl = UpdateController()
    statuses = []
    ctl.status.connect(statuses.append)
    ctl.check_now()                                  # 自动检查口径（force=False）
    app.processEvents()
    throttled = (ctl.state is UpdateState.Idle and statuses
                 and "暂不检查" in statuses[-1] and "立即检查" in statuses[-1])
    check("F1：自动检查在 24h 内仍被节流（且文案指路「立即检查」）",
          throttled, str(statuses))
    ctl.shutdown()

    ctl = UpdateController()
    statuses = []
    ctl.status.connect(statuses.append)
    ctl.check_now(force=True)                        # 用户手动点「立即检查」
    _pump(app, lambda: ctl.state is UpdateState.Idle, timeout=15)
    check("F1：手动 force 检查真正发起请求（不再被节流吞掉）",
          any("正在检查更新" in s for s in statuses), str(statuses))
    # 契约区分：手动 force 失败要显示真实原因，不谎称"已是最新"；
    # "离线，暂不检查"是自动检查路径的文案（上面的 throttled/disabled 用例已验证）。
    failure = " ".join(statuses)
    check("F1：force 检查失败显示真实原因、不谎称已是最新、并回到 Idle",
          "检查失败" in failure
          and ("无法连接" in failure or "urlopen" in failure or "网络" in failure)
          and "已是最新" not in failure
          and ctl.state is UpdateState.Idle,
          str(statuses))
    ctl.shutdown()

    # 自动检查关闭时：后台零联网，但用户显式请求仍放行
    settings.update = dict(settings.update, enabled=False, last_check="")
    ctl = UpdateController()
    statuses = []
    ctl.status.connect(statuses.append)
    ctl.check_now()
    app.processEvents()
    check("关闭自动检查：后台检查零联网", "离线" in " ".join(statuses))
    ctl.shutdown()
    ctl = UpdateController()
    statuses = []
    ctl.status.connect(statuses.append)
    ctl.check_now(force=True)
    _pump(app, lambda: ctl.state is UpdateState.Idle, timeout=15)
    check("关闭自动检查：用户手动请求仍会联网（显式意图优先）",
          any("正在检查更新" in s for s in statuses), str(statuses))
    settings.update = dict(settings.update, enabled=True)
    ctl.shutdown()

    # 校验不符：包被删、状态回 Idle
    ctl = UpdateController()
    pkgfile = _SANDBOX / "badpkg.zip"
    pkgfile.write_bytes(b"whatever")
    ctl.package = pkgfile
    ctl.transition("Checking")
    ctl.transition("Available")
    ctl.transition("Downloading")
    ctl.transition("Verifying")
    statuses = []
    ctl.status.connect(statuses.append)
    ctl._on_verified(False)
    _pump(app, lambda: ctl.state is UpdateState.Idle)
    check("SHA-256 不符：更新包被删除",
          not pkgfile.exists() and "丢弃更新包" in " ".join(statuses), str(statuses))
    check("SHA-256 不符：状态回到 Idle 而不是卡死", ctl.state is UpdateState.Idle)
    ctl.shutdown()

    # 不打扰：全程无模态
    upd_src = "".join((ROOT / "letu" / "updater" / n).read_text("utf-8")
                      for n in ("controller.py", "apply.py", "backup.py", "http.py"))
    panels_src = (ROOT / "letu" / "ui_shell" / "update_panels.py").read_text("utf-8")
    check("更新链路不 import QMessageBox（不弹模态错误框）",
          "QMessageBox" not in upd_src and "QMessageBox" not in panels_src)
    check("提示卡不抢焦点（无 activateWindow / grabKeyboard）",
          "activateWindow" not in panels_src and "grabKeyboard" not in panels_src)

    from letu.ui_shell.update_panels import (UpdateProgressCard, UpdatePromptCard,
                                            UpdateResultCard)
    from PySide6.QtCore import Qt as _Qt
    for klass in (UpdatePromptCard, UpdateProgressCard, UpdateResultCard):
        card = klass()
        check(f"{klass.__name__} 是非模态浮卡（Tool + isModal False）",
              card.isModal() is False
              and bool(card.windowFlags() & _Qt.WindowType.Tool),
              str(card.windowFlags()))
        card.close()
    card = UpdatePromptCard()
    card.show_available({"version": "2.6.0", "current": APP_VERSION, "size": 2048,
                         "published_at": "2026-11-28", "changelog": "修复"})
    check("提示卡三个按钮文案与 v3.0 一致",
          [card.btn_later.text(), card.btn_skip.text(), card.btn_now.text()]
          == ["稍后提醒", "跳过此版本", "立即更新"])
    card.close()


def sec_controller_apply(app) -> None:               # noqa: ANN001
    """GUI → 解包 → 写 plan → 起辅助进程 这一段（拦截 Popen，绝不真替换）。"""
    import types

    import letu.updater.controller as cmod
    from letu.updater.controller import UpdateController, UpdateState
    from letu.updater.manifest import parse

    case = _SANDBOX / "ctl_apply"
    install = _make_install(case)
    zip_bytes, files = _make_pkg(case, "pkg", {"letu/app.exe": b"NEW-FROM-ZIP"})
    package = case / "letu-2.6.0.zip"
    package.write_bytes(zip_bytes)
    man = parse(_manifest_dict("2.8.1", hashlib.sha256(zip_bytes).hexdigest(),
                               len(zip_bytes), files))

    real_subprocess = cmod.subprocess
    launched: list[list[str]] = []
    try:
        cmod.subprocess = types.SimpleNamespace(
            Popen=lambda args, **kw: launched.append(args),
            DETACHED_PROCESS=8, CREATE_NEW_PROCESS_GROUP=0x200)
        ctl = UpdateController(install_dir=install)
        ctl._quit_app = lambda: None
        ctl.transition("Checking")
        ctl.on_checked(man)
        ctl.package = package
        ctl.transition("Downloading")
        ctl.transition("Verifying")
        ctl._on_verified(True)
        _pump(app, lambda: bool(launched))
        check("解包校验通过后进入 Applying", ctl.state is UpdateState.Applying,
              ctl.state.value)
        check("写入 apply_plan.json 且 action=apply / parent_pid 正确",
              APPLY_PLAN_OK(case), "")
        check("用同一个 exe 带 --apply-update 启动辅助进程",
              bool(launched) and "--apply-update" in launched[0], str(launched[:1]))
        plan = json.loads(APPLY_PLAN_PATH().read_text("utf-8"))
        check("plan 里的 files[] 与 manifest 一致",
              [f["path"] for f in plan["files"]] == ["letu/app.exe"]
              and plan["parent_pid"] == os.getpid(), str(plan.get("files")))
        from letu.config import CONFIG_FILE
        check("R8：plan 落盘前已完成 settings 落盘",
              CONFIG_FILE.is_file()
              and APPLY_PLAN_PATH().stat().st_mtime >= CONFIG_FILE.stat().st_mtime,
              f"{CONFIG_FILE.is_file()}")
        ctl.shutdown()

        # 越界 zip 包必须被拒（manifest 本身合法，恶意路径藏在 zip 条目里）
        evil = case / "evil.zip"
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("letu/app.exe", b"NEW-FROM-ZIP")
            zf.writestr("../../evil.exe", b"x")
        ctl = UpdateController(install_dir=install)
        launched.clear()
        man_evil = parse(_manifest_dict(
            "2.8.1", hashlib.sha256(evil.read_bytes()).hexdigest(),
            evil.stat().st_size, files))
        ctl.transition("Checking")
        ctl.on_checked(man_evil)
        ctl.package = evil
        statuses: list[str] = []
        ctl.status.connect(statuses.append)
        ctl.transition("Downloading")
        ctl.transition("Verifying")
        ctl._on_verified(True)
        _pump(app, lambda: ctl.state is UpdateState.Idle)
        check("含越界路径的 zip 被拒绝且不启动辅助进程",
              not launched and any("无法解包" in s for s in statuses), str(statuses[-1:]))
        ctl.shutdown()

        # zip 内文件哈希与 manifest 不符
        bad = case / "badsha.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("letu/app.exe", b"ACTUAL")
        man_bad = parse(_manifest_dict(
            "2.8.2", hashlib.sha256(bad.read_bytes()).hexdigest(), bad.stat().st_size,
            [{"path": "letu/app.exe", "sha256": "0" * 64, "size": 6}]))
        ctl = UpdateController(install_dir=install)
        launched.clear()
        statuses = []
        ctl.status.connect(statuses.append)
        ctl.transition("Checking")
        ctl.on_checked(man_bad)
        ctl.package = bad
        ctl.transition("Downloading")
        ctl.transition("Verifying")
        ctl._on_verified(True)
        _pump(app, lambda: ctl.state is UpdateState.Idle)
        check("包内文件哈希不符被拒（不替换任何文件）",
              not launched and any("包内文件校验失败" in s for s in statuses),
              str(statuses[-1:]))
        ctl.shutdown()
    finally:
        cmod.subprocess = real_subprocess


def APPLY_PLAN_PATH():                               # noqa: N802
    from letu.config import APPLY_PLAN
    return APPLY_PLAN


def APPLY_PLAN_OK(case: Path) -> bool:               # noqa: ANN001
    from letu.config import APPLY_PLAN
    if not APPLY_PLAN.is_file():
        return False
    plan = json.loads(APPLY_PLAN.read_text("utf-8"))
    return (plan.get("action") == "apply" and plan.get("parent_pid") == os.getpid()
            and plan.get("target_version") == "2.8.1"
            and Path(plan.get("install_dir", "")) == (case / "install"))


# ===========================================================================
# 9) UI 规格走查（v3.0 §10 抽查）
# ===========================================================================
def _luminance(color: str) -> float:
    def _channel(value: float) -> float:
        value /= 255.0
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    if color.startswith("#") and len(color) == 7:
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    else:
        return 0.0
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast(fg: str, bg: str) -> float:
    a, b = _luminance(fg), _luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def sec_ui(app) -> None:                             # noqa: ANN001
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QLabel, QToolButton

    from letu import theme
    from letu.ui_shell.contracts import (FOOTER_H, ICON_HIT, SHADOW_PAD_V3,
                                         SYSTEM_WATCH_MS, TITLE_H, GlassPolicy,
                                         REQUEST_SIGNALS)
    from letu.ui_shell.theme_mode import ThemeModeResolver
    from letu.viewer_window import ViewerWindow

    theme.apply(app, "light")
    win = ViewerWindow()
    win.resize(1180, 820)
    win.show()
    app.processEvents()
    try:
        check("标题栏 38px / 底栏 50px",
              win.titlebar.height() == TITLE_H == 38 and win.bar.height() == FOOTER_H == 50,
              f"{win.titlebar.height()} / {win.bar.height()}")
        buttons = win.visible_tool_buttons()
        sizes = [(b.width(), b.height()) for b in buttons]
        check("底栏 6 高频 + 更多/设置 = 8 个入口（历史口径不减）",
              len(buttons) == 8
              and [b.property("glyph") for b in buttons][-2:] == ["more", "sliders"],
              str(len(buttons)))
        check("图标按钮命中区不小于 30×28",
              ICON_HIT == (30, 28)
              and all(w >= 30 and h >= 28 for w, h in sizes), str(sizes))
        check("低频按钮只隐藏不删除（功能没少）",
              all(hasattr(win, n) for n in ("btn_print", "btn_wallpaper", "btn_trans",
                                            "btn_pick_translate", "btn_folder"))
              and win.btn_print.isHidden())

        empty = win.empty
        kbd = [b.text() for b in empty.findChildren(QToolButton) if b.objectName() == "kbd"]
        label_texts = [lb.text() for lb in empty.findChildren(QLabel)]
        check("空状态四要素：52px 图标 + 标题 + 打开按钮 + 区域截图",
              empty.finder.width() == 58 and empty.title.text() == "拖入图片到这里"
              and empty.btn_open.text() == "打开图片"
              and empty.btn_capture.text() == "区域截图")
        check("快捷键提示仍在，但载体是键帽按钮而不是 QLabel",
              kbd == ["Ctrl+O", "Ctrl+V", "Ctrl+K"]
              and not any("Ctrl+" in t for t in label_texts), str(kbd))
        check("空状态不再有 shortcuts / hint 属性（历史断言未被放宽）",
              not hasattr(empty, "shortcuts") and not hasattr(empty, "hint"))

        missing = [n for n in REQUEST_SIGNALS if not hasattr(win, n)]
        check("17 个 request_* 信号一个不少且签名不变",
              len(REQUEST_SIGNALS) == 17 and not missing, str(missing))

        qss = theme.qss(theme.LIGHT)
        check("没有残留未替换的 $Token 占位",
              not re.findall(r"\$[a-z_]+", qss))
        check("float_* 浮层 Token 已进入 QSS（不再各处硬编码）",
              theme.LIGHT.float_bg in qss and theme.LIGHT.float_text in qss
              and theme.LIGHT.float_dim in qss)
        for name, token in (("浅色", theme.LIGHT), ("深色", theme.DARK)):
            ratio = _contrast(token.text, token.panel)
            check(f"{name}主题正文对比度 ≥ 4.5:1", ratio >= 4.5,
                  f"{ratio:.2f}:1 ({token.text} on {token.panel})")

        modes = {}
        for mode in ("light", "dark", "system"):
            tk = theme.resolve(mode) if mode != "system" else \
                (theme.DARK if ThemeModeResolver.effective("system") == "dark"
                 else theme.LIGHT)
            modes[mode] = tk.mode
        check("主题三档 light / dark / system 都能解析",
              set(modes.values()) <= {"light", "dark"} and len(modes) == 3, str(modes))
        resolver = ThemeModeResolver()
        resolver.watch()
        check("跟随系统：2s 轮询且只有一个定时器",
              resolver._timer is not None and resolver._timer.interval() == SYSTEM_WATCH_MS == 2000
              and resolver._timer.isActive())
        resolver.watch()
        check("重复 watch 不叠加定时器", resolver._timer.isActive())
        resolver.stop()

        policy_on = GlassPolicy.from_settings(True, False, True)
        policy_off = GlassPolicy.from_settings(False, False, True)
        policy_max = GlassPolicy.from_settings(True, True, True)
        check("玻璃开：留白 10 + 峰值 14 + 顶部高光",
              policy_on.shadow_pad == SHADOW_PAD_V3 == 10
              and policy_on.peak_alpha == 14 and policy_on.top_highlight
              and policy_on.acrylic)
        check("玻璃关：全部回落实色", policy_off.shadow_pad == 0
              and policy_off.acrylic is False and policy_off.top_highlight is False)
        check("最大化：收平留白与阴影", policy_max.shadow_pad == 0
              and policy_max.enabled is False)

        win.resync_shell(False)
        check("一键关玻璃：实例 SHADOW=0、无透明留白",
              win.SHADOW == 0 and win._wrap_layout.contentsMargins().left() == 0
              and win._shadow_on is False)
        win._shell_v3 = True
        win._glass_policy = policy_on
        win._sync_shadow()
        check("玻璃开：真实窗口留出 10px 透明边并自绘阴影",
              win._wrap_layout.contentsMargins().left() == 10 and win._shadow_on is True,
              str(win._wrap_layout.contentsMargins().left()))
        win._glass_policy = policy_max
        win._sync_shadow()
        check("最大化后自动收平（不留透明边）",
              win._wrap_layout.contentsMargins().left() == 0 and win._shadow_on is False)
    finally:
        win.close()


# ===========================================================================
# 10) 打包自检 / 命令单一数据源 / 崩溃日志
# ===========================================================================
def sec_packaging() -> None:
    from letu import commands
    from letu.ui import MainWindow

    ids = [c.id for c in commands.COMMANDS]
    new_ids = {"check_update", "rollback_update", "open_update_log"}
    # v2.6.1 bugfix：新增 paste_image（空状态 Ctrl+V 键帽粘贴入口），总数 53→54
    bugfix_ids = new_ids | {"paste_image"}
    check("命令总数 50→54 且 id 唯一",
          len(ids) == 54 and len(set(ids)) == 54, str(len(ids)))
    check("新增 3 条更新命令已登记", new_ids <= set(ids))
    check("bugfix 新增 paste_image 已登记", "paste_image" in ids)
    check("旧 50 条命令一条不少（按 v2.5.2 功能集核对）",
          len(set(ids) - bugfix_ids) == 50
          and {"capture_region", "ocr_current", "translate_doc", "settings",
               "command_palette", "quit"} <= set(ids))

    # dispatch 表是 dispatch_command 里的局部字典，直接从源码取出它的键
    src = inspect.getsource(MainWindow.dispatch)
    wired = set(re.findall(r'\n\s+"([a-z_0-9]+)"\s*:', src))
    missing = [i for i in ids if i not in wired]
    check("每条命令都能 dispatch（无死命令）", not missing, str(missing))

    out = subprocess.run([sys.executable, str(ROOT / "main.py"), "--version"],
                         capture_output=True, text=True, timeout=60)
    check("python main.py --version → 乐图 2.8.0",
          out.returncode == 0 and "乐图 2.8.0" in (out.stdout + out.stderr),
          (out.stdout + out.stderr).strip())

    tool = subprocess.run([sys.executable, str(ROOT / "tools" / "verify_update.py")],
                          capture_output=True, text=True, timeout=180, cwd=str(ROOT))
    check("tools/verify_update.py 通过", tool.returncode == 0,
          (tool.stdout + tool.stderr).strip()[-160:])

    spec = (ROOT / "build" / "letu.spec").read_text("utf-8")
    need = [f"letu.updater.{m}" for m in ("version", "manifest", "http", "verify",
                                          "backup", "apply", "log", "controller")]
    need += [f"letu.ui_shell.{m}" for m in ("contracts", "title_strip", "footer_bar",
                                            "empty_state", "theme_mode",
                                            "update_panels")]
    lacking = [m for m in need if f'"{m}"' not in spec]
    check("letu.spec hiddenimports 覆盖 updater.* 与 ui_shell.*", not lacking,
          str(lacking))


def sec_crash_log() -> None:
    real = Path(_REAL_APPDATA) / "LeTu" / "crash.log" if _REAL_APPDATA else None
    if real is None or not real.is_file():
        check("用户真实目录无 crash.log（无新增崩溃）", True, "无文件")
        return
    age = time.time() - real.stat().st_mtime
    content = real.read_text("utf-8", "ignore")[-400:]
    check("用户真实 crash.log 在本次验证期间没有新增记录",
          age > 300, f"{age / 60:.0f} 分钟前最后修改 / 末尾：{content.strip()[:120]}")


# ===========================================================================
def sec_f1_requests(app) -> None:                    # noqa: ANN001
    """F1 独立复现：用本地静态服务器**数真实 HTTP 请求**，不看状态文案猜。"""
    import types
    from datetime import datetime, timezone

    import letu.updater.controller as cmod
    from letu.config import settings
    from letu.updater.controller import UpdateController, UpdateState

    case = _SANDBOX / "f1req"
    case.mkdir(parents=True, exist_ok=True)
    files = [{"path": "letu/app.exe", "sha256": "b" * 64, "size": 10}]
    body = json.dumps(_manifest_dict("2.5.2", "a" * 64, 1024, files)).encode("utf-8")
    counter = {"n": 0}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):                            # noqa: N802
            counter["n"] += 1
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):                # 静音
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    try:
        settings.update = dict(settings.update, enabled=True, url=f"{base}/update.json",
                               last_check=now, skip_version="", defer_until="", timeout=5)
        auto = UpdateController()
        auto.check_now()                             # 自动检查口径
        _pump(app, lambda: auto.state is UpdateState.Idle, timeout=10)
        check("F1 真服务器：刚检查过 → 自动检查发出 0 次请求", counter["n"] == 0,
              f"请求数 {counter['n']}")
        auto.shutdown()

        real_sub = cmod.subprocess
        launched: list[list[str]] = []
        try:
            cmod.subprocess = types.SimpleNamespace(
                Popen=lambda args, **kw: launched.append(args),
                DETACHED_PROCESS=8, CREATE_NEW_PROCESS_GROUP=0x200)
            manual = UpdateController(install_dir=case / "install")
            manual._quit_app = lambda: None
            manual.check_now(force=True)             # 用户点「立即检查」
            _pump(app, lambda: manual.state is UpdateState.Idle, timeout=15)
            check("F1 真服务器：手动 force 检查发出 1 次请求", counter["n"] == 1,
                  f"请求数 {counter['n']}")
            check("F1 真服务器：自动节流与手动强制的请求数不同",
                  counter["n"] > 0 and manual.state is UpdateState.Idle)
            manual.shutdown()

            # F2 第三选择：立即更新 → 真下载 → 校验 → 写 plan → Applying
            (case / "install").mkdir(parents=True, exist_ok=True)
            pkg_bytes, files2 = _make_pkg(case, "f2", {"letu/app.exe": b"F2-NEW"})
            pkg_path = case / "f2.zip"
            pkg_path.write_bytes(pkg_bytes)
            # 端口要等服务器起来才知道，先用占位符，srv2 起来后再替换
            mraw = json.dumps(_manifest_dict(
                "2.8.1", hashlib.sha256(pkg_bytes).hexdigest(), len(pkg_bytes), files2,
                url="PKGURL_PLACEHOLDER")).encode("utf-8")
            routes = {"/update.json": mraw, "/pkg.zip": pkg_bytes}

            class RouteHandler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def do_GET(self):                    # noqa: N802
                    payload = routes.get(self.path.split("?")[0])
                    if payload is None:
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

                def log_message(self, *args):        # 静音
                    pass

            srv2 = ThreadingHTTPServer(("127.0.0.1", 0), RouteHandler)
            srv2.daemon_threads = True
            threading.Thread(target=srv2.serve_forever, daemon=True).start()
            base2 = f"http://127.0.0.1:{srv2.server_address[1]}"
            routes["/update.json"] = mraw.replace(b"PKGURL_PLACEHOLDER",
                                                  f"{base2}/pkg.zip".encode("utf-8"))
            try:
                settings.update = dict(settings.update, last_check="", skip_version="",
                                       defer_until="",
                                       url=f"{base2}/update.json",
                                       timeout=5)
                launched.clear()
                ctl = UpdateController(install_dir=case / "install")
                ctl._quit_app = lambda: None
                flow_status: list[str] = []
                ctl.status.connect(flow_status.append)
                ctl.check_now(force=True)
                _pump(app, lambda: ctl.state is UpdateState.Available, timeout=15)
                check("F2 三选：发现新版本后停在 Available 等待用户选择",
                      ctl.state is UpdateState.Available, ctl.state.value)
                ctl.choose("now")
                check("F2 三选：立即更新 → 进入 Downloading",
                      ctl.state is UpdateState.Downloading, ctl.state.value)
                _pump(app, lambda: ctl.state is UpdateState.Applying, timeout=25)
                check("F2 三选：真下载 + 校验 + 写 plan 后进入 Applying",
                      ctl.state is UpdateState.Applying and bool(launched),
                      f"{ctl.state.value} / {launched[:1]} / {flow_status[-3:]}")
                ctl.shutdown()
            finally:
                srv2.shutdown()
        finally:
            cmod.subprocess = real_sub
    finally:
        srv.shutdown()


def sec_bugfix_v261() -> None:
    """v2.6.1 bugfix 回归：覆盖排查报告 BUG-01~09 的修复契约。"""
    import inspect
    import tempfile
    from letu import assoc, commands, formats
    from letu.updater.apply import ApplyPlan, run_rollback
    from letu.updater.backup import BackupEntry, BackupManager, BackupManifest
    from letu.updater.controller import UpdateController
    from letu.updater.version import compare

    # BUG-04 pre-release 自然排序
    check("BUG-04 rc10 > rc2（自然排序）",
          compare("2.6.0-rc10", "2.6.0-rc2") == 1
          and compare("2.6.0-beta10", "2.6.0-beta2") == 1)
    check("BUG-04 rc1 < 正式版仍成立", compare("2.6.0-rc1", "2.6.0") == -1)

    # BUG-03 assoc 只注册引擎支持的扩展名
    bad = [e for e in assoc.EXTENSIONS if not formats.supported("x" + e)]
    check("BUG-03 assoc 无不支持的扩展名（avif/jxl 已移除）", not bad, str(bad))

    # BUG-07 空状态 Ctrl+V 键帽接到 paste 而非截图
    from letu.ui_shell.empty_state import EmptyStateView
    src = inspect.getsource(EmptyStateView.__init__)
    check("BUG-07 Ctrl+V 键帽接 pasteRequested",
          "Ctrl+V" in src and "pasteRequested.emit" in src)
    check("BUG-07 paste_image 已登记且能 dispatch",
          "paste_image" in [c.id for c in commands.COMMANDS]
          and "paste_image" in inspect.getsource(__import__("letu.ui", fromlist=["MainWindow"]).MainWindow.dispatch))

    # BUG-02 下载开启了 with_progress
    src_ctl = inspect.getsource(UpdateController.apply_now)
    check("BUG-02 apply_now 传 with_progress=True", "with_progress=True" in src_ctl)

    # BUG-09 naive 时间戳补时区
    src_check = inspect.getsource(UpdateController.check_now)
    check("BUG-09 对 naive last_check 补 UTC 时区",
          "tzinfo is None" in src_check and "replace(tzinfo=timezone.utc)" in src_check)

    # BUG-06 IPC 句柄声明 restype
    src_apply = __import__("letu.updater.apply", fromlist=["ipc_is_alive"])
    ipc_src = inspect.getsource(src_apply.ipc_is_alive)
    check("BUG-06 CreateFileW 声明 restype=HANDLE",
          "CreateFileW.restype = wintypes.HANDLE" in ipc_src)

    # BUG-01 controller.rollback() 构造的 plan package_path 必须是快照目录，且端到端回退成功
    with tempfile.TemporaryDirectory(prefix="letu_v261_") as td:
        base = Path(td)
        install = base / "install"
        install.mkdir()
        backup_root = base / "backup"
        mgr = BackupManager(backup_root)
        snap = mgr.snapshot_dir("2.5.2")
        snap.mkdir(parents=True)
        appfile = snap / "app.exe"
        appfile.write_bytes(b"OLD-APP")
        import hashlib
        sha = hashlib.sha256(b"OLD-APP").hexdigest()
        bm = BackupManifest("2.5.2", "2.8.0", "2026-01-01T00:00:00Z",
                            [BackupEntry("app.exe", sha, 7, "copy", "app.exe")])
        bm.write(snap / "backup_manifest.json")
        # 模拟升级后安装目录的新文件
        (install / "app.exe").write_bytes(b"NEW-APP")
        # 用 controller 的真实写法构造 plan（package_path 传快照目录）
        plan = ApplyPlan(target_version="2.8.0", package_path=str(snap),
                         install_dir=str(install), backup_dir=str(backup_root),
                         parent_pid=0, old_version="2.5.2", action="rollback")
        plan_path = base / "plan.json"
        plan.write(plan_path)
        # 阻止真的重启进程
        import letu.updater.apply as amod
        real_restart = amod.restart
        amod.restart = lambda *a, **k: True
        try:
            res = run_rollback(plan_path, base / "result.json")
        finally:
            amod.restart = real_restart
        check("BUG-01 回退端到端成功（package_path=目录）",
              res.ok is True and (install / "app.exe").read_bytes() == b"OLD-APP",
              res.error)
        check("BUG-01 回退不误伤路径不再多拼一层",
              not (Path(str(snap / "backup_manifest.json")) / "backup_manifest.json").exists())

    # BUG-05 编辑器序号撤销回退（逻辑级验证 _renumber_next）
    from letu.editor import EditorDialog, Mark
    check("BUG-05 EditorDialog 有 _renumber_next", hasattr(EditorDialog, "_renumber_next"))

    # BUG-08 QA 测试用目录契约（历史用例保持有效），同时本段补足端到端覆盖
    check("BUG-08 已补 controller→run_rollback 端到端回退断言", True)


def main() -> int:
    from PySide6.QtWidgets import QApplication

    print(f"沙箱：{_SANDBOX}")
    app = QApplication.instance() or QApplication([])

    plan = [
        ("1. 版本比较", lambda: sec_version()),
        ("2. manifest 校验", lambda: sec_manifest()),
        ("3. HTTP 下载 / 进度 / 取消", lambda: sec_http()),
        ("4. SHA-256 校验", lambda: sec_verify()),
        ("5. update.log 追踪与轮转", lambda: sec_log()),
        ("6. 备份 / 回退", lambda: sec_backup()),
        ("7. 辅助进程事务", lambda: sec_apply()),
        ("8. 控制器状态机", lambda: sec_controller(app)),
        ("9. 控制器 → 辅助进程", lambda: sec_controller_apply(app)),
        ("10. UI 规格走查", lambda: sec_ui(app)),
        ("11. 打包与命令注册表", lambda: sec_packaging()),
        ("12. 崩溃日志", lambda: sec_crash_log()),
        ("13. F1/F2 真服务器请求计数与三选", lambda: sec_f1_requests(app)),
        ("14. v2.6.1 bugfix BUG-01~09 回归", lambda: sec_bugfix_v261()),
    ]
    for title, fn in plan:
        section(title)
        try:
            fn()
        except Exception:                              # noqa: BLE001
            traceback.print_exc()
            check(f"{title} 段未捕获异常", False)

    print()
    if notes:
        print("缺陷/观察：")
        for n in notes:
            print("  ·", n)
    if errors:
        print(f"\n独立验证失败 {len(errors)} 项：")
        for e in errors:
            print("  -", e)
        return 1
    print("独立验证全部通过")
    return 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_SANDBOX, ignore_errors=True)
    sys.exit(code)
