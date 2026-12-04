"""无边框窗口：DWM 圆角 + 系统级拖动/缩放 + 最大化溢出修正。

设计要点（arch R2）：
  * 用 Qt6 原生 `startSystemMove()` / `startSystemResize(edges)`，**不手写 move**，
    这样 Aero Snap、双击标题栏、边缘缩放手感都是系统的。
  * `WM_NCCALCSIZE` 返回 0，让客户区铺满整个窗口 → 最大化不再多出 8px 溢出。
  * `DwmSetWindowAttribute` 设圆角偏好 + 边框色 + 深色沉浸模式。
  * 不设 WA_TranslucentBackground（会丢 DWM 阴影与 Snap），圆角由 DWM 负责。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QEvent, QMargins, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QMainWindow

from app import config, logging_setup

log = logging_setup.get_logger("shell.frameless")

WM_NCCALCSIZE = 0x0083
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2

_EDGE_FLAGS = {
    "left": 0x1,    # Qt.LeftEdge
    "top": 0x2,     # Qt.TopEdge
    "right": 0x4,   # Qt.RightEdge
    "bottom": 0x8,  # Qt.BottomEdge
}


class _MSG(ctypes.Structure):
    """Win32 MSG 结构（x64 对齐由 ctypes 自动处理）。"""

    _fields_ = [
        ("hWnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", wintypes.DWORD),
        ("pt_x", wintypes.LONG),
        ("pt_y", wintypes.LONG),
        ("lPrivate", wintypes.DWORD),
    ]


def _dwm_api():
    if sys.platform != "win32":
        return None
    try:
        return ctypes.windll.dwmapi
    except (AttributeError, OSError):
        return None


class FramelessWindow(QMainWindow):
    """所有原生窗口的基类。"""

    stateChanged = Signal(str)  # normal | maximized | fullscreen

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowMinMaxButtonsHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setContentsMargins(QMargins(0, 0, 0, 0))
        self.setMinimumSize(config.VIEWER_MIN_W, config.VIEWER_MIN_H)
        self._dwm_applied = False
        self._restore_geometry = None

    # ------------------------------------------------------------------ DWM
    def _hwnd(self) -> int:
        try:
            return int(self.winId())
        except (RuntimeError, TypeError):
            return 0

    def _apply_dwm(self) -> None:
        hwnd = self._hwnd()
        if not hwnd:
            return
        api = _dwm_api()
        if api is None:
            return
        corner = ctypes.c_int(DWMWCP_ROUND)
        api.DwmSetWindowAttribute(
            hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(corner), ctypes.sizeof(corner)
        )
        dark = ctypes.c_int(1)
        api.DwmSetWindowAttribute(
            hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark), ctypes.sizeof(dark)
        )
        # 边框色 = --bg #17191B（COLORREF 为 0x00BBGGRR）
        border = ctypes.c_int(0x001B1917)
        api.DwmSetWindowAttribute(
            hwnd, DWMWA_BORDER_COLOR, ctypes.byref(border), ctypes.sizeof(border)
        )
        self._dwm_applied = True

    def set_dwm_corner(self, rounded: bool) -> None:
        hwnd = self._hwnd()
        api = _dwm_api()
        if not hwnd or api is None:
            return
        value = ctypes.c_int(DWMWCP_ROUND if rounded else DWMWCP_DONOTROUND)
        api.DwmSetWindowAttribute(
            hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(value), ctypes.sizeof(value)
        )

    # ------------------------------------------------------- native events
    def nativeEvent(self, event_type, message):  # noqa: N802 (Qt 命名)
        if sys.platform == "win32":
            try:
                msg = _MSG.from_address(int(message))
            except (TypeError, ValueError):
                return super().nativeEvent(event_type, message)
            if msg.message == WM_NCCALCSIZE and msg.wParam:
                # 去掉无边框窗口的隐形边框，最大化不再溢出 8px
                return True, 0
        return super().nativeEvent(event_type, message)

    # ------------------------------------------------------------- 生命周期
    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if not self._dwm_applied:
            self._apply_dwm()

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.setContentsMargins(QMargins(0, 0, 0, 0))
            state = self.window_state_name()
            # 最大化可能重置最小尺寸，这里重新压回去
            route = getattr(self, "current_route", "viewer")
            from app.shell import window_state as wstate

            self.setMinimumSize(*wstate.min_size(route))
            self.stateChanged.emit(state)
            self._apply_dwm()

    def window_state_name(self) -> str:
        if self.isFullScreen():
            return "fullscreen"
        if self.isMaximized():
            return "maximized"
        return "normal"

    # --------------------------------------------------------- 系统拖动/缩放
    def begin_system_move(self) -> bool:
        """标题栏拖动。必须在鼠标按下后调用。"""
        handle = self.windowHandle()
        if handle is None:
            return False
        return bool(handle.startSystemMove())

    def begin_system_resize(self, edges: str) -> bool:
        """边缘缩放。edges 是 left/top/right/bottom 的逗号组合。"""
        handle = self.windowHandle()
        if handle is None:
            return False
        value = 0
        for token in str(edges or "").split(","):
            value |= _EDGE_FLAGS.get(token.strip(), 0)
        if not value:
            return False
        if self.isMaximized() or self.isFullScreen():
            return False
        return bool(handle.startSystemResize(Qt.Edge(value)))

    # ------------------------------------------------------------ 窗口控制
    def toggle_maximize(self) -> str:
        if self.isFullScreen():
            self.setWindowState(
                self.windowState() & ~Qt.WindowState.WindowFullScreen
                | Qt.WindowState.WindowMaximized
            )
        elif self.isMaximized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMaximized)
        else:
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)
        return self.window_state_name()

    def set_fullscreen_state(self, on: bool) -> str:
        if on:
            if not self.isFullScreen():
                self._restore_geometry = self.geometry()
                self.showFullScreen()
        else:
            if self.isFullScreen():
                self.showNormal()
                if self._restore_geometry is not None:
                    self.setGeometry(self._restore_geometry)
                    self._restore_geometry = None
        return self.window_state_name()

    def screen_dpr(self) -> float:
        handle = self.windowHandle()
        screen = handle.screen() if handle is not None else QGuiApplication.primaryScreen()
        if screen is None:
            return 1.0
        return float(screen.devicePixelRatio() or 1.0)

    def screen_name(self) -> str:
        handle = self.windowHandle()
        screen = handle.screen() if handle is not None else QGuiApplication.primaryScreen()
        return screen.name() if screen is not None else ""
