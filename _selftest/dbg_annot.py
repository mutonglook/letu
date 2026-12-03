"""临时调试：标注画布到底画没画上去。"""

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

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import logging_setup, paths  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

logging_setup.install()
paths.ensure_dirs()
app = QApplication([])
window = MainWindow(settings=Settings.defaults(), dev=False)
window.settings.save = lambda: None
window.show_with_paths([str(SHOTS / "images" / "ridge-sunrise.jpg")])


def wait(seconds: float) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


def js(code: str):
    page = window._overlay.host.view.page()
    box: dict[str, object] = {}
    done = {"ok": False}

    def got(result) -> None:
        box["v"] = result
        done["ok"] = True

    page.runJavaScript(code, got)
    deadline = time.time() + 5
    while not done["ok"] and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    return box.get("v")


window.start_screenshot("debug")
wait(5.0)
print("overlay:", window._overlay is not None)
print("select:", js("Letu.shot.select(300,200,400,300); 'ok'"))
wait(0.6)
print("annotate:", js("Letu.shot.annotate({type:'rect',color:'#F0B429',width:3,"
                      "points:[[20,20],[180,120]]}); "
                      "window.Letu.shot.state.annotations.length"))
wait(0.5)
print(js(
    "(function(){var out={};"
    "['maskTop','maskLeft','maskRight','maskBottom'].forEach(function(id){"
    "var n=document.getElementById(id);var r=n.getBoundingClientRect();"
    "out[id]=[Math.round(r.left),Math.round(r.top),Math.round(r.width),Math.round(r.height),"
    "getComputedStyle(n).backgroundColor];});"
    "return JSON.stringify(out);})()"
))
print(js(
    "(function(){var c=document.getElementById('annot');"
    "var ctx=c.getContext('2d');"
    "var d=ctx.getImageData(0,0,c.width,c.height).data;"
    "var n=0;for(var i=3;i<d.length;i+=4){if(d[i]>0){n++;}}"
    "var r=c.getBoundingClientRect();"
    "return JSON.stringify({w:c.width,h:c.height,cssW:r.width,cssH:r.height,"
    "left:r.left,top:r.top,alphaPixels:n,hidden:c.hidden,"
    "z:getComputedStyle(c).zIndex,sel:window.Letu.shot.state.selection,"
    "dpr:window.devicePixelRatio});})()"
))
import mss
from PIL import Image
geo = window._overlay.frameGeometry()
with mss.mss() as sct:
    shot = sct.grab({"left": geo.x(), "top": geo.y(), "width": geo.width(), "height": geo.height()})
Image.frombytes("RGB", shot.size, shot.rgb).save(SHOTS / "_dbg-annot.png")
print("saved _dbg-annot.png", shot.size)
app.quit()
