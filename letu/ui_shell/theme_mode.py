"""乐图 LeTu — "跟随系统 / 浅色 / 深色"三档主题解析。

Windows 用 HKCU\\...\\Themes\\Personalize\\AppsUseLightTheme 判断系统深浅色；
QTimer 轮询 2 秒，发现变化才发信号（切主题只重建 QSS 与图标，控件不重建）。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal

from .. import theme
from .contracts import SYSTEM_WATCH_MS


class ThemeModeResolver(QObject):
    """系统主题解析与监听。"""

    changed = Signal(str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._timer: QTimer | None = None
        self._last = self.system_mode()

    @staticmethod
    def system_mode() -> str:
        """返回 light / dark；读不到注册表时回落 light。"""
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) else "dark"
        except Exception:
            return "light"

    @classmethod
    def effective(cls, configured: str | None) -> str:
        """system → 当前系统模式；旧配置 light/dark 原样有效。"""
        mode = (configured or "light").lower()
        return cls.system_mode() if mode == "system" else theme.resolve(mode).mode

    def watch(self, parent: QObject | None = None) -> None:
        """启动轮询；重复调用不会叠多个定时器。"""
        if self._timer is not None:
            return
        self._timer = QTimer(parent or self)
        self._timer.setInterval(SYSTEM_WATCH_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def stop(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    def _poll(self) -> None:
        mode = self.system_mode()
        if mode != self._last:
            self._last = mode
            self.changed.emit(mode)


__all__ = ["ThemeModeResolver"]
