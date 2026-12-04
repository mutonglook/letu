"""QA：通过真实按钮点击打开右键菜单，验证浅色主题子菜单选中项是否真的不可读。"""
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
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402


def pump(ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def js(page, code):
    box = {"done": False, "v": None}
    page.runJavaScript(code, lambda v: (box.update(v=v, done=True)))
    end = time.time() + 8
    while not box["done"] and time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return box["v"]


def main():
    logging_setup.install()
    app = QApplication([])
    w = MainWindow(settings=Settings.defaults(), dev=False)
    w.settings.save = lambda: None
    w.show_with_paths([str(SHOTS / "images" / "ridge-sunrise.jpg")])
    pump(1600)
    vp = w.viewer_host.view.page()
    w.app_bridge.setTheme(json.dumps({"value": "light"}))
    pump(700)

    # 真实点按钮打开主菜单
    menu_state = js(vp, """(function(){
      var b=document.getElementById('btnMenu'); if(!b)return 'noBtn';
      b.click();
      var m=document.getElementById('ctxMenu');
      var cs=getComputedStyle(m);
      return JSON.stringify({display:cs.display,opacity:cs.opacity,vis:cs.visibility,
        cls:String(m.className),rect:(function(){var r=m.getBoundingClientRect();
          return {x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height)};})()});
    })()""")
    pump(400)
    print("[MENU] opened:", menu_state)

    # 展开主题子菜单（has-sub / open 类）
    sub_state = js(vp, """(function(){
      var sm=document.getElementById('themeMenu');
      if(!sm)return 'noThemeMenu';
      var parent=sm.parentElement;
      parent.classList.add('open');
      sm.style.opacity='1';sm.style.transform='none';sm.style.pointerEvents='auto';
      var on=sm.querySelector('.mi.on');
      var cs=on?getComputedStyle(on):null;
      var r=on?on.getBoundingClientRect():null;
      return JSON.stringify({parentCls:String(parent.className),
        submenuBg:getComputedStyle(sm).backgroundColor,
        onText:on?on.textContent.trim().slice(0,16):null,
        onColor:cs?cs.color:null,onBg:cs?cs.backgroundColor:null,
        onRect:r?{x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height)}:null});
    })()""")
    pump(400)
    print("[MENU] submenu:", sub_state)

    target = SHOTS / "qa-light-menu-theme-open.png"
    w.grab().save(str(target))
    print("[MENU] shot:", target)

    w.request_close()
    pump(500)
    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
