"""四层共用数据模型。wire 字段名以 docs/architecture.md §4 为准，禁止改名。

wire 约定（arch §3.0）：
  * Python snake_case，wire 一律 camelCase（由 to_wire() 负责转换）
  * 尺寸/坐标一律整数（round），缩放比例 float 保留 3 位
  * 时间用 ISO 8601 UTC 字符串
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import config, paths


# --------------------------------------------------------------- 安全数值转换
def _safe_float(value: Any, default: float = 0.0) -> float:
    """wire 数值 → float：None/非数字/NaN/Inf 一律回落 default，不抛异常。"""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _safe_int(value: Any, default: int = 0) -> int:
    """wire 数值 → int（四舍五入）：None/非数字/NaN/Inf 一律回落 default。"""
    number = _safe_float(value, default=float(default))
    try:
        return int(round(number))
    except (ValueError, OverflowError):
        return default


class BridgeError(Exception):
    """桥层可预期错误；由 @bridge_method 统一转成错误信封。"""

    def __init__(self, code: str, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def to_wire(self) -> dict[str, Any]:
        # detail 只写日志、绝不回传前端（arch §7.2；P1-27）：保留字段位以兼容信封结构。
        return {"code": self.code, "message": self.message, "detail": None}


# --------------------------------------------------------------------------- Rect
@dataclass(slots=True)
class Rect:
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0

    def to_wire(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}

    @classmethod
    def from_wire(cls, data: dict[str, Any] | None) -> "Rect":
        # None/非 dict 也视作空对象；单个字段损坏只回退该字段，不抛异常（P2-16）。
        data = data if isinstance(data, dict) else {}
        return cls(
            x=_safe_int(data.get("x", 0)),
            y=_safe_int(data.get("y", 0)),
            w=_safe_int(data.get("w", 0)),
            h=_safe_int(data.get("h", 0)),
        )


# ----------------------------------------------------------------------- ImageItem
@dataclass(slots=True)
class ImageItem:
    """列表里的一张图。列表阶段不逐张解码，width/height 可能为 None。"""

    path: str
    name: str
    ext: str
    size_bytes: int = 0
    width: int | None = None
    height: int | None = None
    mtime: float = 0.0
    format: str | None = None
    color_space: str | None = None
    is_raw: bool = False
    ok: bool = True
    error: str | None = None

    def to_wire(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "name": self.name,
            "ext": self.ext,
            "sizeBytes": int(self.size_bytes or 0),
            "width": None if self.width is None else int(self.width),
            "height": None if self.height is None else int(self.height),
            "mtime": float(self.mtime or 0.0),
            "format": self.format,
            "colorSpace": self.color_space,
            "isRaw": bool(self.is_raw),
            "ok": bool(self.ok),
            "error": self.error,
        }

    @classmethod
    def from_path(cls, path: str, ext: str | None = None, is_raw: bool = False) -> "ImageItem":
        p = Path(path)
        try:
            stat = p.stat()
            size_bytes = int(stat.st_size)
            mtime = float(stat.st_mtime)
        except OSError:
            size_bytes = 0
            mtime = 0.0
        suffix = (ext or p.suffix.lstrip(".") or "").lower()
        return cls(
            path=str(p),
            name=p.name,
            ext=suffix,
            size_bytes=size_bytes,
            mtime=mtime,
            is_raw=is_raw or suffix in config.RAW_EXTS,
        )


# ---------------------------------------------------------------------- FolderInfo
@dataclass
class FolderInfo:
    path: str | None = None
    name: str = "未命名"
    total: int = 0
    total_bytes: int = 0
    sort: str = "name"
    recursive: bool = False

    def to_wire(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "name": self.name,
            "total": int(self.total),
            "totalBytes": int(self.total_bytes),
            "sort": self.sort,
            "recursive": bool(self.recursive),
        }

    @classmethod
    def empty(cls, sort: str = "name") -> "FolderInfo":
        return cls(path=None, name="未命名", total=0, total_bytes=0, sort=sort, recursive=False)

    @classmethod
    def from_folder(cls, folder: str, items: list[ImageItem], sort: str, recursive: bool) -> "FolderInfo":
        p = Path(folder)
        return cls(
            path=str(p),
            name=p.name or "未命名",
            total=len(items),
            total_bytes=sum(int(item.size_bytes or 0) for item in items),
            sort=sort,
            recursive=recursive,
        )


# -------------------------------------------------------------------------- EXIF
@dataclass
class ExifInfo:
    camera: str | None = None
    lens: str | None = None
    iso: str | None = None
    aperture: str | None = None
    shutter: str | None = None
    focal: str | None = None
    taken_at: str | None = None

    def to_wire(self) -> dict[str, Any]:
        return {
            "camera": self.camera,
            "lens": self.lens,
            "iso": self.iso,
            "aperture": self.aperture,
            "shutter": self.shutter,
            "focal": self.focal,
            "takenAt": self.taken_at,
        }


# ---------------------------------------------------------------------- ImageInfo
@dataclass
class ImageInfo:
    name: str = ""
    path: str = ""
    size_bytes: int = 0
    width: int = 0
    height: int = 0
    format: str | None = None
    color_space: str | None = None
    exif: ExifInfo | None = None

    def to_wire(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "sizeBytes": int(self.size_bytes),
            "width": int(self.width),
            "height": int(self.height),
            "format": self.format,
            "colorSpace": self.color_space,
            "exif": self.exif.to_wire() if self.exif else None,
        }


# --------------------------------------------------------------------- Annotation
@dataclass
class Annotation:
    """截图标注（arch §4.4）。坐标是相对选区左上角的逻辑 CSS px。"""

    id: str = ""
    type: str = "rect"
    points: list[list[float]] = field(default_factory=list)
    color: str = "#F0B429"
    width: float = 2.0
    opacity: float = 1.0
    fill: bool = False
    text: str | None = None
    font_size: int = 14
    value: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_wire(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "points": [[float(px), float(py)] for px, py in self.points],
            "color": self.color,
            "width": float(self.width),
            "opacity": float(self.opacity),
            "fill": bool(self.fill),
            "text": self.text,
            "fontSize": int(self.font_size),
            "value": self.value,
            "extra": dict(self.extra),
        }

    @classmethod
    def from_wire(cls, data: dict[str, Any]) -> "Annotation":
        points = [
            [float(pair[0]), float(pair[1])]
            for pair in (data.get("points") or [])
            if isinstance(pair, (list, tuple)) and len(pair) >= 2
        ]
        return cls(
            id=str(data.get("id") or ""),
            type=str(data.get("type") or "rect"),
            points=points,
            color=str(data.get("color") or "#F0B429"),
            width=float(data.get("width") or 2.0),
            opacity=float(data.get("opacity") if data.get("opacity") is not None else 1.0),
            fill=bool(data.get("fill") or False),
            text=data.get("text"),
            font_size=int(data.get("fontSize") or 14),
            value=int(data["value"]) if data.get("value") is not None else None,
            extra=dict(data.get("extra") or {}),
        )


# --------------------------------------------------------------------- ShotRequest
@dataclass
class ShotRequest:
    trigger: str = "hotkey"
    action: str = "copy"
    rect: Rect = field(default_factory=Rect)
    annotations: list[Annotation] = field(default_factory=list)
    scale: float = 1.0
    save_path: str | None = None

    def to_wire(self) -> dict[str, Any]:
        return {
            "trigger": self.trigger,
            "action": self.action,
            "rect": self.rect.to_wire(),
            "annotations": [a.to_wire() for a in self.annotations],
            "scale": round(float(self.scale), 3),
            "savePath": self.save_path,
        }


# ----------------------------------------------------------------------- ShotState
@dataclass
class ShotState:
    virtual_rect: Rect = field(default_factory=Rect)
    scale: float = 1.0
    selection_logical: Rect = field(default_factory=Rect)
    selection_physical: Rect = field(default_factory=Rect)
    bg_luma: float = 0.0
    toolbar_theme: str = "dark"
    annotations: list[Annotation] = field(default_factory=list)
    action: str = "copy"
    save_path: str | None = None

    def to_wire(self) -> dict[str, Any]:
        return {
            "virtualRect": self.virtual_rect.to_wire(),
            "scale": round(float(self.scale), 3),
            "selectionLogical": self.selection_logical.to_wire(),
            "selectionPhysical": self.selection_physical.to_wire(),
            "bgLuma": round(float(self.bg_luma), 3),
            "toolbarTheme": self.toolbar_theme,
            "annotations": [a.to_wire() for a in self.annotations],
            "action": self.action,
            "savePath": self.save_path,
        }


# --------------------------------------------------------------------- WindowState
@dataclass
class RouteGeometry:
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0
    maximized: bool = False

    def to_wire(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h, "maximized": self.maximized}

    @classmethod
    def from_wire(cls, data: dict[str, Any] | None) -> "RouteGeometry":
        data = data if isinstance(data, dict) else {}
        return cls(
            x=_safe_int(data.get("x", 0)),
            y=_safe_int(data.get("y", 0)),
            w=_safe_int(data.get("w", 0)),
            h=_safe_int(data.get("h", 0)),
            maximized=bool(data.get("maximized", False)),
        )

    @classmethod
    def default_for(cls, route: str) -> "RouteGeometry":
        # x/y = -1 表示「尚未保存过几何」，clamp() 会把它居中
        if route == "settings":
            return cls(x=-1, y=-1, w=config.SETTINGS_W, h=config.SETTINGS_H)
        return cls(x=-1, y=-1, w=config.VIEWER_W, h=config.VIEWER_H)


def _geometry_or_default(raw: Any, route: str) -> RouteGeometry:
    """缺字段/非 dict/非法尺寸 → 该路由的默认几何（P1-10）。"""
    if not isinstance(raw, dict):
        return RouteGeometry.default_for(route)
    geometry = RouteGeometry.from_wire(raw)
    if geometry.w <= 0 or geometry.h <= 0:
        return RouteGeometry.default_for(route)
    return geometry


@dataclass
class ViewState:
    zoom_mode: str = "fit"
    zoom: float = 1.0
    pan_x: float = 0.0
    pan_y: float = 0.0

    def to_wire(self) -> dict[str, Any]:
        return {
            "zoomMode": self.zoom_mode,
            "zoom": round(float(self.zoom), 3),
            "panX": round(float(self.pan_x), 1),
            "panY": round(float(self.pan_y), 1),
        }

    @classmethod
    def from_wire(cls, data: dict[str, Any] | None) -> "ViewState":
        # 非数字/NaN/Inf 字段逐个回落默认值，不让脏会话数据冒泡成 EINTERNAL（P2-16）。
        data = data if isinstance(data, dict) else {}
        raw_zoom = data.get("zoom")
        # 0/None/空串回落到 1.0（0 不是合法缩放），其余钳到与前端 clampZoom
        # 一致的区间，避免脏 settings.json 把视图带进负数/超限缩放（v3.1.1）。
        zoom = _safe_float(raw_zoom if raw_zoom else 1.0, 1.0)
        zoom = min(config.ZOOM_MAX, max(config.ZOOM_MIN, zoom))
        return cls(
            zoom_mode=str(data.get("zoomMode") or "fit"),
            zoom=zoom,
            pan_x=_safe_float(data.get("panX"), 0.0),
            pan_y=_safe_float(data.get("panY"), 0.0),
        )


@dataclass
class WindowState:
    route: str = "viewer"
    viewer: RouteGeometry = field(default_factory=lambda: RouteGeometry.default_for("viewer"))
    settings: RouteGeometry = field(default_factory=lambda: RouteGeometry.default_for("settings"))
    last_file: str | None = None
    last_index: int = 0
    view_state: ViewState = field(default_factory=ViewState)
    page_zoom: float = config.PAGE_ZOOM_DEFAULT

    def to_wire(self) -> dict[str, Any]:
        return {
            "route": self.route,
            "viewer": self.viewer.to_wire(),
            "settings": self.settings.to_wire(),
            "lastFile": self.last_file,
            "lastIndex": int(self.last_index),
            "viewState": self.view_state.to_wire(),
            "pageZoom": round(float(self.page_zoom), 2),
        }

    @classmethod
    def from_wire(cls, data: dict[str, Any] | None) -> "WindowState":
        # data 可能来自被手工编辑/旧版本写坏的 settings.json：非 dict 一律当空，
        # 否则 data.get() 抛 AttributeError 穿透 Settings.load 的异常网导致启动崩溃（v3.1.1）。
        data = data if isinstance(data, dict) else {}
        route = str(data.get("route") or "viewer")
        if route not in ("viewer", "settings"):
            route = "viewer"
        page_zoom = _safe_float(data.get("pageZoom"), config.PAGE_ZOOM_DEFAULT)
        page_zoom = min(config.PAGE_ZOOM_MAX, max(config.PAGE_ZOOM_MIN, page_zoom))
        return cls(
            route=route,
            # 原 from_wire(None) 返回全零 dataclass 恒为 truthy，or 兜底是死代码（P1-10）。
            viewer=_geometry_or_default(data.get("viewer"), "viewer"),
            settings=_geometry_or_default(data.get("settings"), "settings"),
            last_file=data.get("lastFile"),
            last_index=_safe_int(data.get("lastIndex")),
            view_state=ViewState.from_wire(data.get("viewState")),
            page_zoom=round(page_zoom, 2),
        )


# ------------------------------------------------------------------------ Settings
def _backup_bad_settings(target: Path, raw: str | None) -> None:
    """R8：坏 settings.json 备份为 settings.bad.json；备份失败不影响回默认值启动。"""
    if raw is None:
        return
    try:
        target.with_name("settings.bad.json").write_text(raw, encoding="utf-8")
    except OSError:
        pass


@dataclass
class Settings:
    """设置容器：values 是 36 个可写键，window_state 单独存。"""

    schema_version: int = config.SCHEMA_VERSION
    values: dict[str, Any] = field(default_factory=dict)
    window_state: WindowState = field(default_factory=WindowState)

    # ---------------------------------------------------------------- defaults
    @staticmethod
    def default_values() -> dict[str, Any]:
        values = dict(config.DEFAULT_SETTINGS)
        values["cacheDir"] = str(paths.cache_dir())
        values["screenshotDir"] = str(paths.shot_dir())
        return values

    @classmethod
    def defaults(cls) -> "Settings":
        return cls(
            schema_version=config.SCHEMA_VERSION,
            values=cls.default_values(),
            window_state=WindowState(),
        )

    # ------------------------------------------------------------------- load
    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        target = path or paths.settings_file()
        raw: str | None = None
        try:
            raw = target.read_text(encoding="utf-8")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("settings root is not an object")

            # P0-1：原 int(...) 在 try 外，schemaVersion 非数字/NaN/Inf 会让启动崩溃。
            version_raw = data.get("schemaVersion")
            if version_raw is None:
                schema_version = config.SCHEMA_VERSION
            else:
                schema_version = _safe_int(version_raw)
                if schema_version <= 0:  # 0 兼作「转换失败」哨兵与非法版本
                    raise ValueError("invalid schemaVersion")

            if schema_version != config.SCHEMA_VERSION:
                # 迁移钩子：本期只有 v1，版本不匹配直接回落默认值但保留窗口状态
                instance = cls.defaults()
                instance.window_state = WindowState.from_wire(data.get("windowState"))
                return instance

            instance = cls.defaults()
            incoming = data.get("values")
            if isinstance(incoming, dict):
                for key, value in incoming.items():
                    if key in instance.values:
                        instance.values[key] = instance.validate(key, value)
            instance.window_state = WindowState.from_wire(data.get("windowState"))
            instance.schema_version = schema_version
            return instance
        except (OSError, ValueError, TypeError, OverflowError, AttributeError):
            # R8：解析/转换任一步失败 → 备份坏文件 + 默认值启动，不弹错、不抛异常。
            # AttributeError：settings.json 是不可信输入，任何层级结构损坏（如
            # windowState 为标量）都不能让启动路径崩溃（v3.1.1）。
            _backup_bad_settings(target, raw)
            return cls.defaults()

    # ------------------------------------------------------------------- save
    def to_wire(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "values": dict(self.values),
            "windowState": self.window_state.to_wire(),
        }

    def save(self, path: Path | None = None) -> None:
        """原子写：写 .tmp 再 os.replace（arch R8）。"""
        target = path or paths.settings_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_wire(), ensure_ascii=False, indent=1)
        fd, tmp_name = tempfile.mkstemp(prefix="settings.", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, target)
        except OSError:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            # P1-2：不能吞掉写失败；上层 SettingsService.flush() 会捕获并记录 / applyFailed。
            raise

    # --------------------------------------------------------------- accessors
    def get(self, key: str, default: Any = None) -> Any:
        if key in self.values:
            return self.values[key]
        if key in config.DEFAULT_SETTINGS:
            return config.DEFAULT_SETTINGS[key]
        return default

    def set(self, key: str, value: Any) -> Any:
        validated = self.validate(key, value)
        self.values[key] = validated
        return validated

    # -------------------------------------------------------------- validation
    @staticmethod
    def validate(key: str, value: Any) -> Any:
        """校验规则见 arch §4.3：枚举越界回落默认、int clamp、bool 强转。"""
        default = config.DEFAULT_SETTINGS.get(key)
        if key in config.ENUMS:
            allowed = config.ENUMS[key]
            if isinstance(value, str) and value in allowed:
                return value
            return default if default in allowed else allowed[0]
        if key in config.INT_RANGES:
            low, high = config.INT_RANGES[key]
            # P2-17：JSON 可含 Infinity/NaN，int() 会抛 OverflowError/ValueError；
            # _safe_int 用 math.isfinite 拒绝非有限数并回落默认值。
            number = _safe_int(value, default=int(default or low))
            return max(low, min(high, number))
        if isinstance(default, bool):
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return bool(value)
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(default)
        if isinstance(default, int):
            number = _safe_float(value, default=float(default))
            return int(number)  # 保持原 int() 向零截断语义
        if default is None or isinstance(default, str):
            if value is None:
                return default
            if isinstance(value, (str, int, float)):
                return str(value) if isinstance(default, str) else value
            return default
        return value


def iso_utc(timestamp: float | None) -> str | None:
    """把 unix 时间戳转成 ISO 8601 UTC 字符串。"""
    if not timestamp:
        return None
    try:
        return datetime.fromtimestamp(float(timestamp), tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None
