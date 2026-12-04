"""QA 诊断探针：定位浅色主题低对比元素的根因（token 未覆盖 vs 硬编码 vs 扫描误判）。"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer",
)
from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
from app import logging_setup  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402


def pump(ms: int) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def js(page, code: str):
    box = {"done": False, "v": None}
    page.runJavaScript(code, lambda v: (box.update(v=v, done=True)))
    end = time.time() + 8
    while not box["done"] and time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return box["v"]


DIAG_JS = r"""(function(){
  function info(sel){
    var n=document.querySelector(sel);
    if(!n) return {sel:sel,found:false};
    var cs=getComputedStyle(n);
    var tokenVals={};
    ['--tx-1','--tx-2','--tx-3','--accent','--accent-fg','--surface-2','--fg-on-accent','--tx-inverse'].forEach(function(k){
      tokenVals[k]=cs.getPropertyValue(k).trim();
    });
    return {sel:sel,found:true,cls:String(n.className),text:(n.textContent||'').trim().slice(0,24),
      color:cs.color,bg:cs.backgroundColor,
      colorRule:[].slice.call(document.styleSheets).map(function(ss){
        try{return [].slice.call(ss.cssRules);}catch(e){return [];}
      }).reduce(function(a,b){return a.concat(b);},[])
      .filter(function(r){return r.selectorText&&r.style&&r.style.color&&
        new RegExp('(^|,)\\s*'+sel.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).test(r.selectorText);})
      .map(function(r){return r.selectorText+'{color:'+r.style.color+'}';}).slice(0,6),
      tokens:tokenVals,themeAttr:document.documentElement.getAttribute('data-theme'),
      parentTheme:n.parentElement?n.parentElement.getAttribute('data-theme'):null};
  }
  return JSON.stringify({
    rootTheme:document.documentElement.getAttribute('data-theme'),
    rootTokens:(function(){var r={},cs=getComputedStyle(document.documentElement);
      ['--tx-1','--tx-2','--tx-3','--accent','--accent-fg'].forEach(function(k){r[k]=cs.getPropertyValue(k).trim();});return r;})(),
    viewerMenuSelected:info('.mi.on'),
    galleryActive:info('.gal-tabs .on') ,
    settingsNav:info('#nav span'),
    segItem:info('.seg-item')
  });
})()"""


def main() -> int:
    logging_setup.install()
    app = QApplication([])
    w = MainWindow(settings=Settings.defaults(), dev=False)
    w.settings.save = lambda: None
    w.show_with_paths([str(SHOTS / "images" / "ridge-sunrise.jpg")])
    pump(1500)
    vp = w.viewer_host.view.page()
    sp = w.settings_host.view.page()

    print("=== DARK baseline ===")
    print(json.dumps(json.loads(js(vp, DIAG_JS)), ensure_ascii=False, indent=1)[:4000])

    from app.bridge.app_bridge import AppBridge
    br = AppBridge
    w.app_bridge.setTheme(json.dumps({"value": "light"}))
    pump(700)
    print("=== LIGHT viewer ===")
    print(json.dumps(json.loads(js(vp, DIAG_JS)), ensure_ascii=False, indent=1)[:4000])
    w.show_settings("general")
    pump(700)
    print("=== LIGHT settings ===")
    print(json.dumps(json.loads(js(sp, DIAG_JS)), ensure_ascii=False, indent=1)[:4000])

    # 菜单项 .mi.on 的 CSS 规则全文
    print("=== CSS rules mentioning .mi ===")
    rules = js(vp, """(function(){var out=[];
      [].slice.call(document.styleSheets).forEach(function(ss){
        try{[].slice.call(ss.cssRules).forEach(function(r){
          if(r.selectorText&&r.selectorText.indexOf('.mi')>=0&&r.style){out.push(r.cssText.slice(0,260));}
        });}catch(e){}
      });return JSON.stringify(out.slice(0,30));})()""")
    print(json.dumps(json.loads(rules), ensure_ascii=False, indent=1) if rules else "none")

    print("=== CSS rules mentioning seg-item / .on (settings) ===")
    rules2 = js(sp, """(function(){var out=[];
      [].slice.call(document.styleSheets).forEach(function(ss){
        try{[].slice.call(ss.cssRules).forEach(function(r){
          if(r.selectorText&&(r.selectorText.indexOf('seg-item')>=0||r.selectorText.indexOf('.on')>=0)&&r.style){
            out.push(r.cssText.slice(0,260));}
        });}catch(e){}
      });return JSON.stringify(out.slice(0,40));})()""")
    print(json.dumps(json.loads(rules2), ensure_ascii=False, indent=1) if rules2 else "none")

    w.request_close()
    pump(500)
    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
