"""性能3：48MP 图连续 60 帧滚轮的 applyZoom 耗时 / 锚点漂移 / 预热去重。

依赖 viewer.js 的 `__letu.zoomProfile` 轻量探针（只记录、不参与业务）。

用法：python _selftest/zoom_perf_case.py
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SHOTS = Path(__file__).resolve().parent
PHOTO = SHOTS / "images" / "huge-48mp.jpg"

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer",
)

from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import logging_setup  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

LOG = Path(os.environ.get("APPDATA", "")) / "Letu" / "logs" / "letu.log"


def pump(milliseconds: int) -> None:
    deadline = time.time() + milliseconds / 1000.0
    while time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


def main() -> int:
    logging_setup.install()
    log_size = LOG.stat().st_size if LOG.exists() else 0
    app = QApplication([])
    window = MainWindow(settings=Settings.defaults(), dev=False)
    window.settings.save = lambda: None
    window.show_with_paths([str(PHOTO)])
    page = window.viewer_host.view.page()

    def js(code: str):
        box: dict[str, object] = {"done": False, "value": None}

        def got(value) -> None:
            box["value"] = value
            box["done"] = True

        page.runJavaScript(code, got)
        deadline = time.time() + 8
        while not box["done"] and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        return box["value"]

    # 等首张预览解码完成
    ready = False
    deadline = time.time() + 25
    while time.time() < deadline:
        state = js("JSON.stringify({img:!!window.__letu.State.image,"
                   "w:window.__letu.State.displayW||0,zoom:window.__letu.State.zoom})")
        if isinstance(state, str) and state.strip().startswith("{"):
            info = json.loads(state)
            if info.get("img") and info.get("w", 0) > 0:
                print("[perf] 首帧预览", info)
                ready = True
                break
        else:
            print("[perf] 等待页面就绪:", repr(state))
        pump(200)
    if not ready:
        print("[perf] FAIL 图片没准备好")
        return 1
    pump(1200)  # 等 320ms 防抖后的清晰图升级完成

    js("""(function(){
      var v = document.getElementById('viewer');
      // 先放到「图像大于视口」的档位：fit 态 pan 被夹成 0，
      // 任何光标锚点都谈不上保持（不是 applyZoom 的问题）。
      __letu.applyZoom(0.3, null, {animate:false});
      var wrapBox = __letu.el.photoWrap.getBoundingClientRect();
      var cx = Math.round(wrapBox.left + wrapBox.width / 2 + 100);
      var cy = Math.round(wrapBox.top + wrapBox.height / 2 + 60);
      function point() {
        var wrap = __letu.el.photoWrap;
        var bounds = wrap.getBoundingClientRect();
        var st = {w: wrap.clientWidth || 1, h: wrap.clientHeight || 1};
        var S = __letu.State;
        var dx = (cx - bounds.left) - st.w / 2;
        var dy = (cy - bounds.top) - st.h / 2;
        return {x: (dx - S.panX) / S.zoom, y: (dy - S.panY) / S.zoom};
      }
      window.__perfBefore = point();
      __letu.zoomProfile.length = 0;
      window.__perfDone = null;
      var i = 0;
      function step() {
        v.dispatchEvent(new WheelEvent('wheel', {
          deltaY: -6, ctrlKey: true, bubbles: true, cancelable: true,
          clientX: cx, clientY: cy
        }));
        i += 1;
        if (i < 60) {
          requestAnimationFrame(step);
        } else {
          setTimeout(function () {
            var after = point();
            window.__perfDone = {
              values: __letu.zoomProfile.slice(),
              drift: Math.hypot(after.x - window.__perfBefore.x,
                                after.y - window.__perfBefore.y),
              zoom: __letu.State.zoom,
              displayW: __letu.State.displayW || 0
            };
          }, 900);
        }
      }
      requestAnimationFrame(step);
      return 'started';
    })()""")

    result = None
    deadline = time.time() + 25
    while time.time() < deadline:
        raw = js("window.__perfDone ? JSON.stringify(window.__perfDone) : null")
        if isinstance(raw, str) and raw.startswith("{"):
            result = json.loads(raw)
            break
        pump(150)
    if result is None:
        print("[perf] FAIL 60 帧滚轮没有跑完")
        return 1

    values = sorted(float(v) for v in result["values"])
    if not values:
        print("[perf] FAIL zoomProfile 为空")
        return 1
    p50 = statistics.median(values)
    p95 = values[min(len(values) - 1, int(len(values) * 0.95))]
    print(f"[perf] applyZoom 调用 {len(values)} 次 / P50 {p50:.3f} ms / P95 {p95:.3f} ms "
          f"/ max {values[-1]:.3f} ms")
    print(f"[perf] 锚点漂移 {result['drift']:.4f} px / 结束 zoom {result['zoom']:.4f} "
          f"/ 解码边 {result['displayW']}")

    # 单独触发一次明显放大，验证 320ms 防抖后的清晰图升级仍会发 decode
    js("__letu.applyZoom(0.3, null, {animate:false})")
    pump(1800)
    # 预热去重：整个流程只读一次日志增量
    pump(1200)
    if LOG.exists():
        with open(LOG, "rb") as handle:
            handle.seek(log_size)
            text = handle.read().decode("utf-8", errors="ignore")
    else:
        text = ""
    preload_count = text.count("ViewerBridge.preloadNeighbors")
    decode_count = text.count("[image] decode")
    print(f"[perf] 预热调用 {preload_count} 次 / decode {decode_count} 次")

    failures: list[str] = []
    if len(values) < 55:
        failures.append(f"rAF 合并后只剩 {len(values)} 次 applyZoom")
    if p95 >= 8.0:
        failures.append(f"P95 {p95:.2f}ms >= 8ms")
    if result["drift"] >= 0.5:
        failures.append(f"锚点漂移 {result['drift']:.3f}px >= 0.5px")
    if preload_count > 1:
        failures.append(f"预热重复 {preload_count} 次")
    if decode_count < 1:
        failures.append("没有清晰图升级 decode")

    window.grab().save(str(SHOTS / "zoom-perf-48mp.png"))
    print(json.dumps({"p50": round(p50, 3), "p95": round(p95, 3),
                      "drift": round(result["drift"], 4),
                      "preload": preload_count, "decode": decode_count,
                      "failures": failures}, ensure_ascii=False))
    print("PASS 看图缩放性能" if not failures else "FAIL " + "; ".join(failures))
    window.request_close()
    pump(600)
    app.quit()
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
