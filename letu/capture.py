"""乐图 LeTu — 截图子系统。

组成：
    ScreenGrabber    统一取屏（不依赖 mss，走 Qt 原生 + Win32 窗口枚举）
    CaptureOverlay   全屏遮罩：框选 / 窗口识别 / 整屏，带放大镜与取色读数
    Annotator        标注编辑器：箭头、方框、椭圆、画笔、文字、马赛克、模糊、序号
    PinWindow        贴图（钉图）窗口
    ColorPicker      取色器
    Ruler            屏幕标尺

坐标系约定（易错点，写死在这里）：
    所有 UI 逻辑用「逻辑像素」(Qt 坐标)；屏幕位图是「物理像素」。
    两者通过 dpr 换算，只在本文件内做一次，避免高 DPI 下截图错位。
"""
from __future__ import annotations

import ctypes
import math
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (QMimeData, QPoint, QPointF, QRect, QRectF, QSize, Qt,
                            QTimer, QUrl, Signal)
from PySide6.QtGui import (QColor, QCursor, QFont, QGuiApplication, QImage,
                           QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut)
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QMenu,
                               QPushButton, QToolButton, QVBoxLayout, QWidget)

from .config import APP_NAME, settings
from .frameless import _FramelessMixin, draw_shadow
from .icons import glyph_icon, swatch_icon

# 定格选区的视觉边界：1px 黑描边 + 描边外侧一层很淡的投影（Fluent）。
# 描边画在图片**外侧**（不占图片一个像素），所以选区内容仍与原屏幕 1:1。
FRAME = 1
EDGE = 10               # 窗口四周留给「描边 + 阴影」的透明像素

# 白色工具条上的深墨图标：常态墨灰、选中冷蓝、禁用浅灰（工业极简）
GLYPH = "#5b6167"
GLYPH_ACTIVE = "#0a84e0"
GLYPH_QUIET = "#b4b8bc"

# --------------------------------------------------------------------------- 屏幕取像
class ScreenGrabber:
    """把整个虚拟桌面拼成一张物理像素位图，同时提供逻辑坐标换算。"""

    def __init__(self):
        self.screens = QGuiApplication.screens()
        self.dpr = max(s.devicePixelRatio() for s in self.screens) if self.screens else 1.0
        geo = QRect()
        for s in self.screens:
            geo = geo.united(s.geometry())
        self.logical_rect = geo
        self._pixmap: QPixmap | None = None

    @property
    def size_logical(self) -> QSize:
        return self.logical_rect.size()

    def capture(self) -> QPixmap:
        """抓取整个虚拟桌面，输出物理像素位图，左上角对齐 virtual_rect 原点。"""
        w = int(round(self.logical_rect.width() * self.dpr))
        h = int(round(self.logical_rect.height() * self.dpr))
        canvas = QImage(w, h, QImage.Format.Format_RGB32)
        canvas.fill(QColor("#000000"))
        p = QPainter(canvas)
        for screen in self.screens:
            g = screen.geometry()
            shot = screen.grabWindow(0)
            if shot.isNull():
                continue
            dpr = screen.devicePixelRatio() or 1.0
            target = QRectF(
                (g.x() - self.logical_rect.x()) * self.dpr,
                (g.y() - self.logical_rect.y()) * self.dpr,
                g.width() * self.dpr,
                g.height() * self.dpr,
            )
            p.drawPixmap(target, shot, QRectF(0, 0, shot.width(), shot.height()))
            _ = dpr
        p.end()
        self._pixmap = QPixmap.fromImage(canvas)
        return self._pixmap

    def crop(self, logical: QRect) -> QImage:
        if self._pixmap is None:
            self.capture()
        r = QRect(
            int(round((logical.x() - self.logical_rect.x()) * self.dpr)),
            int(round((logical.y() - self.logical_rect.y()) * self.dpr)),
            max(1, int(round(logical.width() * self.dpr))),
            max(1, int(round(logical.height() * self.dpr))),
        )
        img = self._pixmap.copy(r).toImage()
        img.setDevicePixelRatio(self.dpr)
        return img


def grab_screen_region(rect: QRect) -> QImage:
    """按逻辑坐标直取屏幕上一块区域（多屏时自动选中心点所在的屏）。

    录屏/滚动截图每帧都用它：整屏抓 + 裁剪在 4K 上每帧要几十毫秒，
    只抓目标区域能顺带把 CPU 占用降下来。
    """
    screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
    if screen is None:
        raise RuntimeError("没有可用的显示器")
    g = screen.geometry()
    shot = screen.grabWindow(0, rect.x() - g.x(), rect.y() - g.y(),
                             max(1, rect.width()), max(1, rect.height()))
    if shot.isNull():
        raise RuntimeError("屏幕抓取返回空图像（可能被安全软件拦截或处于独占全屏）")
    return shot.toImage()


def grab_full_screen() -> QImage:
    gb = ScreenGrabber()
    gb.capture()
    return gb.crop(gb.logical_rect)


def grab_rect(logical: QRect) -> QImage:
    gb = ScreenGrabber()
    gb.capture()
    return gb.crop(logical)


# --------------------------------------------------------------------------- Win32 窗口枚举
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

# 64 位下 HWND/LPARAM 是 8 字节，不声明 argtypes 会被 ctypes 当成 32 位截断，
# 窗口枚举会出现"漏窗口 / 错窗口"。
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowLongW.restype = ctypes.c_long
_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
_dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                          ctypes.c_void_p, wintypes.DWORD]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


# 调用处传的是 byref(_RECT())，argtypes 以前声明成 POINTER(c_long*4)，
# ctypes 会抛 ArgumentError；它发生在 EnumWindows 回调里被吞掉，表现为"漏窗口"。
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
_user32.GetWindowRect.restype = wintypes.BOOL


def _window_title(hwnd) -> str:
    n = _user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def list_windows() -> list[tuple[int, str, QRect]]:
    """可见的顶层窗口（物理像素矩形），排除工具窗、透明窗口、自身。"""
    result: list[tuple[int, str, QRect]] = []
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_TRANSPARENT = 0x00000020
    DWMWA_CLOAKED = 14

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum(hwnd, _lparam):
        if not _user32.IsWindowVisible(hwnd):
            return True
        if _user32.IsIconic(hwnd):
            return True
        ex = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex & (WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT):
            return True
        cloaked = ctypes.c_int(0)
        try:
            _dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED,
                                          ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        except Exception:
            pass
        if cloaked.value:
            return True
        title = _window_title(hwnd)
        if not title or title == APP_NAME:
            return True
        rect = _RECT()
        # 优先取 DWM 扩展边框（无边框窗口的"真实"区域）
        got = False
        try:
            got = _dwmapi.DwmGetWindowAttribute(
                hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) == 0
        except Exception:
            got = False
        if not got:
            if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w < 40 or h < 40:
            return True
        result.append((int(hwnd), title, QRect(rect.left, rect.top, w, h)))
        return True

    _user32.EnumWindows(_enum, 0)
    # 面积小的（弹出菜单/提示）排后面，方便命中大窗口
    result.sort(key=lambda t: t[2].width() * t[2].height(), reverse=True)
    return result


# --------------------------------------------------------------------------- 绘制小工具
def draw_dim(p: QPainter, full: QRect, hole: QRect | None, alpha=125) -> None:
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(7, 42, 70, alpha))
    if hole is None or hole.isEmpty():
        p.drawRect(full)
    else:
        path = QPainterPath()
        path.addRect(QRectF(full))
        inner = QPainterPath()
        inner.addRect(QRectF(hole))
        p.drawPath(path.subtracted(inner))
    p.restore()


def draw_size_badge(p: QPainter, rect: QRect, text: str) -> None:
    p.save()
    f = QFont()
    f.setPointSize(9)
    p.setFont(f)
    fm = p.fontMetrics()
    w = fm.horizontalAdvance(text) + 14
    h = fm.height() + 6
    x = rect.left()
    y = rect.top() - h - 6
    if y < 4:
        y = rect.top() + 6
    if x + w > p.device().width():
        x = p.device().width() - w - 4
    box = QRect(x, y, w, h)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(20, 20, 22, 220))
    p.drawRoundedRect(box, 4, 4)
    p.setPen(QColor("#ffffff"))
    p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
    p.restore()


# --------------------------------------------------------------------------- 截图浮层
class CaptureOverlay(QWidget):
    """mode: region | window | full | delay(region，先倒计时)"""

    captured = Signal(QImage, QRect)       # 图像 + 选区（全局逻辑坐标）
    request_action = Signal(str, QImage)   # annotate / ocr / translate / pin / save
    cancelled = Signal()

    def __init__(self, mode: str = "region", delay: int = 0, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.delay = delay
        self._gb = ScreenGrabber()
        self._bg = self._gb.capture()
        self._bg_image = self._bg.toImage()      # 取色用，避免每帧重复整屏转换
        self.dpr = self._gb.dpr
        self._sel = QRect()
        self._origin: QPoint | None = None
        self._dragging = False
        self._hover_win: QRect | None = None
        self._windows = []
        self._done = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setGeometry(self._gb.logical_rect)

        if mode == "window":
            self._windows = list_windows()
        if mode == "full":
            # 浮层自身坐标系：paintEvent 用本地矩形画洞，_confirm 会再平移成
            # 全局逻辑坐标。这里直接存全局矩形会在副屏位于主屏左侧时平移两次。
            lr = self._gb.logical_rect
            self._sel = QRect(0, 0, lr.width(), lr.height())

        self._countdown = delay
        if delay > 0:
            self._timer = QTimer(self)
            self._timer.timeout.connect(self._tick)
            self._timer.start(1000)

        QShortcut(QKeySequence("Esc"), self, self._cancel)
        QShortcut(QKeySequence("Ctrl+C"), self, self._confirm_copy)

    # ---------- 倒计时 ----------
    def _tick(self):
        self._countdown -= 1
        if self._countdown <= 0:
            self._timer.stop()
            self._bg = self._gb.capture()
            self._bg_image = self._bg.toImage()
            self.update()

    # ---------- 鼠标 ----------
    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self.delay > 0 and self._countdown > 0:
            return
        if self.mode == "window" and self._hover_win:
            self._sel = QRect(self._hover_win)
            self._confirm()
            return
        self._origin = e.position().toPoint()
        self._dragging = True
        self._sel = QRect(self._origin, self._origin)
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        if self._dragging and self._origin is not None:
            self._sel = QRect(self._origin, pos).normalized()
        elif self.mode == "window":
            self._hover_win = self._window_at(QCursor.pos())
        self.update()

    def mouseReleaseEvent(self, e):
        if not self._dragging:
            return
        self._dragging = False
        if self._sel.width() < 4 or self._sel.height() < 4:
            self._sel = QRect()
            self.update()
            return
        self._confirm()

    def mouseDoubleClickEvent(self, e):
        if self.mode == "region" and self._sel.isValid():
            self._confirm()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self._cancel()
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._confirm()

    # ---------- 命中 ----------
    def _window_at(self, global_pos: QPoint) -> QRect | None:
        phys = QPoint(int(global_pos.x() * self.dpr), int(global_pos.y() * self.dpr))
        best = None
        for _hwnd, _title, rect in self._windows:
            if rect.contains(phys):
                if best is None or rect.width() * rect.height() < best.width() * best.height():
                    best = rect
        if best is None:
            return None
        return QRect(
            int(best.x() / self.dpr) - self._gb.logical_rect.x(),
            int(best.y() / self.dpr) - self._gb.logical_rect.y(),
            max(1, int(best.width() / self.dpr)),
            max(1, int(best.height() / self.dpr)),
        )

    # ---------- 绘制 ----------
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        target = QRect(0, 0, self.width(), self.height())
        # ⚠ target 和 source 必须同为 QRect 或同为 QRectF。混用（QRect + QRectF）
        # 在 PySide6 里会抛 ValueError 直接中断 paintEvent，浮层就成了一片空白。
        p.drawPixmap(target, self._bg, QRect(0, 0, self._bg.width(), self._bg.height()))

        hole = self._sel if self._sel.isValid() else self._hover_win
        draw_dim(p, target, hole, 120)

        if self._sel.isValid():
            p.setPen(QPen(QColor("#ffffff"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(self._sel.adjusted(0, 0, -1, -1))
            # 八个手柄：四角 + 四边中点（白底蓝描边，参考设计稿）
            hs = self._sel
            cx = hs.left() + hs.width() // 2
            cy = hs.top() + hs.height() // 2
            anchors = (hs.topLeft(), QPoint(cx, hs.top()), hs.topRight(),
                       QPoint(hs.left(), cy), QPoint(hs.right(), cy),
                       hs.bottomLeft(), QPoint(cx, hs.bottom()), hs.bottomRight())
            for pt in anchors:
                p.setPen(QPen(QColor("#0a84e0"), 1))
                p.setBrush(QColor("#ffffff"))
                p.drawRect(QRect(pt.x() - 3, pt.y() - 3, 6, 6))
            text = f"{int(self._sel.width() * self.dpr)} × {int(self._sel.height() * self.dpr)}"
            draw_size_badge(p, self._sel, text)
        elif self._hover_win and self.mode == "window":
            p.setPen(QPen(QColor("#4a9eff"), 2))
            p.setBrush(QColor(74, 158, 255, 42))
            p.drawRect(self._hover_win.adjusted(1, 1, -1, -1))
            draw_size_badge(p, self._hover_win,
                            f"{int(self._hover_win.width() * self.dpr)} × "
                            f"{int(self._hover_win.height() * self.dpr)}")

        self._paint_magnifier(p)

        if self.delay > 0 and self._countdown > 0:
            p.setFont(QFont("Microsoft YaHei", 48, QFont.Weight.Bold))
            p.setPen(QColor(255, 255, 255, 230))
            p.drawText(target, Qt.AlignmentFlag.AlignCenter, str(self._countdown))

        if not self._sel.isValid() and self.mode == "region":
            p.setFont(QFont("Microsoft YaHei", 11))
            p.setPen(QColor(255, 255, 255, 200))
            hint = QRect(0, 0, self.width(), 40)
            p.drawText(hint, Qt.AlignmentFlag.AlignCenter,
                       "拖动框选截图区域 · 单击窗口可整窗捕获 · Esc 取消 · 回车确认")

    def _paint_magnifier(self, p: QPainter):
        pos = self.mapFromGlobal(QCursor.pos())
        if not self.rect().contains(pos):
            return
        zoom, cell = 9, 12
        side = zoom * cell
        src = QRect(pos.x() - zoom // 2, pos.y() - zoom // 2, zoom, zoom)
        # 放大镜放在光标右下方，靠近边缘时自动翻到左侧/上方
        mx = pos.x() + 22
        my = pos.y() + 22
        if mx + side + 8 > self.width():
            mx = pos.x() - side - 22
        if my + side + 52 > self.height():
            my = pos.y() - side - 52

        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        p.drawPixmap(QRect(mx, my, side, side), self._bg,
                     QRect(int(src.x() * self.dpr), int(src.y() * self.dpr),
                           int(src.width() * self.dpr), int(src.height() * self.dpr)))
        p.setPen(QPen(QColor(255, 255, 255, 180), 1))
        p.drawRect(QRect(mx, my, side, side))
        # 中心像素高亮
        c = self._bg_image.pixelColor(int(pos.x() * self.dpr), int(pos.y() * self.dpr))
        p.setPen(QPen(QColor("#4a9eff"), 2))
        p.drawRect(QRect(mx + (zoom // 2) * cell, my + (zoom // 2) * cell, cell, cell))

        info = f"#{c.red():02X}{c.green():02X}{c.blue():02X}   {pos.x()},{pos.y()}"
        box = QRect(mx, my + side + 2, side, 20)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(20, 20, 22, 225))
        p.drawRect(box)
        p.setPen(QColor("#ffffff"))
        p.setFont(QFont("Consolas", 8))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, info)
        p.restore()

    # ---------- 结果 ----------
    def _confirm(self):
        if self._done:
            return
        self._done = True
        rect = self._sel if self._sel.isValid() else QRect(0, 0,
                                                           self._gb.logical_rect.width(),
                                                           self._gb.logical_rect.height())
        # 窗口内坐标 → 全局逻辑坐标（副屏在主屏左侧时两者不相等）
        g = QRect(rect)
        g.translate(self._gb.logical_rect.topLeft())
        img = self._gb.crop(g)
        self.hide()
        self.captured.emit(img, g)
        self.close()

    def _confirm_copy(self):
        if self._done:
            return
        self._done = True
        rect = self._sel if self._sel.isValid() else QRect(0, 0,
                                                           self._gb.logical_rect.width(),
                                                           self._gb.logical_rect.height())
        g = QRect(rect)
        g.translate(self._gb.logical_rect.topLeft())
        img = self._gb.crop(g)
        QGuiApplication.clipboard().setImage(img)
        self.hide()
        self.cancelled.emit()
        self.close()

    def _cancel(self):
        if self._done:
            return
        self._done = True
        self.hide()
        self.cancelled.emit()
        self.close()


# --------------------------------------------------------------------------- 标注编辑器
class _Shape:
    def __init__(self, kind: str, start: QPointF, end: QPointF, color: QColor,
                 width: int, text: str = "", points=None, number: int = 0):
        self.kind = kind
        self.start = start
        self.end = end
        self.color = color
        self.width = width
        self.text = text
        self.points = points or []
        self.number = number


class Annotator(_FramelessMixin, QDialog):
    """标注编辑器（无边框，QQ 截图那种）。绘制都在原图分辨率上进行，导出无损。

    v2.2：框选结束后窗口原地定格在选区上，选区外圈只有 1px 黑描边 + 极淡投影，
    工具条浮在选区下方；颜色和线宽不再平铺 11 个按钮，各自收成一个入口，
    点开后向**下**展开一个小面板（Fluent 的 flyout），随手用完就收。
    工具条上的所有按钮都必须是 HTCLIENT（见 frameless 里的 _INTERACTIVE），
    否则整条会被 Windows 当成标题栏而点不动。
    """

    TOOLS = [
        ("rect", "方框", "sq"), ("ellipse", "椭圆", "circle"), ("arrow", "箭头", "arrow"),
        ("pen", "画笔", "pen"), ("highlight", "荧光笔", "hl"), ("text", "文字", "text:T"),
        ("number", "序号", "text:1"), ("mosaic", "马赛克", "mosaic"),
        ("blur", "模糊", "blur"),
    ]
    COLORS = ["#e5484d", "#f5a524", "#f7d046", "#30a46c", "#0b6bcb",
              "#8e4ec6", "#ffffff", "#111111"]
    WIDTHS = (2, 4, 7, 10)
    GAP = 10            # 图片与工具条之间的缝

    def __init__(self, image: QImage, parent=None, saved_note: str = "",
                 area: QRect | None = None):
        """area：选区在**全局逻辑坐标**里的矩形。

        给了 area 就进入"原地定格"模式：窗口严格贴在刚才框选的位置，
        图片按 1:1 显示，工具条浮在图片下边（下方没空间就翻到上边）。
        用户看到的是"屏幕那块区域定住了 + 一条浮在上面的工具条"，
        而不是"又弹出来一个新窗口"。
        """
        super().__init__(parent)
        # 无边框 + 置顶；拖工具条可移动窗口
        self.setWindowFlags(Qt.WindowType.Dialog
                            | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint)
        # 工具条比图片宽时，超出的部分要透明，不能糊出一条底色
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._resizable = False
        self.setWindowTitle(f"{APP_NAME} · 标注")
        self._base = image
        self._dpr = image.devicePixelRatioF() or 1.0
        self._area = area
        self._native = area is not None
        self._saved_note = saved_note
        self.shapes: list[_Shape] = []
        self._redo: list[_Shape] = []
        self._tool = "rect"
        self._color = QColor(self.COLORS[0])
        self._width = 3
        self._start: QPointF | None = None
        self._preview: _Shape | None = None
        self._pen_pts: list[QPointF] = []
        self._number = 1
        self._result: QImage | None = None
        self._panel: _ShotPanel | None = None    # 颜色 / 线宽的折叠面板
        self._panel_kind = ""

        self.canvas = _AnnoCanvas(self)
        self._build_ui()
        self._relayout()
        if saved_note:
            QTimer.singleShot(400, lambda: self._flash(saved_note))

    # ---------- 布局 ----------
    def _image_logical(self) -> tuple[int, int]:
        return (max(1, round(self._base.width() / self._dpr)),
                max(1, round(self._base.height() / self._dpr)))

    def _relayout(self):
        """把画布、工具条、折叠面板、窗口四者摆成"选区原地定格"的样子。

        窗口四周额外留 EDGE 像素透明区，用来画 1px 黑描边 + 极淡投影；
        画布本身仍严格 1:1 贴住选区（`canvas.mapToGlobal(0,0) == area.topLeft()`）。

        折叠面板（颜色 / 线宽）是"向下展开"的，所以面板开着的时候窗口要
        临时长高 `ph`；窗口的 move 只取决于 canvas 的偏移，长高不会让画面跳。
        """
        cw, ch = self._image_logical()
        bar = getattr(self, "bar", None)
        if bar is None:
            return
        bar.resize(bar.sizeHint())
        bw, bh = max(1, bar.width()), max(1, bar.height())
        gap = self.GAP
        edge = EDGE

        panel = self._panel
        ph = 0
        if panel is not None and panel.isVisible():
            panel.adjustSize()
            ph = panel.height() + 6

        if not self._native:
            # 独立窗口模式（编辑已保存的图片）：图片适应窗口，工具条压底
            inner_w = max(min(1180, cw + 40), bw)
            inner_h = min(820, max(ch + 90, 200))
            W, H = inner_w + 2 * edge, inner_h + 2 * edge
            self.canvas.setGeometry(edge, edge, inner_w, inner_h)
            bar.move(edge + (inner_w - bw) // 2, H - edge - bh - 14)
            bar.raise_()
            self.resize(W, H)
            self._place_panel()
            return

        inner_w = max(cw, bw)
        W = inner_w + 2 * edge
        H = ch + gap + bh + 2 * edge + ph

        # 工具条默认在图片下方；下方放不下且上方更宽裕时翻到上面
        bar_top = False
        if self._area is not None:
            scr = (QGuiApplication.screenAt(self._area.center())
                   or QGuiApplication.primaryScreen())
            avail = scr.availableGeometry() if scr else self._area
            below = avail.bottom() - self._area.bottom()
            above = self._area.top() - avail.top()
            bar_top = below < bh + gap + edge and above > below
        self._bar_top = bar_top

        canvas_y = edge + (bh + gap if bar_top else 0)
        bar_y = edge if bar_top else edge + ch + gap
        canvas_x = edge + (inner_w - cw) // 2

        self.canvas.setGeometry(canvas_x, canvas_y, cw, ch)
        bar.move(edge + (inner_w - bw) // 2, bar_y)
        bar.raise_()
        self.resize(W, H)

        if self._area is not None:
            # 画布左上角的全局坐标必须正好落在选区左上角
            self.move(self._area.x() - canvas_x, self._area.y() - canvas_y)
        self._place_panel()
        self.update()

    def _place_panel(self):
        """把折叠面板贴在它那个入口按钮下方（向下展开，右侧超界就向左靠）。"""
        panel = self._panel
        bar = getattr(self, "bar", None)
        if panel is None or bar is None or not panel.isVisible():
            return
        panel.adjustSize()
        pw, ph = panel.width(), panel.height()
        anchor = self._panel_anchor
        if anchor is not None:
            # 居中对齐入口按钮：Fluent 的 flyout 会和它的锚点共享中心线
            x = anchor.mapTo(self, QPoint(anchor.width() // 2, 0)).x() - pw // 2
        else:
            x = bar.x()
        x = max(EDGE, min(x, self.width() - EDGE - pw))
        y = bar.y() + bar.height() + 6
        if y + ph > self.height() - 2:      # 独立窗口模式下可能顶到底，翻上去
            y = max(EDGE, bar.y() - ph - 6)
        panel.move(x, y)
        panel.raise_()

    def paintEvent(self, e):           # noqa: N802
        """画布外圈：1px 黑描边 + 极淡投影，只交代"定格的是哪块区域"。

        Fluent 的描边是"线"不是"框"，所以只用 1px 实线贴着图片外沿；
        投影强度压到 0.55，远了看不见、近了不糊。
        """
        super().paintEvent(e)
        canvas = getattr(self, "canvas", None)
        if canvas is None:
            return
        r = QRectF(canvas.geometry())
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        draw_shadow(p, r, radius=2, strength=0.55)
        # 线心压在图片边界外 0.5px：既不遮住内容，也不会糊成 2px
        p.setPen(QPen(QColor("#0a0b0d"), FRAME, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.MiterJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r.adjusted(-0.5, -0.5, 0.5, 0.5))
        p.end()

    def showEvent(self, e):             # noqa: N802
        super().showEvent(e)
        # 只有窗口真正显示后，字体度量 / 高 DPI 才算得准
        self._relayout()
        self.activateWindow()
        self.canvas.setFocus()

    # ---------- UI ----------
    def _build_ui(self):
        """QQ 截图那套：窗口无边框、只有画布，工具条是浮在画布外的深色小条。

        这里刻意不用布局：画布必须像素级对齐选区（原来的 QVBoxLayout 会把
        画布拉满窗口，原地定格就差出几十像素），所以位置全部在 _relayout
        里手工算。每个按钮都要标 nativeTitleButton —— 工具条整条是拖动区，
        不标的话 Windows 会把点击当成拖窗口，按钮全部失灵。

        v2.2 把 8 个色点 + 3 个线宽数字（原来占掉半条工具条）收成两个入口：
        点「颜色」/「粗细」才在下方展开一个 flyout 面板，工具条因此短了近一半。
        """
        bar = QWidget(self)
        bar.setObjectName("shotBar")
        bar.setProperty("nativeTitle", True)     # 拖这条的空白能移动窗口
        hb = QHBoxLayout(bar)
        hb.setContentsMargins(8, 6, 8, 6)
        hb.setSpacing(2)

        def mark(btn):
            btn.setProperty("nativeTitleButton", True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            return btn

        def sep():
            line = QWidget(bar)
            line.setObjectName("shotSep")
            line.setFixedSize(1, 18)
            hb.addSpacing(5)
            hb.addWidget(line)
            hb.addSpacing(5)

        self._tool_buttons: dict[str, QToolButton] = {}
        self._tool_glyphs: dict[str, str] = {}
        groups = {"rect": 0, "ellipse": 0, "arrow": 0, "pen": 1, "highlight": 1,
                  "text": 2, "number": 2, "mosaic": 3, "blur": 3}
        _last = -1
        for key, label, glyph in self.TOOLS:
            if groups.get(key, 0) != _last and _last >= 0:
                sep()
            _last = groups.get(key, 0)
            btn = mark(QToolButton(bar))
            btn.setCheckable(True)
            btn.setProperty("tool", key)
            btn.setObjectName("shotBtn")
            btn.setFixedSize(30, 30)
            btn.setIconSize(QSize(17, 17))
            btn.setIcon(glyph_icon(glyph, GLYPH, 17))
            btn.setToolTip(label)
            btn.clicked.connect(lambda _=False, k=key: self._select_tool(k))
            hb.addWidget(btn)
            self._tool_buttons[key] = btn
            self._tool_glyphs[key] = glyph

        sep()
        # 颜色入口：图标就是当前颜色，点开才看到调色板
        self.btn_color = mark(QToolButton(bar))
        self.btn_color.setObjectName("shotBtn")
        self.btn_color.setFixedSize(30, 30)
        self.btn_color.setIconSize(QSize(18, 18))
        self.btn_color.setIcon(swatch_icon(self._color.name(), 18))
        self.btn_color.setToolTip("颜色")
        self.btn_color.clicked.connect(
            lambda: self.toggle_panel("color", self.btn_color))
        hb.addWidget(self.btn_color)

        # 线宽入口：图标是一条当前粗细的横线
        self.btn_width = mark(QToolButton(bar))
        self.btn_width.setObjectName("shotBtn")
        self.btn_width.setFixedSize(30, 30)
        self.btn_width.setIconSize(QSize(18, 18))
        self.btn_width.setIcon(glyph_icon(f"w:{self._width}", GLYPH, 18))
        self.btn_width.setToolTip("线条粗细")
        self.btn_width.clicked.connect(
            lambda: self.toggle_panel("width", self.btn_width))
        hb.addWidget(self.btn_width)

        sep()
        for glyph, tip, slot in (("undo", "撤销 (Ctrl+Z)", self.undo),
                                 ("redo", "重做 (Ctrl+Shift+Z)", self.redo)):
            b = mark(QToolButton(bar))
            b.setObjectName("shotBtn")
            b.setFixedSize(30, 30)
            b.setIconSize(QSize(16, 16))
            b.setIcon(glyph_icon(glyph, GLYPH_QUIET, 16))
            b.setToolTip(tip)
            b.clicked.connect(slot)
            hb.addWidget(b)

        hb.addStretch(1)

        cancel = mark(QPushButton("✕", bar))
        cancel.setObjectName("shotCancel")
        cancel.setFixedWidth(28)
        cancel.setToolTip("取消（Esc）")
        cancel.clicked.connect(self.reject)
        hb.addSpacing(4)
        hb.addWidget(cancel)
        hb.addSpacing(2)

        save = mark(QPushButton("另存", bar))
        save.setObjectName("shotCancel")
        save.setToolTip("另存为文件（Ctrl+S）")
        save.clicked.connect(self._save_as)
        hb.addWidget(save)

        share = mark(QPushButton("复制文件", bar))
        share.setObjectName("shotCancel")
        share.setToolTip("以文件形式放进剪贴板，可直接粘到微信 / QQ / 邮件")
        share.clicked.connect(self._copy_file)
        hb.addWidget(share)

        ok = mark(QPushButton("完成", bar))
        ok.setObjectName("shotOk")
        ok.setToolTip("完成并复制到剪贴板（Enter）")
        ok.clicked.connect(self._finish)
        hb.addWidget(ok)

        self.bar = bar
        self._panel_anchor: QWidget | None = None
        self._select_tool("rect")

        QShortcut(QKeySequence("Ctrl+Z"), self, self.undo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, self.redo)
        QShortcut(QKeySequence("Ctrl+S"), self, self._save_as)

    # ---------- 颜色 / 线宽的折叠面板 ----------
    def toggle_panel(self, kind: str, anchor: QWidget):
        """点入口按钮：同一块面板再点一次就收起，换一块则直接替换。"""
        if self._panel is not None and self._panel_kind == kind:
            self.close_panel()
            return
        self.close_panel()
        panel = _ShotPanel(self, kind)
        self._panel = panel
        self._panel_kind = kind
        self._panel_anchor = anchor
        panel.show()
        panel.raise_()
        self._relayout()

    def close_panel(self):
        if self._panel is None:
            return
        panel = self._panel
        self._panel = None
        self._panel_kind = ""
        self._panel_anchor = None
        panel.hide()
        panel.deleteLater()
        self._relayout()

    def panel_open(self, kind: str = "") -> bool:
        if self._panel is None or not self._panel.isVisible():
            return False
        return not kind or self._panel_kind == kind

    def resizeEvent(self, e):           # noqa: N802
        super().resizeEvent(e)
        # 位置由 _relayout 统一负责，这里只保证工具条不被画布压住
        bar = getattr(self, "bar", None)
        if bar is not None and bar.isVisible():
            bar.raise_()
        panel = getattr(self, "_panel", None)
        if panel is not None and panel.isVisible():
            self._place_panel()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            if self.panel_open():       # 先收面板，再退整个标注
                self.close_panel()
                return
            self.reject()
            return
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and \
                not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self._finish()
            return
        super().keyPressEvent(e)

    def mousePressEvent(self, e):       # noqa: N802
        # 点窗口空白处（不含工具条 / 面板按钮，那些自己处理）也收起 flyout
        if self.panel_open():
            self.close_panel()
        super().mousePressEvent(e)

    def _select_tool(self, key: str):
        self._tool = key
        if self.panel_open():
            self.close_panel()
        for k, b in self._tool_buttons.items():
            active = k == key
            b.setChecked(active)
            # 选中态用亮白、常态用低饱和银灰：图标整体保持高级灰黑
            b.setIcon(glyph_icon(self._tool_glyphs[k],
                                 GLYPH_ACTIVE if active else GLYPH, 17))
        self.canvas.setCursor(
            Qt.CursorShape.IBeamCursor if key == "text" else Qt.CursorShape.CrossCursor)

    def _set_color(self, col: str):
        self._color = QColor(col)
        btn = getattr(self, "btn_color", None)
        if btn is not None:
            btn.setIcon(swatch_icon(self._color.name(), 18))

    def _set_width(self, w: int):
        self._width = int(w)
        btn = getattr(self, "btn_width", None)
        if btn is not None:
            btn.setIcon(glyph_icon(f"w:{self._width}", GLYPH, 18))

    # ---------- 形状操作 ----------
    def add_shape(self, shape: _Shape):
        self.shapes.append(shape)
        self._redo.clear()
        if shape.kind == "number":
            self._number += 1
        self.canvas.update()

    def _renumber(self):
        nums = [s.number for s in self.shapes if s.kind == "number"]
        self._number = (max(nums) if nums else 0) + 1

    def undo(self):
        if self.shapes:
            self._redo.append(self.shapes.pop())
            self._renumber()      # 撤销 3 号后下一个应该是 3，不是 4
            self.canvas.update()

    def redo(self):
        if self._redo:
            s = self._redo.pop()
            self.shapes.append(s)
            self._renumber()
            self.canvas.update()

    def render(self) -> QImage:
        img = self._base.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        for s in self.shapes:
            _paint_shape(p, s, self._base)
        p.end()
        return img

    def _finish(self):
        self._result = self.render()
        QGuiApplication.clipboard().setImage(self._result)
        self.accept()

    def _copy_file(self):
        """以 CF_HDROP 形式放进剪贴板：粘贴到聊天窗口时是"一张图文件"，
        而不是位图流，对方能直接保存原图。"""
        img = self.render()
        path = save_image(img, prefix="分享")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(path)])
        mime.setImageData(img)
        QGuiApplication.clipboard().setMimeData(mime)
        self._flash("已复制为文件")

    def _flash(self, text: str):
        if not hasattr(self, "_toast_label"):
            self._toast_label = QLabel(self)
            # v2.5：和其它浮层共用一套 Token（#floatToast），不再各写一份色值
            self._toast_label.setObjectName("floatToast")
            self._toast_label.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            self._toast_label.hide()
        self._toast_label.setText(text)
        self._toast_label.adjustSize()
        self._toast_label.move(self.width() - self._toast_label.width() - 24,
                               self.bar.y() - self._toast_label.height() - 10
                               if self._native else 60)
        self._toast_label.show()
        QTimer.singleShot(1600, self._toast_label.hide)

    def _save_as(self):
        img = self.render()
        default = Path(settings.save_dir) / f"标注_{datetime.now():%Y%m%d_%H%M%S}.png"
        path, _ = QFileDialog.getSaveFileName(self, "保存图片", str(default),
                                              "PNG (*.png);;JPEG (*.jpg);;WebP (*.webp)")
        if path:
            ok = img.save(path)
            if not ok:
                self._flash("保存失败，请换一个位置")
                return
            # 「另存」只写文件；不要把结果再当成「完成」交回控制器，
            # 否则会额外自动保存一份、覆盖剪贴板并弹错语义的提示。
            self._result = None
            self._flash(f"已另存为 {Path(path).name}")
            self.accept()

    @property
    def result_image(self) -> QImage | None:
        return self._result


class _ShotPanel(QWidget):
    """颜色 / 线条粗细的向下展开面板（Fluent flyout）。

    点中即生效并自动收起——截图时手正忙着框选，多一步"确定"都是打断。
    """

    def __init__(self, owner: "Annotator", kind: str):
        super().__init__(owner)
        self.setObjectName("shotPanel")
        # QWidget 的**子类**默认不会用 QSS 画背景（原生 QWidget 才会），
        # 不显式打开这个属性，flyout 就是一块透明的空气，只有按钮浮在外面。
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._owner = owner
        self.kind = kind

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        title = QLabel("颜色" if kind == "color" else "线条粗细", self)
        title.setObjectName("shotPanelTitle")
        lay.addWidget(title)

        row = QWidget(self)
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(2)
        if kind == "color":
            self._fill_colors(rl)
        else:
            self._fill_widths(rl)
        lay.addWidget(row)
        self.adjustSize()

    def _fill_colors(self, rl):
        cur = self._owner._color.name().lower()
        for c in Annotator.COLORS:
            b = QToolButton(self)
            b.setObjectName("shotSwatch")
            b.setCheckable(True)
            b.setFixedSize(30, 30)
            b.setIconSize(QSize(20, 20))
            b.setIcon(swatch_icon(c, 20))
            b.setToolTip(c)
            b.setChecked(c.lower() == cur)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, col=c: self._pick(col))
            rl.addWidget(b)

    def _fill_widths(self, rl):
        for w in Annotator.WIDTHS:
            b = QToolButton(self)
            b.setObjectName("shotSeg")
            b.setCheckable(True)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setIconSize(QSize(22, 16))
            b.setIcon(glyph_icon(f"w:{w}", "#e6e9ed", 22))
            b.setText(str(w))
            b.setFixedHeight(28)
            b.setMinimumWidth(46)
            b.setChecked(w == self._owner._width)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(f"线条粗细 {w} px")
            b.clicked.connect(lambda _=False, v=w: self._pick_width(v))
            rl.addWidget(b)

    def _pick(self, col: str):
        self._owner._set_color(col)
        self._owner.close_panel()

    def _pick_width(self, w: int):
        self._owner._set_width(w)
        self._owner.close_panel()

    def mousePressEvent(self, e):       # noqa: N802
        e.accept()                      # 面板空白处不穿透到画布


class _AnnoCanvas(QWidget):
    def __init__(self, dlg: Annotator):
        super().__init__(dlg)          # 必须挂到标注窗下面，否则它是个独立顶层窗口
        self.dlg = dlg
        self.setMouseTracking(True)
        self._pen_pts: list[QPointF] = []
        self._live: _Shape | None = None

    def _logical_size(self) -> tuple[float, float]:
        """图片在屏幕上的逻辑尺寸（物理像素 ÷ DPR）。"""
        img = self.dlg._base
        dpr = self.dlg._dpr or 1.0
        return img.width() / dpr, img.height() / dpr

    def _scale(self) -> float:
        """显示缩放：原地定格模式恒为 1:1，独立窗口模式才做适应窗口。"""
        if getattr(self.dlg, "_native", False):
            return 1.0
        lw, lh = self._logical_size()
        if lw <= 0 or lh <= 0:
            return 1.0
        return min((self.width() - 24) / lw, (self.height() - 24) / lh, 1.0)

    def _to_image(self, pos: QPointF) -> QPointF:
        """控件坐标 → 图片物理像素坐标（shapes 全部存物理像素，导出才无损）。"""
        img = self.dlg._base
        s = self._scale()
        lw, lh = self._logical_size()
        ox = (self.width() - lw * s) / 2
        oy = (self.height() - lh * s) / 2
        k = (lw * s) / max(1, img.width())          # 逻辑 → 物理
        k = k or 1.0
        return QPointF((pos.x() - ox) / k, (pos.y() - oy) / k)

    def paintEvent(self, _e):
        p = QPainter(self)
        img = self.dlg._base
        s = self._scale()
        lw, lh = self._logical_size()
        w, h = lw * s, lh * s
        ox, oy = (self.width() - w) / 2, (self.height() - h) / 2
        target = QRectF(ox, oy, w, h)

        p.fillRect(self.rect(), QColor("#111214"))
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, s < 1.0)
        p.drawImage(target, img)
        if not getattr(self.dlg, "_native", False):
            p.setPen(QPen(QColor("#3a3d42"), 1))
            p.drawRect(target)

        # shapes 存的是物理像素坐标，按 w/img.width() 映射到控件坐标
        k = w / max(1, img.width())
        p.save()
        p.translate(ox, oy)
        p.scale(k, k)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for sh in self.dlg.shapes:
            _paint_shape(p, sh, img)
        if self._live:
            _paint_shape(p, self._live, img)
        p.restore()

    def _paint_guides(self, p: QPainter, target: QRectF):
        p.setPen(QPen(QColor(255, 255, 255, 60), 1, Qt.PenStyle.DashLine))
        third_w, third_h = target.width() / 3, target.height() / 3
        for i in (1, 2):
            p.drawLine(QPointF(target.left() + third_w * i, target.top()),
                       QPointF(target.left() + third_w * i, target.bottom()))
            p.drawLine(QPointF(target.left(), target.top() + third_h * i),
                       QPointF(target.right(), target.top() + third_h * i))

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self.dlg.panel_open():       # 点回画布就把 flyout 收起来
            self.dlg.close_panel()
        pt = self._to_image(e.position())
        tool = self.dlg._tool
        if tool == "text":
            from PySide6.QtWidgets import QInputDialog
            text, ok = QInputDialog.getText(self, "输入文字", "文字内容：")
            if ok and text:
                self.dlg.add_shape(_Shape("text", pt, pt, self.dlg._color,
                                          self.dlg._width, text=text))
            return
        if tool == "number":
            self.dlg.add_shape(_Shape("number", pt, pt, self.dlg._color,
                                      1, number=self.dlg._number))
            return
        self.dlg._start = pt
        if tool in ("pen", "highlight"):
            self._pen_pts = [pt]
        self._live = _Shape(tool, pt, pt, self.dlg._color, self.dlg._width,
                            points=self._pen_pts)
        self.update()

    def mouseMoveEvent(self, e):
        if self.dlg._start is None or self._live is None:
            return
        pt = self._to_image(e.position())
        if self.dlg._tool in ("pen", "highlight"):
            self._pen_pts.append(pt)
            self._live.points = list(self._pen_pts)
            self._live.end = pt
        else:
            self._live.end = pt
        self.update()

    def mouseReleaseEvent(self, e):
        if self.dlg._start is None or self._live is None:
            return
        pt = self._to_image(e.position())
        self._live.end = pt
        kind = self._live.kind
        too_small = (abs(pt.x() - self._live.start.x()) < 3
                     and abs(pt.y() - self._live.start.y()) < 3)
        # 画笔 / 荧光笔靠 points 判断有没有真正画出一笔。
        # 早期这里误用了 dlg._pen_pts（Annotator 上那个列表从头到尾都是空的），
        # 导致画笔永远画不出东西，用户会以为"画笔按钮是坏的"。
        if too_small and kind in ("rect", "ellipse", "arrow", "mosaic", "blur"):
            pass
        elif kind in ("pen", "highlight") and len(self._live.points) < 2:
            pass
        else:
            self.dlg.add_shape(self._live)
        self.dlg._start = None
        self._live = None
        self._pen_pts = []
        self.update()


def _paint_shape(p: QPainter, s: _Shape, base: QImage):
    rect = QRectF(s.start, s.end).normalized()
    pen = QPen(s.color, s.width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
               Qt.PenJoinStyle.RoundJoin)
    if s.kind == "rect":
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(rect)
    elif s.kind == "ellipse":
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)
    elif s.kind == "arrow":
        p.setPen(pen)
        p.setBrush(s.color)
        _draw_arrow(p, s.start, s.end, s.width)
    elif s.kind == "pen":
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if len(s.points) > 1:
            path = QPainterPath(s.points[0])
            for pt in s.points[1:]:
                path.lineTo(pt)
            p.drawPath(path)
    elif s.kind == "highlight":
        hl = QColor(s.color)
        hl.setAlpha(90)
        p.setPen(QPen(hl, max(8, s.width * 4), Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if len(s.points) > 1:
            path = QPainterPath(s.points[0])
            for pt in s.points[1:]:
                path.lineTo(pt)
            p.drawPath(path)
    elif s.kind == "text":
        f = QFont("Microsoft YaHei", max(12, s.width * 5))
        p.setFont(f)
        p.setPen(s.color)
        metrics = p.fontMetrics()
        p.drawText(QPointF(s.start.x(), s.start.y() + metrics.ascent()), s.text)
    elif s.kind == "number":
        r = max(11, s.width * 5)
        p.setBrush(s.color)
        p.setPen(QPen(QColor("#ffffff"), 2))
        p.drawEllipse(s.start, r, r)
        f = QFont("Microsoft YaHei", int(r * 1.1), QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(QColor("#ffffff"))
        p.drawText(QRectF(s.start.x() - r, s.start.y() - r, r * 2, r * 2),
                   Qt.AlignmentFlag.AlignCenter, str(s.number))
    elif s.kind in ("mosaic", "blur"):
        r = rect.toRect().intersected(base.rect())
        if r.width() < 2 or r.height() < 2:
            return
        patch = base.copy(r)
        if s.kind == "mosaic":
            block = max(6, s.width * 3)
            small = patch.scaled(max(1, r.width() // block), max(1, r.height() // block),
                                 Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.FastTransformation)
            patch = small.scaled(r.size(), Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.FastTransformation)
        else:
            from PySide6.QtWidgets import QGraphicsBlurEffect  # noqa: F401
            patch = _gaussian_blur(patch, max(4, s.width * 2))
        p.drawImage(r, patch)


def _gaussian_blur(img: QImage, radius: int) -> QImage:
    """简易多次盒式模糊，避免引入额外依赖。"""
    try:
        import numpy as np
        arr = np.frombuffer(img.constBits(), dtype=np.uint8).reshape(
            img.height(), img.bytesPerLine() // 4, 4)[:, :img.width(), :3].astype(np.float32)
        k = max(1, radius // 2)
        for _ in range(3):
            pad = np.pad(arr, ((k, k), (k, k), (0, 0)), mode="edge")
            acc = np.zeros_like(arr)
            for dy in range(-k, k + 1):
                for dx in range(-k, k + 1):
                    acc += pad[k + dy:k + dy + arr.shape[0], k + dx:k + dx + arr.shape[1]]
            arr = acc / ((2 * k + 1) ** 2)
        out = np.ascontiguousarray(arr.astype(np.uint8))
        h, w = out.shape[:2]
        rgba = np.dstack([out, np.full((h, w, 1), 255, np.uint8)])
        return QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
    except Exception:
        return img


def _draw_arrow(p: QPainter, start: QPointF, end: QPointF, width: int):
    angle = math.atan2(end.y() - start.y(), end.x() - start.x())
    p.drawLine(start, end)
    head = max(10, width * 4)
    for delta in (math.radians(155), math.radians(-155)):
        p.drawLine(end, QPointF(end.x() + head * math.cos(angle + delta),
                                end.y() + head * math.sin(angle + delta)))


# --------------------------------------------------------------------------- 贴图窗口
class PinWindow(QWidget):
    """贴图：置顶显示、可拖动、滚轮缩放、Ctrl+滚轮调透明度。"""

    def __init__(self, image: QImage, pos: QPoint | None = None):
        super().__init__(None)
        self._src = image
        self._scale = 1.0
        self._opacity = 1.0
        self._drag: QPoint | None = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setWindowTitle(f"{APP_NAME} 贴图")
        self._apply_size()
        if pos:
            self.move(pos)
        else:
            self.move(QCursor.pos() - QPoint(40, 40))

    def _apply_size(self):
        w = max(24, int(self._src.width() / self._src.devicePixelRatio() * self._scale))
        h = max(24, int(self._src.height() / self._src.devicePixelRatio() * self._scale))
        self.resize(w, h)
        self.setWindowOpacity(self._opacity)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._scale < 1)
        p.drawImage(self.rect(), self._src)
        p.setPen(QPen(QColor(76, 194, 255, 170), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._drag and e.buttons() & Qt.MouseButton.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _e):
        self._drag = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._opacity = min(1.0, max(0.1, self._opacity - e.angleDelta().y() / 1200))
        else:
            self._scale = min(8.0, max(0.1, self._scale * (1.1 if e.angleDelta().y() > 0 else 0.9)))
        self._apply_size()
        self.update()

    def mouseDoubleClickEvent(self, _e):
        self.close()

    def contextMenuEvent(self, e):
        menu = QMenu(self)
        menu.addAction("复制到剪贴板",
                       lambda: QGuiApplication.clipboard().setImage(self._src))
        menu.addAction("另存为…", self._save)
        menu.addSeparator()
        for label, val in (("50%", .5), ("100%", 1.0), ("150%", 1.5), ("200%", 2.0)):
            menu.addAction(f"缩放 {label}", lambda v=val: self._set_scale(v))
        menu.addAction("穿透点击（鼠标穿透）", self._toggle_click_through)
        menu.addSeparator()
        menu.addAction("关闭", self.close)
        menu.exec(e.globalPos())

    def _set_scale(self, v: float):
        self._scale = v
        self._apply_size()
        self.update()

    def _toggle_click_through(self):
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def _save(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "保存贴图", str(Path(settings.save_dir) / f"贴图_{datetime.now():%H%M%S}.png"),
            "PNG (*.png)")
        if path:
            self._src.save(path)


# --------------------------------------------------------------------------- 取色器
class ColorPicker(QWidget):
    picked = Signal(str)

    def __init__(self):
        super().__init__(None)
        self._gb = ScreenGrabber()
        self._bg = self._gb.capture()
        # 取色器每帧要读 65 个像素；缓存一次 QImage，别每像素复制整屏位图
        self._bg_image = self._bg.toImage()
        self._dpr = self._gb.dpr
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setGeometry(self._gb.logical_rect)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _color_at(self, pos: QPoint) -> QColor:
        return self._bg_image.pixelColor(
            int(pos.x() * self._dpr), int(pos.y() * self._dpr))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.drawPixmap(self.rect(), self._bg,
                     QRect(0, 0, self._bg.width(), self._bg.height()))
        pos = self.mapFromGlobal(QCursor.pos())
        c = self._color_at(pos)
        # 8x8 像素网格放大
        cell, grid = 22, 8
        side = cell * grid
        mx, my = pos.x() + 24, pos.y() + 24
        if mx + side > self.width():
            mx = pos.x() - side - 24
        if my + side + 64 > self.height():
            my = pos.y() - side - 64
        p.fillRect(QRect(mx, my, side, side), QColor("#000"))
        for gy in range(grid):
            for gx in range(grid):
                pc = self._bg_image.pixelColor(
                    int((pos.x() + gx - grid // 2) * self._dpr),
                    int((pos.y() + gy - grid // 2) * self._dpr))
                p.fillRect(QRect(mx + gx * cell, my + gy * cell, cell - 1, cell - 1), pc)
        p.setPen(QPen(QColor("#ffffff"), 2))
        p.drawRect(QRect(mx + (grid // 2) * cell, my + (grid // 2) * cell, cell, cell))

        box = QRect(mx, my + side + 8, side, 54)
        p.fillRect(box, QColor(20, 20, 22, 230))
        p.fillRect(QRect(box.x(), box.y(), 40, 54), c)
        p.setPen(QColor("#ffffff"))
        p.setFont(QFont("Consolas", 11, QFont.Weight.Bold))
        hexname = f"#{c.red():02X}{c.green():02X}{c.blue():02X}"
        p.drawText(box.adjusted(48, 4, -4, -4), Qt.AlignmentFlag.AlignLeft,
                   f"{hexname}\nRGB {c.red()},{c.green()},{c.blue()}\n点击复制 HEX")
        p.setFont(QFont("Microsoft YaHei", 10))
        p.setPen(QColor(255, 255, 255, 180))
        p.drawText(QRect(0, 0, self.width(), 36), Qt.AlignmentFlag.AlignCenter,
                   "移动鼠标取色 · 单击复制 · Esc 退出")

    def mousePressEvent(self, e):
        c = self._color_at(e.position().toPoint())
        hexname = f"#{c.red():02X}{c.green():02X}{c.blue():02X}"
        QGuiApplication.clipboard().setText(hexname)
        self.picked.emit(hexname)
        self.close()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()


# --------------------------------------------------------------------------- 标尺
class Ruler(QWidget):
    def __init__(self):
        super().__init__(None)
        self._gb = ScreenGrabber()
        self._bg = self._gb.capture()
        self._dpr = self._gb.dpr
        self._a: QPoint | None = None
        self._b: QPoint | None = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setGeometry(self._gb.logical_rect)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setOpacity(0.35)
        p.drawPixmap(self.rect(), self._bg,
                     QRect(0, 0, self._bg.width(), self._bg.height()))
        p.setOpacity(1.0)
        if self._a and self._b:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(QColor("#4a9eff"), 2))
            p.drawLine(self._a, self._b)
            for pt in (self._a, self._b):
                p.setBrush(QColor("#ffffff"))
                p.drawEllipse(pt, 4, 4)
            px = math.hypot(self._b.x() - self._a.x(), self._b.y() - self._a.y()) * self._dpr
            screen = QGuiApplication.screenAt(self._b) or QGuiApplication.primaryScreen()
            dpi = screen.logicalDotsPerInch() if screen else 96
            cm = px / dpi * 2.54
            text = f"{px:.0f} px   ≈ {cm:.2f} cm"
            mid = (self._a + self._b) / 2
            box = QRect(mid.x() - 90, mid.y() - 40, 180, 26)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(20, 20, 22, 230))
            p.drawRoundedRect(box, 5, 5)
            p.setPen(QColor("#ffffff"))
            p.setFont(QFont("Microsoft YaHei", 9))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        else:
            p.setPen(QColor(255, 255, 255, 200))
            p.setFont(QFont("Microsoft YaHei", 11))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                       "拖动测量两点距离（Esc 退出）")

    def mousePressEvent(self, e):
        self._a = e.position().toPoint()
        self._b = self._a
        self.update()

    def mouseMoveEvent(self, e):
        if self._a and e.buttons() & Qt.MouseButton.LeftButton:
            self._b = e.position().toPoint()
            self.update()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()


# --------------------------------------------------------------------------- 保存/剪贴板
def save_image(img: QImage, directory: str | Path | None = None, prefix: str = "乐图") -> str:
    directory = Path(directory or settings.save_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}.png"
    i = 1
    while path.exists():
        path = directory / f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}_{i}.png"
        i += 1
    # QImage.save() 失败只返回 False、不抛异常；不检查就会弹"已保存"但文件不存在
    if not img.save(str(path), "PNG"):
        raise OSError(f"图片写入失败：{path}")
    return str(path)
