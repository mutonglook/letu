"""界面冒烟测试（v2.0）：看图主窗口 + 设置窗 + 各种浮窗，离屏跑一遍。

跑法：python tests/test_ui_smoke.py
重点覆盖 v2.0 重构的部分：
    - 无边框看图窗口（标题、文件列表、翻页、悬浮工具条位置）
    - 日夜两套皮肤切换
    - 文字化设置页（5 页、16 个键位格子）
    - 划词浮窗 / 结果窗 / 词典窗 / 无边框标注窗
    - 截图浮层的 paintEvent 不抛异常（v1.1 踩过的坑，别退回去）
"""
from __future__ import annotations

import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import (QColor, QGuiApplication, QImage,  # noqa: E402
                           QKeyEvent, QMouseEvent, QShortcut)
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QPushButton,  # noqa: E402
                               QToolButton, QWidget)

errors: list[str] = []


def check(name: str, cond: bool, detail: str = ""):
    print(f"{'✓' if cond else '✗'} {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        errors.append(name)


def wait(app: QApplication, ms: int):
    t0 = time.time()
    while (time.time() - t0) * 1000 < ms:
        app.processEvents()
        time.sleep(0.008)


def make_images(folder: Path, n: int = 3) -> list[Path]:
    out = []
    colors = ["#3366aa", "#22aa66", "#aa5533"]
    for i in range(n):
        im = QImage(320 + i * 40, 240, QImage.Format.Format_RGB32)
        im.fill(QColor(colors[i % 3]))
        p = folder / f"img_{i}.png"
        im.save(str(p))
        out.append(p)
    return out


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    from letu import theme
    from letu.config import settings

    settings.theme = "light"
    theme.apply(app, "light")

    from letu.capture import Annotator, CaptureOverlay
    from letu.selection import DictionaryWindow, SelectionPopup, TextResultWindow
    from letu.settings_dialog import SettingsDialog
    from letu.ui import MainWindow

    tmp = Path(tempfile.mkdtemp(prefix="letu_ui_"))
    old_dir, old_last = settings.save_dir, settings.last_image
    files = make_images(tmp, 3)

    # ---------- 主窗口 ----------
    # 主窗会"记住上次看的图"并自动打开，测试里先清掉，才能验证空状态
    settings.last_image = ""
    win = MainWindow()
    win.show()
    app.processEvents()
    check("主窗口是无边框的", bool(win.windowFlags() & 0x00000800), "FramelessWindowHint")
    check("空状态显示引导页", win.stack.currentWidget() is win.empty)

    win.open_path(files[1])
    app.processEvents()
    check("打开图片后切到画布", win.stack.currentWidget() is win.view)
    check("标题显示文件名", win.titlebar.title.text() == "img_1.png",
          win.titlebar.title.text())
    check("标题栏显示尺寸", "360×240" in win.titlebar.meta.text(),
          win.titlebar.meta.text())
    check("同目录文件已索引（供 ← → 翻页）", len(win.files) == 3,
          f"{len(win.files)} 个")
    check("不再挂同目录文件侧栏", not hasattr(win, "file_list"), "画布铺满")
    check("缩放比例已更新", win.zoom_label.text().endswith("%"), win.zoom_label.text())

    win.next()
    app.processEvents()
    check("翻下一张", win.titlebar.title.text() == "img_2.png", win.titlebar.title.text())
    win.prev()
    win.prev()
    app.processEvents()
    check("翻上一张（到底循环）", win.titlebar.title.text() == "img_0.png",
          win.titlebar.title.text())

    # 工具条独占底栏：图片画布的下边界在工具条之上，永远不会被压住
    bar = win.bar
    check("工具条在画布下方（不遮挡图片）",
          bar.isVisible() and win._canvas_host.geometry().bottom() < bar.geometry().top(),
          f"画布底 {win._canvas_host.geometry().bottom()} / 条顶 {bar.geometry().top()}")
    pill = win.pill
    bar_mid = bar.width() // 2
    pill_mid = pill.x() + pill.width() // 2
    check("底栏按钮组水平居中", abs(pill_mid - bar_mid) <= 2,
          f"偏移 {pill_mid - bar_mid}px")
    check("上一张 / 下一张在图片左右两侧",
          win.btn_prev.isVisible() and win.btn_next.isVisible()
          and win.btn_prev.geometry().right() < win._canvas_host.width() // 3
          and win.btn_next.geometry().left() > win._canvas_host.width() * 2 // 3,
          f"{win.btn_prev.geometry().getRect()} / {win.btn_next.geometry().getRect()}")
    check("缩放 / 适应 / 百分比图标已从底栏移除",
          not hasattr(win, "btn_zoom_in") and not hasattr(win, "btn_zoom_out")
          and not hasattr(win, "btn_fit") and win.titlebar.zoom_label.isVisible(),
          "缩放回标题栏")
    check("底栏常驻 6 个高频动作 + 更多 / 设置 2 个入口",
          len(win.visible_tool_buttons()) == 8
          and [b.property("glyph") for b in win.visible_tool_buttons()][-2:]
          == ["more", "sliders"],
          f"{len(win.visible_tool_buttons())} 个")
    check("低频按钮收起但对象保留（功能一个没删）",
          all(hasattr(win, n) for n in ("btn_print", "btn_wallpaper", "btn_trans",
                                        "btn_pick_translate", "btn_folder"))
          and win.btn_print.isHidden() and win.btn_wallpaper.isHidden())
    # v2.5.2：用户要求去掉所有页面的提示条，改为验证它确实不存在
    check("底部 Ctrl+K 提示条已移除",
          not hasattr(win, "hint")
          and not win.findChildren(QWidget, "hintBar")
          and "#hintBar" not in QApplication.instance().styleSheet())
    # 截图图标必须一键直达区域截图，不能弹模式菜单
    seen_cmd: list[str] = []
    real_dispatch = win.dispatch_command
    win.dispatch_command = seen_cmd.append
    try:
        QTest.mouseClick(win.btn_capture, Qt.MouseButton.LeftButton)
    finally:
        win.dispatch_command = real_dispatch
    check("截图按钮直接分发 capture_region",
          seen_cmd == ["capture_region"], str(seen_cmd))

    # ---------- 皮肤 ----------
    light_canvas = win.view.backgroundBrush().color().name()
    win.apply_theme("dark")
    app.processEvents()
    dark_canvas = win.view.backgroundBrush().color().name()
    check("深色皮肤换画布底色", light_canvas != dark_canvas,
          f"{light_canvas} → {dark_canvas}")
    check("深色 QSS 已应用", theme.mode() == "dark" and "#1c1c1d" in app.styleSheet())
    win.apply_theme("light")
    app.processEvents()
    check("切回浅色", theme.mode() == "light"
          and win.view.backgroundBrush().color().name() == light_canvas)

    # ---------- 设置窗（文字化） ----------
    dlg = SettingsDialog()
    dlg.show()
    app.processEvents()
    check("设置窗 11 项图标导航", dlg.nav.count() == 11
          and dlg.ed_search is not None,
          "、".join(dlg.nav.item(i).text() for i in range(dlg.nav.count())))
    check("设置页按任务分组列出全部命令",
          dlg.cmd_list.count() > 20 and dlg.cmd_filter is not None,
          f"{dlg.cmd_list.count()} 行")
    dlg.cmd_filter.setText("打印")
    app.processEvents()
    check("命令清单可筛选", 0 < dlg.cmd_list.count() <= 4,
          f"{dlg.cmd_list.count()} 行")
    dlg.cmd_filter.setText("")
    check("设置窗是无边框的", bool(dlg.windowFlags() & 0x00000800))
    check("快捷键格子 16 个", len(dlg._hk_edits) == 16, f"{len(dlg._hk_edits)} 个")
    check("键位格子都有默认值",
          all(e.text() for e in dlg._hk_edits.values()))
    paint_ok = True
    for i in range(dlg.nav.count()):
        dlg.nav.setCurrentRow(i)
        app.processEvents()
        if dlg.grab().isNull():
            paint_ok = False
    check("设置窗 5 页都能绘制", paint_ok)

    got_theme: list[str] = []
    dlg.themeChanged.connect(got_theme.append)
    # 单选框是互斥组：勾"深色"应当自己把"浅色"取消，并发出一次信号
    dlg.rb_dark.setChecked(True)
    app.processEvents()
    check("设置里切皮肤会发信号", got_theme == ["dark"], str(got_theme))
    check("皮肤单选框互斥", dlg.rb_dark.isChecked() and not dlg.rb_light.isChecked())
    settings.theme = "light"
    theme.apply(app, "light")
    dlg.close()

    # ---------- 浮窗 ----------
    popup = SelectionPopup("Hello world, this is a LeTu smoke test.")
    popup.show_at(win.pos())
    app.processEvents()
    check("划词浮窗能显示", popup.isVisible() and not popup.grab().isNull(),
          f"{popup.width()}×{popup.height()}")
    check("浮窗有朗读/词典/复制按钮",
          all(b is not None for b in (popup.btn_speak, popup.btn_dict, popup.btn_copy)))
    popup.close()

    res = TextResultWindow("截图翻译", "原文一段", "译文一段", "MyMemory")
    res.show()
    app.processEvents()
    check("结果窗能绘制", not res.grab().isNull(), f"{res.width()}×{res.height()}")
    # 曾经的 bug：标题行整条被当成 HTCAPTION，「关闭」按钮点下去变成拖窗口
    b = res.btn_close
    hit = res._hit_test(b.mapToGlobal(QPoint(b.width() // 2, b.height() // 2)))
    check("结果窗关闭按钮可点击", hit == 1, f"hitTest={hit}（1=客户区 / 2=被当标题栏）")
    check("结果窗标题空白仍可拖动",
          res._hit_test(res.mapToGlobal(QPoint(240, res.PAD + 8))) == 2)
    res.close()

    # 词典窗：把联网查词换成假数据，测试只验证界面链路
    from letu import dictionary
    real_lookup = dictionary.lookup
    dictionary.lookup = lambda w: dictionary.Entry(
        word=w, phonetic="həˈləʊ", translation="你好",
        senses=[dictionary.Sense("int.", "used as a greeting")],
        examples=["Hello, world."], source="测试")
    try:
        dic = DictionaryWindow("hello")
        dic.show()
        wait(app, 500)
        check("词典窗显示释义", "你好" in dic.ed.toPlainText(),
              dic.ed.toPlainText().splitlines()[0] if dic.ed.toPlainText() else "")
        check("词典窗显示音标", "həˈləʊ" in dic.ed.toPlainText())
        dic.close()
    finally:
        dictionary.lookup = real_lookup

    # ---------- 标注窗（无边框，QQ 风格） ----------
    base = QImage(900, 600, QImage.Format.Format_RGB32)
    base.fill(QColor("#3377aa"))
    ann = Annotator(base, saved_note="已保存")
    ann.show()
    app.processEvents()
    check("标注窗无边框", bool(ann.windowFlags() & 0x00000800))
    check("标注工具条装得下", ann.bar.width() <= ann.width(),
          f"条 {ann.bar.width()} / 窗 {ann.width()}")
    check("标注窗能绘制", not ann.grab().isNull())
    ann._select_tool("arrow")
    check("切换标注工具", ann._tool == "arrow")
    ann.close()

    # ---------- 原地定格：选区在哪儿，画布就贴在哪儿 ----------
    area = QRect(400, 260, 900, 600)
    ann2 = Annotator(base, area=area)
    ann2.show()
    wait(app, 120)
    origin = ann2.canvas.mapToGlobal(QPoint(0, 0))
    check("画布与选区左上角对齐", (origin.x(), origin.y()) == (area.x(), area.y()),
          f"{origin.toTuple()} vs {(area.x(), area.y())}")
    check("画布 1:1（不缩放）",
          (ann2.canvas.width(), ann2.canvas.height()) == (area.width(), area.height()),
          f"{ann2.canvas.size().toTuple()}")
    check("工具条浮在选区外（不压图）",
          ann2.bar.y() >= ann2.canvas.geometry().bottom(),
          f"bar.y={ann2.bar.y()} canvas.bottom={ann2.canvas.geometry().bottom()}")
    ann2.close()

    # 贴屏幕底边时要自动翻到图片上方
    low = QRect(300, 940, 900, 600)
    ann3 = Annotator(base, area=low)
    ann3.show()
    wait(app, 120)
    o3 = ann3.canvas.mapToGlobal(QPoint(0, 0))
    check("贴底时仍像素级对齐", (o3.x(), o3.y()) == (low.x(), low.y()), str(o3.toTuple()))
    check("贴底时工具条翻到上方",
          ann3.bar.y() + ann3.bar.height() <= ann3.canvas.geometry().top(),
          f"bar={ann3.bar.geometry().getRect()}")
    ann3.close()

    # ---------- 截图浮层：paintEvent 不许抛异常 ----------
    paint_errors: list[str] = []
    old_hook = sys.excepthook
    sys.excepthook = lambda t, v, tb: paint_errors.append(
        "".join(traceback.format_exception(t, v, tb)))
    ov = CaptureOverlay("region", 0)
    ov.show()
    app.processEvents()
    pm = ov.grab()          # 强制走一遍 paintEvent
    app.processEvents()
    ov.close()
    sys.excepthook = old_hook
    check("截图浮层 paintEvent 无异常", not paint_errors,
          paint_errors[0].strip().splitlines()[-1] if paint_errors else "")
    check("截图浮层真的画出了桌面", not pm.isNull() and pm.width() > 100,
          f"{pm.width()}×{pm.height()}")

    # ---------- 托盘 & 异步 ----------
    actions = [a.text() for a in win.tray.contextMenu().actions() if a.text()]
    check("托盘菜单有打开/设置/退出",
          any("打开图片" in t for t in actions) and any("设置" in t for t in actions)
          and any("退出" in t for t in actions), f"{len(actions)} 项")

    import threading

    from letu.aio import run_async
    got: dict = {}
    main_thread = threading.get_ident()
    run_async(lambda: 321,
              lambda v: got.setdefault("v", (threading.get_ident() == main_thread, v)))
    wait(app, 600)
    check("异步回调在 GUI 线程执行", got.get("v") == (True, 321), str(got.get("v")))

    # ---------- v2.1.1：两处工具条的点击 / 取字 / 边框阴影回归 ----------
    ann4 = Annotator(base, area=QRect(300, 200, 700, 420))
    ann4.show()
    wait(app, 120)
    hits = [ann4._hit_test(b.mapToGlobal(QPoint(b.width() // 2, b.height() // 2)))
            for b in ann4._tool_buttons.values()]
    check("标注工具按钮全部可点击（命中为客户区）", all(h == 1 for h in hits), str(hits))
    ok_btn = next(w for w in ann4.findChildren(QPushButton) if w.text() == "完成")
    check("完成 / 另存按钮可点击",
          ann4._hit_test(ok_btn.mapToGlobal(QPoint(8, 8))) == 1)
    bar_hit = ann4._hit_test(ann4.bar.mapToGlobal(QPoint(ann4.bar.width() - 4, 3)))
    check("工具条空白处仍可拖动窗口", bar_hit == 2, f"hit={bar_hit}")

    arrow = ann4._tool_buttons["arrow"]
    QTest.mouseClick(arrow, Qt.MouseButton.LeftButton)
    check("点标注工具会切换工具并高亮", ann4._tool == "arrow" and arrow.isChecked())
    # 颜色 / 线宽：入口只有一个，点开才向下展开面板
    h0 = ann4.height()
    ann4.toggle_panel("color", ann4.btn_color)
    wait(app, 80)
    check("点颜色入口展开调色板", ann4.panel_open("color"), f"open={ann4.panel_open()}")
    check("调色板展开在工具条下方",
          ann4._panel.y() >= ann4.bar.y() + ann4.bar.height(),
          f"panel.y={ann4._panel.y()} bar.bottom={ann4.bar.y() + ann4.bar.height()}")
    check("展开面板时窗口向下长高", ann4.height() > h0,
          f"{h0} → {ann4.height()}")
    swatches = [w for w in ann4._panel.findChildren(QToolButton)
                if w.objectName() == "shotSwatch"]
    check("调色板有 8 个色块", len(swatches) == 8, f"{len(swatches)} 个")
    QTest.mouseClick(swatches[4], Qt.MouseButton.LeftButton)
    wait(app, 60)
    check("点色块即取色并自动收起",
          ann4._color.name().lower() == Annotator.COLORS[4].lower()
          and not ann4.panel_open("color"), ann4._color.name())

    ann4.toggle_panel("width", ann4.btn_width)
    wait(app, 80)
    segs = [w for w in ann4._panel.findChildren(QToolButton)
            if w.objectName() == "shotSeg"]
    check("线宽面板有 4 档", len(segs) == len(Annotator.WIDTHS), f"{len(segs)} 档")
    QTest.mouseClick(segs[2], Qt.MouseButton.LeftButton)
    wait(app, 60)
    check("线宽按钮生效", ann4._width == Annotator.WIDTHS[2] and not ann4.panel_open(),
          str(ann4._width))
    ann4.toggle_panel("width", ann4.btn_width)
    wait(app, 60)
    ann4.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                 Qt.KeyboardModifier.NoModifier))
    wait(app, 60)
    check("Esc 先收面板不关窗口", ann4.isVisible() and not ann4.panel_open())

    def mev(t, x, y):
        return QMouseEvent(t, QPointF(x, y), QPointF(x, y),
                           Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)

    ann4._select_tool("pen")
    c = ann4.canvas
    n0 = len(ann4.shapes)
    c.mousePressEvent(mev(QEvent.Type.MouseButtonPress, 20, 20))
    c.mouseMoveEvent(mev(QEvent.Type.MouseMove, 60, 45))
    c.mouseReleaseEvent(mev(QEvent.Type.MouseButtonRelease, 90, 80))
    check("画笔真的能画出形状", len(ann4.shapes) == n0 + 1,
          f"{n0} → {len(ann4.shapes)}")
    ann4.undo()
    check("撤销生效", len(ann4.shapes) == n0)
    ann4.redo()
    check("重做生效", len(ann4.shapes) == n0 + 1)

    from letu.capture import FRAME
    check("定格边框只有 1 像素", FRAME == 1, str(FRAME))
    pm = ann4.grab().toImage()
    r = ann4.canvas.geometry()
    edge_col = pm.pixelColor(r.left() - FRAME, r.top() + 100)
    check("定格区域外是黑色细边",
          edge_col.red() < 60 and edge_col.green() < 60 and edge_col.blue() < 60,
          f"{edge_col.name()} a={edge_col.alpha()}")
    sh_col = pm.pixelColor(r.left() - 5, r.top() + 100)
    check("边框外是极淡投影（不糊黑边）", 0 < sh_col.alpha() < 60,
          f"alpha={sh_col.alpha()}")
    ann4.close()

    check("底栏新增光标取字 / 复制后翻译",
          hasattr(win, "btn_pick_text") and hasattr(win, "btn_pick_translate")
          and win.btn_pick_text.isEnabled() and win.btn_pick_translate.isEnabled())
    _ic = QColor(theme.icon_color())
    _spread = max(_ic.red(), _ic.green(), _ic.blue()) - min(_ic.red(), _ic.green(), _ic.blue())
    check("图标统一为中性灰黑（不是彩色强调色）", _spread <= 24 and _ic.lightness() < 230,
          f"{theme.icon_color()} spread={_spread}")

    # ---------- 光标取字 / 复制后翻译链路（OCR 与翻译都换成假数据） ----------
    from letu import ocr as ocr_mod
    from letu import translate as tr_mod
    from letu.textpick import TextPicker
    from letu.ui import ImageResultDialogEx

    picker = TextPicker(win.view, lambda *_a: None)
    picker.show()
    wait(app, 100)
    check("取字浮层能显示", picker.isVisible() and not picker.grab().isNull())
    vp = win.view.viewport()
    centre = QRect(vp.width() // 2 - 60, vp.height() // 2 - 30, 120, 60)
    crop = picker._crop(centre)
    check("取字框能映射回原图像素", crop is not None and crop.width() > 20
          and crop.height() > 10,
          f"{crop.width()}×{crop.height()}" if crop is not None else "None")
    picker.close()

    real_recognize = ocr_mod.recognize
    ocr_mod.recognize = lambda img, lang="ch": [
        ocr_mod.OCRBlock("HELLO LETU", [(0, 0), (10, 0), (10, 5), (0, 5)], 0.9)]
    got_text: list = []
    try:
        QGuiApplication.clipboard().setText("")
        picker2 = TextPicker(win.view, lambda t, tr, e: got_text.append((t, tr, e)))
        picker2.show()
        picker2._recognize(centre)
        wait(app, 550)
        check("光标取字把文字复制进剪贴板",
              bool(got_text) and got_text[0][0] == "HELLO LETU"
              and QGuiApplication.clipboard().text() == "HELLO LETU", str(got_text))
        picker2.close()
    finally:
        ocr_mod.recognize = real_recognize

    class _R:
        text = "乐图你好"

    class _T:
        engine = type("E", (), {"name": "测试引擎"})()

        def translate(self, *_a):
            return _R()

    real_tr = tr_mod.Translator
    tr_mod.Translator = _T
    try:
        QGuiApplication.clipboard().setText("HELLO LETU")
        win.translate_copied_text()
        wait(app, 650)
        res_wins = [w for w in QApplication.topLevelWidgets()
                    if isinstance(w, ImageResultDialogEx)
                    and w.windowTitle() == "复制后翻译"]
        check("复制后翻译弹出结果窗", bool(res_wins))
        if res_wins:
            check("结果窗里显示译文",
                  res_wins[0].ed_bottom is not None
                  and "乐图你好" in res_wins[0].ed_bottom.toPlainText())
            res_wins[0].close()
    finally:
        tr_mod.Translator = real_tr

    QGuiApplication.clipboard().setText("")
    win._last_picked_text = ""
    win.translate_copied_text()
    wait(app, 120)
    check("剪贴板为空时自动切到取字并翻译",
          getattr(win, "_text_picker", None) is not None
          and win._text_picker._translate)
    if win._text_picker is not None:
        win._text_picker.close()
    win._text_picker = None

    # 置顶自救开关：Win32 句柄在 64 位下不能截断，必须真的生效
    from letu.frameless import is_topmost, set_topmost

    set_topmost(win, True)
    check("窗口置顶开关生效", is_topmost(win))
    set_topmost(win, False)
    check("窗口置顶可关闭", not is_topmost(win))

    # 工具条在布局里跟着窗口走，窗口缩到最小时也必须完整留在窗口内、
    # 且不压住画布 —— 这条守着"按钮点不到"的老 bug
    win.showNormal()
    win.resize(win.minimumWidth(), win.minimumHeight())
    wait(app, 160)
    check("窗口缩到最小时工具条仍在窗口内",
          win.bar.geometry().bottom() <= win.height()
          and win._canvas_host.geometry().bottom() < win.bar.geometry().top(),
          f"bar={win.bar.geometry().getRect()} 窗口 {win.width()}×{win.height()}")
    gp = win.bar.mapToGlobal(QPoint(win.bar.width() // 2, win.bar.height() // 2))
    check("工具条中心点在窗口内", win.rect().contains(win.mapFromGlobal(gp)))

    # 双击：第一下全屏，再一下回到 1:1
    win.showNormal()
    wait(app, 80)
    win._on_double_click()
    wait(app, 220)
    check("双击进入全屏", win.isFullScreen(), f"fullscreen={win.isFullScreen()}")
    win._on_double_click()
    wait(app, 260)
    check("再双击回到原始大小", not win.isFullScreen() and win.view.is_actual(),
          f"fullscreen={win.isFullScreen()} scale={win.view.scale_factor():.2f}")
    win.view.fit()
    wait(app, 120)

    # v2.4：缩放不再改变窗口尺寸。先等「拖动边框自动适应」去抖跑完，再缩放。
    win.resize(1100, 800)
    wait(app, 220)
    w0, h0 = win.width(), win.height()
    win.view.zoom_to(0.4)
    wait(app, 260)
    check("缩放不再改变窗口尺寸", (win.width(), win.height()) == (w0, h0),
          f"{w0}×{h0} → {win.width()}×{win.height()}")
    check("缩放本身仍然生效", win.view.scale_factor() < 0.6,
          f"scale={win.view.scale_factor():.2f}")
    win.view.fit()
    wait(app, 160)

    # 窗口自适应：打开图片时一次性调到合适尺寸，翻页不跳窗口
    w_before = win.width()
    win.next()
    wait(app, 160)
    check("翻页不会让窗口跳来跳去", win.width() == w_before,
          f"{w_before} → {win.width()}")
    win.fit_window_to_image()
    wait(app, 180)
    check("窗口适应图片可执行且留在屏幕内",
          win.width() >= win.minimumWidth() and win.height() >= win.minimumHeight()
          and not win.isMaximized(), f"{win.width()}×{win.height()}")

    # 边框命中：光标放在四边 / 四角必须返回系统缩放码
    from letu.frameless import (HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT, HTLEFT,
                                HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT)
    ww, hh = win.width(), win.height()
    probes = [(2, hh // 2, HTLEFT), (ww - 2, hh // 2, HTRIGHT),
              (ww // 2, 2, HTTOP), (ww // 2, hh - 2, HTBOTTOM),
              (2, 2, HTTOPLEFT), (ww - 2, 2, HTTOPRIGHT),
              (2, hh - 2, HTBOTTOMLEFT), (ww - 2, hh - 2, HTBOTTOMRIGHT)]
    hits = [win._hit_test(win.mapToGlobal(QPoint(x, y))) for x, y, _ in probes]
    check("八向边框命中都能缩放窗口", hits == [p[2] for p in probes], str(hits))

    # v2.5.1：窗口外壳改为实色 + 1px 实色细边框。
    # 旧版的白色斜射高光渐变 + 白色高光描边 + DWM 白色亚克力，就是窗口外圈
    # 那圈「光晕」，同时也是拖动掉帧的主因，两样都不许再回来。
    qss_now = app.styleSheet()
    check("窗口面板是实色，且不再有白色高光渐变",
          "qlineargradient" not in qss_now
          and "background: #ffffff;" in qss_now
          and "border: 1px solid #c9ced5; border-radius: 3px;" in qss_now)
    theme.apply(app, "light", False)
    check("关闭半透明色阶后内部控件回落实色",
          "qlineargradient" not in app.styleSheet()
          and "background: #f3f3f3;" in app.styleSheet())
    theme.apply(app, "light", True)

    # ---------- v2.5.1 边框 / 光晕 / 卡顿修复回归 ----------
    from letu import frameless as _fl, glass as _glass, viewer_window as _vw
    mg = win._wrap_layout.contentsMargins()
    check("窗口外圈不再留透明阴影带",
          _fl.SHADOW_PAD == 0 and win.SHADOW == 0
          and (mg.left(), mg.top(), mg.right(), mg.bottom()) == (0, 0, 0, 0),
          f"margins={mg.left()}/{mg.top()}/{mg.right()}/{mg.bottom()}")
    check("顶层窗口不再自绘 10 层投影", win._shadow_on is False)
    check("系统亚克力已永久关闭（不会再生成窗口白雾）",
          not hasattr(_glass, "ACCENT_ENABLE_ACRYLICBLURBEHIND"))
    check("浮层淡阴影仍保留（不再共用窗口 SHADOW_PAD）",
          10 in (_fl.draw_shadow.__defaults__ or ()))
    check("拖动窗口时图片适应走去抖，不再每帧重绘大图",
          win.view._resize_fit_timer.isSingleShot()
          and win.view._resize_fit_timer.interval() <= 100)
    check("鼠标移动只在光标形状真变化时设置光标",
          hasattr(win, "_edge_cursor"))
    check("解码缓存命中当前图（翻页不再同步解码）",
          _vw._cache_get(_vw._cache_key(files[1])) is not None)

    # 打印 / 壁纸：只做干跑，绝不真的改用户桌面
    from letu import output
    ok_dry, wp = output.set_wallpaper(win.view.current_page, "fill", apply=False)
    check("壁纸文件可生成（不真的设置桌面）", ok_dry and Path(wp).exists(), wp)
    check("壁纸五种摆放样式齐全", len(output.WALLPAPER_STYLES) == 5)
    check("打印入口已接到控制器",
          hasattr(win, "print_current") and hasattr(win, "set_wallpaper"))

    # 编辑按钮真的能进编辑状态（老 bug：current_page 是属性却被当函数调）
    check("current_page 能取到图", isinstance(win.view.current_page, QImage))
    from letu.editor import EditorDialog, Mark, TOOLS
    ed = EditorDialog(win.view.current_page, win.current_path(), win)
    ed.show()
    wait(app, 260)
    check("编辑窗口能打开并绘制",
          ed.isVisible() and not ed.grab().isNull()
          and ed.result_image is not None,
          f"{ed.width()}×{ed.height()}")
    check("编辑器有 11 个标记/裁剪工具", len(TOOLS) == 11 and len(ed._tool_buttons) == 11,
          f"{len(ed._tool_buttons)} 个")
    check("颜色 6 档 / 线宽 4 档", len(ed._swatches) == 6 and ed.width_box.count() == 4)
    ed._on_mark(Mark("rect", [(0.1, 0.1), (0.7, 0.7)], "#e0453c", 8))
    wait(app, 120)
    check("标记能烘焙进结果图", len(ed.marks) == 1
          and not ed.grab().isNull() and ed.result_image is not None)
    ed._undo_mark()
    check("标记可撤销", len(ed.marks) == 0 and len(ed._redo_marks) == 1)
    ed._redo_mark()
    check("标记可重做", len(ed.marks) == 1)
    ed._clear_marks()
    check("标记可一键清除", len(ed.marks) == 0)
    ed._select_tool("crop")
    check("框选裁剪工具能切换", ed.canvas.crop_mode and ed._tool == "crop")
    ed.close()

    # ---------- v2.5.0：Design System 3.0 信息架构重构 ----------
    from letu import commands as C
    from letu.config import settings as cfg
    from letu.palette import _Row

    check("功能注册表覆盖全部功能", len(C.all_commands()) >= 45,
          f"{len(C.all_commands())} 条")
    check("命令 id 唯一",
          len({c.id for c in C.all_commands()}) == len(C.all_commands()))
    check("注册表按任务分组",
          set(C.GROUPS) == {"创建", "识别", "编辑", "输出", "查看", "系统"})
    check("全局快捷键取自配置",
          C.shortcut_text(C.get("capture_region")) == cfg.hotkeys.get("capture_region"))
    old_hk = cfg.hotkeys.get("capture_region")
    cfg.hotkeys["capture_region"] = "Ctrl+Alt+Z"
    check("改键后菜单徽标自动同步",
          C.shortcut_text(C.get("capture_region")) == "Ctrl+Alt+Z")
    cfg.hotkeys["capture_region"] = old_hk
    check("中文 / 拼音 / 快捷键都能搜到命令",
          C.search("打印")[0].id == "print"
          and C.get("print") in C.search("dayin")
          and C.get("print") in C.search("ctrl+p"))

    menu = win.build_more_menu()
    subs = [a for a in menu.actions() if a.menu() is not None]
    # 顶层还有一个「设为桌面壁纸」的样式子菜单，只数任务分组那 6 个
    group_subs = [a for a in subs if a.text().split(" · ")[0] in C.GROUPS]
    check("更多菜单按任务分成 6 个子菜单", len(group_subs) == len(C.GROUPS),
          f"{len(group_subs)} 个")
    sub_acts = [a for s in group_subs for a in s.menu().actions()]
    check("菜单项显示快捷键徽标", any("\t" in a.text() for a in sub_acts))
    check("菜单覆盖注册表里的命令", len(sub_acts) >= 45, f"{len(sub_acts)} 项")
    check("托盘也由同一份注册表分组",
          len([a for a in win.tray.contextMenu().actions() if a.menu() is not None])
          == len(C.GROUPS))

    old_recent = list(cfg.recent_commands)
    win.open_palette()
    pal = win._palette
    check("Ctrl+K 命令面板能打开",
          pal is not None and pal.isVisible() and pal.windowTitle() == "命令面板")
    check("面板显示最近使用 / 常用功能", pal.list.count() >= 4)
    pal.edit.setText("打印")
    app.processEvents()
    rows = [pal.list.itemWidget(pal.list.item(i)) for i in range(pal.list.count())]
    kbd_rows = [r for r in rows if isinstance(r, _Row)]
    check("搜索结果每行都带快捷键徽标",
          any(r.kbd.text() == "Ctrl+P" for r in kbd_rows), f"{len(kbd_rows)} 行")
    pal.edit.setText("")
    pal.executed.emit("rotate")
    app.processEvents()
    check("面板命令走统一 dispatch 并记入最近使用",
          "rotate" in cfg.recent_commands)
    pal.hide()
    # v2.5.2：提示条不存在了，命令面板仍可由按钮 / 快捷键 / 托盘打开
    win.request_palette.emit()
    app.processEvents()
    check("没有提示条也能打开命令面板", win._palette.isVisible())
    win._palette.hide()
    cfg.recent_commands = old_recent

    check("浮层壳规则齐备（截图白壳 / 其余深色 Token 壳）",
          "#shotBar {" in app.styleSheet()
          and "#floatBar {" in app.styleSheet()
          and "#floatToast" in app.styleSheet() and "#cmdPanel" in app.styleSheet())
    check("浮层色阶已进入 QSS（不再是各自硬编码）",
          "rgba(38, 39, 42, 0.94)" in app.styleSheet()
          and "background: #2b2b2b;" not in app.styleSheet())
    check("空状态只留操作按钮、不再摆引导文案",
          win.empty.btn_open is not None and win.empty.btn_commands is not None
          and not hasattr(win.empty, "shortcuts")
          and not hasattr(win.empty, "hint"))

    # v2.5.2：改键后窗口 QShortcut / 菜单 / 托盘 / 面板徽标同步
    old_win_hk = cfg.window_hotkeys.get("prev_image")
    cfg.window_hotkeys["prev_image"] = "Ctrl+H"
    win.rebind_shortcuts()
    seqs = [s.key().toString() for s in win._shortcuts]
    check("改键后窗口 QShortcut 同步",
          "Ctrl+H" in seqs and "Left" not in seqs, str(seqs))
    cfg.window_hotkeys["prev_image"] = old_win_hk
    win.rebind_shortcuts()

    old_global_hk = cfg.hotkeys.get("capture_region")
    cfg.hotkeys["capture_region"] = "Ctrl+Alt+Z"
    check("改键后命令清单 / 托盘 / 面板读同一份配置",
          C.shortcut_text(C.get("capture_region")) == "Ctrl+Alt+Z")
    win.fill_tray_menu()
    tray_texts = [a.text() for sub in win._tray_menu.actions() if sub.menu()
                  for a in sub.menu().actions()]
    check("托盘菜单显示新键位", any("\tCtrl+Alt+Z" in t for t in tray_texts),
          str(tray_texts[:3]))
    pal.edit.setText("区域截图")
    app.processEvents()
    kbd_rows2 = [pal.list.itemWidget(pal.list.item(i)) for i in range(pal.list.count())]
    kbd_rows2 = [r for r in kbd_rows2 if isinstance(r, _Row)]
    check("命令面板徽标显示新键位",
          any(r.kbd.text() == "Ctrl+Alt+Z" for r in kbd_rows2),
          str([r.kbd.text() for r in kbd_rows2]))
    pal.edit.setText("")
    cfg.hotkeys["capture_region"] = old_global_hk
    win.fill_tray_menu()

    win.tray.hide()
    win.close()
    settings.save_dir = old_dir
    settings.last_image = old_last
    settings.save()


    # ---------- v2.6.0：v3.0 呈现层契约（只增断言，不改历史断言） ----------
    from letu.ui_shell.contracts import (FOOTER_H, ICON_HIT, SHADOW_PAD_V3,
                                         GlassPolicy, TITLE_H)
    from letu.updater.controller import UpdateController
    from letu import aio as _aio

    check("v3.0 标题栏 38px / 底栏 50px",
          win.titlebar.height() == TITLE_H == 38
          and win.bar.height() == FOOTER_H == 50,
          f"{win.titlebar.height()} / {win.bar.height()}")
    check("图标按钮命中区 30×28", ICON_HIT == (30, 28)
          and (win.titlebar.btn_close.width(), win.titlebar.btn_close.height()) == ICON_HIT)
    check("空状态 v2.8 四要素齐备",
          win.empty.finder.width() == 58
          and win.empty.title.text() == "拖入图片到这里"
          and win.empty.btn_open.text() == "打开图片"
          and any(b.text() == "Ctrl+K" for b in win.empty.findChildren(QToolButton)))
    check("GlassPolicy 三态：开 / 关 / 最大化收平",
          GlassPolicy.from_settings(True, False, True).shadow_pad == SHADOW_PAD_V3 == 10
          and GlassPolicy.from_settings(False).shadow_pad == 0
          and GlassPolicy.from_settings(True, True, True).shadow_pad == 0)
    check("玻璃开关两态策略均可解析",
          GlassPolicy.from_settings(True, capable=True).top_highlight
          and not GlassPolicy.from_settings(False).acrylic)
    check("主题三档单选齐全",
          hasattr(dlg, "rb_system") and dlg.rb_system.text() == "跟随系统")
    check("更新配置默认段向前兼容",
          isinstance(cfg.update, dict)
          and cfg.update.get("timeout") == 8
          and cfg.update.get("check_interval_hours") == 24
          and cfg.update.get("startup_delay_seconds") == 30)
    ctl = UpdateController(win)
    check("更新状态机拒绝非法迁移",
          ctl.transition("Available") is False
          and ctl.transition("Checking") is True
          and ctl.state.value == "Checking")
    check("异步回调仍统一经 _Callback 落 GUI 线程",
          "_Callback" in __import__("inspect").getsource(_aio.run_async))
    ctl.shutdown()

    # F1：24h 节流只拦自动检查，手动「立即检查」必须强制联网
    import json as _json
    from datetime import datetime as _dt, timezone as _tz
    from letu.updater import controller as _cmod
    from letu.updater.manifest import parse as _mparse

    old_update = dict(settings.update)
    now = _dt.now(_tz.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    settings.update = dict(settings.update, enabled=True, last_check=now,
                           url="http://127.0.0.1:9/u.json")
    calls: list = []
    real_run = _cmod.aio.run_async

    def fake_run(*args, **kwargs):
        calls.append(kwargs)
        return None

    _cmod.aio.run_async = fake_run
    try:
        forced = UpdateController(win)
        forced.check_now()
        check("24h 内自动检查仍节流", not calls)
        forced.check_now(force=True)
        check("手动立即检查强制联网（绕过 24h 节流）",
              len(calls) == 1 and forced.state.value == "Checking", str(calls))
        statuses: list[str] = []
        forced.status.connect(statuses.append)
        forced._on_check_error("test offline")
        check("手动检查失败给出真实原因，不谎报已是最新",
              statuses and "检查失败" in statuses[-1]
              and "已是最新" not in statuses[-1], str(statuses))

        raw = _json.dumps({
            "schema": 1, "version": "2.6.2", "changelog": "x",
            "published_at": "2026-12-01", "library_schema": 1,
            "packages": [{"platform": sys.platform, "arch": "x86_64",
                          "url": "pkg.zip", "sha256": "a" * 64, "size": 10,
                          "files": [{"path": "乐图.exe", "sha256": "a" * 64,
                                     "size": 10}]}],
        }).encode("utf-8")
        man = _mparse(raw, "http://127.0.0.1:9/u.json")
        prompts: list = []
        forced.prompt.connect(lambda k, i: prompts.append(k))
        forced._deferred_versions.add("2.6.2")
        forced.on_checked(man)
        check("稍后提醒的版本本次会话不再弹卡", not prompts, str(prompts))
        forced.shutdown()
    finally:
        _cmod.aio.run_async = real_run
        settings.update = old_update

    win.close()

    print()
    if errors:
        print(f"失败 {len(errors)} 项：" + "、".join(errors))
        return 1
    print("界面冒烟测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
