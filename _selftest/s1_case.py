"""S1 验收：工具条在「选区靠左 / 居中 / 靠右」× 「收起 / 展开」六种组合下都不脱节。

判据（像素无关，全用 DOM 矩形算）：
  * 工具条左边缘 >= 8（不许贴死屏幕左边）；
  * 收起态：右边缘对齐选区右边缘（±1px）；
  * 展开态：右边缘对齐 > 或水平居中 > 或左边缘对齐选区左边缘（三选一成立即可）；
  * 工具条整体在窗口内。

用法：python _selftest/s1_case.py
"""

from __future__ import annotations

import ctypes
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

from PIL import Image  # noqa: E402
from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import logging_setup, paths  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"


def wait(seconds: float) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


def grab(window, tag: str) -> Path:
    import mss

    hwnd = int(window.winId())
    ctypes.windll.user32.SetForegroundWindow(hwnd)
    ctypes.windll.user32.BringWindowToTop(hwnd)
    wait(0.5)
    screen = window.screen()
    dpr = float(screen.devicePixelRatio() or 1.0) if screen else 1.0
    geo = window.frameGeometry()
    region = {
        "left": int(round(max(0, geo.x()) * dpr)),
        "top": int(round(max(0, geo.y()) * dpr)),
        "width": int(round(geo.width() * dpr)),
        "height": int(round(geo.height() * dpr)),
    }
    with mss.mss() as sct:
        shot = sct.grab(region)
    target = SHOTS / f"shot-{tag}.png"
    Image.frombytes("RGB", shot.size, shot.rgb).save(target)
    print(f"[s1] {tag} -> {target.name}")
    return target


def main() -> int:
    logging_setup.install()
    paths.ensure_dirs()
    app = QApplication([])

    window = MainWindow(settings=Settings.defaults(), dev=False)
    window.settings.save = lambda: None
    window.show_with_paths([str(PHOTO)])
    wait(2.5)

    if not window.start_screenshot("s1"):
        print("[s1] 唤起失败")
        return 1
    wait(1.5)
    overlay = getattr(window, "_overlay", None)
    if overlay is None:
        print("[s1] 没有覆盖层")
        return 1
    def cur():
        """当前覆盖层（每次重开都是新对象，不能缓存 page）。"""
        item = getattr(window, "_overlay", None)
        return item

    def js(code: str):
        item = cur()
        if item is None:
            return None
        page = item.host.view.page()
        box: dict[str, object] = {}
        done = {"ok": False}

        def got(result) -> None:
            box["v"] = result
            done["ok"] = True

        page.runJavaScript(code, got)
        deadline = time.time() + 6
        while not done["ok"] and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        return box.get("v")

    def js_json(code: str):
        raw = js(code)
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except ValueError:
                return raw
        return raw

    # 等 beginSession 回来（state.ready），否则 innerWidth=0 会把选区夹坏
    for _ in range(200):
        if js("!!(window.Letu && Letu.shot && Letu.shot.state.ready)") is True:
            break
        wait(0.05)

    inner = js_json("JSON.stringify({w:window.innerWidth,h:window.innerHeight})")
    win_w = int(inner["w"])
    print("[s1] 覆盖层逻辑尺寸", inner)

    positions = [
        ("left", 60, 300),
        ("mid", int(win_w / 2 - 150), 300),
        ("right", win_w - 360, 300),
    ]
    results: list[dict[str, object]] = []
    failures: list[str] = []

    def open_overlay() -> bool:
        """每次重新起一次覆盖层：展开是单向的（原型没有「收起」动作），
        同一个会话里第二次测「收起态」只会拿到已经展开的工具条。"""
        if cur() is not None:
            js("Letu.shot.cancel()")
            for _ in range(120):
                QApplication.processEvents()
                if getattr(window, "_overlay", None) is None:
                    break
                time.sleep(0.03)
        if not window.start_screenshot("s1"):
            return False
        for _ in range(200):
            QApplication.processEvents()
            item = getattr(window, "_overlay", None)
            if item is not None and item.isVisible():
                break
            time.sleep(0.03)
        for _ in range(200):
            if js("!!(window.Letu && Letu.shot && Letu.shot.state.ready)") is True:
                break
            time.sleep(0.05)
        else:
            return False
        # 等布局稳定：innerWidth/innerHeight 必须等于屏幕逻辑尺寸，
        # 否则第一次 select 会抢在窗口还没铺满时执行（会看到 y 差 20px 这类怪数）
        expect = js_json("JSON.stringify({w:window.screen.width,h:window.screen.height})")
        for _ in range(120):
            size = js_json("JSON.stringify({w:window.innerWidth,h:window.innerHeight})")
            if size and size.get("w") >= int(expect.get("w", 0)) - 1:
                break
            time.sleep(0.03)
        wait(0.35)
        return True

    for label, x, w in positions:
        if not open_overlay():
            failures.append(f"{label}: 覆盖层唤起失败")
            continue
        for state in ("collapsed", "expanded"):
            js(f"Letu.shot.select({x},240,{w},260)")
            wait(0.4)
            if state == "expanded":
                js("document.querySelector('.bar [data-act=\"expand\"]').click()")
                wait(0.7)
            info = js_json(
                "JSON.stringify({bar:Letu.shot.barRect(),"
                "sel:Letu.shot.state.selection,"
                "expanded:document.getElementById('bar').classList.contains('expanded'),"
                "win:[window.innerWidth,window.innerHeight]})"
            )
            grab(cur(), f"s1-{label}-{state}")
            results.append({"pos": label, "state": state, **info})
            print(f"[s1] {label:5s} {state:9s}", info)

            bar = info["bar"]
            sel = info["sel"]
            if bar["x"] < 8:
                failures.append(f"{label}/{state}: left={bar['x']} < 8（贴死屏幕左边）")
            if bar["x"] + bar["w"] > info["win"][0] + 0.5:
                failures.append(f"{label}/{state}: 右边缘出界")
            if bar["y"] < 0 or bar["y"] + bar["h"] > info["win"][1] + 0.5:
                failures.append(f"{label}/{state}: 竖向出界")
            right_aligned = abs((bar["x"] + bar["w"]) - (sel["x"] + sel["w"])) <= 1.5
            centered = abs((bar["x"] + bar["w"] / 2) - (sel["x"] + sel["w"] / 2)) <= 1.5
            left_aligned = abs(bar["x"] - sel["x"]) <= 1.5
            if state == "collapsed" and not right_aligned:
                failures.append(
                    f"{label}/{state}: 收起态应右对齐选区（bar.right={bar['x'] + bar['w']:.0f} "
                    f"sel.right={sel['x'] + sel['w']:.0f}）"
                )
            if state == "expanded" and not (right_aligned or centered or left_aligned):
                failures.append(
                    f"{label}/{state}: 展开态与选区脱节（bar={bar['x']:.0f}..{bar['x'] + bar['w']:.0f} "
                    f"sel={sel['x']:.0f}..{sel['x'] + sel['w']:.0f}）"
                )
            if state == "expanded" and label == "left" and not left_aligned:
                failures.append(f"left/{state}: 选区贴左时应左对齐选区左缘")

    js("Letu.shot.cancel()")
    wait(1.0)

    print()
    print(json.dumps(results, ensure_ascii=False, indent=1))
    if failures:
        print("FAIL")
        for item in failures:
            print("  -", item)
    else:
        print("PASS 六种组合下工具条都在屏内且与选区保持对齐关系")
    app.quit()
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
