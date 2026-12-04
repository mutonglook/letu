"""全局常量与默认设置。

数值来源：docs/architecture.md §8（令牌）、§8.5（结构尺寸）、§9.3（启动顺序）、
§4.3（39 项设置）；窗口尺寸按主理人本轮拍板（1180×760 / min 860×560）。

本模块不 import 任何 Qt，也不 import 其它 app 模块，保证零依赖可单测。
"""

from __future__ import annotations

APP_NAME = "乐图"
APP_NAME_EN = "Letu"
APP_ID = "Letu.Desktop.3"
ORG_NAME = "Letu"
VERSION = "3.1.0"
BUILD = "20261204"

# ---------------------------------------------------------------- 结构尺寸
TITLEBAR_H = 46
RESIZE_BAND = 6
STAGE_PAD = 34
STAGE_PAD_BOTTOM = 96
TOOLBAR_H = 42
TOOLBAR_BOTTOM = 22
INFO_BAR_H = 64

# 窗口尺寸（arch §8.5 + 本轮拍板）
VIEWER_W, VIEWER_H = 1180, 760
VIEWER_MIN_W, VIEWER_MIN_H = 860, 560
SETTINGS_W, SETTINGS_H = 1080, 740
SETTINGS_MIN_W, SETTINGS_MIN_H = 720, 500

# ---------------------------------------------------------------- 解码
MAX_DECODE_EDGE = 4096      # 单边上限，超出先缩（arch R4 ⑤）
PREVIEW_FACTOR = 1.2        # 预览 maxEdge = 视口 × dpr × 1.2
IMAGE_CACHE_SIZE = 3        # 全图缓存只留 3 张（arch R4 ③）
THUMB_CACHE_SIZE = 500
THUMB_BATCH = 40            # 图库滚动分批 40 个/次
THUMB_DEFAULT_SIZE = 320
DECODE_THREADS = 4

# ---------------------------------------------------------------- 缩放
ZOOM_MIN = 0.05             # 滚轮 / 键盘下限（arch §5.2 Q1）
ZOOM_MAX = 8.0
ZOOM_SLIDER_MIN = 0.25      # 滑杆区间
ZOOM_SLIDER_MAX = 8.0
ZOOM_STEP = 1.1             # +/- 10% 步进
PAGE_ZOOM_MIN = 0.5         # 设置页 DOM 缩放下限 50%
PAGE_ZOOM_MAX = 2.0         # 设置页 DOM 缩放上限 200%
PAGE_ZOOM_STEP = 0.1        # 每次 10%
PAGE_ZOOM_DEFAULT = 1.0     # 100%

# ---------------------------------------------------------------- 闲置
IDLE_MS = 2600
IDLE_FADE_MS = 350
IDLE_THRESHOLD_PX = 2

# ---------------------------------------------------------------- 格式白名单
IMAGE_EXTS = (
    "jpg", "jpeg", "jfif", "png", "webp", "gif", "bmp", "tif", "tiff",
    "heic", "heif", "avif", "ico",
    # P2-07：svg 无解码器，放进白名单只会得到 EDECODE，故不列入。
)
RAW_EXTS = ("cr2", "cr3", "nef", "arw", "dng", "raf", "orf", "rw2", "srw", "pef", "raw")
HEIF_EXTS = ("heic", "heif")
AVIF_EXTS = ("avif",)
PSD_EXTS = ("psd", "psb")

SUPPORTED_EXTS = IMAGE_EXTS + RAW_EXTS + PSD_EXTS

# 空状态格式徽章（顺序与原型一致）
FORMAT_BADGES = ("JPG", "PNG", "WEBP", "HEIC", "AVIF", "TIFF", "RAW", "PSD")

# ---------------------------------------------------------------- 设置枚举
ENUMS: dict[str, list[str]] = {
    "language": ["system", "zh-CN", "zh-TW", "en", "ja"],
    "theme": ["system", "dark", "light"],
    "closeAction": ["quit", "tray", "ask"],
    "canvasBackground": ["black", "charcoal", "dominant"],
    "scaleAlgorithm": ["nearest", "bilinear", "bicubic", "lanczos"],
    "colorManagement": ["off", "display", "srgb", "p3"],
    "doubleClickCanvas": ["toggleFitActual", "fullscreen", "none"],
    "dropBehavior": ["replace", "append", "newWindow"],
    "clickBlankArea": ["none", "backToGallery", "closeImage"],
    "afterShot": ["copy", "save", "both"],
}

# 整数范围（越界 clamp）
INT_RANGES: dict[str, tuple[int, int]] = {
    "overlayOpacity": (20, 100),
    "cacheLimitGB": (1, 100),
    "preloadNeighbors": (0, 10),
}

# 只读键：不参与 values 持久化，由 bridge 实时计算（arch §4.3 #22/#32/#38）
READONLY_KEYS = ("cacheUsageBytes", "assocRegistered", "updateLastChecked")

# 暗色为默认；浅色已完整实现（令牌 + 三页面 + 覆盖层）
THEME_LIGHT_ENABLED = True

# 默认设置：36 个可写键；路径类在 Settings.defaults() 里按用户目录补齐
DEFAULT_SETTINGS: dict[str, object] = {
    # 通用
    "language": "system",
    "theme": "dark",
    "framelessWindow": True,
    "restoreLastSession": True,
    "wheelSwitchImage": True,
    "doubleClickTitlebarMaximize": True,
    "closeAction": "quit",
    # 外观
    "canvasBackground": "black",
    "imageBorder": False,
    "imageRounded": True,
    "autoHideToolbar": True,
    "overlayOpacity": 78,
    "showExifOverlay": True,
    # 图片处理
    "heicEnabled": True,
    "avifEnabled": True,
    "rawEnabled": True,
    "psdFlattened": False,
    "scaleAlgorithm": "lanczos",
    "colorManagement": "display",
    # 性能
    "cacheDir": "",            # 运行时由 paths.cache_dir() 补齐
    "cacheLimitGB": 5,
    "hardwareAcceleration": True,
    "preloadNeighbors": 3,
    # 动作
    "doubleClickCanvas": "toggleFitActual",
    "dropBehavior": "append",
    "clickBlankArea": "none",
    "keyOpen": "Ctrl+O",
    "keyPrevNext": "Left|Right",
    "keyFitWindow": "0",
    "keyScreenshot": "Ctrl+Shift+S",
    # 文件关联
    "explorerContextMenu": True,
    "folderThumbnail": True,
    # 扩展功能
    "screenshotTool": True,
    "afterShot": "copy",
    "screenshotDir": "",       # 运行时由 paths.shot_dir() 补齐
    # 关于
    "experienceProgram": False,
    # 只读键里唯一需要持久化的：上次检查更新时间（由 SettingsService 写，UI 只读）
    "updateLastChecked": None,
}

SCHEMA_VERSION = 1
