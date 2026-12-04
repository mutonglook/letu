"""WebHost：一个页面 = 一个 QWebEngineView + 一个 QWebChannel（arch §2.3）。

时序要点（arch R7）：
  * `page().setWebChannel(channel)` 必须在 `load()` **之前**
  * 页面资源用 `file://` 绝对 URL；禁止 ES module
  * `loadFinished` 之后再让外壳 show()，避免白闪（arch R1）
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QColor
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

from app import logging_setup, paths
from app.shell.drop_webview import DropWebView

log = logging_setup.get_logger("bridge.web_host")

_PROFILE: QWebEngineProfile | None = None


def shared_profile() -> QWebEngineProfile:
    """全局共享 profile，缓存落 %APPDATA%\\Letu\\webengine。"""
    global _PROFILE
    if _PROFILE is None:
        storage = paths.webengine_dir()
        try:
            storage.mkdir(parents=True, exist_ok=True)
            (storage / "cache").mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        profile = QWebEngineProfile("letu", None)
        try:
            profile.setPersistentStoragePath(str(storage))
            profile.setCachePath(str(storage / "cache"))
            profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
            profile.setHttpCacheMaximumSize(64 * 1024 * 1024)
            profile.setPersistentCookiesPolicy(
                QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies
            )
        except (RuntimeError, AttributeError):
            log.warning("profile storage configuration failed, using defaults")
        _PROFILE = profile
    return _PROFILE


class WebHost(QObject):
    """一个页面宿主。view 加到 QStackedWidget，channel 注册桥对象。"""

    ready = Signal()                 # loadFinished 且页面可交互
    loadFailed = Signal(str)
    filesDropped = Signal(list, int, int)

    def __init__(self, route: str, page_rel: str, parent=None) -> None:
        super().__init__(parent)
        self.route = route
        self.page_rel = page_rel
        self._loaded = False

        self.view: QWebEngineView = DropWebView(shared_profile())
        self.view.setObjectName(f"webview-{route}")

        page = self.view.page()
        page.setBackgroundColor(QColor("#17191B"))

        settings = page.settings()
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True
        )
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False
        )
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False
        )
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, True
        )
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.FocusOnNavigationEnabled, True
        )
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.ShowScrollBars, False
        )

        self.channel = QWebChannel(page)
        page.setWebChannel(self.channel)

        self.view.filesDropped.connect(self.filesDropped)
        self.view.loadFinished.connect(self._on_load_finished)

    # ------------------------------------------------------------------ api
    def enable_devtools(self, enabled: bool = True) -> None:
        page = self.view.page()
        page.settings().setAttribute(
            QWebEngineSettings.WebAttribute.DeveloperExtrasEnabled, bool(enabled)
        )

    def register_object(self, name: str, obj: QObject) -> None:
        """注册到 JS：`channel.objects['py.app']`。必须在 start() 之前。"""
        self.channel.registerObject(name, obj)
        log.info("registered channel object %s on route=%s", name, self.route)

    def start(self) -> None:
        target = paths.ui_file(self.page_rel)
        if not target.exists():
            message = f"页面资源缺失: {target}"
            log.error(message)
            self.loadFailed.emit(message)
            return
        url = QUrl.fromLocalFile(str(target.resolve()))
        log.info("loading %s", url.toString())
        self.view.load(url)

    def is_loaded(self) -> bool:
        return self._loaded

    # -------------------------------------------------------------- internal
    def _on_load_finished(self, ok: bool) -> None:
        if not ok:
            log.error("loadFinished=False for %s (page=%s)", self.route, self.page_rel)
            self.loadFailed.emit(f"{self.route} 页面加载失败")
            return
        self._loaded = True
        log.info("loadFinished=True route=%s", self.route)
        # 让首帧先绘制完再通知外壳 show()，避免白闪
        QTimer.singleShot(0, self.ready.emit)
