"""B2 反向分支自检：wheelSwitchImage=false 时裸滚轮只缩放、Ctrl+滚轮被吞掉。

用法：
    python _selftest/wheel_case.py _selftest/images/ridge-sunrise.jpg
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer",
)

from PySide6.QtCore import QCoreApplication, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import logging_setup  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402


def main() -> int:
    target = sys.argv[1] if len(sys.argv) > 1 else ""
    logging_setup.install()
    app = QApplication([])
    window = MainWindow(settings=Settings.defaults(), dev=False)
    window.settings.save = lambda: None
    window.show_with_paths([target] if target else [])

    page = window.viewer_host.view.page()
    steps: list[tuple[str, str | None]] = []

    def js(code: str, done) -> None:
        page.runJavaScript(code, done)

    def step_set_off() -> None:
        payload = json.dumps({"key": "wheelSwitchImage", "value": False, "origin": "ui"})
        window.settings_bridge.set(payload)
        QTimer.singleShot(500, step_baseline)

    def step_baseline() -> None:
        js(
            "JSON.stringify({idx:__letu.State.index,zoom:+__letu.State.zoom.toFixed(4),"
            "wheel:__letu.State.settings.wheelSwitchImage})",
            lambda result: (
                print("[wheel] baseline " + result),
                QTimer.singleShot(400, step_bare_wheel),
            ),
        )

    def step_bare_wheel() -> None:
        js(
            "JSON.stringify((function(){var z0=__letu.State.zoom;var v=document.getElementById('viewer');"
            "v.dispatchEvent(new WheelEvent('wheel',{deltaY:-120,bubbles:true,cancelable:true,"
            "clientX:600,clientY:380}));"
            "return {zoomBefore:+z0.toFixed(4),zoomAfter:+__letu.State.zoom.toFixed(4)};})())",
            lambda result: (
                print("[wheel] bare " + result),
                QTimer.singleShot(600, step_after_bare),
            ),
        )

    def step_after_bare() -> None:
        js(
            "JSON.stringify({idx:__letu.State.index,zoom:+__letu.State.zoom.toFixed(4)})",
            lambda result: (
                print("[wheel] after-bare " + result),
                QTimer.singleShot(400, step_ctrl_wheel),
            ),
        )

    def step_ctrl_wheel() -> None:
        js(
            "JSON.stringify((function(){var z0=__letu.State.zoom;var v=document.getElementById('viewer');"
            "v.dispatchEvent(new WheelEvent('wheel',{deltaY:-120,ctrlKey:true,bubbles:true,"
            "cancelable:true,clientX:600,clientY:380}));"
            "return {zoomBefore:+z0.toFixed(4),zoomAfter:+__letu.State.zoom.toFixed(4)};})())",
            lambda result: (
                print("[wheel] ctrl " + result),
                QTimer.singleShot(600, step_final),
            ),
        )

    def step_final() -> None:
        js(
            "JSON.stringify({idx:__letu.State.index,zoom:+__letu.State.zoom.toFixed(4)})",
            lambda result: (print("[wheel] final " + result), app.quit()),
        )

    QTimer.singleShot(3000, step_set_off)
    QTimer.singleShot(30000, app.quit)
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
