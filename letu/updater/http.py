"""乐图 LeTu — HTTP 检查 / 下载（urllib.request，零新增依赖）。

- 只接受 http/https，证书默认校验（ssl 默认行为）。
- 下载走流式 read(chunk)，进度回调在后台线程触发；取消用 threading.Event，
  下一 chunk 立即停读并清理临时文件。
- 失败时临时文件一律删除，绝不留下"看起来下完了"的半成品。
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import CancelledError, NetworkError

_CHUNK = 256 * 1024
_MAX_MANIFEST = 4 * 1024 * 1024


def _validate_url(url: str) -> str:
    if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
        raise NetworkError(f"更新源地址非法：{url!r}")
    return url


def fetch(url: str, timeout: int = 8) -> bytes:
    """拉取 manifest；超时 / HTTP 错误 / 内容过大都抛 NetworkError。"""
    try:
        with urlopen(Request(_validate_url(url), headers={"User-Agent": "LeTu/2.6"}),
                     timeout=timeout) as resp:
            data = resp.read(_MAX_MANIFEST + 1)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        raise NetworkError(f"检查更新失败：{exc}") from exc
    if len(data) > _MAX_MANIFEST:
        raise NetworkError("manifest 超过 4MB，拒绝处理")
    return data


def download(url: str, dest: Path, on_progress: Callable[[int, int, str], None] | None = None,
             cancel: threading.Event | None = None, timeout: int = 8) -> Path:
    """流式下载到 dest（先写 .part，完成后原子改名）。取消时抛 CancelledError。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    total = 0
    try:
        with urlopen(Request(_validate_url(url), headers={"User-Agent": "LeTu/2.6"}),
                     timeout=timeout) as resp:
            raw_total = resp.headers.get("Content-Length")
            try:
                size = int(raw_total) if raw_total else 0
            except (TypeError, ValueError):
                size = 0
            with part.open("wb") as fh:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise CancelledError("已取消下载")
                    chunk = resp.read(_CHUNK)
                    if not chunk:
                        break
                    fh.write(chunk)
                    total += len(chunk)
                    if on_progress is not None:
                        on_progress(total, size, "下载更新包")
        if cancel is not None and cancel.is_set():
            raise CancelledError("已取消下载")
        os.replace(part, dest)
        return dest
    except CancelledError:
        part.unlink(missing_ok=True)
        raise
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        part.unlink(missing_ok=True)
        raise NetworkError(f"下载更新包失败：{exc}") from exc


__all__ = ["fetch", "download"]
