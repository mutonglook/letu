"""QA：从页面内 Py.call 真实用户路径验证信号回推（不是 Python 直接调桥）。"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS",
                      "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer")
from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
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


def main():
    from app import logging_setup
    logging_setup.install()
    app = QApplication([])
    w = MainWindow(settings=Settings.defaults(), dev=False)
    w.settings.save = lambda: None
    w.show_settings("general")
    pump(1600)
    sp = w.settings_host.view.page()
    vp = w.viewer_host.view.page()

    def title():
        return js(sp, "(function(){var b=document.getElementById('btnMax');return b?b.title:null;})()")

    # 1) 从 JS 走 windowControl
    r = js(sp, """Py.call('app','windowControl',{action:'toggleMaximize'})
      .then(function(d){return JSON.stringify(d);}).catch(function(e){return 'ERR:'+e.message;})""")
    pump(1800)
    print(f"[JSPATH] windowControl via Py.call result={r}, max={w.isMaximized()}, btnMax={title()!r}", flush=True)

    # 2) 从 JS 走 settings.set(theme=light) → 两页即时换肤
    before = (js(sp, "document.documentElement.getAttribute('data-theme')"),
              js(vp, "document.documentElement.getAttribute('data-theme')"))
    r2 = js(sp, """Py.call('settings','set',{key:'theme',value:'light',origin:'ui'})
      .then(function(d){return JSON.stringify(d);}).catch(function(e){return 'ERR:'+e.message;})""")
    pump(1600)
    after = (js(sp, "document.documentElement.getAttribute('data-theme')"),
             js(vp, "document.documentElement.getAttribute('data-theme')"))
    print(f"[JSPATH] settings.set theme via Py.call result={r2}, before={before}, after={after}", flush=True)

    # 3) 从 JS 走 app.setTheme(light)
    w.app_bridge.setTheme(json.dumps({"value": "dark"}))
    pump(700)
    before3 = (js(sp, "document.documentElement.getAttribute('data-theme')"),
               js(vp, "document.documentElement.getAttribute('data-theme')"))
    r3 = js(sp, """Py.call('app','setTheme',{value:'light'})
      .then(function(d){return JSON.stringify(d);}).catch(function(e){return 'ERR:'+e.message;})""")
    pump(1200)
    after3 = (js(sp, "document.documentElement.getAttribute('data-theme')"),
              js(vp, "document.documentElement.getAttribute('data-theme')"))
    print(f"[JSPATH] app.setTheme via Py.call result={r3}, before={before3}, after={after3}", flush=True)

    w.request_close()
    pump(600)
    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
