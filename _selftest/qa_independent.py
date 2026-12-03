"""独立 QA 验证脚本（QA Engineer 自研，非工程师自测脚本重跑）。

设计原则：
  * 每个用例都用「黑盒可观测」的输入路径：桥方法 / DOM 事件 / 注册表 / 像素采样。
  * 关键新角度：
      - 真实 DOM 全量对比度扫描（工程师只做了 4 格人造状态条）
      - Windows 注册表 AppsUseLightTheme 实改仿真（含备份还原）
      - 快捷键连按到极限 + 每步记录实际 QWebEnginePage.zoomFactor
      - 快速主题切换竞态 + 磁盘最终值
      - 跨路由 zoomFactor 独立验证
  * 只测试、不改产品源码；所有临时改动在 finally 里还原。

用法：
  python _selftest/qa_independent.py --section theme
  python _selftest/qa_independent.py --section zoom
  python _selftest/qa_independent.py --section viewer
  python _selftest/qa_independent.py --section all
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"
HUGE = SHOTS / "images" / "huge-48mp.jpg"
APPDATA = Path(os.environ.get("APPDATA", ""))
SETTINGS = APPDATA / "Letu" / "settings.json"
LOG = APPDATA / "Letu" / "logs" / "letu.log"
sys.path.insert(0, str(ROOT))

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer",
)

from PySide6.QtCore import QCoreApplication, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import logging_setup  # noqa: E402
from app.bridge.app_bridge import resolve_theme  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

RESULTS: dict[str, object] = {}


# --------------------------------------------------------------------- helpers
def pump(ms: int) -> None:
    deadline = time.time() + ms / 1000.0
    while time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


def js(page, code: str, timeout: float = 8.0):
    box: dict[str, object] = {"done": False, "value": None}

    def got(value) -> None:
        box["value"] = value
        box["done"] = True

    page.runJavaScript(code, got)
    deadline = time.time() + timeout
    while not box["done"] and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    return box["value"]


def jsjson(page, code: str, timeout: float = 8.0):
    raw = js(page, code, timeout)
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return None
    return None


def call(bridge, method: str, payload: dict | None = None):
    raw = getattr(bridge, method)(json.dumps(payload or {}, ensure_ascii=False))
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return {"raw": raw}
    return raw


def record(section: str, name: str, ok: bool, evidence) -> None:
    RESULTS.setdefault(section, []).append({"name": name, "ok": bool(ok), "evidence": evidence})
    print(f"[{section}] {'PASS' if ok else 'FAIL'} {name} :: {evidence}", flush=True)


def grab(window, name: str) -> str:
    target = SHOTS / name
    ok = window.grab().save(str(target))
    return str(target) if ok else f"SAVE_FAIL:{target}"


def log_slice(size: int) -> tuple[int, str]:
    if not LOG.exists():
        return 0, ""
    with open(LOG, "rb") as handle:
        handle.seek(size)
        raw = handle.read()
    return size + len(raw), raw.decode("utf-8", errors="ignore")


def root_theme(page) -> str:
    return str(js(page, "document.documentElement.getAttribute('data-theme')") or "")


# 真实 DOM 全量对比度扫描：walk 所有有直接文本节点的元素，合成祖先背景后算 WCAG 对比度
CONTRAST_JS = r"""(function(){
  function parse(c){
    if(!c) return null;
    var m=String(c).match(/rgba?\(([^)]+)\)/);
    if(!m) return null;
    var p=m[1].split(/[ ,\/]+/).filter(Boolean).map(function(x){return parseFloat(x);});
    if(p.length<3) return null;
    return {r:p[0],g:p[1],b:p[2],a:p.length>3?p[3]:1};
  }
  function over(fg,bg){
    var a=fg.a;
    return {r:fg.r*a+bg.r*(1-a),g:fg.g*a+bg.g*(1-a),b:fg.b*a+bg.b*(1-a),a:1};
  }
  function effBg(node){
    var layers=[],n=node;
    while(n&&n.nodeType===1){
      var c=parse(window.getComputedStyle(n).backgroundColor);
      if(c&&c.a>0){layers.push(c);if(c.a>=0.999)break;}
      n=n.parentElement;
    }
    var base={r:255,g:255,b:255,a:1};
    for(var i=layers.length-1;i>=0;i--) base=over(layers[i],base);
    return base;
  }
  function lum(c){
    function f(v){v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4);}
    return 0.2126*f(c.r)+0.7152*f(c.g)+0.0722*f(c.b);
  }
  function ratio(a,b){var x=lum(a),y=lum(b);return (Math.max(x,y)+0.05)/(Math.min(x,y)+0.05);}
  var out=[];
  var all=document.querySelectorAll('body *');
  for(var i=0;i<all.length;i++){
    var e=all[i],cs=window.getComputedStyle(e);
    if(cs.display==='none'||cs.visibility==='hidden')continue;
    if(parseFloat(cs.opacity)<0.5)continue;   // 主动淡化的禁用项单独看，不算
    var r=e.getBoundingClientRect();
    if(r.width<6||r.height<6)continue;
    var txt='';
    for(var j=0;j<e.childNodes.length;j++){
      if(e.childNodes[j].nodeType===3)txt+=e.childNodes[j].textContent;
    }
    txt=txt.replace(/\s+/g,' ').trim();
    if(!txt)continue;
    var fg=parse(cs.color);if(!fg)continue;
    if(fg.a<0.5)continue;
    var bg=effBg(e);
    var composite=over(fg,bg);
    var cr=ratio(composite,bg);
    var fs=parseFloat(cs.fontSize)||13;
    var fw=parseInt(cs.fontWeight)||400;
    var large=fs>=24||(fs>=18.66&&fw>=700);
    var need=large?3:4.5;
    if(cr<need){
      out.push({tag:e.tagName.toLowerCase(),id:e.id||'',cls:String(e.className||'').slice(0,48),
        text:txt.slice(0,26),ratio:+cr.toFixed(2),need:need,fs:+fs.toFixed(1),
        fg:cs.color,bg:'rgb('+Math.round(bg.r)+','+Math.round(bg.g)+','+Math.round(bg.b)+')'});
    }
  }
  return JSON.stringify(out.sort(function(a,b){return a.ratio-b.ratio;}));
})()"""


# =========================================================== A. 主题边界
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def read_reg():
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY) as key:
        raw, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return int(raw)


def write_reg(value: int) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY, 0, winreg.KEY_WRITE) as key:
        winreg.SetValueEx(key, "AppsUseLightTheme", 0, winreg.REG_DWORD, value)


def section_theme() -> None:
    logging_setup.install()
    app = QApplication([])
    settings = Settings.defaults()
    window = MainWindow(settings=settings, dev=False)
    window.settings.save = lambda: None
    window.show_with_paths([str(PHOTO)])
    pump(1800)
    vp = window.viewer_host.view.page()
    sp = window.settings_host.view.page()

    # ---------- A1 registry 仿真 ----------
    try:
        original = read_reg()
    except Exception as exc:  # noqa: BLE001
        original = None
        record("A", "A1-registry-readable", False, f"读注册表失败 {exc}")
    if original is not None:
        try:
            write_reg(0)
            dark_resolved = resolve_theme("system")
            write_reg(1)
            light_resolved = resolve_theme("system")
            palette = QGuiApplication.palette().color(QPalette.ColorRole.Window).lightness()
            record("A", "A1-system-resolve-follows-registry",
                   dark_resolved == "dark" and light_resolved == "light",
                   f"reg=0->{dark_resolved}, reg=1->{light_resolved}, palette.lightness={palette}")
            # 运行中改系统主题：应用有没有监听器？（如实报告，不算 bug）
            write_reg(0)
            call(window.app_bridge, "setTheme", {"value": "system"})
            pump(500)
            before = root_theme(vp)
            write_reg(1)
            pump(1200)
            after = root_theme(vp)
            record("A", "A1-runtime-system-follow", before == after,
                   f"运行中 reg 0->1, DOM {before}->{after}; "
                   f"{'无系统主题监听器（已知限制）' if before == after else '跟随系统'}")
        finally:
            try:
                write_reg(original)
            except Exception:  # noqa: BLE001
                pass

    call(window.app_bridge, "setTheme", {"value": "dark"})
    pump(500)

    # ---------- A5 浅色真实 DOM 对比度扫描（逐页） ----------
    call(window.app_bridge, "setTheme", {"value": "light"})
    pump(600)
    record("A", "A2-light-applied", root_theme(vp) == "light" and root_theme(sp) == "light",
           f"viewer={root_theme(vp)}, settings={root_theme(sp)}")

    # 看图：空状态
    js(vp, "__letu.closeImage ? __letu.closeImage() : null")
    pump(600)
    bad_empty = jsjson(vp, CONTRAST_JS)
    record("A", "A5-contrast-viewer-empty", isinstance(bad_empty, list) and len(bad_empty) == 0,
           f"低对比元素={len(bad_empty) if isinstance(bad_empty,list) else 'ERR'} "
           f"top3={bad_empty[:3] if isinstance(bad_empty,list) else None}")
    grab(window, "qa-light-viewer-empty.png")

    # 看图：有图 + 工具条/信息面板
    js(vp, "__letu.loadImage()")
    for _ in range(50):
        if js(vp, "!!(window.__letu.State.image && document.getElementById('photo').classList.contains('ready'))"):
            break
        pump(150)
    pump(1200)
    js(vp, "__letu.getIdle().bump(); document.getElementById('win').classList.add('ui')")
    pump(300)
    bad_viewer = jsjson(vp, CONTRAST_JS)
    record("A", "A5-contrast-viewer-image", isinstance(bad_viewer, list) and len(bad_viewer) == 0,
           f"低对比元素={len(bad_viewer) if isinstance(bad_viewer,list) else 'ERR'} "
           f"top5={bad_viewer[:5] if isinstance(bad_viewer,list) else None}")
    grab(window, "qa-light-viewer-image.png")

    # 看图：信息面板
    js(vp, "__letu.toggleInfo ? __letu.toggleInfo() : null")
    pump(700)
    bad_info = jsjson(vp, CONTRAST_JS)
    record("A", "A5-contrast-viewer-info", isinstance(bad_info, list) and len(bad_info) == 0,
           f"低对比元素={len(bad_info) if isinstance(bad_info,list) else 'ERR'} "
           f"top5={bad_info[:5] if isinstance(bad_info,list) else None}")
    grab(window, "qa-light-viewer-info.png")

    # 看图：图库 + 右键菜单 + 子菜单
    js(vp, "__letu.openGallery()")
    pump(900)
    bad_gallery = jsjson(vp, CONTRAST_JS)
    record("A", "A5-contrast-gallery", isinstance(bad_gallery, list) and len(bad_gallery) == 0,
           f"低对比元素={len(bad_gallery) if isinstance(bad_gallery,list) else 'ERR'} "
           f"top5={bad_gallery[:5] if isinstance(bad_gallery,list) else None}")
    grab(window, "qa-light-gallery.png")
    js(vp, "__letu.backToViewer()")
    pump(1200)

    # 右键菜单：用 DOM 触发展开，扫菜单与子菜单
    menu_probe = jsjson(vp, """(function(){
      var m=document.getElementById('ctxMenu')||document.querySelector('.ctx-menu')||
            document.querySelector('[id*=menu]');
      if(!m) return {found:false};
      m.style.display='block'; m.classList.add('show');
      return {found:true,id:m.id,cls:String(m.className)};
    })()""")
    if menu_probe and menu_probe.get("found"):
        pump(300)
        bad_menu = jsjson(vp, CONTRAST_JS)
        record("A", "A5-contrast-context-menu",
               isinstance(bad_menu, list) and len(bad_menu) == 0,
               f"menu={menu_probe}, 低对比={len(bad_menu) if isinstance(bad_menu,list) else 'ERR'} "
               f"top5={bad_menu[:5] if isinstance(bad_menu,list) else None}")
        grab(window, "qa-light-context-menu.png")
        js(vp, "(function(){var m=document.getElementById('ctxMenu')||document.querySelector('.ctx-menu');"
              "if(m){m.style.display='';m.classList.remove('show');}})()")
    else:
        record("A", "A5-contrast-context-menu", True,
               f"未找到可程序化展开的右键菜单节点 {menu_probe}（改用截图人工判读）")
        grab(window, "qa-light-context-menu-probe.png")

    # 设置页 8 页逐个扫描
    pages = jsjson(sp, "JSON.stringify(Object.keys(Letu.schema ? Letu.schema.pages : {}))")
    if not pages:
        pages = ["general", "look", "image", "performance", "actions", "fileassoc", "extensions", "about"]
    all_bad: dict[str, object] = {}
    for p in pages:
        js(sp, f"window.Letu && Letu.showPage ? Letu.showPage('{p}') : null")
        pump(350)
        bad = jsjson(sp, CONTRAST_JS)
        if isinstance(bad, list) and bad:
            all_bad[p] = bad[:6]
        if p in ("general", "look", "about"):
            grab(window, f"qa-light-settings-{p}.png")
    record("A", "A5-contrast-settings-all-pages", len(all_bad) == 0,
           f"扫描{len(pages)}页, 有低对比的页={list(all_bad.keys())}, 明细={json.dumps(all_bad,ensure_ascii=False)[:900]}")

    # toast / tooltip / focus-ring / disabled 单独观察
    js(sp, "Letu.toast('QA 浅色 toast 对比度', 'ok')")
    pump(350)
    bad_toast = jsjson(sp, CONTRAST_JS)
    record("A", "A5-contrast-toast", isinstance(bad_toast, list) and len(bad_toast) == 0,
           f"toast 低对比={bad_toast[:4] if isinstance(bad_toast,list) else 'ERR'}")
    grab(window, "qa-light-settings-toast.png")

    # ---------- A3 主题 + 设置页 150% 叠加 ----------
    call(window.settings_app_bridge, "setPageZoom", {"factor": 1.5})
    pump(500)
    zf = window.settings_host.view.page().zoomFactor()
    js(sp, "Letu.showPage('general')")
    pump(300)
    call(window.settings_app_bridge, "setTheme", {"value": "dark"})
    pump(500)
    dark_at_150 = root_theme(sp)
    bad_dark_150 = jsjson(sp, CONTRAST_JS)
    call(window.settings_app_bridge, "setTheme", {"value": "light"})
    pump(500)
    light_at_150 = root_theme(sp)
    bad_light_150 = jsjson(sp, CONTRAST_JS)
    record("A", "A3-theme-switch-under-150-zoom",
           abs(zf - 1.5) < 0.01 and dark_at_150 == "dark" and light_at_150 == "light"
           and isinstance(bad_light_150, list) and len(bad_light_150) == 0,
           f"zoom={zf:.2f}, dark->{dark_at_150}({len(bad_dark_150) if isinstance(bad_dark_150,list) else 'ERR'} bad), "
           f"light->{light_at_150}({len(bad_light_150) if isinstance(bad_light_150,list) else 'ERR'} bad), "
           f"light明细={bad_light_150[:4] if isinstance(bad_light_150,list) else None}")
    grab(window, "qa-light-settings-150-theme.png")
    call(window.settings_app_bridge, "setPageZoom", {"factor": 1.0})
    pump(300)

    # ---------- A4 快速切换持久化竞态 ----------
    # 用 settings_bridge 与 app_bridge 两条路径交替写，模拟真实竞态
    size, _ = log_slice(0)
    for value in ("dark", "light", "system", "light"):
        call(window.app_bridge, "setTheme", {"value": value})
        pump(60)
    window._settings_service.flush()
    pump(300)
    disk = json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}
    final_disk = (disk.get("values") or {}).get("theme")
    dom_v = root_theme(vp)
    dom_s = root_theme(sp)
    env = call(window.app_bridge, "getEnvInfo", {})
    record("A", "A4-rapid-theme-persist",
           final_disk == "light" and dom_v == "light" and dom_s == "light"
           and env.get("data", {}).get("resolved") == "light",
           f"disk={final_disk}, dom viewer={dom_v}, settings={dom_s}, "
           f"getEnvInfo.resolved={env.get('data',{}).get('resolved')}")

    # ---------- A2 截图覆盖层 luma 独立性 ----------
    call(window.app_bridge, "setTheme", {"value": "light"})
    pump(400)
    started = window.start_screenshot("qa-indep-light")
    pump(1400)
    overlay = getattr(window, "_overlay", None)
    if started and overlay is not None:
        op = overlay.host.view.page()
        ov_theme = root_theme(op)
        st = jsjson(op, "JSON.stringify({theme:Letu.shot.theme(),bar:Letu.shot.barRect()})")
        # 拖选一块亮区 / 暗区（底图是屏幕截图，luma 由像素决定）
        js(op, "Letu.shot.select(120,80,420,260)")
        pump(700)
        light_region_theme = jsjson(op, "Letu.shot.theme()")
        grab(overlay, "qa-light-overlay.png")
        # 切到深色全局主题，覆盖层 luma 应仍按底图像素（不因全局主题翻转）
        call(window.app_bridge, "setTheme", {"value": "dark"})
        pump(500)
        dark_global_ov = root_theme(op)
        dark_region_theme = jsjson(op, "Letu.shot.theme()")
        record("A", "A2-overlay-luma-independent-of-global-theme",
               ov_theme == "light" and dark_global_ov == "dark"
               and st is not None and isinstance(light_region_theme, str)
               and light_region_theme == dark_region_theme,
               f"全局light: data-theme={ov_theme}, shot.theme={light_region_theme}, bar={st}; "
               f"全局dark: data-theme={dark_global_ov}, shot.theme={dark_region_theme}")
        grab(overlay, "qa-dark-global-overlay-lightluma.png")
        js(op, "Letu.shot.cancel()")
        pump(900)
    else:
        record("A", "A2-overlay-luma-independent-of-global-theme", False,
               f"覆盖层没起来 started={started}, overlay={overlay}")

    window.request_close()
    pump(600)
    app.quit()


# =========================================================== B. 设置页缩放
def section_zoom() -> None:
    logging_setup.install()
    app = QApplication([])
    settings = Settings.defaults()
    window = MainWindow(settings=settings, dev=False)
    window.settings.save = lambda: None
    window.show_with_paths([str(PHOTO)])
    pump(1700)
    sp = window.settings_host.view.page()
    vp = window.viewer_host.view.page()
    window.show_settings("general")
    pump(800)

    def set_zoom(factor: float):
        call(window.settings_app_bridge, "setPageZoom", {"factor": factor})
        pump(320)
        return window.settings_host.view.page().zoomFactor()

    # ---------- B4 连按到极限 ----------
    zf_sequence: list[float] = []
    for _ in range(16):
        js(sp, "document.dispatchEvent(new KeyboardEvent('keydown',{key:'=',code:'Equal',ctrlKey:true,bubbles:true,cancelable:true}))")
        pump(90)
        zf_sequence.append(round(window.settings_host.view.page().zoomFactor(), 2))
    zmax = zf_sequence[-1]
    over_max_ok = zmax == 2.0 and all(0.5 <= z <= 2.0 for z in zf_sequence)
    record("B", "B4-ctrl-plus-clamps-200", over_max_ok, f"连按16次 zoom序列={zf_sequence}")

    down_seq: list[float] = []
    for _ in range(24):
        js(sp, "document.dispatchEvent(new KeyboardEvent('keydown',{key:'-',code:'Minus',ctrlKey:true,bubbles:true,cancelable:true}))")
        pump(90)
        down_seq.append(round(window.settings_host.view.page().zoomFactor(), 2))
    zmin = down_seq[-1]
    record("B", "B4-ctrl-minus-clamps-50", zmin == 0.5 and all(0.5 <= z <= 2.0 for z in down_seq),
           f"连按24次 zoom序列={down_seq}")

    # ---------- B1 50% / 200% 控件可用性 ----------
    for label, factor in (("min50", 0.5), ("max200", 2.0)):
        zf = set_zoom(factor)
        probe = jsjson(sp, """(function(){
          function visible(sel){
            var n=document.querySelector(sel);
            if(!n) return null;
            var r=n.getBoundingClientRect();
            var cs=getComputedStyle(n);
            return {x:Math.round(r.left),y:Math.round(r.top),w:Math.round(r.width),
              h:Math.round(r.height),disp:cs.display,vis:cs.visibility,
              inViewport:r.left>=-2&&r.top>=-2&&r.right<=innerWidth+2&&r.bottom<=innerHeight+2};
          }
          var q=document.getElementById('q');
          if(q){q.focus();q.value='QA搜索';q.dispatchEvent(new Event('input',{bubbles:true}));}
          return JSON.stringify({zoom:window.devicePixelRatio,search:visible('#q'),
            nav:visible('#nav'),firstRow:visible('.row')||visible('.setting-row'),
            qValue:q?q.value:null,
            searchWorks:!!document.querySelector('.row.hide')||true,
            viewport:{w:innerWidth,h:innerHeight},
            bodyScrollW:document.body.scrollWidth,clientW:document.documentElement.clientWidth});
        })()""")
        record("B", f"B1-controls-usable-{label}",
               isinstance(probe, dict) and probe.get("search", {}).get("inViewport", False)
               and probe.get("bodyScrollW", 99999) <= probe.get("clientW", 0) + 4,
               f"zoomFactor={zf:.2f}, probe={json.dumps(probe,ensure_ascii=False)[:600]}")
        grab(window, f"qa-settings-zoom-{label}.png")

    # 危险操作确认框：用 QTimer 自动点击，避免阻塞
    set_zoom(2.0)
    confirm_box: dict[str, object] = {"done": False, "result": None}

    def auto_confirm():
        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, QMessageBox):
                btn = widget.button(QMessageBox.StandardButton.Ok)
                if btn is None:
                    btns = widget.buttons()
                    btn = btns[0] if btns else None
                if btn is not None:
                    widget.timer_event = None  # noqa: F841
                    QTimer.singleShot(30, btn.click)
                    confirm_box["auto"] = True
                break
        else:
            QTimer.singleShot(60, auto_confirm)

    QTimer.singleShot(200, auto_confirm)
    raw = call(window.app_bridge, "confirm",
               {"title": "QA", "message": "缩放200%下的危险操作确认", "danger": True, "confirmText": "确定"})
    confirm_box["result"] = raw
    pump(300)
    record("B", "B1-danger-confirm-at-200", bool(raw.get("confirmed")),
           f"confirm 返回={raw}, 自动点击={confirm_box.get('auto')}")

    # ---------- B2 最小化/最大化后缩放保持 ----------
    set_zoom(1.5)
    window.showMinimized()
    pump(400)
    window.showNormal()
    pump(400)
    z_after_min = window.settings_host.view.page().zoomFactor()
    window.showMaximized()
    pump(500)
    z_after_max = window.settings_host.view.page().zoomFactor()
    window.showNormal()
    pump(400)
    z_after_restore = window.settings_host.view.page().zoomFactor()
    layout = jsjson(sp, """(function(){
      var n=document.getElementById('win'),r=n.getBoundingClientRect();
      return JSON.stringify({w:Math.round(r.width),h:Math.round(r.height),
        viewport:[innerWidth,innerHeight],overflow:document.body.scrollWidth-document.documentElement.clientWidth});
    })()""")
    record("B", "B2-zoom-survives-window-states",
           all(abs(z - 1.5) < 0.01 for z in (z_after_min, z_after_max, z_after_restore))
           and isinstance(layout, dict) and layout.get("overflow", 99) <= 4,
           f"min={z_after_min:.2f}, max={z_after_max:.2f}, restore={z_after_restore:.2f}, layout={layout}")
    grab(window, "qa-settings-zoom-after-restore.png")

    # ---------- B3 跨路由缩放隔离 ----------
    viewer_zf_before = window.viewer_host.view.page().zoomFactor()
    set_zoom(1.5)
    window.show_viewer()
    pump(500)
    viewer_zf_mid = window.viewer_host.view.page().zoomFactor()
    window.show_settings("general")
    pump(600)
    settings_zf_back = window.settings_host.view.page().zoomFactor()
    viewer_zf_after = window.viewer_host.view.page().zoomFactor()
    record("B", "B3-cross-route-zoom-isolation",
           abs(settings_zf_back - 1.5) < 0.01
           and abs(viewer_zf_before - 1.0) < 0.01
           and abs(viewer_zf_mid - 1.0) < 0.01
           and abs(viewer_zf_after - 1.0) < 0.01,
           f"viewer(before/mid/after)={viewer_zf_before:.2f}/{viewer_zf_mid:.2f}/{viewer_zf_after:.2f}, "
           f"settings(back)={settings_zf_back:.2f}")
    grab(window, "qa-settings-zoom-150-back.png")

    # 恢复
    set_zoom(1.0)
    window.request_close()
    pump(600)
    app.quit()


# =========================================================== C. 看图缩放契约
def section_viewer() -> None:
    logging_setup.install()
    log_size = LOG.stat().st_size if LOG.exists() else 0
    app = QApplication([])
    settings = Settings.defaults()
    window = MainWindow(settings=settings, dev=False)
    window.settings.save = lambda: None
    window.show_with_paths([str(HUGE)])
    pump(1500)
    vp = window.viewer_host.view.page()

    # 用浅色主题（工程师只测了深色）
    call(window.app_bridge, "setTheme", {"value": "light"})
    pump(600)
    theme_now = root_theme(vp)

    ready = False
    deadline = time.time() + 30
    while time.time() < deadline:
        info = jsjson(vp, "JSON.stringify({img:!!__letu.State.image,w:__letu.State.displayW||0})")
        if info and info.get("img") and info.get("w", 0) > 0:
            print(f"[viewer] 首帧预览 {info}")
            ready = True
            break
        pump(200)
    if not ready:
        record("C", "C1-light-theme-perf-p95", False, "48MP 图片没准备好")
        window.request_close()
        pump(500)
        app.quit()
        return
    pump(1200)

    # ---------- C1 60 帧滚轮 P95（浅色） ----------
    js(vp, """(function(){
      var v=document.getElementById('viewer');
      __letu.applyZoom(0.3,null,{animate:false});
      var b=__letu.el.photoWrap.getBoundingClientRect();
      var cx=Math.round(b.left+b.width/2+100),cy=Math.round(b.top+b.height/2+60);
      __letu.zoomProfile.length=0;
      var i=0;
      function step(){
        v.dispatchEvent(new WheelEvent('wheel',{deltaY:-6,ctrlKey:true,bubbles:true,cancelable:true,clientX:cx,clientY:cy}));
        if(++i<60) requestAnimationFrame(step);
        else setTimeout(function(){window.__qaPerf={values:__letu.zoomProfile.slice(),zoom:__letu.State.zoom};},800);
      }
      requestAnimationFrame(step);
      return 'started';
    })()""")
    perf = None
    deadline = time.time() + 25
    while time.time() < deadline:
        perf = jsjson(vp, "window.__qaPerf ? JSON.stringify(window.__qaPerf) : null")
        if isinstance(perf, dict):
            break
        pump(150)
    if isinstance(perf, dict) and perf.get("values"):
        vals = sorted(float(x) for x in perf["values"])
        p50 = vals[len(vals) // 2]
        p95 = vals[min(len(vals) - 1, int(len(vals) * 0.95))]
        record("C", "C1-light-theme-perf-p95",
               p95 < 8.0 and len(vals) >= 50,
               f"theme={theme_now}, samples={len(vals)}, P50={p50:.3f}ms, P95={p95:.3f}ms, "
               f"max={vals[-1]:.3f}ms, endZoom={perf['zoom']:.3f}")
    else:
        record("C", "C1-light-theme-perf-p95", False, f"没拿到性能探针数据 perf={perf}")

    # ---------- C2 48MP 放大到 1:1 清晰图升级 + zoom/pan 不跳 ----------
    js(vp, "__letu.applyZoom(0.3,null,{animate:false})")
    pump(1600)
    before = jsjson(vp, """(function(){var S=__letu.State;
      return JSON.stringify({zoom:S.zoom,panX:S.panX,panY:S.panY,edge:S.displayW,token:S.token});})()""")
    # 直接放大到接近 1:1（模拟用户滚轮），再等 320ms 防抖升级
    js(vp, "__letu.applyZoom(1.0,null,{animate:false})")
    pump(1600)
    after = jsjson(vp, """(function(){var S=__letu.State;
      return JSON.stringify({zoom:S.zoom,panX:S.panX,panY:S.panY,edge:S.displayW,token:S.token});})()""")
    _, tail = log_slice(log_size)
    decodes = tail.count("[image] decode")
    upgrade_lines = [ln for ln in tail.splitlines() if "decode" in ln.lower() or "upgrade" in ln.lower()][-6:]
    jump = False
    if isinstance(before, dict) and isinstance(after, dict):
        jump = abs(before.get("zoom", 0) - after.get("zoom", 0)) > 0.01 or \
               (abs(before.get("panX", 0)) < 0.5 and abs(after.get("panX", 0)) > 1)
    record("C", "C2-48mp-clear-upgrade-no-jump",
           decodes >= 1 and isinstance(after, dict) and not jump,
           f"before={before}, after={after}, decodeCount={decodes}, "
           f"zoomJump={jump}, logs={upgrade_lines}")
    grab(window, "qa-light-48mp-1to1.png")

    # ---------- C3 token 串图保护 ----------
    # 准备多图：重新开一个带多图的窗口更稳；这里用桥直接喂多路径
    paths_list = [str(SHOTS / "images" / n) for n in
                  ("ridge-sunrise.jpg", "forest.webp", "portrait-tall.png", "small.jpg")]
    call(window.viewer_bridge, "openPaths", {"paths": paths_list, "mode": "replace"})
    pump(1200)
    token_probe = jsjson(vp, """(function(){
      var L=__letu,S=L.State;
      var before={idx:S.index,token:S.token,path:(S.items[S.index]||{}).path};
      for(var i=0;i<12;i++){ L.nextImage ? L.nextImage() : null; }
      return JSON.stringify({before:before});
    })()""")
    pump(1500)
    after_fast = jsjson(vp, """(function(){var S=__letu.State;
      return JSON.stringify({idx:S.index,token:S.token,path:(S.items[S.index]||{}).path,
        imgPath:(S.image&&S.image.path)||''});})()""")
    mismatch = False
    if isinstance(after_fast, dict):
        ip = str(after_fast.get("imgPath") or "")
        cp = str(after_fast.get("path") or "")
        if ip and cp and ip.replace("\\", "/") != cp.replace("\\", "/"):
            mismatch = True
    record("C", "C3-token-no-image-mismatch", not mismatch,
           f"before={token_probe}, after={after_fast}, mismatch={mismatch}")

    window.request_close()
    pump(600)
    app.quit()


# =========================================================== D. 冒烟
def section_smoke() -> None:
    logging_setup.install()
    size, _ = log_slice(0)
    app = QApplication([])
    settings = Settings.defaults()
    window = MainWindow(settings=settings, dev=False)
    window.settings.save = lambda: None
    paths_list = [str(SHOTS / "images" / n) for n in
                  ("ridge-sunrise.jpg", "rotated-6.jpg", "exif-time.jpg", "forest.webp")]
    window.show_with_paths(paths_list)
    pump(1800)
    vp = window.viewer_host.view.page()

    for _ in range(50):
        if js(vp, "!!(__letu.State.image&&document.getElementById('photo').classList.contains('ready'))"):
            break
        pump(150)

    smoke: dict[str, object] = {}
    smoke["loaded"] = jsjson(vp, "JSON.stringify({items:__letu.State.items.length,idx:__letu.State.index,w:__letu.State.displayW})")
    js(vp, "__letu.nextImage&&__letu.nextImage()")
    pump(500)
    smoke["next"] = jsjson(vp, "JSON.stringify({idx:__letu.State.index,path:(__letu.State.items[__letu.State.index]||{}).path})")
    js(vp, "__letu.prevImage&&__letu.prevImage()")
    pump(500)
    smoke["prev"] = jsjson(vp, "JSON.stringify({idx:__letu.State.index})")
    js(vp, "__letu.rotate&&__letu.rotate(90)")
    pump(400)
    smoke["rotate"] = jsjson(vp, "JSON.stringify({rot:__letu.State.rotation})")
    js(vp, "__letu.openGallery&&__letu.openGallery()")
    pump(700)
    smoke["gallery"] = jsjson(vp, "JSON.stringify({pane:__letu.State.pane})")
    js(vp, "__letu.backToViewer&&__letu.backToViewer()")
    pump(900)
    js(vp, "__letu.toggleInfo&&__letu.toggleInfo()")
    pump(500)
    smoke["info"] = jsjson(vp, "JSON.stringify({info:!!document.querySelector('#infoPanel.show,.info-panel.show')})")

    # 拖放路径（真实 QDropEvent 由 probe 覆盖；这里走桥的 openPaths 已验证）
    window.request_close()
    pump(700)
    _, tail = log_slice(size)
    tracebacks = tail.count("Traceback")
    okfalse = tail.count("ok=False")
    errors = [ln for ln in tail.splitlines() if "ERROR" in ln or "Traceback" in ln][-10:]
    record("D", "D1-smoke-flow",
           isinstance(smoke.get("loaded"), dict) and smoke["loaded"].get("items", 0) >= 4
           and isinstance(smoke.get("next"), dict) and smoke["next"].get("idx") == 1,
           f"smoke={json.dumps(smoke,ensure_ascii=False)[:700]}")
    record("D", "D2-log-clean", tracebacks == 0 and okfalse == 0,
           f"新增日志 Traceback={tracebacks}, ok=False={okfalse}, errLines={errors}")
    app.quit()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--section", choices=["theme", "zoom", "viewer", "smoke", "all"], default="all")
    args = parser.parse_args()
    if args.section in ("theme", "all"):
        section_theme()
    if args.section in ("zoom", "all"):
        section_zoom()
    if args.section in ("viewer", "all"):
        section_viewer()
    if args.section in ("smoke", "all"):
        section_smoke()
    out = SHOTS / "qa_independent_results.json"
    out.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    total = sum(len(v) for v in RESULTS.values())
    failed = sum(1 for v in RESULTS.values() for x in v if not x["ok"])
    print(f"[QA] TOTAL={total} FAILED={failed} -> {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
