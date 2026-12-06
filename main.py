"""乐图 3.0 极薄入口。启动顺序严格按 docs/architecture.md §9.3。

关键：环境变量必须在 import QtWebEngine / 创建 QApplication **之前**设置。
本机是虚拟机、Chromium 无 GPU，--no-sandbox 不加会 loadFinished=False（白屏）。
"""

from __future__ import annotations

import os
import sys


def configure_environment() -> None:
    """在导入 Qt 之前设置 Chromium / DPI 环境变量。"""
    if not os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS"):
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(
            (
                "--no-sandbox",
                "--disable-gpu",
                "--disable-gpu-compositing",
                "--disable-software-rasterizer",
            )
        )
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    os.environ.setdefault("QT_SCALE_FACTOR_ROUNDING_POLICY", "PassThrough")
    os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "0")


configure_environment()

from PySide6.QtCore import QCoreApplication, QTimer, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
import PySide6.QtWebEngineWidgets  # noqa: E402,F401  # 必须在 QApplication 之前导入

from app import config, logging_setup, paths  # noqa: E402

log = logging_setup.get_logger("main")


def _parse_args(argv: list[str]) -> tuple[list[str], bool]:
    """返回 (待打开路径列表, 是否开发态)。

    `--` 之后的 token 一律当作路径，避免以 '-' 开头的合法文件名被误吞（v3.1.1）。
    """
    open_paths: list[str] = []
    dev = False
    literal = False
    for arg in argv[1:]:
        if literal:
            open_paths.append(arg)
            continue
        if arg == "--":
            literal = True
            continue
        if arg in ("--dev", "--debug"):
            dev = True
            continue
        if arg.startswith("-"):
            # 未知 '-' token：若磁盘上确有其文件则视为路径（合法文件名可以 '-'
            # 开头），否则才当未知开关忽略（v3.1.1）。
            if os.path.exists(arg):
                open_paths.append(arg)
            continue
        open_paths.append(arg)
    return open_paths, dev


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv if argv is None else argv)

    # 1) DPI 策略必须在 QApplication 之前（arch §7.5）
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    # 2) WebEngine 需要共享 OpenGL 上下文
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

    # 3) 日志（含 excepthook + faulthandler）
    logging_setup.install()
    log.info("乐图 %s (build %s) starting", config.VERSION, config.BUILD)

    # 4) 应用对象
    app = QApplication(args)
    app.setApplicationName(config.APP_NAME)
    app.setApplicationDisplayName(config.APP_NAME)
    app.setApplicationVersion(config.VERSION)
    app.setOrganizationName(config.ORG_NAME)
    app.setQuitOnLastWindowClosed(True)

    # 5) 用户目录
    paths.ensure_dirs()

    open_paths, dev = _parse_args(args)

    # 6) 单实例：第二实例把 argv 转给首实例后退出
    from app.shell.single_instance import SingleInstance

    guard = SingleInstance()
    if not guard.try_lock():
        log.info("another instance is running, forwarding %s", open_paths)
        guard.send_to_primary(open_paths)
        return 0

    # 7) 设置 + 窗口状态
    from app.models import Settings

    settings = Settings.load()

    from app.shell.main_window import MainWindow

    window = MainWindow(settings=settings, dev=dev)
    window.show_with_paths(open_paths)

    guard.messageReceived.connect(window.open_paths_from_instance)

    # 8) 事件循环
    exit_code = app.exec()
    log.info("乐图 exited with code %s", exit_code)
    return int(exit_code)


if __name__ == "__main__":
    sys.exit(main())
