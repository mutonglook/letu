"""ViewerBridge：看图全部方法/信号（arch §3.2）。

Python 是唯一数据源（列表、索引、旋转状态）；JS 只负责视图状态（缩放、平移、浮层）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QGuiApplication

from app import config, logging_setup, paths
from app.bridge.decorator import as_float, as_int, bridge_method
from app.models import BridgeError, FolderInfo, ImageItem, Settings
from app.service import folder_service
from app.service.image_service import ImageService, pil_to_qimage
from app.service.thumbnail_service import ThumbnailService

log = logging_setup.get_logger("bridge.viewer")


class _PrefetchSignals(QObject):
    pass


class _PrefetchTask(QRunnable):
    """预热相邻图片：只填 ImageService 的 3 张热图缓存，不干扰当前 token。"""

    def __init__(self, service: ImageService, path: str, edge: int) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self._service = service
        self._path = path
        self._edge = edge

    def run(self) -> None:  # noqa: D401
        try:
            self._service.load_upright(self._path, self._edge)
        except Exception:  # noqa: BLE001 - 预热失败无所谓
            pass


class ViewerBridge(QObject):
    itemsChanged = Signal(str)
    imageChanged = Signal(str)
    imageDataReady = Signal(str)
    imageDataFailed = Signal(str)
    rotationChanged = Signal(str)
    infoReady = Signal(str)
    thumbsChunk = Signal(str)
    folderChanged = Signal(str)
    busyChanged = Signal(str)

    def __init__(
        self,
        window,
        settings: Settings,
        image_service: ImageService,
        thumb_service: ThumbnailService,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._window = window
        self._settings = settings
        self._images = image_service
        self._thumbs = thumb_service
        self._items: list[ImageItem] = []
        self._folder: FolderInfo = FolderInfo.empty(str(settings.get("sort", "name")))
        self._index = 0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)

        self._images.decoded.connect(self._on_decoded)
        self._images.failed.connect(self._on_decode_failed)
        self._images.busyChanged.connect(self._on_busy)
        self._thumbs.busyChanged.connect(self._on_busy)
        self._thumbs.chunkReady.connect(lambda payload: self._emit(self.thumbsChunk, payload))

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _emit(signal, payload: dict[str, Any]) -> None:
        signal.emit(json.dumps(payload, ensure_ascii=False))

    def _current(self) -> ImageItem | None:
        if 0 <= self._index < len(self._items):
            return self._items[self._index]
        return None

    def _require_current(self) -> ImageItem:
        item = self._current()
        if item is None:
            raise BridgeError("EPARAM", "当前没有图片")
        return item

    def _rotation_payload(self, path: str | None = None) -> dict[str, Any]:
        target = path or (self._current().path if self._current() else "")
        state = self._images.rotation_state(target)
        return {"rotation": state.rotation, "flipped": state.flipped}

    def _image_payload(self) -> dict[str, Any]:
        item = self._current()
        payload = {
            "image": item.to_wire() if item else None,
            "index": int(self._index),
            "total": len(self._items),
        }
        return payload

    def _emit_items(self) -> None:
        self._emit(
            self.itemsChanged,
            {
                "items": [item.to_wire() for item in self._items],
                "index": int(self._index),
                "folder": self._folder.to_wire(),
            },
        )
        self._emit(self.folderChanged, {"folder": self._folder.to_wire()})

    def _emit_current(self) -> None:
        item = self._current()
        payload = self._image_payload()
        payload.update(self._rotation_payload(item.path if item else ""))
        self._emit(self.imageChanged, payload)

    def _on_busy(self, payload: Any) -> None:
        """转发 service 的 busy 与 reason；旧信号只发 bool 时 reason 兜底 decode。"""
        if isinstance(payload, dict):
            busy = bool(payload.get("busy"))
            reason = str(payload.get("reason") or "decode")
        else:
            busy = bool(payload)
            reason = "decode"
        self._emit(self.busyChanged, {"busy": busy, "reason": reason})

    # ------------------------------------------------------------ lifecycle
    @bridge_method()
    def init(self, payload: dict[str, Any]) -> dict[str, Any]:
        """`py.app.ready` 之后第一件事；restoreSession 决定是否恢复上次文件。"""
        restore = bool(payload.get("restoreSession", True)) and bool(
            self._settings.get("restoreLastSession", True)
        )
        pending = []
        if getattr(self._window, "has_pending_paths", lambda: False)():
            # 命令行 / 拖放已经带了要打开的文件，不再恢复上次会话，
            # 由前端拿到 pendingPaths 后自己 openPaths（避免信号早于订阅丢失）
            restore = False
            pending = self._window.take_pending_paths()
        if not restore:
            return {
                "items": [],
                "image": None,
                "folder": None,
                "index": 0,
                "total": 0,
                "rotation": 0,
                "flipped": False,
                "pendingPaths": pending,
                "viewState": self._settings.window_state.view_state.to_wire(),
            }

        state = self._settings.window_state
        last_file = state.last_file
        if not last_file or not os.path.exists(last_file):
            # 所有分支统一返回同一组字段（pendingPaths 恒存在，调用方无需特判）
            return {
                "items": [],
                "image": None,
                "folder": None,
                "index": 0,
                "total": 0,
                "rotation": 0,
                "flipped": False,
                "pendingPaths": [],
                "viewState": state.view_state.to_wire(),
            }

        try:
            items, folder, index = folder_service.expand_paths(
                [last_file], str(self._settings.get("sort", "name"))
            )
        except BridgeError:
            return {
                "items": [],
                "image": None,
                "folder": None,
                "index": 0,
                "total": 0,
                "rotation": 0,
                "flipped": False,
                "pendingPaths": [],
                "viewState": state.view_state.to_wire(),
            }

        self._items = items
        self._folder = folder
        if 0 <= state.last_index < len(items):
            index = int(state.last_index)
        self._index = max(0, min(index, len(items) - 1))
        self._emit_items()
        item = self._current()
        rotation = self._rotation_payload(item.path if item else "")
        return {
            "items": [entry.to_wire() for entry in self._items],
            "image": item.to_wire() if item else None,
            "folder": self._folder.to_wire(),
            "index": int(self._index),
            "total": len(self._items),
            "rotation": rotation["rotation"],
            "flipped": rotation["flipped"],
            "pendingPaths": pending,
            "viewState": state.view_state.to_wire(),
        }

    @bridge_method()
    def openPaths(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_paths = payload.get("paths") or []
        mode = str(payload.get("mode") or "replace")
        if not isinstance(raw_paths, list) or not raw_paths:
            raise BridgeError("EPARAM", "没有可打开的文件")
        paths_list = [str(p) for p in raw_paths if isinstance(p, str) and p.strip()]
        if not paths_list:
            raise BridgeError("EPARAM", "没有可打开的文件")

        sort = str(self._settings.get("sort", "name"))
        items, folder, index = folder_service.expand_paths(paths_list, sort)

        if mode == "append" and self._items:
            existing = {item.path for item in self._items}
            merged = list(self._items)
            appended_index = len(merged)
            for item in items:
                if item.path not in existing:
                    merged.append(item)
            self._items = folder_service.sort_items(merged, sort)
            self._folder = FolderInfo(
                path=self._folder.path,
                name=self._folder.name,
                total=len(self._items),
                total_bytes=sum(i.size_bytes for i in self._items),
                sort=sort,
                recursive=False,
            )
            target_path = items[0].path if items else None
            self._index = next(
                (pos for pos, item in enumerate(self._items) if item.path == target_path),
                appended_index if appended_index < len(self._items) else 0,
            )
            index = self._index
        else:
            self._items = items
            self._folder = folder
            self._index = max(0, min(index, len(items) - 1))

        self._images.invalidate()
        self._remember()
        self._emit_items()
        self._emit_current()
        return {
            "items": [item.to_wire() for item in self._items],
            "index": int(self._index),
            "folder": self._folder.to_wire(),
        }

    @bridge_method()
    def scanFolder(self, payload: dict[str, Any]) -> dict[str, Any]:
        folder = str(payload.get("folder") or "")
        if not folder:
            raise BridgeError("EPARAM", "缺少文件夹路径")
        recursive = bool(payload.get("recursive", False))
        sort = str(payload.get("sort") or self._settings.get("sort", "name"))
        filters = payload.get("filter") or {}
        exts = filters.get("exts") if isinstance(filters, dict) else None

        self._emit(self.busyChanged, {"busy": True, "reason": "scan"})
        try:
            items = folder_service.scan(folder, recursive, exts, sort)
            self._items = items
            self._folder = FolderInfo.from_folder(folder, items, sort, recursive)
            self._index = 0
            self._images.invalidate()
            self._remember()
            self._emit_items()
            self._emit_current()
        finally:
            self._emit(self.busyChanged, {"busy": False, "reason": "scan"})
        return {"items": [item.to_wire() for item in items], "folder": self._folder.to_wire()}

    @bridge_method()
    def goTo(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self._items:
            raise BridgeError("EPARAM", "列表为空")
        index = as_int(payload, "index")
        index = max(0, min(index, len(self._items) - 1))
        if index == self._index:
            # 仍回报一次，保证前端状态一致
            item = self._current()
            payload_out = self._image_payload()
            payload_out.update(self._rotation_payload(item.path if item else ""))
            return payload_out
        self._index = index
        self._images.invalidate()
        self._remember()
        self._emit_current()
        item = self._current()
        result = self._image_payload()
        result.update(self._rotation_payload(item.path if item else ""))
        return result

    # -------------------------------------------------------------- decoding
    @bridge_method()
    def getImageData(self, payload: dict[str, Any]) -> dict[str, Any]:
        path = str(payload.get("path") or "")
        if not path:
            path = (self._current().path if self._current() else "")
        if not path:
            raise BridgeError("EPARAM", "缺少图片路径")
        kind = str(payload.get("kind") or "preview")
        if kind == "full":
            # 原始像素：不钳到 4096 边，max_edge=None 透传给解码/缓存层
            max_edge = None
        else:
            raw_edge = as_int(payload, "maxEdge", config.MAX_DECODE_EDGE)
            max_edge = max(256, min(raw_edge, config.MAX_DECODE_EDGE))
        token = self._images.request(path, max_edge)
        # 真实像素数据通过 imageDataReady 信号异步回传；这里补齐 §3.2 契约字段。
        return {
            "token": token,
            "path": path,
            "kind": kind,
            "url": None,
            "naturalWidth": 0,
            "naturalHeight": 0,
            "displayWidth": 0,
            "displayHeight": 0,
            "orientation": 1,
            "downscaled": False,
            "decodeMs": 0,
            "pending": True,
        }

    def _on_decoded(self, payload: dict[str, Any]) -> None:
        self._emit(self.imageDataReady, payload)

    def _on_decode_failed(self, payload: dict[str, Any]) -> None:
        self._emit(self.imageDataFailed, payload)

    @bridge_method()
    def getOriginalSize(self, payload: dict[str, Any]) -> dict[str, Any]:
        from app.service import image_service as images

        path = str(payload.get("path") or (self._current().path if self._current() else ""))
        if not path:
            raise BridgeError("EPARAM", "缺少图片路径")
        return images.read_original_size(path)

    @bridge_method()
    def getInfo(self, payload: dict[str, Any]) -> dict[str, Any]:
        from app.service import image_service as images

        path = str(payload.get("path") or (self._current().path if self._current() else ""))
        if not path:
            raise BridgeError("EPARAM", "缺少图片路径")
        info = images.read_info(path)
        self._emit(self.infoReady, {"info": info.to_wire()})
        return {"info": info.to_wire()}

    @bridge_method()
    def getThumbnails(self, payload: dict[str, Any]) -> dict[str, Any]:
        size = as_int(payload, "size", config.THUMB_DEFAULT_SIZE)
        offset = as_int(payload, "offset", 0)
        limit = as_int(payload, "limit", config.THUMB_BATCH)
        raw = payload.get("paths")
        if isinstance(raw, list) and raw:
            paths_list = [str(p) for p in raw if isinstance(p, str)]
        else:
            paths_list = [item.path for item in self._items]

        started = self._thumbs.request(paths_list, size, offset, limit)
        # 真实缩略图数据由 thumbsChunk 信号分批承载；thumbs 先给空占位。
        return {
            "thumbs": [],
            "count": int(started),
            "offset": offset,
            "pending": True,
        }

    # ------------------------------------------------------------- transform
    @bridge_method()
    def rotate(self, payload: dict[str, Any]) -> dict[str, Any]:
        item = self._require_current()
        state = self._images.rotate(item.path, str(payload.get("dir") or "cw"))
        result = {"rotation": state.rotation, "flipped": state.flipped}
        self._emit(self.rotationChanged, result)
        return result

    @bridge_method()
    def flip(self, payload: dict[str, Any]) -> dict[str, Any]:
        item = self._require_current()
        state = self._images.flip(item.path)
        result = {"rotation": state.rotation, "flipped": state.flipped}
        self._emit(self.rotationChanged, result)
        return result

    @bridge_method()
    def setViewState(self, payload: dict[str, Any]) -> dict[str, Any]:
        view = self._settings.window_state.view_state
        mode = str(payload.get("zoomMode") or view.zoom_mode)
        if mode not in ("fit", "actual", "free"):
            mode = "fit"
        view.zoom_mode = mode
        view.zoom = as_float(payload, "zoom", 1.0)
        view.pan_x = as_float(payload, "panX", 0.0)
        view.pan_y = as_float(payload, "panY", 0.0)
        self._window.mark_state_dirty()
        return {}

    # ----------------------------------------------------------------- pixels
    @bridge_method()
    def copyCurrent(self, payload: dict[str, Any]) -> dict[str, Any]:
        item = self._require_current()
        state = self._images.rotation_state(item.path)
        frame = self._images.render(item.path, state.rotation, state.flipped, max_edge=None)
        image = pil_to_qimage(frame)
        QGuiApplication.clipboard().setImage(image)
        self._window.app_bridge.emit_toast("已复制到剪贴板", "ok")
        log.info("copy %s -> %dx%d", item.name, frame.width, frame.height)
        return {"width": int(frame.width), "height": int(frame.height)}

    @bridge_method()
    def saveAs(self, payload: dict[str, Any]) -> dict[str, Any]:
        item = self._require_current()
        target = str(payload.get("path") or "")
        if not target:
            raise BridgeError("EPARAM", "缺少保存路径")
        # 与 copyCurrent 同源：旋转/翻转以 service 内部状态为准，
        # 且与前端实际 render 的图一致；payload 旧字段保留兼容但不再作为依据。
        state = self._images.rotation_state(item.path)
        frame = self._images.render(item.path, state.rotation, state.flipped, max_edge=None)

        suffix = Path(target).suffix.lstrip(".").lower() or "png"
        fmt = {
            "jpg": "JPEG",
            "jpeg": "JPEG",
            "png": "PNG",
            "webp": "WEBP",
            "bmp": "BMP",
            "tif": "TIFF",
            "tiff": "TIFF",
        }.get(suffix, "PNG")
        try:
            if fmt == "JPEG" and frame.mode not in ("RGB", "L"):
                frame = frame.convert("RGB")
            frame.save(target, fmt)
        except OSError as exc:
            raise BridgeError("EIO", "写入文件失败", str(exc)) from exc
        self._window.app_bridge.emit_toast(f"已保存到 {Path(target).name}", "ok")
        return {"path": target}

    @bridge_method()
    def preloadNeighbors(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload.get("paths")
        if isinstance(raw, list) and raw:
            targets = [str(p) for p in raw if isinstance(p, str)]
        else:
            count = int(self._settings.get("preloadNeighbors", 3) or 0)
            targets = []
            for delta in range(1, count + 1):
                for candidate in (self._index + delta, self._index - delta):
                    if 0 <= candidate < len(self._items):
                        targets.append(self._items[candidate].path)
        for path in targets[:4]:
            self._pool.start(_PrefetchTask(self._images, path, 2048))
        return {}

    @bridge_method()
    def clearSession(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._images.invalidate()
        self._items = []
        self._index = 0
        self._folder = FolderInfo.empty(str(self._settings.get("sort", "name")))
        self._settings.window_state.last_file = None
        self._settings.window_state.last_index = 0
        self._window.mark_state_dirty()
        self._emit_items()
        self._emit(self.imageChanged, {
            "image": None, "index": 0, "total": 0, "rotation": 0, "flipped": False
        })
        return {}

    @bridge_method()
    def enterGallery(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"folder": self._folder.to_wire(), "total": len(self._items)}

    # -------------------------------------------------------------- internal
    def _remember(self) -> None:
        item = self._current()
        state = self._settings.window_state
        state.last_file = item.path if item else None
        state.last_index = int(self._index)
        self._window.mark_state_dirty()

    def open_paths_cli(self, paths_list: list[str]) -> None:
        """命令行/单实例转发进来的路径，等页面 ready 后调用。"""
        if not paths_list or not self._window.viewer_ready():
            return
        try:
            self.openPaths({"paths": paths_list, "mode": "replace"})
        except BridgeError as err:
            log.warning("open from cli failed: %s", err.message)
