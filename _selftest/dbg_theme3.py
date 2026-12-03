"""调试：白底自动反色截图为什么拍到「工具条贴在屏幕左上角 + 没有选区」。

逐步打印覆盖层与页面的真实状态，并在 3 个时间点各抓一帧，用像素说话。

用法：python _selftest/dbg_theme3.py
"""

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

from PIL import Image  # noqa: E402
from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy, QVBoxLayout, QWidget  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import logging_setup, paths  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402


class White(QWidget):
    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint)
        self.color = QColor("#FFFFFF")
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.color)
        painter.end()


def wait(seconds: float) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


def main() -> int:
    logging_setup.install()
    paths.ensure_dirs()
    app = QApplication([])

    backdrop = White()
    backdrop.show()
    backdrop.raise_()
    wait(0.5)

    window = MainWindow(settings=Settings.defaults(), dev=False)
    window.settings.save = lambda: None
    window.show_with_paths([])
    wait(1.0)

    print("start_screenshot:", window.start_screenshot("dbg"))
    wait(2.0)
    overlay = getattr(window, "_overlay", None)
    print("overlay:", overlay, "visible:", overlay.isVisible() if overlay else None)
    if overlay is not None:
        geo = overlay.geometry()
        print("geo:", geo.x(), geo.y(), geo.width(), geo.height())
    page = overlay.host.view.page()

    def js(code: str):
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

    print("ready:", js("!!(window.Letu && Letu.shot && Letu.shot.state.ready)"))
    print("inner:", js("JSON.stringify({w:window.innerWidth,h:window.innerHeight,"
                       "dpr:window.devicePixelRatio})"))
    print("bar before select:", js("JSON.stringify({hidden:document.getElementById('bar').hidden,"
                                   "rect:Letu.shot.barRect()})"))
    print("select:", js("Letu.shot.select(300,240,420,280); 'called'"))
    for delay in (0.3, 1.0, 2.0):
        wait(delay)
        snap = js(
            "JSON.stringify({sel:Letu.shot.state.selection,"
            "barHidden:document.getElementById('bar').hidden,"
            "bar:Letu.shot.barRect(),"
            "inner:[window.innerWidth,window.innerHeight],"
            "theme:Letu.shot.theme(),"
            "cls:document.getElementById('bar').className})"
        )
        print(f"[t+{delay}] ", snap)
        import mss

        hwnd = int(overlay.winId())
        import ctypes

        ctypes.windll.user32.SetForegroundWindow(hwnd)
        ctypes.windll.user32.BringWindowToTop(hwnd)
        wait(0.35)
        screen = overlay.screen()
        dpr = float(screen.devicePixelRatio() or 1.0) if screen else 1.0
        g = overlay.frameGeometry()
        region = {
            "left": int(g.x() * dpr), "top": int(g.y() * dpr),
            "width": int(g.width() * dpr), "height": int(g.height() * dpr),
        }
        with mss.mss() as sct:
            shot = sct.grab(region)
        Image.frombytes("RGB", shot.size, shot.rgb).save(SHOTS / f"_dbg3-{delay}.png")
        print("   grabbed", region["width"], region["height"], "-> _dbg3-%s.png" % delay)

    print("final:", json.dumps(json.loads(js("JSON.stringify(Letu.shot.state.selection)") or "null")))
    app.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
