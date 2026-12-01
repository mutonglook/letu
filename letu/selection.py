"""乐图 LeTu — 划词浮窗、词典窗、通用结果窗（全部无边框 + 自绘圆角阴影）。

为什么自己画阴影：
无边框窗口默认没有系统投影，看起来像"贴"在屏幕上。这里用几层半透明圆角矩形
叠出柔和阴影，比给 QWidget 挂 QGraphicsDropShadowEffect 稳（后者在
WA_TranslucentBackground 的顶层窗口上经常不出效果，而且会拖慢重绘）。
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextEdit,
                               QVBoxLayout, QWidget)

from . import dictionary, theme
from .aio import run_async
from .config import settings
from .frameless import _FramelessMixin
from .icons import glyph_icon


def _title_row_hit(win: QWidget, local: QPoint) -> bool:
    """顶部 44px 算标题栏（可拖动），但落在按钮 / 输入框上时必须让位。

    历史 bug：早先只判断 y 坐标，于是结果窗标题行右侧的「关闭」按钮整块
    被 Windows 当成 HTCAPTION —— 鼠标按下去变成拖窗口，按钮永远收不到
    click，用户看到的现象就是"文字识别窗口关不掉"。
    """
    if not (win.PAD <= local.y() < win.PAD + 44):
        return False
    w = win.childAt(local)
    while w is not None and w is not win:
        if isinstance(w, (QAbstractButton, QTextEdit, QLineEdit, QComboBox)):
            return False
        w = w.parentWidget()
    return True


class ShadowPanel(_FramelessMixin, QWidget):
    """无边框圆角面板 + 自绘柔和阴影。"""

    RADIUS = 10
    PAD = 14          # 留给阴影的空白（与主窗口一致）
    _resizable = False

    def __init__(self, parent=None, tool: bool = True):
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint
        flags |= Qt.WindowType.Tool if tool else Qt.WindowType.Dialog
        super().__init__(parent, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.body = QWidget(self)
        outer = QVBoxLayout(self)
        pad = self.PAD
        outer.setContentsMargins(pad, pad, pad, pad)   # 留白给阴影
        outer.setSpacing(0)
        outer.addWidget(self.body)
        self._body_layout = QVBoxLayout(self.body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(0)

    # 内容都塞进 body，布局边距由子类设
    def content_layout(self) -> QVBoxLayout:
        return self._body_layout

    def paintEvent(self, _e):
        tk = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pad = self.PAD
        rect = QRectF(self.rect()).adjusted(pad, pad, -pad, -pad)

        p.setPen(Qt.PenStyle.NoPen)
        for i in range(pad, 0, -2):
            # 越往外越淡，堆出柔和投影
            alpha = int(30 * (1 - i / pad) ** 2) + 3
            p.setBrush(QColor(0, 0, 0, alpha))
            grow = i * 0.45
            p.drawRoundedRect(rect.adjusted(-grow, -grow + 2, grow, grow + 3),
                              self.RADIUS + grow, self.RADIUS + grow)

        p.setBrush(QColor(tk.panel))
        p.setPen(QPen(QColor(tk.border), 1))
        p.drawRoundedRect(rect, self.RADIUS, self.RADIUS)
        p.end()

    def place_near(self, pos: QPoint, offset: int = 16):
        """摆在鼠标右下方，超出屏幕就往里收。"""
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else self.rect()
        self.adjustSize()
        # adjustSize 对无布局顶层窗口不可靠，这里至少保证不小于内容建议尺寸
        hint = self.sizeHint()
        if self.width() < hint.width() or self.height() < hint.height():
            self.resize(max(self.width(), hint.width()), max(self.height(), hint.height()))
        x = pos.x() + offset
        y = pos.y() + offset
        if x + self.width() > geo.right():
            x = max(geo.left(), pos.x() - self.width() - 8)
        if y + self.height() > geo.bottom():
            y = max(geo.top(), pos.y() - self.height() - 8)
        self.move(x, y)


def _btn(text: str, slot, primary: bool = False) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("pillText" if not primary else "primary")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(slot)
    return b


class SelectionPopup(ShadowPanel):
    """划词后的小浮窗：原文 + 译文 + 朗读 / 词典 / 复制。"""

    speakRequested = Signal(str)
    lookupRequested = Signal(str)
    fullTextRequested = Signal(str, str)

    def __init__(self, text: str, parent=None):
        super().__init__(parent, tool=True)
        self.text = text
        self._translated = ""
        self._anchor = QPoint(0, 0)
        from PySide6.QtCore import QTimer
        self._close_timer = QTimer(self)
        self._close_timer.setSingleShot(True)
        self._close_timer.setInterval(900)
        self._close_timer.timeout.connect(self._maybe_close)

        body = self.content_layout()
        wrap = QWidget(self.body)
        v = QVBoxLayout(wrap)
        v.setContentsMargins(14, 10, 14, 10)
        v.setSpacing(6)
        body.addWidget(wrap)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.lbl_src = QLabel(self._preview(text))
        self.lbl_src.setObjectName("popupText")
        self.lbl_src.setWordWrap(True)
        self.lbl_src.setMaximumWidth(380)
        head.addWidget(self.lbl_src, 1)
        v.addLayout(head)

        self.lbl_dst = QLabel("翻译中…")
        self.lbl_dst.setObjectName("settingHint")
        self.lbl_dst.setWordWrap(True)
        self.lbl_dst.setMaximumWidth(380)
        v.addWidget(self.lbl_dst)

        line = QFrame(self.body)
        line.setObjectName("settingSep")
        line.setFixedHeight(1)
        v.addWidget(line)

        row = QHBoxLayout()
        row.setSpacing(2)
        self.btn_speak = _btn("朗读", self._speak)
        self.btn_dict = _btn("词典", self._lookup)
        self.btn_copy = _btn("复制译文", self._copy)
        self.btn_more = _btn("完整翻译", self._open_full)
        for b in (self.btn_speak, self.btn_dict, self.btn_copy):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.btn_more)
        v.addLayout(row)

        self._start_translate()

    @staticmethod
    def _preview(text: str) -> str:
        t = " ".join(text.split())
        return t if len(t) <= 90 else t[:90] + "…"

    def _start_translate(self):
        from . import translate as tr

        src = settings.translate.get("source", "auto")
        tgt = settings.translate.get("target", "zh-CN")

        def work():
            return tr.Translator().translate(self.text, src, tgt).text

        def done(result):
            self._translated = result or ""
            self.lbl_dst.setText(self._preview(self._translated) or "（空）")
            if self.isVisible():
                self.place_near(self._anchor)

        def err(msg: str):
            self.lbl_dst.setText(f"翻译失败：{msg}")

        run_async(work, done, err)

    # ------------------------------------------------------------ 操作
    def _speak(self):
        from . import translate as tr
        target = self._translated or self.text
        lang = "zh-CN" if any("\u4e00" <= c <= "\u9fff" for c in target) else "en-US"
        tr.speak(target, lang, settings.speak_rate, settings.speak_volume)
        self.speakRequested.emit(target)

    def _lookup(self):
        self.lookupRequested.emit(self.text)

    def _copy(self):
        QGuiApplication.clipboard().setText(self._translated or self.text)

    def _open_full(self):
        # 结果窗必须交给主窗口长期持有：局部变量撑不到用户看见它，
        # Qt 会在函数返回后就把这个无父窗口销毁（实测 topLevelWidgets 立刻归零）。
        self.fullTextRequested.emit(self.text, self._translated or "（翻译中…）")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()

    # 鼠标离开一小会儿再收起：直接 leaveEvent 就 close 会在"移到按钮上"的
    # 那几毫秒里把窗口关掉，点不中按钮。
    def enterEvent(self, e):
        self._close_timer.stop()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._close_timer.start()
        super().leaveEvent(e)

    def _maybe_close(self):
        if not self.underMouse():
            self.close()

    def show_at(self, pos: QPoint):
        self._anchor = pos
        self.place_near(pos)
        self.show()
        self.raise_()
        # 浮窗摆在鼠标右下 16px，鼠标初始不在窗内，leaveEvent 永远不会触发。
        # 不主动起定时器就会一直挂在屏幕上；给 4 秒让用户先看到再自动收起。
        self._close_timer.start(4000)
        self.activateWindow()


class TextResultWindow(ShadowPanel):
    """通用结果窗：上下两块只读文本（原文 / 译文、识别结果等）。

    无边框 + 自绘标题，可拖动、可缩放（交给系统 NCHITTEST）。
    """

    def __init__(self, title: str, top: str, bottom: str = "", info: str = "",
                 parent=None):
        super().__init__(parent, tool=False)
        self.setWindowTitle(title)
        self._resizable = True

        body = self.content_layout()
        v = body
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(8)

        head = QHBoxLayout()
        self.lbl_title = QLabel(title, self.body)
        self.lbl_title.setObjectName("titleText")
        head.addWidget(self.lbl_title, 1)
        if info:
            lb = QLabel(info, self.body)
            lb.setObjectName("settingHint")
            head.addWidget(lb)
        self.btn_close = QPushButton("关闭", self.body)
        self.btn_close.setObjectName("primary")
        self.btn_close.clicked.connect(self.close)
        head.addWidget(self.btn_close)
        v.addLayout(head)

        self.ed_top = QTextEdit(self.body)
        self.ed_top.setReadOnly(True)
        self.ed_top.setPlainText(top)
        self.ed_top.setMinimumHeight(150)
        v.addWidget(self.ed_top, 1)

        self.ed_bottom = None
        if bottom:
            self.ed_bottom = QTextEdit(self.body)
            self.ed_bottom.setReadOnly(True)
            self.ed_bottom.setPlainText(bottom)
            self.ed_bottom.setMinimumHeight(150)
            v.addWidget(self.ed_bottom, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        b1 = QPushButton("复制原文", self.body)
        b1.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.ed_top.toPlainText()))
        row.addWidget(b1)
        if self.ed_bottom is not None:
            b2 = QPushButton("复制译文", self.body)
            b2.clicked.connect(
                lambda: QGuiApplication.clipboard().setText(self.ed_bottom.toPlainText()))
            row.addWidget(b2)
        b3 = QPushButton("朗读", self.body)
        b3.clicked.connect(self._speak)
        row.addWidget(b3)
        v.addLayout(row)

        self.resize(640, 460)

    def _is_title_area(self, local: QPoint) -> bool:
        return _title_row_hit(self, local)

    def _speak(self):
        from . import translate as tr
        text = self.ed_top.toPlainText()
        if self.ed_bottom is not None:
            text = self.ed_bottom.toPlainText()
        lang = "zh-CN" if any("\u4e00" <= c <= "\u9fff" for c in text) else "en-US"
        tr.speak(text, lang, settings.speak_rate, settings.speak_volume)


class DictionaryWindow(ShadowPanel):
    """词典窗：查词结果 + 朗读。"""

    def __init__(self, word: str, parent=None):
        super().__init__(parent, tool=False)
        self.setWindowTitle(f"词典 · {word}")

        v = self.content_layout()
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(8)

        head = QHBoxLayout()
        self.lbl_word = QLabel(word, self.body)
        self.lbl_word.setObjectName("emptyTitle")
        head.addWidget(self.lbl_word, 1)
        self.btn_close = QPushButton("关闭", self.body)
        self.btn_close.setObjectName("primary")
        self.btn_close.clicked.connect(self.close)
        head.addWidget(self.btn_close)
        v.addLayout(head)

        self.ed = QTextEdit(self.body)
        self.ed.setReadOnly(True)
        self.ed.setPlainText("查询中…")
        self.ed.setMinimumHeight(220)
        v.addWidget(self.ed, 1)

        row = QHBoxLayout()
        self.lbl_src = QLabel("", self.body)
        self.lbl_src.setObjectName("settingHint")
        row.addWidget(self.lbl_src, 1)
        b_speak = QPushButton("朗读", self.body)
        b_speak.clicked.connect(self._speak)
        row.addWidget(b_speak)
        b_copy = QPushButton("复制", self.body)
        b_copy.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(self.ed.toPlainText()))
        row.addWidget(b_copy)
        v.addLayout(row)

        self.entry: dictionary.Entry | None = None
        self.resize(520, 420)
        self._lookup(word)

    def _is_title_area(self, local: QPoint) -> bool:
        return _title_row_hit(self, local)

    def _lookup(self, word: str):
        def work():
            return dictionary.lookup(word)

        def done(entry: dictionary.Entry):
            self.entry = entry
            self.ed.setPlainText(dictionary.render_text(entry))
            self.lbl_word.setText(entry.word or word)
            self.lbl_src.setText(entry.source)

        def err(msg: str):
            self.ed.setPlainText(f"查询失败：{msg}")

        run_async(work, done, err)

    def _speak(self):
        from . import translate as tr
        if self.entry is None:
            return
        word = self.entry.word
        tr.speak(word, "en-US" if not any("\u4e00" <= c <= "\u9fff" for c in word) else "zh-CN",
                 settings.speak_rate, settings.speak_volume)
