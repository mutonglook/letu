"""路径解析：开发态与 PyInstaller frozen 态统一入口（arch §7.4）。"""

from __future__ import annotations

import os
import shutil
import sys
import uuid
from pathlib import Path

_APP_DIR_NAME = "Letu"


def app_root() -> Path:
    """资源根目录：开发态 = letu3/；frozen = sys._MEIPASS（onedir 下即 _internal）。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    # app/paths.py -> app -> letu3
    return Path(__file__).resolve().parent.parent


def resource_path(rel: str) -> Path:
    """把相对资源路径解析成绝对路径。"""
    rel_path = Path(rel)
    if rel_path.is_absolute():
        return rel_path
    return app_root() / rel_path


def ui_root() -> Path:
    return resource_path("ui")


def ui_file(rel: str) -> Path:
    """ui 目录下的页面文件，如 ui_file("viewer/viewer.html")。"""
    return ui_root() / rel


def ui_url(rel: str) -> str:
    """返回 file:// 绝对 URL 字符串（调用方再用 QUrl 包装）。"""
    return ui_file(rel).resolve().as_uri()


def user_data_dir() -> Path:
    base = os.environ.get("APPDATA")
    if not base:
        base = str(Path.home() / "AppData" / "Roaming")
    return Path(base) / _APP_DIR_NAME


def settings_file() -> Path:
    return user_data_dir() / "settings.json"


def log_dir() -> Path:
    return user_data_dir() / "logs"


def log_file() -> Path:
    return log_dir() / "letu.log"


def crash_log_file() -> Path:
    return log_dir() / "crash.log"


def cache_dir() -> Path:
    return user_data_dir() / "Cache"


def thumb_dir() -> Path:
    return cache_dir() / "thumbs"


def temp_dir() -> Path:
    return user_data_dir() / "tmp"


def webengine_dir() -> Path:
    return user_data_dir() / "webengine"


def shot_dir() -> Path:
    pictures = Path(
        os.environ.get("USERPROFILE") or str(Path.home())
    ) / "Pictures" / "Screenshots"
    return pictures


def ensure_dirs() -> None:
    """首次启动建立全部用户目录；顺手清空临时目录（arch §7.4）。"""
    for directory in (
        user_data_dir(),
        log_dir(),
        cache_dir(),
        thumb_dir(),
        temp_dir(),
        webengine_dir(),
    ):
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            # 目录不可写时不让启动失败；上层会退化成只读模式
            pass
    try:
        shot_dir().mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    purge_temp()


def purge_temp() -> None:
    """清空 tmp 目录（启动时调用，避免残留截图/预览）。"""
    directory = temp_dir()
    if not directory.exists():
        return
    for child in directory.iterdir():
        try:
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink()
        except OSError:
            pass


def new_temp_file(prefix: str, suffix: str) -> Path:
    """在 tmp 目录里生成一个唯一文件名（不创建文件）。"""
    return temp_dir() / f"{prefix}_{uuid.uuid4().hex[:12]}{suffix}"


def human_bytes(num: int | float | None) -> str:
    """人类可读体积，用于日志与信息面板。"""
    if not num or num <= 0:
        return "0 B"
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(num)
    index = 0
    while value >= 1024.0 and index < len(units) - 1:
        value /= 1024.0
        index += 1
    if index == 0:
        return f"{int(value)} {units[index]}"
    return f"{value:.1f} {units[index]}"
