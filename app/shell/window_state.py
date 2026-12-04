"""窗口几何存取与跨屏 clamp（arch §2.2 window_state / T05 验收 3）。

只做纯几何计算，不持有窗口引用超过一次调用，方便单测。
"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from app import config
from app.models import RouteGeometry


def default_geometry(route: str) -> RouteGeometry:
    return RouteGeometry.default_for(route)


def min_size(route: str) -> tuple[int, int]:
    if route == "settings":
        return config.SETTINGS_MIN_W, config.SETTINGS_MIN_H
    return config.VIEWER_MIN_W, config.VIEWER_MIN_H


def _available_rect() -> QRect:
    """所有屏幕可用几何的并集（P1-16）。

    副屏放在主屏左侧/上方时合法坐标就是负数；只取 primaryScreen 会把跨屏
    窗口误判成「首次启动」并强行拉回主屏。
    """
    rect = QRect()
    for screen in QGuiApplication.screens():
        rect = rect.united(screen.availableGeometry())
    if rect.isEmpty():
        return QRect(0, 0, 1920, 1080)
    return rect


def clamp(geom: RouteGeometry, route: str = "viewer") -> RouteGeometry:
    """把几何限制在可用屏幕内，避免跨 DPI 恢复时跑到屏幕外。

    `route` 决定最小尺寸：设置页 720×500，看图页 860×560。设置页用
    viewer 的最小值会把 500 高的窗口撑成 560，最大化还原后布局错位。
    """
    available = _available_rect()
    minimum = min_size(route)
    defaults = default_geometry(route)
    # 宽高非法说明没有有效历史，用该路由默认尺寸而不是铺满并集后的整个桌面
    fallback_w = defaults.w if (geom.w or 0) > 0 else available.width()
    fallback_h = defaults.h if (geom.h or 0) > 0 else available.height()
    width = max(minimum[0], min(geom.w or fallback_w, available.width()))
    height = max(minimum[1], min(geom.h or fallback_h, available.height()))

    # P1-16：负坐标是副屏（左/上）合法位置，不再当作无效值。
    # (-1,-1) 是 models.py 约定的「尚未保存过几何」哨兵，仍需居中；
    # 宽高 <=0 同样意味着没有有效历史。最大化标记属于窗口状态，不能丢。
    no_history = (
        (geom.w or 0) <= 0
        or (geom.h or 0) <= 0
        or (geom.x == -1 and geom.y == -1)
    )
    if no_history:
        x = available.x() + (available.width() - width) // 2
        y = available.y() + (available.height() - height) // 2
        return RouteGeometry(
            x=x, y=y, w=width, h=height, maximized=bool(geom.maximized)
        )

    x = geom.x
    y = geom.y
    # 至少保留 120px 可见区域
    if x < available.x() - width + 120:
        x = available.x()
    if y < available.y():
        y = available.y()
    if x > available.right() - 120:
        x = available.right() - width
    if y > available.bottom() - 80:
        y = available.bottom() - height
    return RouteGeometry(x=int(x), y=int(y), w=int(width), h=int(height), maximized=bool(geom.maximized))


def apply_to(window: QWidget, geom: RouteGeometry, route: str = "viewer") -> None:
    """把保存的几何应用到窗口（最大化状态在 show 之后再置）。"""
    safe = clamp(geom, route)
    window.setMinimumSize(*min_size(route))
    window.resize(int(safe.w), int(safe.h))
    window.move(int(safe.x), int(safe.y))


def capture(window: QWidget) -> RouteGeometry:
    """抓取当前几何。最大化时记录还原尺寸与 maximized 标记。"""
    if window.isMaximized():
        normal = window.normalGeometry()
        return RouteGeometry(
            x=int(normal.x()),
            y=int(normal.y()),
            w=int(normal.width()),
            h=int(normal.height()),
            maximized=True,
        )
    frame = window.frameGeometry()
    return RouteGeometry(
        x=int(frame.x()),
        y=int(frame.y()),
        w=int(frame.width()),
        h=int(frame.height()),
        maximized=False,
    )


def with_route(state, route: str, geom: RouteGeometry):
    """返回把某路由几何写回的 WindowState（dataclass 不可变式更新）。"""
    if route == "settings":
        return replace(state, settings=geom)
    return replace(state, viewer=geom)
