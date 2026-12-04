"""QA 两处对比度 bug 修复验证 + 重拍浅色截图覆盖层。

1) DOM 计算样式（computedStyle）验证：
   - 浅色：.chip.on / .submenu .mi.on 的文字色 == rgb(122,84,0)（--accent-fg #7A5400）
   - 深色：.chip.on == rgb(240,180,41)（--accent）、.submenu .mi.on == rgb(255,255,255)（--tx-inverse）
2) 用 PhotoBackdrop 铺全屏干净文档页、隐藏主窗口后唤起截图覆盖层，
   框选区 → 抓一张真正的 ui-light-shot.png（1920×1080、无 WorkBuddy、无光标）。

不依赖输入注入；全部走源码态 AppBridge / Py.call 与 DOM。

用法：python _selftest/qa_fix_case.py
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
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
from PySide6.QtGui import QGuiApplication, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy, QWidget  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import logging_setup, paths  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

DEMO = SHOTS / "images" / "demo-page.png"
LIGHT_DEMO = SHOTS / "images" / "light-demo-page.png"
PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"
SHOT_OUT = SHOTS / "ui-light-shot.png"


def make_light_demo() -> Path:
    """生成一张整体明亮、明显是「乐图测试素材」的底图。

    覆盖层的 luma 自动反色采样整屏亮度：底图偏暗 → 工具条深色玻璃。
    浅底图让工具条走 on-light 浅色玻璃，直观体现浅色主题；同时画面
    绝不会被误看成 WorkBuddy 编辑器（demo-page.png 顶部导航太像它）。
    """
    im = Image.new("RGB", (1920, 1080), (235, 238, 242))
    from PIL import ImageDraw

    d = ImageDraw.Draw(im)
    # 顶部标题带（深蓝，仍属明亮页面的一部分）
    d.rectangle((0, 0, 1920, 96), fill=(38, 52, 68))
    d.text((64, 34), "LETU 3.0  /  LIGHT THEME CAPTURE TEST", fill=(255, 255, 255))
    # 模拟文档段落：深色文字条 + 一张彩色信息卡
    y = 170
    for width in (1420, 1310, 1380, 980, 1260, 1140, 1320, 760):
        d.rectangle((120, y, 120 + width, y + 22), fill=(74, 84, 96))
        y += 62
    d.rounded_rectangle((120, y + 30, 860, y + 250), radius=14,
                        fill=(206, 214, 226), outline=(120, 136, 156), width=2)
    d.text((150, y + 60), "SELECTION AREA BELOW", fill=(38, 52, 68))
    im.save(LIGHT_DEMO)
    return LIGHT_DEMO
APP_DATA = Path(os.environ.get("APPDATA", "")) / "Letu"
SETTINGS = APP_DATA / "settings.json"

ACCENT_FG = "rgb(122, 84, 0)"   # #7A5400：chip 浅琥珀底 5.57:1 / 纯白底 6.78:1
ACCENT = "rgb(240, 180, 41)"
WHITE = "rgb(255, 255, 255)"


def wait(seconds: float) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


def cursor_outside() -> None:
    ctypes.windll.user32.SetCursorPos(1919, 1079)


def js(page, code: str):
    box: dict = {}
    done = {"ok": False}

    def got(result):
        box["v"] = result
        done["ok"] = True

    page.runJavaScript(code, got)
    deadline = time.time() + 6
    while not done["ok"] and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    return box.get("v")


def computed_colors(page) -> dict:
    """注入临时探针元素，读两个选择器的 computedStyle.color。"""
    raw = js(page, """(function(){
      function probe(hostCls, innerCls) {
        var host = document.createElement('div');
        host.className = hostCls;
        var node = document.createElement('div');
        node.className = innerCls;
        node.textContent = 'probe';
        host.appendChild(node);
        document.body.appendChild(host);
        var c = getComputedStyle(node).color;
        host.remove();
        return c;
      }
      return JSON.stringify({
        chipOn: probe('chips', 'chip on'),
        submenuMiOn: probe('submenu', 'mi on')
      });
    })()""")
    return json.loads(raw) if isinstance(raw, str) else dict(raw or {})


class PhotoBackdrop(QWidget):
    """整屏铺文档的测试背景：覆盖层冻结它，而不是 WorkBuddy 窗口。"""

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self._image = QLabel(self)
        self._image.setScaledContents(True)
        self._image.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self._image.setMinimumSize(1, 1)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())
            self._image.setGeometry(self.rect())

    def flash(self) -> None:
        self._image.setPixmap(QPixmap(str(make_light_demo())))
        self.show()
        self.raise_()
        self.activateWindow()
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())
            self._image.setGeometry(self.rect())
        wait(0.5)


def grab(window, name: str) -> Path:
    import mss

    hwnd = int(window.winId())
    ctypes.windll.user32.SetForegroundWindow(hwnd)
    ctypes.windll.user32.BringWindowToTop(hwnd)
    wait(0.55)
    screen = window.screen()
    dpr = float(screen.devicePixelRatio() or 1.0) if screen else 1.0
    geo = window.frameGeometry()
    region = {
        "left": int(round(max(0, geo.x()) * dpr)),
        "top": int(round(max(0, geo.y()) * dpr)),
        "width": int(round(geo.width() * dpr)),
        "height": int(round(geo.height() * dpr)),
    }
    with mss.mss() as mss_obj:
        shot = mss_obj.grab(region)
    target = SHOTS / f"{name}.png"
    Image.frombytes("RGB", shot.size, shot.rgb).save(target)
    with Image.open(target) as im:
        print(f"[qa-fix] {name}.png {im.size}")
    return target


def main() -> int:
    logging_setup.install()
    paths.ensure_dirs()
    backup = APP_DATA / "settings.json.qafixbak"
    original = SETTINGS.read_bytes() if SETTINGS.exists() else None
    if original is not None:
        backup.write_bytes(original)

    app = QApplication([])
    failures: list[str] = []
    try:
        # 起点：强制浅色
        data = json.loads(original.decode("utf-8")) if original else {}
        data.setdefault("values", {})["theme"] = "light"
        data.setdefault("windowState", {})["route"] = "viewer"
        SETTINGS.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

        settings = Settings.load()
        window = MainWindow(settings=settings, dev=False)
        window.settings.save = lambda: None
        window.resize(1180, 760)
        window.show_with_paths([str(PHOTO)])
        wait(2.5)
        viewer = window.app_bridge

        # ---------- 浅色 computedStyle ----------
        light = computed_colors(window.viewer_host.view.page())
        print("[qa-fix] 浅色 computedStyle", light)
        if light.get("chipOn") != ACCENT_FG:
            failures.append(f"浅色 chip.on 应为 {ACCENT_FG}，实测 {light.get('chipOn')}")
        if light.get("submenuMiOn") != ACCENT_FG:
            failures.append(f"浅色 submenu .mi.on 应为 {ACCENT_FG}，实测 {light.get('submenuMiOn')}")

        # ---------- 深色 computedStyle（必须保持原样）----------
        viewer.setTheme(json.dumps({"value": "dark"}))
        wait(0.6)
        dark = computed_colors(window.viewer_host.view.page())
        print("[qa-fix] 深色 computedStyle", dark)
        if dark.get("chipOn") != ACCENT:
            failures.append(f"深色 chip.on 应保持 {ACCENT}，实测 {dark.get('chipOn')}")
        if dark.get("submenuMiOn") != WHITE:
            failures.append(f"深色 submenu .mi.on 应保持 {WHITE}，实测 {dark.get('submenuMiOn')}")

        # ---------- 回到浅色，重拍覆盖层 ----------
        viewer.setTheme(json.dumps({"value": "light"}))
        wait(0.6)
        window.show_viewer()
        wait(0.5)

        backdrop = PhotoBackdrop()
        backdrop.flash()
        window.hide()
        wait(0.8)

        if not window.start_screenshot("qa-fix"):
            failures.append("截图覆盖层唤起失败")
        else:
            for _ in range(200):
                QApplication.processEvents()
                if getattr(window, "_overlay", None) is not None:
                    break
                time.sleep(0.03)
            overlay = getattr(window, "_overlay", None)
            if overlay is None:
                failures.append("没有覆盖层")
            else:
                page = overlay.host.view.page()
                for _ in range(200):
                    if js(page, "!!(window.Letu && Letu.shot && Letu.shot.state.ready)") is True:
                        break
                    time.sleep(0.05)
                for _ in range(120):
                    w = js(page, "window.innerWidth")
                    if w and int(w) >= 1900:
                        break
                    time.sleep(0.03)
                wait(0.35)
                cursor_outside()
                js(page, "Letu.shot.select(260,110,660,520)")
                wait(0.7)
                grab(overlay, "ui-light-shot")
                js(page, "Letu.shot.cancel()")
                wait(1.0)
    finally:
        if original is not None:
            SETTINGS.write_bytes(original)
        elif SETTINGS.exists():
            SETTINGS.unlink()
        if backup.exists():
            backup.unlink()
        print("[qa-fix] 配置已还原")
        # 平滑退出：先关覆盖层，再关主窗，留事件循环跑完析构，避免 WebEngine
        # 视图在解释器收尾时析构触发 segfault（非产品问题，纯测试进程）。
        try:
            ov = getattr(window, "_overlay", None)
            if ov is not None:
                ov.close()
                ov.deleteLater()
            wait(0.5)
            window.close()
            wait(0.3)
            app.quit()
            wait(0.2)
        except Exception:
            pass

    print("[qa-fix] RESULT", json.dumps({"light": light, "dark": dark}, ensure_ascii=False))
    if failures:
        print("FAIL " + "; ".join(failures))
        return 1
    print("PASS QA 两处对比度修复")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
