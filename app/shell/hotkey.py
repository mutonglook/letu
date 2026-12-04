"""全局快捷键：ctypes 调 user32 的 RegisterHotKey / UnregisterHotKey（arch §2.2）。

做法与取舍：
  * `RegisterHotKey(None, id, mods, vk)` + `QAbstractNativeEventFilter` 收
    `WM_HOTKEY`（hWnd=NULL 时消息进线程队列，Qt 的事件过滤器能看到）。
    比建一只隐藏 message-only 窗口简单，也不需要自转消息循环。
  * 组合键字符串解析与前端一致：`Ctrl+Shift+S`、`Left|Right`（多组合）、`0`。
  * 注册失败（被别的程序占用）不抛异常，回报 `False` 并记日志 —— 设置页
    要能提示「该快捷键已被占用」，不能让截图功能把应用带崩。
  * 退出时 `unregister_all()`，`closeEvent` 里必须调（T04 验收 1：不留驻留钩子）。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Callable, Iterable

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

from app import logging_setup

log = logging_setup.get_logger("shell.hotkey")

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

MODS = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "alt": MOD_ALT,
    "win": MOD_WIN,
    "meta": MOD_WIN,
    "cmd": MOD_WIN,
}

# 主键 → 虚拟键码
VK_NAMES: dict[str, int] = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "shift": 0x10, "ctrl": 0x11, "alt": 0x12, "pause": 0x13, "capslock": 0x14,
    "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "insert": 0x2D, "delete": 0x2E, "del": 0x2E,
    "numlock": 0x90, "scrolllock": 0x91,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF,
    "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}
for _letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    VK_NAMES[_letter.lower()] = ord(_letter)
for _digit in "0123456789":
    VK_NAMES[_digit] = ord(_digit)
for _index in range(1, 25):
    VK_NAMES[f"f{_index}"] = 0x6F + _index  # F1=0x70


def _user32_api():
    """非 Windows（或无 windll）时返回 None，让全局热键安全降级（P2-22）。"""
    if sys.platform != "win32":
        return None
    try:
        return ctypes.windll.user32
    except (AttributeError, OSError):
        return None


def parse_combo(combo: str) -> tuple[int, int] | None:
    """`Ctrl+Shift+S` → (mods, vk)；无法解析返回 None。"""
    text = str(combo or "").strip()
    if not text:
        return None
    mods = 0
    main = ""
    for part in text.split("+"):
        token = part.strip()
        if not token:
            continue
        low = token.lower()
        if low in MODS:
            mods |= MODS[low]
        else:
            main = low
    if not main:
        return None
    if main in VK_NAMES:
        return mods, VK_NAMES[main]
    if len(main) == 1:
        upper = main.upper()
        if upper.isalnum():
            return mods, ord(upper)
    return None


def split_combos(value: str) -> list[str]:
    """`Left|Right` → ['Left', 'Right']。"""
    return [part.strip() for part in str(value or "").split("|") if part.strip()]


class HotkeyManager(QObject, QAbstractNativeEventFilter):
    """一个 action 可以绑多个组合键（Left|Right）。"""

    triggered = Signal(str)          # action 名字：screenshot / open / prevNext / fitWindow

    def __init__(self, parent: QObject | None = None) -> None:
        QObject.__init__(self, parent)
        QAbstractNativeEventFilter.__init__(self)
        self._user32 = _user32_api()
        self._registry: dict[int, str] = {}   # hotkey id -> action
        self._next_id = 0xA100
        self._installed = False
        self._filter: Callable[[str, int, int], bool] | None = None
        self._app = None

    # ------------------------------------------------------------------ 注册
    def _install_filter(self) -> None:
        if self._installed:
            return
        from PySide6.QtWidgets import QApplication

        self._app = QApplication.instance()
        if self._app is None:
            return
        self._app.installNativeEventFilter(self)
        self._installed = True

    def register(self, action: str, combo_value: str) -> dict[str, bool]:
        """注册一个 action 的全部组合键；返回 {组合键: 成功与否}。"""
        combos = split_combos(combo_value)
        if self._user32 is None:
            # 非 Windows：不构造 windll，直接回报失败，调用方照常记录日志（P2-22）
            log.warning("global hotkeys unavailable on platform %s", sys.platform)
            return {combo: False for combo in combos}
        self._install_filter()
        results: dict[str, bool] = {}
        for combo in combos:
            parsed = parse_combo(combo)
            if parsed is None:
                log.warning("hotkey parse failed: action=%s combo=%s", action, combo)
                results[combo] = False
                continue
            mods, vk = parsed
            hotkey_id = self._next_id
            self._next_id += 1
            ok = bool(
                self._user32.RegisterHotKey(None, hotkey_id, mods | MOD_NOREPEAT, vk)
            )
            if ok:
                self._registry[hotkey_id] = action
                log.info("hotkey registered action=%s combo=%s id=%#x", action, combo, hotkey_id)
            else:
                log.warning("hotkey register failed action=%s combo=%s", action, combo)
            results[combo] = ok
        return results

    def unregister_all(self) -> None:
        if self._user32 is not None:
            for hotkey_id in list(self._registry):
                try:
                    self._user32.UnregisterHotKey(None, hotkey_id)
                except Exception:  # noqa: BLE001 - 退出路径绝不再抛
                    pass
                self._registry.pop(hotkey_id, None)
        if self._installed and self._app is not None:
            try:
                self._app.removeNativeEventFilter(self)
            except Exception:  # noqa: BLE001
                pass
        self._installed = False
        log.info("hotkey unregistered all")

    def rebind(self, mapping: dict[str, str]) -> dict[str, object]:
        """按设置重新绑定全部快捷键（设置页改键后调用）。"""
        self.unregister_all()
        report: dict[str, object] = {}
        for action, combo in mapping.items():
            if str(combo or "").strip():
                report[action] = self.register(action, combo)
        return report

    def registered_count(self) -> int:
        return len(self._registry)

    # -------------------------------------------------------------- 事件过滤
    def nativeEventFilter(self, event_type, message):  # noqa: N802 - Qt 命名
        try:
            if bytes(event_type) == b"windows_generic_MSG":
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    action = self._registry.get(int(msg.wParam))
                    if action:
                        log.info("hotkey fired action=%s", action)
                        self.triggered.emit(action)
                        return True, 0
        except Exception:  # noqa: BLE001 - 过滤器里任何异常都会拖垮整个循环
            log.warning("hotkey filter error", exc_info=True)
        return False, 0


def describe(combo_value: str) -> str:
    """给日志/自检用的人类可读描述。"""
    parts: list[str] = []
    for combo in split_combos(combo_value):
        parsed = parse_combo(combo)
        parts.append(f"{combo}→{parsed}" if parsed else f"{combo}→INVALID")
    return ", ".join(parts) if parts else "—"


def iter_vk(keys: Iterable[str]) -> dict[str, int]:
    """自检辅助：批量解析。"""
    out: dict[str, int] = {}
    for key in keys:
        parsed = parse_combo(key)
        if parsed:
            out[key] = parsed[1]
    return out
