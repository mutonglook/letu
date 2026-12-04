"""Bug1/Bug2 自检：设置页状态栏双击最大化 + QWebEngine 页面缩放。

不注入系统按键（本机 shell 不在交互式输入桌面，SendInput 恒返回 0），
用页面内 dispatchEvent + Python 桥直接验证同一条处理链。

用法：python _selftest/settings_zoom_case.py
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SHOTS = Path(__file__).resolve().parent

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
from app.models import RouteGeometry, Settings, WindowState  # noqa: E402
from app.shell import window_state as wstate  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

PAGES = ("general", "look", "img", "perf", "act", "link", "ext", "about")


def pump(milliseconds: int) -> None:
    deadline = time.time() + milliseconds / 1000.0
    while time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


def grab(widget, name: str) -> None:
    """Qt grab：不受桌面上其它窗口遮挡影响（mss 抓屏会把覆盖窗口拍进来）。"""
    image = widget.grab()
    if not image.save(str(SHOTS / name)):
        raise RuntimeError(f"截图失败: {name}")


def main() -> int:
    logging_setup.install()
    app = QApplication([])
    settings = Settings.defaults()
    captured: dict[str, float] = {}
    settings.save = lambda: captured.update(pageZoom=settings.window_state.page_zoom)
    window = MainWindow(settings=settings, dev=False)
    window.show_with_paths([])
    pump(1800)
    window.show_settings("general")
    pump(1800)

    page = window.settings_host.view.page()
    failures: list[str] = []

    def js(code: str):
        box: dict[str, object] = {"done": False, "value": None}

        def got(value) -> None:
            box["value"] = value
            box["done"] = True

        page.runJavaScript(code, got)
        deadline = time.time() + 5
        while not box["done"] and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        return box["value"]

    def zoom() -> float:
        return float(page.zoomFactor())

    def check(label: str, actual, expected) -> None:
        ok = bool(actual == expected) if not isinstance(expected, float) else abs(float(actual) - expected) < 0.01
        print(f"[zoom] {label}: {actual!r} (期望 {expected!r}) {'OK' if ok else 'FAIL'}")
        if not ok:
            failures.append(label)

    # ---------- Bug1：几何 clamp 按 route 取最小尺寸 ----------
    small = RouteGeometry(x=-1, y=-1, w=720, h=500)
    s = wstate.clamp(small, "settings")
    v = wstate.clamp(small, "viewer")
    print("[geom] settings clamp", s, "viewer clamp", v)
    if (s.w, s.h) != (720, 500) or (v.w, v.h) != (860, 560):
        failures.append("clamp 按 route 取最小尺寸")
    if not wstate.clamp(RouteGeometry(x=100, y=100, w=720, h=500, maximized=True), "settings").maximized:
        failures.append("clamp 丢掉 maximized 标记")

    # ---------- Bug1：状态栏双击 + 最大化状态回传 ----------
    js("document.getElementById('sideFoot').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))")
    pump(500)
    print("[max] dblclick sideFoot ->", window.isMaximized())
    if not window.isMaximized():
        failures.append("sideFoot 双击没有最大化")
    title = js("document.getElementById('btnMax').title")
    check("最大化后 btnMax 标题", title, "向下还原")
    grab(window, "zoom-settings-maximized.png")

    js("document.getElementById('sideFoot').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))")
    pump(500)
    print("[max] dblclick again ->", window.isMaximized())
    if window.isMaximized():
        failures.append("sideFoot 再次双击没有还原")

    # 最小尺寸 720×500 → 最大化 → 还原 → 看图 → 回设置
    window.resize(720, 500)
    pump(200)
    window.settings_app_bridge.windowControl({"action": "toggleMaximize"})
    pump(400)
    window.settings_app_bridge.windowControl({"action": "toggleMaximize"})
    pump(400)
    window.show_viewer()
    pump(500)
    window.show_settings("general")
    pump(600)
    size = (window.width(), window.height())
    print("[geom] 最小尺寸往返后:", size)
    if abs(size[0] - 720) > 2 or abs(size[1] - 500) > 2:
        failures.append("720×500 最大化还原后几何错位")

    # ---------- Bug2：桥接范围 / 键盘 / 滚轮 ----------
    check("初始 zoom", zoom(), 1.0)
    for factor, expected in ((1.2, 1.2), (2.7, 2.0), (0.1, 0.5), (1.0, 1.0)):
        raw = window.settings_app_bridge.setPageZoom({"factor": factor})
        envelope = json.loads(raw) if isinstance(raw, str) else raw
        got = envelope.get("data") or {}
        pump(200)
        check(f"setPageZoom({factor}) 返回", got.get("factor"), expected)
        check(f"setPageZoom({factor}) 生效", zoom(), expected)

    js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'=',ctrlKey:true,bubbles:true,cancelable:true}))")
    pump(350)
    check("Ctrl+=", zoom(), 1.1)
    js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'-',ctrlKey:true,bubbles:true,cancelable:true}))")
    pump(350)
    check("Ctrl+-", zoom(), 1.0)
    window.settings_app_bridge.setPageZoom({"factor": 1.4})
    pump(200)
    js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'0',ctrlKey:true,bubbles:true,cancelable:true}))")
    pump(350)
    check("Ctrl+0 复位", zoom(), 1.0)
    js("document.dispatchEvent(new WheelEvent('wheel',{deltaY:-120,ctrlKey:true,bubbles:true,cancelable:true}))")
    pump(350)
    check("Ctrl+滚轮放大", zoom(), 1.1)
    js("document.dispatchEvent(new WheelEvent('wheel',{deltaY:-120,bubbles:true,cancelable:true}))")
    pump(350)
    check("裸滚轮不缩放", zoom(), 1.1)
    js("document.dispatchEvent(new WheelEvent('wheel',{deltaY:120,ctrlKey:true,bubbles:true,cancelable:true}))")
    pump(350)
    check("Ctrl+滚轮缩小", zoom(), 1.0)

    # ---------- Bug2：持久化 ----------
    window.settings_app_bridge.setPageZoom({"factor": 1.4})
    pump(200)
    window._flush_state()
    check("持久化 pageZoom", captured.get("pageZoom"), 1.4)
    roundtrip = WindowState.from_wire({"pageZoom": 1.4})
    check("from_wire pageZoom", roundtrip.page_zoom, 1.4)
    check("from_wire 越界钳制", WindowState.from_wire({"pageZoom": 9.9}).page_zoom, 2.0)

    # ---------- 8 页 × 80% / 150% 截图 ----------
    for level in (0.8, 1.5):
        window.settings_app_bridge.setPageZoom({"factor": level})
        pump(300)
        for page_id in PAGES:
            window.settings_app_bridge.emit_route("settings", page_id)
            pump(420)
            # 软件渲染下连续切换页的 .enter 动画不会可靠重绘，截图前收掉动画
            js("document.getElementById('contentInner').classList.remove('enter')")
            pump(120)
            grab(window, f"zoom-settings-{int(level * 100)}-{page_id}.png")
        print("[shot] 完成", int(level * 100), "% 8 页截图")

    # 缩放只作用于 settings 页
    print("[zoom] viewer page zoomFactor =", window.viewer_host.view.page().zoomFactor())
    if abs(window.viewer_host.view.page().zoomFactor() - 1.0) > 0.01:
        failures.append("设置页缩放影响了看图页")

    window.request_close()
    pump(600)
    print(json.dumps({"failures": failures}, ensure_ascii=False))
    print("PASS 设置页最大化与缩放" if not failures else "FAIL " + "; ".join(failures))
    app.quit()
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
