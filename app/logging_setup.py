"""日志：RotatingFileHandler + excepthook + faulthandler（arch §7.3）。"""

from __future__ import annotations

import faulthandler
import functools
import logging
import logging.handlers
import sys
import time
import traceback
from typing import Any, Callable

from app import paths

_LOGGER_NAME = "letu"
_FAULT_FILE = None  # 必须保持文件对象存活，否则 faulthandler 写不进去

_FORMAT = "%(asctime)s %(levelname)-5s %(name)s %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"


def get_logger(name: str | None = None) -> logging.Logger:
    if not name:
        return logging.getLogger(_LOGGER_NAME)
    return logging.getLogger(f"{_LOGGER_NAME}.{name}")


def install(level: int = logging.INFO) -> logging.Logger:
    """安装全局日志。重复调用是安全的。"""
    global _FAULT_FILE

    try:
        paths.log_dir().mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False

    if not any(isinstance(h, logging.handlers.RotatingFileHandler) for h in logger.handlers):
        try:
            file_handler = logging.handlers.RotatingFileHandler(
                str(paths.log_file()),
                maxBytes=1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setFormatter(logging.Formatter(_FORMAT, _DATEFMT))
            file_handler.setLevel(level)
            logger.addHandler(file_handler)
        except OSError:
            pass

    if not any(isinstance(h, logging.StreamHandler) and not isinstance(
            h, logging.handlers.RotatingFileHandler) for h in logger.handlers):
        stream = logging.StreamHandler(stream=sys.stderr)
        stream.setFormatter(logging.Formatter(_FORMAT, _DATEFMT))
        stream.setLevel(level)
        logger.addHandler(stream)

    # faulthandler：段错误级崩溃写入 crash.log（arch §7.3）
    if _FAULT_FILE is None:
        try:
            _FAULT_FILE = open(paths.crash_log_file(), "a", encoding="utf-8")
            faulthandler.enable(file=_FAULT_FILE, all_threads=True)
        except OSError:
            _FAULT_FILE = None

    install_excepthook()
    return logger


def install_excepthook() -> None:
    """未捕获异常写日志后，打印到 stderr，但不弹窗、不退出。"""
    logger = get_logger("crash")

    def _hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        logger.error("uncaught exception: %s", text)
        # docstring 承诺打印 stderr；logger 的 StreamHandler 可能被改，这里显式兜底。
        try:
            sys.stderr.write(text)
            sys.stderr.flush()
        except (OSError, ValueError):
            pass

    sys.excepthook = _hook


def log_call(label: str | None = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """记录方法名 + 耗时 + payload 字节数（arch §2.1 logging_setup 职责）。"""

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        name = label or fn.__name__
        logger = get_logger("call")

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            payload = args[1] if len(args) > 1 else kwargs.get("payload")
            size = len(payload) if isinstance(payload, str) else 0
            ok = True
            try:
                return fn(*args, **kwargs)
            except BaseException:
                ok = False
                raise
            finally:
                elapsed = (time.perf_counter() - started) * 1000.0
                logger.info("%s bytes=%d ms=%.1f ok=%s", name, size, elapsed, ok)

        return wrapper

    return decorator
