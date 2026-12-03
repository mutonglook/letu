"""QA 焦点复测 D：用真实导出的 API 做冒烟（首轮用了未导出的 nextImage/rotate，测试缺陷）。

覆盖：打开/导航/旋转翻转/图库/EXIF/剪贴板/截图导出 PNG/热键/右键菜单/退出日志。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
IMG = SHOTS / "images"
APPDATA = Path(os.environ.get("APPDATA", ""))
LOG = APPDATA / "Letu" / "logs" / "letu.log"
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

RESULT: dict[str, object] = {}
user32 = ctypes.windll.user32
WM_HOTKEY = 0x0312
HOTKEY_ID = 0xA100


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


def call(bridge, name, payload=None):
    raw = getattr(bridge, name)(json.dumps(payload or {}, ensure_ascii=False))
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return {"raw": raw}
    return raw


def rec(name, ok, ev):
    RESULT[name] = {"ok": bool(ok), "evidence": ev}
    print(f"[SMOKE] {'PASS' if ok else 'FAIL'} {name} :: {ev}", flush=True)


def main():
    logging_setup.install()
    size = LOG.stat().st_size if LOG.exists() else 0
    app = QApplication([])
    w = MainWindow(settings=Settings.defaults(), dev=False)
    w.settings.save = lambda: None
    paths_list = [str(IMG / n) for n in
                  ("ridge-sunrise.jpg", "rotated-6.jpg", "exif-time.jpg", "forest.webp")]
    w.show_with_paths(paths_list)
    pump(1800)
    vp = w.viewer_host.view.page()
    for _ in range(60):
        if jsj(vp, "!!(__letu.State.image&&document.getElementById('photo').classList.contains('ready'))"):
            break
        pump(150)

    loaded = jsj(vp, """(function(){var S=__letu.State;
      return JSON.stringify({items:S.items.length,idx:S.index,w:S.displayW||0,token:S.token});})()""")
    rec("D1-open-and-load", bool(loaded and loaded.get("items", 0) >= 4),
        f"loaded={loaded}")

    # 真实导出 API：navigate(delta)
    i0 = jsj(vp, "__letu.State.index")
    js(vp, "__letu.navigate(1)")
    pump(500)
    i1 = jsj(vp, "__letu.State.index")
    js(vp, "__letu.navigate(-1)")
    pump(500)
    i2 = jsj(vp, "__letu.State.index")
    rec("D2-prev-next", i1 != i0 and i2 == i0, f"idx {i0}->{i1}->{i2}")

    # 旋转 / 翻转（桥 API）
    rot = call(w.viewer_bridge, "rotate", {"dir": "cw"})
    flip = call(w.viewer_bridge, "flip", {})
    state = jsj(vp, "JSON.stringify({rot:__letu.State.rotation,flip:__letu.State.flipped})")
    rec("D3-rotate-flip", bool(rot.get("ok") and flip.get("ok"))
        and state.get("rot", 0) in (90, 180, 270) and state.get("flip") is True,
        f"rotate={rot.get('data')}, flip={flip.get('data')}, DOM={state}")

    # 图库进出
    call(w.viewer_bridge, "enterGallery", {})
    pump(700)
    pane_gal = jsj(vp, "__letu.State.pane")
    js(vp, "__letu.backToViewer()")
    pump(900)
    pane_back = jsj(vp, "__letu.State.pane")
    rec("D4-gallery-in-out", pane_gal == "gallery" and pane_back == "viewer",
        f"pane {pane_gal}->{pane_back}")

    # EXIF（切到带 EXIF 的那张）
    idxs = jsj(vp, """(function(){var S=__letu.State;
      return JSON.stringify(S.items.map(function(x,i){return [i,x.name];}));})()""")
    exif_idx = next((i for i, n in (idxs or []) if "exif" in n.lower()), None)
    info = None
    if exif_idx is not None:
        js(vp, f"__letu.goToIndex({exif_idx})")
        pump(800)
        info = call(w.viewer_bridge, "getInfo", {})
    js(vp, "__letu.toggleInfo()")
    pump(400)
    panel = jsj(vp, """(function(){var n=document.getElementById('infoPanel');
      return n?{cls:String(n.className),text:(n.textContent||'').trim().slice(0,50)}:null;})()""")
    rec("D5-exif-info-panel",
        bool(info and info.get("ok") and panel and "show" in panel.get("cls", "")),
        f"items={idxs}, getInfo.ok={info.get('ok') if info else None}, panel={panel}")

    # 右键菜单可开
    menu = jsj(vp, """(function(){document.getElementById('btnMenu').click();
      var m=document.getElementById('ctxMenu');
      return m?{cls:String(m.className),items:m.querySelectorAll('.mi').length}:null;})()""")
    rec("D6-context-menu", bool(menu and "open" in menu.get("cls", "") and menu.get("items", 0) >= 6),
        f"menu={menu}")
    js(vp, "(function(){var m=document.getElementById('ctxMenu');if(m)m.classList.remove('open');})()")

    # 剪贴板（复制当前图片）
    copied = call(w.viewer_bridge, "copyCurrent", {})
    clip = QGuiApplication.clipboard().mimeData().hasImage()
    rec("D7-clipboard-image", bool(copied.get("ok")) and clip,
        f"copyCurrent={copied.get('ok')}, clipboard.hasImage={clip}")

    # 截图导出 PNG + luma token 在浅/深全局主题下一致
    w.app_bridge.setTheme(json.dumps({"value": "light"}))
    pump(500)
    started = w.start_screenshot("qa-smoke")
    pump(1400)
    overlay = getattr(w, "_overlay", None)
    if started and overlay:
        op = overlay.host.view.page()
        shot_tokens_light = jsj(op, """(function(){var cs=getComputedStyle(document.documentElement),r={};
          ['--shot-base','--shot-panel','--shot-bar-dark','--shot-ink','--shot-border'].forEach(function(k){
            r[k]=cs.getPropertyValue(k).trim();});return JSON.stringify(r);})()""")
        js(op, "Letu.shot.select(300,200,420,280)")
        pump(600)
        target = SHOTS / "qa-smoke-export.png"
        committed = call(overlay.host.app_bridge if hasattr(overlay.host, "app_bridge") else w.app_bridge,
                         "log", {"level": "info", "msg": "qa smoke commit via JS"})
        export = jsj(op, f"""JSON.stringify(Letu.shot.exportAs({{action:'save',savePath:{json.dumps(str(target))}}}))""")
        pump(600)
        exists = target.exists() and target.stat().st_size > 1000
        # 全局切深，重读 shot token
        w.app_bridge.setTheme(json.dumps({"value": "dark"}))
        pump(500)
        shot_tokens_dark = jsj(op, """(function(){var cs=getComputedStyle(document.documentElement),r={};
          ['--shot-base','--shot-panel','--shot-bar-dark','--shot-ink','--shot-border'].forEach(function(k){
            r[k]=cs.getPropertyValue(k).trim();});return JSON.stringify(r);})()""")
        rec("D8-shot-export-png", exists,
            f"export={export}, png={target}, bytes={target.stat().st_size if exists else 0}")
        rec("D9-shot-tokens-theme-invariant", shot_tokens_light == shot_tokens_dark,
            f"light={shot_tokens_light}, dark={shot_tokens_dark}")
        js(op, "Letu.shot.cancel()")
        pump(800)

    # 热键路径（PostThreadMessage WM_HOTKEY，环境等价路径）
    before_size = LOG.stat().st_size if LOG.exists() else 0
    hwnd = int(w.winId())
    tid = user32.GetWindowThreadProcessId(hwnd, None)
    posted = bool(user32.PostThreadMessageW(tid, WM_HOTKEY, HOTKEY_ID, 0))
    pump(1200)
    with open(LOG, "rb") as fh:
        fh.seek(before_size)
        tail = fh.read().decode("utf-8", errors="ignore")
    rec("D10-hotkey-ctrl-shift-s", posted and "hotkey fired action=screenshot" in tail,
        f"posted={posted}, logHasHotkey={'hotkey fired action=screenshot' in tail}")
    ov2 = getattr(w, "_overlay", None)
    if ov2 is not None:
        ov2.close()
        pump(500)

    w.request_close()
    pump(800)
    with open(LOG, "rb") as fh:
        fh.seek(size)
        tail = fh.read().decode("utf-8", errors="ignore")
    tb = tail.count("Traceback")
    okf = tail.count("ok=False")
    errs = [ln for ln in tail.splitlines() if "ERROR" in ln or "Traceback" in ln][-8:]
    rec("D11-log-clean-on-exit", tb == 0 and okf == 0, f"Traceback={tb}, ok=False={okf}, errs={errs}")
    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
