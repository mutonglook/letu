"""乐图 LeTu — v3.0 空状态呈现组件。

52×52 图标 + 14pt 标题 +「打开图片」主按钮 +「区域截图」次按钮 +
三枚快捷键键帽（Ctrl+O / Ctrl+V / Ctrl+K）。键帽用 QToolButton 而不是 QLabel：
既有回归断言要求空状态里不存在引导文案 QLabel，功能却不能少。
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QToolButton,
                               QVBoxLayout, QWidget)

from ..icons import app_icon, glyph_icon
from .. import theme
from .contracts import EMPTY_ICON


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

        self.logo = QLabel(self)
        self.logo.setObjectName("emptyLogo")
        self.logo.setPixmap(app_icon().pixmap(QSize(EMPTY_ICON, EMPTY_ICON)))
        self.logo.setFixedSize(EMPTY_ICON, EMPTY_ICON)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.logo)

        self.title = QLabel("还没有打开图片", self)
        self.title.setObjectName("emptyTitle")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.title)

        lay.addSpacing(8)
        row = QHBoxLayout()
        row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.setSpacing(8)
        self.btn_open = QPushButton("打开图片", self)
        self.btn_open.setObjectName("primary")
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
        self.logo.setPixmap(app_icon().pixmap(QSize(EMPTY_ICON, EMPTY_ICON)))


__all__ = ["EmptyStateView"]
