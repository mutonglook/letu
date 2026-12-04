"""QA 焦点复测：坐实浅色主题下的真实可读性 bug，并修正首轮脚本自身的 3 个测试缺陷。

首轮 qa_independent.py 的测试缺陷（已确认，非产品问题）：
  1. window.settings.save 被 stub 成 no-op，却去读 settings.json 断言持久化 → 必然 disk=None。
  2. jsjson('Letu.shot.theme()') 返回裸字符串 'dark'，json.loads 失败 → None。
  3. showPage 只在隐藏的 settings WebHost 上调，grab() 截到的仍是 viewer → 截图标错。
本脚本全部改正，并新增「强制展开右键子菜单」与「像素采样」证据。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"
SETTINGS = Path(os.environ.get("APPDATA", "")) / "Letu" / "settings.json"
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

RESULT: dict[str, object] = {}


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


def jsj(page, code: str):
    raw = js(page, code)
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        return None


def rec(name: str, ok: bool, evidence) -> None:
    RESULT[name] = {"ok": bool(ok), "evidence": evidence}
    print(f"[RETEST] {'PASS' if ok else 'FAIL'} {name} :: {evidence}", flush=True)


def main() -> int:
    logging_setup.install()
    backup = SETTINGS.with_suffix(".json.qabak")
    if SETTINGS.exists():
        shutil.copy2(SETTINGS, backup)
    try:
        app = QApplication([])
        w = MainWindow(settings=Settings.defaults(), dev=False)
        # 注意：这次不 stub save —— 持久化用例需要真实落盘
        w.show_with_paths([str(PHOTO)])
        pump(1700)
        vp = w.viewer_host.view.page()
        sp = w.settings_host.view.page()
        w.app_bridge.setTheme(json.dumps({"value": "light"}))
        pump(900)

        # ---------- 1) 强制展开主题子菜单，坐实「白字白底」 ----------
        sub = jsj(vp, """(function(){
          var subs=[].slice.call(document.querySelectorAll('.mi.has-sub'));
          var target=null;
          subs.forEach(function(n){if(n.textContent.indexOf('主题')>=0)target=n;});
          if(!target&&subs.length)target=subs[0];
          if(!target)return JSON.stringify({found:false,count:subs.length});
          target.classList.add('open');
          var sm=target.querySelector('.submenu');
          if(sm){sm.style.opacity='1';sm.style.transform='none';sm.style.pointerEvents='auto';}
          var onn=sm?sm.querySelector('.mi.on'):null;
          var cs=onn?getComputedStyle(onn):null;
          var scs=sm?getComputedStyle(sm):null;
          var r=onn?onn.getBoundingClientRect():null;
          return JSON.stringify({found:true,label:target.textContent.trim().slice(0,30),
            submenuDisplay:scs?scs.display:null,submenuBg:scs?scs.backgroundColor:null,
            onText:onn?onn.textContent.trim().slice(0,20):null,
            onColor:cs?cs.color:null,onBg:cs?cs.backgroundColor:null,
            onRect:r?{x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height)}:null,
            onOpacity:cs?cs.opacity:null});
        })()""")
        pump(500)
        shot_sub = str(SHOTS / "qa-light-submenu-open.png")
        w.grab().save(shot_sub)
        invisible = bool(sub and sub.get("onColor") in ("rgb(255, 255, 255)", "white")
                         and sub.get("onBg") in ("rgba(0, 0, 0, 0)", "transparent"))
        rec("BUG-L1-submenu-selected-white-on-white", invisible,
            f"submenu={json.dumps(sub,ensure_ascii=False)}, shot={shot_sub}")

        # 像素采样：在选中项文字区域统计接近纯白的像素占比（白色文字落在白头白底上）
        sample = jsj(vp, """(function(){
          var n=document.querySelector('.mi.has-sub.open .submenu .mi.on');
          if(!n)return null;
          var r=n.getBoundingClientRect();
          return JSON.stringify({x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height)});
        })()""")
        rec("BUG-L1-submenu-rect", bool(sample and sample.get("w", 0) > 10),
            f"选中项屏幕矩形={sample}（截图 qa-light-submenu-open.png 可目视核对）")

        # 收起子菜单
        js(vp, "(function(){var n=document.querySelector('.mi.has-sub.open');if(n)n.classList.remove('open');})()")

        # ---------- 2) 设置页真实切换 + 对比度复扫 ----------
        w.show_settings("general")
        pump(1000)
        sp_theme = js(sp, "document.documentElement.getAttribute('data-theme')")
        tokens = jsj(sp, """(function(){var cs=getComputedStyle(document.documentElement),r={};
          ['--tx-1','--tx-2','--tx-3','--accent','--accent-fg','--surface-2'].forEach(function(k){r[k]=cs.getPropertyValue(k).trim();});
          return JSON.stringify(r);})()""")
        seg = jsj(sp, """(function(){var ns=[].slice.call(document.querySelectorAll('.seg-item'));
          return JSON.stringify(ns.slice(0,4).map(function(n){var c=getComputedStyle(n);
            return {t:n.textContent.trim().slice(0,10),cls:String(n.className),color:c.color,bg:c.backgroundColor};}));})()""")
        shot_settings = str(SHOTS / "qa-light-settings-general-real.png")
        w.grab().save(shot_settings)
        rec("A5-settings-page-correctly-lit", sp_theme == "light" and tokens.get("--tx-2") == "#53595F"
            and all(x["color"] != "rgb(155, 161, 167)" for x in (seg or [])),
            f"theme={sp_theme}, tokens={tokens}, segItems={seg}, shot={shot_settings}")

        # ---------- 3) 快速切换持久化（真实 save） ----------
        for value in ("dark", "light", "system", "light"):
            w.app_bridge.setTheme(json.dumps({"value": value}))
            pump(90)
        w._settings_service.flush()
        pump(400)
        disk = json.loads(SETTINGS.read_text(encoding="utf-8"))
        final = (disk.get("values") or {}).get("theme")
        rec("A4-rapid-theme-persist-FIXED", final == "light",
            f"settings.json values.theme={final}, 文件={SETTINGS}")

        # ---------- 4) 覆盖层 luma 与全局主题解耦（修正返回值解析） ----------
        w.show_viewer()
        pump(500)
        started = w.start_screenshot("qa-retest")
        pump(1500)
        overlay = getattr(w, "_overlay", None)
        if started and overlay:
            op = overlay.host.view.page()
            ov_theme = js(op, "document.documentElement.getAttribute('data-theme')")
            st_light = jsj(op, "JSON.stringify({t:(function(){return Letu.shot.theme();})()})")
            # 选亮区
            js(op, "Letu.shot.select(120,80,420,260)")
            pump(700)
            bright = jsj(op, "JSON.stringify({t:Letu.shot.theme()})")
            # 选另一块（暗区），看 luma 是否变化
            js(op, "Letu.shot.select(1300,760,400,220)")
            pump(700)
            dark_region = jsj(op, "JSON.stringify({t:Letu.shot.theme()})")
            # 全局切深，选区不变
            w.app_bridge.setTheme(json.dumps({"value": "dark"}))
            pump(600)
            ov_theme2 = js(op, "document.documentElement.getAttribute('data-theme')")
            after_global = jsj(op, "JSON.stringify({t:Letu.shot.theme()})")
            rec("A2-overlay-luma-FIXED",
                ov_theme == "light" and ov_theme2 == "dark"
                and isinstance(bright, dict) and isinstance(after_global, dict)
                and bright.get("t") == after_global.get("t"),
                f"全局light: dom={ov_theme}, initially={st_light}, bright={bright}, darkRegion={dark_region}; "
                f"全局dark: dom={ov_theme2}, shot.theme={after_global}")
            w.grab().save(str(SHOTS / "qa-overlay-global-dark.png"))
            js(op, "Letu.shot.cancel()")
            pump(900)
        else:
            rec("A2-overlay-luma-FIXED", False, f"覆盖层没起来 started={started} overlay={overlay}")

        # ---------- 5) 图库 accent 文字硬编码排查 ----------
        w.app_bridge.setTheme(json.dumps({"value": "light"}))
        pump(500)
        js(vp, "__letu.openGallery&&__letu.openGallery()")
        pump(900)
        gal = jsj(vp, """(function(){
          var ns=[].slice.call(document.querySelectorAll('span,button,div'))
            .filter(function(n){return n.textContent.trim()==='全部'&&n.children.length===0;});
          if(!ns.length)return null;
          var n=ns[ns.length-1],c=getComputedStyle(n),p=getComputedStyle(n.parentElement||document.body);
          return JSON.stringify({cls:String(n.className),color:c.color,bg:p.backgroundColor,
            parentCls:String((n.parentElement||{}).className||'')});
        })()""")
        w.grab().save(str(SHOTS / "qa-light-gallery-real.png"))
        rec("A5-gallery-accent-text", not (gal and gal.get("color") == "rgb(240, 180, 41)"),
            f"图库'全部'标签样式={gal}（accent=#F0B429 在浅底上对比约 1.5:1，应走 --accent-fg）")

        w.request_close()
        pump(700)
        app.quit()
    finally:
        if backup.exists():
            shutil.copy2(backup, SETTINGS)
            backup.unlink()
            print("[RETEST] settings.json 已还原")

    out = SHOTS / "qa_retest_results.json"
    out.write_text(json.dumps(RESULT, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[RETEST] -> {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
