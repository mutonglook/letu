"""乐图 LeTu — 主题（浅色 / 深色两套皮肤；深色为「工业极简」设计语言。

v2.8.0 设计语言：近黑 #1c1c1d 底、冷蓝 #4a9eff 单点强调、3px 硬朗圆角、
层级靠 1px 细线与色阶、图标统一细线笔触。取景框是全软件的记忆元素。

Fluent 的四条硬规则，这里逐条落地：

1. **层次靠色阶，不靠边框**。窗口是 `window`（Mica 感的浅灰 #f3f3f3），
   内容卡片抬一层变白；深色则是 #202020 → #2b2b2b。阴影只是"提示抬起"，
   很淡就够，糊一圈黑反而脏。
2. **圆角只有一档：8px**。窗口面板、卡片、工具条、按钮、输入框、菜单、
   提示框全部 8px（唯一例外是 ≤16px 的勾选框和滚动条滑块，用小一号的 4px，
   否则会被磨成圆形）。不再出现 6px/10px/20px 混用。
3. **交互态用叠加半透明层**，不是换一个新色：hover 叠 3.7% 前景色、
   pressed 叠 2.4%。这样浅色/深色一套逻辑，颜色也不会跳。
4. **强调色只有一处**：主按钮 / 选中项 / 焦点框，其它全是中性灰。

所有颜色集中在 Token 里；界面代码不许再写死 `#xxxxxx`。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from string import Template

from .icons import check_mark_png

# 全局圆角：只此一档（微型控件用 RADIUS_SM）
RADIUS = 3
RADIUS_SM = 2


@dataclass(frozen=True)
class Token:
    mode: str            # light | dark
    window: str          # 窗口底层（Mica 感）
    panel: str           # 卡片 / 输入框（抬一层）
    canvas: str          # 看图区底色
    toolbar: str         # 悬浮工具条底色
    border: str
    border_soft: str
    text: str
    text_dim: str
    text_mute: str
    accent: str
    accent_hover: str
    accent_text: str     # 强调色上的文字
    hover: str
    press: str
    select: str
    danger: str
    shadow: str
    overlay: str         # 浮在图片上的按钮底色
    # ---- 磨玻璃（Acrylic / Mica）材质 ----
    glass: str           # 窗体主面板：半透明薄雾
    glass_strong: str    # 卡片 / 菜单 / 输入框：更实一点，保证文字可读
    glass_bar: str       # 标题栏 / 底部工具条
    glass_border: str    # 玻璃边缘的一圈高光描边
    glass_hi: str        # 顶部斜射高光（渐变起点）
    canvas_alpha: float  # 画布底色透明度（QColor 单独设 alpha）
    # ---- v2.5：三模式浮层共用的一套「浮层壳」色阶 ----
    # 截图工具条 / 录屏条 / 滚动截图条 / 取字提示 / 划词浮层，全部压在任意
    # 图片或壁纸上，所以两套皮肤都用同一组偏实的中性深色，保证 WCAG 对比度。
    float_bg: str
    float_border: str
    float_text: str
    float_dim: str
    float_hover: str
    float_btn: str
    float_btn_text: str
    float_danger: str


# Fluent 浅色：Layer0 #f3f3f3 / Layer1 #ffffff / 描边 5.8% 黑
LIGHT = Token(
    mode="light",
    window="#f3f3f3", panel="#ffffff", canvas="#f4f4f5", toolbar="#ffffff",
    border="rgba(0, 0, 0, 0.09)", border_soft="rgba(0, 0, 0, 0.055)",
    text="#1a1a1a", text_dim="#5d5d5d", text_mute="#8b8b8b",
    accent="#005fb8", accent_hover="#1a6fc4", accent_text="#ffffff",
    hover="rgba(0, 0, 0, 0.037)", press="rgba(0, 0, 0, 0.024)",
    select="rgba(0, 95, 184, 0.10)", danger="#c42b1c",
    shadow="rgba(0, 0, 0, 26)",
    overlay="rgba(255, 255, 255, 0.88)",
    glass="rgba(255, 255, 255, 0.80)",
    glass_strong="rgba(255, 255, 255, 0.92)",
    glass_bar="rgba(249, 250, 252, 0.76)",
    glass_border="rgba(255, 255, 255, 0.66)",
    glass_hi="rgba(255, 255, 255, 0.92)",
    canvas_alpha=0.78,
    float_bg="rgba(38, 39, 42, 0.94)", float_border="rgba(255, 255, 255, 0.16)",
    float_text="#f2f2f2", float_dim="#aab0b8", float_hover="rgba(255, 255, 255, 0.075)",
    float_btn="#d6d9dd", float_btn_text="#1b1d20", float_danger="#ff6b6b",
)

# Fluent 深色：Layer0 #202020 / Layer1 #2b2b2b / 描边 8% 白
DARK = Token(
    mode="dark",
    window="#1c1c1d", panel="#232325", canvas="#161617", toolbar="#232325",
    border="rgba(255, 255, 255, 0.10)", border_soft="rgba(255, 255, 255, 0.065)",
    text="#ececee", text_dim="#9a9a9e", text_mute="#6e6e73",
    accent="#4a9eff", accent_hover="#6fb2ff", accent_text="#0d1a26",
    hover="rgba(255, 255, 255, 0.055)", press="rgba(255, 255, 255, 0.04)",
    select="rgba(74, 158, 255, 0.14)", danger="#ff6b5e",
    shadow="rgba(0, 0, 0, 150)",
    overlay="rgba(35, 35, 37, 0.88)",
    glass="rgba(28, 28, 29, 0.86)",
    glass_strong="rgba(35, 35, 37, 0.96)",
    glass_bar="rgba(30, 30, 31, 0.82)",
    glass_border="rgba(255, 255, 255, 0.12)",
    glass_hi="rgba(255, 255, 255, 0.06)",
    canvas_alpha=0.72,
    float_bg="rgba(38, 39, 42, 0.94)", float_border="rgba(255, 255, 255, 0.16)",
    float_text="#f2f2f2", float_dim="#aab0b8", float_hover="rgba(255, 255, 255, 0.075)",
    float_btn="#d6d9dd", float_btn_text="#1b1d20", float_danger="#ff6b6b",
)

_MODES = {"light": LIGHT, "dark": DARK}
_current: Token = LIGHT
_glass_on: bool = True      # 关掉后所有玻璃 token 回落为实色，一键降级

# 图标统一走中性「高级灰黑」：浅色皮肤是深石墨灰，深色皮肤是银灰，
# 不再直接用纯黑/纯白，也不跟强调色走，换肤时观感才稳定。
ICON_LIGHT = "#3b3f45"
ICON_DARK = "#c8ccd2"


def icon_color(tk: Token | None = None) -> str:
    return ICON_LIGHT if (tk or _current).mode == "light" else ICON_DARK


def resolve(mode: str | None) -> Token:
    return _MODES.get((mode or "").lower(), LIGHT)


def current() -> Token:
    return _current


def mode() -> str:
    return _current.mode


def glass_on() -> bool:
    return _glass_on


def effective(tk: Token | None = None) -> Token:
    """公开入口：拿到「当前设置下真正生效」的色阶（含磨玻璃开关）。"""
    return _effective(tk or _current)


def _effective(tk: Token) -> Token:
    """磨玻璃关闭时把玻璃色阶换回实色，QSS 一行都不用改。"""
    if _glass_on:
        return tk
    return replace(tk, glass=tk.window, glass_strong=tk.panel,
                   glass_bar=tk.panel, glass_hi=tk.panel,
                   glass_border=tk.border, canvas_alpha=1.0)


# 用 $name 占位（QSS 里的 { } 太多，不能拿 str.format 干这事）
_QSS = Template("""
QWidget {
    color: $text;
    font-family: "Segoe UI Variable Text", "Microsoft YaHei UI", "Microsoft YaHei",
                 "Segoe UI", sans-serif;
    font-size: 10pt;
}
/* 顶层窗口只留四角透明给圆角用，真正的底色在 #panel 上 */
QMainWindow, QDialog { background: transparent; }
/* v2.5.1 窗口外壳：实色 + 一条 1px 实色细边框，圆角 8px。
   旧版是「白色斜射高光渐变 + rgba(255,255,255,0.66) 高光描边 + DWM 白色
   亚克力薄雾」，叠在壁纸上就是窗口外面一圈发白的光晕，拖动还要每帧做
   整窗 alpha 合成。现在边框清晰、不发光，磨玻璃开关只管内部控件色阶。 */
#panel {
    background: $panel;
    border: 1px solid $frame_border; border-radius: 3px;
}
#panel[flat="true"] { border-radius: 0px; border: none; }
QLabel { background: transparent; }

/* 滚动区：不设这一条，深色皮肤下设置页会露出一整块系统白色底 */
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QAbstractScrollArea::corner { background: transparent; }

/* ---------- 自绘标题栏 ---------- */
#titleBar { background: transparent; border-bottom: 1px solid $glass_border; }
#titleBarPlain { background: transparent; }
#footerBar { background: transparent; border-top: 1px solid $glass_border; }
#titleText { color: $text; font-size: 9.5pt; }
#titleDim  { color: $text_mute; font-size: 9pt; }
#winBtn {
    background: transparent; border: none; border-radius: 3px;
    color: $text; padding: 0px;
}
#winBtn:hover { background: $hover; }
#winBtn:pressed { background: $press; }
#winBtn[role="close"]:hover { background: $danger; color: #ffffff; }

/* ---------- 看图窗口：标题栏 / 画布 / 底部工具条 ---------- */
#viewBar { background: $glass_bar; border-top: 1px solid $glass_border; }
#titleMeta { color: $text_mute; font-size: 8.5pt; }
#titleMeta[strong="true"] { color: $text_dim; }
/* v2.5 标题栏元信息分主次两层：张数/页码是「我在哪」，尺寸/体积是补充 */
#titleCount { color: $text_dim; font-size: 9pt; font-weight: 600; }
/* v2.5.2：底部可发现性提示条已整体移除，相关选择器一并删掉，
   避免留下永远命中不到的死规则。 */
/* 快捷键徽标：菜单 / 命令面板 / 设置页共用 */
#kbd {
    color: $text_dim; background: $glass_strong;
    border: 0.5px solid $glass_border; border-radius: 4px;
    padding: 1px 6px; font-size: 8.5pt; font-family: Consolas, monospace;
}
#pillBtn[role="accent"] { background: $select; }
#pillBtn[role="accent"]:hover { background: $hover; }
#pillBtn[role="accent"]:pressed { background: $press; }
#zoomBtn {
    background: transparent; border: none; border-radius: 3px;
    color: $text_dim; font-size: 9pt; padding: 3px 8px;
}
#zoomBtn:hover { background: $hover; color: $text; }
#zoomBtn:pressed { background: $press; }

/* 图片左右两侧的翻页钮：浮在画布上，所以用带透明度的底 */
#navBtn {
    background: $glass_strong; border: 1px solid $glass_border; border-radius: 3px;
    padding: 0px;
}
#navBtn:hover { background: $overlay; border-color: $glass_border; }
#navBtn:pressed { background: $press; }
#navBtn:disabled { background: transparent; border-color: transparent; }

/* ---------- 悬浮胶囊工具条（看图主界面底部） ---------- */
#pill {
    background: transparent; border: none; border-radius: 3px;
}
#pillBtn {
    background: transparent; border: none; border-radius: 3px;
    color: $text; padding: 5px;
}
#pillBtn:hover { background: $hover; }
#pillBtn:pressed { background: $press; }
#pillBtn:checked { background: $select; }
#pillBtn:disabled { color: $text_mute; }
#pillText {
    background: transparent; border: none; border-radius: 3px;
    color: $text; padding: 5px 10px; font-size: 9.5pt;
}
#pillText:hover { background: $hover; }
#pillText:pressed { background: $press; }
#pillText:checked { background: $select; }
#pillText:disabled { color: $text_mute; }
#pillInfo { color: $text_dim; font-size: 9pt; padding: 0px 6px; }
#pillSep { background: $border_soft; max-width: 1px; border: none; }
/* 提示条：看图窗里的轻提示（复制成功 / 取字结果…） */
#toast {
    background: $glass_strong; color: $text; border: 1px solid $glass_border;
    border-radius: 3px; padding: 7px 12px; font-size: 9.5pt;
}

/* ---------- 侧栏（文件列表 / 缩略图） ---------- */
#side { background: $glass_bar; border-right: 1px solid $glass_border; }
#sideTitle { color: $text_mute; font-size: 8.5pt; padding: 8px 12px 4px 12px; }
#sideList { background: transparent; border: none; outline: none; }
#sideList::item { padding: 7px 10px; border-radius: 3px; color: $text; }
#sideList::item:hover { background: $hover; }
#sideList::item:selected { background: $select; color: $text; }

/* ---------- 空状态（工业极简：取景框记忆元素） ---------- */
#emptyStage { background: transparent; }
#emptyLogo { background: transparent; border-radius: 3px; }
/* 取景框：1px 细线方框，冷蓝直角由 FinderFrame 自绘 */
#finder {
    background: transparent; border: 1px solid $border;
    border-radius: 6px;
}
#emptyTitle { color: $text; font-size: 14.5pt; font-weight: 600; letter-spacing: 0.5px; }
#emptySub { color: $text_dim; font-size: 9pt; }
QPushButton#secondary { background: transparent; border: 1px solid $border;
    color: $text; padding: 5px 18px; }
QPushButton#secondary:hover { background: $hover; border-color: $text_mute; }
#emptySearch { color: $text_dim; background: transparent; border: none; }
#emptySearch:hover { color: $accent; }

/* ---------- v2.6 更新提示卡（右下角非模态） ---------- */
#updateCard { background: $glass_strong; border: 1px solid $glass_border;
    border-radius: 6px; }
#updateTitle { color: $text; font-size: 10.5pt; font-weight: 600; }
#updateDetail { color: $text_dim; font-size: 9pt; }
#updateChangelog { color: $text_mute; font-size: 8.5pt; }
#updateProgress { border: none; background: $glass_strong; }
/* v2.5.2：空状态里的说明 / 快捷键引导文案已移除，#emptyHint 不再使用 */

/* ---------- 普通控件（Fluent：32px 高、4px 圆角、叠加态） ---------- */
QPushButton {
    background: $glass_strong; color: $text; border: 1px solid $glass_border;
    border-radius: 3px; padding: 5px 14px; min-height: 20px;
}
QPushButton:hover { background: $hover; }
QPushButton:pressed { background: $press; color: $text_dim; }
QPushButton:disabled { color: $text_mute; background: transparent; border-color: $border_soft; }
QPushButton#primary {
    background: $accent; border: none; color: $accent_text; font-weight: 600;
}
QPushButton#primary:hover { background: $accent_hover; }
QPushButton#primary:disabled { background: $border_soft; color: $text_mute; }
QPushButton#ghost { background: transparent; border: 1px solid $border; }
QPushButton#ghost:hover { background: $hover; }
QPushButton#link {
    background: transparent; border: none; color: $accent;
    padding: 2px 4px; text-align: left;
}
QPushButton#link:hover { text-decoration: underline; }

QLineEdit, QTextEdit, QTextBrowser, QPlainTextEdit, QComboBox, QSpinBox {
    background: $glass_strong; border: 1px solid $glass_border; border-radius: 3px;
    padding: 5px 8px; selection-background-color: $accent;
    selection-color: $accent_text;
}
QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover, QComboBox:hover,
QSpinBox:hover { background: $panel; }
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus,
QSpinBox:focus { border: 1px solid $accent; }
QLineEdit[readOnly="true"] { color: $text_dim; font-family: Consolas, monospace; }
QComboBox::drop-down { border: none; width: 20px; }
QComboBox QAbstractItemView {
    background: $glass_strong; border: 1px solid $glass_border; border-radius: 3px;
    outline: none; padding: 3px;
    selection-background-color: $select; selection-color: $text;
}

QListWidget, QTreeWidget, QTableWidget {
    background: $glass_strong; border: 1px solid $glass_border; border-radius: 3px;
    outline: none; alternate-background-color: $window;
}
QListWidget::item { border-radius: 3px; }
QListWidget::item:hover { background: $hover; }
QListWidget::item:selected { background: $select; color: $text; }
QHeaderView::section {
    background: $window; color: $text_dim; border: none;
    padding: 6px; border-bottom: 1px solid $border_soft;
}
QTabWidget::pane { border: 1px solid $border_soft; border-radius: 3px; top: -1px; }
QTabBar::tab {
    background: transparent; color: $text_dim; padding: 7px 14px; margin-right: 2px;
    border-radius: 3px;
}
QTabBar::tab:hover { background: $hover; }
QTabBar::tab:selected { background: $select; color: $text; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 0px; }
QScrollBar::handle:vertical {
    background: rgba(128, 128, 128, 0.42); border-radius: 3px; min-height: 30px;
    margin: 2px 3px;
}
QScrollBar::handle:vertical:hover { background: rgba(128, 128, 128, 0.72); }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0px; }
QScrollBar::handle:horizontal {
    background: rgba(128, 128, 128, 0.42); border-radius: 3px; min-width: 30px;
    margin: 3px 2px;
}
QScrollBar::handle:horizontal:hover { background: rgba(128, 128, 128, 0.72); }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QCheckBox::indicator {
    width: 16px; height: 16px; border: 1px solid $text_mute;
    border-radius: 4px; background: $panel;
}
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked {
    background: $accent; border-color: $accent; image: url($CHECK);
}
QRadioButton::indicator {
    width: 15px; height: 15px; border: 1px solid $text_mute;
    border-radius: 3px; background: $panel;
}
QRadioButton::indicator:hover { border-color: $accent; }
QRadioButton::indicator:checked {
    border: 4px solid $accent; background: $panel;
}

QGroupBox {
    border: 1px solid $border_soft; border-radius: 3px;
    margin-top: 16px; padding: 14px 12px 12px 12px;
}
QGroupBox::title {
    subcontrol-origin: margin; subcontrol-position: top left;
    left: 12px; padding: 0 4px; color: $text_dim;
}

QSlider::groove:horizontal { height: 4px; background: $border_soft; border-radius: 2px; }
QSlider::sub-page:horizontal { background: $accent; border-radius: 2px; }
QSlider::handle:horizontal {
    background: $panel; border: 1px solid $border; width: 18px;
    margin: -8px 0; border-radius: 9px;
}
QSlider::handle:horizontal:hover { border-color: $accent; }

QToolTip {
    background: $glass_strong; color: $text; border: 1px solid $glass_border;
    border-radius: 3px; padding: 5px 8px;
}
QMenu {
    background: $glass_strong; border: 1px solid $glass_border; border-radius: 6px;
    padding: 4px;
}
QMenu::item { padding: 6px 26px 6px 12px; border-radius: 3px; }
QMenu::item:selected { background: $hover; }
QMenu::item:disabled { color: $text_mute; }
QMenu::separator { height: 1px; background: $border_soft; margin: 5px 8px; }

QStatusBar { background: $window; color: $text_mute; border-top: 1px solid $border_soft; }
QStatusBar::item { border: none; }

/* ---------- 文字化设置页（工业极简：档案编号分组 + 冷蓝竖条导航） ---------- */
#navList { background: transparent; border: none; outline: none; }
#navList::item {
    padding: 8px 12px; border-radius: 3px; color: $text_dim;
    border-left: 2px solid transparent;
}
#navList::item:hover { background: $hover; color: $text; }
#navList::item:selected {
    background: $hover; color: $text; font-weight: 600;
    border-left: 2px solid $accent;
}
/* 左栏搜索框 */
#settingsSearch {
    background: $panel; border: 1px solid $border; border-radius: 3px;
    padding: 5px 10px; font-size: 9.5pt; color: $text;
}
#settingsSearch:focus { border-color: $accent; }
/* 页标题 + 一句话描述 */
#pageHeading { color: $text; font-size: 13pt; font-weight: 600; letter-spacing: 0.5px; }
#pageDesc { color: $text_mute; font-size: 8.5pt; padding-bottom: 4px; }
/* 分组标签：等宽大写字距 —— 档案编号语言 */
#settingGroup {
    color: $text_mute; font-size: 8pt; letter-spacing: 2.5px;
    font-family: Consolas, "Microsoft YaHei UI", monospace;
    padding: 18px 2px 6px 2px;
}
#aboutTitle { color: $text; font-size: 20pt; font-weight: 600; padding: 8px 2px 0px 2px; }
#settingLabel { color: $text; font-size: 9.5pt; }
#settingHint { color: $text_mute; font-size: 8.5pt; }
#settingSep { background: $border_soft; max-height: 1px; border: none; }
#card { background: $glass_strong; border: 1px solid $glass_border; border-radius: 3px; }
#panelTitle { color: $text; font-weight: 600; }
#mono { color: $text_dim; font-family: Consolas, monospace; }

/* ---------- 截图标注工具条（白色浮层：任意壁纸可读，参考图4） ---------- */
/* 截图工具条独立成白色壳；录屏 / 滚动截图 / 取字提示仍走深色 float 系 */
#shotBar {
    background: #ffffff; border: 1px solid rgba(0, 0, 0, 0.10);
    border-radius: 6px;
}
#floatBar {
    background: $float_bg; border: 1px solid $float_border;
    border-radius: 6px;
}
#floatLabel {
    color: $float_text; font-size: 9pt; background: transparent;
    font-family: Consolas, "Microsoft YaHei UI", monospace;
}
#floatDim { color: $float_dim; font-size: 8.5pt; background: transparent; }
#floatDot { color: $float_danger; font-size: 14pt; background: transparent; }
#floatToast {
    background: $float_bg; color: $float_text;
    border: 1px solid $float_border; border-radius: 3px;
    padding: 6px 12px; font-size: 9pt;
}
#shotBtn {
    background: transparent; border: none; border-radius: 3px;
    color: #5b6167; padding: 0px; font-size: 9pt;
}
#shotBtn:hover { background: #eef0f2; color: #24272a; }
#shotBtn:pressed { background: #eef0f2; }
#shotBtn:checked { background: #e3f0fc; color: #0a84e0; }
#shotBtn:disabled { color: #b4b8bc; }
#shotHint { color: #5b6167; font-size: 8.5pt; padding: 0 1px; }
#shotSep { background: #e2e4e7; max-width: 1px; border: none; }
#shotOk {
    background: #1a9c46; border: none; border-radius: 3px;
    color: #ffffff; padding: 5px 14px; font-weight: 600; font-size: 9pt;
}
#shotOk:hover { background: #22b354; }
#shotOk:pressed { background: #158238; }
#shotCancel {
    background: transparent; border: none; border-radius: 3px;
    color: #5b6167; padding: 5px 10px; font-size: 9pt;
}
#shotCancel:hover { background: #eef0f2; color: #24272a; }

/* 颜色 / 线宽的折叠面板 */
#shotPanel {
    background: #ffffff; border: 1px solid rgba(0, 0, 0, 0.10); border-radius: 6px;
}
#shotPanelTitle { color: #5b6167; font-size: 8.5pt; padding: 0px 2px 4px 2px; }
#shotSwatch { background: transparent; border: none; border-radius: 3px; padding: 2px; }
#shotSwatch:hover { background: rgba(0, 0, 0, 0.07); }
#shotSwatch:checked { background: #eef0f2; }
#shotSeg {
    background: transparent; border: 1px solid rgba(0, 0, 0, 0.18);
    border-radius: 3px; color: #24272a; padding: 4px 8px; font-size: 9pt;
}
#shotSeg:hover { background: rgba(0, 0, 0, 0.05); border-color: rgba(0, 0, 0, 0.30); color: #24272a; }
#shotSeg:checked {
    background: #e3f0fc; border-color: #0a84e0;
    color: #0a84e0;
}

/* ---------- 取字浮层 ---------- */
#pickHint {
    background: $float_bg; color: $float_text; border-radius: 3px;
    border: 1px solid $float_border;
    padding: 7px 12px; font-size: 9.5pt;
}

/* ---------- 图片编辑器：标记工具条 ---------- */
#editToolBar {
    background: $glass_bar; border: 1px solid $glass_border; border-radius: 3px;
}
#editTool {
    background: transparent; border: none; border-radius: 3px;
    color: $text; padding: 0px;
}
#editTool:hover { background: $hover; }
#editTool:pressed { background: $press; }
#editTool:checked { background: $select; }
#editTool:disabled { color: $text_mute; }
#editSwatch {
    background: transparent; border: 2px solid transparent; border-radius: 3px;
    padding: 0px;
}
#editSwatch:hover { background: $hover; }
#editSwatch:checked { border-color: $accent; }
#editHint { color: $text_mute; font-size: 8.5pt; padding: 0px 4px; }
#editSep { background: $glass_border; max-width: 1px; border: none; }

/* ---------- 划词浮窗 ---------- */
#popup { background: $glass_strong; border: 1px solid $glass_border; border-radius: 3px; }
#popupText { color: $text; font-size: 9.5pt; }
#popupBtn {
    background: transparent; border: none; border-radius: 3px;
    color: $accent; padding: 4px 9px; font-size: 9pt;
}
#popupBtn:hover { background: $hover; }

/* ---------- v2.5 Ctrl+K 命令面板 ---------- */
#cmdPanel {
    background: $glass_strong; border: 1px solid $glass_border;
    border-radius: 6px;
}
#cmdSearch { background: transparent; border-bottom: 1px solid $border_soft; }
#cmdInput {
    background: transparent; border: none; border-radius: 3px;
    font-size: 12pt; padding: 4px 2px; selection-background-color: $accent;
}
#cmdInput:hover, #cmdInput:focus { background: transparent; border: none; }
#cmdList { background: transparent; border: none; outline: none; }
#cmdList::item { border-radius: 3px; margin: 1px 6px; }
#cmdList::item:selected { background: $select; }
#cmdList::item:hover { background: $hover; }
#cmdRow { background: transparent; border: none; }
#cmdTitle { color: $text; font-size: 9.5pt; }
#cmdDesc { color: $text_mute; font-size: 8.5pt; }
#cmdGroupHead {
    color: $text_mute; font-size: 8.5pt; padding: 6px 12px 2px 12px;
    background: transparent;
}
#cmdFoot { background: $window; border-top: 1px solid $border_soft; }
""")


def qss(tk: Token | None = None) -> str:
    tk = _effective(tk or _current)
    check = check_mark_png(tk.accent) or ""
    # 窗口外壳边框恒为实色：浅色用略深的中性灰，深色用略亮的石墨灰。
    # 不跟随磨玻璃开关——白色高光描边正是用户要去掉的「光晕」。
    frame_border = "#c9ced5" if tk.mode == "light" else "#484a4e"
    return _QSS.safe_substitute(
        **{k: v for k, v in tk.__dict__.items()}, CHECK=check,
        frame_border=frame_border
    ).replace("image: url();", "")


def resolve_system_mode() -> str:
    """返回当前 Windows 系统主题（light / dark），读不到时回落 light。"""
    from .ui_shell.theme_mode import ThemeModeResolver
    return ThemeModeResolver.system_mode()


def panel_qss(tk: Token | None = None, policy=None) -> str:
    """玻璃态窗口面板的局部 QSS。

    全局 QSS 保持实色 #panel（稳定基线）；玻璃材质只在 GlassPolicy 打开时
    作为窗口级局部样式注入。顶部高光用 $glass_hi、亮边用 $glass_border，
    颜色仍只来自 Token 单一来源，调用方不写任何 #xxxxxx 字面量。
    """
    tk = _effective(tk or _current)
    if policy is None or not getattr(policy, "top_highlight", False):
        return ""
    panel = tk.glass
    highlight = tk.glass_hi
    border = tk.glass_border
    return f"""
#panel {{
    background: {panel};
    background-image: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {highlight}, stop:1 transparent);
    border: 1px solid {border};
}}
#panel[flat="true"] {{ border-radius: 0px; border: none; }}
"""


def apply(app, mode_name: str, glass: bool | None = None) -> Token:
    """切换皮肤：重建全局 QSS。控件不需要重建，颜色会跟着变。

    glass=None 时读配置；显式传值用于自测或临时预览。
    """
    global _current, _glass_on
    if glass is None:
        from .config import settings
        glass = bool(getattr(settings, "glass", True))
    _glass_on = bool(glass)
    _current = resolve(mode_name)
    app.setStyleSheet(qss(_current))
    return _current


def stylesheet() -> str:
    """兼容旧调用：返回当前皮肤的 QSS。"""
    return qss(_current)
