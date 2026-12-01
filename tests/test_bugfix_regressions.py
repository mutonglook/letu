"""全量自查后新增的回归测试（v2.4.1）。

跑法：python tests/test_bugfix_regressions.py
每条都守着一个已确认、且原测试覆盖不到的真实故障；改动涉及 GUI 的用例
一律离屏/短生命周期窗口，不真的改用户桌面、注册表或系统设置。
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEvent, QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QKeyEvent  # noqa: E402
from PySide6.QtNetwork import QLocalServer  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

errors: list[str] = []


def check(name: str, cond: bool, detail: str = ""):
    print(f"{'✓' if cond else '✗'} {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        errors.append(name)


def wait(app: QApplication, ms: int):
    t0 = time.time()
    while (time.time() - t0) * 1000 < ms:
        app.processEvents()
        time.sleep(0.006)


def solid(w: int, h: int, color: str) -> QImage:
    im = QImage(w, h, QImage.Format.Format_RGB32)
    im.fill(QColor(color))
    return im


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    from letu import dictionary, output, theme, translate as tr
    from letu import config as cfgmod
    from letu import library, ocr
    from letu.config import settings
    from letu.hotkey import HotkeyManager
    from letu.settings_dialog import HotkeyEdit
    from letu.viewer import ImageView

    theme.apply(app, "light")
    tmp = Path(tempfile.mkdtemp(prefix="letu_bugfix_"))

    # 1) 词典翻译兜底：Translator 是门面，没有 translate_one()
    class _Result:
        text = "你好"

    class _FakeTranslator:
        def translate(self, text, src=None, tgt=None):
            return _Result()

    real_translator = tr.Translator
    tr.Translator = _FakeTranslator
    try:
        e = dictionary._translate_fallback("hello")
        check("词典翻译兜底不再抛 AttributeError",
              e.translation == "你好" and "失败" not in (e.note or ""),
              f"{e.translation} / {e.note}")
    finally:
        tr.Translator = real_translator
    check("Translator 门面确实没有 translate_one",
          not hasattr(real_translator, "translate_one"))

    # 2) 单实例：不带参数再启动一次，也要真的把主窗口唤出来
    import main as app_main
    test_ipc = f"LeTu-bugfix-ipc-{Path(tempfile.mkdtemp()).name}"
    real_ipc = app_main.IPC_NAME
    app_main.IPC_NAME = test_ipc
    server = QLocalServer()
    QLocalServer.removeServer(test_ipc)
    shown: list[int] = []

    class _Win:
        def open_path(self, p):
            shown.append(2)

        def show_main(self):
            shown.append(1)

    win = _Win()
    server.listen(test_ipc)

    def _accept():
        c = server.nextPendingConnection()
        if c is None:
            return
        state = {"done": False}

        def _read():
            if state["done"] or not c.bytesAvailable():
                return
            state["done"] = True
            app_main._read_ipc(c, win)

        c.readyRead.connect(_read)
        c.disconnected.connect(_read)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, _read)

    server.newConnection.connect(_accept)
    app_main._forward_to_running([])
    wait(app, 400)
    check("无参数再启动会唤醒已运行实例", shown == [1], str(shown))
    server.close()
    app_main.IPC_NAME = real_ipc

    # 3) 划词「完整翻译」结果窗必须由主窗口保活
    from letu.selection import SelectionPopup, TextResultWindow
    from letu import ui as ui_mod
    from letu.ui import MainWindow

    old_last = settings.last_image
    settings.last_image = ""
    mw = MainWindow()          # 不 show，避免测试期间弹窗打扰
    popup = SelectionPopup("hello")
    got: list[tuple[str, str]] = []
    popup.fullTextRequested.connect(lambda a, b: got.append((a, b)))
    popup._open_full()
    check("完整翻译改为发信号而非自生自灭窗口", got == [("hello", "（翻译中…）")], str(got))
    mw.open_full_translation("hello", "你好")
    kept = [w for w in mw._pending_windows if isinstance(w, TextResultWindow)]
    check("结果窗被主窗口持有且可见", bool(kept) and kept[0].isVisible())
    for w in kept:
        w.close()
    popup.close()

    # 4) 多页文件：→ 先翻页，翻到最后一页才换下一个文件
    good = tmp / "a_good.png"
    solid(320, 240, "#3366aa").save(str(good))
    mw.open_path(good)
    mw.view.set_pages([solid(320, 240, "#3366aa"), solid(320, 240, "#aa5533")], good)
    mw.files, mw.index = [good], 0
    mw.next()
    check("→ 先翻多页文件的下一页", mw.view.page_index == 1,
          f"page_index={mw.view.page_index}")
    check("页码与文件序号不再互相覆盖", "第 2 / 2 页" in mw.titlebar.info.text(),
          mw.titlebar.info.text())
    mw.view.prev_page()
    mw.view.next_page()

    # 5) 损坏图片不会把 ← → 卡死
    bad = tmp / "b_bad.png"
    bad.write_bytes(b"not a png at all")
    mw2 = MainWindow()
    mw2.open_path(good)
    check("坏图与好图都在目录索引里", len(mw2.files) == 2, str(len(mw2.files)))
    mw2.next()
    check("翻页自动跳过打不开的文件", mw2.titlebar.title.text() == "a_good.png",
          mw2.titlebar.title.text())
    mw2.close()

    # 6) 换文件清旋转；输出图跟着旋转走
    v = ImageView()
    v.resize(420, 320)
    v.show()
    wait(app, 80)
    v.set_pages([solid(320, 200, "#3366aa")], good)
    v.rotate(90)
    di = v.displayed_image()
    check("旋转后输出图方向同步", v.has_transform() and di is not None
          and (di.width(), di.height()) == (200, 320),
          f"{(di.width(), di.height()) if di else None}")
    v.set_pages([solid(320, 200, "#22aa66")], good)
    check("换文件不再继承上一张的旋转", not v.has_transform() and v.page_index == 0)
    v.close()

    # 7) 编辑器「取消」不得替换主窗口图片
    calls: list[QImage] = []
    mw.show_image = lambda img: calls.append(img)     # type: ignore[assignment]

    class _FakeEditor:
        code = QDialog.DialogCode.Rejected

        def __init__(self, img, path, parent):
            self.result_image = img

        def exec(self):
            return self.code

    real_editor = ui_mod.EditorDialog
    ui_mod.EditorDialog = _FakeEditor
    try:
        mw.edit_current()
        check("取消编辑器不会覆盖当前图片", not calls, f"{len(calls)} 次")
        _FakeEditor.code = QDialog.DialogCode.Accepted
        mw.edit_current()
        check("确认编辑器仍会应用结果", len(calls) == 1, f"{len(calls)} 次")
    finally:
        ui_mod.EditorDialog = real_editor
    del mw.show_image

    # 8) 内存图（编辑结果）必须切断磁盘文件关联
    mw3 = MainWindow()
    mw3.open_path(good)
    res_img = solid(64, 48, "#ee3344")
    mw3.show_image(res_img)
    out = mw3._output_image()
    check("编辑结果不再被原文件覆盖", mw3.current_path() is None
          and out is not None and (out.width(), out.height()) == (64, 48),
          f"path={mw3.current_path()} size={(out.width(), out.height()) if out else None}")
    mw3.close()

    # 8b) 编辑器：大图裁剪换算回原图像素；旋转 / 镜像时标记跟着内容走
    from letu.editor import EditorDialog, Mark
    big = solid(4000, 3000, "#3366aa")
    ed = EditorDialog(big)
    check("大图编辑器只显示缩放预览", ed.canvas.image.width() == 2200,
          str(ed.canvas.image.width()))
    ed._on_crop(QRect(0, 0, 1100, 825))
    check("框选裁剪按原图尺寸换算", ed.params.crop == (0, 0, 2000, 1500),
          str(ed.params.crop))
    ed._reset_crop()
    ed._on_mark(Mark("rect", [(0.25, 0.25), (0.75, 0.75)], "#e0453c", 4))
    for _i in range(4):
        ed._rotate(90)
    round_trip = [tuple(p) for p in ed.marks[0].pts]
    check("旋转四次后标记回到原处", all(abs(a - b) < 0.02
          for p, q in zip(round_trip, [(0.25, 0.25), (0.75, 0.75)])
          for a, b in zip(p, q)), str(round_trip))
    ed.close()

    # 9) 朗读：停止要作废在途任务；SAPI 兜底念原文；SSML pitch 合法
    from letu.translate import (_sapi_script, sapi_ssml, stop_speaking)
    g0 = tr._SPEAK_GEN
    stop_speaking()
    check("停止朗读会递增代号，拦截在途合成", tr._SPEAK_GEN > g0)
    script = _sapi_script("x.xml", "p.txt", "zh-CN", 0, 100)
    check("SAPI 兜底不再朗读整段 SSML", "$s.Speak($p)" in script
          and "$s.Speak($x)" not in script)
    check("SSML pitch 用 SAPI 支持的 +2st", 'pitch="+2st"' in sapi_ssml("测试", "zh-CN", 0))

    # 10) OCR 缓存不能只哈希前 4096 字节
    a = solid(1200, 40, "#ffffff")
    b = QImage(a)
    b.setPixelColor(600, 30, QColor("#000000"))
    engine = ocr.RapidOCREngine()
    ka, kb = engine._cache_key(a, "ch"), engine._cache_key(b, "ch")
    check("同一尺寸不同内容不会命中同一 OCR 缓存", ka is not None
          and kb is not None and ka != kb)

    # 11) 全局快捷键重复组合只尝试一次
    hk = HotkeyManager()

    class _DummyUser32:
        def __init__(self):
            self.calls = 0

        def RegisterHotKey(self, *args):
            self.calls += 1
            return True

        def UnregisterHotKey(self, *args):
            return True

    dummy = _DummyUser32()
    hk._user32 = dummy
    r1 = hk.register("capture_region", "Ctrl+Alt+A")
    n1 = dummy.calls
    r2 = hk.register("ocr_screen", "Ctrl+Alt+A")
    check("重复组合直接拒绝，不再空转 1024 个 id",
          r1 and not r2 and dummy.calls == n1, f"calls={dummy.calls}")
    hk.unregister_all()

    # 12) 设置页能录入 Win 组合
    ed = HotkeyEdit("Ctrl+Alt+A")
    ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A,
                   Qt.KeyboardModifier.MetaModifier | Qt.KeyboardModifier.ControlModifier)
    ed.keyPressEvent(ev)
    check("快捷键录入支持 Win 修饰键", "WIN" in ed.text().upper(), ed.text())

    # 13) 壁纸每次用新文件名，Windows 才会重新读取
    p1 = output.prepare_wallpaper(solid(64, 48, "#112233"))[1]
    p2 = output.prepare_wallpaper(solid(64, 48, "#445566"))[1]
    check("换图片 / 换样式时壁纸路径会变",
          p1 != p2 and Path(p1).exists() and Path(p2).exists())

    # 14) 批量改名返回真正落盘的名字，失败不计入成功
    two = []
    for i in (1, 2):
        p = tmp / f"src_{i}.png"
        solid(20, 20, "#3366aa").save(str(p))
        two.append(p)
    done = library.batch_rename(two, "SAME", 1, dry_run=False)
    check("批量改名返回实际文件名", len(done) == 2
          and done[0][1].name == "SAME.png"
          and done[1][1].name == "SAME(1).png"
          and done[1][1].exists(), str([p[1].name for p in done]))

    # 15) 配置字段类型损坏时仍能安全启动
    broken = tmp / "settings.json"
    broken.write_text(json.dumps({
        "viewer": "broken", "hotkeys": [], "translate": {"timeout": "oops"},
        "theme": 123, "glass": "yes", "keep_history": True, "recent_dirs": {},
    }), "utf-8")
    real_cfg = cfgmod.CONFIG_FILE
    cfgmod.CONFIG_FILE = broken
    try:
        loaded = cfgmod.Settings.load()
        check("损坏字段被挡回默认值", isinstance(loaded.viewer, dict)
              and isinstance(loaded.hotkeys, dict)
              and loaded.translate["timeout"] == 12
              and loaded.theme == "light" and loaded.glass is True
              and isinstance(loaded.keep_history, int)
              and isinstance(loaded.recent_dirs, list))
    finally:
        cfgmod.CONFIG_FILE = real_cfg

    # 16) 多屏负坐标：全屏截图选区留在浮层本地坐标系；选区浮窗发全局坐标
    from letu.capture import CaptureOverlay
    from letu.scrollcap import RegionPicker
    ov = CaptureOverlay("full", 0)
    check("全屏截图选区从 (0,0) 起算", ov._sel.topLeft() == QPoint(0, 0),
          str(ov._sel.getRect()))
    ov.close()
    picker = RegionPicker()
    picker._gb.logical_rect = QRect(-1920, -200, 1920, 1080)
    picker._sel = QRect(100, 150, 240, 120)
    picked: list[QRect] = []
    picker.picked.connect(picked.append)
    picker.mouseReleaseEvent(None)
    check("滚动截图选区换算成全局坐标", bool(picked)
          and picked[0].topLeft() == QPoint(-1820, -50), str(picked))
    picker.close()

    # 17) v2.5.2：首次打开大图不阻塞 GUI；快速翻页丢弃过期回调
    from letu import formats as fmt_mod

    slow = tmp / "c_slow.png"
    slow2 = tmp / "e_slow2.png"
    fast = tmp / "f_fast.png"
    for p in (slow, slow2, fast):
        solid(80, 60, "#112233").save(str(p))
    real_load = fmt_mod.load

    def slow_load(p, *a, **k):
        # 只拖慢"大图"，模拟 PIL 解码 4000px 的耗时
        time.sleep(0.32 if "slow" in Path(p).name else 0.04)
        return real_load(p, *a, **k)

    fmt_mod.load = slow_load
    try:
        t0 = time.perf_counter()
        accepted = mw.open_path(slow, async_load=True)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        check("首次打开大图不阻塞 GUI 线程", accepted and elapsed_ms < 150,
              f"{elapsed_ms:.0f} ms")
        check("加载中有轻量状态反馈", "解码中" in mw.titlebar.meta.text(),
              mw.titlebar.meta.text())
        wait(app, 800)
        check("异步解码结果最终落到画布", mw.view.path == slow
              and mw.stack.currentWidget() is mw.view, str(mw.view.path))
        # 先发慢任务，紧接着翻到快图：慢任务的回调必须被代号挡掉
        mw.open_path(slow2, async_load=True)
        mw.open_path(fast, async_load=True)
        wait(app, 800)
        check("快速翻页的旧解码结果不会覆盖新图", mw.view.path == fast,
              str(mw.view.path))
    finally:
        fmt_mod.load = real_load

    # 18) v2.5.2：设置页「确定」提交待应用改键，并同步到窗口 QShortcut
    from letu.settings_dialog import SettingsDialog

    dlg = SettingsDialog()
    old_g = settings.hotkeys.get("capture_region")
    old_w = settings.window_hotkeys.get("next_image")
    dlg._hk_edits["capture_region"].setText("Ctrl+Alt+Z")
    dlg._win_hk_edits["next_image"].setText("Ctrl+Shift+N")
    dlg.accept()
    check("确定会提交未点应用的改键",
          settings.hotkeys.get("capture_region") == "Ctrl+Alt+Z"
          and settings.window_hotkeys.get("next_image") == "Ctrl+Shift+N")
    mw.rebind_shortcuts()
    check("设置提交后主窗口 QShortcut 真正生效",
          any(s.key().toString() == "Ctrl+Shift+N" for s in mw._shortcuts),
          str([s.key().toString() for s in mw._shortcuts]))
    settings.hotkeys["capture_region"] = old_g
    settings.window_hotkeys["next_image"] = old_w
    settings.save()
    mw.rebind_shortcuts()
    dlg.close()

    # 19) v2.5.2：冲突组合要拦下来并说清楚
    dlg2 = SettingsDialog()
    dlg2._win_hk_edits["next_image"].setText("F5")   # 与幻灯片默认键冲突
    from PySide6.QtWidgets import QMessageBox

    real_warn = QMessageBox.warning
    warns: list[str] = []

    def fake_warn(*args, **kwargs):
        warns.append(str(args[2]) if len(args) > 2 else "")

    QMessageBox.warning = staticmethod(fake_warn)
    try:
        applied = dlg2._apply_hotkeys()
    finally:
        QMessageBox.warning = real_warn
    check("冲突组合明确拒绝并给出提示", not applied and bool(warns)
          and "重复" in warns[0], str(warns))
    dlg2.close()

    mw.tray.hide()
    mw.close()
    settings.last_image = old_last


    # v2.6.0 新增：玻璃策略热切换对所有顶层窗一致；最大化收平阴影
    from letu.ui_shell.contracts import GlassPolicy
    from letu import frameless as fl
    check("一键回实色：策略解析为无阴影无亚克力",
          GlassPolicy.from_settings(False, False, True).acrylic is False
          and GlassPolicy.from_settings(False, False, True).shadow_pad == 0)
    check("玻璃开启时峰值 alpha 与留白符合 v3.0",
          GlassPolicy.from_settings(True, False, True).peak_alpha == 14
          and GlassPolicy.from_settings(True, False, True).shadow_pad == 10)
    check("兼容常量保留老口径", fl.SHADOW_PAD == 0)

    print()
    if errors:
        print(f"失败 {len(errors)} 项：" + "、".join(errors))
        return 1
    print("自查修复回归测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
