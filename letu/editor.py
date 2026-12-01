"""乐图 LeTu — 图片编辑（标记 / 框选 / 裁剪 / 调色 / 滤镜 / 水印）。

参考主流修图工具（美图秀秀、Snipaste、QQ 截图）的**基础功能**清单，v2.4 补齐了
「标记图片」这一块：矩形 / 椭圆框选、箭头、画笔、荧光笔、文字、步骤序号、
马赛克、局部模糊，外加框选裁剪、颜色、线宽、撤销 / 重做 / 清除。

设计原则：

1. **所有操作都在「原图 + 参数 + 标记列表」上重算**，而不是链式改像素。
   撤销就是弹掉一个标记，画质不会因反复应用而劣化。
2. **标记用归一化坐标（0..1）存**。裁剪 / 旋转 / 翻转会改变图的尺寸，
   归一化后标记仍按比例贴在原位置；渲染时按当前结果图的实际像素还原。
3. 标记最终烘焙进 `result_image`（全分辨率），画布只显示一份缩放预览，
   所以大图拖滑杆也不会每帧重算全尺寸。

绘制复用了截图子系统的 `_Shape` / `_paint_shape`，两套标注的手感与外观完全一致。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QGuiApplication, QImage, QKeySequence,
                           QPainter, QPainterPath, QPen, QShortcut, QTransform)
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QPushButton,
                               QSlider, QSpinBox, QToolButton, QVBoxLayout, QWidget)

from . import theme
from .capture import _Shape, _paint_shape
from .config import APP_NAME, settings
from .frameless import FramelessDialog, TitleStrip
from .icons import glyph_icon, swatch_icon


# --------------------------------------------------------------------------- 数据
@dataclass
class EditParams:
    brightness: int = 0      # -100..100
    contrast: int = 0
    saturation: int = 0
    filter: str = "原图"
    rotate: int = 0
    flip_h: bool = False
    flip_v: bool = False
    crop: tuple[int, int, int, int] | None = None
    wm_text: str = ""
    wm_pos: str = "右下"
    wm_size: int = 28
    wm_opacity: int = 70
    wm_color: str = "#ffffff"
    wm_tile: bool = False


@dataclass
class Mark:
    """一条标记。pts 是归一化坐标；text / number 给文字与序号用。"""
    kind: str
    pts: list[tuple[float, float]] = field(default_factory=list)
    color: str = "#e0453c"
    width: int = 4
    text: str = ""
    number: int = 1


FILTERS = ["原图", "黑白", "复古", "冷调", "暖调", "反色", "锐化", "柔化"]

# (工具 key, 提示, 图标名)。顺序即工具条顺序。
TOOLS = [
    ("select", "选择（不绘制）", "select"),
    ("rect", "矩形框选 / 画方框", "sq"),
    ("ellipse", "椭圆框选", "circle"),
    ("arrow", "箭头指引", "arrow"),
    ("pen", "画笔（自由涂鸦）", "pen"),
    ("highlight", "荧光笔（半透明标注）", "hl"),
    ("text", "添加文字", "text_tool"),
    ("number", "步骤序号", "number"),
    ("mosaic", "马赛克（遮挡隐私）", "mosaic"),
    ("blur", "局部模糊 / 虚化", "blur"),
    ("crop", "框选裁剪", "fit"),
]

COLORS = ["#e0453c", "#f0a020", "#2f7cf6", "#21a366", "#ffffff", "#1a1a1a"]
WIDTHS = [2, 4, 8, 14]


def _qimage_to_np(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format.Format_RGB888)
    h, w, bpl = img.height(), img.width(), img.bytesPerLine()
    arr = np.frombuffer(bytes(img.constBits()), np.uint8, count=h * bpl)
    return arr.reshape(h, bpl)[:, : w * 3].reshape(h, w, 3).copy()


def _np_to_qimage(arr: np.ndarray) -> QImage:
    arr = np.ascontiguousarray(arr.astype(np.uint8))
    h, w, _ = arr.shape
    return QImage(arr.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()


def apply_params(src: QImage, p: EditParams) -> QImage:
    img = src
    if p.crop:
        img = img.copy(QRect(*p.crop))
    if p.flip_h or p.flip_v:
        img = img.mirrored(p.flip_h, p.flip_v)
    if p.rotate % 360:
        img = img.transformed(_rot_transform(p.rotate))

    arr = _qimage_to_np(img).astype(np.float32)

    if p.filter == "黑白":
        g = arr @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        arr = np.stack([g] * 3, axis=-1)
    elif p.filter == "复古":
        g = arr @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        arr = np.stack([g * 1.07 + 28, g * 0.98 + 12, g * 0.82], axis=-1)
    elif p.filter == "冷调":
        arr = arr * np.array([0.92, 1.0, 1.08], dtype=np.float32)
    elif p.filter == "暖调":
        arr = arr * np.array([1.09, 1.0, 0.9], dtype=np.float32)
    elif p.filter == "反色":
        arr = 255.0 - arr
    elif p.filter == "锐化":
        blur = _box_blur(arr, 2)
        arr = arr + (arr - blur) * 1.1
    elif p.filter == "柔化":
        arr = _box_blur(arr, 3)

    if p.saturation:
        g = arr @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        g = g[:, :, None]
        k = 1.0 + p.saturation / 100.0
        arr = g + (arr - g) * k

    if p.brightness:
        arr = arr + p.brightness * 1.28

    if p.contrast:
        k = 1.0 + p.contrast / 100.0
        arr = (arr - 128.0) * k + 128.0

    arr = np.clip(arr, 0, 255)
    out = _np_to_qimage(arr)

    if p.wm_text.strip():
        out = watermark(out, p)
    return out


def _rot_transform(deg: int):
    t = QTransform()
    t.rotate(deg)
    return t


# --------------------------------------------------------------------------- 几何链
# apply_params 的几何顺序固定为「裁剪 → 镜像 → 旋转」。标记存的是"当前结果图"
# 的归一化坐标，任何几何变化都必须把旧结果图上的点先反推回原图，再按新参数
# 映射回去；否则旋转 90° 后 (x,y) 会被当成 (x*h, y*w)，标记整体跑偏。
def _geom_info(p: EditParams, w: int, h: int):
    r = (QRect(*p.crop).intersected(QRect(0, 0, w, h)) if p.crop
         else QRect(0, 0, w, h))
    rot = p.rotate % 360
    rt = _rot_transform(rot) if rot else QTransform()
    br = rt.mapRect(QRect(0, 0, r.width(), r.height())) if rot \
        else QRect(0, 0, r.width(), r.height())
    return r, rt, br, QSize(br.width(), br.height())


def _geom_map(pt: QPointF, p: EditParams, w: int, h: int) -> QPointF:
    """原图像素 → 当前结果图像素。"""
    r, rt, br, _ = _geom_info(p, w, h)
    x, y = pt.x() - r.x(), pt.y() - r.y()
    if p.flip_h:
        x = r.width() - x
    if p.flip_v:
        y = r.height() - y
    if p.rotate % 360:
        q = rt.map(QPointF(x, y))
        x, y = q.x() - br.left(), q.y() - br.top()
    return QPointF(x, y)


def _geom_unmap(pt: QPointF, p: EditParams, w: int, h: int) -> QPointF:
    """当前结果图像素 → 原图像素（上面的逆过程）。"""
    r, rt, br, _ = _geom_info(p, w, h)
    x, y = pt.x(), pt.y()
    if p.rotate % 360:
        q = QPointF(x + br.left(), y + br.top())
        inv, ok = rt.inverted()
        u = inv.map(q) if ok else q
        x, y = u.x(), u.y()
    if p.flip_h:
        x = r.width() - x
    if p.flip_v:
        y = r.height() - y
    return QPointF(x + r.x(), y + r.y())


def _box_blur(arr: np.ndarray, radius: int) -> np.ndarray:
    k = max(1, radius)
    pad = np.pad(arr, ((k, k), (k, k), (0, 0)), mode="edge")
    acc = np.zeros_like(arr)
    count = 0
    step = max(1, k // 2)
    for dy in range(-k, k + 1, step):
        for dx in range(-k, k + 1, step):
            acc += pad[k + dy:k + dy + arr.shape[0], k + dx:k + dx + arr.shape[1]]
            count += 1
    return acc / max(1, count)


def watermark(img: QImage, p: EditParams) -> QImage:
    out = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    color = QColor(p.wm_color)
    color.setAlpha(int(255 * p.wm_opacity / 100))
    font = QFont("Microsoft YaHei", p.wm_size)
    painter.setFont(font)
    painter.setPen(color)
    fm = painter.fontMetrics()
    tw, th = fm.horizontalAdvance(p.wm_text), fm.height()
    margin = max(12, p.wm_size // 2)
    if p.wm_tile:
        step_x, step_y = tw + p.wm_size * 3, th * 3
        for y in range(margin, out.height(), step_y):
            for x in range(margin, out.width(), step_x):
                painter.save()
                painter.translate(x, y)
                painter.rotate(-25)
                painter.drawText(0, 0, p.wm_text)
                painter.restore()
    else:
        pos = p.wm_pos
        x = {"左": margin, "中": (out.width() - tw) // 2, "右": out.width() - tw - margin}
        y = {"上": margin + th, "中": (out.height() + th) // 2, "下": out.height() - margin}
        px = x[pos[0]] if pos[0] in x else x["右"]
        py = y[pos[-1]] if pos[-1] in y else y["下"]
        painter.drawText(QPoint(px, py), p.wm_text)
    painter.end()
    return out


# --------------------------------------------------------------------------- 标记渲染
def render_marks(img: QImage, marks: list[Mark]) -> QImage:
    """把归一化标记烘焙到全分辨率图上。线宽按图像尺寸等比放大，导出不糊。"""
    if not marks:
        return img
    out = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    w, h = out.width(), out.height()
    k = max(1.0, max(w, h) / 900.0)
    for m in marks:
        if not m.pts:
            continue
        pts = [QPointF(x * w, y * h) for x, y in m.pts]
        lw = max(2, int(round(m.width * k)))
        shape = _Shape(m.kind, pts[0], pts[-1] if len(pts) > 1 else pts[0],
                       QColor(m.color), lw, m.text,
                       pts if m.kind in ("pen", "highlight") else [], m.number)
        _paint_shape(p, shape, out)
    p.end()
    return out


# --------------------------------------------------------------------------- 画布
class _Canvas(QWidget):
    cropSelected = Signal(QRect)
    markAdded = Signal(object)      # Mark

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image: QImage | None = None
        self._origin: QPoint | None = None
        self.sel = QRect()
        self.crop_mode = False
        self.tool = "select"
        self.color = COLORS[0]
        self.line_width = 4          # 不能叫 width：会盖掉 QWidget.width()
        self.live: Mark | None = None
        self.setMinimumSize(420, 320)
        self.setMouseTracking(True)

    def set_image(self, img: QImage):
        self.image = img
        self.update()

    def _target(self) -> QRectF:
        if self.image is None or self.image.isNull():
            return QRectF()
        s = min((self.width() - 16) / self.image.width(),
                (self.height() - 16) / self.image.height(), 4.0)
        w, h = self.image.width() * s, self.image.height() * s
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    @staticmethod
    def _clamp(v: float) -> float:
        return max(0.0, min(1.0, v))

    def _norm(self, pos: QPointF) -> tuple[float, float]:
        t = self._target()
        if t.isEmpty():
            return (0.0, 0.0)
        return (self._clamp((pos.x() - t.x()) / t.width()),
                self._clamp((pos.y() - t.y()) / t.height()))

    def _to_widget(self, m: Mark) -> list[QPointF]:
        t = self._target()
        return [QPointF(t.x() + x * t.width(), t.y() + y * t.height())
                for x, y in m.pts]

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 8, 8)
        p.setClipPath(clip)
        p.fillRect(self.rect(), QColor("#1b1c1f"))
        if self.image is None:
            p.setPen(QColor("#6b7076"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "没有图片")
            return
        target = self._target()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(target, QBrush(QColor("#2a2c30")))
        p.drawImage(target, self.image)
        p.setPen(QPen(QColor("#3a3d42"), 1))
        p.drawRect(target)

        # 裁剪框（框选裁剪工具）
        if self.sel.isValid() and self.crop_mode:
            p.setPen(QPen(QColor("#2f7cf6"), 1, Qt.PenStyle.DashLine))
            p.setBrush(QColor(47, 124, 246, 40))
            p.drawRect(self.sel)

        # 正在画的标记：轻量预览。马赛克 / 模糊只画虚框，等松手再烘焙。
        if self.live is not None and len(self.live.pts) >= 1:
            pts = self._to_widget(self.live)
            if self.live.kind in ("mosaic", "blur") and len(pts) >= 2:
                r = QRectF(pts[0], pts[-1]).normalized()
                p.setPen(QPen(QColor(self.live.color), 1.4, Qt.PenStyle.DashLine))
                p.setBrush(QColor(140, 140, 140, 45))
                p.drawRect(r)
            else:
                shape = _Shape(self.live.kind, pts[0],
                               pts[-1] if len(pts) > 1 else pts[0],
                               QColor(self.live.color), self.live.width,
                               self.live.text,
                               pts if self.live.kind in ("pen", "highlight") else [],
                               self.live.number)
                _paint_shape(p, shape, self.image)

    def _to_image_rect(self, widget_rect: QRect) -> QRect:
        target = self._target()
        if target.isEmpty() or self.image is None:
            return QRect()
        s = target.width() / self.image.width()
        x = (widget_rect.x() - target.x()) / s
        y = (widget_rect.y() - target.y()) / s
        w = widget_rect.width() / s
        h = widget_rect.height() / s
        return QRect(int(x), int(y), int(w), int(h)).intersected(
            QRect(0, 0, self.image.width(), self.image.height()))

    # ---------- 鼠标 ----------
    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self.crop_mode:
            self._origin = e.position().toPoint()
            self.sel = QRect(self._origin, self._origin)
            self.update()
            return
        if self.tool == "select":
            return
        n = self._norm(e.position())
        if self.tool == "text":
            text, ok = QInputDialog.getText(self, "添加文字", "标注文字：")
            if ok and text.strip():
                self.markAdded.emit(Mark("text", [n], self.color, self.line_width,
                                        text.strip()))
            return
        if self.tool == "number":
            self.markAdded.emit(Mark("number", [n], self.color, self.line_width))
            return
        self.live = Mark(self.tool, [n], self.color, self.line_width)
        self.update()

    def mouseMoveEvent(self, e):
        if self.crop_mode and self._origin:
            self.sel = QRect(self._origin, e.position().toPoint()).normalized()
            self.update()
            return
        if self.live is not None:
            n = self._norm(e.position())
            if self.live.kind in ("pen", "highlight"):
                self.live.pts.append(n)
            elif len(self.live.pts) >= 2:
                self.live.pts[-1] = n
            else:
                self.live.pts.append(n)
            self.update()

    def mouseReleaseEvent(self, _e):
        if self.crop_mode and self._origin:
            self._origin = None
            if self.sel.width() > 6 and self.sel.height() > 6:
                self.cropSelected.emit(self._to_image_rect(self.sel))
            self.sel = QRect()
            self.update()
            return
        if self.live is not None:
            m, self.live = self.live, None
            self.update()
            if len(m.pts) < 2:
                return
            a, b = m.pts[0], m.pts[-1]
            if m.kind in ("pen", "highlight") or \
                    abs(a[0] - b[0]) > 0.004 or abs(a[1] - b[1]) > 0.004:
                self.markAdded.emit(m)


# --------------------------------------------------------------------------- 编辑器窗口
class EditorDialog(FramelessDialog):
    def __init__(self, image: QImage, path: Path | None = None, parent=None):
        super().__init__(parent)
        self.src = image
        self.path = path
        self.params = EditParams()
        self.result_image: QImage | None = None
        self.marks: list[Mark] = []
        self._redo_marks: list[Mark] = []
        self._number = 1
        self._tool = "select"
        self._color = COLORS[0]
        self._width = 4
        self.setWindowTitle(f"{APP_NAME} · 编辑")
        self.resize(1120, 820)
        self.setMinimumSize(900, 620)
        self.body_layout.addWidget(TitleStrip(self, "编辑图片"))
        self._build()
        self._select_tool("rect")
        self._refresh()

    # ---------- 工具条 ----------
    def _build_toolbar(self) -> QWidget:
        bar = QWidget(self)
        bar.setObjectName("editToolBar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bar.setFixedHeight(44)
        h = QHBoxLayout(bar)
        h.setContentsMargins(8, 4, 8, 4)
        h.setSpacing(2)

        self._tool_buttons: dict[str, QToolButton] = {}
        icon = theme.icon_color()
        for key, tip, glyph in TOOLS:
            b = QToolButton(bar)
            b.setObjectName("editTool")
            b.setCheckable(True)
            b.setFixedSize(30, 30)
            b.setIconSize(QSize(18, 18))
            b.setIcon(glyph_icon(glyph, icon, 18))
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self._select_tool(k))
            self._tool_buttons[key] = b
            h.addWidget(b)

        h.addSpacing(4)
        h.addWidget(self._sep())
        h.addSpacing(4)
        self._swatches: list[QToolButton] = []
        for col in COLORS:
            b = QToolButton(bar)
            b.setObjectName("editSwatch")
            b.setCheckable(True)
            b.setFixedSize(24, 24)
            b.setIconSize(QSize(18, 18))
            b.setIcon(swatch_icon(col, 18))
            b.setToolTip(f"标记颜色 {col}")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, c=col: self._set_color(c))
            self._swatches.append(b)
            h.addWidget(b)

        h.addSpacing(4)
        h.addWidget(self._sep())
        h.addSpacing(4)
        self.width_box = QComboBox(bar)
        self.width_box.setFixedWidth(78)
        self.width_box.addItems([str(w) for w in WIDTHS])
        self.width_box.setCurrentIndex(1)
        self.width_box.setToolTip("标记线条粗细")
        self.width_box.currentIndexChanged.connect(self._set_width_index)
        h.addWidget(self.width_box)

        h.addSpacing(4)
        h.addWidget(self._sep())
        h.addSpacing(4)
        for glyph, tip, slot in (("undo", "撤销标记（Ctrl+Z）", self._undo_mark),
                                 ("redo", "重做标记（Ctrl+Shift+Z）", self._redo_mark),
                                 ("trash", "清除全部标记", self._clear_marks)):
            b = QToolButton(bar)
            b.setObjectName("editTool")
            b.setFixedSize(30, 30)
            b.setIconSize(QSize(18, 18))
            b.setIcon(glyph_icon(glyph, icon, 18))
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(slot)
            h.addWidget(b)
        h.addStretch(1)
        self._toolbar = bar
        return bar

    def _sep(self) -> QFrame:
        line = QFrame(self)
        line.setObjectName("editSep")
        line.setFixedSize(1, 20)
        return line

    # ---------- 主体 ----------
    def _build(self):
        outer = QVBoxLayout()
        outer.setContentsMargins(14, 10, 14, 12)
        outer.setSpacing(10)
        self.body_layout.addLayout(outer, 1)
        outer.addWidget(self._build_toolbar())

        row = QHBoxLayout()
        row.setSpacing(14)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(8)
        self.canvas = _Canvas(self)
        self.canvas.cropSelected.connect(self._on_crop)
        self.canvas.markAdded.connect(self._on_mark)
        left.addWidget(self.canvas, 1)
        tip = QLabel("选一个标记工具后在图上拖动；「框选裁剪」拖框裁图。"
                     "文字 / 序号点一下即可放置。所有改动都可在保存前撤销。")
        tip.setObjectName("settingHint")
        tip.setWordWrap(True)
        left.addWidget(tip)
        row.addLayout(left, 1)
        row.addWidget(self._build_panel())
        outer.addLayout(row, 1)

        QShortcut(QKeySequence("Ctrl+Z"), self, self._undo_mark)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, self._redo_mark)
        QShortcut(QKeySequence("Delete"), self, self._clear_marks)

    def _build_panel(self) -> QWidget:
        panel = QWidget()
        panel.setFixedWidth(300)
        panel.setObjectName("card")
        pv = QVBoxLayout(panel)
        pv.setContentsMargins(14, 14, 14, 14)
        pv.setSpacing(0)

        pv.addWidget(self._section("调色"))
        self.sliders: dict[str, QSlider] = {}
        for key, label in (("brightness", "亮度"), ("contrast", "对比度"),
                           ("saturation", "饱和度")):
            r = QHBoxLayout()
            lab = QLabel(label)
            lab.setObjectName("settingLabel")
            lab.setFixedWidth(52)
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(-100, 100)
            sl.valueChanged.connect(lambda _v, k=key: self._on_slider(k))
            val = QLabel("0")
            val.setObjectName("mono")
            val.setFixedWidth(30)
            r.addWidget(lab)
            r.addWidget(sl, 1)
            r.addWidget(val)
            pv.addLayout(r)
            self.sliders[key] = sl
            sl.setProperty("val_label", val)

        pv.addSpacing(8)
        pv.addWidget(self._section("滤镜"))
        self.filter_box = QComboBox()
        self.filter_box.addItems(FILTERS)
        self.filter_box.currentTextChanged.connect(self._on_filter)
        pv.addWidget(self.filter_box)

        pv.addSpacing(8)
        pv.addWidget(self._section("方向"))
        r = QHBoxLayout()
        for text, slot in (("↺ 90°", lambda: self._rotate(-90)),
                           ("↻ 90°", lambda: self._rotate(90)),
                           ("⇋", lambda: self._flip(True)),
                           ("⇅", lambda: self._flip(False))):
            b = QPushButton(text)
            b.setObjectName("ghost")
            b.clicked.connect(slot)
            r.addWidget(b)
        pv.addLayout(r)

        pv.addSpacing(8)
        pv.addWidget(self._section("框选裁剪"))
        crow = QHBoxLayout()
        self.crop_btn = QPushButton("拖框裁剪")
        self.crop_btn.setCheckable(True)
        self.crop_btn.toggled.connect(self._toggle_crop)
        self.reset_crop_btn = QPushButton("还原")
        self.reset_crop_btn.clicked.connect(self._reset_crop)
        for b in (self.crop_btn, self.reset_crop_btn):
            b.setObjectName("ghost")
        crow.addWidget(self.crop_btn)
        crow.addWidget(self.reset_crop_btn)
        pv.addLayout(crow)

        pv.addSpacing(8)
        pv.addWidget(self._section("标记"))
        mark_hint = QLabel("矩形 / 椭圆 / 箭头 / 画笔 / 荧光笔 / 文字 / 序号 / "
                           "马赛克 / 模糊，共 9 种。")
        mark_hint.setObjectName("settingHint")
        mark_hint.setWordWrap(True)
        pv.addWidget(mark_hint)
        clear = QPushButton("清除全部标记")
        clear.setObjectName("ghost")
        clear.clicked.connect(self._clear_marks)
        pv.addWidget(clear)

        pv.addSpacing(8)
        pv.addWidget(self._section("水印"))
        self.wm_text = QLineEdit()
        self.wm_text.setPlaceholderText("水印文字，留空则不加水印")
        self.wm_text.textChanged.connect(self._on_watermark)
        pv.addWidget(self.wm_text)
        wrow = QHBoxLayout()
        self.wm_pos = QComboBox()
        self.wm_pos.addItems(["左上", "中上", "右上", "左中", "正中", "右中",
                              "左下", "中下", "右下"])
        self.wm_pos.setCurrentText("右下")
        self.wm_pos.currentTextChanged.connect(self._on_watermark)
        self.wm_size = QSpinBox()
        self.wm_size.setRange(8, 200)
        self.wm_size.setValue(28)
        self.wm_size.valueChanged.connect(self._on_watermark)
        wrow.addWidget(self.wm_pos, 2)
        wrow.addWidget(self.wm_size, 1)
        pv.addLayout(wrow)

        pv.addStretch(1)
        save_row = QHBoxLayout()
        self.btn_save = QPushButton("保存")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self._save)
        self.btn_copy = QPushButton("复制")
        self.btn_copy.setObjectName("ghost")
        self.btn_copy.clicked.connect(self._copy)
        save_row.addWidget(self.btn_copy)
        save_row.addWidget(self.btn_save)
        pv.addLayout(save_row)
        return panel

    def _section(self, text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("panelTitle")
        return lab

    def refresh_theme_icons(self):
        """换皮肤时重画工具条图标（图标颜色跟皮肤走）。"""
        icon = theme.icon_color()
        for key, b in getattr(self, "_tool_buttons", {}).items():
            glyph = next(g for k, _t, g in TOOLS if k == key)
            b.setIcon(glyph_icon(glyph, icon, 18))

    # ---------- 工具 / 颜色 / 线宽 ----------
    def _select_tool(self, key: str):
        self._tool = key
        for k, b in self._tool_buttons.items():
            b.setChecked(k == key)
        self.canvas.tool = key
        self.canvas.color = self._color
        self.canvas.line_width = self._width
        cropping = key == "crop"
        self.canvas.crop_mode = cropping
        self.canvas.setCursor(Qt.CursorShape.CrossCursor if key != "select"
                              else Qt.CursorShape.ArrowCursor)
        # 右栏的「拖框裁剪」与工具条保持同一个状态
        if hasattr(self, "crop_btn") and self.crop_btn.isChecked() != cropping:
            self.crop_btn.setChecked(cropping)

    def _set_color(self, col: str):
        self._color = col
        self.canvas.color = col
        for b, c in zip(self._swatches, COLORS):
            b.setChecked(c == col)

    def _set_width_index(self, idx: int):
        self._width = WIDTHS[max(0, min(idx, len(WIDTHS) - 1))]
        self.canvas.line_width = self._width

    # ---------- 事件 ----------
    def _on_slider(self, key: str):
        sl = self.sliders[key]
        setattr(self.params, key, sl.value())
        lab = sl.property("val_label")
        if lab:
            lab.setText(str(sl.value()))
        self._refresh()

    def _on_filter(self, name: str):
        self.params.filter = name
        self._refresh()

    def _change_geometry(self, mutate):
        """改几何参数时同步搬运标记，让它们跟着图像内容走。"""
        old = copy.copy(self.params)
        mutate()
        self._remap_marks(old)
        self._refresh()

    def _remap_marks(self, old: EditParams):
        marks = list(self.marks) + list(self._redo_marks)
        if not marks:
            return
        sw, sh = self.src.width(), self.src.height()
        old_size = _geom_info(old, sw, sh)[3]
        new_size = _geom_info(self.params, sw, sh)[3]
        if old_size.isEmpty() or new_size.isEmpty():
            return
        for m in marks:
            pts = []
            for x, y in m.pts:
                a = QPointF(x * old_size.width(), y * old_size.height())
                b = _geom_unmap(a, old, sw, sh)
                c = _geom_map(b, self.params, sw, sh)
                pts.append((c.x() / new_size.width(), c.y() / new_size.height()))
            m.pts = pts

    def _rotate(self, deg: int):
        def mutate():
            self.params.rotate = (self.params.rotate + deg) % 360
            self.params.crop = None
        self._change_geometry(mutate)

    def _flip(self, horizontal: bool):
        def mutate():
            if horizontal:
                self.params.flip_h = not self.params.flip_h
            else:
                self.params.flip_v = not self.params.flip_v
        self._change_geometry(mutate)

    def _toggle_crop(self, on: bool):
        self._select_tool("crop" if on else "select")

    def _on_crop(self, rect: QRect):
        """画布框选是「预览图像素」，而 params.crop 作用在「原图像素」上。"""
        self._select_tool("select")
        preview = self.canvas.image
        if preview is None or preview.width() <= 0 or rect.isEmpty():
            return
        sw, sh = self.src.width(), self.src.height()
        cur_size = _geom_info(self.params, sw, sh)[3]
        if cur_size.isEmpty():
            return
        k = cur_size.width() / preview.width()
        r = QRectF(rect.x() * k, rect.y() * k, rect.width() * k, rect.height() * k)
        corners = (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight())
        src_pts = [_geom_unmap(pt, self.params, sw, sh) for pt in corners]
        xs, ys = [p.x() for p in src_pts], [p.y() for p in src_pts]
        x0, y0 = max(0, int(round(min(xs)))), max(0, int(round(min(ys))))
        x1, y1 = min(sw, int(round(max(xs)))), min(sh, int(round(max(ys))))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return

        def mutate():
            self.params.crop = (x0, y0, x1 - x0, y1 - y0)
        self._change_geometry(mutate)

    def _reset_crop(self):
        self.canvas.sel = QRect()
        self._change_geometry(lambda: setattr(self.params, "crop", None))

    def _on_watermark(self, *_):
        self.params.wm_text = self.wm_text.text()
        self.params.wm_pos = self.wm_pos.currentText()
        self.params.wm_size = self.wm_size.value()
        self._refresh()

    def _on_mark(self, m: Mark):
        if m.kind == "number":
            m.number = self._number
            self._number += 1
        self.marks.append(m)
        self._redo_marks.clear()
        self._refresh()

    def _renumber_next(self):
        """按当前 marks 里已有的序号推算下一个编号。

        撤销掉一个序号标记后 _number 必须回退，否则再放会跳号（1,2,撤销,4）；
        重做/清除后同理重算，避免恢复出重复编号。Mark.number 已在放置时固定，
        这里只调整"下一个要用的编号"计数器。
        """
        used = [m.number for m in self.marks
                if m.kind == "number" and isinstance(m.number, int)]
        self._number = max(used, default=0) + 1

    def _undo_mark(self):
        if not self.marks:
            return
        self._redo_marks.append(self.marks.pop())
        self._renumber_next()
        self._refresh()

    def _redo_mark(self):
        if not self._redo_marks:
            return
        self.marks.append(self._redo_marks.pop())
        self._renumber_next()
        self._refresh()

    def _clear_marks(self):
        if not self.marks:
            return
        self._redo_marks.extend(self.marks)
        self.marks.clear()
        self._renumber_next()
        self._refresh()

    def _refresh(self):
        try:
            out = apply_params(self.src, self.params)
        except Exception:
            out = self.src
        self.result_image = render_marks(out, self.marks)
        preview = self.result_image
        if max(preview.width(), preview.height()) > 2200:
            preview = preview.scaled(2200, 2200, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
        self.canvas.set_image(preview)

    def _copy(self):
        if self.result_image is not None:
            QGuiApplication.clipboard().setImage(self.result_image)
        self.accept()

    def _save(self):
        if self.result_image is None:
            return
        default = self.path or (Path(settings.save_dir)
                               / f"编辑_{datetime.now():%Y%m%d_%H%M%S}.png")
        path, _ = QFileDialog.getSaveFileName(self, "保存图片", str(default),
                                              "PNG (*.png);;JPEG (*.jpg);;WebP (*.webp)")
        if not path:
            return
        if path.lower().endswith((".jpg", ".jpeg")):
            self.result_image.save(path, quality=95)
        else:
            self.result_image.save(path)
        self.accept()
