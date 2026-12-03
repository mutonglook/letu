"""QA 定向回归：只验证 BUG-1 / BUG-2 的修复，不重跑 A1-A4/B/C/D。

度量方式与首轮 qa_independent.py 的 CONTRAST_JS 完全一致：
合成祖先背景（含半透明 --accent-dim）后按 WCAG 计算真实对比度。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"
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

# 直接量指定元素：color + 合成后的有效背景 + WCAG 对比度
MEASURE_JS = r"""(function(){
  function parse(c){
    if(!c)return null;
    var m=String(c).match(/rgba?\(([^)]+)\)/);if(!m)return null;
    var p=m[1].split(/[ ,\/]+/).filter(Boolean).map(function(x){return parseFloat(x);});
    return p.length<3?null:{r:p[0],g:p[1],b:p[2],a:p.length>3?p[3]:1};
  }
  function over(f,b){var a=f.a;return {r:f.r*a+b.r*(1-a),g:f.g*a+b.g*(1-a),b:f.b*a+b.b*(1-a),a:1};}
  function effBg(n){
    var L=[],x=n;
    while(x&&x.nodeType===1){
      var c=parse(getComputedStyle(x).backgroundColor);
      if(c&&c.a>0){L.push(c);if(c.a>=0.999)break;}
      x=x.parentElement;
    }
    var base={r:255,g:255,b:255,a:1};
    for(var i=L.length-1;i>=0;i--)base=over(L[i],base);
    return base;
  }
  function lum(c){
    function f(v){v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4);}
    return 0.2126*f(c.r)+0.7152*f(c.g)+0.0722*f(c.b);
  }
  function ratio(a,b){var x=lum(a),y=lum(b);return (Math.max(x,y)+0.05)/(Math.min(x,y)+0.05);}
  function measure(n){
    if(!n)return null;
    var cs=getComputedStyle(n),fg=parse(cs.color),bg=effBg(n);
    var comp=over(fg,bg);
    return {text:(n.textContent||'').trim().slice(0,18),
      color:cs.color,rawBg:cs.backgroundColor,
      effBg:'rgb('+Math.round(bg.r)+','+Math.round(bg.g)+','+Math.round(bg.b)+')',
      contrast:+ratio(comp,bg).toFixed(2),
      fontSize:cs.fontSize,opacity:cs.opacity,display:cs.display};
  }
  // BUG-1: 主题子菜单选中项
  var sm=document.getElementById('themeMenu');
  var sub=sm?measure(sm.querySelector('.mi.on')):null;
  var subBg=sm?getComputedStyle(sm).backgroundColor:null;
  // BUG-2: 图库 chip.on
  var chipNode=document.querySelector('.chip.on')||
    (function(){var ns=[].slice.call(document.querySelectorAll('span,div'))
      .filter(function(n){return n.textContent.trim()==='全部'&&n.children.length===0&&n.parentElement&&
        String(n.parentElement.className).indexOf('chip')>=0;});
      return ns.length?ns[ns.length-1]:null;})();
  var chip=measure(chipNode);
  var chipParent=chipNode?measure(chipNode.parentElement):null;
  return JSON.stringify({theme:document.documentElement.getAttribute('data-theme'),
    submenu:sub,submenuBg:subBg,chip:chip,chipParent:chipParent});
})()"""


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


def open_theme_submenu(page):
    js(page, """(function(){
      var b=document.getElementById('btnMenu');if(!b)return 'noBtn';
      b.click();
      var sm=document.getElementById('themeMenu');if(!sm)return 'noThemeMenu';
      var p=sm.parentElement;p.classList.add('open');
      sm.style.opacity='1';sm.style.transform='none';sm.style.pointerEvents='auto';
      return 'ok';
    })()""")


def close_menu(page):
    js(page, """(function(){
      var sm=document.getElementById('themeMenu');
      if(sm&&sm.parentElement)sm.parentElement.classList.remove('open');
      var m=document.getElementById('ctxMenu');if(m)m.classList.remove('open');
    })()""")


def go_gallery(page, on):
    js(page, "__letu." + ("openGallery()" if on else "backToViewer()"))


def main():
    logging_setup.install()
    app = QApplication([])
    w = MainWindow(settings=Settings.defaults(), dev=False)
    w.settings.save = lambda: None
    w.show_with_paths([str(PHOTO)])
    pump(1700)
    vp = w.viewer_host.view.page()
    out = {}

    for theme in ("dark", "light"):
        w.app_bridge.setTheme(json.dumps({"value": theme}))
        pump(700)

        # --- 子菜单选中项 ---
        open_theme_submenu(vp)
        pump(500)
        sub_m = jsj(vp, MEASURE_JS)
        w.grab().save(str(SHOTS / f"qa-regress-{theme}-submenu.png"))
        close_menu(vp)
        pump(300)

        # --- 图库 chip ---
        go_gallery(vp, True)
        pump(900)
        chip_m = jsj(vp, MEASURE_JS)
        w.grab().save(str(SHOTS / f"qa-regress-{theme}-gallery-chip.png"))
        go_gallery(vp, False)
        pump(900)

        out[theme] = {"submenu": sub_m, "chip": chip_m}
        print(f"[REG] === {theme} ===", flush=True)
        print(f"[REG] submenu selected item: {json.dumps(sub_m,ensure_ascii=False)}", flush=True)
        print(f"[REG] gallery chip.on:        {json.dumps(chip_m,ensure_ascii=False)}", flush=True)

    # --- 判定 ---
    d, l = out["dark"], out["light"]
    ds, ls = d["submenu"]["submenu"], l["submenu"]["submenu"]
    dc, lc = d["chip"]["chip"], l["chip"]["chip"]
    checks = {
        "BUG1-light-submenu-contrast>=4.5": bool(ls and ls["contrast"] >= 4.5),
        "BUG1-light-submenu-color-is-accent-fg": bool(ls and ls["color"] == "rgb(154, 107, 0)"),
        "BUG2-light-chip-contrast>=4.5": bool(lc and lc["contrast"] >= 4.5),
        "BUG2-light-chip-color-is-accent-fg": bool(lc and lc["color"] == "rgb(154, 107, 0)"),
        "DARK-submenu-still-white-tx-inverse": bool(ds and ds["color"] == "rgb(255, 255, 255)"),
        "DARK-chip-still-bright-accent": bool(dc and dc["color"] == "rgb(240, 180, 41)"),
    }
    print("[REG] ---- verdicts ----", flush=True)
    for k, v in checks.items():
        print(f"[REG] {'PASS' if v else 'FAIL'} {k}", flush=True)
    print("[REG] RESULT " + json.dumps(checks, ensure_ascii=False), flush=True)

    w.request_close()
    pump(600)
    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
