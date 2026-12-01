"""乐图 LeTu — 光标取字浮层。

看图窗口底部新增的两个动作：

    光标取字       在看图画布上拖一个框 → 把框里那块图裁出来做 OCR →
                   识别结果直接进剪贴板，可连续框选，Esc 退出。
    复制后翻译     翻译刚复制的图片文字（或剪贴板里已有的文字）；
                   若剪贴板是空的，则自动进入"取字并翻译"模式。

浮层盖在 QGraphicsView 的 viewport 上，所以框选矩形可以直接用
`mapToScene` → `item.mapFromScene` 换算成原图像素坐标，缩放、平移、
旋转、翻转之后都准。遮罩很淡，取字时依然看得清下面的图片。
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import QLabel, QToolButton, QWidget

from . import ocr as ocr_mod
from .aio import run_async
from .config import settings


class TextPicker(QWidget):
    """覆盖看图画布的无边框取字层。

    on_result(text, translated, error) 全部在 GUI 线程回调；error 非空表示失败。
    """

    picked = Signal(str, str)

    def __init__(self, view, on_result=None, translate: bool = False, parent=None):
        super().__init__(parent)
        self._view = view
        self._on_result = on_result
        self._translate = translate
        self._sel = QRect()
        self._origin: QPoint | None = None
        self._dragging = False
        self._gen = 0
        self._busy = False
        self._note = ""
        self._note_timer = QTimer(self)
        self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self._clear_note)

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setWindowTitle("光标取字")

        self.hint = QLabel(self._hint_text(), self)
        self.hint.setObjectName("pickHint")
        self.hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.btn_close = QToolButton(self)
        self.btn_close.setObjectName("shotCancel")
        self.btn_close.setFixedSize(28, 28)
        self.btn_close.setText("✕")
        self.btn_close.setToolTip("退出取字（Esc）")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.clicked.connect(self.close)

        vp = view.viewport()
        self.setGeometry(QRect(vp.mapToGlobal(QPoint(0, 0)), vp.size()))
        self._place_hint()

    # ------------------------------------------------------------ 提示
    def _hint_text(self) -> str:
        if self._note:
            return self._note[:72]
        if self._busy:
            return "识别中…"
        if self._translate:
            return "拖动框选文字 · 复制后自动翻译 · Esc 退出"
        return "拖动框选文字 · 自动复制到剪贴板 · 可连续框选 · Esc 退出"

    def show_note(self, text: str, ms: int = 3200):
        """取字层是置顶窗口，主窗的 toast 会被它挡住，所以提示显示在这里。"""
        self._note = " ".join((text or "").split())
        self._note_timer.start(max(500, ms))
        self._place_hint()

    def _clear_note(self):
        self._note = ""
        self._place_hint()

    def _place_hint(self):
        self.hint.setText(self._hint_text())
        self.hint.adjustSize()
        x = max(8, (self.width() - self.hint.width()) // 2)
        self.hint.move(x, 14)
        self.btn_close.move(min(self.width() - 34, x + self.hint.width() + 8), 13)

    def resizeEvent(self, e):           # noqa: N802
        super().resizeEvent(e)
        self._place_hint()

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(10, 11, 13, 34))
        if self._sel.isValid() and not self._sel.isEmpty():
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.fillRect(self._sel, QColor(244, 246, 248, 26))
            pen = QPen(QColor("#f4f6f8"), 1.5, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(self._sel.adjusted(0, 0, -1, -1))
            # 四角小把手，跟截图框选的手感保持一致
            p.setBrush(QColor("#f4f6f8"))
            p.setPen(Qt.PenStyle.NoPen)
            for pt in (self._sel.topLeft(), self._sel.topRight(),
                       self._sel.bottomLeft(), self._sel.bottomRight()):
                p.drawRect(QRect(pt.x() - 2, pt.y() - 2, 5, 5))
            p.setPen(QColor("#f4f6f8"))
            f = QFont("Microsoft YaHei", 8)
            p.setFont(f)
            box = QRect(self._sel.left(), max(2, self._sel.top() - 22), 120, 18)
            p.drawText(box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       f"{self._sel.width()} × {self._sel.height()}")
        p.end()

    # ------------------------------------------------------------ 交互
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.close()
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self._origin = e.position().toPoint()
        self._dragging = True
        self._sel = QRect(self._origin, self._origin)
        self.update()

    def mouseMoveEvent(self, e):
        if self._dragging and self._origin is not None:
            self._sel = QRect(self._origin, e.position().toPoint()).normalized()
            self.update()

    def mouseReleaseEvent(self, e):
        if not self._dragging:
            return
        self._dragging = False
        sel = QRect(self._sel).intersected(self.rect())
        if sel.width() < 8 or sel.height() < 8:
            self._sel = QRect()
            self.update()
            return
        self._recognize(sel)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(e)

    # ------------------------------------------------------------ 图像 → 文字
    def _crop(self, rect: QRect) -> QImage | None:
        """viewport 上的框 → 当前显示页的原图像素区域。"""
        img = self._view.displayed_image()
        if img is None or img.isNull():
            return None
        item = getattr(self._view, "_item", None)
        if item is None:
            return None
        # 按「变换后的包围盒」归一化映射，旋转 / 镜像时也能裁到屏幕上看到的那块；
        # 用 item.mapFromScene 只能拿到未变换的局部坐标，旋转后会取错区域。
        br = item.sceneBoundingRect()
        if br.width() <= 0 or br.height() <= 0:
            return None
        a = self._view.mapToScene(rect.topLeft())
        b = self._view.mapToScene(rect.bottomRight())
        sx = (min(a.x(), b.x()) - br.left()) / br.width() * img.width()
        sy = (min(a.y(), b.y()) - br.top()) / br.height() * img.height()
        ex = (max(a.x(), b.x()) - br.left()) / br.width() * img.width()
        ey = (max(a.y(), b.y()) - br.top()) / br.height() * img.height()
        x0, y0 = int(round(sx)), int(round(sy))
        x1, y1 = int(round(ex)), int(round(ey))
        r = QRect(x0, y0, max(1, x1 - x0), max(1, y1 - y0)).intersected(img.rect())
        if r.isEmpty():
            return None
        patch = img.copy(r).convertToFormat(QImage.Format.Format_RGB32)
        # 小字区域放大，OCR 命中率明显更高（只影响识别，不动原图）
        if patch.width() < 700:
            patch = patch.scaled(patch.width() * 2, patch.height() * 2,
                                 Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        return patch

    def _recognize(self, rect: QRect):
        patch = self._crop(rect)
        if patch is None:
            self._emit("", "", "当前没有可识别的图片")
            return
        self._gen += 1
        gen = self._gen
        self._busy = True
        self._place_hint()
        lang = settings.ocr.get("lang", "ch")
        src = settings.translate.get("source", "auto")
        tgt = settings.translate.get("target", "zh-CN")
        want_translate = self._translate

        def work():
            from . import translate as tr
            blocks = ocr_mod.recognize(patch, lang)
            text = ocr_mod.blocks_to_text(blocks).strip()
            out = ""
            if want_translate and text:
                out = tr.Translator().translate(text, src, tgt).text
            return text, out

        def done(res):
            if gen != self._gen or not self.isVisible():
                return
            self._busy = False
            text, translated = res
            if text:
                QGuiApplication.clipboard().setText(text)
            self._place_hint()
            self._emit(text, translated, "")

        def fail(msg):
            if gen != self._gen or not self.isVisible():
                return
            self._busy = False
            self._place_hint()
            self._emit("", "", msg)

        run_async(work, done, fail)

    def _emit(self, text: str, translated: str, error: str):
        self.picked.emit(text, translated)
        if self._on_result is not None:
            try:
                self._on_result(text, translated, error)
            except Exception:
                pass
