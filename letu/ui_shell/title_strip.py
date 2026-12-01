"""乐图 LeTu — v3.0 标题栏呈现组件（38px，主/次元信息分层）。

只负责画与发意图：文件名、张数/页码（titleCount 9pt 加粗）、尺寸体积
（titleMeta 8.5pt 弱化）按 4pt 分隔；系统窗控在最右并 mark_as_button。
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QWidget

from .. import theme
from ..frameless import make_draggable, mark_as_button
from ..icons import app_icon, glyph_icon
from .contracts import META_GAP, TITLE_H, ViewerState


class TitleStripView(QWidget):
    """主窗标题栏。属性名与旧 _TitleBar 一致，调用方无需改动。"""

    def __init__(self, win: QWidget):
        super().__init__(win)
        self.win = win
        self.setObjectName("titleBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(TITLE_H)
        make_draggable(self)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 8, 0)
        lay.setSpacing(META_GAP + 6)

        self.icon = QLabel(self)
        self.icon.setPixmap(app_icon().pixmap(QSize(18, 18)))
        self.icon.setFixedSize(18, 18)
        lay.addWidget(self.icon)

        self.title = QLabel("乐图", self)
        self.title.setObjectName("titleText")
        lay.addWidget(self.title, 1)

        # 主层级：文件序号 / 页码 —— "我在哪"
        self.info = QLabel("", self)
        self.info.setObjectName("titleCount")
        self.info.setIndent(META_GAP)
        lay.addWidget(self.info, 0)

        # 次层级：尺寸 · 体积 · 格式 · 缩放 —— 补充说明
        self.meta = QLabel("", self)
        self.meta.setObjectName("titleMeta")
        self.meta.setIndent(META_GAP)
        lay.addWidget(self.meta, 0)

        self.zoom_label = QToolButton(self)
        self.zoom_label.setObjectName("zoomBtn")
        self.zoom_label.setText("100%")
        self.zoom_label.setToolTip("缩放比例，点开可快速切换")
        self.zoom_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_label.setFixedHeight(26)
        self.zoom_label.setMinimumWidth(52)
        self.zoom_label.clicked.connect(win._zoom_menu)
        mark_as_button(self.zoom_label)
        lay.addWidget(self.zoom_label)

        lay.addSpacing(META_GAP)
        self.btn_min = self._btn("min", "最小化", win.showMinimized)
        self.btn_max = self._btn("max", "最大化", win.toggle_max)
        self.btn_close = self._btn("close", "关闭", win.close)
        self.btn_close.setProperty("role", "close")
        for b in (self.btn_min, self.btn_max, self.btn_close):
            lay.addWidget(b)

    def _btn(self, glyph: str, tip: str, slot) -> QToolButton:
        b = QToolButton(self)
        b.setObjectName("winBtn")
        b.setToolTip(tip)
        b.setFixedSize(30, 28)          # v3.0 ICON_HIT
        b.setIconSize(QSize(16, 16))
        b.setIcon(glyph_icon(glyph, theme.icon_color(), 16))
        b.setAutoRaise(True)
        b.clicked.connect(slot)
        mark_as_button(b)
        b.setProperty("glyph", glyph)
        return b

    def set_state(self, state: ViewerState) -> None:
        """只读地吃数据，不反向访问业务对象。"""
        self.title.setText(state.filename)
        self.info.setText(state.count)
        self.meta.setText(state.meta_text())
        self.zoom_label.setText(state.zoom)
        self.setToolTip(state.filename)

    def refresh_theme(self) -> None:
        for b in (self.btn_min, self.btn_max, self.btn_close):
            b.setIcon(glyph_icon(b.property("glyph"), theme.icon_color(), 16))
        self.icon.setPixmap(app_icon().pixmap(QSize(18, 18)))


__all__ = ["TitleStripView"]
