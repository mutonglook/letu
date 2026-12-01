"""乐图 LeTu — Ctrl+K 命令面板（Design System 3.0 / v2.5.0）。

解决了设计诊断里的第二条：「30+ 功能全靠快捷键记忆，界面上查不到 = 功能不存在」。
所有命令来自 commands.COMMANDS，每条右侧显示快捷键；支持中文 / 拼音 / 英文
模糊搜索、最近使用、↑↓ 选择、Enter 执行、Esc 关闭。

面板本身复用 FramelessDialog 的阴影壳 + DWM 亚克力，和三模式浮层共用一套 Token，
不再另写一份颜色（P3「统一壳」的一部分）。
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QVBoxLayout, QWidget)

from . import commands as cmd_reg, theme
from .config import settings
from .frameless import FramelessDialog
from .icons import glyph_icon

ROW_H = 44          # 触控目标 ≥44px（设计验收指标）
GROUP_H = 26


class _Kbd(QLabel):
    """快捷键徽标：菜单 / 面板 / 提示条共用同一种视觉语言。"""

    def __init__(self, text: str, parent=None):
        super().__init__(text or "—", parent)
        self.setObjectName("kbd")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumWidth(30)


class _Row(QWidget):
    def __init__(self, cmd: cmd_reg.Command, shortcut: str, parent=None):
        super().__init__(parent)
        self.setObjectName("cmdRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 12, 0)
        lay.setSpacing(10)

        self.icon = QLabel(self)
        self.icon.setFixedSize(20, 20)
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._glyph = cmd.icon
        self.icon.setPixmap(
            glyph_icon(cmd.icon, theme.icon_color(), 18).pixmap(20, 20)
            if cmd.icon else QPixmap())
        lay.addWidget(self.icon)

        box = QVBoxLayout()
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        name = QLabel(cmd.title, self)
        name.setObjectName("cmdTitle")
        box.addWidget(name)
        if cmd.description:
            desc = QLabel(cmd.description, self)
            desc.setObjectName("cmdDesc")
            box.addWidget(desc)
        lay.addLayout(box, 1)

        self.kbd = _Kbd(shortcut, self)
        lay.addWidget(self.kbd, 0, Qt.AlignmentFlag.AlignRight)

    def refresh_theme(self):
        if self._glyph:
            self.icon.setPixmap(
                glyph_icon(self._glyph, theme.icon_color(), 18).pixmap(20, 20))


class CommandPalette(FramelessDialog):
    """可搜索的命令面板。非模态、可复用同一个实例，避免反复开窗堆对象。"""

    executed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("命令面板")
        self.setObjectName("commandPalette")
        self.setFixedSize(620, 500)
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.panel.setObjectName("cmdPanel")
        self._rows: list[_Row] = []
        self._visible_ids: list[str] = []

        root = self.body_layout
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 搜索行 ----
        search = QWidget(self.panel)
        search.setObjectName("cmdSearch")
        search.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        search.setFixedHeight(52)
        sl = QHBoxLayout(search)
        sl.setContentsMargins(14, 0, 12, 0)
        sl.setSpacing(10)
        self.search_icon = QLabel(search)
        self.search_icon.setFixedSize(18, 18)
        self.search_icon.setPixmap(
            glyph_icon("search", theme.icon_color(), 18).pixmap(18, 18))
        sl.addWidget(self.search_icon)
        self.edit = QLineEdit(search)
        self.edit.setObjectName("cmdInput")
        self.edit.setPlaceholderText("搜索功能、拼音或快捷键…  例如：打印 / dayin / ctrl+p")
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(self._refresh)
        sl.addWidget(self.edit, 1)
        esc = _Kbd("Esc", search)
        sl.addWidget(esc)
        root.addWidget(search)

        # ---- 结果列表 ----
        self.list = QListWidget(self.panel)
        self.list.setObjectName("cmdList")
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.itemDoubleClicked.connect(lambda _it: self._run_current())
        self.list.itemClicked.connect(lambda it: self.list.setCurrentItem(it))
        root.addWidget(self.list, 1)

        # ---- 底部提示 ----
        foot = QWidget(self.panel)
        foot.setObjectName("cmdFoot")
        foot.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        foot.setFixedHeight(32)
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(14, 0, 14, 0)
        fl.setSpacing(8)
        self.hint = QLabel("↑↓ 选择 · Enter 执行 · Esc 关闭 · 每条都显示快捷键", foot)
        self.hint.setObjectName("cmdDesc")
        fl.addWidget(self.hint, 1)
        self.count = QLabel("", foot)
        self.count.setObjectName("cmdDesc")
        fl.addWidget(self.count)
        root.addWidget(foot)

        # 键盘：用窗口级 shortcut，焦点在输入框里也能捕获
        for seq, slot in (("Up", lambda: self._move(-1)),
                          ("Down", lambda: self._move(1)),
                          ("Return", self._run_current),
                          ("Enter", self._run_current),
                          ("Escape", self.hide)):
            s = QShortcut(QKeySequence(seq), self)
            s.setContext(Qt.ShortcutContext.WindowShortcut)
            s.activated.connect(slot)

        self._refresh()

    # ------------------------------------------------------------ 数据
    def _add_group(self, text: str):
        it = QListWidgetItem(self.list)
        it.setFlags(Qt.ItemFlag.NoItemFlags)
        it.setSizeHint(QSize(self.list.width(), GROUP_H))
        lb = QLabel(text, self.list)
        lb.setObjectName("cmdGroupHead")
        lb.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.list.setItemWidget(it, lb)

    def _add_cmd(self, cmd: cmd_reg.Command):
        it = QListWidgetItem(self.list)
        it.setSizeHint(QSize(self.list.width(), ROW_H))
        it.setData(Qt.ItemDataRole.UserRole, cmd.id)
        row = _Row(cmd, cmd_reg.shortcut_text(cmd), self.list)
        self._rows.append(row)
        self._visible_ids.append(cmd.id)
        self.list.setItemWidget(it, row)
        if cmd.needs_image and not getattr(self, "_has_image", True):
            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            row.setEnabled(False)

    def _refresh(self):
        self.list.clear()
        self._rows.clear()
        self._visible_ids.clear()
        q = self.edit.text().strip()
        if q:
            hits = cmd_reg.search(q)
            self._add_group(f"匹配结果 · {len(hits)} 项")
            for c in hits:
                self._add_cmd(c)
            if not hits:
                self._add_group("没有匹配的功能，试试「截图」「翻译」「打印」")
            if len(hits) < 4:
                # 结果很少时补一段最近使用 / 常用功能，别让面板空一大片
                # （设计稿里「匹配结果」下面本来就还有第二段）
                used = {c.id for c in hits}
                recent = [cmd_reg.get(i) for i in getattr(settings, "recent_commands", [])]
                extra = [c for c in recent if c is not None and c.id not in used][:4]
                label = "最近使用" if extra else ""
                if not extra:
                    extra = [cmd_reg.get(i) for i in
                             ("open_image", "pick_text", "print", "settings")]
                    extra = [c for c in extra if c is not None and c.id not in used]
                    label = "常用功能"
                if extra:
                    self._add_group(label)
                    for c in extra:
                        self._add_cmd(c)
        else:
            recent = [i for i in getattr(settings, "recent_commands", [])
                      if cmd_reg.get(i) is not None][:6]
            if recent:
                self._add_group("最近使用")
                for i in recent:
                    self._add_cmd(cmd_reg.get(i))
            self._add_group("常用功能")
            favs = ("open_image", "pick_text", "ocr_current", "translate_current",
                    "print", "wallpaper", "settings", "command_palette")
            for i in favs:
                c = cmd_reg.get(i)
                if c is not None:
                    self._add_cmd(c)
        # 选中第一条可选项
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.flags() & Qt.ItemFlag.ItemIsSelectable:
                self.list.setCurrentRow(i)
                break
        self.count.setText(f"{len(self._visible_ids)} 项")

    def set_has_image(self, has: bool):
        self._has_image = bool(has)
        self._refresh()

    def refresh_shortcuts(self):
        """改键后重建列表，让已打开的命令面板也立刻显示新键位。"""
        self._refresh()

    # ------------------------------------------------------------ 交互
    def _move(self, delta: int):
        rows = [i for i in range(self.list.count())
                if self.list.item(i).flags() & Qt.ItemFlag.ItemIsSelectable]
        if not rows:
            return
        cur = self.list.currentRow()
        pos = rows.index(cur) if cur in rows else -1
        self.list.setCurrentRow(rows[max(0, min(len(rows) - 1, pos + delta))])

    def _run_current(self):
        it = self.list.currentItem()
        if it is None or not (it.flags() & Qt.ItemFlag.ItemIsEnabled):
            return
        cid = it.data(Qt.ItemDataRole.UserRole)
        if not cid:
            return
        self.hide()
        self.executed.emit(str(cid))

    def show_for(self, parent: QWidget | None = None, has_image: bool = True):
        """居中浮在父窗口上方 1/3 处，重复按 Ctrl+K 复用同一实例。"""
        self.set_has_image(has_image)
        self.edit.clear()
        self.edit.setFocus()
        if parent is not None and parent.isVisible():
            g = parent.geometry()
            p = parent.mapToGlobal(QPoint(0, 0))
            self.move(p.x() + (g.width() - self.width()) // 2,
                      p.y() + max(24, int(g.height() * 0.18)))
        else:
            from PySide6.QtGui import QGuiApplication
            scr = QGuiApplication.primaryScreen()
            if scr is not None:
                c = scr.availableGeometry().center()
                self.move(c.x() - self.width() // 2, c.y() - self.height() // 2)
        self.show()
        self.raise_()
        self.activateWindow()

    def refresh_theme(self):
        self.search_icon.setPixmap(
            glyph_icon("search", theme.icon_color(), 18).pixmap(18, 18))
        for row in self._rows:
            row.refresh_theme()
