"""乐图 LeTu — 更新提示 / 进度 / 结果呈现（右下角非模态浮卡）。

只接 UpdateController 的信号；不下载、不替换、不申请焦点，看图界面零模态打断。
颜色全部走 objectName + 全局 QSS（theme.Token 单一来源）。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget)


class UpdatePromptCard(QFrame):
    """非模态提示卡：版本 / 说明 / 大小 / 日期 + 三选择。"""

    chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("updateCard")
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(6)

        self.title = QLabel("发现新版本", self)
        self.title.setObjectName("updateTitle")
        lay.addWidget(self.title)

        self.detail = QLabel("", self)
        self.detail.setObjectName("updateDetail")
        self.detail.setWordWrap(True)
        lay.addWidget(self.detail)

        self.changelog = QLabel("", self)
        self.changelog.setObjectName("updateChangelog")
        self.changelog.setWordWrap(True)
        lay.addWidget(self.changelog)

        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_later = QPushButton("稍后提醒")
        self.btn_skip = QPushButton("跳过此版本")
        self.btn_now = QPushButton("立即更新")
        self.btn_now.setObjectName("primary")
        self.btn_later.clicked.connect(self._choose_later)
        self.btn_skip.clicked.connect(self._choose_skip)
        self.btn_now.clicked.connect(self._choose_now)
        for btn in (self.btn_later, self.btn_skip, self.btn_now):
            row.addWidget(btn)
        lay.addLayout(row)

    @Slot()
    def _choose_later(self) -> None:
        self.chosen.emit("later")

    @Slot()
    def _choose_skip(self) -> None:
        self.chosen.emit("skip")

    @Slot()
    def _choose_now(self) -> None:
        self.chosen.emit("now")

    def show_available(self, info: dict) -> None:
        """info 来自 controller.available / prompt 信号，是只读字典。"""
        version = str(info.get("version", ""))
        current = str(info.get("current", ""))
        size = int(info.get("size", 0) or 0)
        self.title.setText(f"发现新版本 {version}")
        self.detail.setText(
            f"当前版本 {current} · 更新包 {size / 1024 / 1024:.1f} MB · "
            f"发布于 {info.get('published_at', '未知')}")
        self.changelog.setText(str(info.get("changelog", "") or "暂无更新说明")[:400])
        self.show()
        self.raise_()


class UpdateProgressCard(QFrame):
    """下载进度卡：百分比 + 可取消；Applying/RollingBack 时不显示取消。"""

    cancelled = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("updateCard")
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        self.label = QLabel("正在下载更新…", self)
        self.label.setObjectName("updateTitle")
        lay.addWidget(self.label)
        self.bar = QProgressBar(self)
        self.bar.setObjectName("updateProgress")
        self.bar.setRange(0, 100)
        lay.addWidget(self.bar)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.cancelled.emit)
        row.addWidget(self.btn_cancel)
        lay.addLayout(row)

    def show_progress(self, pct: int, total: int, label: str) -> None:
        self.bar.setValue(max(0, min(100, int(pct))))
        self.label.setText(f"{label} · {self.bar.value()}%"
                           + (f" / {total / 1024 / 1024:.1f} MB" if total else ""))
        self.show()
        self.raise_()


class UpdateResultCard(QFrame):
    """结果提示：失败时可点"查看日志"，成功时由主窗 toast 收口。"""

    open_log = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("updateCard")
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        self.label = QLabel("", self)
        self.label.setObjectName("updateDetail")
        self.label.setWordWrap(True)
        lay.addWidget(self.label)
        row = QHBoxLayout()
        row.addStretch(1)
        btn = QPushButton("查看日志")
        btn.clicked.connect(self.open_log.emit)
        row.addWidget(btn)
        lay.addLayout(row)

    def show_result(self, text: str) -> None:
        self.label.setText(text)
        self.show()
        self.raise_()


__all__ = ["UpdatePromptCard", "UpdateProgressCard", "UpdateResultCard"]
