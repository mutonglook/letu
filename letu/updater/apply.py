"""乐图 LeTu — 辅助进程侧的事务脚本（无 Qt 依赖）。

同一个 乐图.exe 加 --apply-update <plan.json> 启动；无界面、不申请单实例互斥体。
任何异常都必须写 apply_result.json，否则 GUI 进程无法感知结果。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes  # noqa: F401 - Windows 侧 IPC 探测依赖 ctypes
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import BackupError, UpdateError
from .backup import BackupManager, BackupManifest
from .log import log
from .verify import sha256_file

_IPC_PIPE = r"\\.\pipe\LeTu-ipc-v2"


@dataclass
class ApplyPlan:
    target_version: str
    package_path: str
    install_dir: str
    backup_dir: str
    parent_pid: int
    remembered_image: str = ""
    target_schema: int = 1
    old_version: str = ""
    files: list[dict] = field(default_factory=list)
    action: str = "apply"           # apply | rollback
    exe_path: str = ""

    def write(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".apply_plan_", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(asdict(self), fh, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    @classmethod
    def read(cls, path: Path) -> "ApplyPlan":
        from dataclasses import MISSING, fields
        data = json.loads(Path(path).read_text("utf-8"))

        def default_of(f):
            if f.default is not MISSING:
                return f.default
            if f.default_factory is not MISSING:
                return f.default_factory()
            return None

        kwargs = {f.name: data.get(f.name, default_of(f)) for f in fields(cls)}
        return cls(**kwargs)


@dataclass
class ApplyResult:
    ok: bool
    version: str = ""
    error: str = ""
    rolled_back: list[str] = field(default_factory=list)
    action: str = "apply"
    restarted_at: str = ""

    def write(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".apply_result_", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(asdict(self), fh, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    @classmethod
    def read(cls, path: Path) -> "ApplyResult | None":
        from dataclasses import MISSING, fields
        try:
            data = json.loads(Path(path).read_text("utf-8"))

            def default_of(f):
                if f.default is not MISSING:
                    return f.default
                if f.default_factory is not MISSING:
                    return f.default_factory()
                return False

            return cls(**{f.name: data.get(f.name, default_of(f))
                          for f in fields(cls)})
        except (OSError, ValueError, TypeError):
            return None


def ipc_is_alive() -> bool:
    """用命名管道探测主实例：有实例在跑就拒绝替换，避免边看图边换 exe。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        # 64 位 HANDLE 必须声明 restype，否则 ctypes 默认按 c_int 截断高位，
        # 句柄值可能落进 (-1,0) 之外造成"有实例却判无实例"或反之的误判。
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                    wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.CreateFileW(_IPC_PIPE, 0, 0, None, 3, 0x40000000, None)
        invalid = wintypes.HANDLE(-1).value
        if handle in (invalid, 0, None):
            return False
        k32.CloseHandle(handle)
        return True
    except Exception:
        return False


def preflight(plan: ApplyPlan) -> bool:
    """写权限探测 + IPC 占用检查。只读目录给"换目录"提示，绝不请求提权。"""
    install = Path(plan.install_dir)
    if not install.is_dir():
        raise BackupError(f"安装目录不存在：{install}")
    # parent_pid=0 表示测试 / 显式回退场景；正常 GUI 更新必带父进程 pid，
    # 此时若主实例的命名管道还在，拒绝替换，避免"边看图边换 exe"。
    if os.name == "nt" and plan.parent_pid > 0 and ipc_is_alive():
        raise BackupError("乐图主程序仍在运行，请关闭后再更新")
    probe = install / f".letu_write_probe_{os.getpid()}"
    try:
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        raise BackupError(f"更新目录不可写，请把乐图移动到非 Program Files 的可写目录（{exc}）") from exc
    return True


def wait_parent_exit(pid: int, timeout: float = 45.0, poll: float = 0.25) -> None:
    """等父进程真正退出 + 1 秒安全余量（R8：父进程 _cleanup 还要落盘）。"""
    if pid <= 0:
        return
    deadline = time.monotonic() + timeout
    if os.name == "nt":
        try:
            import ctypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = k32.OpenProcess(0x00100000, False, pid)   # SYNCHRONIZE
            if handle:
                k32.WaitForSingleObject(handle, int(max(0, deadline - time.monotonic()) * 1000))
                k32.CloseHandle(handle)
                time.sleep(1.0)
                return
        except Exception:
            pass
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(poll)
    time.sleep(1.0)


def replace_staged(plan: ApplyPlan, staging: Path | None = None) -> list[str]:
    """逐文件写临时 → os.replace 原子替换；失败由调用方触发回退。"""
    src_root = Path(staging or plan.package_path)
    install = Path(plan.install_dir)
    done: list[str] = []
    for item in plan.files:
        rel = str(item["path"]).replace("\\", "/")
        if ".." in rel.split("/") or rel.startswith(("settings.json", "library.db")):
            raise BackupError(f"更新包试图替换用户数据：{rel}")
        src = src_root / rel
        dst = install / rel
        if not src.is_file():
            raise BackupError(f"更新包缺少文件：{rel}")
        if sha256_file(src).lower() != str(item["sha256"]).lower():
            raise BackupError(f"更新包文件校验失败：{rel}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".letu_apply_", dir=str(dst.parent))
        try:
            with os.fdopen(fd, "wb") as out, src.open("rb") as inp:
                shutil.copyfileobj(inp, out)
            os.replace(tmp, dst)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        done.append(rel)
    return done


def self_check(exe: Path, version: str, timeout: int = 15) -> bool:
    """用 --version 探活；版本不符或超时都判失败。"""
    try:
        out = subprocess.run([str(exe), "--version"], capture_output=True,
                             text=True, timeout=timeout, check=False)
        return out.returncode == 0 and version in (out.stdout + out.stderr)
    except (OSError, subprocess.SubprocessError):
        return False


def restart(exe: Path, image: str = "") -> bool:
    """重启主程序（携带上次打开的图片路径）。"""
    try:
        args = [str(exe)]
        if image:
            args.append(image)
        if os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | \
                    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
            subprocess.Popen(args, creationflags=flags, cwd=str(exe.parent))
        else:
            subprocess.Popen(args, cwd=str(exe.parent))
        return True
    except OSError:
        return False


def _exe_for(plan: ApplyPlan) -> Path:
    if plan.exe_path:
        return Path(plan.exe_path)
    from ..config import app_home
    return app_home() / "乐图.exe"


def run_rollback(plan_path: Path, result_path: Path | None = None) -> ApplyResult:
    """设置页"回退到上一版本"入口：只回退程序文件，不碰 library.db。"""
    from ..config import APPLY_RESULT
    result_path = Path(result_path or APPLY_RESULT)
    try:
        plan = ApplyPlan.read(plan_path)
    except (OSError, ValueError, TypeError) as exc:
        result = ApplyResult(False, error=f"回退计划读取失败：{exc}", action="rollback")
        result.write(result_path)
        return result
    mgr = BackupManager(Path(plan.backup_dir))
    try:
        bm = mgr.rollback(Path(plan.install_dir),
                          BackupManifest.read(Path(plan.package_path) / "backup_manifest.json"))
        result = ApplyResult(True, version=plan.old_version,
                             rolled_back=bm, action="rollback")
        log("rollback.ok", "已回退程序文件", {"version": plan.old_version})
        restart(_exe_for(plan), plan.remembered_image)
    except (BackupError, OSError, ValueError) as exc:
        result = ApplyResult(False, error=str(exc), action="rollback")
        log("rollback.failed", str(exc), {"version": plan.old_version})
    result.write(result_path)
    return result


def run_from_cli(plan_path: Path, result_path: Path | None = None) -> ApplyResult:
    """辅助进程主入口。任何异常都落 result 文件；失败时自动回退。"""
    from ..config import APPLY_RESULT
    result_path = Path(result_path or APPLY_RESULT)
    plan: ApplyPlan | None = None
    mgr: BackupManager | None = None
    backup = None
    try:
        plan = ApplyPlan.read(plan_path)
        if plan.action == "rollback":
            return run_rollback(plan_path, result_path)
        mgr = BackupManager(Path(plan.backup_dir))
        wait_parent_exit(int(plan.parent_pid))
        preflight(plan)
        backup = mgr.create(Path(plan.install_dir), plan.files,
                            plan.old_version, plan.target_version)
        log("backup.ok", "备份完成", {"entries": len(backup.entries),
                                      "hardlink": sum(1 for e in backup.entries
                                                      if e.storage == "hardlink")})
        replace_staged(plan)
        exe = _exe_for(plan)
        if not self_check(exe, plan.target_version):
            raise BackupError("替换后自检失败")
        mgr.prune(keep=1, keep_version=plan.old_version)
        result = ApplyResult(True, version=plan.target_version)
        log("apply.ok", "更新完成", {"version": plan.target_version})
        restart(exe, plan.remembered_image)
    except Exception as exc:                       # noqa: BLE001 - 必须落 result
        error = str(exc) or exc.__class__.__name__
        rolled: list[str] = []
        if plan is not None and mgr is not None and backup is not None:
            try:
                rolled = mgr.rollback(Path(plan.install_dir), backup)
                log("apply.failed.rolled_back", error, {"rolled": len(rolled)})
            except (BackupError, OSError) as rb_exc:
                log("rollback.failed", str(rb_exc), {})
                error = f"{error}；回退也失败：{rb_exc}"
        else:
            log("apply.failed", error, {})
        result = ApplyResult(False, version=plan.old_version if plan else "",
                             error=error, rolled_back=rolled)
    result.write(result_path)
    return result


__all__ = ["ApplyPlan", "ApplyResult", "preflight", "wait_parent_exit",
           "replace_staged", "self_check", "run_from_cli", "run_rollback"]
