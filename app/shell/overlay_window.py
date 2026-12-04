"""截图覆盖层窗口（arch §2.2 / §5.3 / T04）。

顺序很重要（否则会把自己截进去 / 白闪）：
  1. 主窗口 `hide()`，等合成器真正撤掉窗口（120ms）；
  2. `ShotService.grab()` 抓整屏 → 临时 PNG；
  3. 建窗口（全屏、无边框、Tool|StaysOnTop、不抢焦点的任务栏项），load shot.html；
  4. `loadFinished` 之后才 `show()` + `activateWindow()`，页面的 `beginSession`
     拿到的是第 2 步缓存下来的快照。

Esc 在页面里处理；这里再兜一层 `keyPressEvent`，防止 WebEngine 没拿到焦点时
Esc 失灵 —— 结果同样走 `ShotBridge.cancel()`（有标注会二次确认）。
"""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from app import logging_setup
from app.bridge.app_bridge import AppBridge
from app.bridge.shot_bridge import ShotBridge
from app.bridge.web_host import WebHost
from app.models import BridgeError, Settings
from app.service.shot_service import ShotService

log = logging_setup.get_logger("shell.overlay")

GRAB_DELAY_MS = 120
SHOW_TIMEOUT_MS = 4000
PIN_MIN_SIZE = 60


class PinWindow(QWidget):
    """贴图窗口：无边框、置顶、可拖动、双击或 Esc 关闭（T04 工具条「贴图」）。"""

    closed = Signal(str)

    def __init__(self, pin_id: str, image: QImage, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setObjectName(f"pin-{pin_id}")
        self._pin_id = pin_id
        self._drag_offset: QPoint | None = None

        self._label = QLabel(self)
        self._label.setPixmap(QPixmap.fromImage(image))
        self._label.setScaledContents(True)
        self._label.setStyleSheet("background:#0B0C0D;")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._label)

        width = max(PIN_MIN_SIZE, image.width())
        height = max(PIN_MIN_SIZE, image.height())
        # 超过屏幕 70% 就等比缩到能放下（4K 截图贴图不能撑爆屏幕）
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is not None:
            limit_w = int(screen.availableGeometry().width() * 0.7)
            limit_h = int(screen.availableGeometry().height() * 0.7)
            ratio = min(limit_w / width, limit_h / height, 1.0)
            width = max(PIN_MIN_SIZE, int(width * ratio))
            height = max(PIN_MIN_SIZE, int(height * ratio))
            origin = screen.availableGeometry()
            self.setGeometry(origin.center().x() - width // 2,
                             origin.center().y() - height // 2, width, height)
        self.setWindowTitle("乐图贴图")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

    # ------------------------------------------------------------------ 交互
    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.close()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.closed.emit(self._pin_id)
        super().closeEvent(event)


class OverlayWindow(QWidget):
    """全屏截图覆盖层。一次会话一个实例，用完销毁。"""

    finished = Signal(str)        # done / cancelled / error
    pinsChanged = Signal(str, object)

    def __init__(
        self,
        settings: Settings,
        app_bridge: AppBridge,
        trigger: str = "hotkey",
        parent: QWidget | None = None,
        service: ShotService | None = None,
        snapshot: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("ShotOverlay")
        self.setWindowTitle("乐图截图")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._settings = settings
        self._trigger = trigger
        self._snapshot = snapshot or {}
        self._app_bridge = app_bridge
        self._closed = False
        self._pins: list[PinWindow] = []

        self.bridge = ShotBridge(self, settings, self, service=service, snapshot=snapshot)
        self.host = WebHost("shot", "shot/shot.html", self)

        # 覆盖层也要 py.app：ready / 主题 / Toast / 剪贴板文本都靠它
        self.host.register_object("py.app", app_bridge)
        self.host.register_object("py.shot", self.bridge)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.host.view)

        self.bridge.closeRequested.connect(self._on_close_requested)
        self.bridge.error.connect(self._on_error)
        self.bridge.pinCreated.connect(self._on_pin_created)
        self.host.loadFailed.connect(self._on_load_failed)

        # P2-21：一次性回调改用成员 QTimer，_finish/closeEvent 里统一 stop
        self._place_timer = QTimer(self)
        self._place_timer.setSingleShot(True)
        self._place_timer.timeout.connect(self._place_and_load)
        self._show_timer = QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.timeout.connect(self._ensure_visible)

    # ------------------------------------------------------------------ 启动
    def start(self) -> None:
        """底图已经在 MainWindow 里抓好（窗口创建前），这里只负责摆位置 + 加载页面。"""
        self._place_timer.start(0)

    def _place_and_load(self) -> None:
        snapshot = self._snapshot
        if not snapshot:
            self._on_error(_json({"code": "ESHOT", "message": "没有可用的底图"}))
            return
        geometry = snapshot.get("windowRect") or {
            "x": 0, "y": 0, "w": snapshot["imageWidth"], "h": snapshot["imageHeight"],
        }
        self.setGeometry(
            QRect(
                int(geometry["x"]), int(geometry["y"]),
                max(1, int(geometry["w"])), max(1, int(geometry["h"])),
            )
        )
        # 页面加载完成后再 show，避免白闪（arch R1）
        self.host.ready.connect(self._on_page_ready)
        self.host.start()
        self._show_timer.start(SHOW_TIMEOUT_MS)

    def _on_page_ready(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.host.view.setFocus()
        log.info(
            "overlay shown geom=%dx%d scale=%.2f",
            self.width(), self.height(), self.bridge.service.scale,
        )

    def _ensure_visible(self) -> None:
        if not self.isVisible() and not self._closed:
            log.warning("overlay ready timeout, forcing show")
            self.show()

    # ------------------------------------------------------------------ 事件
    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            # 页面没拿到焦点时（比如刚 show 出来）Esc 会落在这里：转发给页面，
            # 让「有标注要二次确认」的判断始终只有 JS 一处，不出现两套规则。
            self.host.view.page().runJavaScript(
                "document.dispatchEvent(new KeyboardEvent('keydown',"
                "{key:'Escape',bubbles:true}));"
            )
            return
        super().keyPressEvent(event)

    def _on_close_requested(self, reason: str) -> None:
        self._finish(reason)

    def _on_error(self, payload: str) -> None:
        message = self._error_message(payload)
        if message:
            log.error("shot bridge error: %s", message)
            try:
                self._app_bridge.emit_toast(message, "error")
            except Exception:  # noqa: BLE001
                log.warning("failed to emit shot error toast", exc_info=True)
        # 保留 "error" 前缀兼容旧消费者，同时把详情带进 finished 参数（P2-26）
        self._finish(f"error: {message}" if message else "error")

    @staticmethod
    def _error_message(payload: str) -> str:
        """从 ShotBridge.error 的 JSON 信封里取 message（P2-26）。"""
        text = str(payload or "").strip()
        if not text:
            return ""
        try:
            data = json.loads(text)
        except ValueError:
            return text
        if isinstance(data, dict):
            return str(data.get("message") or "")
        return str(data or "")

    def _on_load_failed(self, message: str) -> None:
        log.error("shot page failed: %s", message)
        self._finish("error")

    def _finish(self, reason: str) -> None:
        if self._closed:
            return
        self._closed = True
        self._place_timer.stop()
        self._show_timer.stop()
        log.info("overlay finish reason=%s", reason)
        try:
            self.bridge.shutdown()
        except Exception:  # noqa: BLE001
            log.warning("bridge shutdown failed", exc_info=True)
        self.hide()
        self.finished.emit(reason)
        self.close()

    # ------------------------------------------------------------------ 贴图
    def _on_pin_created(self, pin_id: str, image: Any) -> None:
        try:
            qimage = image if isinstance(image, QImage) else None
            if qimage is None:
                from app.service.clipboard_service import pil_to_qimage

                qimage = pil_to_qimage(image)
            pin = PinWindow(pin_id, qimage)
            pin.closed.connect(self._on_pin_closed)
            pin.show()
            self._pins.append(pin)
            self.pinsChanged.emit(pin_id, pin)
            log.info("pin window created id=%s", pin_id)
        except Exception:  # noqa: BLE001 - 贴图失败不该阻塞截图主流程
            log.exception("pin window failed")

    def _on_pin_closed(self, pin_id: str) -> None:
        self._pins = [pin for pin in self._pins if pin.objectName() != f"pin-{pin_id}"]
        self.bridge.closePin({"pinId": pin_id})

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._closed:
            self._closed = True
            self._place_timer.stop()
            self._show_timer.stop()
            self.bridge.shutdown()
            self.finished.emit("cancelled")
        for pin in list(self._pins):
            try:
                pin.close()
            except Exception:  # noqa: BLE001
                pass
        self._pins.clear()
        super().closeEvent(event)


def _json(payload: dict[str, Any]) -> str:
    import json

    return json.dumps(payload, ensure_ascii=False)
