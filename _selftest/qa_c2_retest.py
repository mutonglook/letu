"""QA 焦点复测 C2：直接在页面内逐帧采样，抓住「清晰图异步升级」那一帧，
验证 zoom/pan 不在升级瞬间跳变，并核对 716px 预览 + 320ms 防抖。

首轮 qa_independent.py 的 C2 断言是错的：它先人为 applyZoom(0.3→1.0) 再比较
首尾 zoom，当然会变。本脚本改为在升级前后紧邻的两帧比较。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
HUGE = SHOTS / "images" / "huge-48mp.jpg"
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
    box = {"v": None, "d": False}
    page.runJavaScript(code, lambda v: (box.update(v=v, d=True)))
    end = time.time() + 10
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


def main():
    logging_setup.install()
    app = QApplication([])
    w = MainWindow(settings=Settings.defaults(), dev=False)
    w.settings.save = lambda: None
    w.show_with_paths([str(HUGE)])
    pump(1500)
    vp = w.viewer_host.view.page()

    # 等 716px 预览
    first = None
    for _ in range(80):
        first = jsj(vp, """(function(){var S=__letu.State;
          return JSON.stringify({img:!!S.image,w:S.displayW||0,zoom:S.zoom,token:S.token});})()""")
        if first and first.get("img") and first.get("w", 0) > 0:
            break
        pump(200)
    print("[C2] first preview:", first, flush=True)
    if not (first and first.get("w", 0) > 0):
        print("[C2] FAIL 没等到预览")
        w.request_close(); pump(400); app.quit(); return 1

    # 在页面内逐帧采样，然后触发放大：采样跨越整个异步升级
    js(vp, """(function(){
      window.__qaFrames=[];
      window.__qaStart=performance.now();
      window.__qaSampling=true;
      function tick(){
        if(!window.__qaSampling)return;
        var S=__letu.State;
        window.__qaFrames.push([+(performance.now()-window.__qaStart).toFixed(1),
          +(S.displayW||0),+S.zoom.toFixed(5),+S.panX.toFixed(3),+S.panY.toFixed(3),S.token||'']);
        requestAnimationFrame(tick);
      }
      requestAnimationFrame(tick);
      __letu.applyZoom(1.0,null,{animate:false});
      window.__qaTriggered=performance.now();
      return 'armed';
    })()""")
    pump(2600)
    frames = jsj(vp, "JSON.stringify({frames:window.__qaFrames,trigger:window.__qaTriggered-window.__qaStart})")
    js(vp, "window.__qaSampling=false")
    if not frames or not frames.get("frames"):
        print("[C2] FAIL 没采到帧", frames)
        w.request_close(); pump(400); app.quit(); return 1

    fr = frames["frames"]
    trigger = frames.get("trigger", 0)
    # 找到 displayW 从 716 变成更大的那一帧
    idx = None
    for i in range(1, len(fr)):
        if fr[i - 1][1] <= 720 and fr[i][1] > 1000:
            idx = i
            break
    if idx is None:
        # 可能首帧就已是清晰图：找任意 displayW 跳变
        for i in range(1, len(fr)):
            if fr[i][1] != fr[i - 1][1]:
                idx = i
                break
    passed = False
    detail = ""
    if idx:
        before, after = fr[idx - 1], fr[idx]
        dz = abs(after[2] - before[2])
        dx = abs(after[3] - before[3])
        dy = abs(after[4] - before[4])
        delay = after[0] - trigger
        passed = dz < 0.001 and dx < 0.5 and dy < 0.5 and delay >= 280 and before[1] <= 720
        detail = (f"预览边={before[1]}px→清晰边={after[1]}px, 升级延迟≈{delay:.0f}ms, "
                  f"zoomBefore={before[2]} zoomAfter={after[2]} Δz={dz:.5f}, "
                  f"pan Δ=({dx:.3f},{dy:.3f}), token {before[5]}→{after[5]}, "
                  f"frames={len(fr)}")
    else:
        detail = f"未观测到 displayW 跳变（帧数={len(fr)}, 首帧={fr[0]}, 末帧={fr[-1]}）"
    print(f"[C2] {'PASS' if passed else 'FAIL'} 清晰图升级 zoom/pan 不跳 :: {detail}", flush=True)

    w.grab().save(str(SHOTS / "qa-48mp-upgrade-final.png"))
    w.request_close()
    pump(500)
    app.quit()
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
