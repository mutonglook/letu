"""ShotBridge：截图覆盖层的 7 个方法与 5 条信号（arch §3.4）。

信封、`Slot(str,result=str)`、snake_case→camelCase 由 `@bridge_method` 统一处理。
本类只做参数拆包 + 调 service + 组装返回。

坐标铁律（arch §5.3）：`rect` 永远是**覆盖层逻辑 px**；乘 `scale` 只发生在
`ShotService.to_physical()` 里，这里只把 `scale` 原样传下去。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from PIL import Image
from PySide6.QtCore import QObject, QTimer, Signal

from app import logging_setup, paths
from app.bridge.decorator import bridge_method
from app.models import BridgeError, Rect, Settings
from app.service import annotate_service, clipboard_service
from app.service.shot_service import ShotService

log = logging_setup.get_logger("bridge.shot")

FILE_STEM = "Screenshot"
CLOSE_DELAY_MS = 700
CONFIRM_TIMEOUT_MS = 60000


class ShotBridge(QObject):
    """注册名 `py.shot`，只挂在 shot.html 上。"""

    # ---- 契约信号（arch §3.4）
    sessionStarted = Signal(str)
    themeSwitched = Signal(str)
    committed = Signal(str)
    sessionEnded = Signal(str)
    error = Signal(str)

    # ---- 内部信号（不属契约，给覆盖层窗口用）
    closeRequested = Signal(str)
    pinCreated = Signal(str, object)

    def __init__(
        self,
        window,
        settings: Settings,
        parent: QObject | None = None,
        service: ShotService | None = None,
        snapshot: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self._window = window
        self._settings = settings
        # 抓屏必须发生在覆盖层窗口创建之前：WebEngine 的合成层一旦建好就会
        # 挡住屏幕，抓出来整张黑图（实测）。所以 ShotService 由 MainWindow 先建好。
        self._service = service or ShotService(self)
        self._snapshot = snapshot
        self._pins: dict[str, Any] = {}
        self._pin_seq = 0
        self._started = False
        self._last_physical = Rect()
        self._last_theme = ""
        self._closing = False

    # ------------------------------------------------------------- 工具函数
    @property
    def service(self) -> ShotService:
        return self._service

    def _after_shot(self) -> str:
        value = str(self._settings.get("afterShot", "copy") or "copy")
        return value if value in ("copy", "save", "both") else "copy"

    def _save_dir(self) -> Path:
        configured = str(self._settings.get("screenshotDir", "") or "").strip()
        target = Path(configured) if configured else paths.shot_dir()
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            target = paths.shot_dir()
            target.mkdir(parents=True, exist_ok=True)
        return target

    def _unique_path(self, folder: Path) -> Path:
        """`Screenshot_YYYYMMDD_HHMMSS.png`，已存在就加 _2/_3…（绝不覆盖）。"""
        stamp = time.strftime("%Y%m%d_%H%M%S")
        candidate = folder / f"{FILE_STEM}_{stamp}.png"
        if not candidate.exists():
            return candidate
        for index in range(2, 1000):
            candidate = folder / f"{FILE_STEM}_{stamp}_{index}.png"
            if not candidate.exists():
                return candidate
        raise BridgeError("EIO", "文件名冲突过多，无法保存")

    def _save_png(self, image: Image.Image, target: Path) -> int:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            image.save(target, format="PNG", optimize=False, compress_level=6)
        except OSError as exc:
            raise BridgeError("EIO", "保存失败：目录不可写", str(exc)) from exc
        try:
            return int(target.stat().st_size)
        except OSError:
            return 0

    # ---------------------------------------------------------------- 会话
    @bridge_method()
    def beginSession(self, payload: dict[str, Any]) -> dict[str, Any]:
        """覆盖层页面就绪后调用；抓屏已经在窗口显示之前做完，这里直接返回快照。"""
        trigger = str(payload.get("trigger") or "hotkey")
        if self._snapshot is None:
            try:
                snapshot = self._service.grab()
            except BridgeError as err:
                # 抓屏失败也走契约 error 信号，再抛出交给统一信封。
                QTimer.singleShot(
                    0,
                    lambda c=err.code, m=err.message: self.error.emit(
                        _dumps({"code": c, "message": m})
                    ),
                )
                raise
            self._snapshot = snapshot
        snapshot = dict(self._snapshot)
        self._started = True
        data = {
            "ok": True,
            "virtualRect": snapshot["virtualRect"],
            "windowRect": snapshot.get("windowRect"),
            "scale": snapshot["scale"],
            "monitors": snapshot["monitors"],
            "imageUrl": snapshot["imageUrl"],
            "imageWidth": snapshot["imageWidth"],
            "imageHeight": snapshot["imageHeight"],
            "hint": "drag",
            "trigger": trigger,
            "afterShot": self._after_shot(),
            "theme": self._last_theme,
        }
        log.info("beginSession trigger=%s url=%s", trigger, snapshot["imageUrl"])
        QTimer.singleShot(
            0, lambda: self.sessionStarted.emit(_dumps(data))
        )
        return data

    @bridge_method()
    def updateSelection(self, payload: dict[str, Any]) -> dict[str, Any]:
        """选区变化（指针抬起后调用一次）：返回物理矩形 + 亮度 + 工具条主题。"""
        physical = self._service.to_physical(payload, payload.get("scale"))
        luma = self._service.sample_luma(physical)
        decided = ShotService.theme_for_luma(luma)
        theme = decided or (self._last_theme or "dark")
        changed = bool(decided) and decided != self._last_theme
        self._last_theme = theme
        self._last_physical = physical
        monitor = self._service.monitor_for_rect(physical)
        data = {
            "physical": physical.to_wire(),
            "scale": float(self._service.scale),
            "bgLuma": luma,
            "toolbarTheme": theme,
            "pixelWidth": physical.w,
            "pixelHeight": physical.h,
            "monitor": monitor.get("name"),
            "monitorScale": float(monitor.get("scale") or self._service.scale),
        }
        if changed:
            QTimer.singleShot(
                0,
                lambda: self.themeSwitched.emit(
                    _dumps({"toolbarTheme": theme, "bgLuma": luma})
                ),
            )
        log.info(
            "selection logical=%s physical=%s luma=%.3f theme=%s px=%dx%d",
            payload, physical.to_wire(), luma, theme, physical.w, physical.h,
        )
        return data

    @bridge_method()
    def getToolbarTheme(self, payload: dict[str, Any]) -> dict[str, Any]:
        physical = self._service.to_physical(payload, payload.get("scale"))
        luma = self._service.sample_luma(physical)
        theme = ShotService.theme_for_luma(luma) or (self._last_theme or "dark")
        self._last_theme = theme
        return {"bgLuma": luma, "toolbarTheme": theme}

    # ---------------------------------------------------------------- 导出
    @bridge_method()
    def commit(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "copy")
        if action not in ("copy", "save", "pin"):
            raise BridgeError("EPARAM", f"不支持的导出动作: {action}")
        rect_wire = payload.get("rect") or payload.get("selection") or {}
        annotations = payload.get("annotations") or []
        if not isinstance(annotations, list):
            raise BridgeError("EPARAM", "annotations 必须是数组")

        scale = payload.get("scale")
        scale = float(scale) if isinstance(scale, (int, float)) else self._service.scale
        physical = self._service.to_physical(rect_wire, scale)
        # 用 updateSelection 的结论兜底（拖动后没抬手就点按钮的极端情况）
        self._last_physical = physical

        base = self._service.crop(physical)
        composed = annotate_service.rasterize(base, annotations, scale)
        base.close()

        after = self._after_shot()
        # afterShot 决定「复制/完成」是否顺带落盘：
        #   copy  → 只进剪贴板
        #   save  → 复制/完成都同时存文件
        #   both  → 存文件 + 剪贴板，两样都做
        want_copy = False
        want_save = False
        if action == "copy":
            want_copy = True
            want_save = after in ("save", "both")
        elif action == "save":
            want_save = True
            want_copy = after == "both"
        else:  # pin：只生成贴图窗口，不动剪贴板也不落盘
            want_copy = False
            want_save = False

        saved_path: Path | None = None
        if want_save:
            raw = str(payload.get("savePath") or "").strip()
            saved_path = Path(raw) if raw else self._unique_path(self._save_dir())
            self._save_png(composed, saved_path)
        size = {"width": composed.width, "height": composed.height}
        if want_copy:
            clipboard_service.copy_image(composed)

        pin_id: str | None = None
        if action == "pin":
            self._pin_seq += 1
            pin_id = f"pin_{self._pin_seq}"
            # emit 必须指向保存在 _pins 中的副本：下面 composed.close() 只作用于
            # 原对象，延迟回调里若拿到已 close 的图，tobytes() 会抛 ValueError。
            pin_image = composed.copy()
            self._pins[pin_id] = pin_image
            QTimer.singleShot(
                0, lambda pid=pin_id, img=pin_image: self.pinCreated.emit(pid, img)
            )
        composed.close()

        bytes_written = int(saved_path.stat().st_size) if saved_path else 0
        data = {
            "ok": True,
            "action": action,
            "path": str(saved_path) if saved_path else None,
            "bytes": bytes_written,
            "pinId": pin_id,
            "width": size["width"],
            "height": size["height"],
            "physical": physical.to_wire(),
            "scale": scale,
            "copied": want_copy,
            "saved": bool(saved_path),
        }
        log.info(
            "commit action=%s physical=%s copied=%s saved=%s bytes=%d",
            action, physical.to_wire(), want_copy, bool(saved_path), bytes_written,
        )
        QTimer.singleShot(0, lambda: self.committed.emit(_dumps(data)))
        self._schedule_close("done")
        return data

    @bridge_method()
    def cancel(self, payload: dict[str, Any]) -> dict[str, Any]:
        has_annotations = bool(payload.get("hasAnnotations"))
        if has_annotations:
            if not self._confirm_discard():
                return {"cancelled": False, "reason": "kept"}
        self._schedule_close("cancelled", delay=0)
        return {"cancelled": True, "reason": "cancelled"}

    @bridge_method()
    def pickSavePath(self, payload: dict[str, Any]) -> dict[str, Any]:
        from PySide6.QtWidgets import QFileDialog

        suggested = str(payload.get("suggestedName") or "").strip()
        folder = self._save_dir()
        if not suggested:
            suggested = f"{FILE_STEM}_{time.strftime('%Y%m%d_%H%M%S')}.png"
        target, _ = QFileDialog.getSaveFileName(
            self._window, "保存截图", str(folder / suggested), "PNG (*.png)"
        )
        return {"path": target or None}

    @bridge_method()
    def closePin(self, payload: dict[str, Any]) -> dict[str, Any]:
        pin_id = str(payload.get("pinId") or "")
        image = self._pins.pop(pin_id, None)
        if image is not None:
            image.close()
        return {"ok": True, "pinId": pin_id}

    # ---------------------------------------------------------------- 内部
    def _confirm_discard(self) -> bool:
        """有标注时 Esc / 取消要二次确认（T04 验收 10）。"""
        from PySide6.QtWidgets import QMessageBox

        box = QMessageBox(self._window)
        box.setWindowTitle("放弃这次标注？")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("当前截图上有标注，关闭后会丢失。")
        box.setInformativeText("要继续关闭吗？")
        discard = box.addButton("放弃标注", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("返回继续", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        return box.clickedButton() is discard

    def _schedule_close(self, reason: str, delay: int = CLOSE_DELAY_MS) -> None:
        if self._closing:
            return
        self._closing = True

        def finish() -> None:
            payload = _dumps({"reason": reason})
            self.sessionEnded.emit(payload)
            self.closeRequested.emit(reason)

        QTimer.singleShot(max(0, delay), finish)

    def shutdown(self) -> None:
        """窗口销毁前清临时文件。"""
        self._service.cleanup()
        for image in self._pins.values():
            try:
                image.close()
            except Exception:  # noqa: BLE001
                pass
        self._pins.clear()


def _dumps(payload: dict[str, Any]) -> str:
    import json

    return json.dumps(payload, ensure_ascii=False)
