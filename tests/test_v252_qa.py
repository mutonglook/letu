"""v2.5.2 独立 QA 验收断言（与工程师自测互不复用）。

本文件刻意不调用 tests/test_bugfix_regressions.py / test_ui_smoke.py 里的断言，
而是从「公开契约 + 可观察行为」重新设计用例：
    1. _should_async 的判定真值表（小图 / 大像素 / 大文件 / 外部转换器）
    2. open_path 受理耗时、_load_gen 竞态丢弃、坏图有限递归跳过
    3. 提示条控件 / 文案 / QSS 选择器彻底消失
    4. 窗口键位持久化、QShortcut 真实触发、冲突 / 非法组合被拒
    5. 截图按钮一键 dispatch 到 capture_region，并经同一信号出口
    6. 实色细边框未回退（无亚克力 / 无自绘投影 / #panel 无渐变）

跑法：python tests/test_v252_qa.py
"""
from __future__ import annotations

import inspect
import re
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QKeySequence  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QDialog, QLabel,  # noqa: E402
                               QMessageBox, QToolButton, QWidget)

PASSED: list[str] = []
FAILED: list[str] = []
TMP = Path(tempfile.mkdtemp(prefix="letu_qa_v252_"))


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'✓' if cond else '✗'} {name}" + (f"  {detail}" if detail else ""))
    (PASSED if cond else FAILED).append(name)


def wait(app: QApplication, ms: int) -> None:
    t0 = time.time()
    while (time.time() - t0) * 1000 < ms:
        app.processEvents()
        time.sleep(0.006)


def section(name: str, fn) -> None:
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        check(f"{name} 执行过程无异常", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()


def png(path: Path, w: int = 80, h: int = 60) -> Path:
    im = QImage(w, h, QImage.Format.Format_RGB32)
    im.fill(QColor("#2b5f8a"))
    im.save(str(path))
    return path


def padded_png(name: str) -> Path:
    """文件头是合法 PNG、体积 >1MB：用来稳定触发按字节判定的异步分支。"""
    p = TMP / name
    png(p)
    p.write_bytes(p.read_bytes() + b"\0" * (1024 * 1024 + 64))
    return p


class FakeResult:
    """替代 formats.load 的返回值；只提供 _apply_open_result 读到的字段。"""

    def __init__(self, path: Path, w: int = 80, h: int = 60):
        im = QImage(w, h, QImage.Format.Format_RGB32)
        im.fill(QColor("#4a90d9"))
        self.image = im
        self.pages = [im]
        self.format = "PNG"
        self.page_count = 1
        self.path = path


# ---------------------------------------------------------------------------
# 1) 异步解码判定真值表
# ---------------------------------------------------------------------------
def test_should_async() -> None:
    from letu import viewer_window as vw

    small = png(TMP / "qa_small.png")
    big_dim = png(TMP / "qa_bigdim.png", 2600, 2400)   # 6.24 MP，文件本身很小
    big_bytes = padded_png("qa_bigbytes.png")
    pdf = TMP / "qa_fake.pdf"
    dwg = TMP / "qa_fake.dwg"
    pdf.write_bytes(b"%PDF-1.7\n" + b"\0" * (1024 * 1024 + 64))
    dwg.write_bytes(b"AC1015\n" + b"\0" * (1024 * 1024 + 64))

    check("阈值常量符合设计（1MiB / 6MP）",
          vw.ASYNC_LOAD_BYTES == 1024 * 1024
          and vw.ASYNC_LOAD_PIXELS == 6_000_000)
    check("小图保持同步解码契约", not vw._should_async(small))
    check("大像素图走后台解码", vw._should_async(big_dim),
          f"QImageReader 头读到 {big_dim.stat().st_size} B 的文件")
    check("大文件（低于像素阈值）也走后台", vw._should_async(big_bytes))
    check("PDF / DWG 外部转换器绝不进线程池",
          not vw._should_async(pdf) and not vw._should_async(dwg))


# ---------------------------------------------------------------------------
# 2) open_path 受理耗时 / 竞态代号 / 坏图有限递归
# ---------------------------------------------------------------------------
def test_async_open_race_and_bad_skip() -> None:
    from letu import viewer_window as vw
    from letu.viewer_window import ViewerWindow

    win = ViewerWindow()
    real_run_async, real_prefetch = vw.run_async, vw._prefetch
    captured: list[tuple] = []

    def fake_run_async(fn, on_done=None, on_error=None, **kwargs):
        # lambda p=path: formats.load(path) 把目标文件放在默认参数里
        targets = [v for v in (fn.__defaults__ or ()) if isinstance(v, Path)]
        captured.append((on_done, on_error, targets[0] if targets else None))
        return None

    vw.run_async = fake_run_async          # 回调改为手工、按可控顺序触发
    vw._prefetch = lambda paths: None      # 排除预取对 captured 的干扰
    try:
        # --- 受理耗时 ---
        big1 = padded_png("qa_async_1.png")
        t0 = time.perf_counter()
        accepted = win.open_path(big1)      # 不显式传 async_load，验证自动判定
        elapsed = (time.perf_counter() - t0) * 1000
        check("大图 open_path 立即受理（<20ms）",
              accepted and elapsed < 20 and len(captured) == 1,
              f"{elapsed:.2f} ms, 提交任务 {len(captured)} 个")
        check("解码中状态先于画面出现", "解码中" in win.titlebar.meta.text(),
              win.titlebar.meta.text())
        check("受理阶段画面仍是空状态", win.stack.currentWidget() is win.empty)

        captured.pop(0)[0](FakeResult(big1))
        check("回调落地后切到画布", win.view.path == big1
              and win.stack.currentWidget() is win.view, str(win.view.path))

        # --- _load_gen 竞态：旧 done / 旧 error 都必须被丢弃 ---
        big2 = padded_png("qa_async_2.png")
        big3 = padded_png("qa_async_3.png")
        gen0 = win._load_gen
        win.open_path(big2)
        win.open_path(big3)
        check("每次新请求都递增代号", win._load_gen == gen0 + 2,
              f"{gen0} → {win._load_gen}")
        stale_done = captured.pop(0)[0]
        stale_done(FakeResult(big2))
        check("过期成功回调不得覆盖新图", win.view.path == big1, str(win.view.path))
        fresh_done = captured.pop(0)[0]
        fresh_done(FakeResult(big3))
        check("最新回调正常落地", win.view.path == big3, str(win.view.path))

        big4 = padded_png("qa_async_4.png")
        big5 = padded_png("qa_async_5.png")
        win.open_path(big4)
        win.open_path(big5)
        captured.pop(0)[1]("过期的错误")
        check("过期失败回调也被丢弃（不弹错、不换图）",
              win.view.path == big3 and "打不开" not in win.titlebar.meta.text(),
              win.titlebar.meta.text())
        captured.pop(0)[0](FakeResult(big5))

        # --- 坏图自动跳过：回调里继续找，tried 保证有限次 ---
        bad1 = TMP / "qa_bad1.png"
        bad2 = TMP / "qa_bad2.png"
        good = padded_png("qa_good.png")
        for p in (bad1, bad2):
            p.write_bytes(b"this is not a png" + b"\0" * (1024 * 1024 + 64))
        win.files = [bad1, bad2, good]
        win.folder = bad1.parent
        win.index = 0
        captured.clear()
        win._step_file(1)               # 真实 ← → 入口会带上 tried 集合
        check("坏图先被异步受理而不是同步报错", len(captured) == 1,
              f"{len(captured)} 个任务")
        tried_paths: list[Path] = []
        while captured and len(tried_paths) < 5:
            done, err, target = captured.pop(0)
            if target == good:
                done(FakeResult(good))
                break
            tried_paths.append(target)
            err("坏图")
        check("坏图依次跳过且在好图处收敛",
              win.view.path == good and len(tried_paths) <= 2,
              f"跳过 {[p.name for p in tried_paths]} / 落到 {win.view.path}")

        win.files = [bad1, bad2]
        win.index = 0
        captured.clear()
        win._step_file(1)
        invoked = 0
        while captured and invoked < 5:
            captured.pop(0)[1]("整目录都坏")
            invoked += 1
        check("整目录皆坏时收敛并给出明确文案",
              not captured and invoked <= 2
              and win.titlebar.meta.text() == "目录里没有能打开的图片",
              f"回调 {invoked} 次 / 剩余 {len(captured)} 个任务 / "
              f"{win.titlebar.meta.text()}")
    finally:
        vw.run_async = real_run_async
        vw._prefetch = real_prefetch
        win.close()


# ---------------------------------------------------------------------------
# 3) 提示条彻底移除
# ---------------------------------------------------------------------------
def test_hint_bar_removed() -> None:
    from letu import theme, viewer_window as vw
    from letu.viewer_window import ViewerWindow

    app = QApplication.instance()
    theme.apply(app, "light")
    win = ViewerWindow()
    try:
        hint_widgets = [w for w in win.findChildren(QWidget)
                        if w.objectName() in ("hintBar", "hintText", "hintLink")]
        check("ViewerWindow 里没有任何提示条控件", not hint_widgets,
              str([w.objectName() for w in hint_widgets]))
        check("_HintBar 类已从模块删除", getattr(vw, "_HintBar", None) is None)
        check("空状态没有 shortcuts / hint 属性",
              not hasattr(win.empty, "shortcuts") and not hasattr(win.empty, "hint"))
        empty_text = " ".join(lb.text() for lb in win.empty.findChildren(QLabel))
        check("空状态文案不含引导快捷键与拖拽提示",
              "Ctrl+K" not in empty_text and "拖入图片" not in empty_text,
              empty_text)
        qss = app.styleSheet()
        # 只算真正的选择器规则；注释里出现「#emptyHint 不再使用」不算残留
        dead_tokens = re.findall(r"#(?:hintBar|hintText|hintLink|emptyHint)\s*[{:]", qss)
        check("QSS 中不再留提示条死样式", not dead_tokens, str(dead_tokens))
        check("命令面板仍保留键盘说明（没有连功能一起删）",
              "#cmdPanel" in qss and win.btn_capture.toolTip().strip() != "")
    finally:
        win.close()


# ---------------------------------------------------------------------------
# 4) 窗口快捷键：持久化 / 真正生效 / 冲突与非法输入
# ---------------------------------------------------------------------------
def test_window_hotkeys() -> None:
    from letu import config as cfgmod
    from letu.config import DEFAULT_WINDOW_HOTKEYS, settings
    from letu.settings_dialog import SettingsDialog
    from letu.ui import MainWindow

    old_config = cfgmod.CONFIG_FILE
    cfgmod.CONFIG_FILE = TMP / "qa_settings.json"
    old_global, old_window = dict(settings.hotkeys), dict(settings.window_hotkeys)
    mw = None
    try:
        # --- save → load 往返 ---
        settings.window_hotkeys["prev_image"] = "Ctrl+H"
        settings.save()
        reloaded = cfgmod.Settings.load()
        check("window_hotkeys 写盘后重新加载仍保留",
              reloaded.window_hotkeys.get("prev_image") == "Ctrl+H",
              str(reloaded.window_hotkeys.get("prev_image")))
        check("默认表 / 标签表覆盖同一批动作",
              set(DEFAULT_WINDOW_HOTKEYS).issubset(set(reloaded.window_hotkeys)))

        # --- _on_hotkeys_changed → QShortcut 真正绑定 ---
        settings.window_hotkeys["prev_image"] = "Ctrl+J"
        mw = MainWindow()
        mw._on_hotkeys_changed()
        shortcuts = [s for s in mw._shortcuts
                     if s.property("command") == "prev_image"]
        check("改键后只有一条 prev_image 快捷键且键位是新的",
              len(shortcuts) == 1
              and shortcuts[0].key().toString() == "Ctrl+J"
              and shortcuts[0].isEnabled(),
              str([s.key().toString() for s in shortcuts]))
        check("旧键位不再绑定",
              all(s.key().toString() != "Ctrl+H" for s in mw._shortcuts))
        fired: list[str] = []
        shortcuts[0].activated.connect(lambda: fired.append("activated"))
        shortcuts[0].activated.emit()
        check("新 QShortcut 的 activated 链路可用", fired == ["activated"], str(fired))
        mw.show()
        mw.activateWindow()
        wait(QApplication.instance(), 120)
        fired.clear()
        QTest.keyClick(mw, Qt.Key.Key_J, Qt.KeyboardModifier.ControlModifier)
        wait(QApplication.instance(), 120)
        check("真实 Ctrl+J 按键能触发新键位", bool(fired), str(fired))

        # --- 冲突 / 非法输入被拒 ---
        dlg = SettingsDialog()
        real_warn = QMessageBox.warning
        warns: list[str] = []
        QMessageBox.warning = staticmethod(
            lambda *a, **k: warns.append(str(a[2]) if len(a) > 2 else ""))
        try:
            dlg._win_hk_edits["next_image"].setText("Ctrl+Shift+N")
            dlg._win_hk_edits["next_image_alt"].setText("Ctrl+Shift+N")
            ok = dlg._apply_hotkeys()
            check("窗口内同组重复键被拒并提示", not ok and "重复" in warns[-1],
                  str(warns[-1:]))

            warns.clear()
            dlg._win_hk_edits["next_image_alt"].setText("Space")
            dlg._hk_edits["capture_region"].setText("Ctrl+H")
            dlg._win_hk_edits["prev_image"].setText("Ctrl+H")
            ok = dlg._apply_hotkeys()
            check("全局与窗口跨组冲突也被拒", not ok and "重复" in warns[-1],
                  str(warns[-1:]))

            warns.clear()
            dlg._hk_edits["capture_region"].setText("Ctrl+Alt+A")
            dlg._win_hk_edits["prev_image"].setText("Left")
            dlg._win_hk_edits["next_image"].setText("Ctrl+A, B")
            ok = dlg._apply_hotkeys()
            check("窗口内多段 / 非法组合被拒", not ok and "无法识别" in warns[-1],
                  str(warns[-1:]))

            warns.clear()
            dlg._win_hk_edits["next_image"].setText("Right")
            dlg._hk_edits["capture_region"].setText("A")
            ok = dlg._apply_hotkeys()
            check("全局单键（无修饰键）被拒", not ok and "无法识别" in warns[-1],
                  str(warns[-1:]))

            warns.clear()
            dlg._hk_edits["capture_region"].setText("Ctrl+Alt+A")
            dlg._win_hk_edits["next_image"].setText("F5")   # 与幻灯片冲突
            dlg.accept()
            check("冲突时 accept 不会偷偷关闭设置窗",
                  dlg.result() != QDialog.DialogCode.Accepted
                  and bool(warns), str(warns[-1:]))
            check("校验失败没有污染已保存的键位",
                  settings.window_hotkeys.get("prev_image") == "Ctrl+J"
                  and settings.hotkeys.get("capture_region")
                  == old_global.get("capture_region"),
                  f"window={settings.window_hotkeys.get('prev_image')} "
                  f"global={settings.hotkeys.get('capture_region')}")
        finally:
            QMessageBox.warning = real_warn
            dlg.close()
    finally:
        if mw is not None:
            mw.tray.hide()
            mw.close()
        settings.hotkeys.clear()
        settings.hotkeys.update(old_global)
        settings.window_hotkeys.clear()
        settings.window_hotkeys.update(old_window)
        cfgmod.CONFIG_FILE = old_config


# ---------------------------------------------------------------------------
# 5) 截图按钮一键直达
# ---------------------------------------------------------------------------
def test_capture_button() -> None:
    from letu.viewer_window import ViewerWindow

    win = ViewerWindow()
    win.open_path(png(TMP / "qa_capture.png"))   # 有图时工具条才常驻可见
    win.show()
    QApplication.instance().processEvents()
    try:
        btn = win.btn_capture
        check("截图按钮是底栏常驻按钮",
              isinstance(btn, QToolButton) and btn.isVisible()
              and btn in win.visible_tool_buttons())
        check("截图按钮使用 sq 图标且提示一键区域截图",
              btn.property("glyph") == "sq" and "区域截图" in btn.toolTip(),
              btn.toolTip())
        seen: list[str] = []
        real_dispatch = win.dispatch_command
        win.dispatch_command = seen.append
        try:
            QTest.mouseClick(btn, Qt.MouseButton.LeftButton)
            QApplication.instance().processEvents()
        finally:
            win.dispatch_command = real_dispatch
        check("点击只发一条 capture_region，不再弹模式菜单",
              seen == ["capture_region"], str(seen))
        signals: list[bool] = []
        win.request_capture.connect(lambda: signals.append(True))
        win.dispatch_command("capture_region")
        check("capture_region 与全局热键共用 request_capture 出口",
              signals == [True], str(signals))
    finally:
        win.close()


# ---------------------------------------------------------------------------
# 6) v2.5.1 实色细边框未回退
# ---------------------------------------------------------------------------
def test_border_not_regressed() -> None:
    from letu import frameless, glass, theme, viewer_window as vw

    app = QApplication.instance()
    theme.apply(app, "light", True)
    check("系统亚克力常量不存在",
          not hasattr(glass, "ACCENT_ENABLE_ACRYLICBLURBEHIND")
          and glass.ACCENT_DISABLED == 0)
    fn_src = inspect.getsource(glass.set_acrylic)
    check("set_acrylic 只发 ACCENT_DISABLED，不再开启模糊",
          "ACCENT_DISABLED" in fn_src and "ACCENT_ENABLE" not in fn_src
          and "0x70F4F5F7" not in fn_src)
    vw_src = (ROOT / "letu" / "viewer_window.py").read_text("utf-8")
    fl_src = (ROOT / "letu" / "frameless.py").read_text("utf-8")
    check("顶层看图窗口不再自绘投影",
          "draw_shadow" not in vw_src and "self.draw_shadow" not in fl_src
          and frameless.SHADOW_PAD == 0)
    qss = app.styleSheet()
    panel = qss.split("#panel {", 1)[1].split("}", 1)[0]
    check("#panel 是实色 + 1px 实色细边框 + 8px 圆角",
          "qlineargradient" not in panel and "background: #ffffff;" in panel
          and "border: 1px solid #c9ced5;" in panel
          and "border-radius: 8px;" in panel, panel.strip()[:120])
    check("主题里没有提示条 / 渐变光晕死样式",
          not re.findall(r"#(?:hintBar|hintText|hintLink|emptyHint)\s*[{:]", qss))
    # v2.6.0：上述 v2.5.2 亚克力断言已被 v3.0 Q2 决策废止，仅作为兼容常量守护；
    # 新增三态契约断言，真正守护"玻璃开 / 关 / 最大化收平"。
    from letu.ui_shell.contracts import GlassPolicy
    on = GlassPolicy.from_settings(True, False, True)
    off = GlassPolicy.from_settings(False, False, True)
    full = GlassPolicy.from_settings(True, True, True)
    check("GlassPolicy 开：亚克力 + 10px + alpha14 + 顶部高光",
          on.acrylic and on.shadow_pad == 10 and on.peak_alpha == 14
          and on.top_highlight)
    check("GlassPolicy 关：全实色、无阴影",
          not off.acrylic and off.shadow_pad == 0 and not off.top_highlight)
    check("GlassPolicy 最大化：收平留白与阴影",
          full.shadow_pad == 0 and not full.top_highlight)


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    section("异步解码判定", test_should_async)
    section("异步受理 / 竞态 / 坏图", test_async_open_race_and_bad_skip)
    section("提示条移除", test_hint_bar_removed)
    section("窗口快捷键", test_window_hotkeys)
    section("截图按钮", test_capture_button)
    section("边框防回退", test_border_not_regressed)
    print(f"\n独立 QA 断言：通过 {len(PASSED)} / 失败 {len(FAILED)}")
    if FAILED:
        print("失败项：" + "、".join(FAILED))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
