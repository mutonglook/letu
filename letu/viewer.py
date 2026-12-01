"""乐图 LeTu — 看图内核。

一个 ImageView 统一承担：缩放（滚轮/适应/1:1/任意比例）、旋转（含任意角度）、
翻转、拖拽平移、多页/多帧翻页、幻灯片、双图对比。
位图只有一份 QPixmap，缩放靠 QGraphicsView 变换矩阵完成，因此 500MB 的 CAD
渲染图也不会因为反复缩放而反复拷贝内存。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QFont, QGuiApplication, QImage, QKeySequence,
                           QPainter, QPen, QPixmap, QShortcut, QTransform)
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QGraphicsPixmapItem,
                               QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel,
                               QScrollArea, QVBoxLayout, QWidget)

from .config import APP_NAME, settings


class ImageView(QGraphicsView):
    scaleChanged = Signal(float)
    pageChanged = Signal(int, int)
    doubleClicked = Signal()          # 双击交给窗口决定（全屏 / 原始大小）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._item = QGraphicsPixmapItem()
        self._item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._scene.addItem(self._item)
        self._pages: list[QPixmap] = []
        self._index = 0
        self._angle = 0
        self._flip_h = False
        self._flip_v = False
        self._fit_mode = True
        self._path: Path | None = None

        self.setRenderHints(QPainter.RenderHint.Antialiasing
                            | QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.SmartViewportUpdate)
        self.setBackgroundBrush(QColor(settings.image_bg))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._smooth = bool(settings.viewer.get("smooth", True))
        self.set_smooth(self._smooth)
        # v2.5.1：拖窗口边框时 resizeEvent 每帧都来。旧版每帧都在 fit() 里
        # resetTransform + scale + centerOn，等于每帧重绘一整张大图；现在合并
        # 成「停手 80ms 后适应一次」，拖动期间画布只是拉伸，手感明显顺滑。
        self._resize_fit_timer = QTimer(self)
        self._resize_fit_timer.setSingleShot(True)
        self._resize_fit_timer.setInterval(80)
        self._resize_fit_timer.timeout.connect(self._fit_after_resize)

    def _fit_after_resize(self):
        if self._fit_mode:
            self.fit()

    def set_smooth(self, on: bool):
        """平滑缩放开关：老机器关掉能明显省 CPU。"""
        self._smooth = bool(on)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, bool(on))
        self._item.setTransformationMode(
            Qt.TransformationMode.SmoothTransformation if on
            else Qt.TransformationMode.FastTransformation)
        self.viewport().update()

    # ---------- 数据 ----------
    def set_pages(self, pages: list[QImage | QPixmap], path: Path | None = None,
                  keep_view: bool = False):
        old_t = self.transform() if keep_view else None
        if not keep_view:
            # 换文件必须清掉上一张的旋转 / 镜像，否则 B 图会顶着 A 图的方向出现；
            # 同一文件内部翻页（next_page）才需要保留这些变换。
            self._angle = 0
            self._flip_h = self._flip_v = False
            self._index = 0
        self._pages = [p if isinstance(p, QPixmap) else QPixmap.fromImage(p) for p in pages]
        self._index = min(self._index, max(0, len(self._pages) - 1))
        self._apply_page()
        self._path = path
        if keep_view and old_t is not None:
            self.setTransform(old_t)
            self._fit_mode = False
        else:
            self.fit()
        self.pageChanged.emit(self._index + 1, max(1, len(self._pages)))

    def _apply_page(self):
        if not self._pages:
            self._scene.clear()
            self._item = QGraphicsPixmapItem()
            return
        pm = self._pages[self._index]
        if pm.isNull():
            return
        tr = QTransform()
        tr.rotate(self._angle)
        tr.scale(-1 if self._flip_h else 1, -1 if self._flip_v else 1)
        self._item.setPixmap(pm)
        self._item.setTransform(tr)
        self._scene.setSceneRect(self._item.sceneBoundingRect())

    def set_image(self, img: QImage, path: Path | None = None):
        self._pages = [QPixmap.fromImage(img)]
        self._index = 0
        self._angle = 0
        self._flip_h = self._flip_v = False
        self._apply_page()
        self._path = path
        self.fit()

    @property
    def current_page(self) -> QImage | None:
        if not self._pages:
            return None
        return self._pages[self._index].toImage()

    def current_image(self) -> QImage | None:
        """取当前页（方法形式）。属性版本保留给旧代码，别再写 current_image()。"""
        return self.current_page

    @property
    def page_index(self) -> int:
        return self._index

    def has_transform(self) -> bool:
        """当前页是否被旋转 / 镜像过（输出时不能再用原始文件）。"""
        return bool(self._angle % 360 or self._flip_h or self._flip_v)

    def displayed_image(self) -> QImage | None:
        """屏幕上真正看到的那一页：把显示层的旋转 / 镜像烘焙进 QImage。

        current_page 保持"原始页"语义（光标取字要按 item 局部坐标裁图），
        复制 / 打印 / 设壁纸 / 编辑 / OCR 则用这份，避免旋转后输出错方向。
        """
        img = self.current_page
        if img is None or not self.has_transform():
            return img
        if self._flip_h or self._flip_v:
            img = img.mirrored(self._flip_h, self._flip_v)
        if self._angle % 360:
            img = img.transformed(QTransform().rotate(self._angle))
        return img

    def image_size(self) -> QSize:
        if not self._pages or self._pages[self._index].isNull():
            return QSize(0, 0)
        return self._pages[self._index].size()

    def is_fit(self) -> bool:
        return self._fit_mode

    def is_actual(self) -> bool:
        return abs(self.scale_factor() - 1.0) < 0.01

    @property
    def page_count(self) -> int:
        return len(self._pages)

    @property
    def path(self) -> Path | None:
        return self._path

    def next_page(self):
        if self._index + 1 < len(self._pages):
            self._index += 1
            self._apply_page()
            self.fit()
            self.pageChanged.emit(self._index + 1, len(self._pages))

    def prev_page(self):
        if self._index > 0:
            self._index -= 1
            self._apply_page()
            self.fit()
            self.pageChanged.emit(self._index + 1, len(self._pages))

    # ---------- 变换 ----------
    def scale_factor(self) -> float:
        return self.transform().m11()

    def zoom(self, factor: float, anchor_under_mouse: bool = True):
        cur = self.scale_factor()
        target = max(0.02, min(40.0, cur * factor))
        if abs(target - cur) < 1e-6:
            return
        self.setTransformationAnchor(
            QGraphicsView.ViewportAnchor.AnchorUnderMouse if anchor_under_mouse
            else QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.scale(target / cur, target / cur)
        self._fit_mode = False
        self.scaleChanged.emit(self.scale_factor())

    def zoom_to(self, factor: float):
        cur = self.scale_factor() or 1.0
        self.zoom(factor / cur)

    def fit(self):
        if not self._pages or self._pages[self._index].isNull():
            return
        self.resetTransform()
        br = self._item.sceneBoundingRect()
        if br.width() <= 0 or br.height() <= 0:
            return
        vw = self.viewport().width() - 28
        vh = self.viewport().height() - 28
        # 小图不放大：把 200×120 的图拉满窗口只会糊成一片，1:1 居中才是"看得清"
        s = min(vw / br.width(), vh / br.height(), 1.0)
        self.scale(s, s)
        self.centerOn(self._item)
        self._fit_mode = True
        self.scaleChanged.emit(self.scale_factor())

    def actual_size(self):
        self.zoom_to(1.0)

    def rotate(self, deg: float):
        self._angle = (self._angle + deg) % 360
        self._apply_page()
        if self._fit_mode:
            self.fit()
        self.scaleChanged.emit(self.scale_factor())

    def reset_rotation(self):
        self._angle = 0
        self._apply_page()
        self.fit()

    def flip(self, horizontal: bool):
        if horizontal:
            self._flip_h = not self._flip_h
        else:
            self._flip_v = not self._flip_v
        self._apply_page()
        if self._fit_mode:
            self.fit()

    # ---------- 交互 ----------
    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.15 if e.angleDelta().y() > 0 else 1 / 1.15, anchor_under_mouse=False)
        else:
            self.zoom(1.15 if e.angleDelta().y() > 0 else 1 / 1.15)
        e.accept()

    def mouseDoubleClickEvent(self, e):
        # 双击的语义由窗口决定（第一下全屏、再一下原始大小），
        # 这里只把事件抛上去，避免视图和窗口各写一套互相打架。
        if e.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit()
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._fit_mode:
            # 连续 resize 只重置计时器，不逐帧重算变换 / 重绘整图
            self._resize_fit_timer.start()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()


class SlideshowWindow(QWidget):
    """全屏幻灯片。空格暂停、方向键翻页、Esc 退出。"""

    def __init__(self, files: list[Path], index: int = 0):
        super().__init__(None)
        self.files = [Path(f) for f in files]
        self.index = max(0, min(index, len(self.files) - 1))
        self.paused = False
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setStyleSheet("background:#000;")
        self.setCursor(Qt.CursorShape.BlankCursor)

        self.label = QLabel(self)
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setStyleSheet("background:#000;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.label)

        self.hud = QLabel(self)
        self.hud.setStyleSheet("color:#ffffff;background:rgba(0,0,0,140);"
                               "padding:6px 12px;border-radius:6px;")
        self.hud.move(16, 16)
        self.hud.hide()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.next)
        self._load_current()
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self.showFullScreen()
        self.timer.start(max(1, settings.slideshow_interval) * 1000)

        QShortcut(QKeySequence("Esc"), self, self.close)
        QShortcut(QKeySequence("Space"), self, self.toggle_pause)
        QShortcut(QKeySequence("Left"), self, self.prev)
        QShortcut(QKeySequence("Right"), self, self.next)

    def _load_current(self):
        if not self.files:
            return
        path = self.files[self.index]
        try:
            from . import formats
            res = formats.load(path, max_side=3840)
            pm = QPixmap.fromImage(res.image)
            self.label.setPixmap(pm.scaled(
                self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
            self.hud.setText(f"{path.name}   {self.index + 1}/{len(self.files)}")
            self.setWindowTitle(path.name)
        except Exception as exc:
            self.hud.setText(f"打不开 {path.name}: {exc}")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.label.pixmap() and not self.label.pixmap().isNull():
            from . import formats
            if self.index < len(self.files):
                try:
                    res = formats.load(self.files[self.index], max_side=3840)
                    self.label.setPixmap(QPixmap.fromImage(res.image).scaled(
                        self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation))
                except Exception:
                    pass

    def next(self):
        if not self.files:
            return
        self.index += 1
        if self.index >= len(self.files):
            if settings.viewer.get("loop_slideshow", True):
                self.index = 0
            else:
                self.close()
                return
        self._load_current()

    def prev(self):
        if not self.files:
            return
        self.index = max(0, self.index - 1)
        self._load_current()

    def toggle_pause(self):
        self.paused = not self.paused
        if self.paused:
            self.timer.stop()
            self.hud.show()
        else:
            self.timer.start(max(1, settings.slideshow_interval) * 1000)
            self.hud.show()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()
        elif e.key() == Qt.Key.Key_Space:
            self.toggle_pause()


class CompareDialog(QDialog):
    """双图对比：同步缩放，方便挑片。"""

    def __init__(self, left: Path | None = None, right: Path | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} · 双图对比")
        self.resize(1280, 820)
        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.sync = QCheckBox("同步缩放与平移")
        self.sync.setChecked(True)
        self.info = QLabel("滚轮缩放 · 拖动平移 · 双击适应/1:1")
        self.info.setObjectName("settingHint")
        bar.addWidget(self.sync)
        bar.addStretch(1)
        bar.addWidget(self.info)
        root.addLayout(bar)

        panes = QHBoxLayout()
        self.left = ImageView(self)
        self.right = ImageView(self)
        panes.addWidget(self._wrap("A", self.left))
        panes.addWidget(self._wrap("B", self.right))
        root.addLayout(panes, 1)

        self.left.verticalScrollBar().valueChanged.connect(self._sync_from_left)
        self.right.verticalScrollBar().valueChanged.connect(self._sync_from_right)

        if left:
            self.load_left(left)
        if right:
            self.load_right(right)

    def _wrap(self, tag: str, view: ImageView) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        head = QLabel(tag)
        head.setObjectName("panelTitle")
        lay.addWidget(head)
        lay.addWidget(view, 1)
        return box

    def load_left(self, path):
        from . import formats
        res = formats.load(path)
        self.left.set_pages(res.pages, Path(path))

    def load_right(self, path):
        from . import formats
        res = formats.load(path)
        self.right.set_pages(res.pages, Path(path))

    def _sync_from_left(self, _v):
        if self.sync.isChecked():
            self.right.verticalScrollBar().setValue(self.left.verticalScrollBar().value())
            self.right.horizontalScrollBar().setValue(self.left.horizontalScrollBar().value())

    def _sync_from_right(self, _v):
        if self.sync.isChecked():
            self.left.verticalScrollBar().setValue(self.right.verticalScrollBar().value())
            self.left.horizontalScrollBar().setValue(self.right.horizontalScrollBar().value())
