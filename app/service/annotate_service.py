"""把 `Annotation[]` 用 Pillow 真正画到像素上（arch §4.4 / T04）。

**为什么不在 canvas 里导出**：canvas 是逻辑分辨率，贴大屏会糊；而且页面里
的笔画宽、字号都要跟着 dpr 变。这里统一：Annotation 里的所有长度都是
**逻辑 px**，进入本模块后乘一次 `scale` 变成物理像素再画。

坐标约定：`points` 相对**选区左上角**，单位逻辑 px。裁剪由 ShotService 做完，
所以这里的 (0,0) 就是导出图左上角。
"""

from __future__ import annotations

import math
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


def _hex_to_rgba(value: str | None, alpha: int = 255) -> tuple[int, int, int, int]:
    """`#F0B429` / `#f0b429` / `rgb()` 形式统一转 RGBA。"""
    text = str(value or DEFAULT_COLOR).strip()
    if text.startswith("#"):
        body = text[1:]
        if len(body) == 3:
            body = "".join(ch * 2 for ch in body)
        try:
            r = int(body[0:2], 16)
            g = int(body[2:4], 16)
            b = int(body[4:6], 16)
            return (r, g, b, alpha)
        except (ValueError, IndexError):
            return (240, 180, 41, alpha)
    return (240, 180, 41, alpha)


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
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    color = _hex_to_rgba(annotation.get("color"), _alpha(annotation, 0.45))
    base = float(annotation.get("width") or 14.0)
    width = max(2, int(round(base * MARKER_RATIO * scale)))
    path = _int_points(points, scale)
    draw.line(path, fill=color, width=width, joint="curve")
    radius = max(1, width // 2)
    for point in (path[0], path[-1]):
        draw.ellipse(
            (point[0] - radius, point[1] - radius, point[0] + radius, point[1] + radius),
            fill=color,
        )
    merged = Image.alpha_composite(canvas, layer)
    layer.close()
    return merged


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

    width, height = canvas.size
    mask = Image.new("L", (width, height), 0)
    mask_draw = ImageDraw.Draw(mask)
    for x, y in points:
        cx, cy = x * scale, y * scale
        mask_draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=255)
    # 相邻采样点之间补点，避免快速拖动出现断点
    for index in range(1, len(points)):
        x0, y0 = points[index - 1]
        x1, y1 = points[index]
        distance = math.hypot((x1 - x0) * scale, (y1 - y0) * scale)
        steps = int(distance // max(1.0, radius * 0.6))
        for step in range(1, steps):
            ratio = step / float(steps)
            cx = (x0 + (x1 - x0) * ratio) * scale
            cy = (y0 + (y1 - y0) * ratio) * scale
            mask_draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=255)

    bbox = mask.getbbox()
    if bbox is None:
        mask.close()
        return canvas
    region = canvas.crop(bbox)
    small_w = max(1, int(region.width / block))
    small_h = max(1, int(region.height / block))
    pixelated = region.resize((small_w, small_h), Image.Resampling.BOX).resize(
        region.size, Image.Resampling.NEAREST
    )
    region.close()
    blended = canvas.copy()
    blended.paste(pixelated, (bbox[0], bbox[1]), mask.crop(bbox))
    pixelated.close()
    return blended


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
    ratio = max(0.01, float(scale or 1.0))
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
