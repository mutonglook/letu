"""QA 焦点复测 D4-D8：修正 infoPanel class 名(open)、gallery 用 JS hook、exportAs 参数是字符串。"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
IMG = SHOTS / "images"
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS",
                      "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer")
from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
from app import logging_setup, paths  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402


def pump(ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def js(page, code):
    box = {"v": None, "d": False}
    page.runJavaScript(code, lambda v: (box.update(v=v, d=True)))
    end = time.time() + 8
    while not box["d"] and time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return box["v"]


def jsj(page, code):
    raw = js(page, code)
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return None


def rec(name, ok, ev):
    print(f"[SMOKE2] {'PASS' if ok else 'FAIL'} {name} :: {ev}", flush=True)


def main():
    logging_setup.install()
    app = QApplication([])
    w = MainWindow(settings=Settings.defaults(), dev=False)
    w.settings.save = lambda: None
    w.show_with_paths([str(IMG / "ridge-sunrise.jpg"), str(IMG / "exif-time.jpg")])
    pump(1800)
    vp = w.viewer_host.view.page()

    # 图库进出（JS hook，已验证可用）
    js(vp, "__letu.openGallery()")
    pump(800)
    g1 = jsj(vp, "JSON.stringify({pane:__letu.State.pane,gal:!!document.querySelector('#gallery.show,.gallery.open')})")
    js(vp, "__letu.backToViewer()")
    pump(1000)
    g2 = jsj(vp, "JSON.stringify({pane:__letu.State.pane})")
    rec("D4-gallery-in-out", g1 and g1.get("pane") == "gallery" and g2 and g2.get("pane") == "viewer",
        f"in={g1}, out={g2}")

    # 信息面板（class 是 open，不是 show）
    js(vp, "__letu.toggleInfo(true)")
    pump(500)
    inf = jsj(vp, """(function(){var n=__letu.el.infoPanel;
      return JSON.stringify({open:__letu.State.infoOpen,cls:String(n.className),
        hasExif:(n.textContent||'').indexOf('ISO')>=0});})()""")
    rec("D5-info-panel", bool(inf and inf.get("open") and "open" in inf.get("cls", "")),
        f"info={inf}")
    js(vp, "__letu.toggleInfo(false)")

    # 右键菜单
    menu = jsj(vp, """(function(){var b=document.getElementById('btnMenu');
      if(!b)return JSON.stringify({err:'noBtn'});
      b.click();var m=document.getElementById('ctxMenu');
      return JSON.stringify({cls:String(m.className),items:m.querySelectorAll('.mi').length,
        submenus:m.querySelectorAll('.submenu').length});})()""")
    rec("D6-context-menu", bool(menu and "open" in menu.get("cls", "") and menu.get("items", 0) >= 6),
        f"menu={menu}")
    js(vp, "(function(){var m=document.getElementById('ctxMenu');if(m)m.classList.remove('open');})()")

    # 截图导出 PNG：exportAs 接受字符串 'save'，落盘到 screenshotDir
    shot_dir = paths.shot_dir()
    before = {p.name for p in shot_dir.glob("*.png")} if shot_dir.exists() else set()
    w.start_screenshot("qa-smoke-fix")
    pump(1500)
    overlay = getattr(w, "_overlay", None)
    if overlay:
        op = overlay.host.view.page()
        js(op, "Letu.shot.select(300,200,420,280)")
        pump(500)
        js(op, "Letu.shot.exportAs('save')")
        pump(1200)
        after = {p.name for p in shot_dir.glob("*.png")} if shot_dir.exists() else set()
        new = sorted(after - before)
        made = [shot_dir / n for n in new]
        ok = any(p.stat().st_size > 1000 for p in made)
        rec("D8-shot-export-png", ok,
            f"shotDir={shot_dir}, newFiles={[(n,(shot_dir/n).stat().st_size) for n in new]}")
        for p in made:
            if p.stat().st_size > 1000:
                (SHOTS / "qa-smoke-exported.png").write_bytes(p.read_bytes())
        js(op, "Letu.shot.cancel()")
        pump(800)
    else:
        rec("D8-shot-export-png", False, "覆盖层没起来")

    w.request_close()
    pump(600)
    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
