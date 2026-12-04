"""SettingsBridge：设置页的 13 个方法与 5 条信号（arch §3.3）。

信封、Slot(str, result=str)、snake_case→camelCase 由 `@bridge_method` 统一处理；
本类只做参数拆包 + 调用 SettingsService + 组装返回，不写业务规则。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal

from app import config, logging_setup, paths
from app.bridge.decorator import bridge_method
from app.models import BridgeError, Settings
from app.service.settings_service import HOTKEY_KEYS, SettingsService

log = logging_setup.get_logger("bridge.settings")


class SettingsBridge(QObject):
    """注册名 `py.settings`，只挂在 settings.html 上。"""

    valuesChanged = Signal(str)
    hotkeyRecorded = Signal(str)
    hotkeyRecordFailed = Signal(str)
    cacheChanged = Signal(str)
    applyFailed = Signal(str)

    def __init__(
        self,
        window,
        settings: Settings,
        service: SettingsService,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._window = window
        self._settings = settings
        self._service = service
        self._recording: str | None = None

        service.valuesChanged.connect(self.valuesChanged)
        service.hotkeyRecorded.connect(self.hotkeyRecorded)
        service.hotkeyRecordFailed.connect(self.hotkeyRecordFailed)
        service.cacheChanged.connect(self.cacheChanged)
        service.applyFailed.connect(self.applyFailed)

    # ---------------------------------------------------------------- meta
    def _meta(self) -> dict[str, Any]:
        usage = self._service.cache_usage()
        return {
            "schemaVersion": config.SCHEMA_VERSION,
            "defaults": Settings.default_values(),
            "enums": {key: list(values) for key, values in config.ENUMS.items()},
            "intRanges": {key: list(value) for key, value in config.INT_RANGES.items()},
            "readonlyKeys": list(config.READONLY_KEYS),
            "hotkeyKeys": list(HOTKEY_KEYS),
            "paths": {
                "cacheDir": str(paths.cache_dir()),
                "shotDir": str(paths.shot_dir()),
                "userDataDir": str(paths.user_data_dir()),
                "settingsFile": str(paths.settings_file()),
            },
            "cacheUsageBytes": usage["bytes"],
            "cacheLimitBytes": usage["limitBytes"],
            "assocRegistered": self._service.registered_assocs(),
            "appInfo": {
                "name": config.APP_NAME,
                "version": config.VERSION,
                "build": config.BUILD,
            },
        }

    # -------------------------------------------------------------- methods
    @bridge_method()
    def load(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"values": self._service.all_values(), "meta": self._meta()}

    @bridge_method()
    def set(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = str(payload.get("key") or "")
        value = payload.get("value")
        origin = str(payload.get("origin") or "ui")
        applied, effects = self._service.set(key, value, origin)
        self._service.notify_changed([key], origin)
        return {"key": key, "value": applied, "effects": effects}

    @bridge_method()
    def setMany(self, payload: dict[str, Any]) -> dict[str, Any]:
        patch = payload.get("patch") or {}
        if not isinstance(patch, dict):
            raise BridgeError("EPARAM", "patch 必须是对象")
        values, effects = self._service.set_many(patch, str(payload.get("origin") or "ui"))
        self._service.notify_changed(list(patch.keys()), "ui")
        return {"values": values, "effects": effects}

    @bridge_method()
    def reset(self, payload: dict[str, Any]) -> dict[str, Any]:
        scope = str(payload.get("scope") or "all")
        page = payload.get("page")
        values, effects = self._service.reset(scope, page)
        self._service.notify_changed([], "ui")
        return {"values": values, "effects": effects}

    @bridge_method()
    def pickDirectory(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = str(payload.get("key") or "cacheDir")
        if key not in ("cacheDir", "screenshotDir"):
            raise BridgeError("EPARAM", f"不支持的路径项: {key}")
        current = str(payload.get("current") or self._settings.get(key, ""))
        from PySide6.QtWidgets import QFileDialog

        chosen = QFileDialog.getExistingDirectory(self._window, "选择文件夹", current)
        if not chosen:
            return {"path": None, "value": current}
        applied, effects = self._service.set(key, chosen)
        self._service.notify_changed([key], "ui")
        return {"path": str(applied), "value": str(applied), "effects": effects}

    @bridge_method()
    def getCacheUsage(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._service.cache_usage()

    @bridge_method()
    def clearCache(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._service.clear_cache()

    @bridge_method()
    def setDefaultApps(self, payload: dict[str, Any]) -> dict[str, Any]:
        exts = payload.get("exts")
        if not isinstance(exts, list) or not exts:
            exts = list(payload.get("exts") or [])
        enable = bool(payload.get("enable", True))
        return self._service.set_default_apps([str(e) for e in exts], enable)

    @bridge_method()
    def exportConfig(self, payload: dict[str, Any]) -> dict[str, Any]:
        target = str(payload.get("path") or "")
        if not target:
            from PySide6.QtWidgets import QFileDialog

            suggested = str(paths.user_data_dir() / "letu-settings.json")
            target, _ = QFileDialog.getSaveFileName(
                self._window, "导出配置", suggested, "JSON (*.json)"
            )
            if not target:
                return {"path": None}
        return self._service.export_config(target)

    @bridge_method()
    def importConfig(self, payload: dict[str, Any]) -> dict[str, Any]:
        source = str(payload.get("path") or "")
        if not source:
            from PySide6.QtWidgets import QFileDialog

            source, _ = QFileDialog.getOpenFileName(
                self._window, "导入配置", str(paths.user_data_dir()), "JSON (*.json)"
            )
            if not source:
                return {"values": self._service.all_values(), "effects": []}
        values, effects = self._service.import_config(source)
        self._service.notify_changed([], "ui")
        return {"values": values, "effects": effects}

    @bridge_method()
    def checkUpdate(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = self._service.check_update()
        self._service.notify_changed(["updateLastChecked"], "ui")
        return result

    @bridge_method()
    def beginHotkeyRecord(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = str(payload.get("key") or "")
        if key not in HOTKEY_KEYS:
            raise BridgeError("EPARAM", f"不支持的快捷键项: {key}")
        self._recording = key
        return {"ok": True, "current": str(self._settings.get(key, ""))}

    @bridge_method()
    def cancelHotkeyRecord(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._recording = None
        return {"ok": True}

    # ------------------------------------------------------------ 前端录制
    @bridge_method()
    def recordHotkey(self, payload: dict[str, Any]) -> dict[str, Any]:
        """前端捕获到组合键后回传（beginHotkeyRecord 之后调用）。"""
        key = str(payload.get("key") or self._recording or "")
        combo = str(payload.get("combo") or "")
        if key not in HOTKEY_KEYS:
            raise BridgeError("EPARAM", "没有正在录制的快捷键项")
        self._recording = None
        self._service.record_hotkey(key, combo)
        self._service.notify_changed([key], "ui")
        return {"key": key, "combo": str(self._settings.get(key, ""))}

    @bridge_method()
    def hotkeyLabels(self, payload: dict[str, Any]) -> dict[str, Any]:
        """把 4 个快捷键值转成键帽文本，供页面直接渲染。"""
        return {
            key: self._service.hotkey_label(str(self._settings.get(key, "")))
            for key in HOTKEY_KEYS
        }
