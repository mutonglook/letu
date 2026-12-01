"""乐图 LeTu — 看图主窗口（v2.5.0 / Design System 3.0 信息架构重构）。

布局（渐进披露：常驻 5 个动作，其余按任务分组收进「更多」）：

    ┌────────────────────────────────────────────────────┐
    │ ▣ 产品图_最终版.png   3 / 12 · 1920×1080 · 2.4 MB  100% ─ □ ✕ │
    ├────────────────────────────────────────────────────┤
    │  ‹                  图 片 画 布                 ›  │
    ├────────────────────────────────────────────────────┤
    │  ▣  ▣  ⟳  ✎  │  识别  取字  复制  │  ⋯  ⚙      │  ← 6 + 2
    └────────────────────────────────────────────────────┘

v2.5.2：底部可发现性提示条已删除（截图按钮直接进区域截图）；首次打开
大图改后台解码并显示轻量「解码中」状态，用代号丢弃快速翻页的过期结果。

四条硬规矩（都是踩过坑换来的）：

1. **工具条独占一条底栏**，不再浮在图片上。图片永远按"画布区"适应，
   不会被任何按钮压住；窗口怎么缩、图怎么缩放都不会。
2. **上一张 / 下一张挪到画布左右两侧**，跟着画布垂直居中，不再占底栏位置。
3. **低频的缩放不占按钮位**：滚轮 / Ctrl+± / 双击 / 标题栏上的百分比都能改，
   百分比本身就是个可点的按钮（点开是常用倍率菜单）。
4. **窗口不再跟着缩放一起变**（v2.4 取消）。改为打开图片时一次性自适应窗口，
   以及拖动边框改窗口大小时图片自动重新适应——窗口和缩放互不干扰。

v2.5 的变化：底栏 13 个平铺图标 → 5 个高频动作 + 「更多 / 设置」两个入口；
「更多」按 commands.GROUPS 分组，每条显示快捷键；标题栏元信息分主次两层。
所有被收起的按钮对象仍保留（隐藏不布局），供旧代码与自动化引用，功能一个没删。
v2.5.2 在常驻区补回「区域截图」一键按钮，直接走 capture_region。
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImageReader, QKeySequence, QShortcut
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu,
                               QPushButton, QSizePolicy, QStackedLayout, QToolButton,
                               QVBoxLayout, QWidget)

from . import commands as cmd_reg, formats, theme
from .aio import run_async
from .config import (APP_NAME, DEFAULT_WINDOW_HOTKEYS, settings)
from .frameless import (FramelessWindow, make_draggable, mark_as_button,
                        set_topmost)
from .icons import app_icon, glyph_icon
from .ui_shell.contracts import FOOTER_H
from .viewer import ImageView

MAX_FOLDER_FILES = 4000
BAR_H = FOOTER_H    # 底部工具条高度（单一来源：ui_shell.contracts）
ARROW = 38          # 左右翻页钮边长
# 首次打开超过这个体积 / 像素数的文件走后台解码；小图仍同步打开，
# 既不拖慢常见的缩略图翻页，也保住现有测试对 open_path 返回值的即时契约。
ASYNC_LOAD_BYTES = 1024 * 1024
ASYNC_LOAD_PIXELS = 6_000_000
# PDF / DWG / EPS 会起外部转换器（subprocess），放线程里有线程安全风险；
# 这里只让纯内存解码的位图 / HEIC / RAW / PSD 走后台。
_ASYNC_SAFE_EXTS = set(formats.RASTER_EXTS) | {
    ".heic", ".heif", ".hif", ".psd", ".psb",
    ".cr2", ".cr3", ".nef", ".arw", ".dng", ".raf", ".rw2", ".orf", ".pef",
    ".srw", ".raw", ".3fr", ".erf", ".kdc", ".mrw", ".nrw", ".sr2", ".x3f",
}


# ---------------------------------------------------------------------------
# v2.5.1：解码结果缓存 + 相邻图后台预取
#
# 旧版按一次 ← / → 就在 GUI 线程同步跑一遍 formats.load（PIL 解码 → EXIF
# 校正 → 逐帧 scaled 到 4096px），一张 4000px 大图能让界面假死几百毫秒，
# 连按方向键更是一路卡。open_path 的同步返回值被「坏图自动跳过」和现有
# 自动化测试依赖，不能整条改成异步，所以用「缓存命中 + 后台预取前后各一张」
# 把最常见的连续翻页变成一次字典查找，API 语义完全不变。
# ---------------------------------------------------------------------------
_DECODE_CACHE: "OrderedDict[tuple, object]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_PENDING: set[tuple] = set()
_CACHE_MAX_ITEMS = 4
_CACHE_MAX_BYTES = 256 * 1024 * 1024


def _cache_key(path: Path) -> tuple:
    """路径 + mtime + 大小：文件被编辑器覆盖后旧缓存自动失效。"""
    try:
        st = path.stat()
        return (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(path), 0, 0)


def _res_bytes(res) -> int:
    try:
        return sum(int(p.sizeInBytes()) for p in res.pages)
    except Exception:
        return 0


def _cache_get(key: tuple):
    with _CACHE_LOCK:
        res = _DECODE_CACHE.get(key)
        if res is not None:
            _DECODE_CACHE.move_to_end(key)
        return res


def _cache_put(key: tuple, res) -> None:
    if res is None:
        return
    with _CACHE_LOCK:
        _CACHE_PENDING.discard(key)
        _DECODE_CACHE.pop(key, None)
        _DECODE_CACHE[key] = res
        total = sum(_res_bytes(v) for v in _DECODE_CACHE.values())
        while (len(_DECODE_CACHE) > _CACHE_MAX_ITEMS
               or total > _CACHE_MAX_BYTES) and len(_DECODE_CACHE) > 1:
            _, old = _DECODE_CACHE.popitem(last=False)
            total -= _res_bytes(old)


def _prefetch_failed(key: tuple) -> None:
    with _CACHE_LOCK:
        _CACHE_PENDING.discard(key)


def _prefetch(paths: list[Path]) -> None:
    """只后台预解码普通位图。

    PDF / DWG / AI 会起外部转换器（subprocess），丢进线程池既不省事也有
    线程安全风险，继续走原来的同步路径即可。QImage 是值类型，可以在工作
    线程构造后传回 GUI 线程；回调只碰字典，不碰任何控件。
    """
    for p in paths:
        try:
            if p.suffix.lower() not in formats.RASTER_EXTS:
                continue
            key = _cache_key(p)
        except Exception:
            continue
        with _CACHE_LOCK:
            if key in _DECODE_CACHE or key in _CACHE_PENDING:
                continue
            _CACHE_PENDING.add(key)
        run_async(lambda q=p: formats.load(q),
                  on_done=lambda res, k=key: _cache_put(k, res),
                  on_error=lambda _msg, k=key: _prefetch_failed(k))


def _should_async(path: Path) -> bool:
    """只把"大图"丢后台：读文件头比整张解码便宜得多。

    小图 / PDF / 文档继续同步，既保住 open_path 的即时返回值契约，也避免
    为几百 KB 的缩略图多起一次线程。
    """
    if path.suffix.lower() not in _ASYNC_SAFE_EXTS:
        return False
    try:
        if path.stat().st_size >= ASYNC_LOAD_BYTES:
            return True
        reader = QImageReader(str(path))
        size = reader.size()
        return size.width() * size.height() >= ASYNC_LOAD_PIXELS
    except Exception:
        return False


def _elide(text: str, width: int, widget: QWidget) -> str:
    return widget.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, width)


def _fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    kb = n / 1024
    if kb < 1024:
        return f"{kb:.0f} KB"
    return f"{kb / 1024:.2f} MB"


# v2.6.0：v3.0 呈现层子包接管标题栏 / 空状态；这里只做装配与转发，
# 属性名、信号名与公开方法签名全部保持不变（ADR-037 冻结契约）。
from .ui_shell.empty_state import EmptyStateView as _EmptyState  # noqa: E402
from .ui_shell.title_strip import TitleStripView as _TitleBar  # noqa: E402


class ViewerWindow(FramelessWindow):
    """看图主窗口。所有需要"应用级"能力的动作都用信号抛给上层控制器。"""

    request_open = Signal()
    request_settings = Signal()
    request_edit = Signal()
    request_ocr = Signal()
    request_translate = Signal()
    request_info = Signal()
    request_frames = Signal()
    request_compare = Signal()
    request_copy = Signal()
    request_slideshow = Signal()
    request_capture = Signal()
    request_pick_text = Signal()        # 光标框选图片文字 → 复制
    request_pick_translate = Signal()   # 复制后翻译（剪贴板 / 刚取到的字）
    request_print = Signal()            # 打印当前图片
    request_wallpaper = Signal(str)     # 设为桌面壁纸（携带填充样式）
    # v2.5：所有「更多」菜单项与提示条只发命令 id，由 MainWindow.dispatch 统一执行，
    # 界面层不再重复维护一份功能清单。
    request_command = Signal(str)
    request_palette = Signal()          # Ctrl+K 命令面板

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(1180, 800)
        self.setMinimumSize(680, 480)
        self.setAcceptDrops(True)

        self.folder: Path | None = None
        self.files: list[Path] = []
        self.index = -1
        self._fit_lock = False
        self._suppress_fit = False   # 窗口状态切换（全屏/最大化）期间别抢缩放

        central = QWidget(self.panel)
        central.setObjectName("central")
        self.body_layout.addWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.titlebar = _TitleBar(self)
        root.addWidget(self.titlebar)
        # 兼容旧调用方：缩放比例现在住在标题栏里
        self.zoom_label = self.titlebar.zoom_label

        stage = QWidget(central)
        stage.setObjectName("stage")
        root.addWidget(stage, 1)
        self._stage = stage
        stage_layout = QVBoxLayout(stage)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.setSpacing(0)

        # 画布：图片只在这块区域里适应 / 平移，工具条在它下面独占一条，
        # 所以"功能栏遮挡图片"这个问题从布局上就不存在了。
        self._canvas_host = QWidget(stage)
        stage_layout.addWidget(self._canvas_host, 1)

        self.stack = QStackedLayout(self._canvas_host)
        self.stack.setContentsMargins(0, 0, 0, 0)
        self.stack.setStackingMode(QStackedLayout.StackingMode.StackOne)

        self.view = ImageView(self._canvas_host)
        self.view.scaleChanged.connect(self._on_scale)
        self.view.pageChanged.connect(self._on_page)
        self.view.doubleClicked.connect(self._on_double_click)

        self.empty = _EmptyState(self._canvas_host)
        self.empty.openRequested.connect(self.request_open.emit)
        self.empty.commandRequested.connect(self.request_palette.emit)
        self.empty.captureRequested.connect(lambda: self.dispatch_command("capture_region"))
        # Ctrl+V 键帽承诺"粘贴剪贴板图片"，接到粘贴命令而非此前误接的截图。
        self.empty.pasteRequested.connect(lambda: self.dispatch_command("paste_image"))

        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.view)
        self.stack.setCurrentWidget(self.empty)

        # 底部工具条
        self.bar = QWidget(stage)
        self.bar.setObjectName("viewBar")
        from .ui_shell.footer_bar import FooterBar
        FooterBar.decorate(self.bar)
        bar_lay = QHBoxLayout(self.bar)
        bar_lay.setContentsMargins(12, 0, 12, 0)
        bar_lay.setSpacing(0)
        self.pill = self._build_pill(self.bar)
        bar_lay.addStretch(1)
        bar_lay.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        bar_lay.addStretch(1)
        stage_layout.addWidget(self.bar)

        # v2.5.2：提示条已移除，底栏下面不再多占一条 30px 的高度

        # 左右翻页钮：挂在 stage 上，位置在 _relayout 里跟着画布算
        self.btn_prev = self._nav_button("prev", "上一张（←）", self.prev)
        self.btn_next = self._nav_button("next", "下一张（→）", self.next)

        # 改窗口大小（拖边框 / 最大化还原）→ 去抖后图片重新适应画布。
        # 注意：缩放本身**不再**触发窗口 resize，窗口与缩放彻底解耦。
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.timeout.connect(self._fit_image_from_window)

        # 异步解码：每次新请求递增代号，旧任务的回调直接丢弃，防止快速翻页
        # 时慢结果覆盖新图；状态条只用标题栏的元信息位，不额外造浮层。
        self._load_gen = 0
        self._loading_tick = 0
        self._load_status_timer = QTimer(self)
        self._load_status_timer.setInterval(420)
        self._load_status_timer.timeout.connect(self._tick_loading_status)

        self._bind_shortcuts()
        self.apply_theme()
        self._sync_chrome()

    # ------------------------------------------------------------ 底栏
    def _build_pill(self, parent) -> QWidget:
        pill = QWidget(parent)
        pill.setObjectName("pill")
        pill.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(pill)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(2)

        self._glyph_buttons: list[tuple[QToolButton, str]] = []
        self._visible_buttons: list[QToolButton] = []

        def icon_btn(glyph: str, tip: str, slot, *, primary: bool = False,
                     role: str = "") -> QToolButton:
            b = QToolButton(pill)
            b.setObjectName("pillBtn")
            b.setToolTip(tip)
            b.setFixedSize(34, 34)
            b.setIconSize(QSize(20, 20))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(slot)
            b.setProperty("glyph", glyph)
            if role:
                b.setProperty("role", role)
            self._glyph_buttons.append((b, glyph))
            if primary:
                lay.addWidget(b)
                self._visible_buttons.append(b)
            else:
                # 收进「更多」分组菜单，但保留控件对象：旧代码 / 自动化脚本
                # 仍按 btn_print 之类引用，功能本身也一个没删。
                b.hide()
            return b

        def text_btn(text: str, tip: str, slot, *, primary: bool = False) -> QPushButton:
            b = QPushButton(text, pill)
            b.setObjectName("pillText")
            b.setToolTip(tip)
            b.setFixedHeight(34)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(slot)
            if primary:
                lay.addWidget(b)
                self._visible_buttons.append(b)
            else:
                b.hide()
            return b

        def sep():
            line = QFrame(pill)
            line.setObjectName("pillSep")
            line.setFixedSize(1, 18)
            line.setStyleSheet(f"background:{theme.current().border_soft};")
            lay.addSpacing(5)
            lay.addWidget(line)
            lay.addSpacing(5)
            self._pill_seps = getattr(self, "_pill_seps", []) + [line]

        # ---- 常驻动作（按任务分组，2 条分隔线） ----
        # ① 从屏幕取图：截图按钮一键进区域框选，不再弹模式菜单，也不需要先点别的按钮；
        #    和 Ctrl+Alt+A / 命令面板 / 托盘走同一个 capture_region 命令。
        self.btn_capture = icon_btn(
            "sq", "区域截图（框选屏幕，快捷键可在设置里改）",
            lambda: self.dispatch_command("capture_region"), primary=True)

        # ② 改动当前图
        self.btn_rotate = icon_btn("rotate", "顺时针旋转 90°（Ctrl+R）",
                                   lambda: self.dispatch_command("rotate"), primary=True)
        self.btn_edit = icon_btn("edit", "标记 / 裁剪 / 调色（Ctrl+E）",
                                 lambda: self.dispatch_command("edit"), primary=True)
        sep()
        # ③ 读懂这张图
        self.btn_ocr = icon_btn("ocr", "识别图中文字", self.request_ocr.emit, primary=True)
        self.btn_pick_text = icon_btn(
            "textpick", "光标取字：在图片上拖框选文字，自动复制到剪贴板",
            self.request_pick_text.emit, primary=True)
        self.btn_copy = icon_btn("copy", "复制图片到剪贴板（Ctrl+C）",
                                 lambda: self.dispatch_command("copy_image"), primary=True)
        sep()
        # ④ 两个入口：溢出功能 / 应用设置
        self.btn_more = icon_btn("more", "更多功能（按任务分组，每条都有快捷键）",
                                 self._more_menu, primary=True, role="accent")
        self.btn_settings = icon_btn("sliders", "设置（Ctrl+,）",
                                     lambda: self.dispatch_command("settings"),
                                     primary=True)

        # ---- 以下收进「更多」，不再常驻（属性保留，见 icon_btn 注释） ----
        self.btn_trans = text_btn("翻译", "识别并翻译这张图", self.request_translate.emit)
        self.btn_pick_translate = icon_btn(
            "translate", "复制后翻译：翻译刚复制的图片文字 / 剪贴板文字",
            self.request_pick_translate.emit)
        self.btn_folder = icon_btn("folder_open", "打开另一个文件（Ctrl+O）",
                                   self.request_open.emit)
        self.btn_print = icon_btn("print", "打印这张图片（Ctrl+P）",
                                  lambda: self.request_print.emit())
        self.btn_wallpaper = icon_btn("wallpaper", "把这张图片设为桌面壁纸",
                                      lambda: self.request_wallpaper.emit("fill"))

        return pill

    def visible_tool_buttons(self) -> list[QToolButton]:
        """常驻底栏的按钮（渐进披露验收：动作 ≤5 + 2 个入口 = 7）。"""
        return list(getattr(self, "_visible_buttons", []))

    def _nav_button(self, glyph: str, tip: str, slot) -> QToolButton:
        b = QToolButton(self._stage)
        b.setObjectName("navBtn")
        b.setToolTip(tip)
        b.setFixedSize(ARROW, ARROW)
        b.setIconSize(QSize(20, 20))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setAutoRaise(False)
        b.clicked.connect(slot)
        b.setProperty("glyph", glyph)
        self._glyph_buttons.append((b, glyph))
        b.hide()
        return b

    def _zoom_menu(self):
        m = QMenu(self)
        for text, slot in (("适应窗口", self.view.fit), ("实际大小 100%", self.view.actual_size),
                           ("放大 200%", lambda: self.view.zoom_to(2.0)),
                           ("放大 400%", lambda: self.view.zoom_to(4.0)),
                           ("缩小 50%", lambda: self.view.zoom_to(0.5))):
            m.addAction(text, slot)
        m.addSeparator()
        m.addAction("水平翻转", lambda: self.view.flip(True))
        m.addAction("垂直翻转", lambda: self.view.flip(False))
        m.addAction("重置旋转", self.view.reset_rotation)
        m.exec(self.titlebar.zoom_label.mapToGlobal(
            QPoint(0, self.titlebar.zoom_label.height() + 4)))

    def dispatch_command(self, cid: str):
        """界面自己就能做的命令就地执行，其余交给应用控制器。

        这样 ViewerWindow 单独跑（自测 / 截图脚本）时，旋转、缩放、翻页
        仍然可用；MainWindow 只需接 request_command 处理应用级能力。
        """
        local = {
            # 截图按钮和托盘 / 面板 / 全局热键最终都落到同一个 region 截图入口。
            # 走信号而不是在这里直接起浮层：ViewerWindow 单独跑时也能自测分发。
            "capture_region": self.request_capture.emit,
            "rotate": lambda: self.view.rotate(90),
            "flip_h": lambda: self.view.flip(True),
            "flip_v": lambda: self.view.flip(False),
            "reset_rotation": self.view.reset_rotation,
            "fit": self.view.fit,
            "actual_size": self.view.actual_size,
            "zoom_in": lambda: self.view.zoom(1.25),
            "zoom_out": lambda: self.view.zoom(1 / 1.25),
            "fit_window": self.fit_window_to_image,
            "fullscreen": self.toggle_fullscreen,
            "prev_image": self.prev,
            "next_image": self.next,
        }
        fn = local.get(cid)
        if fn is not None:
            fn()
        else:
            self.request_command.emit(cid)

    def _add_command(self, menu: QMenu, cmd: cmd_reg.Command, has_img: bool):
        """一条菜单项：名称 + 快捷键徽标；没图时把依赖图片的命令置灰。"""
        if cmd.id == "wallpaper":
            sub = menu.addMenu(cmd.title)
            for label, style in (("填充（推荐）", "fill"), ("适应", "fit"),
                                 ("拉伸", "stretch"), ("平铺", "tile"), ("居中", "center")):
                a = sub.addAction(label)
                a.setEnabled(has_img)
                a.triggered.connect(lambda _=False, s=style: self.request_wallpaper.emit(s))
            return
        seq = cmd_reg.shortcut_text(cmd)
        act = QAction(f"{cmd.title}\t{seq}" if seq else cmd.title, menu)
        act.setToolTip(cmd.description or cmd.title)
        if cmd.needs_image and not has_img:
            act.setEnabled(False)
        act.triggered.connect(lambda _=False, cid=cmd.id: self.dispatch_command(cid))
        menu.addAction(act)

    def build_more_menu(self) -> QMenu:
        """构建（但不弹出）分组溢出菜单。拆出来是为了自测能检查结构。

        渐进披露：常驻只留 5 个动作，其余按「创建 / 识别 / 编辑 / 输出 /
        查看 / 系统」收进子菜单，每条都显示快捷键，全部来自 commands 注册表。
        """
        m = QMenu(self)
        m.setObjectName("groupMenu")
        has_img = self.stack.currentWidget() is self.view

        # 顶部三条一键直达（其余按组收进子菜单，避免菜单拉到一屏外）
        for cid in ("print", "wallpaper", "capture_region"):
            c = cmd_reg.get(cid)
            if c is not None:
                self._add_command(m, c, has_img)
        m.addSeparator()

        for group in cmd_reg.GROUPS:
            items = cmd_reg.by_group(group)
            if not items:
                continue
            sub = QMenu(f"{group} · {cmd_reg.group_label(group)}", m)
            sub.setObjectName("groupMenu")
            for c in items:
                self._add_command(sub, c, has_img)
            m.addMenu(sub)

        m.addSeparator()
        pal = cmd_reg.get("command_palette")
        if pal is not None:
            self._add_command(m, pal, has_img)
        act = m.addAction("窗口置顶（被其它窗口挡住时开启）")
        act.setCheckable(True)
        act.setChecked(self.is_always_on_top())
        act.triggered.connect(self.set_always_on_top)
        return m

    def _more_menu(self):
        m = self.build_more_menu()
        pos = self.btn_more.mapToGlobal(QPoint(0, -m.sizeHint().height() - 8))
        scr = QGuiApplication.screenAt(pos)
        if scr is not None:
            pos.setY(max(scr.availableGeometry().top(), pos.y()))
        m.exec(pos)

    # ------------------------------------------------------------ 窗口层级
    def is_always_on_top(self) -> bool:
        return bool(getattr(self, "_always_on_top", False))

    def set_always_on_top(self, on: bool):
        self._always_on_top = bool(on)
        set_topmost(self, self._always_on_top)

    # ------------------------------------------------------------ 布局
    def _relayout(self):
        """左右翻页钮贴画布两边垂直居中；工具条永远是独立一条。"""
        host = getattr(self, "_canvas_host", None)
        prev = getattr(self, "btn_prev", None)
        if host is None or prev is None:
            return
        geo = host.geometry()
        y = geo.y() + (geo.height() - ARROW) // 2
        prev.move(geo.x() + 14, y)
        self.btn_next.move(geo.x() + geo.width() - ARROW - 14, y)
        prev.raise_()
        self.btn_next.raise_()
        has_img = self.stack.currentWidget() is self.view
        show = has_img and len(self.files) > 1
        for b in (prev, self.btn_next):
            b.setVisible(show)
        self.bar.setVisible(has_img)
        self.titlebar.info.setVisible(has_img)
        self.titlebar.zoom_label.setVisible(has_img)
        self.titlebar.meta.setVisible(has_img)

    def showEvent(self, e):             # noqa: N802
        super().showEvent(e)
        self._relayout()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout()
        # 用户拖边框改窗口 → 图片重新适应画布（去抖，避免拖动中每帧重算）
        if (settings.viewer.get("auto_fit_on_resize", True)
                and self.stack.currentWidget() is self.view
                and not self.isFullScreen()):
            self._fit_timer.start(140)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.WindowStateChange:
            # 进/出全屏、最大化都会触发一次 resizeEvent。那不是用户拖边框，
            # 别让「图片自动适应」把双击要的 1:1 / 全屏适应覆盖掉。
            self._suppress_fit = True
            QTimer.singleShot(420, self._clear_suppress_fit)
            full = self.isFullScreen()
            self.titlebar.setVisible(not full)
            self.titlebar.btn_max.setIcon(
                glyph_icon("restore" if self.isMaximized() else "max",
                           theme.icon_color(), 16))
            QTimer.singleShot(0, self._relayout)

    def _clear_suppress_fit(self):
        self._suppress_fit = False

    def _sync_chrome(self):
        """空状态时灰掉依赖图片的按钮（Windows 照片也是这么做的）。"""
        has_image = self.stack.currentWidget() is self.view
        for b in (self.btn_rotate, self.btn_edit, self.btn_ocr, self.btn_trans,
                  self.btn_copy, self.btn_pick_text, self.btn_pick_translate,
                  self.btn_print, self.btn_wallpaper,
                  self.btn_prev, self.btn_next):
            b.setEnabled(has_image)
        self._relayout()

    def _bind_shortcuts(self):
        """按配置重建窗口级 QShortcut（v2.5.2：改键后真正生效）。

        旧版这里全是硬编码，设置页改完键窗口内仍是老组合；现在键位来自
        settings.window_hotkeys，和命令面板 / 托盘 / 菜单读的是同一份数据。
        """
        for old in getattr(self, "_shortcuts", []):
            try:
                old.setEnabled(False)
                old.setParent(None)
                old.deleteLater()
            except RuntimeError:
                pass
        self._shortcuts: list[QShortcut] = []
        wh = dict(DEFAULT_WINDOW_HOTKEYS)
        wh.update(getattr(settings, "window_hotkeys", {}) or {})

        def sc(key: str, slot):
            seq = QKeySequence(wh.get(key, ""))
            if seq.isEmpty():
                return                      # 留空 = 该动作不绑键
            s = QShortcut(seq, self)
            s.setContext(Qt.ShortcutContext.WindowShortcut)
            s.activated.connect(slot)
            self._shortcuts.append(s)
            # 保存配置键，测试 / 排障时能看出哪个 QShortcut 对应哪条命令
            s.setProperty("command", key)

        sc("prev_image", self.prev)
        sc("next_image", self.next)
        sc("next_image_alt", self.next)
        sc("open_image", self.request_open.emit)
        sc("fit", self.view.fit)
        sc("actual_size", self.view.actual_size)
        sc("zoom_in", lambda: self.view.zoom(1.25))
        # Ctrl+= 与 Ctrl++ 在多数键盘上是同一个物理键，老绑定两种都认
        if wh.get("zoom_in", "").replace(" ", "").upper() == "CTRL++":
            alias = QShortcut(QKeySequence("Ctrl+="), self)
            alias.setContext(Qt.ShortcutContext.WindowShortcut)
            alias.activated.connect(lambda: self.view.zoom(1.25))
            alias.setProperty("command", "zoom_in_eq")
            self._shortcuts.append(alias)
        sc("zoom_out", lambda: self.view.zoom(1 / 1.25))
        sc("rotate", lambda: self.view.rotate(90))
        sc("copy_image", self.request_copy.emit)
        sc("print", lambda: self.request_print.emit())
        sc("fit_window", self.fit_window_to_image)
        sc("slideshow", self.request_slideshow.emit)
        sc("fullscreen", self.toggle_fullscreen)
        sc("command_palette", self.request_palette.emit)
        sc("edit", lambda: self.dispatch_command("edit"))
        sc("settings", lambda: self.dispatch_command("settings"))
        sc("save_as", lambda: self.dispatch_command("save_as"))

    def rebind_shortcuts(self):
        """设置页发出 hotkeysChanged 后由 MainWindow 调用。"""
        self._bind_shortcuts()

    # ------------------------------------------------------------ 主题
    def apply_theme(self):
        tk = theme.effective()
        bg = QColor(tk.canvas)
        bg.setAlpha(int(255 * float(tk.canvas_alpha)))
        self.view.setBackgroundBrush(bg)
        icon = theme.icon_color(tk)
        for btn, glyph in getattr(self, "_glyph_buttons", []):
            btn.setIcon(glyph_icon(glyph, icon, 20))
        for line in getattr(self, "_pill_seps", []):
            line.setStyleSheet(f"background:{tk.border_soft};")
        self.titlebar.refresh_theme()
        if hasattr(self.empty, "refresh_theme"):
            self.empty.refresh_theme()
        self.update()

    # ------------------------------------------------------------ 载入
    def open_path(self, path: Path | str, rescan: bool = True, *,
                  async_load: bool | None = None,
                  _step_delta: int | None = None,
                  _tried: set[int] | None = None):
        """公开入口；返回 True 表示"已受理这次打开"。

        小图 / 缓存命中仍同步完成（老调用方与测试拿到的返回值、画面都立即
        可用）；大图后台解码，返回值只表示受理，画面在回调里落地。用
        _load_gen 丢弃过期回调，快速翻页时慢图绝不会盖掉新图。
        """
        path = Path(path)
        if not path.exists():
            self.titlebar.meta.setText("文件不存在")
            return False
        if rescan and (self.folder != path.parent):
            self.folder = path.parent
            self.files = self._scan(path.parent)
        if not self.files:
            self.folder = path.parent
            self.files = [path]
        elif path not in self.files:
            self.files.append(path)
            self.files.sort(key=lambda p: p.name.lower())

        target_index = self.files.index(path)
        # 新请求一律让在途任务作废；否则连按 → 时第一张的回调会覆盖第三张
        self._load_gen += 1
        gen = self._load_gen
        self._stop_loading_status()
        key = _cache_key(path)
        cached = _cache_get(key)
        if cached is not None:
            self._apply_open_result(target_index, path, cached, rescan)
            return True
        if async_load is None:
            async_load = _should_async(path)
        if not async_load:
            return self._open_path_sync(target_index, path, rescan, key)

        # ---- 大图：先给轻量状态反馈，GUI 线程立刻返回 ----
        self.index = target_index
        self._sync_title(path)              # 文件名 / 窗口标题先更新
        self.titlebar.meta.setText("·  解码中…")
        self._start_loading_status()
        self.titlebar.info.setText(
            f"{target_index + 1} / {len(self.files)}" if len(self.files) > 1 else "")
        settings.last_image = str(path)
        self.folder = path.parent

        def on_done(result, g: int = gen):
            if g != self._load_gen:
                return                      # 过期请求：直接丢弃，别碰任何控件
            _cache_put(key, result)
            self._stop_loading_status()
            self._apply_open_result(target_index, path, result, rescan)

        def on_error(msg, g: int = gen):
            if g != self._load_gen:
                return
            self._stop_loading_status()
            # 失败也要把 index 推到目标：否则 → 会永远停在同一个坏文件上
            self.index = target_index
            self.titlebar.meta.setText(f"打不开：{msg}")
            if _step_delta is not None:
                self._step_file(_step_delta, start=target_index, tried=_tried)
            elif hasattr(self, "toast"):
                self.toast(f"打不开：{path.name}")

        run_async(lambda p=path: formats.load(p),
                  on_done=on_done, on_error=on_error)
        return True

    def _open_path_sync(self, target_index: int, path: Path, rescan: bool,
                        key: tuple | None = None) -> bool:
        """同步解码（小图 / 缓存未命中且不适合后台的路径 / 特殊调用方）。"""
        try:
            if key is None:
                key = _cache_key(path)
            res = _cache_get(key)
            if res is None:
                res = formats.load(path)
                _cache_put(key, res)
        except Exception as exc:
            self.index = target_index
            self.titlebar.meta.setText(f"打不开：{exc}")
            return False
        self._apply_open_result(target_index, path, res, rescan)
        return True

    def _apply_open_result(self, target_index: int, path: Path, res,
                           rescan: bool):
        """异步 / 同步共用的一段：把解码结果真正显示出来。"""
        self.index = target_index
        self.view.set_pages(res.pages, path)
        self.stack.setCurrentWidget(self.view)
        self._sync_title(path, res)
        self._sync_chrome()
        self._update_page_label()
        settings.last_image = str(path)
        self.folder = path.parent
        self._relayout()
        # 打开新图片时窗口一次性自适应；← → 翻页（rescan=False）不动窗口，
        # 免得每按一次方向键窗口就跳一下。
        if rescan and settings.viewer.get("fit_window_on_open", True):
            QTimer.singleShot(0, self.fit_window_to_image)
        # 连续翻页最常走「前后各一张」，后台先解码好，按方向键不再同步卡住
        n = len(self.files)
        if n > 1 and 0 <= self.index < n:
            _prefetch([self.files[(self.index + 1) % n],
                       self.files[(self.index - 1) % n]])

    def _start_loading_status(self):
        self._loading_tick = 0
        self.titlebar.meta.setText("·  解码中…")
        self._load_status_timer.start()

    def _tick_loading_status(self):
        """三个点的循环，只动一个 QLabel 的文字，不做动画 / 不抢事件循环。"""
        self._loading_tick = (self._loading_tick + 1) % 4
        self.titlebar.meta.setText("·  解码中" + "·" * self._loading_tick)

    def _stop_loading_status(self):
        self._load_status_timer.stop()

    def _scan(self, folder: Path) -> list[Path]:
        try:
            return sorted((p for p in folder.iterdir()
                           if p.is_file() and formats.supported(p)),
                          key=lambda p: p.name.lower())[:MAX_FOLDER_FILES]
        except Exception:
            return []

    def _sync_title(self, path: Path, res=None):
        self.titlebar.title.setText(_elide(path.name, 380, self.titlebar.title))
        self.titlebar.setToolTip(str(path))
        self.setWindowTitle(f"{path.name} — {APP_NAME}")
        if res is None:
            return
        im = res.image
        parts = [f"{im.width()}×{im.height()}"]
        try:
            parts.append(_fmt_size(path.stat().st_size))
        except Exception:
            pass
        if getattr(res, "format", ""):
            parts.append(res.format)
        if getattr(res, "page_count", 1) > 1:
            parts.append(f"{res.page_count} 页")
        # 前缀的「·」把主层级（张数/页码）与次层级（尺寸/体积/格式）连成一句
        self.titlebar.meta.setText("·  " + "  ·  ".join(parts))

    def next(self):
        """→ 先翻多页文件的下一页，翻到最后一页才切下一个文件。"""
        if self.view.page_count > 1 and self.view.page_index + 1 < self.view.page_count:
            self.view.next_page()
            return
        self._step_file(1)

    def prev(self):
        if self.view.page_count > 1 and self.view.page_index > 0:
            self.view.prev_page()
            return
        self._step_file(-1)

    def _step_file(self, delta: int, start: int | None = None,
                   tried: set[int] | None = None):
        """按目录顺序找下一个能打开的文件，坏图自动跳过。

        v2.5.2：异步打开是"先受理、后知成败"，所以坏图的跳过要放到失败
        回调里继续走；tried 防止所有图都坏时无限递归。
        """
        n = len(self.files)
        if not n:
            return
        cur = self.index if start is None else start
        tried = set() if tried is None else set(tried)
        for step in range(1, n + 1):
            idx = (cur + delta * step) % n
            if idx in tried:
                continue
            tried.add(idx)
            if self.open_path(self.files[idx], rescan=False,
                              _step_delta=delta, _tried=tried):
                return
        self.titlebar.meta.setText("目录里没有能打开的图片")

    def current_path(self) -> Path | None:
        if 0 <= self.index < len(self.files):
            return self.files[self.index]
        return None

    def show_image(self, img):
        """显示一份内存里的图（编辑结果 / 截图），它不属于任何磁盘文件。"""
        # 必须切断文件关联：否则复制 / 打印 / 设壁纸 / OCR 又去读原文件，
        # 编辑结果被无声丢掉，翻页回来也消失。
        self.files = []
        self.index = -1
        # 内存图不属于任何磁盘文件：在途解码结果必须作废，否则会把编辑结果盖掉
        self._load_gen += 1
        self._stop_loading_status()
        self.view.set_image(img)
        self.stack.setCurrentWidget(self.view)
        self.titlebar.title.setText("未保存的图片")
        self.titlebar.meta.setText(f"{img.width()}×{img.height()}")
        self.titlebar.info.setText("")
        self.setWindowTitle(f"未保存的图片 — {APP_NAME}")
        self._sync_chrome()

    def _update_page_label(self):
        """文件序号与页码合并显示，别互相覆盖。"""
        parts = []
        if len(self.files) > 1:
            parts.append(f"{self.index + 1} / {len(self.files)}")
        pc = self.view.page_count
        if pc > 1:
            parts.append(f"第 {self.view.page_index + 1} / {pc} 页")
        self.titlebar.info.setText("  ·  ".join(parts))

    def _on_scale(self, s: float):
        # 只更新读数。v2.4 起缩放**不再**改变窗口尺寸。
        self.titlebar.zoom_label.setText(f"{s * 100:.0f}%")

    def _on_page(self, cur: int, total: int):
        self._update_page_label()

    # ------------------------------------------------------------ 缩放 / 全屏
    def _on_double_click(self):
        """双击：先全屏；再双击回到原始大小（1:1）；已经 1:1 就回到适应。"""
        if not self.isFullScreen():
            self.showFullScreen()
            QTimer.singleShot(0, self.view.fit)
            return
        self.showNormal()
        if self.view.is_actual():
            QTimer.singleShot(0, self.view.fit)
        else:
            QTimer.singleShot(0, self.view.actual_size)

    def fit_window_to_image(self):
        """窗口一次性自适应到当前图片（不再随缩放反复变）。

        只在「打开新图片 / 手动点窗口适应图片」时调用；图片本身按画布适应，
        所以这里只负责把窗口调到一个不空旷、不裁图、不越过屏幕的尺寸。
        """
        if self.stack.currentWidget() is not self.view:
            return
        if self.isMaximized() or self.isFullScreen():
            return
        size = self.view.image_size()
        if size.isEmpty():
            return
        scr = QGuiApplication.screenAt(self.mapToGlobal(QPoint(0, 0))) \
            or QGuiApplication.primaryScreen()
        av = scr.availableGeometry() if scr is not None else None
        # 图片 + 标题栏 + 底栏 + 一圈呼吸空间（v2.5.1 起不再有 10px 阴影留白）
        want_w = size.width() + 2 * 24 + 2 * 4
        # v2.5.2：提示条没了，自适应高度里也不再给它留 30px
        want_h = size.height() + self.titlebar.height() + BAR_H + 2 * 20 + 2 * 4
        if av is not None:
            want_w = min(want_w, int(av.width() * 0.88))
            want_h = min(want_h, int(av.height() * 0.88))
        want_w = max(want_w, self.minimumWidth())
        want_h = max(want_h, self.minimumHeight())
        if abs(want_w - self.width()) < 20 and abs(want_h - self.height()) < 20:
            return
        self.resize(want_w, want_h)
        # resizeEvent 会触发 auto_fit_on_resize；这里再兜一次，确保关闭该开关时也适应
        QTimer.singleShot(0, self._fit_image_from_window)

    def _fit_image_from_window(self):
        """窗口尺寸变了之后让图片重新适应画布，避免留白 / 被裁掉。"""
        if (self._fit_lock or self._suppress_fit
                or self.stack.currentWidget() is not self.view):
            return
        self._fit_lock = True
        try:
            self.view.fit()
        finally:
            QTimer.singleShot(0, self._unlock_fit)

    def _unlock_fit(self):
        self._fit_lock = False

    # ------------------------------------------------------------ 窗口
    def toggle_max(self):
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def open_dialog(self):
        start = str(self.folder or settings.save_dir)
        f, _ = QFileDialog.getOpenFileName(self, "打开图片", start, formats.QUICK_FILTER)
        if f:
            self.open_path(Path(f))

    # ------------------------------------------------------------ 拖放
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasImage():
            e.acceptProposedAction()

    def dropEvent(self, e):
        md = e.mimeData()
        if md.hasUrls():
            for url in md.urls():
                p = Path(url.toLocalFile())
                if p.is_file():
                    self.open_path(p)
                    break
        elif md.hasImage():
            img = QGuiApplication.clipboard().image()
            if not img.isNull():
                self.show_image(img)
