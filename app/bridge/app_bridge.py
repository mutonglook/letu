"""AppBridge：窗口控制、路由、对话框、剪贴板、日志（arch §3.1）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

from PySide6.QtCore import QObject, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QPalette
from PySide6.QtWidgets import QFileDialog, QMessageBox

from app import config, logging_setup, paths
from app.bridge.decorator import bridge_method
from app.models import BridgeError, Settings

log = logging_setup.get_logger("bridge.app")

IMAGE_FILTER = (
    "图片 ("
    "*.jpg *.jpeg *.jfif *.png *.webp *.gif *.bmp *.tif *.tiff "
    "*.heic *.heif *.avif *.svg *.psd *.cr2 *.cr3 *.nef *.arw *.dng *.raf *.orf *.rw2"
    ")"
)
ALL_FILTER = "所有文件 (*.*)"


def resolve_theme(value: str) -> str:
    """把 `system/dark/light` 解析成页面真正要用的 `dark/light`。

    Windows 读 AppsUseLightTheme（跟随系统主题），其它系统 / 读不到时
    用 Qt 窗口背景亮度兜底。任何异常都回落 dark，绝不把前端带崩。
    """
    theme = str(value or "system")
    if theme in ("dark", "light"):
        return theme
    if sys.platform == "win32":
        try:  # winreg 只在 Windows 存在，必须放在函数内
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                raw, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(raw) else "dark"
        except Exception:  # noqa: BLE001 - 注册表读不到就走 Qt 兜底
            pass
    try:
        palette = QGuiApplication.palette()
        return "light" if palette.color(QPalette.ColorRole.Window).lightness() > 127 else "dark"
    except Exception:  # noqa: BLE001
        return "dark"


class AppBridge(QObject):
    """一个页面一份实例（viewer / settings 各一个）。"""

    ready = Signal(str)
    windowStateChanged = Signal(str)
    themeChanged = Signal(str)
    dprChanged = Signal(str)
    filesDropped = Signal(str)
    dragState = Signal(str)
    routeChanged = Signal(str)
    toast = Signal(str)
    closeRequested = Signal(str)
    settingsChanged = Signal(str)

    def __init__(self, window, host, settings: Settings, route: str, parent=None) -> None:
        super().__init__(parent)
        self._window = window
        self._host = host
        self._settings = settings
        self._route = route
        self._page = "general"   # 设置页当前子页（getEnvInfo 回给前端做首屏定位）
        self._drop_serial = 0

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _emit(signal, payload: dict[str, Any]) -> None:
        signal.emit(json.dumps(payload, ensure_ascii=False))

    def push_ready(self) -> None:
        self.emit_ready()

    def emit_ready(self) -> None:
        app_info = self._app_info()
        theme = str(self._settings.get("theme", "dark") or "dark")
        self._emit(
            self.ready,
            {
                "route": self._route,
                "theme": theme,
                "resolved": resolve_theme(theme),
                "dpr": self._window.screen_dpr(),
                "appInfo": app_info,
            },
        )

    def emit_window_state(self) -> None:
        self._emit(self.windowStateChanged, {"state": self._window.window_state_name()})

    def set_page(self, page: str) -> None:
        """设置页首屏定位：页面 boot 时 getEnvInfo 会带出去。"""
        if page:
            self._page = str(page)

    def emit_route(self, route: str, page: str | None = None) -> None:
        if page and route == self._route:
            self._page = page
        payload: dict[str, Any] = {"route": route}
        if page:
            payload["page"] = page
        self._emit(self.routeChanged, payload)

    def emit_toast(self, message: str, kind: str = "ok") -> None:
        self._emit(self.toast, {"message": message, "kind": kind})

    def emit_dpr(self) -> None:
        self._emit(
            self.dprChanged,
            {"dpr": self._window.screen_dpr(), "screenName": self._window.screen_name()},
        )

    def forward_drop(self, dropped: list, x: int, y: int) -> None:
        self._drop_serial += 1
        self._emit(
            self.filesDropped,
            {
                "paths": list(dropped),
                "x": int(x),
                "y": int(y),
                "serial": int(self._drop_serial),
            },
        )

    def forward_drag_state(self, active: bool) -> None:
        """原生 drop 被 DropWebView 拦截后页面收不到 HTML5 drag 事件，
        所以用这条信号驱动拖放高亮。"""
        self._emit(self.dragState, {"active": bool(active)})

    # ------------------------------------------------------------ 设置广播
    _VIEWER_KEYS = (
        "autoHideToolbar",
        "wheelSwitchImage",
        "imageBorder",
        "imageRounded",
        "showExifOverlay",
        "doubleClickTitlebarMaximize",
        "doubleClickCanvas",
        "dropBehavior",
        "clickBlankArea",
        "canvasBackground",
        "overlayOpacity",
        "preloadNeighbors",
        "keyOpen",
        "keyPrevNext",
        "keyFitWindow",
        "keyScreenshot",
        # T04 截图三项：看图页要能根据设置禁用入口、回显「保存后另存」行为
        "screenshotTool",
        "afterShot",
        "screenshotDir",
    )

    def _viewer_settings(self, values: dict[str, Any] | None = None) -> dict[str, Any]:
        """看图页真正用到的一小撮设置（T03 之后改为可下发，用于即时生效）。"""
        source = values if isinstance(values, dict) else self._settings.values
        result: dict[str, Any] = {}
        for key in self._VIEWER_KEYS:
            default = config.DEFAULT_SETTINGS.get(key)
            value = source.get(key, default)
            if isinstance(default, bool):
                result[key] = bool(value)
            elif isinstance(default, int):
                try:
                    result[key] = int(value)
                except (TypeError, ValueError):
                    result[key] = int(default or 0)
            else:
                result[key] = "" if value is None else str(value)
        return result

    def emit_settings(self, values: dict[str, Any] | None = None,
                      changed: list[str] | None = None) -> None:
        """设置页写入后广播给看图页：立即生效，不需要重载页面。"""
        self._emit(
            self.settingsChanged,
            {"values": self._viewer_settings(values), "changedKeys": list(changed or [])},
        )

    # ------------------------------------------------------------------ info
    def _app_info(self) -> dict[str, Any]:
        return {
            "name": config.APP_NAME,
            "version": config.VERSION,
            "build": config.BUILD,
            "os": f"Windows {sys.getwindowsversion().major}.{sys.getwindowsversion().build}"
            if sys.platform == "win32"
            else sys.platform,
            "webviewVersion": self._webview_version(),
            "userDataDir": str(paths.user_data_dir()),
            "cacheDir": str(paths.cache_dir()),
            "shotDir": str(paths.shot_dir()),
        }

    @staticmethod
    def _webview_version() -> str:
        try:
            from PySide6.QtWebEngineCore import qWebEngineChromiumVersion

            return f"Chromium {qWebEngineChromiumVersion()}"
        except Exception:  # noqa: BLE001
            try:
                import PySide6

                return f"PySide6 {PySide6.__version__}"
            except Exception:  # noqa: BLE001
                return "unknown"

    # -------------------------------------------------------------- methods
    @bridge_method()
    def getEnvInfo(self, payload: dict[str, Any]) -> dict[str, Any]:
        """启动自检：软件渲染标记、dpr、主题、应用信息。

        `softwareRender=true` 时前端给 body 加 `.swrender`，关闭 backdrop-filter。
        """
        flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        software = "--disable-gpu" in flags or "--disable-software-rasterizer" in flags
        theme = str(self._settings.get("theme", "dark") or "dark")
        return {
            "softwareRender": bool(software),
            "dpr": self._window.screen_dpr(),
            "theme": theme,
            "resolved": resolve_theme(theme),
            "lightSupported": config.THEME_LIGHT_ENABLED,
            "platform": "windows" if sys.platform == "win32" else sys.platform,
            "route": self._route,
            "page": self._page,
            "pageZoom": round(float(self._settings.window_state.page_zoom), 2),
            "appInfo": self._app_info(),
            # 看图页需要的一小撮设置（启动快照；后续变更走 settingsChanged）
            "settings": self._viewer_settings(),
        }

    @bridge_method()
    def getAppInfo(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._app_info()

    @bridge_method()
    def windowControl(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "")
        window = self._window
        if action == "minimize":
            window.showMinimized()
        elif action == "maximize":
            window.showMaximized()
        elif action == "restore":
            window.showNormal()
        elif action == "toggleMaximize":
            window.toggle_maximize()
        elif action == "close":
            window.request_close()
        else:
            raise BridgeError("EPARAM", f"未知窗口动作: {action}")
        state = window.window_state_name()
        self._emit(self.windowStateChanged, {"state": state})
        return {"state": state}

    @bridge_method()
    def setPageZoom(self, payload: dict[str, Any]) -> dict[str, Any]:
        """设置页 DOM 缩放（QWebEngine 页面 zoomFactor），范围 0.5–2.0。

        与看图页的 `<img>` transform 完全独立：两个 WebHost 各有自己的
        QWebEnginePage，所以这里只动当前 bridge 所属的那一份页面。
        """
        raw = payload.get("factor", config.PAGE_ZOOM_DEFAULT)
        try:
            requested = float(raw)
        except (TypeError, ValueError):
            requested = config.PAGE_ZOOM_DEFAULT
        factor = min(config.PAGE_ZOOM_MAX, max(config.PAGE_ZOOM_MIN, requested))
        # 浮点累减/累加会出 1.2000000000000002，按 0.1 量化后再落盘
        factor = round(factor / config.PAGE_ZOOM_STEP) * config.PAGE_ZOOM_STEP
        factor = round(min(config.PAGE_ZOOM_MAX, max(config.PAGE_ZOOM_MIN, factor)), 2)
        self._host.view.page().setZoomFactor(factor)
        self._settings.window_state.page_zoom = factor
        self._window.mark_state_dirty()
        return {"factor": factor}

    @bridge_method()
    def startDrag(self, payload: dict[str, Any]) -> dict[str, Any]:
        moved = self._window.begin_system_move()
        return {"started": bool(moved)}

    @bridge_method()
    def startResize(self, payload: dict[str, Any]) -> dict[str, Any]:
        edges = str(payload.get("edges") or "")
        started = self._window.begin_system_resize(edges)
        return {"started": bool(started), "edges": edges}

    @bridge_method()
    def setFullscreen(self, payload: dict[str, Any]) -> dict[str, Any]:
        state = self._window.set_fullscreen_state(bool(payload.get("on")))
        self._emit(self.windowStateChanged, {"state": state})
        return {"state": state}

    @bridge_method()
    def openSettings(self, payload: dict[str, Any]) -> dict[str, Any]:
        page = str(payload.get("page") or "general")
        self._window.show_settings(page)
        return {"route": "settings", "page": page}

    @bridge_method()
    def openViewer(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._window.show_viewer()
        return {"route": "viewer"}

    @bridge_method()
    def startScreenshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        """看图页工具条按钮 / 右键菜单 / 页面内快捷键的截图入口（T04）。"""
        trigger = str(payload.get("trigger") or "toolbar")
        started = bool(self._window.start_screenshot(trigger))
        return {"started": started}

    @bridge_method()
    def pickFiles(self, payload: dict[str, Any]) -> dict[str, Any]:
        multi = bool(payload.get("multi", True))
        start_dir = payload.get("startDir") or str(paths.shot_dir())
        window = self._window
        if multi:
            filenames, _ = QFileDialog.getOpenFileNames(
                window, "打开图片", str(start_dir), f"{IMAGE_FILTER};;{ALL_FILTER}"
            )
            return {"paths": [str(name) for name in filenames]}
        filename, _ = QFileDialog.getOpenFileName(
            window, "打开图片", str(start_dir), f"{IMAGE_FILTER};;{ALL_FILTER}"
        )
        return {"paths": [str(filename)] if filename else []}

    @bridge_method()
    def pickFolder(self, payload: dict[str, Any]) -> dict[str, Any]:
        start_dir = payload.get("startDir") or str(paths.shot_dir())
        folder = QFileDialog.getExistingDirectory(self._window, "选择文件夹", str(start_dir))
        return {"path": str(folder) if folder else None}

    @bridge_method()
    def pickSave(self, payload: dict[str, Any]) -> dict[str, Any]:
        suggested = str(payload.get("suggestedName") or "乐图导出.png")
        start_dir = str(payload.get("startDir") or paths.shot_dir())
        target, _ = QFileDialog.getSaveFileName(
            self._window, "另存为", os.path.join(start_dir, suggested), f"{IMAGE_FILTER};;{ALL_FILTER}"
        )
        return {"path": str(target) if target else None}

    def emit_theme(self, theme: str) -> None:
        """把解析后的主题推给本 bridge 所在的页面（viewer/settings）。"""
        self._emit(
            self.themeChanged,
            {"theme": str(theme), "resolved": resolve_theme(theme)},
        )

    @bridge_method()
    def setTheme(self, payload: dict[str, Any]) -> dict[str, Any]:
        """接受 system/dark/light；走 SettingsService 写盘并广播给所有页面。"""
        value = str(payload.get("value") or "dark")
        if value not in ("system", "dark", "light"):
            raise BridgeError("EPARAM", f"未知主题: {value}")
        if value == "light" and not config.THEME_LIGHT_ENABLED:
            raise BridgeError("EUNSUPPORTED", "浅色主题不可用")
        service = getattr(self._window, "_settings_service", None)
        if service is None:
            # 兜底：只改内存并落盘，MainWindow 的广播不可用
            self._settings.set("theme", value)
            self._window.mark_state_dirty()
        else:
            service.set("theme", value, "ui")
            # SettingsBridge.set 会补这一刀；AppBridge 自己写入时必须补，
            # 否则 MainWindow 收不到 valuesChanged，两页都不会即时换主题。
            service.notify_changed(["theme"], "ui")
        return {"theme": value, "resolved": resolve_theme(value)}

    @bridge_method()
    def copyText(self, payload: dict[str, Any]) -> dict[str, Any]:
        text = str(payload.get("text") or "")
        QGuiApplication.clipboard().setText(text)
        return {}

    @bridge_method()
    def openPath(self, payload: dict[str, Any]) -> dict[str, Any]:
        target = str(payload.get("path") or "")
        if not target:
            raise BridgeError("EPARAM", "缺少路径")
        if not os.path.exists(target):
            raise BridgeError("ENOENT", "路径不存在")
        if sys.platform == "win32":
            # /select, 必须与路径是同一个参数，否则资源管理器不会高亮选中文件
            subprocess.Popen(["explorer", f"/select,{os.path.normpath(target)}"])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(target)))
        return {}

    @bridge_method()
    def notify(self, payload: dict[str, Any]) -> dict[str, Any]:
        level = str(payload.get("level") or "info")
        message = str(payload.get("message") or "")
        box = QMessageBox(self._window)
        box.setWindowTitle(config.APP_NAME)
        box.setText(message)
        box.setIcon(
            QMessageBox.Icon.Warning if level in ("warn", "error") else QMessageBox.Icon.Information
        )
        box.exec()
        return {}

    @bridge_method()
    def confirm(self, payload: dict[str, Any]) -> dict[str, Any]:
        title = str(payload.get("title") or "确认")
        message = str(payload.get("message") or "")
        confirm_text = str(payload.get("confirmText") or "确定")
        danger = bool(payload.get("danger", False))
        box = QMessageBox(self._window)
        box.setWindowTitle(title)
        box.setText(message)
        box.setIcon(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question)
        ok_button = box.addButton(confirm_text, QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return {"confirmed": box.clickedButton() is ok_button}

    @bridge_method()
    def log(self, payload: dict[str, Any]) -> dict[str, Any]:
        level = str(payload.get("level") or "info").lower()
        message = str(payload.get("msg") or "")
        target = {
            "debug": log.debug,
            "info": log.info,
            "warn": log.warning,
            "warning": log.warning,
            "error": log.error,
        }.get(level, log.info)
        target("[js] %s", message)
        return {}

    @bridge_method()
    def quit(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._emit(self.closeRequested, {"action": "quit"})
        self._window.request_close()
        return {}
