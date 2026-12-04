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
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return QRect(0, 0, 1920, 1080)
    return screen.availableGeometry()


def clamp(geom: RouteGeometry, route: str = "viewer") -> RouteGeometry:
    """把几何限制在可用屏幕内，避免跨 DPI 恢复时跑到屏幕外。

    `route` 决定最小尺寸：设置页 720×500，看图页 860×560。设置页用
    viewer 的最小值会把 500 高的窗口撑成 560，最大化还原后布局错位。
    """
    available = _available_rect()
    minimum = min_size(route)
    width = max(minimum[0], min(geom.w or available.width(), available.width()))
    height = max(minimum[1], min(geom.h or available.height(), available.height()))

    if geom.x < 0 or geom.y < 0 or (geom.w or 0) <= 0:
        # 首次启动：居中；最大化标记属于窗口状态，不能在这里丢掉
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
