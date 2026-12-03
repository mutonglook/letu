"""调试：右键菜单的「主题」子菜单为什么不随鼠标展开。"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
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

from PySide6.QtCore import QCoreApplication, QPoint, Qt  # noqa: E402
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
user32 = ctypes.windll.user32


def wait(seconds: float) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


def main() -> int:
    logging_setup.install()
    paths.ensure_dirs()
    app = QApplication([])
    window = MainWindow(settings=Settings.defaults(), dev=False)
    window.settings.save = lambda: None
    window.resize(1180, 760)
    window.show_with_paths([])
    wait(2.0)
    window.viewer_bridge.openPaths({"paths": [str(PHOTO)], "mode": "replace"})
    wait(2.5)
    page = window.viewer_host.view.page()

    def js(code: str):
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

    print("window geom:", window.geometry(), "pos:", window.pos())
    print("mapToGlobal(0,0):", window.mapToGlobal(QPoint(0, 0)))
    print("hwnd:", int(window.winId()))

    js("(function(){var el=document.elementFromPoint(600,380);"
       "el.dispatchEvent(new MouseEvent('contextmenu',{clientX:600,clientY:380,"
       "bubbles:true,cancelable:true,view:window}));return 'ok';})()")
    wait(0.6)
    rect = js("(function(){var r=document.getElementById('miTheme').getBoundingClientRect();"
              "return JSON.stringify({x:r.left,y:r.top,w:r.width,h:r.height,"
              "menuOpen:document.getElementById('ctxMenu').className});})()")
    print("miTheme rect:", rect)
    info = json.loads(rect)
    origin = window.mapToGlobal(QPoint(0, 0))
    gx = int(origin.x() + info["x"] + info["w"] / 2)
    gy = int(origin.y() + info["y"] + info["h"] / 2)
    print("target global:", gx, gy)
    user32.SetCursorPos(gx, gy)
    wait(1.0)

    pt = wt.POINT(gx, gy)
    hwnd_under = user32.WindowFromPoint(pt)
    cursor = wt.POINT()
    user32.GetCursorPos(ctypes.byref(cursor))
    print("cursor now:", cursor.x, cursor.y, "hwnd under:", hwnd_under,
          "is our window:", hwnd_under == int(window.winId()))
    print("elementFromPoint:", js(
        "(function(){var el=document.elementFromPoint(%d,%d);"
        "return el? (el.id||el.className||el.tagName): 'null';})()" % (info["x"] + info["w"] / 2,
                                                                     info["y"] + info["h"] / 2)))
    print("hover chain:", js(
        "(function(){var l=document.querySelectorAll(':hover'),o=[];"
        "for(var i=0;i<l.length;i++){o.push(l[i].id||l[i].className||l[i].tagName);}"
        "return JSON.stringify(o);})()"))
    # 试：往 Chrome_RenderWidgetHostHWND 直接投递 WM_MOUSEMOVE
    children: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _cb(hwnd, _lp):
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        if "Chrome_RenderWidgetHostHWND" in buf.value:
            children.append(int(hwnd))
        return True

    user32.EnumChildWindows(int(window.winId()), _cb, 0)
    print("render hwnds:", children)
    WM_MOUSEMOVE = 0x0200
    if children and info:
        target = children[0]
        rect = wt.RECT()
        user32.GetWindowRect(target, ctypes.byref(rect))
        cx = int(info["x"] + info["w"] / 2) - rect.left
        cy = int(info["y"] + info["h"] / 2) - rect.top
        lparam = (cy << 16) | (cx & 0xFFFF)
        for _ in range(3):
            user32.PostMessageW(target, WM_MOUSEMOVE, 0, lparam)
            time.sleep(0.2)
        wait(0.6)
        print("hover chain after post:", js(
            "(function(){var l=document.querySelectorAll(':hover'),o=[];"
            "for(var i=0;i<l.length;i++){o.push(l[i].id||l[i].className||l[i].tagName);}"
            "return JSON.stringify(o);})()"))
        print("submenu after post:", js(
            "(function(){var s=document.getElementById('themeMenu');"
            "return getComputedStyle(s).opacity;})()"))

    # 试：QTest 合成鼠标移动（Qt 事件层，不经过 OS 光标）
    from PySide6.QtCore import QPoint as _QP
    from PySide6.QtTest import QTest

    QTest.mouseMove(window.viewer_host.view,
                    _QP(int(info["x"] + info["w"] / 2), int(info["y"] + info["h"] / 2)))
    wait(0.8)
    print("hover chain after QTest:", js(
        "(function(){var l=document.querySelectorAll(':hover'),o=[];"
        "for(var i=0;i<l.length;i++){o.push(l[i].id||l[i].className||l[i].tagName);}"
        "return JSON.stringify(o);})()"))
    print("submenu opacity after QTest:", js(
        "(function(){return getComputedStyle(document.getElementById('themeMenu')).opacity;})()"))

    print("submenu display:", js(
        "(function(){var s=document.getElementById('themeMenu');"
        "var cs=getComputedStyle(s);"
        "return JSON.stringify({display:cs.display,opacity:cs.opacity,visibility:cs.visibility,"
        "cls:s.className,parentCls:s.parentElement.className});})()"))
    app.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
