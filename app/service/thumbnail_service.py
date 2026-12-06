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


def _cache_key(path: str, size: int, mtime_ns: int) -> str:
    # 用纳秒时间戳而非 int(秒)：同一秒内改写图片内容时秒级 key 不变，
    # 会命中旧缩略图。mtime_ns 保证内容变更后 key 一定变化（v3.1.1）。
    raw = f"{path}|{size}|{int(mtime_ns)}".encode("utf-8", errors="ignore")
    return hashlib.sha1(raw).hexdigest()


def _thumb_file(key: str) -> Path:
    return paths.thumb_dir() / f"{key}.jpg"


def _path_mtime_ns(path: str) -> int:
    """读取源文件纳秒时间戳；不可读时返回 0（让缓存永远 miss，安全降级）。"""
    try:
        return Path(path).stat().st_mtime_ns
    except OSError:
        return 0


def make_thumb(path: str, size: int) -> dict[str, Any]:
    """生成（或读缓存）单张缩略图的 dataUrl。失败返回 failed=True。"""
    source = Path(path)
    name = source.name
    try:
        mtime_ns = source.stat().st_mtime_ns
    except OSError:
        return {"path": path, "dataUrl": "", "width": 0, "height": 0, "failed": True}

    key = _cache_key(path, size, mtime_ns)
    disk = _thumb_file(key)
    if disk.exists():
        try:
            data = disk.read_bytes()
            # 命中磁盘缓存时读真实尺寸（只读文件头，开销很小），
            # 不再硬编码 size 导致竖图首次/命中尺寸跳变（P2-01）
            try:
                with Image.open(disk) as cached_image:
                    width, height = cached_image.size
            except Exception:  # noqa: BLE001 - 缓存损坏时退到 size
                width, height = size, size
            return {
                "path": path,
                "dataUrl": "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii"),
                "width": int(width),
                "height": int(height),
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

    def __init__(
        self,
        paths_list: list[str],
        size: int,
        offset: int,
        limit: int,
        indices: list[int] | None = None,
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.paths_list = paths_list
        self.size = size
        self.offset = offset
        self.limit = limit
        # 每个 pending 路径在原始窗口中的绝对索引；缺省时退回 offset+序号
        self.indices: list[int] = list(indices) if indices else []
        self.signals = _ThumbSignals()

    def run(self) -> None:  # noqa: D401
        batch: list[dict[str, Any]] = []
        batch_indices: list[int] = []
        total = len(self.paths_list)
        if total == 0:
            self.signals.chunk.emit(
                {"thumbs": [], "offset": self.offset, "indices": [], "done": True}
            )
            return
        for index, path in enumerate(self.paths_list):
            batch.append(make_thumb(path, self.size))
            absolute = self.indices[index] if index < len(self.indices) else self.offset + index
            batch_indices.append(absolute)
            if len(batch) >= 10 or index == total - 1:
                self.signals.chunk.emit(
                    {
                        "thumbs": batch,
                        # offset 保留向后兼容：本 chunk 首个 thumb 的绝对索引
                        "offset": batch_indices[0],
                        # 前端按绝对索引回填，解决命中/未命中混排错位（P1-7）
                        "indices": list(batch_indices),
                        "done": index == total - 1,
                    }
                )
                batch = []
                batch_indices = []


class ThumbnailService(QObject):
    """缩略图服务：内存 LRU(500) + 磁盘缓存 + 分批信号。"""

    chunkReady = Signal(dict)
    # 与 ImageService.busyChanged 同载荷：{"busy": bool, "reason": "thumb"}
    busyChanged = Signal(dict)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._memory: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._tasks: list[_ThumbTask] = []
        self._busy_counts: dict[str, int] = {}
        self._busy_active = False

    def set_busy(self, busy: bool, reason: str = "thumb") -> None:
        """供 bridge 在缩略图请求前后成对调用，载荷可原样转发。"""
        reason = str(reason or "thumb")
        count = max(0, self._busy_counts.get(reason, 0) + (1 if busy else -1))
        self._busy_counts[reason] = count
        active = any(value > 0 for value in self._busy_counts.values())
        if active != self._busy_active:
            self._busy_active = active
            self.busyChanged.emit({"busy": bool(active), "reason": reason})

    def request(self, paths_list: list[str], size: int = config.THUMB_DEFAULT_SIZE,
                offset: int = 0, limit: int = config.THUMB_BATCH) -> int:
        """异步批量生成缩略图；结果通过 chunkReady 分批发回。返回本批数量。"""
        window = list(paths_list)[offset: offset + max(1, limit)]
        if not window:
            self.chunkReady.emit(
                {"thumbs": [], "offset": offset, "indices": [], "done": True}
            )
            return 0

        # 按原始 index 顺序分别收集命中/未命中，绝不以「命中都在前部」为假设
        cached: list[tuple[int, dict[str, Any]]] = []
        pending: list[str] = []
        pending_indices: list[int] = []
        for position, path in enumerate(window):
            absolute = offset + position
            entry = self._memory.get(path)
            # 校验 mtime_ns：图片被同路径替换后必须重新生成，不能返回旧图（v3.1.1）。
            if entry is not None and entry.get("size") == size and entry.get("mtime_ns") == _path_mtime_ns(path):
                self._memory.move_to_end(path)
                cached.append((absolute, entry["thumb"]))
            else:
                pending.append(path)
                pending_indices.append(absolute)

        cached.sort(key=lambda item: item[0])
        if cached:
            self.chunkReady.emit(
                {
                    "thumbs": [thumb for _, thumb in cached],
                    "offset": cached[0][0],
                    "indices": [index for index, _ in cached],
                    "done": not pending,
                }
            )

        if pending:
            task = _ThumbTask(pending, size, offset, len(pending), pending_indices)
            task.signals.chunk.connect(
                lambda payload, s=size, t=task: self._on_chunk(payload, s, t)
            )
            self._tasks.append(task)
            self._pool.start(task)
        return len(window)

    def _on_chunk(
        self, payload: dict[str, Any], size: int, task: _ThumbTask | None = None
    ) -> None:
        thumbs = payload.get("thumbs") or []
        for thumb in thumbs:
            path = thumb.get("path")
            if path and not thumb.get("failed"):
                self._memory[path] = {
                    "size": size,
                    "thumb": thumb,
                    "mtime_ns": _path_mtime_ns(path),
                }
                self._memory.move_to_end(path)
        while len(self._memory) > config.THUMB_CACHE_SIZE:
            self._memory.popitem(last=False)
        # 完成的任务立即从列表移除，避免长会话内存持续增长（P1-9）
        if task is not None and payload.get("done"):
            try:
                self._tasks.remove(task)
            except ValueError:
                pass
        self.chunkReady.emit(payload)

    def shutdown(self) -> None:
        self._pool.waitForDone(1200)
        self._tasks.clear()
