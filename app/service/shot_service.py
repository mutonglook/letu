"""截图抓屏、坐标换算与临时文件（arch §2.4 / §5.3 / R3）。

**本模块是逻辑 px ↔ 物理 px 换算的唯一地方**（arch §10.1 R3 ③）。
页面只报逻辑 px，Python 在这里乘一次 `scale`；其它模块一律不许再乘。

关键约束：
  * `mss` 抓的是**物理像素**，虚拟屏左上可能是负数（副屏在左/上）；
  * 覆盖层窗口 geometry 用**逻辑像素**，`logical = physical / dpr`；
  * `scale` 取**选区中心所在显示器**的 dpr（混合 DPI 下唯一可行的折中）；
  * 整屏 PNG 落 `%TEMP%\\Letu\\shot-<ts>.png` 走 `file://`，绝不 base64（arch R6）。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from PIL import Image
from PySide6.QtCore import QObject, QPoint
from PySide6.QtGui import QGuiApplication

from app import logging_setup, paths
from app.models import BridgeError, Rect

log = logging_setup.get_logger("service.shot")

# 亮度采样的 8 个方向（相对选区中心的单位向量 + 距离系数）
_LUMA_PROBES = (
    (-1.0, -1.0), (0.0, -1.0), (1.0, -1.0),
    (-1.0, 0.0), (1.0, 0.0),
    (-1.0, 1.0), (0.0, 1.0), (1.0, 1.0),
)


def temp_shot_dir() -> Path:
    """`%TEMP%\\Letu` —— 与用户漫游目录分开，系统清理也不会丢正在用的底图。"""
    base = os.environ.get("TEMP") or os.environ.get("TMP") or str(paths.temp_dir())
    target = Path(base) / "Letu"
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:  # 极端情况退到用户目录
        target = paths.temp_dir()
        target.mkdir(parents=True, exist_ok=True)
    return target


class ShotService(QObject):
    """一次截图会话的底图与几何信息。"""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._image_path: Path | None = None
        self._base: Image.Image | None = None       # 全量物理像素底图（只在内存里留一份缩略）
        self._thumb: Image.Image | None = None      # 采样用缩略图，长边 ≤1200
        self._virtual = Rect()
        self._scale = 1.0
        self._window = Rect()                        # 覆盖层逻辑几何
        self._monitors: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ 几何
    @property
    def virtual(self) -> Rect:
        return self._virtual

    @property
    def scale(self) -> float:
        return self._scale

    @property
    def window_rect(self) -> Rect:
        return self._window

    def _collect_monitors(self) -> list[dict[str, Any]]:
        """Qt 屏幕列表：逻辑几何 + dpr + 换算后的物理几何。"""
        monitors: list[dict[str, Any]] = []
        for index, screen in enumerate(QGuiApplication.screens()):
            geo = screen.geometry()
            dpr = float(screen.devicePixelRatio() or 1.0)
            monitors.append({
                "index": index,
                "name": screen.name() or f"DISPLAY{index + 1}",
                "x": int(round(geo.x() * dpr)),
                "y": int(round(geo.y() * dpr)),
                "w": int(round(geo.width() * dpr)),
                "h": int(round(geo.height() * dpr)),
                "scale": dpr,
                "logical": {
                    "x": int(geo.x()), "y": int(geo.y()),
                    "w": int(geo.width()), "h": int(geo.height()),
                },
                "primary": screen is QGuiApplication.primaryScreen(),
            })
        return monitors

    def _logical_window(self, monitors: list[dict[str, Any]]) -> Rect:
        """覆盖层逻辑几何 = 所有显示器逻辑几何的并集。"""
        if not monitors:
            return Rect(0, 0, 1280, 720)
        left = min(item["logical"]["x"] for item in monitors)
        top = min(item["logical"]["y"] for item in monitors)
        right = max(
            item["logical"]["x"] + item["logical"]["w"] for item in monitors
        )
        bottom = max(
            item["logical"]["y"] + item["logical"]["h"] for item in monitors
        )
        return Rect(int(left), int(top), int(right - left), int(bottom - top))

    def monitor_at(self, point: QPoint | None = None) -> dict[str, Any]:
        """取包含该点（逻辑坐标）的显示器；没给点就用鼠标位置。"""
        screens = QGuiApplication.screens()
        target = point
        if target is None:
            cursor = QGuiApplication.primaryScreen()
            target = cursor.geometry().center() if cursor else QPoint(0, 0)
            try:
                from PySide6.QtGui import QCursor

                target = QCursor.pos()
            except Exception:  # noqa: BLE001 - 无鼠标时用主屏中心
                pass
        screen = QGuiApplication.screenAt(target) or QGuiApplication.primaryScreen()
        for index, item in enumerate(QGuiApplication.screens()):
            if item is screen:
                dpr = float(item.devicePixelRatio() or 1.0)
                geo = item.geometry()
                return {
                    "index": index,
                    "name": item.name() or f"DISPLAY{index + 1}",
                    "x": int(round(geo.x() * dpr)),
                    "y": int(round(geo.y() * dpr)),
                    "w": int(round(geo.width() * dpr)),
                    "h": int(round(geo.height() * dpr)),
                    "scale": dpr,
                    "logical": {
                        "x": int(geo.x()), "y": int(geo.y()),
                        "w": int(geo.width()), "h": int(geo.height()),
                    },
                }
        return {"index": 0, "name": "DISPLAY1", "x": 0, "y": 0,
                "w": 1280, "h": 720, "scale": 1.0,
                "logical": {"x": 0, "y": 0, "w": 1280, "h": 720}}

    # ------------------------------------------------------------------ 抓屏
    def grab(self) -> dict[str, Any]:
        """抓全部显示器拼成的虚拟屏（物理像素）→ 临时 PNG。"""
        import mss

        self._monitors = self._collect_monitors()
        self._window = self._logical_window(self._monitors)
        self._scale = float(self.monitor_at().get("scale") or 1.0)

        started = time.perf_counter()
        try:
            with mss.mss() as sct:
                region = dict(sct.monitors[0])
                shot = sct.grab(region)
                image = Image.frombytes("RGB", shot.size, shot.rgb)
        except Exception as exc:  # noqa: BLE001 - 抓屏失败的合法原因很多
            log.exception("screen grab failed")
            raise BridgeError(
                "ESHOT", "抓屏失败：可能有独占全屏程序或权限限制", str(exc)
            ) from exc

        self._virtual = Rect(
            int(region["left"]), int(region["top"]),
            int(region["width"]), int(region["height"]),
        )
        self._thumb = image.copy()
        self._thumb.thumbnail((1200, 1200), Image.Resampling.BILINEAR)

        target = temp_shot_dir() / f"shot-{int(time.time() * 1000)}.png"
        try:
            image.save(target, format="PNG", compress_level=1)
        except OSError as exc:
            raise BridgeError("EIO", "无法写入临时截图文件", str(exc)) from exc
        self._image_path = target

        # 抓完立刻丢掉全图，只留缩略图：4K 多屏全图 100MB+ 没理由常驻
        full_w, full_h = image.size
        image.close()
        self._base = None

        elapsed = int((time.perf_counter() - started) * 1000)
        log.info(
            "grab %dx%d virtual=%s scale=%.2f ms=%d",
            full_w, full_h, self._virtual.to_wire(), self._scale, elapsed,
        )
        return {
            "imagePath": str(target),
            "imageUrl": target.resolve().as_uri(),
            "imageWidth": full_w,
            "imageHeight": full_h,
            "virtualRect": self._virtual.to_wire(),
            "windowRect": self._window.to_wire(),
            "scale": self._scale,
            "monitors": self._monitors,
        }

    # -------------------------------------------------------------- 换算
    def to_physical(self, selection: dict[str, Any], scale: float | None = None) -> Rect:
        """逻辑 px（覆盖层 CSS px）→ 物理像素（虚拟屏坐标）。

        **全工程只有这一处乘 scale。**
        """
        try:
            x = float(selection.get("x", 0))
            y = float(selection.get("y", 0))
            w = float(selection.get("w", 0))
            h = float(selection.get("h", 0))
        except (TypeError, ValueError) as exc:
            raise BridgeError("EPARAM", "选区坐标不是数字", str(exc)) from exc
        ratio = float(scale if scale is not None else self._scale)
        return Rect(
            x=int(round(x * ratio)) + self._virtual.x,
            y=int(round(y * ratio)) + self._virtual.y,
            w=max(1, int(round(w * ratio))),
            h=max(1, int(round(h * ratio))),
        )

    def monitor_for_rect(self, rect: Rect) -> dict[str, Any]:
        """选区中心所在的显示器（用物理矩形判定）。"""
        center = QPoint(
            int(round((rect.x + rect.w / 2) / max(0.01, self._scale))),
            int(round((rect.y + rect.h / 2) / max(0.01, self._scale))),
        )
        return self.monitor_at(center)

    # --------------------------------------------------------------- 亮度
    def sample_luma(self, rect: Rect) -> float:
        """选区**外侧** 8 点亮度均值（0–1），用于工具条自动反色。

        采样点是选区外扩 18px（物理）的一圈；越界就夹回图像内。
        """
        if self._thumb is None:
            return 0.5
        thumb = self._thumb
        scale = 1.0
        if self._virtual.w:
            scale = thumb.width / float(self._virtual.w)
        # 把物理矩形映射到缩略图坐标
        x = (rect.x - self._virtual.x) * scale
        y = (rect.y - self._virtual.y) * scale
        w = max(1.0, rect.w * scale)
        h = max(1.0, rect.h * scale)
        pad = max(2.0, 18.0 * scale)
        values: list[float] = []
        for unit_x, unit_y in _LUMA_PROBES:
            px = x + w / 2 + unit_x * (w / 2 + pad)
            py = y + h / 2 + unit_y * (h / 2 + pad)
            px = min(max(0.0, px), thumb.width - 1.0)
            py = min(max(0.0, py), thumb.height - 1.0)
            r, g, b = thumb.getpixel((int(px), int(py)))[:3]
            values.append((0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0)
        return round(sum(values) / len(values), 4)

    @staticmethod
    def theme_for_luma(luma: float) -> str:
        """>0.60 用深色玻璃；<0.40 用浅色玻璃；中间调保持不变（空串）。"""
        if luma > 0.60:
            return "dark"
        if luma < 0.40:
            return "light"
        return ""

    # --------------------------------------------------------------- 裁剪
    def crop(self, rect: Rect) -> Image.Image:
        """按物理矩形裁出底图；超出部分用黑边补齐，不让导出失败。"""
        path = self._image_path
        if path is None or not path.exists():
            raise BridgeError("ESHOT", "底图已失效，请重新截图")
        with Image.open(path) as handle:
            handle.load()
            image = handle.convert("RGBA")
        local = (
            rect.x - self._virtual.x,
            rect.y - self._virtual.y,
            rect.x - self._virtual.x + rect.w,
            rect.y - self._virtual.y + rect.h,
        )
        canvas = Image.new("RGBA", (max(1, rect.w), max(1, rect.h)), (0, 0, 0, 255))
        try:
            piece = image.crop(local)
        except (OSError, ValueError):
            piece = None
        if piece is not None:
            # 用 piece 自身 alpha 作 mask：越界处 PIL 补的是 (0,0,0,0)，
            # 直接 paste 会把透明带进导出图；以 alpha 作 mask 保留底层不透明黑。
            canvas.paste(piece, (0, 0), piece)
            piece.close()
        image.close()
        return canvas

    # --------------------------------------------------------------- 清理
    def cleanup(self) -> None:
        """删掉本次会话的临时 PNG（页面已经加载完，删掉不影响显示）。"""
        path, self._image_path = self._image_path, None
        self._thumb = None
        self._base = None
        if not path:
            return
        try:
            path.unlink()
        except OSError:
            pass

    def image_url(self) -> str:
        if not self._image_path:
            return ""
        return self._image_path.resolve().as_uri()
