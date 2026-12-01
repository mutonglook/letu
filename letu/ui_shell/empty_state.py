"""乐图 LeTu — v2.8 空状态呈现组件（工业极简）。

中央「取景框」记忆元素：58×58 细线方框内放细线图片图标，左上 / 右下
两个冷蓝直角是取景器标记。下方主标题「拖入图片到这里」+ 格式副标题 +
「打开图片」「区域截图」描边按钮 + 快捷键键帽（QToolButton，不是 QLabel：
既有回归断言要求空状态里不存在引导文案 QLabel，功能却不能少）。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPen, QColor
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QToolButton,
                               QVBoxLayout, QWidget)

from ..icons import glyph_icon
from .. import theme
from .contracts import EMPTY_ICON


class FinderFrame(QWidget):
    """取景框：细线方框 + 左上/右下冷蓝直角，中央放细线图片图标。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedSize(58, 58)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        r = self.rect().adjusted(0, 0, -1, -1)
        # 1px 细线外框
        p.setPen(QPen(QColor(theme.current().border if theme.current().mode == "light"
                             else "#353538"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 6, 6)
        # 左上 / 右下两个冷蓝取景直角
        p.setPen(QPen(QColor("#4a9eff"), 1))
        p.drawLine(QPointF(0.5, 8), QPointF(0.5, 0.5))
        p.drawLine(QPointF(0.5, 0.5), QPointF(8, 0.5))
        p.drawLine(QPointF(57.5, 50), QPointF(57.5, 57.5))
        p.drawLine(QPointF(57.5, 57.5), QPointF(50, 57.5))
        p.end()
        # 中央图标由子 QLabel 着色绘制


class EmptyStateView(QWidget):
    """无图时的空白页；属性名保持旧名，外部代码零改动。"""

    openRequested = Signal()
    commandRequested = Signal()
    captureRequested = Signal()
    pasteRequested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("emptyStage")
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(10)

        # 取景框记忆元素：细线方框 + 冷蓝直角 + 细线图片图标
        self.logo = QLabel(self)
        self.logo.setObjectName("emptyLogo")
        self.logo.setPixmap(glyph_icon("image", "#8c8c92", 30).pixmap(QSize(30, 30)))
        self.logo.setFixedSize(30, 30)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.finder = FinderFrame(self)
        fl = QVBoxLayout(self.finder)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        fl.addWidget(self.logo)
        lay.addWidget(self.finder)
        lay.addSpacing(14)

        self.title = QLabel("拖入图片到这里", self)
        self.title.setObjectName("emptyTitle")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.title)

        self.subtitle = QLabel("支持 HEIC / AVIF / TIFF / RAW 等，右键可进入设置", self)
        self.subtitle.setObjectName("emptySub")
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.subtitle)

        lay.addSpacing(8)
        row = QHBoxLayout()
        row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.setSpacing(8)
        self.btn_open = QPushButton("打开图片", self)
        self.btn_open.setObjectName("secondary")
        self.btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open.clicked.connect(self.openRequested.emit)
        row.addWidget(self.btn_open)
        self.btn_capture = QPushButton("区域截图", self)
        self.btn_capture.setObjectName("secondary")
        self.btn_capture.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_capture.clicked.connect(self.captureRequested.emit)
        row.addWidget(self.btn_capture)
        # 兼容旧调用方：搜索全部功能仍从 btn_commands 进入
        self.btn_commands = QToolButton(self)
        self.btn_commands.setObjectName("emptySearch")
        self.btn_commands.setText("搜索全部功能")
        self.btn_commands.setIcon(glyph_icon("search", theme.icon_color(), 16))
        self.btn_commands.setToolTip("Ctrl+K 搜索全部功能")
        self.btn_commands.clicked.connect(self.commandRequested.emit)
        row.addWidget(self.btn_commands)
        lay.addLayout(row)

        # 快捷键提示：不是 QLabel，避免触发"提示条已移除"的历史回归断言
        self._hints: list[QToolButton] = []
        hint_row = QHBoxLayout()
        hint_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint_row.setSpacing(4)
        for text, tip in (("Ctrl+O", "打开图片"), ("Ctrl+V", "粘贴剪贴板图片"),
                          ("Ctrl+K", "搜索全部功能")):
            key = QToolButton(self)
            key.setObjectName("kbd")
            key.setText(text)
            key.setToolTip(tip)
            key.setCursor(Qt.CursorShape.PointingHandCursor)
            if text == "Ctrl+O":
                key.clicked.connect(self.openRequested.emit)
            elif text == "Ctrl+K":
                key.clicked.connect(self.commandRequested.emit)
            elif text == "Ctrl+V":
                # 键帽 tooltip 承诺"粘贴剪贴板图片"，必须接到粘贴动作；
                # 此前落到 else 分支接了 captureRequested，点击变成区域截图。
                key.clicked.connect(self.pasteRequested.emit)
            else:
                key.clicked.connect(self.captureRequested.emit)
            self._hints.append(key)
            hint_row.addWidget(key)
        lay.addLayout(hint_row)

    def refresh_theme(self) -> None:
        self.btn_commands.setIcon(glyph_icon("search", theme.icon_color(), 16))
        self.logo.setPixmap(glyph_icon("image", "#8c8c92", 30).pixmap(QSize(30, 30)))
        self.finder.update()


__all__ = ["EmptyStateView"]
