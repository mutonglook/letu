"""主窗口：一个窗口 + QStackedWidget[viewer, settings]（arch §2.2）。

路由切换时同时改 minimumSize 与 resize，并各自记住尺寸；
viewer 页面 loadFinished 之后才 show()，避免白闪（arch R1）。
"""

from __future__ import annotations

import json

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QScreen, QShortcut
from PySide6.QtWidgets import QStackedWidget

from app import config, logging_setup
from app.bridge.app_bridge import AppBridge, resolve_theme
from app.bridge.settings_bridge import SettingsBridge
from app.bridge.viewer_bridge import ViewerBridge
from app.bridge.web_host import WebHost
from app.models import BridgeError, Settings
from app.service import ext_policy
from app.service.image_service import ImageService
from app.service.shot_service import ShotService
from app.service.settings_service import SettingsService
from app.service.thumbnail_service import ThumbnailService
from app.shell import window_state as wstate
from app.shell.frameless_window import FramelessWindow
from app.shell.hotkey import HotkeyManager
from app.shell.overlay_window import OverlayWindow

log = logging_setup.get_logger("shell.main_window")

STATE_SAVE_DEBOUNCE_MS = 400
SHOT_GRAB_DELAY_MS = 180   # 等主窗口真正从屏幕上消失再抓屏
SHOW_FALLBACK_MS = 6000
SETTINGS_ROUTE_DELAY_MS = 120

# 影响全局热键的设置项：任一变化都要重新注册（effects 也可能直接带 "hotkey"）
HOTKEY_SETTING_KEYS = frozenset(
    ("keyOpen", "keyPrevNext", "keyFitWindow", "keyScreenshot")
)


class MainWindow(FramelessWindow):
    """主窗口：viewer / settings 两条路由共用同一个窗口。"""

    routeChanged = Signal(str, str)

    def __init__(self, settings: Settings, dev: bool = False) -> None:
        super().__init__()
        self.settings = settings
        self.dev = bool(dev)
        self.current_route = settings.window_state.route
        self._viewer_loaded = False
        self._settings_loaded = False
        self._pending_settings_page = ""
        self._first_show_done = False
        self._pending_paths: list[str] = []
        self._cli_mode = False
        self._closing = False
        self._cleaned_up = False
        self._screen_hooked = False
        self._dpi_screen = None
        self._overlay = None
        self._shot_pending = False
        self._shot_route = "viewer"

        self.setWindowTitle(config.APP_NAME)
        self.setObjectName("MainWindow")

        self._images = ImageService(self)
        self._thumbs = ThumbnailService(self)
        self._settings_service = SettingsService(self.settings, self)
        # B9：扩展名白名单以设置为唯一来源，扫描与解码都从这里取
        ext_policy.set_source(lambda: self.settings.values)

        self._stack = QStackedWidget(self)
        self._stack.setObjectName("route-stack")
        self.setCentralWidget(self._stack)

        self._build_viewer_route()
        self._build_settings_route()

        # 设置页写入 → 看图页立即生效（arch T03 验收 4）
        self._settings_service.valuesChanged.connect(self._on_settings_values_changed)

        # 状态保存去抖（arch §5.4：300–400ms）
        self._state_timer = QTimer(self)
        self._state_timer.setSingleShot(True)
        self._state_timer.timeout.connect(self._flush_state)

        self._fallback_timer = QTimer(self)
        self._fallback_timer.setSingleShot(True)
        self._fallback_timer.timeout.connect(self._on_show_fallback)

        # P2-21：一次性回调改用成员 QTimer，closeEvent/_cleanup 里统一 stop，
        # 避免 Python 对象销毁后 QTimer.singleShot 的回调打到悬空引用。
        self._shot_timer = QTimer(self)
        self._shot_timer.setSingleShot(True)
        self._shot_timer.timeout.connect(self._grab_then_overlay)

        self._settings_route_timer = QTimer(self)
        self._settings_route_timer.setSingleShot(True)
        self._settings_route_timer.timeout.connect(self._push_pending_settings_page)

        self.stateChanged.connect(self._on_window_state_changed)
        self._apply_initial_geometry()
        self._install_shortcuts()
        self._install_hotkeys()

    # ------------------------------------------------------------------ 构建
    def _build_viewer_route(self) -> None:
        self.viewer_host = WebHost("viewer", "viewer/viewer.html", self)
        self.viewer_host.view.setObjectName("viewer-view")
        self._stack.addWidget(self.viewer_host.view)

        self.app_bridge = AppBridge(self, self.viewer_host, self.settings, "viewer", self)
        self.viewer_bridge = ViewerBridge(
            self, self.settings, self._images, self._thumbs, self
        )

        self.viewer_host.register_object("py.app", self.app_bridge)
        self.viewer_host.register_object("py.viewer", self.viewer_bridge)
        self.viewer_host.view.filesDropped.connect(self.app_bridge.forward_drop)
        self.viewer_host.view.dragActive.connect(self.app_bridge.forward_drag_state)
        self.viewer_host.ready.connect(self._on_viewer_ready)
        self.viewer_host.loadFailed.connect(self._on_load_failed)

        if self.dev:
            self.viewer_host.enable_devtools(True)

        self.viewer_host.start()

    def _build_settings_route(self) -> None:
        """设置路由：独立 WebHost + 独立的 py.app 实例 + py.settings（arch §3.3）。"""
        self.settings_host = WebHost("settings", "settings/settings.html", self)
        self.settings_host.view.setObjectName("settings-view")
        self._stack.addWidget(self.settings_host.view)

        self.settings_app_bridge = AppBridge(
            self, self.settings_host, self.settings, "settings", self
        )
        self.settings_bridge = SettingsBridge(
            self, self.settings, self._settings_service, self
        )

        self.settings_host.register_object("py.app", self.settings_app_bridge)
        self.settings_host.register_object("py.settings", self.settings_bridge)
        self.settings_host.view.filesDropped.connect(self.settings_app_bridge.forward_drop)
        self.settings_host.view.dragActive.connect(
            self.settings_app_bridge.forward_drag_state
        )
        self.settings_host.ready.connect(self._on_settings_ready)
        self.settings_host.loadFailed.connect(self._on_load_failed)

        if self.dev:
            self.settings_host.enable_devtools(True)

        self.settings_host.start()

    def _on_settings_ready(self) -> None:
        self._settings_loaded = True
        # 设置页页面缩放属于窗口状态，页面一就绪就恢复（只作用于 settings 的 page）
        zoom = float(getattr(self.settings.window_state, "page_zoom", config.PAGE_ZOOM_DEFAULT))
        self.settings_host.view.page().setZoomFactor(zoom)
        self.settings_app_bridge.emit_ready()
        self._settings_service.notify_changed([], "ui")
        if self._pending_settings_page:
            # 页面 JS 的 QWebChannel 订阅比 loadFinished 晚一拍，延后一帧再推路由
            self._settings_route_timer.start(SETTINGS_ROUTE_DELAY_MS)

    def _push_pending_settings_page(self) -> None:
        """延时把待推的设置子页送到设置页（成员定时器回调，见 P2-21）。"""
        page = self._pending_settings_page
        if not page:
            return
        self._pending_settings_page = ""
        if hasattr(self, "settings_app_bridge"):
            self.settings_app_bridge.emit_route("settings", page)

    def _on_settings_values_changed(self, raw: str) -> None:
        """把设置页/菜单/托盘的改动转发给看图页（立即生效）。"""
        try:
            payload = json.loads(raw or "{}")
        except ValueError:
            log.warning("settings valuesChanged payload is not JSON")
            return
        values = payload.get("values") or {}
        changed = payload.get("changedKeys") or []
        effects = payload.get("effects") or []
        # P1-3：快捷键改动必须立即重注册，不等重启。effects 是新增 wire 字段，
        # 旧前端/旧调用方不带它时仍可由 changedKeys 命中。
        if HOTKEY_SETTING_KEYS.intersection(changed) or "hotkey" in effects:
            self.rebind_hotkeys()
        if "theme" in changed:
            # 主题必须同时打到两个 WebHost；设置页自己写入时也需要回推看图页。
            theme = str(values.get("theme") or "dark")
            log.info("theme changed -> %s (resolved=%s)", theme, resolve_theme(theme))
            for bridge in (getattr(self, "app_bridge", None),
                           getattr(self, "settings_app_bridge", None)):
                if bridge is not None:
                    bridge.emit_theme(theme)
            self.mark_state_dirty()
        if hasattr(self, "app_bridge"):
            self.app_bridge.emit_settings(values, changed)

    def _install_shortcuts(self) -> None:
        self._f12 = QShortcut(QKeySequence("F12"), self)
        self._f12.setContext(Qt.ShortcutContext.WindowShortcut)
        self._f12.activated.connect(self._toggle_devtools)

    # ------------------------------------------------------------------ 截图
    def _install_hotkeys(self) -> None:
        """全局快捷键（T04 验收 1）：Ctrl+Shift+S 由设置项 `keyScreenshot` 决定。"""
        self._hotkeys = HotkeyManager(self)
        self._hotkeys.triggered.connect(self._on_hotkey)
        combo = str(self.settings.get("keyScreenshot", "Ctrl+Shift+S") or "")
        report = self._hotkeys.register("screenshot", combo)
        log.info("screenshot hotkey %s -> %s", combo, report)

    def _on_hotkey(self, action: str) -> None:
        if action == "screenshot":
            self.start_screenshot("hotkey")

    def rebind_hotkeys(self) -> None:
        """设置页改了快捷键后立即重注册（P1-3，无需重启）。

        当前真正接线的全局动作只有 screenshot；keyOpen/keyPrevNext/keyFitWindow
        属于预留动作，只作为「需要重绑定」的触发键，避免抢占系统级 Ctrl+O 等组合。
        """
        if not hasattr(self, "_hotkeys"):
            return
        combo = str(self.settings.get("keyScreenshot", "Ctrl+Shift+S") or "")
        report = self._hotkeys.rebind({"screenshot": combo})
        log.info("hotkeys rebound after settings change -> %s", report)

    def start_screenshot(self, trigger: str = "hotkey") -> bool:
        """唤起覆盖层：hide 主窗口 → 抓屏 → 再建覆盖层（arch §5.3）。

        顺序不能反：WebEngine 的合成层在窗口构造时就已经建好并会盖住屏幕，
        先建窗口再抓屏，抓出来是一张全黑图（实测；这也是 arch §5.3 里
        「抓屏在此刻完成」必须落在窗口 show 之前的原因）。
        """
        if not bool(self.settings.get("screenshotTool", True)):
            log.info("screenshot disabled by settings")
            return False
        if getattr(self, "_overlay", None) is not None or self._shot_pending:
            # 已在截图里（含 180ms 待抓屏窗口）→ 忽略重复触发（P1-12）
            return False

        self._shot_pending = True
        self._shot_route = self.current_route
        self._shot_trigger = trigger
        # 主窗口必须真的消失，否则底图里会拍到它（T04 验收 1）
        self.hide()
        self._shot_timer.start(SHOT_GRAB_DELAY_MS)
        return True

    def _grab_then_overlay(self) -> None:
        service: ShotService | None = None
        try:
            service = ShotService(self)
            snapshot = service.grab()
            overlay = OverlayWindow(
                self.settings, self.app_bridge, self._shot_trigger, None,
                service=service, snapshot=snapshot,
            )
            overlay.finished.connect(self._on_screenshot_finished)
            self._overlay = overlay
            overlay.start()
            # 覆盖层已接管，此后由 _overlay 守卫防重入
            self._shot_pending = False
        except BridgeError as err:
            log.warning("screenshot grab failed: %s", err.message)
            self._on_shot_failed(err.message, service)
        except Exception:  # noqa: BLE001 - 任何异常都不能让主窗口永久消失
            log.exception("screenshot grab/create overlay failed")
            self._on_shot_failed("截图失败，请重试", service)
        finally:
            self._shot_pending = False
            if self._overlay is None and not self._closing and not self.isVisible():
                # 没有覆盖层接管 → 无条件恢复主窗口（P1-13）
                self.show()

    def _on_shot_failed(self, message: str, service: ShotService | None) -> None:
        """抓屏/建窗失败：清理半成品、恢复主窗口并 toast。"""
        overlay = getattr(self, "_overlay", None)
        self._overlay = None
        if overlay is not None:
            try:
                overlay.close()
            except Exception:  # noqa: BLE001
                log.warning("failed to close half-initialized overlay", exc_info=True)
        if service is not None:
            try:
                service.cleanup()
            except Exception:  # noqa: BLE001
                log.warning("shot service cleanup failed", exc_info=True)
        if not self._closing and not self.isVisible():
            self.show()
        if hasattr(self, "app_bridge"):
            self.app_bridge.emit_toast(message, "error")

    def _on_screenshot_finished(self, reason: str) -> None:
        log.info("screenshot finished reason=%s", reason)
        self._overlay = None
        self._shot_pending = False
        if self._closing:
            # 退出流程中关闭覆盖层会发 finished("cancelled")：只清理，
            # 绝不能 show()/raise_()，否则主窗口闪现、焦点错乱（P1-14）
            return
        self.show()
        self.raise_()
        self.activateWindow()
        if getattr(self, "_shot_route", "viewer") == "settings":
            self.show_settings(self._pending_settings_page or "general")
        else:
            self.show_viewer()
        # 焦点回到主窗口（T04 验收 1：不留透明置顶层）
        self.activateWindow()
        host = self.settings_host if self.current_route == "settings" else self.viewer_host
        host.view.setFocus()

    def _toggle_devtools(self) -> None:
        if not self.dev:
            log.info("devtools disabled in release build")
            return
        host = self.settings_host if self.current_route == "settings" else self.viewer_host
        page = host.view.page()
        try:
            from PySide6.QtWebEngineCore import QWebEnginePage

            page.triggerAction(QWebEnginePage.WebAction.InspectElement)
        except Exception:  # noqa: BLE001
            log.exception("failed to open devtools")

    # ------------------------------------------------------------------ 显示
    def _apply_initial_geometry(self) -> None:
        state = self.settings.window_state
        route = state.route if state.route in ("viewer", "settings") else "viewer"
        geom = state.settings if route == "settings" else state.viewer
        self.current_route = route
        self._stack.setCurrentIndex(1 if route == "settings" else 0)
        wstate.apply_to(self, geom, route)
        self.setMinimumSize(*wstate.min_size(route))

    def show_with_paths(self, open_paths: list[str]) -> None:
        """由 main.py 调用。等 viewer 页面 loadFinished 后再真正 show。"""
        self._pending_paths = [p for p in (open_paths or []) if p]
        self._cli_mode = bool(self._pending_paths)
        if self._viewer_loaded:
            self._reveal()
            self._consume_pending()
        else:
            self._fallback_timer.start(SHOW_FALLBACK_MS)

    def _on_viewer_ready(self) -> None:
        self._viewer_loaded = True
        self.app_bridge.emit_ready()
        self._reveal()
        self._consume_pending()

    def _on_load_failed(self, message: str) -> None:
        log.error("viewer page failed: %s", message)
        self._reveal()

    def _on_show_fallback(self) -> None:
        if not self.isVisible():
            log.warning("loadFinished fallback fired, showing window anyway")
            self._reveal()
            self._consume_pending()

    def _reveal(self) -> None:
        if self._first_show_done:
            if not self.isVisible():
                self.show()
            return
        self._first_show_done = True
        self._fallback_timer.stop()
        state = self.settings.window_state
        geom = state.settings if self.current_route == "settings" else state.viewer
        self.show()
        if geom.maximized:
            self.showMaximized()
        log.info("window revealed route=%s geometry=%s", self.current_route, self.geometry())

    def _consume_pending(self) -> None:
        """保留路径，交给页面 init 之后自行 openPaths（防止信号早于 JS 订阅）。"""
        if not self._pending_paths:
            return
        log.info("pending paths ready for viewer: %d", len(self._pending_paths))

    def viewer_ready(self) -> bool:
        return self._viewer_loaded

    def has_pending_paths(self) -> bool:
        """命令行/单实例是否带入了待打开路径（有则 init 不恢复上次会话）。

        注意：这里不能看 `_pending_paths`（它在 openPaths 之前就会被清空），
        否则恢复会话与命令行打开会互相覆盖。
        """
        return bool(self._cli_mode)

    def take_pending_paths(self) -> list[str]:
        """把待打开路径交给页面（由 JS 主动 openPaths，避免信号早于订阅丢失）。"""
        pending = list(self._pending_paths)
        self._pending_paths = []
        return pending

    # ------------------------------------------------------------------ 路由
    def show_viewer(self) -> None:
        if self.current_route == "viewer":
            return
        self._save_route_geometry()
        geom = self.settings.window_state.viewer
        self.current_route = "viewer"
        self.settings.window_state.route = "viewer"
        self._stack.setCurrentIndex(0)
        self.setMinimumSize(*wstate.min_size("viewer"))
        self._restore_route_geometry(geom)
        self.app_bridge.emit_route("viewer")
        self.routeChanged.emit("viewer", "")
        self.mark_state_dirty()
        self._focus_route_view()

    def _focus_route_view(self) -> None:
        """切换路由后把焦点交给对应页面，键盘快捷键才不会落空。"""
        try:
            if self.current_route == "settings":
                self.settings_host.view.setFocus()
            else:
                self.viewer_host.view.setFocus()
        except RuntimeError:
            log.debug("focus route view failed (view destroyed)")

    def show_settings(self, page: str = "general") -> None:
        target = str(page or "general")
        if self.current_route == "settings":
            # 已经在设置页：只切子页（右键菜单可以指定落到哪一页）
            if hasattr(self, "settings_app_bridge"):
                self.settings_app_bridge.set_page(target)
                self.settings_app_bridge.emit_route("settings", target)
            self.routeChanged.emit("settings", target)
            return
        self._save_route_geometry()
        geom = self.settings.window_state.settings
        self.current_route = "settings"
        self.settings.window_state.route = "settings"
        self._stack.setCurrentIndex(1)
        self.setMinimumSize(*wstate.min_size("settings"))
        self._restore_route_geometry(geom)
        self.app_bridge.emit_route("settings", target)
        if hasattr(self, "settings_app_bridge"):
            self.settings_app_bridge.set_page(target)
            if self._settings_loaded:
                self.settings_app_bridge.emit_route("settings", target)
            else:
                self._pending_settings_page = target
        self.routeChanged.emit("settings", target)
        self.mark_state_dirty()
        self._focus_route_view()

    def _restore_route_geometry(self, geom) -> None:
        safe = wstate.clamp(geom, self.current_route)
        if safe.maximized:
            self.showMaximized()
            return
        if self.isMaximized():
            self.showNormal()
        self.resize(int(safe.w), int(safe.h))

    def _save_route_geometry(self) -> None:
        geom = wstate.capture(self)
        state = self.settings.window_state
        if self.current_route == "settings":
            state.settings = geom
        else:
            state.viewer = geom

    # ------------------------------------------------------------- 状态保存
    def mark_state_dirty(self) -> None:
        self._state_timer.start(STATE_SAVE_DEBOUNCE_MS)

    def _flush_state(self) -> None:
        try:
            self._save_route_geometry()
            self.settings.window_state.route = self.current_route
            self.settings.save()
        except OSError:
            log.exception("failed to save settings.json")

    # ------------------------------------------------------------ 事件/关闭
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._screen_hooked:
            return
        handle = self.windowHandle()
        if handle is None:
            return
        handle.screenChanged.connect(self._on_screen_changed)
        self._hook_screen_dpi(handle.screen())
        self._screen_hooked = True

    def _hook_screen_dpi(self, screen) -> None:
        """连接当前屏幕的 DPI 变化信号（P1-17）。"""
        if screen is None:
            return
        try:
            screen.logicalDotsPerInchChanged.connect(self._on_dpi_changed)
        except (RuntimeError, TypeError):
            log.debug("failed to hook screen dpi", exc_info=True)
            return
        self._dpi_screen = screen

    def _unhook_screen_dpi(self) -> None:
        screen = getattr(self, "_dpi_screen", None)
        if screen is None:
            return
        self._dpi_screen = None
        try:
            screen.logicalDotsPerInchChanged.disconnect(self._on_dpi_changed)
        except (RuntimeError, TypeError):
            log.debug("dpi disconnect failed (screen already gone)")

    def _emit_dpr_all(self) -> None:
        """viewer / settings 两个 AppBridge 都要收到 dprChanged（P1-17）。"""
        for bridge in (getattr(self, "app_bridge", None),
                       getattr(self, "settings_app_bridge", None)):
            if bridge is not None:
                bridge.emit_dpr()

    def _on_screen_changed(self, *_args) -> None:
        # 跨屏移动：旧屏的 DPI 监听迁到新屏，否则新屏改缩放收不到事件
        new_screen = _args[0] if _args and isinstance(_args[0], QScreen) else None
        if new_screen is None:
            handle = self.windowHandle()
            new_screen = handle.screen() if handle is not None else None
        self._unhook_screen_dpi()
        self._hook_screen_dpi(new_screen)
        self._emit_dpr_all()
        self.mark_state_dirty()

    def _on_dpi_changed(self, *_args) -> None:
        self._emit_dpr_all()

    def _on_window_state_changed(self, state: str) -> None:
        if hasattr(self, "app_bridge"):
            self.app_bridge.emit_window_state()
        # 设置页也有 btnMax 图标要跟着 Aero Snap / Python 侧最大化一起变
        if hasattr(self, "settings_app_bridge"):
            self.settings_app_bridge.emit_window_state()

    def request_close(self) -> None:
        """关闭键 / 菜单退出。closeAction 决定直接退出还是先确认（P1-19/P1-20）。"""
        if self._closing:
            return
        action = str(self.settings.get("closeAction", "quit"))
        if action == "ask":
            from PySide6.QtWidgets import QMessageBox

            answer = QMessageBox.question(
                self,
                config.APP_NAME,
                "确定要退出乐图吗？未保存的操作可能会丢失。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        elif action == "tray":
            # 托盘未实装：hide() 后任务栏/托盘都没有恢复入口，只能杀进程（P1-20）。
            # 在托盘图标 + 全局恢复热键实装前，显式回退为退出。
            log.info("closeAction=tray: tray not implemented, fallback to quit")
        elif action != "quit":
            log.warning("unknown closeAction %r, fallback to quit", action)

        self._closing = True
        self._cleanup()
        from PySide6.QtWidgets import QApplication

        QApplication.quit()

    def _cleanup(self) -> None:
        """两条关闭路径共用的清理，幂等（P2-24）。"""
        if self._cleaned_up:
            return
        self._cleaned_up = True
        self._shot_timer.stop()
        self._settings_route_timer.stop()
        self._state_timer.stop()
        self._fallback_timer.stop()
        self._flush_state()
        if hasattr(self, "_settings_service"):
            self._settings_service.flush()
        if hasattr(self, "_hotkeys"):
            self._hotkeys.unregister_all()
        self._unhook_screen_dpi()
        if getattr(self, "_overlay", None) is not None:
            overlay = self._overlay
            self._overlay = None
            # finished("cancelled") 会回到 _on_screenshot_finished；此时 _closing=True，只清理
            overlay.close()
        self._shot_pending = False
        self._images.shutdown()
        self._thumbs.shutdown()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closing = True
        self._cleanup()
        super().closeEvent(event)

    def open_paths_from_instance(self, paths: list[str]) -> None:
        """单实例转发进来的路径。"""
        if not paths:
            return
        # P1-15：必须置位，否则 has_pending_paths() 返回 False，
        # viewer_bridge.init() 会恢复上次会话而不是打开转发文件。
        self._cli_mode = True
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        if self._viewer_loaded:
            self.show_viewer()
            try:
                self.viewer_bridge.openPaths({"paths": paths, "mode": "replace"})
            except Exception:  # noqa: BLE001
                log.exception("open forwarded paths failed")
        else:
            self._pending_paths = list(paths)
