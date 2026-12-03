"""缩略图批处理 + LRU 缓存 + dataUrl（arch §2.4 / R6）。

缩略图很小（≤8KB），走 base64 dataUrl；整屏大图绝不走 base64。
"""

from __future__ import annotations

import base64
import hashlib
import io
from collections import OrderedDict
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from app import config, logging_setup, paths

log = logging_setup.get_logger("thumb")


def _cache_key(path: str, size: int, mtime: float) -> str:
    raw = f"{path}|{size}|{int(mtime)}".encode("utf-8", errors="ignore")
    return hashlib.sha1(raw).hexdigest()


def _thumb_file(key: str) -> Path:
    return paths.thumb_dir() / f"{key}.jpg"


def make_thumb(path: str, size: int) -> dict[str, Any]:
    """生成（或读缓存）单张缩略图的 dataUrl。失败返回 failed=True。"""
    source = Path(path)
    name = source.name
    try:
        mtime = source.stat().st_mtime
    except OSError:
        return {"path": path, "dataUrl": "", "width": 0, "height": 0, "failed": True}

    key = _cache_key(path, size, mtime)
    disk = _thumb_file(key)
    if disk.exists():
        try:
            data = disk.read_bytes()
            return {
                "path": path,
                "dataUrl": "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii"),
                "width": size,
                "height": size,
                "failed": False,
            }
        except OSError:
            pass

    try:
        with Image.open(source) as handle:
            handle.draft("RGB", (size * 2, size * 2))
            frame = ImageOps.exif_transpose(handle)
            frame = frame.convert("RGB")
            frame.thumbnail((size, size), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            frame.save(buffer, "JPEG", quality=78, subsampling=2, optimize=True)
            data = buffer.getvalue()
    except Exception:  # noqa: BLE001 - 单张失败不影响整批
        log.debug("thumb failed: %s", name)
        return {"path": path, "dataUrl": "", "width": 0, "height": 0, "failed": True}

    try:
        disk.parent.mkdir(parents=True, exist_ok=True)
        disk.write_bytes(data)
    except OSError:
        pass

    return {
        "path": path,
        "dataUrl": "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii"),
        "width": frame.width,
        "height": frame.height,
        "failed": False,
    }


class _ThumbSignals(QObject):
    chunk = Signal(dict)


class _ThumbTask(QRunnable):
    """按批出结果，边算边推，避免图库白屏等待。"""

    def __init__(self, paths_list: list[str], size: int, offset: int, limit: int) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.paths_list = paths_list
        self.size = size
        self.offset = offset
        self.limit = limit
        self.signals = _ThumbSignals()

    def run(self) -> None:  # noqa: D401
        batch: list[dict[str, Any]] = []
        total = len(self.paths_list)
        if total == 0:
            self.signals.chunk.emit({"thumbs": [], "offset": self.offset, "done": True})
            return
        for index, path in enumerate(self.paths_list):
            batch.append(make_thumb(path, self.size))
            if len(batch) >= 10 or index == total - 1:
                self.signals.chunk.emit(
                    {
                        "thumbs": batch,
                        "offset": self.offset + index + 1 - len(batch),
                        "done": index == total - 1,
                    }
                )
                batch = []


class ThumbnailService(QObject):
    """缩略图服务：内存 LRU(500) + 磁盘缓存 + 分批信号。"""

    chunkReady = Signal(dict)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._memory: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._tasks: list[_ThumbTask] = []

    def request(self, paths_list: list[str], size: int = config.THUMB_DEFAULT_SIZE,
                offset: int = 0, limit: int = config.THUMB_BATCH) -> int:
        """异步批量生成缩略图；结果通过 chunkReady 分批发回。返回本批数量。"""
        window = list(paths_list)[offset: offset + max(1, limit)]
        if not window:
            self.chunkReady.emit({"thumbs": [], "offset": offset, "done": True})
            return 0

        pending: list[str] = []
        cached: list[dict[str, Any]] = []
        for path in window:
            entry = self._memory.get(path)
            if entry is not None and entry.get("size") == size:
                self._memory.move_to_end(path)
                cached.append(entry["thumb"])
            else:
                pending.append(path)

        if cached:
            self.chunkReady.emit({"thumbs": cached, "offset": offset, "done": not pending})

        if pending:
            task = _ThumbTask(pending, size, offset + len(cached), len(pending))
            task.signals.chunk.connect(lambda payload, s=size: self._on_chunk(payload, s))
            self._tasks.append(task)
            self._pool.start(task)
        return len(window)

    def _on_chunk(self, payload: dict[str, Any], size: int) -> None:
        thumbs = payload.get("thumbs") or []
        for thumb in thumbs:
            path = thumb.get("path")
            if path and not thumb.get("failed"):
                self._memory[path] = {"size": size, "thumb": thumb}
                self._memory.move_to_end(path)
        while len(self._memory) > config.THUMB_CACHE_SIZE:
            self._memory.popitem(last=False)
        self.chunkReady.emit(payload)

    def shutdown(self) -> None:
        self._pool.waitForDone(1200)
