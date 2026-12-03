"""临时调试 2：浅色玻璃到底有没有生效 + 用「自建背景窗口」保证底图不是黑屏。"""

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
from PySide6.QtGui import QGuiApplication, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402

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

backdrop = QWidget(None, Qt.WindowType.FramelessWindowHint)
backdrop.setStyleSheet("background:#101418;")
label = QLabel(backdrop)
label.setPixmap(QPixmap(str(SHOTS / "images" / "ridge-sunrise.jpg")))
label.setScaledContents(True)
backdrop.setGeometry(0, 0, 1600, 900)
label.setGeometry(0, 0, 1600, 900)
backdrop.show()
backdrop.raise_()
backdrop.activateWindow()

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


wait(1.0)
window.start_screenshot("debug")
wait(5.0)
print("select:", js("Letu.shot.select(300,200,500,320); 'ok'"))
wait(1.0)
print(js(
    "(function(){var out=[];"
    "for(var i=0;i<document.styleSheets.length;i++){"
    "var rules=document.styleSheets[i].cssRules;"
    "for(var j=0;j<rules.length;j++){var r=rules[j];"
    "if(r.selectorText&&r.selectorText.indexOf('on-light')>=0){"
    "out.push(r.selectorText+' => '+r.style.background+' | '+r.style.backgroundColor);}}}"
    "return JSON.stringify(out);})()"
))
print(js(
    "(function(){var bar=document.getElementById('bar');"
    "var cs=getComputedStyle(bar);"
    "return JSON.stringify({cls:bar.className,theme:Letu.shot.theme(),"
    "bg:cs.backgroundColor,blur:cs.backdropFilter,"
    "swrender:document.body.classList.contains('swrender'),"
    "dpr:window.devicePixelRatio});})()"
))

import mss  # noqa: E402
from PIL import Image  # noqa: E402

geo = window._overlay.frameGeometry()
with mss.mss() as sct:
    shot = sct.grab({"left": geo.x(), "top": geo.y(), "width": geo.width(), "height": geo.height()})
Image.frombytes("RGB", shot.size, shot.rgb).save(SHOTS / "_dbg-theme.png")
print("saved _dbg-theme.png")
app.quit()
