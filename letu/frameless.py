"""乐图 LeTu — 无边框窗口基类（实色边框 / 圆角 / 命中测试）。

为什么用 `WM_NCHITTEST` 而不是自己写鼠标拖拽：
- 自己算拖拽只能实现"移动"，做不到贴边分屏（Aero Snap）、双击最大化、
  多显示器跨屏拖动这些系统级行为，手感一眼就能看出是"假的"。
- 把边界区域和标题栏区域如实告诉 Windows，剩下的交给系统，
  窗口行为就与资源管理器、照片应用完全一致。

v2.5.1 去掉「窗口外圈的光晕」：
旧版在窗口四周留 10px 透明区，叠 10 层半透明圆角矩形画阴影，再让 DWM
亚克力把整块客户区糊成一层暖白薄雾（glass.py 的 `0x70F4F5F7`）。三者叠在
浅色 / 蓝色壁纸上就是截图里那圈发白的晕，而且每帧都要做整窗 alpha 合成 +
桌面模糊，拖窗口、移鼠标都掉帧。现在改成：

    - 不留透明阴影带（SHADOW_PAD = 0），顶层窗口完全不画投影；
    - `#panel` 用实色背景 + 一条 1px 实色细边框，圆角仍是 8px；
    - DWM 亚克力永久关闭（见 glass.py）。

结构（留白为 0 时 wrap / panel 与窗口等大）：

    QMainWindow / QDialog  (透明，只为让 #panel 的四角透出桌面)
      └── wrap
            └── panel     (#panel，QSS 画实色圆角面板 + 1px 边框)
                  └── 业务内容 → self.panel_layout

最大化 / 全屏时把圆角拉平、边框去掉——和 Windows 11 照片应用一致。
`draw_shadow()` 仍保留给截图标注等**浮层**用，顶层窗口不再调用。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QEvent, QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtCore import QSize
from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QAbstractSpinBox,
                               QComboBox, QDialog, QLineEdit, QMainWindow,
                               QScrollBar, QTabBar, QTextEdit, QVBoxLayout, QWidget)

WM_NCHITTEST = 0x0084

HTCLIENT, HTCAPTION = 1, 2
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT = 10, 11, 12, 13, 14
HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT = 15, 16, 17

HIT_BORDER = 7          # 边界可拖拽的像素宽度（从窗口边缘往内算）
# 兼容常量：v2.5.1 的实色外壳口径仍在，旧测试与旧调用方按 0 判断。
# v3.0 的玻璃态留白由 GlassPolicy 决定（SHADOW_PAD_V3=10），实例 SHADOW
# 只在显式开启 v3 外壳（resync_shell）后才变成 10。
SHADOW_PAD = 0
RADIUS = 8              # 面板圆角（Fluent 的窗体贴角）
# 带外壳的顶层窗口（FramelessWindow / FramelessDialog）标题栏只在顶部；
# WM_NCHITTEST 每次鼠标移动都来一次，超出这个高度就不用再 childAt + 父链
# 遍历了。截图标注等纯 _FramelessMixin 浮层没有外壳、工具条可能贴在屏幕
# 底部，不能套这条捷径（见 _is_title_area）。
_TITLE_MAX_Y = 96

# Win32 置顶切换：某些常驻置顶的第三方窗口（游戏 / 悬浮球）会把主窗盖住，
# 用户看到工具条却点不动。给一个自救开关，必要时把主窗抬进 TOPMOST 组。
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, wintypes.UINT]
_user32.SetWindowPos.restype = wintypes.BOOL
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowLongW.restype = ctypes.c_long
_HWND_TOPMOST = wintypes.HWND(-1)
_HWND_NOTOPMOST = wintypes.HWND(-2)
_SWP = 0x0001 | 0x0002 | 0x0010        # NOSIZE | NOMOVE | NOACTIVATE
_WS_EX_TOPMOST = 0x00000008


def set_topmost(win: QWidget, on: bool) -> bool:
    """把 Qt 顶层窗口放进 / 拿出系统置顶组（不改变窗口大小和焦点）。"""
    try:
        hwnd = wintypes.HWND(int(win.winId()))
        return bool(_user32.SetWindowPos(
            hwnd, _HWND_TOPMOST if on else _HWND_NOTOPMOST,
            0, 0, 0, 0, _SWP))
    except Exception:
        return False


def is_topmost(win: QWidget) -> bool:
    try:
        ex = _user32.GetWindowLongW(wintypes.HWND(int(win.winId())), -20)
        return bool(ex & _WS_EX_TOPMOST)
    except Exception:
        return False

# 标题栏区域里的交互控件。WM_NCHITTEST 一旦把这些点判成 HTCAPTION，
# Windows 会把整次按下/抬起当成"拖窗口"，Qt 里的按钮永远收不到 clicked。
# 历史 bug：截图标注工具条整条被标成 nativeTitle，结果所有工具按钮
# （画笔、颜色、另存、完成…）看起来都在，点下去却毫无反应。
_INTERACTIVE = (QAbstractButton, QLineEdit, QTextEdit, QComboBox,
                QAbstractSlider, QAbstractSpinBox, QTabBar, QScrollBar)


def _msg_point(lparam: int) -> QPoint:
    """从 lParam 里取出屏幕坐标（低 16 位 x、高 16 位 y，均为有符号）。"""
    x = ctypes.c_short(lparam & 0xFFFF).value
    y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
    return QPoint(x, y)


def draw_shadow(p: QPainter, rect: QRectF, radius: float = RADIUS,
                strength: float = 1.0, pad: int = 10) -> None:
    """在 rect 外侧叠出柔和投影（v2.5.1 起只给截图标注等**浮层**用）。

    顶层窗口已经完全不画投影了——那圈灰白晕就是用户要去掉的东西。
    这里把阴影宽度改成函数参数，不再共用窗口外壳的 SHADOW_PAD，
    否则把窗口留白设成 0 会连浮层的淡阴影一起弄丢。

    Fluent 的阴影非常淡（几乎是"贴着桌面"的一层灰），早期峰值 32 alpha
    会糊成一圈黑边，看着脏。现在峰值 14；strength 留给少数需要强调的浮层。
    """
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(pad, 0, -1):
        alpha = int((14 * (1 - i / pad) ** 2 + 2) * strength)
        if alpha <= 0:
            continue
        p.setBrush(QColor(0, 0, 0, alpha))
        grow = i * 0.72
        # 往下偏 1px，模拟光源在上方
        p.drawRoundedRect(rect.adjusted(-grow, -grow + 1, grow, grow + 2),
                          radius + grow, radius + grow)


class _FramelessMixin:
    """给 QMainWindow / QDialog 补上无边框命中测试 + 阴影外壳。"""

    _resizable = True
    _title_prop = "nativeTitle"
    SHADOW = 0          # 没有阴影外壳的窗口（如浮窗）按 0 处理

    # 子类可覆盖：返回 False 表示该点不算标题栏（例如按钮区域）
    def _is_title_area(self, local: QPoint) -> bool:
        # WM_NCHITTEST 是鼠标移动时最高频的回调。带外壳的窗口标题栏只在
        # 顶部，画布区 / 底栏直接返回，省掉每次 childAt + 整条父链查询。
        # 无外壳的浮层（截图标注工具条）跳过这条捷径，否则整条工具条会
        # 被判成客户区、拖不动。
        if hasattr(self, "panel") and local.y() > _TITLE_MAX_Y:
            return False
        w: QWidget | None = self.childAt(local)
        while w is not None and w is not self:
            # 只要命中链上有可交互控件，就必须交回 Qt 处理鼠标事件
            if isinstance(w, _INTERACTIVE) or w.property("nativeTitleButton"):
                return False
            if w.property(self._title_prop):
                return True
            w = w.parentWidget()
        return False

    # 边缘方向 → (WM_NCHITTEST 值, Qt.Edge)。两处共用同一套判定，避免
    # 「光标显示能拉伸、按下去却拖不动」这类半吊子手感。
    _EDGES = {
        "tl": (HTTOPLEFT, Qt.Edge.LeftEdge | Qt.Edge.TopEdge),
        "tr": (HTTOPRIGHT, Qt.Edge.RightEdge | Qt.Edge.TopEdge),
        "bl": (HTBOTTOMLEFT, Qt.Edge.LeftEdge | Qt.Edge.BottomEdge),
        "br": (HTBOTTOMRIGHT, Qt.Edge.RightEdge | Qt.Edge.BottomEdge),
        "l": (HTLEFT, Qt.Edge.LeftEdge),
        "r": (HTRIGHT, Qt.Edge.RightEdge),
        "t": (HTTOP, Qt.Edge.TopEdge),
        "b": (HTBOTTOM, Qt.Edge.BottomEdge),
    }

    def _edge_at(self, pos: QPoint) -> str:
        """返回鼠标所在的缩放边（'' 表示不在边缘）。坐标是窗口本地坐标。"""
        if not self._resizable or self.isMaximized() or self.isFullScreen():
            return ""
        b = HIT_BORDER + self.SHADOW
        w, h = self.width(), self.height()
        left, right = pos.x() < b, pos.x() >= w - b
        top, bottom = pos.y() < b, pos.y() >= h - b
        if top and left:
            return "tl"
        if top and right:
            return "tr"
        if bottom and left:
            return "bl"
        if bottom and right:
            return "br"
        if left:
            return "l"
        if right:
            return "r"
        if top:
            return "t"
        if bottom:
            return "b"
        return ""

    def _hit_test(self, screen_pos: QPoint) -> int:
        pos = self.mapFromGlobal(screen_pos)
        edge = self._edge_at(pos)
        if edge:
            return self._EDGES[edge][0]
        if self._is_title_area(pos):
            return HTCAPTION
        return HTCLIENT

    # --- 兜底：如果 Qt 收到了边缘上的鼠标事件（而不是被 Windows 按 NC 区处理），
    #     用 Qt 官方的 startSystemResize 拉起系统缩放循环，同样支持贴边分屏。
    def mouseMoveEvent(self, e):        # noqa: N802
        try:
            edge = self._edge_at(e.position().toPoint())
            cur = {
                "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
                "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
                "tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
            }.get(edge)
            # v2.5.1：旧版每收到一个 mouseMoveEvent 就 setCursor/unsetCursor。
            # 在分层透明窗口上一次 setCursor 就是一轮光标重设 + 潜在整窗重绘，
            # 鼠标每移 1px 来一次，界面就是这么被拖卡的。只在形状真变化时动。
            state = (cur is not None, cur)
            if getattr(self, "_edge_cursor", None) != state:
                if cur is not None:
                    self.setCursor(cur)
                else:
                    self.unsetCursor()
                self._edge_cursor = state
        except Exception:
            pass
        return super().mouseMoveEvent(e)

    def mousePressEvent(self, e):       # noqa: N802
        try:
            edge = self._edge_at(e.position().toPoint())
            if edge and e.button() == Qt.MouseButton.LeftButton:
                win = self.windowHandle()
                if win is not None and hasattr(win, "startSystemResize"):
                    if win.startSystemResize(self._EDGES[edge][1]):
                        e.accept()
                        return
        except Exception:
            pass
        return super().mousePressEvent(e)

    def leaveEvent(self, e):            # noqa: N802
        self.unsetCursor()
        self._edge_cursor = (False, None)
        return super().leaveEvent(e)

    def nativeEvent(self, event_type, message):   # noqa: N802 (Qt 命名)
        try:
            if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
                if msg.message == WM_NCHITTEST:
                    hit = self._hit_test(_msg_point(int(msg.lParam)))
                    # HTCLIENT 交回 Qt 自己处理（否则控件收不到鼠标事件）
                    if hit != HTCLIENT:
                        return True, hit
        except Exception:
            pass
        return super().nativeEvent(event_type, message)


class _ShadowShell:
    """给顶层窗口装一层"实色圆角面板 + 1px 细边框"的外壳（名字沿用历史）。"""

    SHADOW = SHADOW_PAD
    RADIUS = RADIUS
    _resizable = True

    def _build_shell(self):
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._wrap = QWidget(self)
        self._wrap.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._wrap_layout = QVBoxLayout(self._wrap)
        m = self.SHADOW
        self._wrap_layout.setContentsMargins(m, m, m, m)
        self._wrap_layout.setSpacing(0)

        self.panel = QWidget(self._wrap)
        self.panel.setObjectName("panel")
        self._wrap_layout.addWidget(self.panel)
        self.panel_layout = QVBoxLayout(self.panel)
        self.panel_layout.setContentsMargins(0, 0, 0, 0)
        self.panel_layout.setSpacing(0)
        self._shadow_on = False      # 默认实色；玻璃态由 resync_shell() 打开
        self._shell_v3 = False       # v3 外壳激活标记（main.py 正常启动时置位）
        self._glass_policy = None    # GlassPolicy，按需解析
        self._edge_cursor = (False, None)
        # v2.5.1：只给顶层窗口开鼠标跟踪，用于边缘缩放光标的兜底反馈。
        # wrap / panel 两层原先也开着，等于每个 mouseMove 多投递两轮事件；
        # 命中缩放的主路径是 nativeEvent 的 WM_NCHITTEST，不需要它们。
        self.setMouseTracking(True)

    @property
    def body_layout(self) -> QVBoxLayout:
        """业务内容往这里加。"""
        return self.panel_layout

    def _sync_glass(self):
        """按当前策略刷新 DWM 材质；失败静默降级。"""
        from .ui_shell.contracts import GlassPolicy
        from . import glass

        if self._glass_policy is None:
            self._glass_policy = GlassPolicy()
        enabled = bool(self._shell_v3 and self._glass_policy.enabled)
        try:
            from .config import settings
            dark = getattr(settings, "theme", "light") == "dark"
        except Exception:
            dark = False
        try:
            glass.refresh(self, enabled, dark)
        except Exception:
            pass

    def resync_shell(self, enabled: bool | None = None):
        """设置里切换磨玻璃 / 主题后热切换所有顶层窗（含设置/结果/截图窗）。

        enabled=None 时读 settings.glass；最大化/全屏永远回落实色。
        """
        from .config import settings
        from .ui_shell.contracts import GlassPolicy

        if enabled is None:
            enabled = bool(getattr(settings, "glass", True))
        self._shell_v3 = bool(enabled)
        full = self.isMaximized() or self.isFullScreen()
        self._glass_policy = GlassPolicy.from_settings(bool(enabled), full)
        self.SHADOW = self._glass_policy.shadow_pad
        self._sync_shadow()

        from . import theme
        panel_qss = theme.panel_qss(theme.current(), self._glass_policy)
        try:
            self.panel.setStyleSheet(panel_qss)
        except Exception:
            pass
        self._sync_glass()

    def paintEvent(self, e):            # noqa: N802
        """玻璃态自绘淡阴影（峰值 14，四周 10px 透明边）。"""
        super().paintEvent(e)
        if not self._shadow_on or self._glass_policy is None:
            return
        try:
            from . import glass
            pad = self._glass_policy.shadow_pad
            painter = QPainter(self)
            glass.paint_window_shadow(
                painter, self.rect().adjusted(pad, pad, -pad, -pad),
                self._glass_policy)
            painter.end()
        except Exception:
            pass

    def showEvent(self, e):             # noqa: N802
        super().showEvent(e)
        # winId() 要等窗口真正 show 之后才是最终句柄
        QTimer.singleShot(60, self._sync_glass)

    def changeEvent(self, e):           # noqa: N802
        super().changeEvent(e)
        if e.type() == QEvent.Type.WindowStateChange and hasattr(self, "_wrap_layout"):
            self._sync_shadow()
            QTimer.singleShot(0, self._sync_glass)

    def _sync_shadow(self):
        """最大化 / 全屏时收平圆角与阴影；实色态完全不留透明带。"""
        full = self.isMaximized() or self.isFullScreen()
        want = self._glass_policy.shadow_pad if (self._shell_v3 and not full
                                                 and self._glass_policy is not None) else 0
        margins = self._wrap_layout.contentsMargins()
        if (margins.left(), margins.top(), margins.right(), margins.bottom()) != \
                (want, want, want, want):
            self._wrap_layout.setContentsMargins(want, want, want, want)
        if self.panel.property("flat") != full:
            self.panel.setProperty("flat", full)
            self.panel.style().unpolish(self.panel)
            self.panel.style().polish(self.panel)
        self._shadow_on = want > 0


class FramelessWindow(_ShadowShell, _FramelessMixin, QMainWindow):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Window
                            | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowMinMaxButtonsHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self._build_shell()
        super().setCentralWidget(self._wrap)

    # v2.5.1：顶层窗口不再自绘投影，paintEvent 交回 Qt 默认实现（只画透明底）。
    # 8px 圆角 + 1px 实色边框由 QSS #panel 完成，拖动时不再逐帧叠 10 层圆角。
    # changeEvent / showEvent 由 _ShadowShell 统一处理（边框状态 + 关闭 DWM 亚克力）


class FramelessDialog(_ShadowShell, _FramelessMixin, QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog
                            | Qt.WindowType.FramelessWindowHint)
        # 默认非模态：设置窗要能边改边看主窗效果。
        # 需要模态的调用方（ExifDialog 等）自己 exec()，exec 本来就会强制模态。
        self.setModal(False)
        self._build_shell()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._wrap)

    # v2.5.1：顶层窗口不再自绘投影，paintEvent 交回 Qt 默认实现（只画透明底）。
    # 8px 圆角 + 1px 实色边框由 QSS #panel 完成，拖动时不再逐帧叠 10 层圆角。
    # changeEvent / showEvent 由 _ShadowShell 统一处理（边框状态 + 关闭 DWM 亚克力）


def make_draggable(widget: QWidget) -> QWidget:
    """把控件标记为标题栏区域（可拖动 / 双击最大化）。"""
    widget.setProperty("nativeTitle", True)
    return widget


def mark_as_button(widget: QWidget) -> QWidget:
    """标记为标题栏里的按钮：命中测试不当成拖拽区。"""
    widget.setProperty("nativeTitle", True)
    widget.setProperty("nativeTitleButton", True)
    widget.setCursor(Qt.CursorShape.ArrowCursor)
    return widget


class TitleStrip(QWidget):
    """迷你标题栏：图标 + 标题 + 关闭，给设置/信息/批量这类对话框用。

    这些对话框原先用系统标题栏，跟无边框的主窗、浮窗放在一起像两个软件；
    统一成同一根自绘条之后，拖动、双击、关闭的手感也一致了。
    """

    def __init__(self, win: QWidget, text: str, icon=None):
        super().__init__(win)
        from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton

        from . import theme
        from .icons import glyph_icon

        self.setObjectName("titleBar")
        # QWidget 子类必须显式开这个属性，QSS 里的 border-bottom 才会被画出来
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(40)
        make_draggable(self)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 8, 0)
        lay.setSpacing(8)

        if icon is not None:
            self.icon = QLabel(self)
            self.icon.setPixmap(icon.pixmap(16, 16))
            lay.addWidget(self.icon)

        self.label = QLabel(text, self)
        self.label.setObjectName("titleText")
        lay.addWidget(self.label, 1)

        self.btn_close = QToolButton(self)
        self.btn_close.setObjectName("winBtn")
        self.btn_close.setFixedSize(38, 28)
        self.btn_close.setIconSize(QSize(16, 16))
        self.btn_close.setIcon(glyph_icon("close", theme.current().text, 16))
        self.btn_close.setToolTip("关闭")
        self.btn_close.setCursor(Qt.CursorShape.ArrowCursor)
        self.btn_close.clicked.connect(win.close)
        mark_as_button(self.btn_close)
        lay.addWidget(self.btn_close)

    def refresh_theme(self):
        from . import theme
        from .icons import glyph_icon

        self.btn_close.setIcon(glyph_icon("close", theme.current().text, 16))
