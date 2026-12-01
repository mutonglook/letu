"""乐图 LeTu — v3.0 独立底栏呈现组件（50px，永不压图）。

底栏是 stage 里的独立布局行；按钮命中区 30×28，胶囊圆角 9px。
被收起的低频按钮由 viewer_window 保留为属性并 hide()，这里不重建控件。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QWidget

from .contracts import FOOTER_H, ICON_HIT, PILL_RADIUS


class FooterBar(QWidget):
    """底栏装饰与几何的单一来源（实际按钮仍由 ViewerWindow 装配）。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("viewBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(FOOTER_H)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 12, 0)
        lay.setSpacing(0)

    @staticmethod
    def decorate(bar: QWidget) -> None:
        """把已有底栏控件套上 v3.0 几何，不改变它的对象名与按钮结构。"""
        bar.setObjectName("viewBar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bar.setFixedHeight(FOOTER_H)

    @staticmethod
    def metrics() -> dict:
        return {"height": FOOTER_H, "hit": ICON_HIT, "pill_radius": PILL_RADIUS}


__all__ = ["FooterBar"]
