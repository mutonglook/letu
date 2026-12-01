"""乐图 LeTu —— 看图为主、截图与翻译为辅的 Windows 桌面工具。

启动流程：
    单实例检查 → QApplication → 应用皮肤 → 建主窗口（看图窗口）
    → 注册全局快捷键 → 事件循环

命令行（注册成默认看图程序后，系统就是用这个方式调用）：
    乐图.exe               打开看图窗口（有上次的图就接着看）
    乐图.exe 图片路径       直接打开这张图
    乐图.exe --tray        静默驻留托盘，不弹窗口
    乐图.exe --version     打印版本
    乐图.exe --selfcheck   无界面自检（辅助进程调用）
    乐图.exe --apply-update <plan.json>
                           无界面应用更新 / 回退（同一个 exe，不引入第二个二进制）
"""
from __future__ import annotations

import ctypes
import sys
import traceback
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFont
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))

from letu import autostart, theme  # noqa: E402
from letu.config import APP_ID, APP_NAME, APP_VERSION, data_dir, settings  # noqa: E402
from letu.hotkey import HotkeyManager  # noqa: E402
from letu.icons import app_icon  # noqa: E402
from letu.ui import MainWindow  # noqa: E402

IPC_NAME = f"{APP_ID}-ipc-v2"
_MUTEX = None
_FORWARD_SOCKETS: list[QLocalSocket] = []   # 转交期间保活，别让析构提前关掉管道


def _single_instance() -> bool:
    """命名互斥体：防止开两个实例抢全局快捷键。

    必须 use_last_error=True，否则 GetLastError 取到的是被覆盖后的旧值；
    64 位下 CreateMutexW 的返回值也要声明成 HANDLE 才不会被截断。
    """
    global _MUTEX
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        _MUTEX = k32.CreateMutexW(None, False, f"Global\\{APP_ID}_MUTEX")
        if not _MUTEX:
            return True
        return ctypes.get_last_error() != 183   # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def _enable_high_dpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _log_crash(exc_type, exc_value, tb):
    try:
        with open(data_dir() / "crash.log", "a", encoding="utf-8") as fh:
            fh.write(f"\n=== {APP_NAME} {APP_VERSION} ===\n")
            traceback.print_exception(exc_type, exc_value, tb, file=fh)
    except Exception:
        pass
    sys.__excepthook__(exc_type, exc_value, tb)


def _forward_to_running(args: list[str]) -> bool:
    """把"再双击一张图"转交给已经跑着的那个实例。

    注册成默认看图程序之后这条必须有：否则用户双击第二张图，
    只会得到一个"已经在运行了"的提示，图却打不开。
    """
    sock = QLocalSocket()
    sock.connectToServer(IPC_NAME)
    if not sock.waitForConnected(400):
        return False
    # 无参数时也要写点东西：QLocalSocket.write(b"") 不产生任何字节，
    # 主实例的 readyRead 不会触发，"再双击一次 exe 唤出主窗口"就没反应。
    payload = "\n".join(args) if args else "--activate"
    sock.write(payload.encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(600)
    # 立刻 disconnectFromServer() 会丢掉命名管道缓冲区里还没被读走的字节。
    # 保活 + 等对端回执（老版本不回执最多等 0.7 秒）再让进程退出。
    _FORWARD_SOCKETS.append(sock)
    sock.waitForReadyRead(700)
    return True


def _read_ipc(conn: QLocalSocket, win: MainWindow):
    data = bytes(conn.readAll()).decode("utf-8", "ignore").strip()
    try:
        conn.write(b"ok")       # 回执：让转发方确认数据已被读走
        conn.flush()
    except Exception:
        pass
    for line in data.splitlines():
        line = line.strip().strip('"')
        if not line:
            continue
        p = Path(line)
        if p.is_file():
            win.open_path(p)
            win.show_main()
            return
        if p.is_dir():
            try:
                first = next((f for f in sorted(p.iterdir()) if f.is_file()), None)
            except Exception:          # 无权限目录不能让主实例崩掉
                first = None
            if first is not None:
                win.open_path(first)
            win.show_main()
            return
    win.show_main()


def _headless_update() -> int:
    """辅助进程入口：必须在建 QApplication 之前跑完，绝不弹任何窗口。"""
    from pathlib import Path as _Path
    from letu.updater.apply import run_from_cli

    if "--selfcheck" in sys.argv:
        print(f"{APP_NAME} {APP_VERSION}")
        return 0
    if "--apply-update" in sys.argv:
        i = sys.argv.index("--apply-update")
        plan = _Path(sys.argv[i + 1]) if i + 1 < len(sys.argv) else _Path("")
        if not plan.is_file():
            print("用法：乐图.exe --apply-update <plan.json>", file=sys.stderr)
            return 2
        result = run_from_cli(plan)
        print(f"apply result: ok={result.ok} version={result.version} error={result.error}")
        return 0 if result.ok else 1
    return -1


def main() -> int:
    sys.excepthook = _log_crash
    _enable_high_dpi()

    if "--version" in sys.argv:
        print(f"{APP_NAME} {APP_VERSION}")
        return 0
    if "--apply-update" in sys.argv or "--selfcheck" in sys.argv:
        return _headless_update()

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName("LeTu")
    app.setWindowIcon(app_icon())
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setQuitOnLastWindowClosed(False)      # 关窗口进托盘，不退出
    # v3.0 玻璃外壳激活标记：直接构造窗口的自动化脚本不置位，保持实色基线。
    app.setProperty("letu_v3_shell", True)

    # 皮肤要在建窗口之前应用，避免先闪一下另一套配色
    from letu.ui_shell.theme_mode import ThemeModeResolver  # noqa: E402
    theme.apply(app, ThemeModeResolver.effective(settings.theme))

    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    silent = "--tray" in sys.argv

    if not _single_instance():
        # 有实例在跑就转交给它；转交失败（对端已经退出 / socket 没起来）时
        # 不能直接 return 0——那样用户双击图片会"什么都没发生"，自己接管更靠谱。
        if _forward_to_running(args):
            return 0

    win = MainWindow()

    # 主实例：监听后续实例转交过来的文件路径
    server = QLocalServer(win)
    try:
        QLocalServer.removeServer(IPC_NAME)
    except Exception:
        pass
    if not server.listen(IPC_NAME):
        # 名字被占说明其实还有实例活着；再转交一次，别静默变成第二个主实例
        # （双托盘 + 抢注全局快捷键 + 图片打不开）。
        if _forward_to_running(args):
            return 0

    def on_new_conn():
        conn = server.nextPendingConnection()
        if conn is None:
            return
        state = {"done": False}

        def _read():
            # 数据可能在 newConnection 之前就缓冲好了，readyRead 不会再发一次；
            # 只挂 readyRead 会漏掉这次转交（表现为"双击图片没反应"）。
            if state["done"] or not conn.bytesAvailable():
                return
            state["done"] = True
            _read_ipc(conn, win)

        conn.readyRead.connect(_read)
        conn.disconnected.connect(lambda c=conn: (_read(), c.deleteLater()))
        QTimer.singleShot(0, _read)

    server.newConnection.connect(on_new_conn)

    hotkeys = HotkeyManager(app)
    hotkeys.install(app)
    hotkeys.activated.connect(win.handle_action)
    win.hotkeys = hotkeys
    win.reload_hotkeys()

    # 程序可能被挪过目录，自启项里的路径顺手修正
    autostart.refresh_if_enabled()

    if args:
        p = Path(args[0])
        target = p
        if p.is_dir():
            try:
                target = next((f for f in sorted(p.iterdir()) if f.is_file()), p)
            except Exception:
                target = p
        if target.is_file():
            QTimer.singleShot(60, lambda t=target: win.open_path(t))
    if not silent:
        win.show()

    # v2.6：辅助进程结果在读后即删的 apply_result.json 里；更新检查 30s 后挂载
    win.show_apply_result()
    win.start_update_checks()

    def _cleanup():
        # R8：先让 MainWindow 把设置与更新器状态落盘，再关线程池。
        try:
            win._cleanup()
        except Exception:
            pass
        try:
            from letu.aio import shutdown_async
            shutdown_async()
        except Exception:
            pass
        hotkeys.unregister_all()
        try:
            from letu import translate as tr
            tr.stop_speaking()
        except Exception:
            pass
        server.close()

    app.aboutToQuit.connect(_cleanup)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
