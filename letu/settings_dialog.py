"""乐图 LeTu — 设置窗口（文字化、无边框）。

按用户要求：设置项一律用文字排版，不做图标卡片、不做图形化开关。
左边是一列纯文字导航，右边是一行一项的"标签 + 控件"；
改动立刻生效，不需要点"确定"，底部只留一个"关闭"。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QRadioButton, QScrollArea, QSpinBox,
                               QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from . import assoc, autostart, commands as cmd_reg, dictionary, theme
from .config import (APP_NAME, APP_VERSION, DEFAULT_HOTKEYS, DEFAULT_WINDOW_HOTKEYS,
                     HOTKEY_GROUPS, HOTKEY_LABELS, WINDOW_HOTKEY_GROUPS,
                     WINDOW_HOTKEY_LABELS, data_dir, settings)
from .frameless import FramelessDialog, make_draggable, mark_as_button
from .icons import glyph_icon


def _canonical_seq(text: str) -> str:
    """统一键位写法：HotkeyEdit 录入的 Win 在 Qt 里叫 Meta。

    菜单 / 托盘徽标直接用 settings 里的字符串显示，规范成 Ctrl+Alt+Z 这种
    大小写比整串 upper 好看；Qt 不认的组合保留原文，交给各自的校验器报错。
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    parts = ["Meta" if p.strip().upper() == "WIN" else p.strip()
             for p in raw.split("+")]
    joined = "+".join(parts)
    return QKeySequence(joined).toString() or joined


# ---------------------------------------------------------------- 快捷键录入
class HotkeyEdit(QLineEdit):
    """点一下，直接按组合键就录进去。

    allow_single=True 用于窗口内快捷键：Left / Space / F5 这些单键在
    QShortcut 下是合法的，但 Win32 RegisterHotKey 不接受，不能混用规则。
    """

    def __init__(self, seq: str = "", parent=None, allow_single: bool = False):
        super().__init__(parent)
        self._allow_single = bool(allow_single)
        self.setReadOnly(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedWidth(150)
        self.setPlaceholderText("点击后按键")
        self.setText(seq)
        self.setToolTip(
            "点一下，然后直接按键；按 Delete 或 Esc 清空（= 不绑定）"
            if allow_single else
            "点一下，然后直接按组合键；按 Delete 或 Esc 清空（= 不绑定）")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def keyPressEvent(self, e):
        key = e.key()
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace, Qt.Key.Key_Escape):
            self.setText("")
            return
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt,
                   Qt.Key.Key_Meta, Qt.Key.Key_unknown):
            return
        mods = e.modifiers()
        parts = []
        if mods & Qt.KeyboardModifier.ControlModifier:
            parts.append("Ctrl")
        if mods & Qt.KeyboardModifier.AltModifier:
            parts.append("Alt")
        if mods & Qt.KeyboardModifier.ShiftModifier:
            parts.append("Shift")
        if mods & Qt.KeyboardModifier.MetaModifier:
            parts.append("Win")   # parse_sequence 支持 Win/Meta，以前漏了这一档
        if not parts and not self._allow_single:
            return              # RegisterHotKey 不接受单键，必须带修饰键
        text = QKeySequence(key).toString()
        if not text:
            return
        parts.append(text.upper() if len(text) == 1 else text)
        self.setText("+".join(parts))
        self.clearFocus()


# ---------------------------------------------------------------- 排版小件
class Row(QWidget):
    """一行设置：左边文字，右边控件，下面可选一行灰色说明。"""

    def __init__(self, label: str, hint: str = "", parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 9, 4, 9)
        outer.setSpacing(3)

        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        self.lbl = QLabel(label, self)
        self.lbl.setObjectName("settingLabel")
        line.addWidget(self.lbl, 1)
        self.ctl = QHBoxLayout()
        self.ctl.setContentsMargins(0, 0, 0, 0)
        self.ctl.setSpacing(8)
        line.addLayout(self.ctl)
        outer.addLayout(line)

        self.hint = None
        if hint:
            self.hint = QLabel(hint, self)
            self.hint.setObjectName("settingHint")
            self.hint.setWordWrap(True)
            outer.addWidget(self.hint)

    def add(self, w: QWidget) -> QWidget:
        self.ctl.addWidget(w)
        return w


def _sep() -> QFrame:
    f = QFrame()
    f.setObjectName("settingSep")
    f.setFixedHeight(1)
    return f


def _group(text: str) -> QLabel:
    lb = QLabel(text)
    lb.setObjectName("settingGroup")
    return lb


class SettingsDialog(FramelessDialog):
    themeChanged = Signal(str)
    hotkeysChanged = Signal()
    settingsChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} · 设置")
        self.resize(780, 600)
        self.setMinimumSize(680, 500)
        self._hk_edits: dict[str, HotkeyEdit] = {}       # 全局 RegisterHotKey
        self._win_hk_edits: dict[str, HotkeyEdit] = {}   # 窗口内 QShortcut

        root = self.body_layout
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_titlebar())

        body = QWidget(self)
        root.addWidget(body, 1)
        hb = QHBoxLayout(body)
        hb.setContentsMargins(0, 0, 0, 0)
        hb.setSpacing(0)

        # ---- 左栏：搜索框 + 11 项图标导航（对齐参考图3的信息架构）----
        # 11 项导航按语义映射到 5 个真实设置页；搜索框实时过滤导航项。
        side = QWidget(body)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(10, 12, 10, 10)
        sv.setSpacing(8)
        self.ed_search = QLineEdit(side)
        self.ed_search.setObjectName("settingsSearch")
        self.ed_search.setPlaceholderText("搜索设置")
        self.ed_search.setClearButtonEnabled(True)
        sv.addWidget(self.ed_search)

        self.nav = QListWidget(side)
        self.nav.setObjectName("navList")
        self.nav.setIconSize(QSize(16, 16))
        sv.addWidget(self.nav, 1)
        hb.addWidget(side)

        # (标签, 图标, 目标页, 页标题, 页描述)
        self._nav_map = [
            ("常规设置", "sliders",     0, "常规设置", "语言、启动与文件关联"),
            ("外观",     "palette",    1, "外观", "主题与磨玻璃质感"),
            ("图片处理", "image",      1, "图片处理", "缩放、平滑与浏览行为"),
            ("性能",     "zap",        1, "性能", "缓存与解码性能"),
            ("动作",     "update",     2, "动作", "命令与全局快捷键"),
            ("文件关联", "folder_open", 0, "常规设置", "语言、启动与文件关联"),
            ("文件缩略图", "grid",     1, "文件缩略图", "资源管理器缩略图注册"),
            ("快捷键",   "keyboard",   2, "快捷键", "全局与窗口内快捷键"),
            ("自定义",   "edit",       3, "自定义", "翻译与朗读服务"),
            ("拓展功能", "more",       3, "拓展功能", "翻译与朗读扩展"),
            ("关于",     "info",       4, "关于", "版本与开源信息"),
        ]
        for label, icon, *_ in self._nav_map:
            it = QListWidgetItem(label)
            it.setIcon(glyph_icon(icon, theme.icon_color(), 16))
            self.nav.addItem(it)

        self.stack = QStackedWidget(body)
        # 页标题（动态跟随导航项）
        head = QWidget(body)
        hv = QVBoxLayout(head)
        hv.setContentsMargins(24, 16, 24, 0)
        hv.setSpacing(2)
        self.page_heading = QLabel(head)
        self.page_heading.setObjectName("pageHeading")
        self.page_desc = QLabel(head)
        self.page_desc.setObjectName("pageDesc")
        hv.addWidget(self.page_heading)
        hv.addWidget(self.page_desc)
        sv2 = QVBoxLayout()
        sv2.setContentsMargins(0, 0, 0, 0)
        sv2.setSpacing(0)
        sv2.addWidget(head)
        sv2.addWidget(self.stack, 1)
        holder = QWidget(body)
        holder.setLayout(sv2)
        hb.addWidget(holder, 1)
        for builder in (self._page_general, self._page_viewer, self._page_hotkeys,
                        self._page_translate, self._page_about):
            self.stack.addWidget(self._wrap_scroll(builder()))

        def _on_nav(row: int) -> None:
            if 0 <= row < len(self._nav_map):
                _, _, page, heading, desc = self._nav_map[row]
                self.stack.setCurrentIndex(page)
                self.page_heading.setText(heading)
                self.page_desc.setText(desc)
                self.page_heading.setVisible(True)
                self.page_desc.setVisible(True)
                # 图标选中态提亮
                for i in range(self.nav.count()):
                    name = self._nav_map[i][1]
                    self.nav.item(i).setIcon(glyph_icon(
                        name, theme.current().accent if i == row else theme.icon_color(), 16))

        self.nav.currentRowChanged.connect(_on_nav)
        _on_nav(0)
        self.nav.setCurrentRow(0)
        self.ed_search.textChanged.connect(self._filter_nav)

    def _filter_nav(self, text: str) -> None:
        q = (text or "").strip().lower()
        for i in range(self.nav.count()):
            label = self._nav_map[i][0]
            self.nav.setRowHidden(i, bool(q) and q not in label.lower())

        foot = QWidget(self.panel)
        foot.setObjectName("footerBar")
        fv = QHBoxLayout(foot)
        fv.setContentsMargins(16, 8, 16, 8)
        # v2.5.2：底部不再摆"改动即时生效"这类提示文案，只留操作反馈位
        self.footer_note = QLabel("", foot)
        self.footer_note.setObjectName("settingHint")
        fv.addWidget(self.footer_note, 1)
        # 确定 / 关闭都走 accept()，里面会先提交还没点「应用快捷键」的编辑
        btn_close = QPushButton("关闭", foot)
        btn_close.clicked.connect(self.accept)
        fv.addWidget(btn_close)
        btn_ok = QPushButton("确定", foot)
        btn_ok.setObjectName("primary")
        btn_ok.clicked.connect(self.accept)
        fv.addWidget(btn_ok)
        root.addWidget(foot)

    # ------------------------------------------------------------ 外框
    def _build_titlebar(self) -> QWidget:
        bar = QWidget(self)
        bar.setObjectName("titleBar")
        bar.setFixedHeight(40)
        make_draggable(bar)
        hb = QHBoxLayout(bar)
        hb.setContentsMargins(14, 0, 8, 0)
        t = QLabel("设置", bar)
        t.setObjectName("titleText")
        hb.addWidget(t)
        hb.addStretch(1)
        b = QToolButton(bar)
        b.setObjectName("winBtn")
        b.setFixedSize(38, 28)
        b.setIconSize(QSize(16, 16))
        b.setIcon(glyph_icon("close", theme.current().text, 16))
        b.setToolTip("关闭")
        b.clicked.connect(self.accept)
        mark_as_button(b)
        hb.addWidget(b)
        return bar

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        sc = QScrollArea(self)
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        v = QVBoxLayout(holder)
        v.setContentsMargins(22, 4, 22, 22)
        v.setSpacing(0)
        v.addWidget(inner)
        v.addStretch(1)
        sc.setWidget(holder)
        return sc

    def _page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        return w

    def _note(self, parent_layout, text: str = "") -> QLabel:
        lb = QLabel(text)
        lb.setObjectName("settingHint")
        lb.setWordWrap(True)
        parent_layout.addWidget(lb)
        return lb

    # ------------------------------------------------------------ 常规
    def _page_general(self) -> QWidget:
        w = self._page()
        v = w.layout()

        v.addWidget(_group("外观"))
        r = Row("皮肤", "浅色更接近 Windows 11 照片应用；深色适合夜里看图。")
        self.rb_light = QRadioButton("浅色")
        self.rb_dark = QRadioButton("深色")
        self.rb_system = QRadioButton("跟随系统")
        # 互斥组：两个复选框并列时用户可能两个都点掉，单选框没有这个歧义
        self._theme_group = QButtonGroup(self)
        self._theme_group.setExclusive(True)
        for rb, mode in ((self.rb_light, "light"), (self.rb_dark, "dark"),
                         (self.rb_system, "system")):
            self._theme_group.addButton(rb)
            rb.toggled.connect(lambda on, m=mode: self._on_theme_radio(on, m))
            r.add(rb)
        default_rb = {"light": self.rb_light, "dark": self.rb_dark,
                      "system": self.rb_system}.get(settings.theme, self.rb_light)
        default_rb.setChecked(True)
        v.addWidget(r)
        v.addWidget(_sep())

        v.addWidget(_group("系统集成"))
        r = Row("开机自动启动",
                "写当前用户的 Run 注册表项，不需要管理员权限；取消勾选即删除。")
        self.cb_auto = QCheckBox("随 Windows 启动")
        self.cb_auto.setChecked(autostart.is_enabled())
        self.cb_auto.clicked.connect(self._set_autostart)
        r.add(self.cb_auto)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("设为默认看图程序",
                "Windows 不允许软件静默改默认程序（有防篡改校验）。这里做两件事："
                "把乐图注册进右键「打开方式」和系统「默认应用」列表，然后帮你打开设置页，"
                "剩下点一下就好。")
        self.btn_assoc = QPushButton()
        self.btn_assoc.clicked.connect(self._toggle_assoc)
        r.add(self.btn_assoc)
        btn_open = QPushButton("打开系统设置")
        btn_open.clicked.connect(self._open_default_apps)
        r.add(btn_open)
        v.addWidget(r)
        self.assoc_note = self._note(v)
        self._refresh_assoc_note()
        v.addWidget(_sep())

        v.addWidget(_group("截图"))
        r = Row("保存目录")
        self.ed_dir = QLineEdit(settings.save_dir)
        self.ed_dir.setReadOnly(True)
        self.ed_dir.setMinimumWidth(280)
        self.ed_dir.setToolTip(settings.save_dir)
        self.ed_dir.setCursorPosition(0)      # 只读路径默认显示盘符开头，别只给尾巴
        r.add(self.ed_dir)
        b = QPushButton("选择…")
        b.clicked.connect(self._pick_dir)
        r.add(b)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("截完自动复制到剪贴板", "截图后可直接 Ctrl+V 粘到聊天窗口。")
        self.cb_copy = QCheckBox("开启")
        self.cb_copy.setChecked(settings.auto_copy)
        self.cb_copy.clicked.connect(self._set_auto_copy)
        r.add(self.cb_copy)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("截完自动保存", "按上面的目录存 PNG，同时保留在剪贴板里。")
        self.cb_save = QCheckBox("开启")
        self.cb_save.setChecked(settings.auto_save)
        self.cb_save.clicked.connect(self._set_auto_save)
        r.add(self.cb_save)
        v.addWidget(r)
        return w

    def _on_theme_radio(self, checked: bool, mode: str):
        if checked and settings.theme != mode:
            self._set_theme(mode)

    def _set_theme(self, mode: str):
        settings.theme = mode
        settings.save()
        for rb, m in ((self.rb_light, "light"), (self.rb_dark, "dark"),
                      (self.rb_system, "system")):
            rb.blockSignals(True)
            rb.setChecked(m == mode)
            rb.blockSignals(False)
        self.themeChanged.emit(mode)

    def _set_autostart(self, checked: bool):
        ok, msg = autostart.set_enabled(checked)
        if not ok:
            self.cb_auto.setChecked(not checked)
            QMessageBox.warning(self, "开机自启动", msg)
            return
        settings.autostart = checked
        settings.save()
        self.footer_note.setText(msg)

    def _refresh_assoc_note(self):
        registered = assoc.is_registered()
        self.btn_assoc.setText("取消注册" if registered else "注册")
        if registered:
            self.assoc_note.setText("状态：已注册。在「默认应用」里搜“乐图”就能设为默认；"
                                    "不想用了点「取消注册」即可移除。")
        else:
            self.assoc_note.setText("状态：尚未注册。点「注册」后，右键任意图片就能看到乐图。")

    def _toggle_assoc(self):
        # assoc.unregister() 以前定义了却没有任何入口，用户注册后无法在软件内撤销
        ok, msg = (assoc.unregister() if assoc.is_registered() else assoc.register())
        settings.default_viewer = bool(ok and assoc.is_registered())
        settings.save()
        self._refresh_assoc_note()
        self.footer_note.setText(msg)
        if not ok:
            QMessageBox.warning(self, "操作失败", msg)

    def _register_assoc(self):
        ok, msg = assoc.register()
        settings.default_viewer = ok
        settings.save()
        self._refresh_assoc_note()
        self.footer_note.setText(msg)
        if not ok:
            QMessageBox.warning(self, "注册失败", msg)

    def _open_default_apps(self):
        if not assoc.is_registered():
            self._register_assoc()
        if not assoc.open_default_apps_settings():
            QMessageBox.information(
                self, "默认应用",
                "没能自动打开设置页。请手动打开：\n设置 → 应用 → 默认应用 → 搜索“乐图”。")
        else:
            self.footer_note.setText("已在系统设置里打开“默认应用”，搜索“乐图”即可。")

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择截图保存目录", settings.save_dir)
        if d:
            settings.save_dir = d
            settings.save()
            self.ed_dir.setText(d)
            self.ed_dir.setToolTip(d)
            self.ed_dir.setCursorPosition(0)
            self.settingsChanged.emit()

    def _set_auto_copy(self, checked: bool):
        settings.auto_copy = checked
        settings.save()

    def _set_auto_save(self, checked: bool):
        settings.auto_save = checked
        settings.save()

    # ------------------------------------------------------------ 看图
    def _page_viewer(self) -> QWidget:
        w = self._page()
        v = w.layout()

        v.addWidget(_group("显示"))
        r = Row("双击画面", "第一下双击进入全屏；再双击一次回到原始大小（1:1）。"
                            "滚轮可以任意缩放，Ctrl+0 适应窗口、Ctrl+1 实际大小。")
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("打开图片时窗口自适应", "按当前图片的宽高把窗口调到合适大小（只调一次，"
                                       "滚轮缩放不会再改变窗口）。全屏 / 最大化时不生效。")
        self.cb_fit_open = QCheckBox("自适应")
        self.cb_fit_open.setChecked(bool(settings.viewer.get("fit_window_on_open", True)))
        self.cb_fit_open.clicked.connect(self._set_fit_open)
        r.add(self.cb_fit_open)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("拖动边框时图片自动适应", "用鼠标拖窗口边缘改变大小后，图片自动重新适应画布，"
                                         "不会被裁掉也不用手动按 Ctrl+0。")
        self.cb_fit_resize = QCheckBox("自动适应")
        self.cb_fit_resize.setChecked(bool(settings.viewer.get("auto_fit_on_resize", True)))
        self.cb_fit_resize.clicked.connect(self._set_fit_resize)
        r.add(self.cb_fit_resize)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("磨玻璃与窗口阴影", "开启：DWM 亚克力 + 窗口外圈淡阴影 + 顶部高光（v3.0 外观）；"
                              "关闭：立刻回到实色 + 1px 细边框。所有已打开的窗口同步切换。")
        self.cb_glass = QCheckBox("开启")
        self.cb_glass.setChecked(bool(settings.glass))
        self.cb_glass.clicked.connect(self._set_glass)
        r.add(self.cb_glass)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("启动时恢复上次图片", "关掉则每次启动都停在空白页，等你拖图进来。")
        self.cb_restore = QCheckBox("恢复")
        self.cb_restore.setChecked(bool(settings.viewer.get("restore_last", True)))
        self.cb_restore.clicked.connect(self._set_restore)
        r.add(self.cb_restore)
        v.addWidget(r)
        v.addWidget(_sep())

        v.addWidget(_group("幻灯片"))
        r = Row("循环播放", "播到最后一张后再从第一张继续。")
        self.cb_loop = QCheckBox("循环")
        self.cb_loop.setChecked(bool(settings.viewer.get("loop_slideshow", True)))
        self.cb_loop.clicked.connect(self._set_loop)
        r.add(self.cb_loop)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("幻灯片间隔（秒）", "按 F5 进入全屏幻灯片时每张停留的时间。")
        self.sp_slide = QSpinBox()
        self.sp_slide.setRange(1, 30)
        self.sp_slide.setValue(int(settings.slideshow_interval or 3))
        self.sp_slide.valueChanged.connect(self._set_slide)
        r.add(self.sp_slide)
        v.addWidget(r)
        v.addWidget(_sep())

        v.addWidget(_group("性能"))
        r = Row("平滑缩放", "大图缩放更细腻；机器较老可以关掉换流畅。")
        self.cb_smooth = QCheckBox("开启")
        self.cb_smooth.setChecked(bool(settings.viewer.get("smooth", True)))
        self.cb_smooth.clicked.connect(self._set_smooth)
        r.add(self.cb_smooth)
        v.addWidget(r)
        return w

    def _set_smooth(self, checked: bool):
        settings.viewer["smooth"] = checked
        settings.save()
        self.settingsChanged.emit()

    def _set_fit_open(self, checked: bool):
        settings.viewer["fit_window_on_open"] = checked
        settings.save()

    def _set_fit_resize(self, checked: bool):
        settings.viewer["auto_fit_on_resize"] = checked
        settings.save()

    def _set_glass(self, checked: bool):
        settings.glass = bool(checked)
        settings.save()
        self.settingsChanged.emit()

    def _set_loop(self, checked: bool):
        settings.viewer["loop_slideshow"] = checked
        settings.save()

    def _set_restore(self, checked: bool):
        settings.viewer["restore_last"] = checked
        settings.save()

    def _set_slide(self, value: int):
        settings.slideshow_interval = int(value)
        settings.save()

    # ------------------------------------------------------------ 快捷键
    def _page_hotkeys(self) -> QWidget:
        w = self._page()
        v = w.layout()

        r = Row("启用全局快捷键", "关掉之后只有乐图窗口在前台时快捷键才生效。")
        self.cb_hk = QCheckBox("启用")
        self.cb_hk.setChecked(settings.hotkeys_enabled)
        self.cb_hk.clicked.connect(self._toggle_hotkeys)
        r.add(self.cb_hk)
        v.addWidget(r)
        v.addWidget(_sep())

        # v2.5.2：删掉「怎么改」这类可发现性文案；HotkeyEdit 自身的
        # placeholder / tooltip 已经把录入方式讲清楚，不需要再占一整行。
        # 窗口内键位独立成组：QShortcut 支持 Left / Space / F5 单键。
        v.addWidget(_group("窗口内快捷键（只在乐图窗口前台生效）"))
        for title, keys in WINDOW_HOTKEY_GROUPS:
            v.addWidget(_group(title))
            for key in keys:
                r = Row(WINDOW_HOTKEY_LABELS.get(key, key))
                edit = HotkeyEdit(
                    settings.window_hotkeys.get(key, DEFAULT_WINDOW_HOTKEYS.get(key, "")),
                    allow_single=True)
                self._win_hk_edits[key] = edit
                r.add(edit)
                v.addWidget(r)
            v.addWidget(_sep())

        v.addWidget(_group("全局快捷键（未启动时也可用）"))
        for title, keys in HOTKEY_GROUPS:
            v.addWidget(_group(title))
            for key in keys:
                r = Row(HOTKEY_LABELS.get(key, key))
                edit = HotkeyEdit(settings.hotkeys.get(key, DEFAULT_HOTKEYS.get(key, "")))
                self._hk_edits[key] = edit
                r.add(edit)
                v.addWidget(r)
            v.addWidget(_sep())

        row = QWidget()
        hv = QHBoxLayout(row)
        hv.setContentsMargins(4, 10, 4, 2)
        hv.addStretch(1)
        b1 = QPushButton("恢复默认")
        b1.clicked.connect(self._reset_hotkeys)
        hv.addWidget(b1)
        b2 = QPushButton("应用快捷键")
        b2.setObjectName("primary")
        b2.clicked.connect(self._apply_hotkeys)
        hv.addWidget(b2)
        v.addWidget(row)

        self.hk_note = self._note(v)

        # ---- v2.5：全部功能与快捷键清单（和 Ctrl+K 面板同一份注册表） ----
        # 按任务分组列全，每条带快捷键徽标，可筛选；改键后调用
        # _refresh_command_list 同步。v2.5.2 去掉上面的引导文案。
        v.addWidget(_sep())
        v.addWidget(_group("全部功能 · 按任务分组"))
        self.cmd_filter = QLineEdit(w)
        self.cmd_filter.setPlaceholderText("筛选功能或快捷键…")
        self.cmd_filter.setClearButtonEnabled(True)
        self.cmd_filter.textChanged.connect(self._refresh_command_list)
        v.addWidget(self.cmd_filter)
        self.cmd_list = QListWidget(w)
        self.cmd_list.setObjectName("cmdList")
        self.cmd_list.setFixedHeight(300)
        self.cmd_list.setFrameShape(QFrame.Shape.NoFrame)
        self.cmd_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.cmd_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        v.addWidget(self.cmd_list)
        self._refresh_command_list("")
        return w

    def _refresh_command_list(self, query: str = ""):
        """按任务分组列出全部命令；筛选走注册表的同一套模糊匹配。"""
        lst = getattr(self, "cmd_list", None)
        if lst is None:
            return
        lst.clear()
        q = (query or "").strip().lower()
        hits = set(c.id for c in cmd_reg.search(q)) if q else None
        total = 0
        for group in cmd_reg.GROUPS:
            items = [c for c in cmd_reg.by_group(group)
                     if hits is None or c.id in hits]
            if not items:
                continue
            head = QListWidgetItem(lst)
            head.setFlags(Qt.ItemFlag.NoItemFlags)
            head.setSizeHint(QSize(lst.width(), 24))
            lb = QLabel(f"{group} · {cmd_reg.group_label(group)}", lst)
            lb.setObjectName("cmdGroupHead")
            lb.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            lst.setItemWidget(head, lb)
            for c in items:
                it = QListWidgetItem(lst)
                it.setSizeHint(QSize(lst.width(), 30))
                it.setFlags(Qt.ItemFlag.NoItemFlags)   # 只读清单，不在这里执行
                row = QWidget(lst)
                h = QHBoxLayout(row)
                h.setContentsMargins(10, 0, 12, 0)
                name = QLabel(c.title, row)
                name.setObjectName("settingLabel")
                h.addWidget(name, 1)
                kbd = QLabel(cmd_reg.shortcut_text(c) or "—", row)
                kbd.setObjectName("kbd")
                kbd.setAlignment(Qt.AlignmentFlag.AlignCenter)
                kbd.setMinimumWidth(30)
                h.addWidget(kbd)
                lst.setItemWidget(it, row)
                total += 1
        if total == 0:
            head = QListWidgetItem(lst)
            head.setFlags(Qt.ItemFlag.NoItemFlags)
            lb = QLabel("没有匹配的功能", lst)
            lb.setObjectName("cmdGroupHead")
            lst.setItemWidget(head, lb)

    def _toggle_hotkeys(self, checked: bool):
        settings.hotkeys_enabled = checked
        settings.save()
        self.hotkeysChanged.emit()

    def accept(self):
        """确定 / 关闭 / 标题栏 ✕ 都先提交待应用的编辑，再退出对话框。

        旧版只有「应用快捷键」按钮会写盘，用户改完直接关窗口就静默丢了。
        """
        if not self._apply_hotkeys(closing=True):
            return                          # 有冲突 / 非法键：留在页面让用户修
        super().accept()

    def _reset_hotkeys(self):
        for key, edit in self._hk_edits.items():
            edit.setText(DEFAULT_HOTKEYS.get(key, ""))
        for key, edit in self._win_hk_edits.items():
            edit.setText(DEFAULT_WINDOW_HOTKEYS.get(key, ""))
        self.hk_note.setText("已填回默认值，点「确定」生效。")

    def _apply_hotkeys(self, _checked: bool = False, closing: bool = False) -> bool:
        """校验并提交全局 + 窗口两套键位；成功返回 True。"""
        from .hotkey import parse_sequence

        new_global = {k: _canonical_seq(e.text())
                      for k, e in self._hk_edits.items()}
        new_window = {k: _canonical_seq(e.text())
                      for k, e in self._win_hk_edits.items()}

        # 重复检查统一用 QKeySequence 归一化：'Ctrl+A' / 'CTRL+A' 算同一个，
        # 全局与窗口撞键也要报出来（两个入口同时触发会执行两次）。
        seen: dict[str, str] = {}
        dup: list[str] = []
        for mapping, labels, scope in (
                (new_global, HOTKEY_LABELS, "全局"),
                (new_window, WINDOW_HOTKEY_LABELS, "窗口")):
            for action, seq in mapping.items():
                if not seq:
                    continue
                norm = QKeySequence(seq).toString().lower()
                if norm in seen:
                    dup.append(f"{scope}「{labels.get(action, action)}」与 "
                               f"{seen[norm]} 都是 {seq}")
                seen[norm] = f"{scope}「{labels.get(action, action)}」"
        if dup:
            QMessageBox.warning(self, "快捷键重复",
                                "以下组合重复了，请先改掉：\n\n" + "\n".join(dup))
            return False

        # 落盘前按真正注册时用的解析器校验：写不进去的组合以前会提示
        # "已应用"，实际 RegisterHotKey 静默失败，用户以为绑上了。
        bad = [f"{HOTKEY_LABELS.get(a, a)}：{s}" for a, s in new_global.items()
               if s and not parse_sequence(s)]
        bad += [f"{WINDOW_HOTKEY_LABELS.get(a, a)}：{s}"
                for a, s in new_window.items()
                if s and (QKeySequence(s).isEmpty() or QKeySequence(s).count() != 1)]
        if bad:
            QMessageBox.warning(self, "快捷键无法识别",
                                "以下组合无法识别，请重新录入：\n\n" + "\n".join(bad))
            return False

        changed = (any(settings.hotkeys.get(k) != v for k, v in new_global.items())
                   or any(settings.window_hotkeys.get(k) != v
                          for k, v in new_window.items()))
        if changed:
            settings.hotkeys.update(new_global)
            settings.window_hotkeys.update(new_window)
            settings.save()
            self.hotkeysChanged.emit()
            self._refresh_command_list(self.cmd_filter.text())  # 徽标跟着新键位变
        if not closing:
            self.hk_note.setText("已应用。被其他软件占用的键，会在主窗口里提示。")
        return True

    # ------------------------------------------------------------ 翻译与朗读
    def _page_translate(self) -> QWidget:
        w = self._page()
        v = w.layout()
        from .translate import ENGINES, LANGS

        v.addWidget(_group("翻译"))
        r = Row("引擎", "没填密钥时用免费引擎；填了密钥会优先走官方接口。")
        self.cmb_engine = QComboBox()
        for e in ENGINES:
            self.cmb_engine.addItem(e.name, e.name)
        cur = settings.translate.get("engine", "")
        idx = self.cmb_engine.findData(cur)
        if idx < 0:
            idx = 0
        self.cmb_engine.setCurrentIndex(idx)
        self.cmb_engine.currentIndexChanged.connect(self._set_engine)
        r.add(self.cmb_engine)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("源语言 / 目标语言", "源语言选“自动”时由引擎判断。")
        self.cmb_src = QComboBox()
        self.cmb_tgt = QComboBox()
        for code, name in LANGS:
            self.cmb_src.addItem(name, code)
            self.cmb_tgt.addItem(name, code)
        self._select(self.cmb_src, settings.translate.get("source", "auto"))
        self._select(self.cmb_tgt, settings.translate.get("target", "zh-CN"))
        self.cmb_src.currentIndexChanged.connect(self._set_src)
        self.cmb_tgt.currentIndexChanged.connect(self._set_tgt)
        r.add(self.cmb_src)
        arrow = QLabel("→")
        r.add(arrow)
        r.add(self.cmb_tgt)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("OCR 语言", "只影响文字识别，不影响翻译方向。")
        self.cmb_ocr = QComboBox()
        for code, name in (("ch", "中英混排"), ("en", "英文"), ("ja", "日文"), ("ko", "韩文")):
            self.cmb_ocr.addItem(name, code)
        self._select(self.cmb_ocr, settings.ocr.get("lang", "ch"))
        self.cmb_ocr.currentIndexChanged.connect(self._set_ocr)
        r.add(self.cmb_ocr)
        v.addWidget(r)
        v.addWidget(_sep())

        v.addWidget(_group("朗读与词典"))
        r = Row("语音引擎",
                "「真人音色」用神经网络语音（晓晓 / 云希这类），需要联网，"
                "首次合成约 1 秒，之后本机缓存秒开；断网会自动回落系统语音。")
        self.cmb_voice = QComboBox()
        for code, name in (("auto", "自动（推荐）"), ("neural", "真人音色（在线）"),
                           ("sapi", "系统语音（离线）")):
            self.cmb_voice.addItem(name, code)
        self._select(self.cmb_voice, settings.speak_engine)
        self.cmb_voice.currentIndexChanged.connect(self._set_voice)
        r.add(self.cmb_voice)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("朗读语速", "0 是正常速度；负值更慢，适合听外语。")
        self.sp_rate = QSpinBox()
        self.sp_rate.setRange(-10, 10)
        self.sp_rate.setValue(int(settings.speak_rate))
        self.sp_rate.valueChanged.connect(self._set_rate)
        r.add(self.sp_rate)
        b = QPushButton("试听")
        b.clicked.connect(self._try_speak)
        r.add(b)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("朗读音量")
        self.sp_vol = QSpinBox()
        self.sp_vol.setRange(0, 100)
        self.sp_vol.setValue(int(settings.speak_volume))
        self.sp_vol.valueChanged.connect(self._set_vol)
        r.add(self.sp_vol)
        v.addWidget(r)
        v.addWidget(_sep())

        r = Row("本地词典",
                "想要完全离线查词，可以把开源词典 ECDICT 的 ecdict.csv 放到 "
                f"{data_dir()}\\ecdict.csv（约 70 万词条）。不放也能查，会自动走在线词典。")
        self.lbl_dict = QLabel("已安装" if dictionary.local_available() else "未安装")
        self.lbl_dict.setObjectName("settingHint")
        r.add(self.lbl_dict)
        v.addWidget(r)
        return w

    def _select(self, box: QComboBox, code: str):
        i = box.findData(code)
        box.setCurrentIndex(max(0, i))

    def _set_engine(self, _i: int):
        settings.translate["engine"] = self.cmb_engine.currentData()
        settings.save()

    def _set_src(self, _i: int):
        settings.translate["source"] = self.cmb_src.currentData()
        settings.save()

    def _set_tgt(self, _i: int):
        settings.translate["target"] = self.cmb_tgt.currentData()
        settings.save()

    def _set_ocr(self, _i: int):
        settings.ocr["lang"] = self.cmb_ocr.currentData()
        settings.save()

    def _set_rate(self, v: int):
        settings.speak_rate = int(v)
        settings.save()

    def _set_voice(self, _i: int):
        settings.speak_engine = self.cmb_voice.currentData()
        settings.save()

    def _set_vol(self, v: int):
        settings.speak_volume = int(v)
        settings.save()

    def _try_speak(self):
        from . import translate as tr
        tr.speak("你好，这是乐图的朗读效果。Hello, this is LeTu speaking.",
                 "zh-CN", settings.speak_rate, settings.speak_volume)

    # ------------------------------------------------------------ 关于
    def _page_about(self) -> QWidget:
        w = self._page()
        v = w.layout()
        title = QLabel("乐图 LeTu", w)
        title.setObjectName("aboutTitle")
        v.addWidget(title)
        v.addSpacing(2)
        for text in (
            f"版本 {APP_VERSION}",
            "看图 · 截图 · 识别 · 翻译　Windows 10 / 11 · 64 位 · 免安装",
            "",
            "完全离线可用：看图（含 PSD / DXF / RAW / HEIC / PDF）、截图与标注、"
            "OCR 文字识别、朗读。",
            "需要联网：在线翻译、在线词典。",
            "",
            "截图保存目录：",
            str(Path(settings.save_dir)),
            "配置与缓存目录：",
            str(data_dir()),
        ):
            lb = QLabel(text)
            lb.setObjectName("settingLabel" if text else "settingHint")
            lb.setWordWrap(True)
            lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            v.addWidget(lb)

        v.addSpacing(6)
        r = Row("打开目录", "找不到截图或配置时，从这里直接跳过去。")
        for text, path in (("截图目录", Path(settings.save_dir)),
                           ("配置目录", Path(data_dir()))):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, p=path: self._open_dir(p))
            r.add(b)
        v.addWidget(r)
        v.addWidget(_sep())
        v.addWidget(Row("隐私", "配置、图库、缓存都在本机；更新检查只拉取 manifest，"
                              "不上传任何本地数据；只有你主动翻译或查词时，"
                              "那一小段文字才会发给对应的在线服务。"))
        v.addWidget(_sep())
        # v2.6：更新入口嵌在"关于"页，保持既有 5 页导航契约不变
        v.addWidget(self._page_update())
        return w

    # ------------------------------------------------------------ 云端更新
    def _updater(self):
        """设置窗的父对象是 MainWindow；脚本里单独构造时返回 None。"""
        return getattr(self.parent(), "_updater", None)

    def _page_update(self) -> QWidget:
        """更新分组：自动检查 / 检查按钮 / 源地址 / 回退 / 日志。"""
        from .config import DEFAULT_UPDATE_URL

        w = QWidget(self)
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        cfg = settings.update if isinstance(getattr(settings, "update", None), dict) else {}

        v.addWidget(_group("更新"))
        r = Row("自动检查更新", "启动后 30 秒后台检查一次，之后每 24 小时一次；"
                               "离线静默失败，不弹窗打断看图。")
        self.cb_auto_update = QCheckBox("开启")
        self.cb_auto_update.setChecked(bool(cfg.get("enabled", True)))
        self.cb_auto_update.clicked.connect(self._set_auto_update)
        r.add(self.cb_auto_update)
        v.addWidget(r)

        r = Row("更新源", "静态 manifest 地址；留空使用内置占位示例。")
        self.ed_update_url = QLineEdit(str(cfg.get("url", "") or DEFAULT_UPDATE_URL))
        self.ed_update_url.setMinimumWidth(320)
        self.ed_update_url.editingFinished.connect(self._set_update_url)
        r.add(self.ed_update_url)
        v.addWidget(r)

        r = Row("检查 / 回退 / 日志", "回退只还原程序文件，不动 settings.json 与 library.db。")
        self.btn_check_update = QPushButton("立即检查")
        self.btn_check_update.clicked.connect(self._check_update_clicked)
        r.add(self.btn_check_update)
        self.btn_rollback_update = QPushButton("回退到上一版本")
        self.btn_rollback_update.clicked.connect(self._rollback_clicked)
        r.add(self.btn_rollback_update)
        self.btn_update_log = QPushButton("打开更新日志")
        self.btn_update_log.clicked.connect(self._open_update_log)
        r.add(self.btn_update_log)
        v.addWidget(r)

        self.update_status = QLabel("", w)
        self.update_status.setObjectName("settingHint")
        self.update_status.setWordWrap(True)
        v.addWidget(self.update_status)
        updater = self._updater()
        if updater is not None:
            updater.status.connect(self._on_update_status_text)
        return w

    def _set_auto_update(self, checked: bool):
        cfg = dict(settings.update)
        cfg["enabled"] = bool(checked)
        settings.update = cfg
        settings.save()

    def _set_update_url(self):
        cfg = dict(settings.update)
        cfg["url"] = self.ed_update_url.text().strip()
        settings.update = cfg
        settings.save()

    def _check_update_clicked(self):
        updater = self._updater()
        if updater is None:
            self.footer_note.setText("更新控制器尚未就绪")
            return
        self.btn_check_update.setEnabled(False)
        self.update_status.setText("正在后台检查…")
        updater.check_now(force=True)

    def _on_update_status_text(self, msg: str):
        self.update_status.setText(msg)
        self.btn_check_update.setEnabled(True)

    def _rollback_clicked(self):
        updater = self._updater()
        if updater is None:
            return
        QMessageBox.information(
            self, "回退到上一版本",
            "将只回退程序文件；settings.json、library.db 与截图不会被改动。\n"
            "回退完成后程序会自动重启。")
        updater.rollback()

    def _open_update_log(self):
        updater = self._updater()
        if updater is not None:
            updater.open_log()
        else:
            from .updater.log import open_dir
            open_dir()

    def _open_dir(self, path: Path):
        path.mkdir(parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.footer_note.setText(f"没能打开目录：{path}")

    # ------------------------------------------------------------ 外部调用
    def refresh_theme_icons(self):
        for b in self.findChildren(QToolButton):
            if b.objectName() == "winBtn":
                b.setIcon(glyph_icon("close", theme.current().text, 16))
