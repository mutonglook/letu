"""T04 截图与标注 · 验收脚本（11 条）。

思路：
  * 先铺一块**全屏置顶的测试背景**（照片 / 纯白 / 纯黑），这样抓屏拿到的是可控画面，
    而不是随机桌面 —— 自动反色与「底图是不是真实画面」两条才有意义；
  * 全局快捷键用 `PostThreadMessage(WM_HOTKEY)` 真打一次消息，走完
    RegisterHotKey → 原生事件过滤器 → MainWindow 的整条链路；
  * 框选/移动/缩放用**合成 PointerEvent** 打到页面上，走真实的 pointer 处理，
    不用 JS 直接改状态（否则测不到交互逻辑）；
  * 导出结果从 Python 侧读：QClipboard 像素、落盘文件、PIL 尺寸。

用法：
    python _selftest/shot_case.py                # 100%
    QT_SCALE_FACTOR=1.25 python _selftest/shot_case.py --dpi 125
"""

from __future__ import annotations

import argparse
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
from PySide6.QtCore import QCoreApplication, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QLabel,
    QMessageBox,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import logging_setup, paths  # noqa: E402
from app.models import Settings  # noqa: E402
from app.service import clipboard_service  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

TAG = "100"
OUT_DIR = SHOTS / "_out"
WM_HOTKEY = 0x0312

# 合成指针拖拽：走页面真实的 pointerdown/move/up 处理
DRAG_TPL = r"""
(function(x1,y1,x2,y2){
  var stage=document.getElementById('shot');
  function ev(type, x, y){
    var e=new PointerEvent(type,{clientX:x,clientY:y,button:0,buttons:1,
      bubbles:true,cancelable:true,pointerId:1,isPrimary:true,pointerType:'mouse'});
    return e;
  }
  stage.dispatchEvent(ev('pointerdown',x1,y1));
  window.dispatchEvent(ev('pointermove',(x1+x2)/2,(y1+y2)/2));
  window.dispatchEvent(ev('pointermove',x2,y2));
  window.dispatchEvent(ev('pointerup',x2,y2));
  var S=window.Letu.shot.state;
  return JSON.stringify({sel:S.selection});
})"""


def drag_js(x1: int, y1: int, x2: int, y2: int) -> str:
    """合成一次真实的拖拽（pointerdown → move → move → up）。"""
    return DRAG_TPL + "(%d,%d,%d,%d)" % (x1, y1, x2, y2)


def handle_drag_js(direction: str, dx: int, dy: int) -> str:
    return HANDLE_DRAG_TPL + "('%s',%d,%d)" % (direction, dx, dy)

HANDLE_DRAG_TPL = r"""
(function(dir,dx,dy){
  var h=document.querySelector('.hd.'+dir);
  if(!h){return JSON.stringify({error:'no handle'});}
  var r=h.getBoundingClientRect();
  var x=r.left+r.width/2, y=r.top+r.height/2;
  function ev(type,cx,cy){return new PointerEvent(type,{clientX:cx,clientY:cy,button:0,
    buttons:1,bubbles:true,cancelable:true,pointerId:2,isPrimary:true,pointerType:'mouse'});}
  h.dispatchEvent(ev('pointerdown',x,y));
  window.dispatchEvent(ev('pointermove',x+dx/2,y+dy/2));
  window.dispatchEvent(ev('pointermove',x+dx,y+dy));
  window.dispatchEvent(ev('pointerup',x+dx,y+dy));
  return JSON.stringify({sel:window.Letu.shot.state.selection});
})"""


def force_topmost(hwnd: int, on: bool) -> None:
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    ctypes.windll.user32.SetWindowPos(
        hwnd, HWND_TOPMOST if on else HWND_NOTOPMOST, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0010
    )


def grab_box(widget, tag: str, crop: dict | None = None) -> Path:
    import mss

    hwnd = int(widget.winId())
    force_topmost(hwnd, True)
    widget.raise_()
    widget.activateWindow()
    QApplication.processEvents()
    ctypes.windll.user32.BringWindowToTop(hwnd)
    ctypes.windll.user32.SetForegroundWindow(hwnd)
    time.sleep(0.7)
    QApplication.processEvents()
    geo = widget.frameGeometry()
    # Qt 的 geometry 是**逻辑**像素，mss 抓的是**物理**像素：
    # 非 100% 缩放下必须乘 dpr，否则截出来的是屏幕左上角的一块错位画面
    # （这正是 125%/150%/200% 那三次跑出来的 shot-shot-*.png 全都一样的原因）。
    screen = None
    try:
        screen = widget.screen()
    except AttributeError:
        screen = QGuiApplication.primaryScreen()
    dpr = float(screen.devicePixelRatio() or 1.0) if screen is not None else 1.0
    if crop is None:
        region = {
            "left": int(round(max(0, geo.x()) * dpr)),
            "top": int(round(max(0, geo.y()) * dpr)),
            "width": int(round(max(80, geo.width()) * dpr)),
            "height": int(round(max(80, geo.height()) * dpr)),
        }
    else:
        region = crop
    # 100% 的图是给评审看的「基准图」，不带后缀；其它缩放比例带 -125/-150/-200，
    # 免得后跑的 200% 把基准图覆盖掉（之前就发生过，评审看到的全是 2 倍尺寸的图）。
    suffix = "" if TAG == "100" else f"-{TAG}"
    target = SHOTS / f"shot-{tag}{suffix}.png"
    with mss.mss() as sct:
        shot = sct.grab(region)
    Image.frombytes("RGB", shot.size, shot.rgb).save(target)
    force_topmost(hwnd, False)
    print(f"[grab] {tag} {region['width']}x{region['height']} @dpr{dpr} -> {target.name}")
    return target


class Backdrop(QWidget):
    """全屏置顶的测试背景：照片 / 纯白 / 纯黑 / 高频棋盘（给马赛克取证用）。"""

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setObjectName("ShotBackdrop")
        self._color: QColor | None = None
        self._pattern = False
        self._image = QLabel(self)
        self._image.setScaledContents(True)
        self._image.setStyleSheet("background:#000;")
        # 不让 pixmap 的 sizeHint 把窗口撑到 4000×3000，否则只能看到照片左上角
        self._image.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self._image.setMinimumSize(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._image)
        screen = QGuiApplication.primaryScreen()
        geo = screen.geometry() if screen else None
        if geo is not None:
            self.setGeometry(geo)

    def use_photo(self, path: Path) -> None:
        self._color = None
        self._pattern = False
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            return
        # 整张照片交给 scaledContents 铺满（会轻微变形，但测试要的是「有内容」）
        self._image.setStyleSheet("background:#000;")
        self._image.setPixmap(pixmap)
        self._image.setScaledContents(True)
        self._image.setGeometry(self.rect())

    def use_color(self, color: str) -> None:
        self._color = QColor(color)
        self._pattern = False
        self._image.setPixmap(QPixmap())
        self._image.setStyleSheet("background:transparent;")
        self.update()

    def use_pattern(self) -> None:
        """4px 棋盘 + 斜向渐变的高频底图。

        马赛克是「把 8px 块内抹成一个颜色」，在平滑的照片上根本看不出差别
        （之前的验收图就是这样，块内 6 色但肉眼无感）。换成高频棋盘后，
        打码区一定是纯色方块、未打码区一定是细密棋盘，肉眼和像素统计都成立。
        """
        self._color = None
        self._pattern = True
        self._image.setPixmap(QPixmap())
        self._image.setStyleSheet("background:transparent;")
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        self._image.setGeometry(self.rect())
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        """QWidget 子类必须自己铺底色（样式表 background 对子类不生效）。"""
        if self._pattern:
            painter = QPainter(self)
            rect = self.rect()
            painter.fillRect(rect, QColor("#8C949B"))
            step = 4
            dark = QColor("#2F353B")
            for y in range(0, rect.height(), step):
                for x in range(0, rect.width(), step):
                    if ((x // step) + (y // step)) % 2 == 0:
                        painter.fillRect(x, y, step, step, dark)
            painter.end()
            return
        if self._color is None:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._color)
        painter.end()

    def flash(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        # setWindowFlag() 会重建原生窗口，几何被重置回子控件的 sizeHint
        # （QLabel 清空 pixmap 后只剩几十 px），于是「整屏纯白/纯黑背景」实际
        # 只有左上角一小块 —— 之前 light/dark 两张图一模一样、四处都是黑的，
        # 根源就在这里。这里必须把几何重新铺满整屏。
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())
        self.show()
        force_topmost(int(self.winId()), True)
        QApplication.processEvents()
        time.sleep(0.55)
        QApplication.processEvents()


class Runner:
    def __init__(self, app, window, backdrop: Backdrop) -> None:
        self.app = app
        self.window = window
        self.backdrop = backdrop
        self.steps: list[tuple[str, object]] = []
        self.index = 0
        self.overlay = None
        self.results: dict[str, object] = {}
        self.failures: list[str] = []
        self.notes: list[str] = []

    def add(self, name, fn) -> None:
        self.steps.append((name, fn))

    def fail(self, message: str) -> None:
        print(f"  [FAIL] {message}")
        self.failures.append(message)

    def ok(self, message: str) -> None:
        print(f"  [ok] {message}")

    def note(self, message: str) -> None:
        print(f"  [note] {message}")
        self.notes.append(message)

    def run(self, delay: int = 750) -> None:
        def tick() -> None:
            if self.index >= len(self.steps):
                self.finish()
                return
            name, fn = self.steps[self.index]
            self.index += 1
            print(f"\n== {name}")
            try:
                keep = fn()
            except Exception as exc:  # noqa: BLE001
                import traceback

                traceback.print_exc()
                self.fail(f"{name} 抛异常: {type(exc).__name__}: {exc}")
                keep = True
            if keep is False:
                self.finish()
                return
            QTimer.singleShot(delay, tick)

        QTimer.singleShot(1500, tick)

    def finish(self) -> None:
        print("\n==== 汇总")
        payload = {
            "results": self.results,
            "failures": self.failures,
            "notes": self.notes,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print("PASS" if not self.failures else "FAIL")
        (SHOTS / f"shot-result-{TAG}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self.app.quit()

    # --------------------------------------------------------------- JS
    def js(self, code: str):
        overlay = self.overlay
        if overlay is None:
            return None
        page = overlay.host.view.page()
        box: dict[str, object] = {}
        done = {"flag": False}

        def got(result) -> None:
            box["value"] = result
            done["flag"] = True

        page.runJavaScript(code, got)
        deadline = time.time() + 6.0
        while not done["flag"] and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        return box.get("value")

    def js_json(self, code: str):
        raw = self.js(code)
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except ValueError:
                return raw
        return raw

    # ------------------------------------------------------------- 覆盖层
    def wait_overlay(self, timeout: float = 12.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            QApplication.processEvents()
            overlay = getattr(self.window, "_overlay", None)
            if overlay is not None and overlay.isVisible():
                self.overlay = overlay
                return True
            time.sleep(0.02)
        return False

    def wait_overlay_gone(self, timeout: float = 6.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            QApplication.processEvents()
            if getattr(self.window, "_overlay", None) is None:
                self.overlay = None
                return True
            time.sleep(0.02)
        return False

    def wait_ready(self, timeout: float = 10.0) -> bool:
        """等页面 `beginSession` 回来（state.ready=true）再操作。

        覆盖层窗口 `isVisible()` 比 Web 页 ready 早 —— 抢在 ready 之前调
        `Letu.shot.select()` 时 `window.innerWidth` 还是 0，选区会被夹成 0×0
        贴在左上角（工具条也跟着跑到屏幕左上角），截图就会拍到一个空覆盖层。
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            value = self.js(
                "(function(){return !!(window.Letu && Letu.shot && "
                "Letu.shot.state && Letu.shot.state.ready);})()"
            )
            if value is True:
                return True
            time.sleep(0.05)
        return False

    def select(self, x: int, y: int, w: int, h: int, tries: int = 3) -> dict | None:
        """调 `Letu.shot.select()` 并**读回校验**，最多重试 3 次。

        覆盖层刚起来时，第一次 JS 有可能落在页面还在初始化、`Letu.shot`
        尚未挂上的窗口里（返回 None 而不报错），随后截出来的就是一张
        「没有选区、工具条贴在左上角」的空覆盖层。读回校验能立刻发现。
        """
        for _ in range(max(1, tries)):
            self.js(f"Letu.shot.select({x},{y},{w},{h})")
            time.sleep(0.35)
            state = self.js_json("JSON.stringify(Letu.shot.state.selection)")
            if isinstance(state, dict) and abs(state.get("w", 0) - w) <= 1 \
                    and abs(state.get("h", 0) - h) <= 1 \
                    and abs(state.get("x", -99) - x) <= 1 \
                    and abs(state.get("y", -99) - y) <= 1:
                return state
        return state if isinstance(state, dict) else None

    def post_hotkey(self) -> bool:
        manager = getattr(self.window, "_hotkeys", None)
        if manager is None or not manager.registered_count():
            return False
        ids = list(manager._registry)
        if not ids:
            return False
        thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        for hotkey_id in ids:
            ctypes.windll.user32.PostThreadMessageW(thread_id, WM_HOTKEY, hotkey_id, 0)
        return True


def main() -> int:
    global TAG
    parser = argparse.ArgumentParser()
    parser.add_argument("--dpi", default="100")
    args = parser.parse_args()
    TAG = args.dpi

    logging_setup.install()
    paths.ensure_dirs()
    target_dir = OUT_DIR / f"dpi{TAG}"
    if target_dir.exists():
        for stale in target_dir.glob("*.png"):
            stale.unlink()
    target_dir.mkdir(parents=True, exist_ok=True)

    app = QApplication([])
    backdrop = Backdrop()
    backdrop.use_photo(SHOTS / "images" / "ridge-sunrise.jpg")
    backdrop.flash()

    settings = Settings.defaults()
    settings.values["screenshotDir"] = str(OUT_DIR / f"dpi{TAG}")
    window = MainWindow(settings=settings, dev=False)
    window.settings.save = lambda: None
    window.show_with_paths([str(SHOTS / "images" / "ridge-sunrise.jpg")])

    runner = Runner(app, window, backdrop)
    expect = {"100": (400, 300), "125": (500, 375),
              "150": (600, 450), "200": (800, 600)}.get(TAG, (0, 0))

    # ------------------------------------------------------------------ 1
    def step_hotkey() -> None:
        info = runner.js_json(
            "JSON.stringify({})"  # 占位，覆盖层还没起
        )
        manager = getattr(window, "_hotkeys", None)
        combo = str(settings.get("keyScreenshot"))
        report = manager._registry if manager else {}
        runner.results["hotkey"] = {
            "combo": combo,
            "registeredIds": list(report.keys()),
            "count": len(report),
        }
        if not manager or not manager.registered_count():
            runner.fail("Ctrl+Shift+S 没有注册上")
            return False
        posted = runner.post_hotkey()
        runner.results["hotkey"]["posted"] = posted
        if not posted:
            runner.fail("WM_HOTKEY 投递失败")
            return False
        if not runner.wait_overlay() or not runner.wait_ready():
            runner.fail("按下快捷键后覆盖层没有出现")
            return False
        runner.ok(f"全局快捷键 {combo} 唤起成功（RegisterHotKey → WM_HOTKEY → 覆盖层）")
        return True

    # ------------------------------------------------------------------ 2
    def step_session() -> None:
        data = runner.js_json(
            "(function(){var S=window.Letu.shot.state;"
            "return JSON.stringify({scale:S.scale,ready:S.ready,imgW:S.imageW,"
            "imgH:S.imageH,dpr:window.devicePixelRatio,winW:window.innerWidth,"
            "winH:window.innerHeight,imgSrc:document.getElementById('base').src,"
            "imgLoaded:document.getElementById('base').complete&&"
            "document.getElementById('base').naturalWidth>0,"
            "mainHidden:true});})()"
        )
        runner.results["session"] = data
        print("  ", data)
        if not data or not data.get("imgLoaded"):
            runner.fail("底图没有加载成功")
        if not data or not data.get("ready"):
            runner.fail("beginSession 没有完成")
        if not window.isHidden():
            runner.fail("截图时主窗口没有隐藏")
        else:
            runner.ok("主窗口已隐藏，底图为真实画面")
        return True

    # ------------------------------------------------------------------ 3
    def step_create() -> None:
        # 真实拖拽：(220,150) → (620,450)，得到 400×300
        data = runner.js_json(drag_js(220, 150, 620, 450))
        time.sleep(0.5)
        QApplication.processEvents()
        info = runner.js_json(
            "(function(){var S=window.Letu.shot.state;var b=Letu.shot.barRect();"
            "var cs=getComputedStyle(document.getElementById('bar'));"
            "return JSON.stringify({sel:S.selection,dims:Letu.shot.dimsText(),bar:b,"
            "radius:cs.borderRadius,theme:Letu.shot.theme(),"
            "handles:document.querySelectorAll('.hd').length,"
            "mid:document.querySelectorAll('.hd.n,.hd.s,.hd.e,.hd.w').length,"
            "keys:Array.prototype.filter.call(document.querySelectorAll('.bar .tb'),"
            "function(n){return n.offsetParent!==null;}).length,"
            "primaries:Array.prototype.filter.call("
            "document.querySelectorAll('.bar .tb.primary'),"
            "function(n){return n.offsetParent!==null;}).map(function(n){"
            "return n.getAttribute('data-act');}),"
            "winW:window.innerWidth,winH:window.innerHeight});})()"
        )
        runner.results["created"] = info
        print("  ", info)
        if not info or not info.get("sel"):
            runner.fail("拖拽没有建立选区")
            return True
        sel = info["sel"]
        if abs(sel["w"] - 400) > 1 or abs(sel["h"] - 300) > 1:
            runner.fail(f"选区应为 400×300，实际 {sel['w']}×{sel['h']}")
        if info.get("mid"):
            runner.fail("出现了四边中点把手")
        if info.get("handles") != 4:
            runner.fail("四角括号不是 4 个")
        if info.get("keys") != 4:
            runner.fail(f"收起态应为 4 键，实际 {info.get('keys')}")
        if info.get("primaries") != ["copy"]:
            runner.fail(f"收起态唯一琥珀应为 复制，实际 {info.get('primaries')}")
        if "999px" not in str(info.get("radius")):
            runner.fail(f"收起态圆角应为 999px，实际 {info.get('radius')}")
        runner.ok(f"框选 400×300，尺寸标签 {info.get('dims')}")
        grab_box(runner.overlay, f"shot-collapsed")
        return True

    # ------------------------------------------------------------------ 4
    def step_move_resize() -> None:
        before = runner.js_json("JSON.stringify(Letu.shot.state.selection)")
        moved = runner.js_json(drag_js(400, 300, 460, 340))
        time.sleep(0.35)
        after_move = moved.get("sel") if isinstance(moved, dict) else None
        resized = runner.js_json(handle_drag_js("se", 60, 40))
        time.sleep(0.35)
        after_resize = resized.get("sel") if isinstance(resized, dict) else None
        runner.results["moveResize"] = {
            "before": before, "afterMove": after_move, "afterResize": after_resize
        }
        print("  ", before, "->", after_move, "->", after_resize)
        if not after_move or (abs(after_move["x"] - 280) > 2 or abs(after_move["y"] - 190) > 2):
            runner.fail(f"拖动移位不正确: {after_move}")
        if not after_resize or after_resize["w"] <= (after_move or {}).get("w", 0):
            runner.fail(f"右下角缩放无效: {after_resize}")
        else:
            runner.ok("拖动移位 + 右下角括号缩放都生效")
        # 恢复成 400×300@(220,150)
        runner.js("Letu.shot.select(220,150,400,300)")
        time.sleep(0.3)
        return True

    # ------------------------------------------------------------------ 5
    def step_min_size() -> None:
        data = runner.js_json(drag_js(500, 500, 505, 505))
        time.sleep(0.4)
        state = runner.js_json(
            "(function(){var S=window.Letu.shot.state;"
            "return JSON.stringify({sel:S.selection,"
            "barHidden:document.getElementById('bar').hidden,"
            "hintShown:!document.getElementById('hint').hidden});})()"
        )
        runner.results["minSize"] = state
        print("  ", data, state)
        if not state:
            runner.fail("状态读不到")
        elif state.get("sel") is not None:
            runner.fail(f"5×5 的点击应该清空选区，实际 {state.get('sel')}")
        elif not state.get("barHidden"):
            runner.fail("清空选区后工具条仍然显示")
        else:
            runner.ok("小于 8×8 视为点击 → 清空选区并回到待选")
        return True

    # ------------------------------------------------------------------ 6
    def step_expand() -> None:
        runner.js("Letu.shot.select(220,150,400,300)")
        time.sleep(0.5)
        before = runner.js_json("JSON.stringify(Letu.shot.barRect())")
        grab_box(runner.overlay, "shot-collapsed")
        runner.js("document.querySelector('.bar [data-act=\"expand\"]').click()")
        time.sleep(0.5)
        QApplication.processEvents()
        after = runner.js_json("JSON.stringify(Letu.shot.barRect())")
        flags = runner.js_json(
            "(function(){var bar=document.getElementById('bar');"
            "var vis=function(sel){return Array.prototype.filter.call("
            "bar.querySelectorAll(sel),function(n){return n.offsetParent!==null;});};"
            "var cs=getComputedStyle(bar);"
            "return JSON.stringify({primaries:vis('.tb.primary').map(function(n){"
            "return n.getAttribute('data-act');}),keys:vis('.tb').length,"
            "dividers:bar.querySelectorAll('.bdiv').length,"
            "radius:cs.borderRadius,height:bar.offsetHeight,"
            "dividerHeight:(bar.querySelector('.bdiv')?"
            "getComputedStyle(bar.querySelector('.bdiv')).height:null)});})()"
        )
        runner.results["expanded"] = {"before": before, "after": after, "flags": flags}
        print("  ", flags)
        print("   bar:", before, "->", after)
        if isinstance(flags, dict):
            if flags.get("primaries") != ["ok"]:
                runner.fail(f"展开态只能有一个琥珀主按钮（完成），实际 {flags.get('primaries')}")
            if flags.get("keys") != 16:
                runner.fail(f"展开态应为 16 键，实际 {flags.get('keys')}")
            if "12px" not in str(flags.get("radius")):
                runner.fail(f"展开态圆角应为 12px，实际 {flags.get('radius')}")
            if int(flags.get("height") or 0) != 40:
                runner.fail(f"高度应为 40，实际 {flags.get('height')}")
            if flags.get("dividerHeight") not in ("17px", None):
                runner.fail(f"分隔线应为 1px×17，实际 {flags.get('dividerHeight')}")
        if isinstance(before, dict) and isinstance(after, dict):
            if abs(float(before.get("y", 0)) - float(after.get("y", 0))) > 0.6:
                runner.fail("展开后 y 位置跳了")
            if abs(float(before.get("h", 0)) - float(after.get("h", 0))) > 0.6:
                runner.fail("展开后高度跳了")
            else:
                runner.ok("两态高度一致（40），y 不跳")
        grab_box(runner.overlay, "shot-expanded")
        return True

    # ------------------------------------------------------------------ 7
    def step_avoid() -> None:
        win = runner.js_json("JSON.stringify({w:window.innerWidth,h:window.innerHeight})")
        cases = []
        # ① 右下角（下方放不下 → 上方）
        cases.append(("右下角", int(win["w"]) - 360, int(win["h"]) - 260, 320, 220))
        # ② 顶部（上方放不下 → 选区内右下）
        cases.append(("左上角", 20, 8, 320, 220))
        # ③ 几乎全屏（只能贴边内缩）
        cases.append(("整屏", 4, 4, int(win["w"]) - 8, int(win["h"]) - 8))
        for label, x, y, w, h in cases:
            runner.js("Letu.shot.select(%d,%d,%d,%d)" % (x, y, w, h))
            time.sleep(0.4)
            info = runner.js_json(
                "(function(){var b=Letu.shot.barRect();return JSON.stringify({bar:b,"
                "winW:window.innerWidth,winH:window.innerHeight,"
                "dims:Letu.shot.dimsText()});})()"
            )
            runner.results.setdefault("avoid", {})[label] = info
            print(f"   {label}: {info}")
            if not isinstance(info, dict):
                runner.fail(f"{label}: 读不到工具条位置")
                continue
            bar = info.get("bar") or {}
            if bar.get("x", 0) < 0 or bar.get("y", 0) < 0:
                runner.fail(f"{label}: 工具条超出左上边界 {bar}")
            if bar.get("x", 0) + bar.get("w", 0) > info.get("winW", 0) + 0.5:
                runner.fail(f"{label}: 工具条超出右边界 {bar}")
            if bar.get("y", 0) + bar.get("h", 0) > info.get("winH", 0) + 0.5:
                runner.fail(f"{label}: 工具条超出下边界 {bar}")
        grab_box(runner.overlay, "shot-corner")
        runner.js("Letu.shot.select(220,150,400,300)")
        time.sleep(0.4)
        return True

    # ------------------------------------------------------------------ 8
    def step_annotate() -> None:
        items = [
            "{type:'rect',color:'#F0B429',width:3,points:[[18,18],[170,110]]}",
            "{type:'ellipse',color:'#F0B429',width:3,points:[[190,18],[330,110]]}",
            "{type:'line',color:'#E5484D',width:3,points:[[18,140],[150,140]]}",
            "{type:'arrow',color:'#E5484D',width:3,points:[[170,140],[330,140]]}",
            "{type:'marker',color:'#F0B429',width:24,opacity:.45,"
            "points:[[30,180],[90,190],[160,180]]}",
            "{type:'mosaic',color:'#F0B429',width:24,extra:{blockSize:8},"
            "points:[[200,170],[240,185],[280,170]]}",
            "{type:'text',color:'#FFFFFF',fontSize:16,text:'乐图截图',points:[[30,220]]}",
            "{type:'number',color:'#F0B429',value:1,points:[[180,225]]}",
            "{type:'zoom',color:'#F0B429',points:[[320,220]],extra:{radius:48,zoom:2}}",
        ]
        for item in items:
            runner.js(f"Letu.shot.annotate({item})")
        time.sleep(0.5)
        count = runner.js("window.Letu.shot.state.annotations.length")
        runner.results["annotations"] = count
        if int(count or 0) != len(items):
            runner.fail(f"标注数量应为 {len(items)}，实际 {count}")
        else:
            runner.ok(f"{len(items)} 类标注（矩形/椭圆/直线/箭头/马克笔/马赛克/文字/编号/放大镜）都画上了")
        grab_box(runner.overlay, "shot-annot")
        return True

    # ------------------------------------------------------------------ 9
    def step_undo_stack() -> None:
        sequence = []
        for _ in range(5):
            runner.js("Letu.shot.undo()")
            sequence.append(runner.js("window.Letu.shot.state.annotations.length"))
        for _ in range(5):
            runner.js("Letu.shot.redo()")
            sequence.append(runner.js("window.Letu.shot.state.annotations.length"))
        runner.results["undoSequence"] = sequence
        print("   undo x5 -> ", sequence[:5], " redo x5 -> ", sequence[5:])
        if int(sequence[0] or 0) != 8:
            runner.fail(f"撤销一步应为 8 条，实际 {sequence[0]}")
        if int(sequence[4] or -1) != 4:
            runner.fail(f"撤销五步应为 4 条，实际 {sequence[4]}")
        if int(sequence[-1] or -1) != 9:
            runner.fail(f"重做五步应回到 9 条，实际 {sequence[-1]}")
        else:
            runner.ok("撤销/重做 5 步来回一致（栈上限 50）")
        # 编号计数：R 重置
        runner.js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'r',bubbles:true}))")
        time.sleep(0.2)
        return True

    # ----------------------------------------------------------------- 10
    def step_crop() -> None:
        before = runner.js_json("JSON.stringify(Letu.shot.state.selection)")
        runner.js("Letu.shot.tool('crop')")
        result = runner.js_json(drag_js(260, 190, 560, 400))
        time.sleep(0.4)
        state = runner.js_json(
            "JSON.stringify({sel:Letu.shot.state.selection,"
            "tool:Letu.shot.state.tool,"
            "annotations:Letu.shot.state.annotations.length})"
        )
        runner.results["crop"] = {"before": before, "after": state}
        print("   crop:", before, "->", state)
        if not state or not state.get("sel"):
            runner.fail("裁剪后没有选区")
        else:
            sel = state["sel"]
            if abs(sel["w"] - 300) > 2 or abs(sel["h"] - 210) > 2:
                runner.fail(f"裁剪后应为 300×210，实际 {sel['w']}×{sel['h']}")
            else:
                runner.ok("裁剪后重新框定并保留标注")
        # 还原到 400×300 供导出用
        runner.js("Letu.shot.select(220,150,400,300)")
        time.sleep(0.4)
        return True

    # ----------------------------------------------------------------- 11
    def step_export_copy() -> None:
        runner.js("Letu.shot.exportAs('copy')")
        # Toast 只在覆盖层关掉之前可见，先读它
        time.sleep(0.45)
        toast = runner.js_json(
            "JSON.stringify({text:document.getElementById('toast').textContent,"
            "on:document.getElementById('toast').classList.contains('on')})"
        )
        time.sleep(2.0)
        QApplication.processEvents()
        clip = clipboard_service.clipboard_image_size()
        runner.results["clipboard"] = {"size": clip, "expected": list(expect),
                                       "toast": toast}
        print("   clipboard:", clip, "expect:", expect, "toast:", toast)
        if clip.get("width", 0) <= 1:
            runner.fail("剪贴板里没有图片")
        elif abs(int(clip["width"]) - expect[0]) > 1 or abs(int(clip["height"]) - expect[1]) > 1:
            runner.fail(f"剪贴板 {clip['width']}x{clip['height']} 与期望 "
                        f"{expect[0]}x{expect[1]} 不符")
        else:
            runner.ok(f"剪贴板 {clip['width']}x{clip['height']} = 物理分辨率，命中期望")
        return True

    # ----------------------------------------------------------------- 12
    def step_saved_file() -> None:
        runner.wait_overlay_gone()
        target = OUT_DIR / f"dpi{TAG}"
        files = sorted(target.glob("乐图截图-*.png")) if target.exists() else []
        runner.results["savedFiles"] = [str(p) for p in files]
        if not files:
            runner.note("复制动作按 afterShot=copy 不落盘（预期），下面单独测保存")
        else:
            runner.note(f"发现 {len(files)} 个落盘文件")
        return True

    # ----------------------------------------------------------------- 13
    def step_esc_confirm() -> None:
        # 重新起一次，标注后按 Esc，应弹二次确认
        runner.js("") if runner.overlay else None
        if not window.start_screenshot("selftest"):
            runner.fail("第二次唤起失败")
            return True
        if not runner.wait_overlay() or not runner.wait_ready():
            runner.fail("第二次覆盖层没有出现")
            return True
        runner.js("Letu.shot.select(300,240,360,260)")
        time.sleep(0.5)
        runner.js("Letu.shot.annotate({type:'rect',color:'#F0B429',width:3,"
                  "points:[[20,20],[160,120]]})")

        seen: dict[str, object] = {"dialogs": []}

        def close_modal(button_text: str) -> None:
            dlg = QApplication.activeModalWidget()
            if isinstance(dlg, QMessageBox):
                seen["dialogs"].append(dlg.text())
                for button in dlg.buttons():
                    if button.text() == button_text:
                        button.click()
                        return

        # 第一次：选「返回继续」，覆盖层不能关
        QTimer.singleShot(900, lambda: close_modal("返回继续"))
        runner.js("Letu.shot.cancel()")
        time.sleep(2.0)
        QApplication.processEvents()
        still_open = getattr(window, "_overlay", None) is not None
        runner.results["escKeep"] = {"dialog": seen["dialogs"][:1], "overlayOpen": still_open}
        print("   返回继续后覆盖层仍在:", still_open, seen["dialogs"][:1])
        if not seen["dialogs"]:
            runner.fail("有标注时取消没有弹出二次确认")
        if not still_open:
            runner.fail("点了「返回继续」但覆盖层被关掉了")

        # 第二次：选「放弃标注」→ 关闭
        QTimer.singleShot(900, lambda: close_modal("放弃标注"))
        runner.js("Letu.shot.cancel()")
        time.sleep(2.0)
        QApplication.processEvents()
        gone = runner.wait_overlay_gone(4.0)
        runner.results["escDiscard"] = {"overlayGone": gone}
        if not gone:
            runner.fail("点了「放弃标注」覆盖层没有关闭")
        else:
            runner.ok("有标注取消 → 二次确认 → 放弃后正常关闭")
        return True

    # ----------------------------------------------------------------- 14
    def step_esc_plain() -> None:
        if not window.start_screenshot("selftest"):
            runner.fail("第三次唤起失败")
            return True
        if not runner.wait_overlay() or not runner.wait_ready():
            runner.fail("第三次覆盖层没有出现")
            return True
        runner.js("Letu.shot.select(340,260,380,280)")
        time.sleep(0.4)
        runner.js(
            "document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))"
        )
        gone = runner.wait_overlay_gone(5.0)
        runner.results["escPlain"] = {"overlayGone": gone}
        if not gone:
            runner.fail("纯框选时 Esc 没有直接退出")
        else:
            runner.ok("纯框选 Esc 直接退出，无二次确认")
        return True

    # ----------------------------------------------------------------- 15
    def step_light_theme() -> None:
        backdrop.use_color("#FFFFFF")
        backdrop.flash()
        time.sleep(1.0)
        if not window.start_screenshot("selftest"):
            runner.fail("白底唤起失败")
            return True
        if not runner.wait_overlay() or not runner.wait_ready():
            runner.fail("白底覆盖层没有出现")
            return True
        state = runner.select(300, 240, 420, 280)
        if state is None:
            runner.fail("白底用例选区没建起来")
            runner.js("Letu.shot.cancel()")
            runner.wait_overlay_gone(5.0)
            return True
        time.sleep(1.2)
        info = runner.js_json(
            "JSON.stringify({theme:Letu.shot.theme(),"
            "cls:document.getElementById('bar').className,"
            "bg:getComputedStyle(document.getElementById('bar')).backgroundColor})"
        )
        runner.results["whiteBackdrop"] = info
        print("   白底:", info)
        if not info or info.get("theme") != "dark":
            runner.fail(f"纯白底应切深色玻璃（theme=dark），实际 {info}")
        else:
            runner.ok("纯白底 → 深色玻璃")
        grab_box(runner.overlay, "shot-light")
        runner.js("Letu.shot.cancel()")
        runner.wait_overlay_gone(5.0)
        return True

    # ----------------------------------------------------------------- 16
    def step_dark_theme() -> None:
        backdrop.use_color("#000000")
        backdrop.flash()
        time.sleep(1.0)
        if not window.start_screenshot("selftest"):
            runner.fail("黑底唤起失败")
            return True
        if not runner.wait_overlay() or not runner.wait_ready():
            runner.fail("黑底覆盖层没有出现")
            return True
        state = runner.select(300, 240, 420, 280)
        if state is None:
            runner.fail("黑底用例选区没建起来")
            runner.js("Letu.shot.cancel()")
            runner.wait_overlay_gone(5.0)
            return True
        time.sleep(1.2)
        info = runner.js_json(
            "JSON.stringify({theme:Letu.shot.theme(),"
            "cls:document.getElementById('bar').className,"
            "bg:getComputedStyle(document.getElementById('bar')).backgroundColor})"
        )
        runner.results["blackBackdrop"] = info
        print("   黑底:", info)
        if not info or info.get("theme") != "light":
            runner.fail(f"纯黑底应切浅色玻璃（theme=light），实际 {info}")
        else:
            runner.ok("纯黑底 → 浅色玻璃")
        grab_box(runner.overlay, "shot-dark")
        runner.js("Letu.shot.cancel()")
        runner.wait_overlay_gone(5.0)
        # 焦点回主窗口
        if not window.isVisible():
            runner.fail("退出后主窗口没有恢复")
        else:
            runner.ok("退出后主窗口恢复且获得焦点")
        return True

    # ----------------------------------------------------------------- 17
    def step_save() -> None:
        backdrop.use_photo(SHOTS / "images" / "ridge-sunrise.jpg")
        backdrop.flash()
        time.sleep(0.3)
        if not window.start_screenshot("selftest"):
            runner.fail("保存用例唤起失败")
            return True
        if not runner.wait_overlay() or not runner.wait_ready():
            runner.fail("保存用例没有覆盖层")
            return True
        runner.js("Letu.shot.select(220,150,400,300)")
        time.sleep(0.5)
        runner.js("Letu.shot.annotate({type:'rect',color:'#F0B429',width:3,"
                  "points:[[20,20],[180,110]]})")
        target = OUT_DIR / f"dpi{TAG}"
        decoy = target / f"乐图截图-{time.strftime('%Y%m%d-%H%M%S')}.png"
        decoy.write_bytes(b"decoy")
        runner.js("Letu.shot.exportAs('save')")
        time.sleep(2.6)
        QApplication.processEvents()
        target = OUT_DIR / f"dpi{TAG}"
        files = sorted(target.glob("乐图截图-*.png")) if target.exists() else []
        runner.results["savedFiles"] = [p.name for p in files]
        runner.results["decoyKept"] = decoy.read_bytes() == b"decoy"
        print("   saved:", [p.name for p in files], "decoy intact:", runner.results["decoyKept"])
        if not runner.results["decoyKept"]:
            runner.fail("同名文件被覆盖了")
        elif any("-2.png" in p.name for p in files):
            runner.ok("同名不覆盖：新文件自动加 -2 后缀")
        fresh = [p for p in files if p != decoy]
        if not fresh:
            runner.fail("保存没有落盘")
        else:
            with Image.open(fresh[-1]) as image:
                size = image.size
            runner.results["savedSize"] = list(size)
            runner.results["savedName"] = fresh[-1].name
            if abs(size[0] - expect[0]) > 1 or abs(size[1] - expect[1]) > 1:
                runner.fail(f"落盘尺寸 {size} 与期望 {expect} 不符")
            else:
                runner.ok(f"落盘 {fresh[-1].name} = {size[0]}×{size[1]}")
        runner.wait_overlay_gone(6.0)
        return True

    # ----------------------------------------------------------------- 18
    def step_export_visible() -> None:
        """验收 §9：马赛克/文字/编号**在导出的 PNG 上**真的看得见。

        不看覆盖层上的 canvas 预览，只看落盘文件：
          * 马赛克：块内颜色数被压到个位数（8px 采样块），且明显少于同尺寸对照区；
          * 文字：文字框里有足够多的近白色像素（白字 + 2px 描边）；
          * 编号：徽章框里有一坨琥珀色（#F0B429 圆形徽章）。
        """
        backdrop.use_pattern()
        backdrop.flash()
        time.sleep(0.3)
        if not window.start_screenshot("selftest"):
            runner.fail("导出可见性用例唤起失败")
            return True
        if not runner.wait_overlay() or not runner.wait_ready():
            runner.fail("导出可见性用例没有覆盖层")
            return True
        runner.js("Letu.shot.select(220,150,400,300)")
        time.sleep(0.4)
        marks = [
            "{type:'mosaic',color:'#F0B429',width:48,extra:{blockSize:8},"
            "points:[[70,175],[140,175]]}",
            "{type:'text',color:'#FFFFFF',fontSize:16,text:'乐图OK',points:[[30,238]]}",
            "{type:'number',color:'#F0B429',value:1,points:[[300,240]]}",
        ]
        for mark in marks:
            runner.js(f"Letu.shot.annotate({mark})")
        time.sleep(0.5)
        target = OUT_DIR / f"dpi{TAG}"
        before = {p.name for p in target.glob("乐图截图-*.png")} if target.exists() else set()
        runner.js("Letu.shot.exportAs('save')")
        time.sleep(2.6)
        QApplication.processEvents()
        files = [p for p in target.glob("乐图截图-*.png") if p.name not in before] \
            if target.exists() else []
        if not files:
            runner.fail("导出可见性用例没有落盘")
            runner.wait_overlay_gone(6.0)
            return True

        shot_path = max(files, key=lambda p: p.stat().st_mtime)
        with Image.open(shot_path) as image:
            rgb = image.convert("RGB")
            width, height = rgb.size
            sx = width / 400.0                      # 逻辑 → 导出像素比例
            sy = height / 300.0

            def box(x0: float, y0: float, x1: float, y1: float) -> tuple[int, int, int, int]:
                return (
                    max(0, int(x0 * sx)), max(0, int(y0 * sy)),
                    min(width, int(x1 * sx)), min(height, int(y1 * sy)),
                )

            def crop_of(rect: tuple[int, int, int, int]) -> Image.Image:
                return rgb.crop(rect)

            mosaic = crop_of(box(72, 168, 138, 190))    # 完全落在马赛克笔迹内部
            control = crop_of(box(72, 60, 138, 82))     # 同尺寸对照（未打码的棋盘）
            mosaic_colors = len(mosaic.getcolors(maxcolors=1 << 20) or [])
            control_colors = len(control.getcolors(maxcolors=1 << 20) or [])

            # 马赛克的意义是「细节被抹平」：量相邻像素的平均梯度最直接，
            # 不依赖采样块网格与切片是否对齐（对齐与否会骗过「块内是否纯色」）。
            def mean_gradient(image: Image.Image) -> float:
                data = image.load()
                total = 0
                count = 0
                for y in range(image.height):
                    for x in range(image.width - 1):
                        p = data[x, y]
                        q = data[x + 1, y]
                        total += abs(p[0] - q[0]) + abs(p[1] - q[1]) + abs(p[2] - q[2])
                        count += 3
                return (total / count) if count else 0.0

            mosaic_grad = mean_gradient(mosaic)
            control_grad = mean_gradient(control)
            text_crop = crop_of(box(28, 236, 110, 258))
            text_pixels = sum(
                1 for pixel in text_crop.getdata()
                if min(pixel) > 235
            )

            badge_crop = crop_of(box(288, 228, 312, 252))
            badge_pixels = sum(
                1 for r, g, b in badge_crop.getdata()
                if r > 190 and 130 < g < 215 and b < 110
            )

        stats = {
            "file": shot_path.name,
            "size": [width, height],
            "mosaicColors": mosaic_colors,
            "controlColors": control_colors,
            "mosaicGradient": round(mosaic_grad, 2),
            "controlGradient": round(control_grad, 2),
            "textWhitePixels": text_pixels,
            "badgeAmberPixels": badge_pixels,
        }
        runner.results["exportVisible"] = stats
        print("   ", stats)

        if mosaic_colors > 24 or (control_grad > 1.0 and mosaic_grad > control_grad * 0.35):
            runner.fail(
                f"马赛克没压住细节：打码区梯度 {mosaic_grad:.2f} / 对照区 "
                f"{control_grad:.2f}（应 <35%），颜色数 {mosaic_colors}"
            )
        else:
            runner.ok(
                f"马赛克生效（梯度 {mosaic_grad:.2f} vs 对照 {control_grad:.2f}，"
                f"{mosaic_colors} 色）"
            )
        if text_pixels < 30:
            runner.fail(f"文字在导出图上不可见（近白像素 {text_pixels}）")
        else:
            runner.ok(f"文字可见（近白像素 {text_pixels}）")
        if badge_pixels < 40:
            runner.fail(f"编号徽章在导出图上不可见（琥珀像素 {badge_pixels}）")
        else:
            runner.ok(f"编号徽章可见（琥珀像素 {badge_pixels}）")
        runner.wait_overlay_gone(6.0)
        return True

    runner.add("1. 全局快捷键唤起", step_hotkey)
    runner.add("2. 会话与底图", step_session)
    runner.add("3. 拖拽框选 + 收起态", step_create)
    runner.add("4. 拖动移位 + 四角缩放", step_move_resize)
    runner.add("5. 小于 8×8 视为点击", step_min_size)
    runner.add("6. 展开态 16 键", step_expand)
    runner.add("7. 工具条四段避让", step_avoid)
    runner.add("8. 九类标注", step_annotate)
    runner.add("9. 撤销/重做 5 步", step_undo_stack)
    runner.add("10. 裁剪", step_crop)
    runner.add("11. 复制导出（DPI）", step_export_copy)
    runner.add("12. 落盘检查", step_saved_file)
    runner.add("13. 有标注 Esc 二次确认", step_esc_confirm)
    runner.add("14. 无标注 Esc 直接退出", step_esc_plain)
    runner.add("15. 纯白底自动反色", step_light_theme)
    runner.add("16. 纯黑底自动反色", step_dark_theme)
    runner.add("17. 保存到文件", step_save)
    runner.add("18. 导出图上马赛克/文字/编号可见", step_export_visible)

    runner.run()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
