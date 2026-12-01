"""乐图 LeTu — 更新流程控制器（唯一允许 import Qt 的更新模块）。

状态机 + 调度：所有重活经 aio.run_async 丢线程池，回调用 QObject 槽/@Slot
承接（ADR-009）；只有用户选"立即更新"才会进入下载与替换。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import zipfile
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from .. import aio
from ..config import (APP_VERSION, APPLY_PLAN, APPLY_RESULT, BACKUP_ROOT,
                      DEFAULT_UPDATE_URL, DOWNLOADS_DIR, STAGING_DIR,
                      app_home, settings)
from . import CancelledError, ManifestError, NetworkError, UpdateError
from .apply import ApplyPlan, ApplyResult
from .backup import BackupManifest
from .http import download, fetch
from .log import log, open_dir
from .manifest import Manifest, parse
from .verify import verify
from .version import Version, compare

_STATES = {
    "Idle": {"Checking"},
    "Checking": {"UpToDate", "Offline", "Available", "Idle"},
    "UpToDate": {"Idle"},
    "Offline": {"Idle"},
    "Available": {"Downloading", "Deferred", "Skipped", "Idle"},
    "Downloading": {"Verifying", "Error", "Idle"},
    "Verifying": {"ReadyToApply", "Error", "Idle"},
    "ReadyToApply": {"Applying", "Error", "Idle"},
    "Applying": {"RollingBack", "Applied", "Error"},
    "RollingBack": {"Error", "Idle"},
    "Applied": {"Idle"},
    "Deferred": {"Idle"},
    "Skipped": {"Idle"},
    "Error": {"Idle"},
}


class UpdateState(str, Enum):
    Idle = "Idle"
    Checking = "Checking"
    UpToDate = "UpToDate"
    Offline = "Offline"
    Available = "Available"
    Downloading = "Downloading"
    Verifying = "Verifying"
    ReadyToApply = "ReadyToApply"
    Applying = "Applying"
    RollingBack = "RollingBack"
    Applied = "Applied"
    Deferred = "Deferred"
    Skipped = "Skipped"
    Error = "Error"


class UpdateController(QObject):
    """后台检查/下载/校验与用户三选择的唯一编排者。"""

    stateChanged = Signal(str)
    available = Signal(object)
    progress = Signal(int, int, str)
    prompt = Signal(str, object)
    finished = Signal(object)
    status = Signal(str)

    def __init__(self, parent: QObject | None = None,
                 install_dir: Path | None = None):
        super().__init__(parent)
        self.state = UpdateState.Idle
        self.manifest: Manifest | None = None
        self.package: Path | None = None
        self.cancel = threading.Event()
        # 本次会话内"稍后提醒 / 已提示过"的版本：手动强制检查也不重复弹卡。
        self._deferred_versions: set[str] = set()
        self._prompted_versions: set[str] = set()
        self._manual_check = False       # 本次检查是否由用户显式触发（决定失败文案）
        self._install_dir = Path(install_dir or app_home())
        self._timer: QTimer | None = None

    @property
    def _deferred(self) -> bool:
        """兼容旧调用方 / 测试：本次会话是否已选择过"稍后提醒"。"""
        return bool(self._deferred_versions)

    # ------------------------------------------------------------ 配置
    @property
    def cfg(self) -> dict:
        raw = getattr(settings, "update", None)
        return raw if isinstance(raw, dict) else {}

    @property
    def url(self) -> str:
        return str(self.cfg.get("url") or DEFAULT_UPDATE_URL)

    def transition(self, next_state: UpdateState | str) -> bool:
        """非法迁移一律拒绝（返回 False），不抛异常打断界面。"""
        target = next_state.value if isinstance(next_state, UpdateState) else str(next_state)
        if target not in _STATES.get(self.state.value, set()):
            log("state.rejected", "非法状态迁移",
                {"from": self.state.value, "to": target})
            return False
        self.state = UpdateState(target)
        self.stateChanged.emit(target)
        return True

    # ------------------------------------------------------------ 启动挂载
    def start_delayed_check(self, delay_s: int | None = None) -> None:
        """启动后延迟检查；关闭自动检查时零联网请求。"""
        if not bool(self.cfg.get("enabled", True)):
            log("check.disabled", "自动检查已关闭", {})
            return
        delay = int(delay_s if delay_s is not None
                    else self.cfg.get("startup_delay_seconds", 30))
        if self._timer is not None:
            return
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._check_slot)
        self._timer.start(max(0, delay) * 1000)
        log("check.scheduled", "已排队更新检查",
            {"delay": delay, "interval_hours": self.cfg.get("check_interval_hours", 24)})

    @Slot()
    def _check_slot(self) -> None:
        self.check_now()

    def check_now(self, force: bool = False) -> None:
        """检查更新。

        force=True 用于设置页「立即检查」/ 命令面板：跳过 24h 节流，真正联网，
        这样更新源配错或断网失败后用户随时可以手动重试。
        自动检查（启动 30s / 定时）force=False，才走 24h 节流。
        """
        if self.state is not UpdateState.Idle:
            if force:
                self.status.emit("正在处理更新，请稍候")
            return
        self._manual_check = bool(force)
        if not bool(self.cfg.get("enabled", True)) and not force:
            # 自动检查关闭时后台零联网；用户主动点「立即检查」是显式请求，放行。
            self.status.emit("离线，暂不检查")
            return
        last = str(self.cfg.get("last_check", ""))
        if last and not force:
            try:
                from datetime import datetime, timezone
                last_dt = datetime.fromisoformat(last.replace("Z", "+00:00"))
                # naive 时间戳（旧版本/手工编辑写入，无时区和 now(utc) 相减会抛
                # TypeError 被吞掉、24h 节流静默失效）——按 UTC 补齐时区后再比较。
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                delta = datetime.now(timezone.utc) - last_dt
                interval = int(self.cfg.get("check_interval_hours", 24))
                if 0 <= delta.total_seconds() < interval * 3600:
                    self.status.emit("已是最新，暂不检查（点『立即检查』可强制刷新）")
                    return
            except (ValueError, TypeError):
                pass
        if not self.transition(UpdateState.Checking):
            return
        self.status.emit("正在检查更新…")
        log("check.start", "开始检查更新", {"url": self.url})
        aio.run_async(self._fetch_manifest, self._on_fetched, self._on_check_error,
                      url=self.url, timeout=int(self.cfg.get("timeout", 8)))

    @staticmethod
    def _fetch_manifest(url: str, timeout: int) -> bytes:
        return fetch(url, timeout)

    @Slot(object)
    def _on_fetched(self, raw: bytes) -> None:
        try:
            m = parse(raw, self.url)
        except ManifestError as exc:
            self._on_check_error(str(exc))
            return
        self.on_checked(m)

    @Slot(str)
    def _on_check_error(self, msg: str) -> None:
        log("check.failed", "检查失败", {"reason": msg, "manual": self._manual_check})
        self._leave_check(UpdateState.Offline)
        if self._manual_check:
            # 用户主动检查必须看到真实原因，不能拿"已是最新"糊弄
            reason = (msg or "").strip() or "网络不可用"
            self.status.emit(f"检查失败：{reason}（详情见 update.log）")
            self.finished.emit(ApplyResult(False, error=f"检查失败：{reason}"))
        else:
            self.status.emit("离线，暂不检查")
            self.finished.emit(ApplyResult(False, error="检查更新失败（已写日志）"))

    def _leave_check(self, state: UpdateState) -> None:
        cfg = dict(self.cfg)
        from datetime import datetime, timezone
        cfg["last_check"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
            "+00:00", "Z")
        settings.update = cfg
        settings.save()
        self.transition(state)
        QTimer.singleShot(0, self._back_to_idle)

    @Slot()
    def _back_to_idle(self) -> None:
        if self.state in (UpdateState.UpToDate, UpdateState.Offline,
                          UpdateState.Deferred, UpdateState.Skipped,
                          UpdateState.Error, UpdateState.Applied):
            self.transition(UpdateState.Idle)

    def _suppressed(self, target: str) -> bool:
        """本次会话已提示/稍后提醒过，或配置里的 defer_until 还没到期。"""
        if self._deferred and target in self._deferred_versions:
            return True
        if target in self._prompted_versions:
            return True
        until = str(self.cfg.get("defer_until", "") or "")
        if until:
            try:
                from datetime import datetime, timezone
                deadline = datetime.fromisoformat(until.replace("Z", "+00:00"))
                if datetime.now(timezone.utc) < deadline:
                    return True
            except (ValueError, TypeError):
                pass
        return False

    def on_checked(self, m: Manifest) -> None:
        """检查结果分派：无新版本静默，有新版本发非模态提示。"""
        self.manifest = m
        target = m.version
        skip = str(self.cfg.get("skip_version", ""))
        cmp = compare(target, APP_VERSION)
        if cmp <= 0 or target == skip:
            log("check.no_update", "没有可安装的新版本",
                {"current": APP_VERSION, "remote": target, "skip": skip})
            self._leave_check(UpdateState.UpToDate)
            self.status.emit("已是最新版本")
            return
        pkg = m.package_for(sys.platform, "x86_64" if sys.maxsize > 2 ** 32 else "x86")
        if pkg is None:
            log("check.no_package", "没有匹配当前平台的包", {"version": target})
            self._leave_check(UpdateState.UpToDate)
            self.status.emit("没有适用于本机的更新包")
            return
        if not pkg.files:
            log("check.bad_manifest", "包描述不完整", {"version": target})
            self._leave_check(UpdateState.Offline)
            self.status.emit("更新包描述不完整，已跳过")
            return
        if self._suppressed(target):
            log("check.deferred", "本次会话已提示过该版本，不重复弹卡",
                {"version": target})
            self.status.emit(f"已提示过 {target}，本次会话不再弹出")
            self._leave_check(UpdateState.UpToDate)
            return
        if not self.transition(UpdateState.Available):
            return
        self._prompted_versions.add(target)
        info = {
            "current": APP_VERSION, "version": target, "changelog": m.changelog,
            "published_at": m.published_at, "size": pkg.size,
            "library_schema": m.library_schema,
        }
        log("check.available", "发现新版本",
            {"from": APP_VERSION, "to": target, "size": pkg.size})
        self.status.emit(f"发现新版本 {target}")
        self.available.emit(info)
        self.prompt.emit("available", info)

    # ------------------------------------------------------------ 三选择
    def choose(self, mode: str) -> None:
        """mode ∈ {'now','later','skip'}；只有 now 进入下载。"""
        if mode == "now":
            self.apply_now()
            return
        if self.state is not UpdateState.Available:
            return
        if mode == "later":
            target = self.manifest.version if self.manifest else ""
            if target:
                self._deferred_versions.add(target)
            self.transition(UpdateState.Deferred)
            self.status.emit("稍后提醒：本次会话不再提示")
            QTimer.singleShot(0, self._back_to_idle)
            return
        if mode == "skip":
            target = self.manifest.version if self.manifest else ""
            cfg = dict(self.cfg)
            cfg["skip_version"] = target
            settings.update = cfg
            settings.save()
            self.transition(UpdateState.Skipped)
            self.status.emit(f"已跳过 {target}，更高版本仍会提示")
            QTimer.singleShot(0, self._back_to_idle)

    def apply_now(self) -> None:
        """用户点击"立即更新"：下载 → 校验 → 写计划 → 辅助进程替换重启。"""
        if self.state is not UpdateState.Available or self.manifest is None:
            return
        pkg = self.manifest.package_for(sys.platform,
                                        "x86_64" if sys.maxsize > 2 ** 32 else "x86")
        if pkg is None:
            return
        if not self.transition(UpdateState.Downloading):
            return
        self.cancel = threading.Event()
        DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
        dest = DOWNLOADS_DIR / f"letu-{self.manifest.version}.zip"
        log("download.start", "开始下载", {"url": pkg.url, "size": pkg.size})
        # with_progress=True 才会把 signals.progress.emit 注入任务函数的 progress 参数，
        # 只传 on_progress 回调而不开这个开关，进度信号永远不触发、UI 停在 0%。
        aio.run_async(self._do_download, self._on_downloaded, self._on_download_error,
                      self._on_progress, url=pkg.url, dest=dest,
                      cancel=self.cancel, timeout=int(self.cfg.get("timeout", 8)),
                      with_progress=True)

    @staticmethod
    def _do_download(url: str, dest: Path, cancel: threading.Event, timeout: int,
                     progress=None) -> Path:
        return download(url, dest, on_progress=progress, cancel=cancel, timeout=timeout)

    @Slot(int, int, str)
    def _on_progress(self, done: int, total: int, label: str) -> None:
        pct = int(done * 100 / total) if total > 0 else 0
        self.progress.emit(min(100, pct), total, label)

    def cancel_download(self) -> None:
        """只有 Downloading 可取消；Applying/RollingBack 一律不可取消。"""
        if self.state is UpdateState.Downloading:
            self.cancel.set()
            self.status.emit("正在取消下载…")

    @Slot(object)
    def _on_downloaded(self, path: Path) -> None:
        self.package = Path(path)
        if not self.transition(UpdateState.Verifying):
            return
        pkg = self.manifest.package_for(sys.platform,
                                        "x86_64" if sys.maxsize > 2 ** 32 else "x86")
        if pkg is None:
            self._fail("找不到匹配的更新包")
            return
        aio.run_async(verify, self._on_verified, self._on_verify_error,
                      path=Path(path), expected=pkg.sha256)

    @Slot(str)
    def _on_download_error(self, msg: str) -> None:
        if isinstance(msg, str) and "取消" in msg:
            log("download.cancelled", "用户取消下载", {})
        else:
            log("download.failed", "下载失败", {"reason": msg})
        self._fail("下载失败或已取消，临时文件已清理：" + msg)

    @Slot(bool)
    def _on_verified(self, ok: bool) -> None:
        if not ok:
            if self.package is not None:
                self.package.unlink(missing_ok=True)
            log("verify.mismatch", "校验失败，已丢弃更新包", {})
            self._fail("校验失败，已丢弃更新包")
            return
        if not self.transition(UpdateState.ReadyToApply):
            return
        try:
            staged = self._stage_package(Path(self.package or ""))
            self._launch_helper(staged)
        except (UpdateError, OSError, ValueError, zipfile.BadZipFile) as exc:
            self._fail(f"更新包无法解包：{exc}")

    @Slot(str)
    def _on_verify_error(self, msg: str) -> None:
        self._fail(f"校验无法完成：{msg}")

    def _stage_package(self, package: Path) -> Path:
        """把 zip 解到 staging/<version>/，逐文件校验后交给辅助进程。"""
        staging = STAGING_DIR / (self.manifest.version if self.manifest else "stage")
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(package) as zf:
            for info in zf.infolist():
                rel = info.filename.replace("\\", "/")
                if ".." in rel.split("/") or rel.startswith("/"):
                    raise UpdateError(f"更新包含越界路径：{rel}")
                zf.extract(info, staging)
        pkg = self.manifest.package_for(sys.platform,
                                        "x86_64" if sys.maxsize > 2 ** 32 else "x86")
        if pkg is None:
            raise UpdateError("manifest 缺少当前平台的包")
        for fe in pkg.files:
            if not verify(staging / fe.path, fe.sha256):
                raise UpdateError(f"包内文件校验失败：{fe.path}")
        return staging

    def _launch_helper(self, staged: Path) -> None:
        """写计划 → 先落盘设置 → 起同 exe 辅助进程 → 主程序退出。"""
        if self.manifest is None:
            return
        pkg = self.manifest.package_for(sys.platform,
                                        "x86_64" if sys.maxsize > 2 ** 32 else "x86")
        if pkg is None:
            return
        if not preflight_check(self._install_dir):
            self._fail("更新目录不可写，请移动到非 Program Files 的可写目录")
            return
        plan = ApplyPlan(
            target_version=self.manifest.version,
            package_path=str(staged), install_dir=str(self._install_dir),
            backup_dir=str(BACKUP_ROOT), parent_pid=os.getpid(),
            remembered_image=str(getattr(settings, "last_image", "") or ""),
            target_schema=int(self.manifest.library_schema),
            old_version=APP_VERSION,
            files=[{"path": fe.path, "sha256": fe.sha256, "size": fe.size}
                   for fe in pkg.files],
            action="apply",
        )
        settings.save()                       # R8：plan 写入前完成所有落盘
        plan.write(APPLY_PLAN)
        if not self.transition(UpdateState.Applying):
            return
        exe = Path(sys.executable) if getattr(sys, "frozen", False) else Path(sys.argv[0])
        args = [str(exe.resolve()), "--apply-update", str(APPLY_PLAN)]
        try:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | \
                    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
            subprocess.Popen(args, creationflags=flags if os.name == "nt" else 0)
            log("apply.spawn", "辅助进程已启动", {"version": self.manifest.version})
            self.status.emit("正在更新，稍后会自动重启")
        except OSError as exc:
            self._fail(f"无法启动更新辅助进程：{exc}")
            return
        app = self.thread()
        if app is not None:
            QTimer.singleShot(0, self._quit_app)

    @Slot()
    def _quit_app(self) -> None:
        from PySide6.QtWidgets import QApplication
        instance = QApplication.instance()
        if instance is not None:
            instance.quit()

    # ------------------------------------------------------------ 回退 / 日志
    def rollback(self) -> None:
        """设置页"回退到上一版本"：只回退程序文件，不动 library.db。"""
        if self.state not in (UpdateState.Idle, UpdateState.Error):
            return
        try:
            dirs = sorted((p for p in BACKUP_ROOT.iterdir() if p.is_dir()),
                          key=lambda p: p.stat().st_mtime, reverse=True) if BACKUP_ROOT.exists() else []
        except OSError:
            dirs = []
        if not dirs:
            self.status.emit("没有可回退的备份")
            self.finished.emit(ApplyResult(False, error="没有可回退的备份"))
            return
        old = dirs[0]
        bm_path = old / "backup_manifest.json"
        if not bm_path.is_file():
            self.status.emit("备份不完整，无法回退")
            return
        plan = ApplyPlan(
            # run_rollback() 会把 package_path 当【快照目录】再拼 backup_manifest.json，
            # 因此这里必须传目录 old，不能传 bm_path 文件本身，否则多拼一层导致回退失败。
            target_version=APP_VERSION, package_path=str(old),
            install_dir=str(self._install_dir), backup_dir=str(BACKUP_ROOT),
            parent_pid=0, remembered_image=str(settings.last_image or ""),
            old_version=BackupManifest.read(bm_path).old_version,
            action="rollback",
        )
        settings.save()
        plan.write(APPLY_PLAN)
        exe = Path(sys.executable) if getattr(sys, "frozen", False) else Path(sys.argv[0])
        try:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | \
                    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
            subprocess.Popen([str(exe.resolve()), "--apply-update", str(APPLY_PLAN)],
                             creationflags=flags if os.name == "nt" else 0)
            log("rollback.spawn", "回退辅助进程已启动", {"version": plan.old_version})
            self.status.emit("正在回退程序文件，稍后自动重启；图库数据不会改动")
        except OSError as exc:
            self.status.emit(f"无法启动回退进程：{exc}")

    def open_log(self) -> bool:
        """打开 update.log 所在目录（UPD-11 / UPD-13）。"""
        return open_dir()

    # ------------------------------------------------------------ 收口
    def _fail(self, message: str) -> None:
        log("update.error", message, {"state": self.state.value})
        # 下载/校验/应用失败后允许用户手动重试时再次看到提示卡
        if self.manifest is not None:
            self._prompted_versions.discard(self.manifest.version)
        self.status.emit(message)
        self.finished.emit(ApplyResult(False, error=message))
        self.transition(UpdateState.Error)
        QTimer.singleShot(0, self._back_to_idle)

    def read_apply_result(self) -> ApplyResult | None:
        """下次启动读取 apply_result.json 并删除（读完即焚）。"""
        result = ApplyResult.read(APPLY_RESULT)
        if result is not None:
            APPLY_RESULT.unlink(missing_ok=True)
            log("apply.result", "读取更新结果",
                {"ok": result.ok, "version": result.version})
        return result

    def shutdown(self) -> None:
        """退出前取消下载 / 停止定时器；线程池由 aio.shutdown_async 统一收尾。"""
        if self.state is UpdateState.Downloading:
            self.cancel.set()
        if self._timer is not None:
            self._timer.stop()
            self._timer = None


def preflight_check(install_dir: Path) -> bool:
    """GUI 侧写权限探针（真正的预检在辅助进程里还会再做一次）。"""
    try:
        probe = Path(install_dir) / f".letu_probe_{os.getpid()}"
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


__all__ = ["UpdateController", "UpdateState", "preflight_check"]
