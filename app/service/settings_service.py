"""设置读写、校验、副作用与系统集成（arch §3.3 / §4.3）。

职责边界：
  * `Settings`（app/models.py）只负责「值 + 落盘」，本模块负责**语义**：
    校验、影响面（effects）、只读键的实时值、缓存统计与清理、
    HKCU 文件关联、配置导入导出、快捷键冲突检测。
  * 去抖 300ms 落盘（arch T03 验收 6），退出时 `flush()` 强制写。
  * 所有枚举 / 范围 / 默认值都以 `app/config.py` 为唯一来源，避免前端再抄一遍。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Iterable

from PySide6.QtCore import QObject, QTimer, Signal

from app import config, logging_setup, paths
from app.models import BridgeError, Settings, iso_utc

log = logging_setup.get_logger("service.settings")

SAVE_DEBOUNCE_MS = 300

# 快捷键项（wire 键名）
HOTKEY_KEYS = ("keyOpen", "keyPrevNext", "keyFitWindow", "keyScreenshot")

# 系统保留 / 不允许录制的组合（不区分大小写）
RESERVED_COMBOS = (
    "alt+f4",
    "ctrl+alt+del",
    "ctrl+alt+delete",
    "ctrl+esc",
    "alt+tab",
    "win",
    "f12",
    "ctrl+shift+esc",
)

MODIFIERS = ("ctrl", "shift", "alt", "win")

MODIFIER_LABELS = {
    "ctrl": "Ctrl",
    "shift": "Shift",
    "alt": "Alt",
    "win": "Win",
}

# 影响面：key -> effects（doc §3.3 枚举）
EFFECTS: dict[str, tuple[str, ...]] = {
    "theme": ("theme",),
    "closeAction": ("tray",),
    "keyOpen": ("hotkey",),
    "keyPrevNext": ("hotkey",),
    "keyFitWindow": ("hotkey",),
    "keyScreenshot": ("hotkey",),
    "canvasBackground": ("canvasBg", "viewerReload"),
    "overlayOpacity": ("overlayOpacity", "viewerReload"),
    "autoHideToolbar": ("autoHide", "viewerReload"),
    "afterShot": ("afterShot",),
    "cacheDir": ("cacheDir", "restartHint"),
    "cacheLimitGB": ("cacheDir",),
    "language": ("restartHint",),
    "framelessWindow": ("restartHint",),
    "hardwareAcceleration": ("restartHint",),
    # 其余影响看图页即时表现
    "imageBorder": ("viewerReload",),
    "imageRounded": ("viewerReload",),
    "showExifOverlay": ("viewerReload",),
    "doubleClickCanvas": ("viewerReload",),
    "wheelSwitchImage": ("viewerReload",),
    "preloadNeighbors": ("viewerReload",),
    "dropBehavior": ("viewerReload",),
    "explorerContextMenu": ("tray",),
    "folderThumbnail": ("tray",),
}

# 关联扩展名（arch §4.3 #32 默认值）
ASSOC_EXTS = ("jpg", "png", "webp", "gif", "bmp", "tif", "heic", "avif")
PROG_ID = "Letu3.Image"

# 各设置页的可写键（与 ui/settings/schema.js 的 PAGES 一一对应）。
# 只读键（cacheUsageBytes / assocRegistered / updateLastChecked）不参与重置。
PAGE_KEYS: dict[str, tuple[str, ...]] = {
    "general": (
        "language", "theme", "framelessWindow", "restoreLastSession",
        "wheelSwitchImage", "doubleClickTitlebarMaximize", "closeAction",
    ),
    "look": (
        "canvasBackground", "imageBorder", "imageRounded", "autoHideToolbar",
        "overlayOpacity", "showExifOverlay",
    ),
    "img": (
        "heicEnabled", "avifEnabled", "rawEnabled", "psdFlattened",
        "scaleAlgorithm", "colorManagement",
    ),
    "perf": ("cacheDir", "cacheLimitGB", "hardwareAcceleration", "preloadNeighbors"),
    "act": (
        "doubleClickCanvas", "dropBehavior", "clickBlankArea", "keyOpen",
        "keyPrevNext", "keyFitWindow", "keyScreenshot",
    ),
    "link": ("explorerContextMenu", "folderThumbnail"),
    "ext": ("screenshotTool", "afterShot", "screenshotDir"),
    "about": ("experienceProgram",),
}

# 缓存占用统计节流窗口（秒）：all_values()/notify_changed() 高频调用，
# 2 秒内复用上次结果，避免每次都同步 os.walk 磁盘（P1-4）。
CACHE_USAGE_TTL = 2.0


# --------------------------------------------------------------------- helpers
def _walk_files(root: Path) -> Iterable[Path]:
    if not root.exists():
        return []
    found: list[Path] = []
    for current, _dirs, files in os.walk(root):
        for name in files:
            found.append(Path(current) / name)
    return found


def dir_usage(root: Path) -> dict[str, int]:
    """统计目录体积与文件数（失败项跳过，不让统计把设置页拖死）。"""
    total = 0
    count = 0
    for item in _walk_files(root):
        try:
            total += item.stat().st_size
            count += 1
        except OSError:
            continue
    return {"bytes": int(total), "count": int(count)}


def normalize_combo(combo: str) -> str:
    """把用户按出来的组合键规范化：修饰键顺序固定、主键大写。"""
    parts = [p.strip() for p in str(combo or "").split("+") if p.strip()]
    mods: list[str] = []
    main = ""
    for part in parts:
        low = part.lower()
        if low in MODIFIERS:
            if low not in mods:
                mods.append(low)
        else:
            main = part
    if not main:
        return ""
    mods.sort(key=MODIFIERS.index)
    if len(main) == 1:
        main = main.upper()
    elif main.lower() in ("left", "right", "up", "down", "home", "end", "space",
                          "escape", "esc", "tab", "enter", "return", "backspace",
                          "delete", "insert", "pageup", "pagedown"):
        main = main[:1].upper() + main[1:].lower()
        if main == "Esc":
            main = "Esc"
    return "+".join([MODIFIER_LABELS[m] for m in mods] + [main])


def combo_tokens(combo: str) -> list[str]:
    """`Left|Right` 这种多组合值拆成单个组合。"""
    if "|" in str(combo):
        return [normalize_combo(part) for part in str(combo).split("|") if part.strip()]
    normalized = normalize_combo(combo)
    return [normalized] if normalized else []


def _same_combo(a: str, b: str) -> bool:
    return a.strip().lower() == b.strip().lower()


class SettingsService(QObject):
    """设置的业务层。UI 只跟它打交道，不直接碰 Settings。"""

    valuesChanged = Signal(str)      # {values, changedKeys, origin}
    hotkeyRecorded = Signal(str)     # {key, combo}
    hotkeyRecordFailed = Signal(str)  # {key, reason, combo}
    cacheChanged = Signal(str)       # {bytes, count}
    applyFailed = Signal(str)        # {key, code, message}

    def __init__(self, settings: Settings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self.flush)
        # 缓存占用统计节流：root -> (monotonic 时间戳, usage)
        self._usage_cache: dict[str, tuple[float, dict[str, int]]] = {}
        # 上一次 reset 实际改动的键，供 bridge 广播 changedKeys（P1-1）。
        self.last_reset_keys: list[str] = []
        # 启动时应用持久化下来的缓存目录，避免 set 之外的地方读到默认路径。
        initial_cache = str(self._settings.get("cacheDir") or "").strip()
        if initial_cache:
            paths.set_cache_dir_override(initial_cache)

    # -------------------------------------------------------------- 缓存统计
    def _cached_dir_usage(self, root: Path) -> dict[str, int]:
        """2 秒内复用上次的目录统计结果，避免高频 all_values() 反复 os.walk。"""
        key = str(root)
        now = time.monotonic()
        cached = self._usage_cache.get(key)
        if cached is not None and now - cached[0] < CACHE_USAGE_TTL:
            return dict(cached[1])
        usage = dir_usage(root)
        self._usage_cache[key] = (now, usage)
        return usage

    def _invalidate_usage_cache(self) -> None:
        self._usage_cache.clear()

    # ------------------------------------------------------------------ 值
    def all_values(self) -> dict[str, Any]:
        """可写值 + 只读键的实时值（前端统一读 values）。"""
        values = dict(self._settings.values)
        usage = self._cached_dir_usage(paths.cache_dir())
        values["cacheUsageBytes"] = usage["bytes"]
        values["assocRegistered"] = self.registered_assocs()
        values.setdefault("updateLastChecked", None)
        return values

    def get(self, key: str) -> Any:
        return self._settings.get(key)

    def set(self, key: str, value: Any, origin: str = "ui") -> tuple[Any, list[str]]:
        """写一项：校验 → 落盘（去抖）→ 返回 (新值, effects)。"""
        if key in config.READONLY_KEYS:
            raise BridgeError("EPARAM", "该项为只读")
        if key not in config.DEFAULT_SETTINGS:
            raise BridgeError("EPARAM", f"未知设置项: {key}")

        if key in HOTKEY_KEYS:
            self.validate_combo(key, str(value))
            value = str(value).strip()
        elif key == "cacheDir":
            value = self._validate_directory(str(value), create=False)
        elif key == "screenshotDir":
            value = self._validate_directory(str(value), create=True)

        previous = self._settings.get(key)
        applied = self._settings.set(key, value)

        if key == "cacheDir":
            # 让 paths.cache_dir()/thumb_dir() 真正指向新目录（P1-4）
            paths.set_cache_dir_override(str(applied or ""))
            self._invalidate_usage_cache()
        elif key == "cacheLimitGB":
            self._invalidate_usage_cache()

        effects = list(EFFECTS.get(key, ("viewerReload",)))
        self._save_timer.start(SAVE_DEBOUNCE_MS)
        log.info("set %s=%r (was %r) origin=%s effects=%s", key, applied, previous, origin, effects)
        return applied, effects

    def set_many(self, patch: dict[str, Any], origin: str = "ui") -> tuple[dict[str, Any], list[str]]:
        effects: list[str] = []
        changed: list[str] = []
        for key, value in (patch or {}).items():
            try:
                _applied, item_effects = self.set(key, value, origin)
            except BridgeError as err:
                log.warning("setMany skip %s: %s", key, err.message)
                continue
            changed.append(key)
            for effect in item_effects:
                if effect not in effects:
                    effects.append(effect)
        return self.all_values(), effects

    def reset(
        self,
        scope: str = "all",
        page: str | None = None,
        *,
        with_keys: bool = False,
    ) -> tuple[dict[str, Any], list[str]] | tuple[dict[str, Any], list[str], list[str]]:
        """恢复默认。scope="all" 全量；scope="page" 只重置指定页的键。

        默认仍返回 (values, effects) 保持向后兼容。本次**实际被改动**的键写入
        `self.last_reset_keys`；bridge 也可传 `with_keys=True` 直接拿到第三项
        作为 changedKeys 广播（P1-1）。
        """
        defaults = Settings.default_values()
        scope_text = str(scope or "all").strip().lower()
        if scope_text == "all":
            keys = [k for k in config.DEFAULT_SETTINGS if k not in config.READONLY_KEYS]
        elif scope_text == "page":
            # page 可以是 schema.js 的页 id，也兼容前端直接传键白名单
            if isinstance(page, (list, tuple, set)):
                page_keys = tuple(str(k) for k in page)
            else:
                page_name = str(page or "").strip()
                page_keys = PAGE_KEYS.get(page_name, ())
                if not page_keys:
                    raise BridgeError("EPARAM", f"未知设置页: {page_name}")
            keys = [
                k for k in page_keys
                if k in config.DEFAULT_SETTINGS and k not in config.READONLY_KEYS
            ]
        else:
            raise BridgeError("EPARAM", f"未知的恢复默认范围: {scope}")

        changed: list[str] = []
        effects: list[str] = []
        for key in keys:
            if key not in defaults:
                continue
            applied = defaults[key]
            if self._settings.get(key) == applied:
                continue
            self._settings.values[key] = applied
            changed.append(key)
            if key == "cacheDir":
                paths.set_cache_dir_override(str(applied or ""))
            for effect in EFFECTS.get(key, ("viewerReload",)):
                if effect not in effects:
                    effects.append(effect)
        if "cacheDir" in changed:
            self._invalidate_usage_cache()
        self.last_reset_keys = changed
        log.info(
            "reset settings scope=%s page=%s targeted=%d changed=%d keys=%s",
            scope, page, len(keys), len(changed), changed,
        )
        self._save_timer.start(SAVE_DEBOUNCE_MS)
        values = self.all_values()
        if with_keys:
            return values, effects, changed
        return values, effects

    # -------------------------------------------------------------- 落盘/广播
    def flush(self) -> None:
        if self._save_timer.isActive():
            self._save_timer.stop()
        try:
            self._settings.save()
            log.info("settings.json flushed")
        except OSError:
            log.exception("settings.json write failed")

    def notify_changed(
        self,
        changed: list[str],
        origin: str = "ui",
        effects: list[str] | None = None,
    ) -> None:
        """广播设置变更。effects 为新增 wire 字段（只增不改，旧前端忽略即可）。"""
        self.valuesChanged.emit(
            json.dumps(
                {
                    "values": self.all_values(),
                    "changedKeys": list(changed),
                    "origin": origin,
                    "effects": list(effects or []),
                },
                ensure_ascii=False,
            )
        )

    # ------------------------------------------------------------------ 路径
    def _validate_directory(self, value: str, create: bool) -> str:
        target = str(value or "").strip()
        if not target:
            raise BridgeError("EPARAM", "路径不能为空")
        path = Path(target)
        if not path.exists():
            if not create:
                raise BridgeError("ENOENT", "目录不存在")
            try:
                path.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise BridgeError("EPERM", "无法创建目录", str(exc)) from exc
        if not path.is_dir():
            raise BridgeError("EPARAM", "不是目录")
        if not os.access(path, os.W_OK):
            raise BridgeError("EPERM", "目录不可写")
        return str(path)

    # ------------------------------------------------------------------ 缓存
    def cache_usage(self) -> dict[str, Any]:
        usage = self._cached_dir_usage(paths.cache_dir())
        limit = int(self._settings.get("cacheLimitGB", 5) or 5) * 1024 * 1024 * 1024
        return {"bytes": usage["bytes"], "count": usage["count"], "limitBytes": limit}

    def clear_cache(self) -> dict[str, Any]:
        """一次遍历完成统计与删除；thumbs 子目录的字节数同样计入 freedBytes。"""
        roots: list[Path] = []
        cache = paths.cache_dir()
        thumbs = paths.thumb_dir()
        roots.append(cache)
        if thumbs != cache and not thumbs.is_relative_to(cache):
            roots.append(thumbs)

        freed = 0
        seen: set[Path] = set()
        for root in roots:
            for item in _walk_files(root):
                try:
                    identity = item.resolve()
                except OSError:
                    identity = item
                if identity in seen:
                    continue
                seen.add(identity)
                try:
                    size = item.stat().st_size
                    item.unlink()
                    freed += size
                except OSError:
                    continue
        # 目录本身保留；统计缓存已失效，下面的 cache_usage() 会重新 os.walk
        self._invalidate_usage_cache()
        after = self.cache_usage()
        log.info("cache cleared freed=%d bytes=%d count=%d", freed, after["bytes"], after["count"])
        self.cacheChanged.emit(
            json.dumps({"bytes": after["bytes"], "count": after["count"]}, ensure_ascii=False)
        )
        return {"freedBytes": int(freed), "bytes": after["bytes"], "count": after["count"]}

    # ------------------------------------------------------------ 默认应用
    def registered_assocs(self) -> list[str]:
        if sys.platform != "win32":
            return []
        try:
            import winreg
        except ImportError:  # pragma: no cover - 非 Windows
            return []

        registered: list[str] = []
        for ext in ASSOC_EXTS:
            key_path = rf"Software\Classes\.{ext}\OpenWithProgids"
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as handle:
                    winreg.QueryValueEx(handle, PROG_ID)
                    registered.append(ext)
            except OSError:
                continue
        return registered

    def set_default_apps(self, exts: list[str], enable: bool) -> dict[str, Any]:
        targets = [str(e).lower().lstrip(".") for e in (exts or ASSOC_EXTS) if e]
        if sys.platform != "win32":
            raise BridgeError("EUNSUPPORTED", "仅支持 Windows")

        try:
            import winreg
        except ImportError as exc:  # pragma: no cover
            raise BridgeError("EUNSUPPORTED", "仅支持 Windows", str(exc)) from exc

        exe = sys.executable
        # frozen（PyInstaller）态 app_root()=_MEIPASS 下并无 main.py，附加该参数只会
        # 让 exe 启动时把不存在的脚本当路径扫一遍；直接让 exe 接 "%1" 即可（v3.1.1）。
        if getattr(sys, "frozen", False):
            command = f'"{exe}" "%1"'
        else:
            script = paths.app_root() / "main.py"
            command = f'"{exe}" "{script}" "%1"'
        try:
            if enable:
                prog = rf"Software\Classes\{PROG_ID}"
                with winreg.CreateKeyEx(
                    winreg.HKEY_CURRENT_USER, rf"{prog}\shell\open\command", 0, winreg.KEY_WRITE
                ) as handle:
                    winreg.SetValueEx(handle, "", 0, winreg.REG_SZ, command)
                with winreg.CreateKeyEx(
                    winreg.HKEY_CURRENT_USER, rf"{prog}\DefaultIcon", 0, winreg.KEY_WRITE
                ) as handle:
                    winreg.SetValueEx(handle, "", 0, winreg.REG_SZ, f"{exe},0")
                with winreg.CreateKeyEx(
                    winreg.HKEY_CURRENT_USER, prog, 0, winreg.KEY_WRITE
                ) as handle:
                    winreg.SetValueEx(handle, "", 0, winreg.REG_SZ, "乐图图片")

                for ext in targets:
                    key_path = rf"Software\Classes\.{ext}\OpenWithProgids"
                    with winreg.CreateKeyEx(
                        winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE
                    ) as handle:
                        winreg.SetValueEx(handle, PROG_ID, 0, winreg.REG_NONE, b"")
            else:
                for ext in targets:
                    key_path = rf"Software\Classes\.{ext}\OpenWithProgids"
                    try:
                        with winreg.OpenKey(
                            winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE
                        ) as handle:
                            winreg.DeleteValue(handle, PROG_ID)
                    except OSError:
                        continue
        except OSError as exc:
            raise BridgeError("EPERM", "写入注册表失败", str(exc)) from exc

        registered = self.registered_assocs()
        log.info("default apps enable=%s registered=%s", enable, registered)
        return {"ok": True, "registered": registered, "needElevation": False}

    # ------------------------------------------------------------ 配置导入导出
    def export_config(self, target: str) -> dict[str, Any]:
        path = Path(str(target))
        if path.suffix.lower() != ".json":
            path = path.with_suffix(".json")
        payload = {
            "app": config.APP_NAME_EN,
            "version": config.VERSION,
            "schemaVersion": config.SCHEMA_VERSION,
            "exportedAt": iso_utc(time.time()),
            "values": {
                k: v for k, v in self._settings.values.items() if k not in config.READONLY_KEYS
            },
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError as exc:
            raise BridgeError("EIO", "导出失败", str(exc)) from exc
        return {"path": str(path)}

    def import_config(self, source: str) -> tuple[dict[str, Any], list[str]]:
        path = Path(str(source))
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise BridgeError("EIO", "读取配置失败", str(exc)) from exc
        values = data.get("values") if isinstance(data, dict) else None
        if not isinstance(values, dict):
            raise BridgeError("EPARAM", "不是有效的配置文件")
        # 版本 / 应用名不匹配直接拒绝，避免跨版本配置污染（P2-06）
        raw_version = data.get("schemaVersion")
        try:
            version = int(raw_version)
        except (TypeError, ValueError, OverflowError):
            raise BridgeError("EPARAM", "配置文件版本无效") from None
        if version != config.SCHEMA_VERSION:
            raise BridgeError(
                "EPARAM",
                f"配置文件版本不兼容（需要 {config.SCHEMA_VERSION}，实际 {version}）",
            )
        app_name = str(data.get("app") or "").strip()
        if app_name and app_name not in (config.APP_NAME_EN, config.APP_NAME):
            raise BridgeError("EPARAM", "配置文件不属于本应用")
        return self.set_many({k: v for k, v in values.items() if k in config.DEFAULT_SETTINGS}, "ui")

    # ------------------------------------------------------------ 更新检查
    def check_update(self) -> dict[str, Any]:
        checked_at = iso_utc(time.time())
        self._settings.values["updateLastChecked"] = checked_at
        self._save_timer.start(SAVE_DEBOUNCE_MS)
        log.info("update check: current=%s latest=%s", config.VERSION, config.VERSION)
        # v1 无更新通道：固定返回无更新 + 记录时间（arch T03 验收）
        return {"hasUpdate": False, "latest": config.VERSION, "checkedAt": checked_at}

    # ------------------------------------------------------------ 快捷键
    def validate_combo(self, key: str, combo: str) -> None:
        """校验录制的组合键；冲突/保留组合直接抛错。"""
        text = str(combo or "").strip()
        if not text:
            raise BridgeError("EPARAM", "组合键不能为空")

        tokens = combo_tokens(text)
        if not tokens:
            raise BridgeError("EPARAM", "组合键不合法")

        for token in tokens:
            low = token.lower()
            if low in RESERVED_COMBOS:
                raise BridgeError("EUNSUPPORTED", f"{token} 是系统保留快捷键")

        for other in HOTKEY_KEYS:
            if other == key:
                continue
            others = [t.lower() for t in combo_tokens(str(self._settings.get(other, "")))]
            for token in tokens:
                if token.lower() in others:
                    label = {
                        "keyOpen": "打开图片",
                        "keyPrevNext": "上一张 / 下一张",
                        "keyFitWindow": "适应窗口",
                        "keyScreenshot": "截图标注",
                    }.get(other, other)
                    raise BridgeError("ECONFLICT", f"该快捷键已被「{label}」占用")

    def record_hotkey(self, key: str, combo: str) -> None:
        """由桥调用：成功发 hotkeyRecorded，失败发 hotkeyRecordFailed 并抛出。"""
        try:
            self.validate_combo(key, combo)
        except BridgeError as err:
            reason = "conflict" if err.code == "ECONFLICT" else "reserved"
            self.hotkeyRecordFailed.emit(
                json.dumps({"key": key, "reason": reason, "combo": str(combo)}, ensure_ascii=False)
            )
            raise
        applied, _effects = self.set(key, combo, "ui")
        self.hotkeyRecorded.emit(
            json.dumps({"key": key, "combo": str(applied)}, ensure_ascii=False)
        )

    def hotkey_label(self, combo: str) -> list[str]:
        """`Ctrl+O` → ['Ctrl','O']；`Left|Right` → ['←','→']。"""
        arrow = {
            "left": "←",
            "right": "→",
            "up": "↑",
            "down": "↓",
            "space": "Space",
            "esc": "Esc",
            "escape": "Esc",
        }
        labels: list[str] = []
        for token in str(combo or "").split("|"):
            parts = [p.strip() for p in token.split("+") if p.strip()]
            if not parts:
                continue
            mapped = []
            for part in parts:
                fixed = MODIFIER_LABELS.get(part.lower(), part)
                mapped.append(arrow.get(fixed.lower(), fixed))
            labels.append("+".join(mapped))
        return labels
