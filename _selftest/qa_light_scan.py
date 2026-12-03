"""QA 收尾：浅色主题逐页真实 DOM 对比度扫描（8 设置页 + 覆盖层收起/展开）。"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SHOTS))
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS",
                      "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer")
from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402
from qa_independent import CONTRAST_JS  # 复用同一套扫描器（已验证的度量方式）  # noqa: E402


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


def main():
    from app import logging_setup
    logging_setup.install()
    app = QApplication([])
    w = MainWindow(settings=Settings.defaults(), dev=False)
    w.settings.save = lambda: None
    w.show_with_paths([str(SHOTS / "images" / "ridge-sunrise.jpg")])
    pump(1600)
    w.app_bridge.setTheme(json.dumps({"value": "light"}))
    pump(700)

    sp = w.settings_host.view.page()
    pages = ["general", "look", "img", "perf", "act", "link", "ext", "about"]
    report: dict[str, object] = {}
    for p in pages:
        w.show_settings(p)
        pump(650)
        theme = js(sp, "document.documentElement.getAttribute('data-theme')")
        bad = jsj(sp, CONTRAST_JS)
        report[p] = {"theme": theme, "bad": bad if isinstance(bad, list) else None,
                     "count": len(bad) if isinstance(bad, list) else -1}
        print(f"[SCAN] settings/{p}: theme={theme}, lowContrast={report[p]['count']}, "
              f"top={bad[:4] if isinstance(bad,list) else None}", flush=True)
        if p in ("general", "look", "about"):
            w.grab().save(str(SHOTS / f"qa-scan-light-{p}.png"))

    total_bad = sum(v["count"] for v in report.values() if isinstance(v["count"], int) and v["count"] > 0)
    print(f"[SCAN] settings total low-contrast elements across 8 pages = {total_bad}", flush=True)

    # 覆盖层：收起态 / 展开态
    w.show_viewer()
    pump(400)
    w.start_screenshot("qa-light-scan")
    pump(1500)
    overlay = getattr(w, "_overlay", None)
    if overlay:
        op = overlay.host.view.page()
        collapsed = jsj(op, CONTRAST_JS)
        print(f"[SCAN] overlay collapsed: lowContrast={len(collapsed) if isinstance(collapsed,list) else 'ERR'} "
              f"top={collapsed[:5] if isinstance(collapsed,list) else None}", flush=True)
        w.grab().save(str(SHOTS / "qa-scan-light-overlay-collapsed.png"))
        js(op, "Letu.shot.select(320,200,560,360)")
        pump(700)
        expanded = jsj(op, CONTRAST_JS)
        print(f"[SCAN] overlay expanded: lowContrast={len(expanded) if isinstance(expanded,list) else 'ERR'} "
              f"top={expanded[:5] if isinstance(expanded,list) else None}", flush=True)
        w.grab().save(str(SHOTS / "qa-scan-light-overlay-expanded.png"))
        # 不调用 cancel：commit 后覆盖层会自动关闭；这里用 Python 侧 close 避免 C++ 对象已析构
    out = SHOTS / "qa_light_scan.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[SCAN] result -> {out}", flush=True)
    if overlay:
        try:
            overlay.close()
            pump(400)
        except RuntimeError:
            pass
    w.request_close()
    pump(600)
    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
