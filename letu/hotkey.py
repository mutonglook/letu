"""全局快捷键 —— 基于 Win32 RegisterHotKey，不需要键盘钩子、不需要管理员权限。

为什么不选用第三方 keyboard 库：钩子方案在部分安全软件/远程桌面下被拦截，
且需要提权；RegisterHotKey 是系统级正规入口，稳定得多。代价是只能注册
"组合键"（不能单独一个键），对截图工具来说完全够用。
"""
from __future__ import annotations

import ctypes
import traceback
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 0x0001, 0x0002, 0x0004, 0x0008
MOD_NOREPEAT = 0x4000

VK_MAP = {
    "BACKSPACE": 0x08, "TAB": 0x09, "ENTER": 0x0D, "RETURN": 0x0D, "ESC": 0x1B, "ESCAPE": 0x1B,
    "SPACE": 0x20, "PAGEUP": 0x21, "PAGEDOWN": 0x22, "END": 0x23, "HOME": 0x24,
    "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27, "DOWN": 0x28,
    "INSERT": 0x2D, "DELETE": 0x2E, "DEL": 0x2E,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC,
    ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
}
VK_MAP.update({f"F{i}": 0x6F + i for i in range(1, 25)})


def parse_sequence(seq: str) -> tuple[int, int] | None:
    """把 'Ctrl+Alt+A' 解析成 (modifiers, vk)。解析失败返回 None。"""
    if not seq:
        return None
    mods = 0
    key = ""
    for part in seq.replace(" ", "").split("+"):
        low = part.lower()
        if low in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif low == "alt":
            mods |= MOD_ALT
        elif low == "shift":
            mods |= MOD_SHIFT
        elif low in ("win", "meta", "super"):
            mods |= MOD_WIN
        else:
            key = part.upper()
    if not key or not mods:
        return None
    if key in VK_MAP:
        vk = VK_MAP[key]
    elif len(key) == 1 and (key.isalnum()):
        vk = ord(key)
    else:
        return None
    return mods, vk


class HotkeyManager(QObject, QAbstractNativeEventFilter):
    """注册/撤销全局快捷键，触发时发出 activated(action_id)。"""

    activated = Signal(str)
    failed = Signal(str)  # 注册失败的动作名（多为被其他软件占用）

    def __init__(self, parent: QObject | None = None):
        QObject.__init__(self, parent)
        QAbstractNativeEventFilter.__init__(self)
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        # 64 位下 HWND/UINT 必须声明，否则默认按 c_int 传递
        self._user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int,
                                                wintypes.UINT, wintypes.UINT]
        self._user32.RegisterHotKey.restype = wintypes.BOOL
        self._user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self._user32.UnregisterHotKey.restype = wintypes.BOOL
        self._registered: dict[int, str] = {}
        self._combos: dict[tuple[int, int], str] = {}
        self._next_id = 0xA100

    def install(self, app) -> None:
        app.installNativeEventFilter(self)

    def register_all(self, mapping: dict[str, str]) -> dict[str, bool]:
        """mapping: action_id -> 快捷键字符串。返回每个动作是否注册成功。"""
        self.unregister_all()
        result: dict[str, bool] = {}
        for action, seq in mapping.items():
            if not seq:
                continue          # 留空 = 这个动作不绑快捷键，不算失败
            ok = self.register(action, seq)
            result[action] = ok
            if not ok:
                self.failed.emit(f"{action} ({seq})")
        return result

    def register(self, action: str, seq: str) -> bool:
        parsed = parse_sequence(seq)
        if not parsed:
            return False
        mods, vk = parsed
        # 同一组合不能注册两次：Win32 会直接拒绝，以前还要白跑 1024 个 id，
        # 用户看到的提示却是"被别的软件占用"，误导排查方向。
        if (mods, vk) in self._combos:
            return False
        hwnd = None  # 线程级注册：线程消息循环收到 WM_HOTKEY
        for hid in list(range(0xB000, 0xB400)):
            if hid in self._registered:
                continue
            if self._user32.RegisterHotKey(hwnd, hid, mods | MOD_NOREPEAT, vk):
                self._registered[hid] = action
                self._combos[(mods, vk)] = action
                return True
        return False

    def unregister_all(self) -> None:
        for hid in list(self._registered):
            try:
                self._user32.UnregisterHotKey(None, hid)
            except Exception:
                pass
        self._registered.clear()
        self._combos.clear()

    # ---------- Qt 原生事件过滤 ----------
    def nativeEventFilter(self, event_type, message):  # noqa: N802 (Qt 命名)
        try:
            if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
                if msg.message == WM_HOTKEY:
                    action = self._registered.get(int(msg.wParam))
                    if action:
                        self.activated.emit(action)
        except Exception:
            # 以前全吞：按下快捷键后任何异常都表现为"完全没反应、也无日志"
            traceback.print_exc()
        return False, 0
