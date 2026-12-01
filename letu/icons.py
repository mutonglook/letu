"""乐图 LeTu — 图标：全部用 QPainter 现画，不依赖外部图片资源。

为什么要手绘而不放 png/svg：
1. 换皮肤时图标要跟着变色（浅色皮肤用深灰、深色皮肤用浅灰），
   位图做不到，除非每个颜色都出一份。
2. 打包时少一堆资源文件，也避免高分屏下糊。
3. 体积小、线条细，接近 Windows 11 自带应用的观感。

`glyph_icon()` 返回 QIcon；同一个 (名字, 颜色, 尺寸) 会缓存，避免每次重画。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QIcon, QPainter,
                           QPainterPath, QPen, QPixmap)

_CACHE: dict[tuple, QIcon] = {}


# ---------------------------------------------------------------- 基础画笔
class _Pen:
    """按 24×24 的设计网格画线，自动缩放 + 抗锯齿。"""

    def __init__(self, p: QPainter, size: int, color: str, width: float = 1.55):
        self.p = p
        self.k = size / 24.0
        pen = QPen(QColor(color), width * self.k)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def line(self, x1, y1, x2, y2):
        self.p.drawLine(QPointF(x1 * self.k, y1 * self.k), QPointF(x2 * self.k, y2 * self.k))

    def poly(self, pts, close=False):
        path = QPainterPath(QPointF(pts[0][0] * self.k, pts[0][1] * self.k))
        for x, y in pts[1:]:
            path.lineTo(x * self.k, y * self.k)
        if close:
            path.closeSubpath()
        self.p.drawPath(path)

    def rect(self, x, y, w, h, r=0.0):
        rr = QRectF(x * self.k, y * self.k, w * self.k, h * self.k)
        if r:
            self.p.drawRoundedRect(rr, r * self.k, r * self.k)
        else:
            self.p.drawRect(rr)

    def ellipse(self, cx, cy, rx, ry=None):
        ry = rx if ry is None else ry
        self.p.drawEllipse(QPointF(cx * self.k, cy * self.k), rx * self.k, ry * self.k)

    def arc(self, x, y, w, h, start, span):
        self.p.drawArc(QRectF(x * self.k, y * self.k, w * self.k, h * self.k),
                       int(start * 16), int(span * 16))

    def dot(self, cx, cy, r):
        self.p.setBrush(QColor(self.p.pen().color()))
        self.p.drawEllipse(QPointF(cx * self.k, cy * self.k), r * self.k, r * self.k)
        self.p.setBrush(Qt.BrushStyle.NoBrush)

    def fill_poly(self, pts):
        """实心小三角：箭头头部在这个尺度下必须填实，否则只剩一个点。"""
        path = QPainterPath(QPointF(pts[0][0] * self.k, pts[0][1] * self.k))
        for x, y in pts[1:]:
            path.lineTo(x * self.k, y * self.k)
        path.closeSubpath()
        self.p.setBrush(QColor(self.p.pen().color()))
        self.p.setPen(Qt.PenStyle.NoPen)
        self.p.drawPath(path)


# ---------------------------------------------------------------- 各图标
def _draw(name: str, p: QPainter, size: int, color: str) -> None:
    pen = _Pen(p, size, color)

    if name in ("prev", "chevron_left"):
        pen.poly([(14.6, 5.4), (8.6, 12), (14.6, 18.6)])
    elif name == "image":
        # 细线图片：矩形 + 圆点 + 山形（空状态 / 导航共用）
        pen.rect(3.5, 5.0, 17.0, 14.0, r=2.0)
        pen.dot(8.6, 9.6, 1.6)
        pen.poly([(5.2, 17.0), (10.0, 12.6), (13.0, 15.4), (16.6, 11.4), (18.8, 13.7)])
    elif name == "zap":
        # 闪电：性能页
        pen.poly([(13.2, 3.5), (6.0, 13.2), (11.0, 13.2), (10.0, 20.5), (17.8, 10.2),
                  (12.8, 10.2), (13.2, 3.5)])
    elif name == "keyboard":
        # 键盘：圆角矩形 + 两排键点 + 空格条
        pen.rect(3.0, 6.5, 18.0, 11.0, r=1.8)
        for gx in (6.4, 9.2, 12.0, 14.8, 17.6):
            pen.dot(gx, 10.0, 0.55)
        pen.line(7.5, 14.2, 16.5, 14.2)
    elif name == "palette":
        # 调色盘：外观页
        pen.ellipse(12.0, 12.0, 8.2)
        pen.dot(9.0, 9.4, 1.0)
        pen.dot(14.6, 8.8, 1.0)
        pen.dot(16.4, 12.6, 1.0)
        pen.poly([(9.4, 13.6), (7.4, 16.4), (11.0, 16.8), (10.6, 14.0)], close=True)
    elif name in ("next", "chevron_right"):
        pen.poly([(9.4, 5.4), (15.4, 12), (9.4, 18.6)])
    elif name == "search":
        # 放大镜：命令面板 / 搜索入口专用，和缩放的「放大镜 + 十字」区分开
        pen.ellipse(10.2, 10.2, 6.0)
        pen.line(15.0, 15.0, 20.2, 20.2)
    elif name in ("zoom_in", "zoom_out"):
        pen.ellipse(10.5, 10.5, 6.2)
        pen.line(15.6, 15.6, 20, 20)
        pen.line(7.6, 10.5, 13.4, 10.5)
        if name == "zoom_in":
            pen.line(10.5, 7.6, 10.5, 13.4)
    elif name == "fit":
        for (x1, y1, x2, y2) in ((4, 8, 4, 4), (4, 4, 8, 4),
                                 (16, 4, 20, 4), (20, 4, 20, 8),
                                 (20, 16, 20, 20), (20, 20, 16, 20),
                                 (8, 20, 4, 20), (4, 20, 4, 16)):
            pen.line(x1, y1, x2, y2)
    elif name == "rotate":
        # 顺时针回转：4/5 圆弧 + 缺口处一个实心小箭头
        pen.arc(4.4, 4.4, 15.2, 15.2, 104, 258)
        pen.fill_poly([(10.0, 2.0), (15.6, 4.6), (10.0, 7.2)])
    elif name == "edit":
        # 铅笔：笔身 + 笔尖分界 + 笔尾短横，末端削成尖
        pen.poly([(4.4, 19.6), (5.8, 14.6), (14.8, 5.6), (18.4, 9.2),
                  (9.4, 18.2)], True)
        pen.line(13.2, 7.2, 16.8, 10.8)
    elif name == "ocr":
        # 扫描框四角 + 两行字：比"整框 + 三行"更轻，也更像识别
        for (x1, y1, x2, y2) in ((4, 8.6, 4, 4), (4, 4, 8.6, 4),
                                 (15.4, 4, 20, 4), (20, 4, 20, 8.6),
                                 (20, 15.4, 20, 20), (20, 20, 15.4, 20),
                                 (8.6, 20, 4, 20), (4, 20, 4, 15.4)):
            pen.line(x1, y1, x2, y2)
        pen.line(8.2, 10.4, 15.8, 10.4)
        pen.line(8.2, 13.8, 13.2, 13.8)
    elif name == "copy":
        # 两张错位叠放的圆角纸片：后片只画右上，前片画全
        pen.poly([(9.2, 3.6), (18.4, 3.6), (20.4, 5.6), (20.4, 14.8)])
        pen.rect(3.6, 7.6, 12.8, 12.8, 2.4)
    elif name == "paste":
        # 剪贴板：上方夹子 + 下方纸张，表示"粘贴剪贴板图片"
        pen.rect(5.6, 6.4, 18.4, 19.6, 2.0)
        pen.rect(9.0, 3.4, 15.0, 7.8, 1.2)
    elif name == "folder":
        pen.poly([(3.5, 18.5), (3.5, 5.5), (9.5, 5.5), (11.5, 8), (20.5, 8), (20.5, 18.5)],
                 True)
    elif name == "sliders":
        for y, x in ((7.0, 9.0), (12.0, 15.0), (17.0, 7.0)):
            pen.line(3.5, y, 20.5, y)
            pen.dot(x, y, 2.0)
    elif name == "more":
        for x in (6.5, 12, 17.5):
            pen.dot(x, 12, 1.5)
    elif name == "update":
        # 环形箭头：右上缺口 + 箭头，表示"检查 / 更新"
        pen.arc(4.6, 4.6, 14.8, 14.8, 70, 250)
        pen.fill_poly([(17.6, 3.6), (20.4, 7.4), (15.8, 8.0)])
    elif name == "rollback":
        # 回退箭头：左向圆弧 + 实心箭头
        pen.arc(4.6, 4.6, 14.8, 14.8, 110, 250)
        pen.fill_poly([(6.4, 3.4), (3.6, 7.2), (8.2, 7.8)])
    elif name == "log":
        # 文档：折角 + 三行文字
        pen.poly([(5.5, 3.5), (15.5, 3.5), (19, 7), (19, 20.5), (5.5, 20.5)], True)
        pen.line(15.5, 3.5, 15.5, 7)
        pen.line(15.5, 7, 19, 7)
        for y in (11, 14, 17):
            pen.line(8.5, y, 16, y)
    elif name == "close":
        pen.line(6.5, 6.5, 17.5, 17.5)
        pen.line(17.5, 6.5, 6.5, 17.5)
    elif name == "min":
        pen.line(6, 12, 18, 12)
    elif name == "max":
        pen.rect(6.5, 6.5, 11, 11)
    elif name == "restore":
        pen.rect(5.5, 8.5, 10, 10)
        pen.poly([(8.5, 8.5), (8.5, 5.5), (18.5, 5.5), (18.5, 15.5), (15.5, 15.5)])
    elif name == "sidebar":
        pen.rect(3.5, 5, 17, 14, 2.5)
        pen.line(9.5, 5, 9.5, 19)
    elif name == "speak":
        pen.poly([(4, 10), (7.5, 10), (12, 6), (12, 18), (7.5, 14), (4, 14)], True)
        pen.arc(11.5, 7.5, 8, 9, -60, 120)
        pen.arc(13.5, 5, 9, 14, -55, 110)
    elif name == "book":
        pen.poly([(4, 6), (11, 7.5), (11, 19), (4, 17.5)], True)
        pen.poly([(20, 6), (13, 7.5), (13, 19), (20, 17.5)], True)
        pen.line(11, 7.5, 13, 7.5)
    elif name == "pin":
        pen.poly([(9, 4), (15, 4), (14, 10), (18, 13), (6, 13), (10, 10)], True)
        pen.line(12, 13, 12, 20)
    elif name == "trash":
        pen.line(4.5, 7, 19.5, 7)
        pen.poly([(7, 7), (8, 20), (16, 20), (17, 7)])
        pen.poly([(9, 7), (9, 4.5), (15, 4.5), (15, 7)])
    elif name == "grid":
        for cx in (8, 16):
            for cy in (8, 16):
                pen.rect(cx - 3.2, cy - 3.2, 6.4, 6.4, 1.5)
    elif name == "info":
        pen.ellipse(12, 12, 8.4)
        pen.line(12, 11, 12, 16.5)
        pen.dot(12, 8.2, 1.0)
    elif name == "compare":
        pen.rect(3.5, 5.5, 8, 13, 1.5)
        pen.rect(12.5, 5.5, 8, 13, 1.5)
    elif name == "folder_open":
        pen.poly([(3.4, 19), (5.2, 10.4), (21.4, 10.4), (19.6, 19)], True)
        pen.poly([(3.4, 19), (3.4, 5.6), (9.2, 5.6), (11.2, 8.2), (16.6, 8.2)])

    elif name == "print":
        # 打印机：出纸口 + 机身 + 一张正在吐出的纸
        pen.poly([(6.5, 8.2), (6.5, 3.8), (17.5, 3.8), (17.5, 8.2)])
        pen.rect(3.5, 8.2, 17, 8.2, 1.8)
        pen.poly([(6.5, 14.4), (6.5, 20.2), (17.5, 20.2), (17.5, 14.4)])
        pen.dot(17.2, 11.2, 1.05)
    elif name == "wallpaper":
        # 显示器里一张照片：外框 + 山峦 + 底座
        pen.rect(3.2, 3.8, 17.6, 13.4, 2.0)
        pen.line(12, 16.4, 12, 20.2)
        pen.line(8.6, 20.2, 15.4, 20.2)
        pen.poly([(5.6, 14.2), (10, 9.2), (13, 12.4), (14.6, 10.8), (18.4, 14.2)])
        pen.dot(16.2, 7.6, 1.3)
    elif name == "text_tool":
        # 大写 T：文字标注
        pen.line(4.4, 5.4, 19.6, 5.4)
        pen.line(12, 5.4, 12, 19.2)
        pen.line(9.2, 19.2, 14.8, 19.2)
    elif name == "number":
        # 圆圈里的 1：步骤序号
        pen.ellipse(12, 12, 8.6)
        pen.line(10.2, 9.2, 12.8, 7.8)
        pen.line(12.8, 7.8, 12.8, 16.2)
    elif name == "select":
        # 指针（选择 / 不画）
        pen.poly([(5.2, 3.6), (5.2, 19.2), (9.4, 15.4), (12.4, 20.8),
                  (14.6, 19.6), (11.6, 14.4), (17.6, 13.4)], True)
    elif name == "eraser":
        pen.poly([(3.8, 14.4), (10.4, 5.2), (19.6, 11.4), (13.4, 20)], True)
        pen.line(3.8, 20, 20.2, 20)

    elif name == "textpick":
        # 取字：四角选区 + 文本光标，一眼是"在图上框文字"
        for (x1, y1, x2, y2) in ((4, 8.4, 4, 4.6), (4, 4.6, 8.2, 4.6),
                                 (13.4, 4.6, 17.4, 4.6), (17.4, 4.6, 17.4, 8.4),
                                 (17.4, 13.6, 17.4, 17.4), (17.4, 17.4, 13.4, 17.4),
                                 (8.2, 17.4, 4, 17.4), (4, 17.4, 4, 13.6)):
            pen.line(x1, y1, x2, y2)
        pen.line(10.7, 8.2, 10.7, 14.2)
        pen.line(9.1, 8.2, 12.3, 8.2)
        pen.line(9.1, 14.2, 12.3, 14.2)
    elif name == "translate":
        # A + 文 并排：19px 下仍能分出"翻译"，比 A/文/箭头三件套干净
        pen.poly([(2.4, 12.2), (6.0, 4.2), (9.6, 12.2)])
        pen.line(3.9, 9.2, 8.1, 9.2)
        pen.line(12.6, 8.2, 21.4, 8.2)
        pen.line(13.8, 10.8, 20.6, 19.8)
        pen.line(19.8, 10.8, 15.2, 19.8)
    # ---- 标注工具 ----
    elif name == "sq":
        pen.rect(4, 5.5, 16, 13, 1.5)
    elif name == "circle":
        pen.ellipse(12, 12, 8, 6.5)
    elif name == "arrow":
        pen.line(5, 19, 18.5, 5.5)
        pen.poly([(18.5, 5.5), (13, 6.4), (17.6, 11)])
    elif name == "pen":
        pen.poly([(5, 19), (6.4, 14.4), (14.6, 6.2), (17.8, 9.4), (9.6, 17.6)], True)
    elif name == "hl":
        pen.poly([(6, 15), (13, 5.5), (18.5, 9.5), (11.5, 19)], True)
        pen.line(5, 20.5, 19, 20.5)
    elif name == "mosaic":
        for cx in (7.5, 12, 16.5):
            for cy in (7.5, 12, 16.5):
                pen.rect(cx - 1.6, cy - 1.6, 3.2, 3.2)
    elif name == "blur":
        pen.ellipse(12, 12, 7.0)
        pen.arc(6.5, 6.5, 11, 11, -40, 90)
        pen.arc(8.5, 9.5, 11, 11, 120, 80)
    elif name == "undo":
        pen.arc(6, 7, 12, 11, 30, 300)
        pen.poly([(6, 11), (10.5, 10.2), (9.4, 14.6)])
    elif name == "redo":
        pen.arc(6, 7, 12, 11, -30, -300)
        pen.poly([(18, 11), (13.5, 10.2), (14.6, 14.6)])
    else:  # 兜底：画个圆，至少不空白
        pen.ellipse(12, 12, 7.5)


def _screen_dpr() -> float:
    """高分屏比例：图标按物理像素画，显示时才不会被"抽细"成灰线。"""
    try:
        scr = QGuiApplication.primaryScreen()
        return max(1.0, min(3.0, float(scr.devicePixelRatio()) if scr else 1.0))
    except Exception:
        return 1.0


def _make(name: str, color: str, size: int, dpr: float = 1.0) -> QPixmap:
    px = max(1, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if name.startswith("text:"):
        txt = name[5:]
        f = QFont("Microsoft YaHei UI", int(px * 0.52), QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(QColor(color))
        p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, txt)
    elif name.startswith("w:"):
        # 线宽预览：一条横线，粗细就是实际笔宽（24 网格换算）
        try:
            lw = max(1.0, float(name[2:]))
        except ValueError:
            lw = 2.0
        pen = QPen(QColor(color), max(1.0, lw * px / 24.0))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(3 * px / 24, px / 2), QPointF(21 * px / 24, px / 2))
    else:
        _draw(name, p, px, color)
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def glyph_pixmap(name: str, color: str, size: int = 22) -> QPixmap:
    return _make(name, color, size, _screen_dpr())


def glyph_icon(name: str, color: str, size: int = 22) -> QIcon:
    dpr = _screen_dpr()
    key = (name, color, size, dpr)
    ic = _CACHE.get(key)
    if ic is None:
        ic = QIcon(_make(name, color, size, dpr))
        _CACHE[key] = ic
    return ic


def clear_cache() -> None:
    _CACHE.clear()


# ---------------------------------------------------------------- 程序图标
def check_mark_png(color: str = "#ffffff") -> str:
    """生成"已勾选"的对勾 PNG，供 QSS 用（Qt 样式表不支持 data URI）。

    颜色变化时要重新生成，所以文件名带上颜色值；否则换了皮肤还用旧颜色的图。
    """
    from PySide6.QtGui import QPen

    from .config import data_dir

    if QGuiApplication.instance() is None:      # 还没建 app，画不了 QPixmap
        return ""
    path = data_dir() / f"ui_check_{color.lstrip('#')}.png"
    if path.exists() and path.stat().st_size > 0:
        return path.as_posix()
    pm = QPixmap(28, 28)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor("#ffffff"), 3.4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.drawPolyline([QPointF(6, 14.5), QPointF(11.5, 20), QPointF(22, 8)])
    p.end()
    try:
        pm.save(str(path), "PNG")
    except Exception:
        return ""
    return path.as_posix()


def app_pixmap(size: int = 256) -> QPixmap:
    """应用图标：石墨灰圆角方块 + 银灰照片轮廓（高级灰，不带彩色强调色）。

    颜色全是中性灰阶，所以在白色标题栏、深色任务栏、浅色托盘上都不会"跳"，
    也不会像旧版蓝色那样和 Fluent 的中性界面打架。
    图形按 256 网格设计，按比例缩放到任意尺寸，16px 下仍能看出"一张照片"。
    """
    from PySide6.QtGui import QLinearGradient

    s = max(8, int(size))
    pm = QPixmap(s, s)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    k = s / 256.0

    plate = QRectF(3 * k, 3 * k, 250 * k, 250 * k)
    grad = QLinearGradient(plate.topLeft(), plate.bottomRight())
    grad.setColorAt(0.0, QColor("#565b62"))
    grad.setColorAt(0.45, QColor("#3a3e44"))
    grad.setColorAt(1.0, QColor("#23262a"))
    p.setBrush(grad)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(plate, 58 * k, 58 * k)

    # 顶部一道极淡高光，避免整块灰看起来是"死"的
    p.save()
    p.setClipPath(_round_path(plate, 58 * k))
    hl = QLinearGradient(QPointF(0, 3 * k), QPointF(0, 120 * k))
    hl.setColorAt(0.0, QColor(255, 255, 255, 30))
    hl.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.setBrush(hl)
    p.drawRect(QRectF(3 * k, 3 * k, 250 * k, 150 * k))
    p.restore()

    # 外描边：深色底上勾一圈浅灰，边界才利落
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 34), max(1.0, 1.6 * k)))
    p.drawRoundedRect(plate.adjusted(0.8 * k, 0.8 * k, -0.8 * k, -0.8 * k),
                      57 * k, 57 * k)

    # 照片：银灰细边框 + 山峦 + 太阳
    frame = QRectF(54 * k, 66 * k, 148 * k, 124 * k)
    p.setPen(QPen(QColor("#e7e9ec"), max(1.4, 9 * k)))
    p.setBrush(QColor(255, 255, 255, 16))
    p.drawRoundedRect(frame, 16 * k, 16 * k)

    pen = QPen(QColor("#e7e9ec"), max(1.4, 9 * k))
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    mountain = QPainterPath(QPointF(70 * k, 176 * k))
    mountain.lineTo(112 * k, 122 * k)
    mountain.lineTo(143 * k, 154 * k)
    mountain.lineTo(161 * k, 134 * k)
    mountain.lineTo(187 * k, 176 * k)
    p.drawPath(mountain)

    p.setBrush(QColor("#e7e9ec"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QPointF(170 * k, 95 * k), 11 * k, 11 * k)
    p.end()
    return pm


def _round_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def app_icon() -> QIcon:
    """任务栏 / 托盘 / exe 图标：多尺寸一次性塞进去，小图标不糊。"""
    ic = QIcon()
    for s in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
        ic.addPixmap(app_pixmap(s))
    return ic


def swatch_pixmap(color: str, size: int = 24) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(1, 1, size - 2, size - 2, size * 0.24, size * 0.24)
    p.end()
    return pm


def swatch_icon(color: str, size: int = 20) -> QIcon:
    """当前颜色的指示图标：一个圆角色块。

    描边按亮度取反——浅色块用黑描边、深色块用白描边，否则在白面板或
    深色工具条上会"消失"。
    """
    key = ("swatch", color.lower(), size)
    ic = _CACHE.get(key)
    if ic is not None:
        return ic
    c = QColor(color)
    lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    ring = QColor(0, 0, 0, 80) if lum > 140 else QColor(255, 255, 255, 70)
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = QRectF(1.5, 1.5, size - 3, size - 3)
    p.setBrush(c)
    p.setPen(QPen(ring, 1.4))
    p.drawRoundedRect(r, size * 0.26, size * 0.26)
    p.end()
    ic = QIcon(pm)
    _CACHE[key] = ic
    return ic
