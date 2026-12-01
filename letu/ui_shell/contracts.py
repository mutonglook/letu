"""乐图 LeTu — 呈现层冻结契约与 v3.0 可测常量。

这一层只被呈现组件与外壳策略读取；业务内核不感知它的存在。
所有数值都是 Windows 逻辑像素，与《界面设计方案 v3.0》保持一致。
"""
from __future__ import annotations

from dataclasses import dataclass

TITLE_H = 38                  # §3.1 标题栏高度
FOOTER_H = 50                 # §3.1 独立底栏高度（旧值 58）
ICON_HIT = (30, 28)           # §8 图标按钮最小命中区
META_GAP = 4                  # §6.6 元信息 4pt 分隔
TOAST_MS = 2000               # §7 轻提示 2 秒消失
EMPTY_ICON = 52               # §3.2 空状态图标
SHADOW_PAD_V3 = 10            # §6.6 自绘阴影透明边
PEAK_ALPHA = 14               # §6.6 阴影峰值 alpha
PILL_RADIUS = 9               # §3.1 底栏胶囊圆角
SYSTEM_WATCH_MS = 2000        # 跟随系统主题轮询间隔


@dataclass(frozen=True)
class ViewerState:
    """标题栏只需要这几种数据，呈现组件不碰业务对象。"""

    filename: str = "乐图"
    count: str = ""
    meta: str = ""
    zoom: str = ""
    loading: bool = False

    def meta_text(self) -> str:
        return "·  解码中…" if self.loading else self.meta


@dataclass(frozen=True)
class GlassPolicy:
    """由设置 + 窗口状态 + 系统能力解析出的四个材质参数。

    glass=False / 最大化 / 系统不支持时全部回落到 v2.5.1 的实色策略。
    """

    acrylic: bool = False
    shadow_pad: int = 0
    peak_alpha: int = 0
    top_highlight: bool = False

    @classmethod
    def from_settings(cls, glass: bool, full: bool = False,
                      capable: bool | None = None) -> "GlassPolicy":
        if not glass or full:
            return cls()
        if capable is None:
            from .. import glass as glass_mod
            capable = glass_mod.system_supports_acrylic()
        if not capable:
            return cls()
        return cls(True, SHADOW_PAD_V3, PEAK_ALPHA, True)

    @property
    def enabled(self) -> bool:
        return self.acrylic and self.shadow_pad > 0


# 冻结契约类型别名：对外暴露的信号集合由 ViewerWindow 持有，这里只记录名字，
# 重做界面时不得新增 / 删除 / 改名（ADR-037）。
REQUEST_SIGNALS = (
    "request_open", "request_settings", "request_edit", "request_ocr",
    "request_translate", "request_info", "request_frames", "request_compare",
    "request_copy", "request_slideshow", "request_capture", "request_pick_text",
    "request_pick_translate", "request_print", "request_wallpaper",
    "request_command", "request_palette",
)


__all__ = [
    "TITLE_H", "FOOTER_H", "ICON_HIT", "META_GAP", "TOAST_MS", "EMPTY_ICON",
    "SHADOW_PAD_V3", "PEAK_ALPHA", "PILL_RADIUS", "SYSTEM_WATCH_MS",
    "ViewerState", "GlassPolicy", "REQUEST_SIGNALS",
]
