"""把 `Annotation[]` 用 Pillow 真正画到像素上（arch §4.4 / T04）。

**为什么不在 canvas 里导出**：canvas 是逻辑分辨率，贴大屏会糊；而且页面里
的笔画宽、字号都要跟着 dpr 变。这里统一：Annotation 里的所有长度都是
**逻辑 px**，进入本模块后乘一次 `scale` 变成物理像素再画。

坐标约定：`points` 相对**选区左上角**，单位逻辑 px。裁剪由 ShotService 做完，
所以这里的 (0,0) 就是导出图左上角。
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFont

from app import logging_setup

log = logging_setup.get_logger("service.annotate")

DEFAULT_COLOR = "#F0B429"
DEFAULT_STROKE = 3.0        # 逻辑 px（brief：3px 描边 ×dpr）
MARKER_RATIO = 0.55         # 马克笔粗度 = 字号/线宽的 55%
MOSAIC_BLOCK = 8.0          # 马赛克块 8 逻辑 px（可被 extra.blockSize 覆盖）
TEXT_SIZE = 16.0            # 文字 16 逻辑 px
TEXT_OUTLINE = 2.0          # 文字描边 2 逻辑 px
NUMBER_RADIUS = 9.0         # 编号徽章半径 9 逻辑 px
ZOOM_RING = 1.5             # 放大镜白环 1.5 逻辑 px
ARROW_HEAD_MIN = 8.0

# Windows 自带中文字体，按优先级；都不在就退 PIL 默认位图字体
_FONT_CANDIDATES = (
    "C:/Windows/Fonts/msyh.ttc",      # 微软雅黑
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/arial.ttf",
)

# 加粗字体：编号徽章里的序号只有 18px 直径、字号 12，细体在照片上会糊成一团。
_FONT_BOLD = (
    "C:/Windows/Fonts/msyhbd.ttc",     # 微软雅黑 Bold
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/simhei.ttf",
)


# rgb(1,2,3) / rgba(1,2,3,0.5) / rgba(1,2,3,128)，大小写与空格不敏感
_RGB_RE = re.compile(
    r"^rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})"
    r"(?:\s*,\s*([0-9]*\.?[0-9]+)\s*)?\)$",
    re.IGNORECASE,
)


def _hex_to_rgba(value: str | None, alpha: int = 255) -> tuple[int, int, int, int]:
    """`#F0B429` / `#f0b` / `rgb()` / `rgba()` 统一转 RGBA；未知值记 warn 并回默认。"""
    fallback = (240, 180, 41, alpha)
    text = str(value or DEFAULT_COLOR).strip()
    if text.startswith("#"):
        body = text[1:]
        if len(body) == 3:
            body = "".join(ch * 2 for ch in body)
        try:
            if len(body) != 6:
                raise ValueError("bad hex length")
            r = int(body[0:2], 16)
            g = int(body[2:4], 16)
            b = int(body[4:6], 16)
            return (r, g, b, alpha)
        except (ValueError, IndexError):
            log.warning("unknown color %r; fallback to %s", text, DEFAULT_COLOR)
            return fallback
    match = _RGB_RE.match(text)
    if match:
        try:
            channels = [min(255, max(0, int(match.group(i)))) for i in (1, 2, 3)]
            raw_alpha = match.group(4)
            if raw_alpha is not None:
                number = float(raw_alpha)
                # 0~1 视为比例，>1 视为 0~255 整数
                parsed = int(round(number * 255)) if ("." in raw_alpha or number <= 1.0) else int(round(number))
                return (*channels, min(255, max(0, parsed)))
            return (*channels, alpha)
        except (TypeError, ValueError):
            pass
    log.warning("unknown color %r; fallback to %s", text, DEFAULT_COLOR)
    return fallback


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    """按物理字号取字体；找不到就退默认位图字体（不会抛）。"""
    candidates = (_FONT_BOLD + _FONT_CANDIDATES) if bold else _FONT_CANDIDATES
    for candidate in candidates:
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)  # Pillow ≥ 10 支持带尺寸
    except TypeError:
        return ImageFont.load_default()


def _points(annotation: dict[str, Any]) -> list[tuple[float, float]]:
    raw = annotation.get("points") or []
    out: list[tuple[float, float]] = []
    for point in raw:
        try:
            out.append((float(point[0]), float(point[1])))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def _int_points(points: Iterable[tuple[float, float]], scale: float) -> list[tuple[int, int]]:
    return [(int(round(x * scale)), int(round(y * scale))) for x, y in points]


def _stroke(annotation: dict[str, Any], scale: float) -> int:
    width = float(annotation.get("width") or DEFAULT_STROKE)
    return max(1, int(round(width * scale)))


def _alpha(annotation: dict[str, Any], default: float = 1.0) -> int:
    try:
        value = float(annotation.get("opacity", default))
    except (TypeError, ValueError):
        value = default
    return max(0, min(255, int(round(value * 255))))


# --------------------------------------------------------------------- 各类型
def _draw_rect(draw: ImageDraw.ImageDraw, annotation: dict[str, Any], scale: float) -> None:
    points = _points(annotation)
    if len(points) < 2:
        return
    x1, y1 = points[0][0] * scale, points[0][1] * scale
    x2, y2 = points[1][0] * scale, points[1][1] * scale
    box = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
    color = _hex_to_rgba(annotation.get("color"), _alpha(annotation))
    width = _stroke(annotation, scale)
    if annotation.get("fill"):
        fill = _hex_to_rgba(annotation.get("color"), int(color[3] * 0.18))
        draw.rectangle(box, outline=color, width=width, fill=fill)
    else:
        draw.rectangle(box, outline=color, width=width)


def _draw_ellipse(draw: ImageDraw.ImageDraw, annotation: dict[str, Any], scale: float) -> None:
    points = _points(annotation)
    if len(points) < 2:
        return
    x1, y1 = points[0][0] * scale, points[0][1] * scale
    x2, y2 = points[1][0] * scale, points[1][1] * scale
    box = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
    color = _hex_to_rgba(annotation.get("color"), _alpha(annotation))
    width = _stroke(annotation, scale)
    if annotation.get("fill"):
        fill = _hex_to_rgba(annotation.get("color"), int(color[3] * 0.18))
        draw.ellipse(box, outline=color, width=width, fill=fill)
    else:
        draw.ellipse(box, outline=color, width=width)


def _draw_line(draw: ImageDraw.ImageDraw, annotation: dict[str, Any], scale: float) -> None:
    points = _points(annotation)
    if len(points) < 2:
        return
    color = _hex_to_rgba(annotation.get("color"), _alpha(annotation))
    draw.line(_int_points(points, scale), fill=color, width=_stroke(annotation, scale),
              joint="curve")


def _draw_arrow(draw: ImageDraw.ImageDraw, annotation: dict[str, Any], scale: float) -> None:
    points = _points(annotation)
    if len(points) < 2:
        return
    color = _hex_to_rgba(annotation.get("color"), _alpha(annotation))
    width = _stroke(annotation, scale)
    start = (points[0][0] * scale, points[0][1] * scale)
    tip = (points[1][0] * scale, points[1][1] * scale)
    draw.line([start, tip], fill=color, width=width)
    dx, dy = tip[0] - start[0], tip[1] - start[1]
    length = math.hypot(dx, dy)
    if length < 1.0:
        return
    head = max(ARROW_HEAD_MIN * scale, width * 4.0)
    angle = math.atan2(dy, dx)
    for delta in (math.radians(30), -math.radians(30)):
        wing_x = tip[0] - head * math.cos(angle + delta)
        wing_y = tip[1] - head * math.sin(angle + delta)
        draw.line([(wing_x, wing_y), tip], fill=color, width=width, joint="curve")


def _draw_marker(
    canvas: Image.Image, annotation: dict[str, Any], scale: float
) -> Image.Image:
    """马克笔：画到独立 RGBA 图层再 alpha_composite，保证半透明叠加正确。"""
    points = _points(annotation)
    if len(points) < 2:
        return canvas
    color = _hex_to_rgba(annotation.get("color"), _alpha(annotation, 0.45))
    base = float(annotation.get("width") or 14.0)
    width = max(2, int(round(base * MARKER_RATIO * scale)))
    path = _int_points(points, scale)
    radius = max(1, width // 2)
    # 只在笔画包围盒内建局部图层：避免 4K 下每笔分配整画布副本（P2-04）
    pad = radius + 2
    left = max(0, min(p[0] for p in path) - pad)
    top = max(0, min(p[1] for p in path) - pad)
    right = min(canvas.width, max(p[0] for p in path) + pad)
    bottom = min(canvas.height, max(p[1] for p in path) + pad)
    if right <= left or bottom <= top:
        return canvas
    box = (left, top, right, bottom)
    layer = Image.new("RGBA", (right - left, bottom - top), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    local_path = [(x - left, y - top) for x, y in path]
    draw.line(local_path, fill=color, width=width, joint="curve")
    for point in (local_path[0], local_path[-1]):
        draw.ellipse(
            (point[0] - radius, point[1] - radius, point[0] + radius, point[1] + radius),
            fill=color,
        )
    region = canvas.crop(box)
    merged = Image.alpha_composite(region, layer)
    canvas.paste(merged, (left, top))
    layer.close()
    region.close()
    merged.close()
    return canvas


def _draw_mosaic(
    canvas: Image.Image, annotation: dict[str, Any], scale: float
) -> Image.Image:
    """马赛克：逐点取块 → 缩小 → NEAREST 放大 → 圆形蒙版贴回。"""
    points = _points(annotation)
    if not points:
        return canvas
    extra = annotation.get("extra") or {}
    try:
        block = float(extra.get("blockSize") or MOSAIC_BLOCK) * scale
    except (TypeError, ValueError):
        block = MOSAIC_BLOCK * scale
    block = max(2.0, block)
    brush = float(annotation.get("width") or 24.0) * scale
    radius = max(block, brush / 2.0)

    # 先收集全部采样点（含相邻点补点），再只在其包围盒内建蒙版（P2-04）
    samples: list[tuple[float, float]] = [(x * scale, y * scale) for x, y in points]
    for index in range(1, len(points)):
        x0, y0 = points[index - 1]
        x1, y1 = points[index]
        distance = math.hypot((x1 - x0) * scale, (y1 - y0) * scale)
        steps = int(distance // max(1.0, radius * 0.6))
        for step in range(1, steps):
            ratio = step / float(steps)
            samples.append(
                ((x0 + (x1 - x0) * ratio) * scale, (y0 + (y1 - y0) * ratio) * scale)
            )

    pad = radius + 2.0
    left = max(0, int(math.floor(min(cx for cx, _ in samples) - pad)))
    top = max(0, int(math.floor(min(cy for _, cy in samples) - pad)))
    right = min(canvas.width, int(math.ceil(max(cx for cx, _ in samples) + pad)))
    bottom = min(canvas.height, int(math.ceil(max(cy for _, cy in samples) + pad)))
    if right <= left or bottom <= top:
        return canvas

    mask = Image.new("L", (right - left, bottom - top), 0)
    mask_draw = ImageDraw.Draw(mask)
    for cx, cy in samples:
        mask_draw.ellipse(
            (cx - left - radius, cy - top - radius, cx - left + radius, cy - top + radius),
            fill=255,
        )

    bbox = mask.getbbox()
    if bbox is None:
        mask.close()
        return canvas
    x0, y0 = left + bbox[0], top + bbox[1]
    x1, y1 = left + bbox[2], top + bbox[3]
    region = canvas.crop((x0, y0, x1, y1))
    small_w = max(1, int(region.width / block))
    small_h = max(1, int(region.height / block))
    pixelated = region.resize((small_w, small_h), Image.Resampling.BOX).resize(
        region.size, Image.Resampling.NEAREST
    )
    region.close()
    # 直接在 working canvas 上局部合成，像素语义与整画布 copy 后 paste 完全一致
    canvas.paste(pixelated, (x0, y0), mask.crop(bbox))
    pixelated.close()
    mask.close()
    return canvas


def _draw_text(canvas: Image.Image, annotation: dict[str, Any], scale: float) -> None:
    text = str(annotation.get("text") or "")
    if not text:
        return
    points = _points(annotation)
    if not points:
        return
    size = int(round(float(annotation.get("fontSize") or TEXT_SIZE) * scale))
    font = _font(max(8, size))
    draw = ImageDraw.Draw(canvas)
    x, y = points[0][0] * scale, points[0][1] * scale
    color = _hex_to_rgba(annotation.get("color") or "#FFFFFF", 255)
    outline = max(1, int(round(TEXT_OUTLINE * scale)))
    # 先画 2px 描边（8 向偏移），再画正文 —— 任何底图上都能读
    for dx in (-outline, 0, outline):
        for dy in (-outline, 0, outline):
            if dx == 0 and dy == 0:
                continue
            draw.text((x + dx, y + dy), text, font=font, fill=(6, 8, 10, 220),
                      anchor="la")
    draw.text((x, y), text, font=font, fill=color, anchor="la")


def _draw_number(canvas: Image.Image, annotation: dict[str, Any], scale: float) -> None:
    points = _points(annotation)
    if not points:
        return
    draw = ImageDraw.Draw(canvas)
    cx, cy = points[0][0] * scale, points[0][1] * scale
    radius = NUMBER_RADIUS * scale
    alpha = _alpha(annotation)
    draw.ellipse(
        (cx - radius, cy - radius, cx + radius, cy + radius),
        fill=_hex_to_rgba(annotation.get("color") or DEFAULT_COLOR, alpha),
    )
    value = annotation.get("value")
    label = str(int(value)) if isinstance(value, (int, float)) else str(value or "")
    # 序号要「一眼能读」：字号取半径的 1.35 倍并加粗（r9 → 12px bold）。
    # 之前用 1.15 倍的细体（≈10px），18px 直径的徽章里几乎糊成一点。
    size = max(10, int(round(radius * 1.35)))
    font = _font(size, bold=True)
    draw.text((cx, cy), label, font=font, fill=(255, 255, 255, 255), anchor="mm")


def _draw_zoom(canvas: Image.Image, annotation: dict[str, Any], scale: float) -> None:
    """放大镜：取圆内区域 2× 贴回，外描白色环（brief：1.5px 白环）。"""
    points = _points(annotation)
    if not points:
        return
    extra = annotation.get("extra") or {}
    try:
        zoom = float(extra.get("zoom") or 2.0)
    except (TypeError, ValueError):
        zoom = 2.0
    radius = float(extra.get("radius") or 60.0) * scale
    cx, cy = points[0][0] * scale, points[0][1] * scale
    left, top = int(cx - radius), int(cy - radius)
    size = max(4, int(radius * 2))
    box = (left, top, left + size, top + size)
    try:
        region = canvas.crop(box)
    except (OSError, ValueError):
        return
    enlarged = region.resize(
        (max(1, int(size * zoom)), max(1, int(size * zoom))), Image.Resampling.LANCZOS
    )
    region.close()
    # 以圆心为中心贴回，用圆形蒙版裁掉方角
    masked = enlarged.crop(
        (
            (enlarged.width - size) // 2, (enlarged.height - size) // 2,
            (enlarged.width - size) // 2 + size, (enlarged.height - size) // 2 + size,
        )
    )
    enlarged.close()
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    canvas.paste(masked, (left, top), mask)
    masked.close()
    mask.close()
    draw = ImageDraw.Draw(canvas)
    thickness = max(1, int(round(ZOOM_RING * scale)))
    # 白环外面再压一圈半透明深色：白底图上纯白环等于看不见（实测白页里放大镜
    # 整个消失）。深色描边只在环外侧露 1px，视觉上仍是「1.5px 白环」。
    halo = max(1, int(round(thickness * 0.9)))
    draw.ellipse(
        (left - halo, top - halo, left + size + halo, top + size + halo),
        outline=(8, 10, 12, 120), width=halo,
    )
    draw.ellipse(
        (left, top, left + size, top + size),
        outline=(255, 255, 255, 245), width=thickness,
    )


# ------------------------------------------------------------------------ 入口
def rasterize(
    base: Image.Image,
    annotations: list[dict[str, Any]] | None,
    scale: float,
) -> Image.Image:
    """把标注逐层画到 base 上，返回新图（base 不被修改）。"""
    canvas = base.convert("RGBA") if base.mode != "RGBA" else base.copy()
    # scale 转换必须安全：单个非法值不能让整次导出崩溃（P2-05）
    try:
        ratio = float(scale)
    except (TypeError, ValueError, OverflowError):
        log.warning("invalid scale %r; fallback to 1.0", scale)
        ratio = 1.0
    if ratio < 0:
        log.warning("negative scale %r rejected; fallback to 1.0", scale)
        ratio = 1.0
    elif ratio == 0:
        # 兼容原来 `scale or 1.0` 的语义，同时避免后续除零
        ratio = 1.0
    items = [item for item in (annotations or []) if isinstance(item, dict)]

    for index, annotation in enumerate(items):
        kind = str(annotation.get("type") or "")
        try:
            if kind == "rect":
                _draw_rect(ImageDraw.Draw(canvas), annotation, ratio)
            elif kind == "ellipse":
                _draw_ellipse(ImageDraw.Draw(canvas), annotation, ratio)
            elif kind == "line":
                _draw_line(ImageDraw.Draw(canvas), annotation, ratio)
            elif kind == "arrow":
                _draw_arrow(ImageDraw.Draw(canvas), annotation, ratio)
            elif kind == "marker":
                canvas = _draw_marker(canvas, annotation, ratio)
            elif kind == "mosaic":
                canvas = _draw_mosaic(canvas, annotation, ratio)
            elif kind == "text":
                _draw_text(canvas, annotation, ratio)
            elif kind == "number":
                _draw_number(canvas, annotation, ratio)
            elif kind == "zoom":
                _draw_zoom(canvas, annotation, ratio)
            elif kind == "crop":
                continue  # 裁剪不栅格化：commit 前的 rect 已经是裁剪后的
            else:
                log.warning("unknown annotation type: %s", kind)
        except Exception:  # noqa: BLE001 - 单条标注画坏不该毁掉整张导出
            log.exception("annotation #%d (%s) failed", index, kind)

    log.info("rasterize annotations=%d scale=%.2f size=%dx%d",
             len(items), ratio, canvas.width, canvas.height)
    return canvas
