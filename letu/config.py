"""乐图 LeTu — 配置、路径与全局常量。

设计要点：
- 配置只有一个 JSON 文件，字段缺失自动回填默认值（向前兼容，升级不炸配置）。
- 用户数据（配置/图库/缓存/日志）统一放 %APPDATA%\\LeTu，安装目录保持只读，
  这样免安装绿色版也能正常跑。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass, field, asdict
from pathlib import Path

APP_NAME = "乐图"
APP_ID = "LeTu"
APP_VERSION = "2.6.1"
APP_SLOGAN = "看得清每一张图，截图与翻译随手就来"


def app_home() -> Path:
    """程序所在目录（源码模式为项目根，打包后为 exe 所在目录）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """用户数据目录。模块导入时就会调用，权限异常绝不能让程序起不来。"""
    root = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")) / APP_ID
    try:
        root.mkdir(parents=True, exist_ok=True)
        return root
    except Exception:
        pass
    fallback = Path(tempfile.gettempdir()) / APP_ID
    try:
        fallback.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return fallback


def sub_dir(name: str) -> Path:
    p = data_dir() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_pictures_dir() -> Path:
    pics = Path.home() / "Pictures"
    target = (pics if pics.exists() else Path.home()) / "乐图截图"
    return target


CONFIG_FILE = data_dir() / "settings.json"
LIBRARY_DB = data_dir() / "library.db"

# v2.6.0：更新器数据全部落在 %APPDATA%\LeTu\，不写系统目录、不需要管理员权限。
# 占位地址不可达时按"离线"静默处理；发布前由运维改为真实静态 manifest 地址。
DEFAULT_UPDATE_URL = "https://example.invalid/letu/update.json"
UPDATES_DIR = data_dir() / "updates"
DOWNLOADS_DIR = UPDATES_DIR / "downloads"
STAGING_DIR = UPDATES_DIR / "staging"
BACKUP_ROOT = UPDATES_DIR / "backup"
APPLY_PLAN = UPDATES_DIR / "apply_plan.json"
APPLY_RESULT = UPDATES_DIR / "apply_result.json"
UPDATE_LOG = data_dir() / "update.log"

# 全局快捷键默认值（Win32 RegisterHotKey 语法：Ctrl/Alt/Shift/Win + 键）
DEFAULT_HOTKEYS = {
    "capture_region": "Ctrl+Alt+A",
    "capture_window": "Ctrl+Alt+W",
    "capture_full": "Ctrl+Alt+F",
    "capture_scroll": "Ctrl+Alt+S",
    "capture_delay": "Ctrl+Alt+D",
    "capture_record": "Ctrl+Alt+R",
    "ocr_screen": "Ctrl+Alt+O",
    "translate_screen": "Ctrl+Alt+T",
    "translate_selection": "Ctrl+Alt+C",
    "speak_selection": "Ctrl+Alt+Y",
    "lookup_selection": "Ctrl+Alt+Q",
    "translate_doc": "Ctrl+Alt+B",
    "quick_view": "Ctrl+Alt+V",
    "pin_clipboard": "Ctrl+Alt+P",
    "color_picker": "Ctrl+Alt+E",
    "show_main": "Ctrl+Alt+L",
}

# 窗口内快捷键（QShortcut，只在乐图窗口前台时生效）。
# 和上面的全局 RegisterHotKey 分开存：全局组合必须是"修饰键 + 键"，窗口内
# 允许 Left / Space / F5 这样的单键。改键后QShortcut、菜单、命令面板一起刷新。
DEFAULT_WINDOW_HOTKEYS = {
    "prev_image": "Left",
    "next_image": "Right",
    "next_image_alt": "Space",
    "open_image": "Ctrl+O",
    "fit": "Ctrl+0",
    "actual_size": "Ctrl+1",
    "zoom_in": "Ctrl++",
    "zoom_out": "Ctrl+-",
    "rotate": "Ctrl+R",
    "copy_image": "Ctrl+C",
    "print": "Ctrl+P",
    "fit_window": "Ctrl+Shift+F",
    "slideshow": "F5",
    "fullscreen": "F11",
    "command_palette": "Ctrl+K",
    "edit": "Ctrl+E",
    "settings": "Ctrl+,",
    "save_as": "Ctrl+S",
}

WINDOW_HOTKEY_LABELS = {
    "prev_image": "上一张 / 上一页",
    "next_image": "下一张 / 下一页",
    "next_image_alt": "下一张（空格）",
    "open_image": "打开图片",
    "fit": "适应窗口",
    "actual_size": "实际大小 100%",
    "zoom_in": "放大",
    "zoom_out": "缩小",
    "rotate": "顺时针旋转 90°",
    "copy_image": "复制图片",
    "print": "打印",
    "fit_window": "窗口适应图片",
    "slideshow": "幻灯片",
    "fullscreen": "全屏",
    "command_palette": "命令面板",
    "edit": "标记 / 裁剪 / 调色",
    "settings": "设置",
    "save_as": "图片另存为",
}

WINDOW_HOTKEY_GROUPS = [
    ("看图", ["prev_image", "next_image", "next_image_alt", "fit", "actual_size",
              "zoom_in", "zoom_out", "rotate", "slideshow", "fullscreen"]),
    ("文件与系统", ["open_image", "copy_image", "print", "save_as", "edit",
                    "command_palette", "settings"]),
]

# 界面里显示的名字（顺序即界面顺序）
HOTKEY_LABELS = {
    "capture_region": "区域截图",
    "capture_window": "窗口截图",
    "capture_full": "全屏截图",
    "capture_delay": "延时截图",
    "capture_scroll": "滚动长截图",
    "capture_record": "录屏 / GIF",
    "ocr_screen": "文字识别",
    "translate_screen": "截图翻译",
    "translate_selection": "划词翻译",
    "speak_selection": "朗读选中文字",
    "lookup_selection": "查词典",
    "translate_doc": "文档翻译",
    "quick_view": "打开看图窗口",
    "pin_clipboard": "贴图钉屏",
    "color_picker": "取色器",
    "show_main": "呼出主窗口",
}

# 文字化设置页里的分组（只是排版用，不影响存储）
HOTKEY_GROUPS = [
    ("看图", ["quick_view", "show_main"]),
    ("截图", ["capture_region", "capture_window", "capture_full",
              "capture_delay", "capture_scroll", "capture_record",
              "pin_clipboard", "color_picker"]),
    ("识别与翻译", ["ocr_screen", "translate_screen", "translate_selection",
                    "speak_selection", "lookup_selection", "translate_doc"]),
]


def _same_type(default, value) -> bool:
    """配置字段类型守卫：JSON 合法但字段类型错了也要能安全启动。"""
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        return isinstance(value, int) and not isinstance(value, bool)
    if isinstance(default, float):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if isinstance(default, str):
        return isinstance(value, str)
    if isinstance(default, (list, dict)):
        return isinstance(value, type(default))
    return False


@dataclass
class Settings:
    save_dir: str = field(default_factory=lambda: str(default_pictures_dir()))
    theme: str = "light"            # light | dark | system（老值 light/dark 平滑兼容）
    autostart: bool = False         # 开机自启动（写 HKCU Run）
    default_viewer: bool = False     # 是否已注册为图片打开方式
    last_image: str = ""            # 上次看的图，下次启动自动打开
    auto_copy: bool = True          # 截完自动进剪贴板
    auto_save: bool = True          # 截完自动落盘
    after_capture: str = "editor"   # editor | copy | save | pin
    play_sound: bool = False
    image_bg: str = "#202124"       # 看图背景（旧字段，保留兼容）
    slideshow_interval: int = 3     # 秒
    thumb_size: int = 132
    keep_history: int = 200         # 截图历史保留条数
    speak_rate: int = 0             # 朗读语速 -10..10
    speak_volume: int = 100         # 朗读音量 0..100
    speak_engine: str = "auto"      # auto / neural（在线真人感）/ sapi（离线）
    # v2.6.0：磨玻璃 + 窗口阴影总开关。开 = DWM 亚克力 + 自绘淡阴影 + 顶部高光；
    # 关 = v2.5.1 实色细边框。老配置里 glass=false 的用户升级后天然是实色。
    glass: bool = True
    # v2.6.0：静态 manifest 更新源。老配置缺这段时 load() 自动填默认值；
    # 任何字段类型错误都被 _same_type 挡回默认，URL 为空时用 DEFAULT_UPDATE_URL。
    update: dict = field(default_factory=lambda: {
        "enabled": True,
        "url": "",
        "last_check": "",
        "skip_version": "",
        "defer_until": "",
        "timeout": 8,
        "check_interval_hours": 24,
        "startup_delay_seconds": 30,
    })
    hotkeys: dict = field(default_factory=lambda: dict(DEFAULT_HOTKEYS))
    # v2.5.2：窗口内快捷键独立持久化，重启后仍生效
    window_hotkeys: dict = field(
        default_factory=lambda: dict(DEFAULT_WINDOW_HOTKEYS))
    hotkeys_enabled: bool = True
    translate: dict = field(default_factory=lambda: {
        "engine": "google_web",
        "source": "auto",
        "target": "zh-CN",
        "glossary": True,
        "qcloud_secret_id": "",
        "qcloud_secret_key": "",
        "qcloud_region": "ap-guangzhou",
        "baidu_appid": "",
        "baidu_key": "",
        "deepl_key": "",
        "timeout": 12,
    })
    ocr: dict = field(default_factory=lambda: {
        "engine": "auto",
        "lang": "ch",
        "box_merge": True,
    })
    viewer: dict = field(default_factory=lambda: {
        "smooth": True,
        "loop_slideshow": True,
        "remember_zoom": False,
        # v2.4：取消"缩放时窗口跟着图片一起变"。改为打开图片时窗口一次性自适应，
        # 以及拖动边框改窗口大小时图片自动重新适应。
        "fit_window_on_open": True,
        "auto_fit_on_resize": True,
        "auto_resize": False,       # 旧字段，保留兼容但不再生效
        "double_click_fit": True,   # 旧字段，保留兼容（双击语义已改为全屏/1:1）
        "restore_last": True,
    })
    external: dict = field(default_factory=lambda: {
        "oda_converter": "",
        "libredwg": "",
        "ghostscript": "",
        "uniconvertor": "",
    })
    recent_dirs: list = field(default_factory=list)
    # v2.5 命令面板的「最近使用」：只存命令 id，最多 8 条
    recent_commands: list = field(default_factory=list)
    window_geometry: str = ""
    first_run: bool = True

    # ---------- 持久化 ----------
    @classmethod
    def load(cls) -> "Settings":
        cfg = cls()
        try:
            if CONFIG_FILE.exists():
                raw = json.loads(CONFIG_FILE.read_text("utf-8"))
                for key, value in raw.items():
                    if not hasattr(cfg, key):
                        continue
                    cur = getattr(cfg, key)
                    if isinstance(cur, dict):
                        # 配置被手工改坏 / 旧版残留 / 写盘截断成别的类型时，
                        # 保留默认值，别把 str 塞进 dict 让启动时 .get() 崩掉。
                        if not isinstance(value, dict):
                            continue
                        merged = dict(cur)
                        for k, v in value.items():
                            default = cur.get(k)
                            if default is None or _same_type(default, v):
                                merged[k] = v
                        setattr(cfg, key, merged)
                    elif _same_type(cur, value):
                        setattr(cfg, key, value)
        except Exception:
            # 配置损坏时回落到默认值，绝不因为读配置失败导致软件起不来
            pass
        return cfg

    def save(self) -> None:
        try:
            CONFIG_FILE.write_text(
                json.dumps(asdict(self), ensure_ascii=False, indent=2), "utf-8"
            )
        except Exception:
            pass

    def remember_dir(self, path: str | Path) -> None:
        p = str(Path(path))
        self.recent_dirs = ([p] + [d for d in self.recent_dirs if d != p])[:12]


settings = Settings.load()
