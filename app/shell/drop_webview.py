"""拦截原生拖放的 QWebEngineView。

**必须**在这里取路径：QtWebEngine 里 HTML5 File API 拿不到本地路径
（`File.path` 是空字符串），只能从 `mimeData().urls()` 取（arch §2.2）。
"""

from __future__ import annotations

from PySide6.QtCore import QDir, QPoint, Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWebEngineCore import QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView

from app import logging_setup

log = logging_setup.get_logger("shell.drop")


class DropWebView(QWebEngineView):
    """支持把本地文件/文件夹拖进窗口的 WebView。"""

    filesDropped = Signal(list, int, int)  # paths, x, y
    dragActive = Signal(bool)              # 拖入/离开（页面拿不到原生 drag 事件，靠这个点亮高亮）

    def __init__(self, profile: QWebEngineProfile | None = None, parent=None) -> None:
        if profile is not None:
            super().__init__(profile, parent)
        else:
            super().__init__(parent)
        self.setAcceptDrops(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self._drag_active = False

    def _set_drag_active(self, active: bool) -> None:
        if self._drag_active == active:
            return
        self._drag_active = active
        self.dragActive.emit(active)

    # -------------------------------------------------------------- helpers
    @staticmethod
    def local_paths(mime) -> list[str]:
        if mime is None or not mime.hasUrls():
            return []
        paths: list[str] = []
        for url in mime.urls():
            if url.isLocalFile():
                path = url.toLocalFile()
                if path:
                    paths.append(QDir.toNativeSeparators(path))
        return paths

    # --------------------------------------------------------------- events
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if self.local_paths(event.mimeData()):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self._set_drag_active(True)
            return
        self._set_drag_active(False)
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if self.local_paths(event.mimeData()):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self._set_drag_active(True)
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        paths = self.local_paths(event.mimeData())
        self._set_drag_active(False)
        if paths:
            position: QPoint = event.position().toPoint()
            log.info("native drop: %d path(s) at (%d,%d)", len(paths), position.x(), position.y())
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self.filesDropped.emit(paths, int(position.x()), int(position.y()))
            return
        super().dropEvent(event)
