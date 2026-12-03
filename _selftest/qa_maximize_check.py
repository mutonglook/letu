"""QA：改动1 设置页最大化修复 —— side-foot dblclick、双 bridge 状态广播、route min-size clamp。"""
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
from app import logging_setup  # noqa: E402
from app.models import Settings, RouteGeometry  # noqa: E402
from app.shell import window_state as wstate  # noqa: E402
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
    logging_setup.install()
    # 纯函数：clamp 按 route 取最小尺寸
    small = RouteGeometry(x=300, y=300, w=500, h=400)
    c_settings = wstate.clamp(small, "settings")
    c_viewer = wstate.clamp(small, "viewer")
    print(f"[MAX] clamp(500x400): settings={c_settings.w}x{c_settings.h} "
          f"viewer={c_viewer.w}x{c_viewer.h}", flush=True)
    ok_clamp = (c_settings.w, c_settings.h) == (720, 500) and (c_viewer.w, c_viewer.h) == (860, 560)
    print(f"[MAX] {'PASS' if ok_clamp else 'FAIL'} route-min-size", flush=True)

    app = QApplication([])
    s = Settings.defaults()
    s.window_state.settings = RouteGeometry(x=300, y=300, w=500, h=400)
    w = MainWindow(settings=s, dev=False)
    w.settings.save = lambda: None
    w.show_settings("general")
    pump(1200)
    geo = w.geometry()
    print(f"[MAX] settings window geometry after clamp = {geo.width()}x{geo.height()}", flush=True)
    ok_geo = geo.width() >= 720 and geo.height() >= 500
    print(f"[MAX] {'PASS' if ok_geo else 'FAIL'} restored-window-min", flush=True)

    sp = w.settings_host.view.page()
    # side-foot dblclick → toggleMaximize
    js(sp, """(function(){var n=document.getElementById('sideFoot');
      if(!n)return 'noSideFoot';
      n.dispatchEvent(new MouseEvent('dblclick',{bubbles:true,cancelable:true}));return 'sent';})()""")
    pump(5200)
    is_max = w.isMaximized()
    btn = js(sp, """(function(){var b=document.getElementById('btnMax');
      return b?{title:b.title,html:(b.innerHTML||'').slice(0,60)}:null;})()""")
    print(f"[MAX] sideFoot dblclick -> maximized={is_max}, btnMax={btn}", flush=True)
    print(f"[MAX] {'PASS' if is_max and btn and '还原' in str(btn.get('title')) else 'FAIL'} "
          f"sideFoot-dblclick-and-settings-icon", flush=True)

    # 诊断：强制再发一次信号，看页面 handler 是否活着
    w.settings_app_bridge.emit_window_state()
    pump(900)
    btn_forced = js(sp, "(function(){var b=document.getElementById('btnMax');return b?b.title:null;})()")
    print(f"[MAX] diag forced emit -> btnMax.title={btn_forced!r}", flush=True)

    # 诊断2：直接 Python 调 windowControl（排除 JS Py.call 路径）
    w.showNormal()
    pump(600)
    raw = w.settings_app_bridge.windowControl(json.dumps({"action": "toggleMaximize"}))
    pump(1000)
    btn_direct = js(sp, "(function(){var b=document.getElementById('btnMax');return b?b.title:null;})()")
    print(f"[MAX] diag direct windowControl -> {raw}, btnMax.title={btn_direct!r}", flush=True)

    # Python 侧最大化状态变化也要推给 settings bridge
    w.showNormal()
    pump(500)
    w.showMaximized()
    pump(700)
    btn2 = js(sp, """(function(){var b=document.getElementById('btnMax');
      return b?b.title:null;})()""")
    w.showNormal()
    pump(600)
    btn3 = js(sp, """(function(){var b=document.getElementById('btnMax');
      return b?b.title:null;})()""")
    print(f"[MAX] python maximize/restore -> btnMax {btn2!r} / {btn3!r}", flush=True)
    print(f"[MAX] {'PASS' if btn2 and '还原' in btn2 and btn3 and '最大化' in btn3 else 'FAIL'} "
          f"python-state-broadcast-to-settings", flush=True)

    w.request_close()
    pump(600)
    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
