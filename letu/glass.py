"""乐图 LeTu — Windows 窗口材质策略（v2.6.0：DWM 亚克力按策略恢复）。

v2.5.1 为消光晕把亚克力恒关、SHADOW_PAD 置 0；v3.0 用户拍板恢复磨玻璃：
GlassPolicy 判定"开"时由本模块真正调用 ACCENT_ACRYLIC_BLURBEHIND=4 +
AABBGGRR tint + DwmExtendFrameIntoClientArea(-1)；"关"时显式发 ACCENT_DISABLED
并归零扩展边框，回到 v2.5.1 实色细边框。

DWM 调用失败 / 远程桌面 / 系统关闭透明效果时静默降级，界面照常可用。
函数入口 set_acrylic() / refresh() 的签名保持不变，调用方无需改动。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

ACCENT_DISABLED = 0
ACCENT_ACRYLIC_BLUR = 4
WCA_ACCENT_POLICY = 19


class _ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint),   # AABBGGRR
        ("AnimationId", ctypes.c_int),
    ]


class _WINCOMPATTRDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


class _MARGINS(ctypes.Structure):
    _fields_ = [("cxLeftWidth", ctypes.c_int), ("cxRightWidth", ctypes.c_int),
                ("cyTopHeight", ctypes.c_int), ("cyBottomHeight", ctypes.c_int)]


_user32 = ctypes.windll.user32
_dwmapi = ctypes.windll.dwmapi

try:
    _set_comp = _user32.SetWindowCompositionAttribute
    _set_comp.argtypes = [wintypes.HWND, ctypes.POINTER(_WINCOMPATTRDATA)]
    _set_comp.restype = wintypes.BOOL
except Exception:                                    # pragma: no cover - 老系统
    _set_comp = None

try:
    _extend = _dwmapi.DwmExtendFrameIntoClientArea
    _extend.argtypes = [wintypes.HWND, ctypes.POINTER(_MARGINS)]
    _extend.restype = ctypes.c_long
except Exception:                                    # pragma: no cover
    _extend = None


def system_supports_acrylic() -> bool:
    """系统是否允许磨玻璃：非 Windows / 远程桌面 / 关闭透明效果时返回 False。"""
    if not sys_is_windows():
        return False
    try:
        if _user32.GetSystemMetrics(0x1000):         # SM_REMOTESESSION
            return False
    except Exception:
        return False
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        value, _ = winreg.QueryValueEx(key, "EnableTransparency")
        if not int(value):
            return False
    except Exception:
        pass                                          # 读不到就当支持，静默降级兜底
    try:
        composed = ctypes.c_int(0)
        _dwmapi.DwmIsCompositionEnabled(ctypes.byref(composed))
        return bool(composed.value)
    except Exception:
        return False


def sys_is_windows() -> bool:
    import sys
    return sys.platform == "win32"


def _tint(dark: bool) -> int:
    """AABBGGRR：浅色接近白、深色接近石墨；alpha 很轻，靠 DWM 模糊出层次。"""
    return 0x70191B1D if dark else 0x70F4F5F7


def _apply_accent(hwnd: wintypes.HWND, state: int, tint: int) -> bool:
    if _set_comp is None:
        return False
    try:
        policy = _ACCENT_POLICY(state, 0, tint, 0)
        data = _WINCOMPATTRDATA(
            WCA_ACCENT_POLICY,
            ctypes.cast(ctypes.byref(policy), ctypes.c_void_p),
            ctypes.sizeof(policy),
        )
        return bool(_set_comp(hwnd, ctypes.byref(data)))
    except Exception:
        return False


def set_acrylic(win, enabled: bool = False, dark: bool = False) -> bool:
    """按开关真开 / 真关 DWM 材质；失败静默降级。"""
    try:
        hwnd = wintypes.HWND(int(win.winId()))
    except Exception:
        return False
    try:
        if _extend is not None:
            if enabled:
                margin = _MARGINS(-1, -1, -1, -1)
            else:
                margin = _MARGINS(0, 0, 0, 0)
            _extend(hwnd, ctypes.byref(margin))
    except Exception:
        pass
    state = ACCENT_ACRYLIC_BLUR if enabled else ACCENT_DISABLED
    return _apply_accent(hwnd, state, _tint(dark) if enabled else 0)


def refresh(win, enabled: bool = False, dark: bool = False) -> bool:
    """兼容旧调用方：签名不变，行为跟 set_acrylic 一致。"""
    return set_acrylic(win, enabled, dark)


def paint_window_shadow(painter, rect, policy) -> None:
    """自绘淡阴影（峰值 alpha 来自 GlassPolicy），只在玻璃态启用。"""
    if not policy.shadow_pad or not policy.peak_alpha:
        return
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor

    pad = int(policy.shadow_pad)
    painter.setRenderHint(painter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    box = QRectF(rect)
    for i in range(pad, 0, -1):
        alpha = int(policy.peak_alpha * (1 - i / pad) ** 2 + 2)
        painter.setBrush(QColor(0, 0, 0, min(255, alpha)))
        grow = i * 0.72
        painter.drawRoundedRect(box.adjusted(-grow, -grow + 1, grow, grow + 2),
                                8 + grow, 8 + grow)


__all__ = ["ACCENT_DISABLED", "ACCENT_ACRYLIC_BLUR", "system_supports_acrylic",
           "set_acrylic", "refresh", "paint_window_shadow"]
