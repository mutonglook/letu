"""客户确认用定稿图（12 张）+ S2/S3 证据图。

一次起应用，按状态切换逐张截「应用窗口本身」（先 SetForegroundWindow，
再按 frameGeometry×dpr 抓物理像素，所以 100% 缩放就是 1:1，不会有鼠标残影）。

产出（_selftest/ 下）：
  ui-1-empty.png
  ui-2a-viewer.png       看图纸质闲置态（工具条淡出）
  ui-2b-viewer-bar.png   看图 + 工具条
  ui-3-gallery.png       图库
  ui-4-info.png          信息面板
  ui-5-menu.png          右键菜单 + 主题子菜单展开
  ui-6-settings-*.png    general / look / perf / about
  ui-7-shot-collapsed.png / ui-7-shot-expanded.png / ui-7-shot-annot.png
  shot-num-3x.png        编号徽章 3× 放大（S2 证据）
  shot-annot-9.png       9 类标注同屏（S3 证据）

用法：python _selftest/ui_shots.py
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
from PySide6.QtCore import QCoreApplication, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy, QWidget  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import logging_setup, paths  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"
DEMO = SHOTS / "images" / "demo-page.png"
FOLDER = SHOTS / "images"
OUT = SHOTS / "_out" / "ui"
WIN_W, WIN_H = 1180, 760


def wait(seconds: float) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


def cursor_outside() -> None:
    """把鼠标挪到窗口外，避免鼠标停在按钮上产生 hover 高亮。"""
    user32 = ctypes.windll.user32
    user32.SetCursorPos(1919, 1079)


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
    print(f"[ui] {name}.png  {region['width']}x{region['height']} @dpr{dpr}")
    return target


class PhotoBackdrop(QWidget):
    """整屏铺照片的测试背景：截图演示的「底图」用，保证画面上只有照片。"""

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
            geo = screen.geometry()
            self._image.setGeometry(0, 0, geo.width(), geo.height())

    def use(self, path: Path) -> None:
        self._image.setPixmap(QPixmap(str(path)))
        self._image.setGeometry(self.rect())

    def flash(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())
        self.show()
        ctypes.windll.user32.SetWindowPos(
            int(self.winId()), -1, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0010
        )
        wait(0.5)


def main() -> int:
    logging_setup.install()
    paths.ensure_dirs()
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication([])

    settings = Settings.defaults()
    settings.values["screenshotDir"] = str(OUT)
    window = MainWindow(settings=settings, dev=False)
    window.settings.save = lambda: None
    window.resize(WIN_W, WIN_H)
    window.show_with_paths([])
    wait(2.0)

    staged: list[str] = []

    # ---------------------------------------------------------------- 1 空状态
    cursor_outside()
    grab(window, "ui-1-empty")
    staged.append("ui-1-empty")

    # ------------------------------------------------------- 2 看图（两态）
    # 注意：show_with_paths() 只在「viewer 首次 init」时消费路径，之后再调不会
    # 加载任何东西（页面早已 init 过）。运行期换图要走 bridge 的 openPaths。
    window.viewer_bridge.openPaths({"paths": [str(PHOTO)], "mode": "replace"})
    wait(3.0)
    viewer_page = window.viewer_host.view.page()

    def vjs(code: str):
        box: dict[str, object] = {}
        done = {"ok": False}

        def got(result) -> None:
            box["v"] = result
            done["ok"] = True

        viewer_page.runJavaScript(code, got)
        deadline = time.time() + 6
        while not done["ok"] and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        return box.get("v")

    vjs("window.__letu.getIdle().hide()")
    cursor_outside()
    grab(window, "ui-2a-viewer")
    staged.append("ui-2a-viewer")

    vjs("window.__letu.getIdle().show()")
    wait(0.6)
    grab(window, "ui-2b-viewer-bar")
    staged.append("ui-2b-viewer-bar")

    # ---------------------------------------------------------------- 3 图库
    vjs("window.__letu.openGallery()")
    wait(1.8)
    vjs("window.__letu.getIdle().hide()")
    cursor_outside()
    grab(window, "ui-3-gallery")
    staged.append("ui-3-gallery")

    # ------------------------------------------------------------ 4 信息面板
    vjs("window.__letu.backToViewer()")
    wait(1.2)
    vjs("window.__letu.toggleInfo(true)")
    wait(1.2)
    grab(window, "ui-4-info")
    staged.append("ui-4-info")

    # ---------------------------------------------------------- 5 右键菜单
    vjs("window.__letu.toggleInfo(false)")
    wait(0.4)
    vjs(
        "(function(){var el=document.elementFromPoint(600,380);"
        "el.dispatchEvent(new MouseEvent('contextmenu',{clientX:600,clientY:380,"
        "bubbles:true,cancelable:true,view:window}));return 'ok';})()"
    )
    wait(0.6)
    # 真鼠标移到「主题」上，让子菜单展开（:hover 只认真指针）
    rect = vjs(
        "(function(){var r=document.getElementById('miTheme').getBoundingClientRect();"
        "return JSON.stringify({x:r.left,y:r.top,w:r.width,h:r.height});})()"
    )
    info = json.loads(rect) if isinstance(rect, str) else None
    if info:
        origin = window.mapToGlobal(QPoint(0, 0))
        ctypes.windll.user32.SetCursorPos(
            int(origin.x() + info["x"] + info["w"] / 2),
            int(origin.y() + info["y"] + info["h"] / 2),
        )
        wait(0.9)
        # 这台机器的 WebEngine 不产生 :hover 状态（实测 querySelectorAll(':hover') 恒空，
        # 真光标和 QTest 都不行），但 base.css 里子菜单还有一个产品态选择器
        # `.mi.has-sub.open .submenu`（键盘/触屏走这条），用它来呈现「子菜单展开」。
        vjs("document.getElementById('miTheme').classList.add('open')")
        wait(0.5)
    grab(window, "ui-5-menu")
    staged.append("ui-5-menu")
    cursor_outside()
    vjs("document.getElementById('ctxMenu').classList.remove('on');"
        "document.body.click();")
    wait(0.3)

    # ---------------------------------------------------------------- 6 设置
    for page in ("general", "look", "perf", "about"):
        window.show_settings(page)
        wait(1.6)
        window.resize(WIN_W, WIN_H)
        wait(0.8)
        cursor_outside()
        grab(window, f"ui-6-settings-{page}")
        staged.append(f"ui-6-settings-{page}")

    # ------------------------------------------------- 7 截图三态 + 9 类标注
    window.show_viewer()
    wait(0.8)
    # 截图演示的底图用「文档页」（有真实文字纹理），马赛克压在文字上才看得出来；
    # sample 图都是合成渐变，打码前后没差别，拿去给客户看等于没演示。
    backdrop = PhotoBackdrop()
    backdrop.use(DEMO)
    backdrop.flash()
    window.hide()
    wait(0.8)

    if not window.start_screenshot("ui"):
        print("[ui] 截图唤起失败")
        app.quit()
        return 1
    for _ in range(200):
        QApplication.processEvents()
        if getattr(window, "_overlay", None) is not None:
            break
        time.sleep(0.03)
    overlay = getattr(window, "_overlay", None)
    if overlay is None:
        print("[ui] 没有覆盖层")
        app.quit()
        return 1

    def ojs(code: str):
        page = getattr(window, "_overlay", None)
        if page is None:
            return None
        target = page.host.view.page()
        box: dict[str, object] = {}
        done = {"ok": False}

        def got(result) -> None:
            box["v"] = result
            done["ok"] = True

        target.runJavaScript(code, got)
        deadline = time.time() + 6
        while not done["ok"] and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        return box.get("v")

    def oj(code: str):
        raw = ojs(code)
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except ValueError:
                return raw
        return raw

    for _ in range(200):
        if ojs("!!(window.Letu && Letu.shot && Letu.shot.state.ready)") is True:
            break
        time.sleep(0.05)
    expect = oj("JSON.stringify({w:window.screen.width})")
    for _ in range(120):
        size = oj("JSON.stringify({w:window.innerWidth})")
        if size and size.get("w", 0) >= int(expect.get("w", 0)) - 1:
            break
        time.sleep(0.03)
    wait(0.35)

    ojs("Letu.shot.select(260,110,660,520)")
    wait(0.6)
    grab(getattr(window, "_overlay"), "ui-7-shot-collapsed")
    staged.append("ui-7-shot-collapsed")

    ojs("document.querySelector('.bar [data-act=\"expand\"]').click()")
    wait(0.9)
    grab(getattr(window, "_overlay"), "ui-7-shot-expanded")
    staged.append("ui-7-shot-expanded")

    # 9 类标注 + 连续 3 个编号（1 2 3）；马赛克压在有纹理的区域上才看得见
    marks = [
        "{type:'rect',color:'#F0B429',width:3,points:[[20,20],[200,110]]}",
        "{type:'ellipse',color:'#F0B429',width:3,points:[[230,20],[400,110]]}",
        "{type:'arrow',color:'#E5484D',width:3,points:[[440,105],[620,40]]}",
        "{type:'line',color:'#E5484D',width:3,points:[[20,142],[220,142]]}",
        "{type:'marker',color:'#F0B429',width:20,opacity:.55,"
        "points:[[26,190],[110,198],[190,190]]}",
        "{type:'mosaic',color:'#F0B429',width:40,extra:{blockSize:14},"
        "points:[[250,172],[400,184],[556,176]]}",
        "{type:'text',color:'#E5484D',fontSize:16,text:'已脱敏',"
        "points:[[452,470]]}",
        "{type:'number',color:'#F0B429',value:1,points:[[32,306]]}",
        "{type:'number',color:'#F0B429',value:2,points:[[78,306]]}",
        "{type:'number',color:'#F0B429',value:3,points:[[124,306]]}",
        "{type:'zoom',color:'#F0B429',points:[[300,432]],extra:{radius:56,zoom:2}}",
    ]
    for mark in marks:
        ojs(f"Letu.shot.annotate({mark})")
    wait(0.9)
    grab(getattr(window, "_overlay"), "ui-7-shot-annot")
    staged.append("ui-7-shot-annot")
    # S3 证据：同一张 9 类标注图，另存一份好找的名字
    Image.open(SHOTS / "ui-7-shot-annot.png").save(SHOTS / "shot-annot-9.png")

    # 导出真 PNG（Python 侧 Pillow 栅格化），用编号白像素与马赛克梯度做判定
    before = {p.name for p in OUT.glob("乐图截图-*.png")}
    ojs("Letu.shot.exportAs('save')")
    wait(2.6)
    for _ in range(80):
        QApplication.processEvents()
        if getattr(window, "_overlay", None) is None:
            break
        time.sleep(0.03)
    files = [p for p in OUT.glob("乐图截图-*.png") if p.name not in before]
    verdict: dict[str, object] = {"exported": [p.name for p in files]}
    if files:
        shot_path = max(files, key=lambda p: p.stat().st_mtime)
        with Image.open(shot_path) as image:
            rgb = image.convert("RGB")
            print("[ui] 导出", shot_path.name, rgb.size)

            def white_in(cx: int, cy: int, box_size: int = 12) -> int:
                area = rgb.crop((cx - box_size // 2, cy - box_size // 2,
                                 cx + box_size // 2, cy + box_size // 2))
                return sum(1 for px in area.getdata() if min(px) > 215)

            digits = [white_in(cx, 306) for cx in (32, 78, 124)]
            mosaic_area = rgb.crop((240, 155, 570, 205))
            grey = list(mosaic_area.convert("L").getdata())
            grad = sum(abs(grey[i + 1] - grey[i]) for i in range(len(grey) - 1)) / max(
                1, len(grey) - 1
            )
            control = rgb.crop((250, 222, 580, 272)).convert("L")
            control_grey = list(control.getdata())
            control_grad = sum(
                abs(control_grey[i + 1] - control_grey[i]) for i in range(len(control_grey) - 1)
            ) / max(1, len(control_grey) - 1)

            # 放大镜：环上应有一圈「比纸面暗」的像素（白环 + 深色承托环）
            import math

            ring = 0
            zx, zy, zr = 300, 432, 56
            px = rgb.load()
            for step in range(720):
                angle = step * math.pi / 360
                for offset in (0, 1, 2):
                    x = int(zx + (zr + offset) * math.cos(angle))
                    y = int(zy + (zr + offset) * math.sin(angle))
                    if 0 <= x < rgb.width and 0 <= y < rgb.height:
                        r, g, b = px[x, y]
                        if r + g + b < 240 * 3:
                            ring += 1
            verdict.update({
                "zoomRingDarkPixels": ring,
                "badgeWhitePixels": digits,
                "mosaicGrayStep": round(grad, 2),
                "controlGrayStep": round(control_grad, 2),
            })

    # S2 证据：从「给客户看的演示图」上把三个徽章裁出来放大 3×
    overlay_img = Image.open(SHOTS / "ui-7-shot-annot.png")
    band = overlay_img.crop((260 + 14, 110 + 288, 260 + 146, 110 + 324))
    band = band.resize((band.width * 3, band.height * 3), Image.Resampling.LANCZOS)
    band.save(SHOTS / "shot-num-3x.png")
    print("[ui] 编号 3× ->", SHOTS / "shot-num-3x.png")

    print("[ui] verdict:", json.dumps(verdict, ensure_ascii=False))
    print("[ui] 共", len(staged), "张:", ", ".join(staged))
    app.quit()
    ok = bool(files) and all(v > 20 for v in (verdict.get("badgeWhitePixels") or [0]))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
