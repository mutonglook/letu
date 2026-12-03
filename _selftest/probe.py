"""进程内探针：启动主窗口 → 执行若干 JS → 截图 → 退出。

比纯截图精确：可以直接读页面状态（缩放值、图库格子数、面板文本）。
    python _selftest/probe.py img.jpg --js "__letu.toggleInfo(); 'x'" --shot info
多次 --js 按顺序执行；--js 内部可以写分号。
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

from PySide6.QtCore import QEvent, QPoint, Qt, QCoreApplication, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import paths, logging_setup  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

DEFAULT_PROBE = (
    "JSON.stringify((function(){var L=window.__letu;var S=L.State;return {zoom:S.zoom,"
    "mode:S.mode,dpr:S.dpr,dw:S.displayW,dh:S.displayH,nw:S.naturalW,nh:S.naturalH,"
    "sw:L.el.photoWrap.clientWidth,sh:L.el.photoWrap.clientHeight,pane:S.pane,"
    "rot:S.rotation,flip:S.flipped,label:L.el.zoomLabel.textContent,items:S.items.length,"
    "idx:S.index};})())"
)


def force_topmost(hwnd: int, on: bool) -> None:
    """用 SetWindowPos 临时置顶（不重建窗口，避免 WebEngine 掉帧）。"""
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    ctypes.windll.user32.SetWindowPos(
        hwnd,
        HWND_TOPMOST if on else HWND_NOTOPMOST,
        0, 0, 0, 0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
    )


def grab(window, tag: str) -> None:
    """把应用窗口临时置顶，只截窗口区域（避免其它应用遮挡干扰判读）。"""
    import time

    import mss
    import mss.tools

    hwnd = int(window.winId())
    user32 = ctypes.windll.user32
    force_topmost(hwnd, True)
    window.raise_()
    window.activateWindow()
    QApplication.processEvents()
    # 本机可能还有别的置顶全屏窗口：抢一次前台 + 置顶组第一位，多等一拍
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.9)
    QApplication.processEvents()

    geometry = window.frameGeometry()
    region = {
        "left": max(0, geometry.x()),
        "top": max(0, geometry.y()),
        "width": max(120, geometry.width()),
        "height": max(120, geometry.height()),
    }
    target = SHOTS / f"shot-{tag}.png"
    with mss.mss() as sct:
        shot = sct.grab(region)
        mss.tools.to_png(shot.rgb, shot.size, output=str(target))
    force_topmost(hwnd, False)
    print(f"[probe] screenshot -> {target} ({shot.size[0]}x{shot.size[1]})")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("image", nargs="?", default="")
    parser.add_argument("--js", action="append", default=None)
    parser.add_argument("--wait", type=int, default=3500)
    parser.add_argument("--shot", default="")
    parser.add_argument("--shot-delay", type=int, default=900)
    parser.add_argument("--topmost", action="store_true")
    parser.add_argument("--print-window", action="store_true",
                        help="每步后打印 Qt 窗口状态与尺寸（验证最大化/最小化）")
    parser.add_argument("--drop", default="",
                        help="向 DropWebView 投递真实 QDropEvent（逗号分隔路径）")
    parser.add_argument("--drag-only", action="store_true",
                        help="只发 DragEnter 不发 Drop（验证拖放悬停高亮）")
    parser.add_argument("--after-js", default="",
                        help="悬停之后、截图之前执行的 JS（验证 :hover 状态）")
    parser.add_argument("--hover", default="",
                        help="截图前把真实鼠标移到该 CSS 选择器元素中心（验证 :hover）")
    parser.add_argument("--route", default="viewer", choices=["viewer", "settings"],
                        help="在哪个路由上跑 JS / 截图")
    parser.add_argument("--page", default="general",
                        help="--route settings 时先切到哪一页")
    parser.add_argument("--persist", action="store_true",
                        help="允许真正写 settings.json（默认 stub 掉，避免污染真实配置）")
    parser.add_argument("--load", action="store_true",
                        help="从磁盘读取 settings.json（验证重启后持久化）")
    args = parser.parse_args()

    logging_setup.install()
    paths.ensure_dirs()

    app = QApplication([])
    startup = Settings.load() if args.load else Settings.defaults()
    window = MainWindow(settings=startup, dev=False)
    # 探针默认不落盘：避免把测试中的窗口尺寸/最大化状态写进真实 settings.json
    if not args.persist:
        window.settings.save = lambda: None
    if args.topmost:
        window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    window.show_with_paths([args.image] if args.image else [])
    if args.route == "settings":
        window.show_settings(args.page)

    expressions = args.js if args.js else [DEFAULT_PROBE]
    host = window.settings_host if args.route == "settings" else window.viewer_host
    page = host.view.page()
    state = {"index": 0}

    if args.drop:
        # 模拟资源管理器拖放：构造带 file:// URL 的 QDropEvent，走 DropWebView.dropEvent
        from PySide6.QtCore import QMimeData, QPointF, QUrl
        from PySide6.QtGui import QDropEvent

        drop_paths = [p.strip() for p in args.drop.split(",") if p.strip()]
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(Path(p).resolve())) for p in drop_paths])

        def do_drop() -> None:
            target = window.viewer_host.view
            enter = QDropEvent(
                QPointF(target.width() / 2, target.height() / 2),
                Qt.DropAction.CopyAction,
                mime,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                QEvent.Type.DragEnter,
            )
            QApplication.sendEvent(target, enter)
            if args.drag_only:
                print("[probe] drag enter only (highlight)")
                return
            drop = QDropEvent(
                QPointF(target.width() / 2, target.height() / 2),
                Qt.DropAction.CopyAction,
                mime,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                QEvent.Type.Drop,
            )
            QApplication.sendEvent(target, drop)
            print(f"[probe] drop sent paths={len(drop_paths)} accepted={drop.isAccepted()}")

        QTimer.singleShot(max(1200, args.wait - 1800), do_drop)

    def step() -> None:
        index = state["index"]
        if index >= len(expressions):
            if args.shot:
                QTimer.singleShot(args.shot_delay, finish)
            else:
                app.quit()
            return
        state["index"] = index + 1

        def done(result) -> None:
            try:
                print(f"[probe {index}] {json.dumps(result, ensure_ascii=False)}")
            except (TypeError, ValueError):
                print(f"[probe {index}] {result}")
            if args.print_window:
                state = window.windowState()
                geom = window.geometry()
                print(
                    f"[window {index}] state={state.name} "
                    f"geom={geom.width()}x{geom.height()} "
                    f"maximized={bool(state & Qt.WindowState.WindowMaximized)} "
                    f"minimized={bool(state & Qt.WindowState.WindowMinimized)}"
                )
            QTimer.singleShot(700, step)

        page.runJavaScript(expressions[index], done)

    def finish() -> None:
        """先把闲置计时器顶一下（保证工具条可见），必要时悬停，再截图。"""

        def do_grab(_result=None) -> None:
            grab(window, args.shot)
            app.quit()

        def after_hover(_result=None) -> None:
            # 悬停后再确认一次控件可见，然后截图
            QTimer.singleShot(450, do_grab)

        def do_after_js() -> None:
            if not args.after_js:
                after_hover()
                return

            def report(result) -> None:
                print(f"[after-js] {result}")
                after_hover()

            page.runJavaScript(args.after_js, report)

        def do_hover() -> None:
            if not args.hover:
                do_after_js()
                return

            selector = json.dumps(args.hover)

            def got_point(result) -> None:
                try:
                    point = json.loads(result) if isinstance(result, str) else result
                    x = int(point["x"])
                    y = int(point["y"])
                except (TypeError, ValueError, KeyError):
                    print(f"[probe] hover target not found: {args.hover}")
                    do_after_js()
                    return
                if x < 0 or y < 0:
                    print(f"[probe] hover target not found: {args.hover}")
                    do_after_js()
                    return
                global_pos = host.view.mapToGlobal(QPoint(x, y))
                ctypes.windll.user32.SetCursorPos(global_pos.x(), global_pos.y())
                print(f"[probe] hover {args.hover} -> {global_pos.x()},{global_pos.y()}")
                QTimer.singleShot(500, do_after_js)

            page.runJavaScript(
                "(function(){var n=document.querySelector(" + selector + ");"
                "if(!n){return JSON.stringify({x:-1,y:-1});}"
                "var r=n.getBoundingClientRect();"
                "return JSON.stringify({x:Math.round(r.left+r.width/2),"
                "y:Math.round(r.top+r.height/2)});})()",
                got_point,
            )

        def start_hover(_result=None) -> None:
            # 先抢前台再移鼠标：本机还有别的置顶全屏窗口，不抢前台 hover 不生效
            hwnd = int(window.winId())
            force_topmost(hwnd, True)
            window.raise_()
            window.activateWindow()
            QApplication.processEvents()
            ctypes.windll.user32.BringWindowToTop(hwnd)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
            QTimer.singleShot(350, do_hover)

        page.runJavaScript(
            "(function(){var i=window.__letu&&window.__letu.getIdle();"
            "if(i){i.bump();}return 'bump';})()",
            lambda _r: QTimer.singleShot(420, start_hover),
        )

    QTimer.singleShot(args.wait, step)
    QTimer.singleShot(args.wait + 40000, app.quit)
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
