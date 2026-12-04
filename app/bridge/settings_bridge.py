"""SettingsBridge：设置页的 13 个方法与 5 条信号（arch §3.3）。

信封、Slot(str, result=str)、snake_case→camelCase 由 `@bridge_method` 统一处理；
本类只做参数拆包 + 调用 SettingsService + 组装返回，不写业务规则。
"""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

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

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _changed_keys(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
        """前后值对比，算出真正变化的设置键（排除只读键与派生字段）。"""
        return [
            key
            for key in config.DEFAULT_SETTINGS
            if key not in config.READONLY_KEYS and after.get(key) != before.get(key)
        ]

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
            "updateLastChecked": self._service.all_values().get("updateLastChecked"),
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
        try:
            applied, effects = self._service.set(key, value, origin)
        except BridgeError as err:
            if err.code in ("EPERM", "EIO", "EACCES"):
                # 写盘/权限类失败：先异步发 applyFailed，再抛出交给统一信封。
                QTimer.singleShot(
                    0,
                    lambda k=key, c=err.code, m=err.message: self.applyFailed.emit(
                        json.dumps(
                            {"key": k, "code": c, "message": m}, ensure_ascii=False
                        )
                    ),
                )
            raise
        self._service.notify_changed([key], origin, effects)
        return {"key": key, "value": applied, "effects": effects}

    @bridge_method()
    def setMany(self, payload: dict[str, Any]) -> dict[str, Any]:
        patch = payload.get("patch") or {}
        if not isinstance(patch, dict):
            raise BridgeError("EPARAM", "patch 必须是对象")
        origin = str(payload.get("origin") or "ui")
        values, effects = self._service.set_many(patch, origin)
        self._service.notify_changed(list(patch.keys()), origin, effects)
        return {"values": values, "effects": effects}

    @bridge_method()
    def reset(self, payload: dict[str, Any]) -> dict[str, Any]:
        scope = str(payload.get("scope") or "all")
        page = payload.get("page")
        origin = str(payload.get("origin") or "ui")
        before = self._service.all_values()
        values, effects = self._service.reset(scope, page)
        changed = self._changed_keys(before, values)
        self._service.notify_changed(changed, origin, effects)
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
        if not isinstance(exts, list) or not exts or not all(
            isinstance(e, str) and e.strip() for e in exts
        ):
            raise BridgeError("EPARAM", "exts 必须是非空字符串数组")
        enable = bool(payload.get("enable", True))
        return self._service.set_default_apps([e.strip() for e in exts], enable)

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
        before = self._service.all_values()
        values, effects = self._service.import_config(source)
        changed = self._changed_keys(before, values)
        origin = str(payload.get("origin") or "ui")
        self._service.notify_changed(changed, origin, effects)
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
