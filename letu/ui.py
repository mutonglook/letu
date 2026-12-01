"""乐图 LeTu — 应用主控（MainWindow）。

v2.0 的定位变了：主窗口就是**看图窗口**（`ViewerWindow`，无边框、Win11 照片风格）。
截图、识别、翻译都不再占界面，改由快捷键 / 托盘 / 看图窗口底部的胶囊按钮触发。

这个类只做"编排"：
    - 注册全局快捷键，把按键映射到动作
    - 抓屏 → 标注 → 存盘 / 复制 的流程串接
    - OCR / 翻译 / 文档翻译 / 划词（翻译·朗读·词典）
    - 托盘菜单、主题切换、设置窗口

界面本身在 `viewer_window.py`，浮窗在 `selection.py`，都只通过信号与这里对话。
"""
from __future__ import annotations

import ctypes
import subprocess
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, QRect, Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QAction, QCursor, QGuiApplication, QImage
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QLabel, QMenu,
                               QMessageBox, QSystemTrayIcon, QWidget)

from . import commands as cmd_reg, formats, ocr as ocr_mod, output, theme
from . import translate as tr_mod
from .aio import run_async
from .capture import (Annotator, CaptureOverlay, ColorPicker, PinWindow, Ruler,
                      save_image)
from .config import APP_NAME, APP_VERSION, HOTKEY_LABELS, settings
from .palette import CommandPalette
from .dialogs import BatchDialog, DuplicateDialog
from .editor import EditorDialog
from .frameless import TitleStrip, set_topmost
from .hotkey import HotkeyManager
from .icons import app_icon
from .recorder import RecordOptions, RecorderBar
from .scrollcap import RegionPicker, ScrollCaptureBar
from .selection import DictionaryWindow, SelectionPopup, TextResultWindow
from .settings_dialog import SettingsDialog
from .textpick import TextPicker
from .viewer_window import ViewerWindow
from .ui_shell.contracts import TOAST_MS
from .ui_shell.title_strip import TitleStripView
from .ui_shell.theme_mode import ThemeModeResolver
from .ui_shell.update_panels import (UpdateProgressCard, UpdatePromptCard,
                                     UpdateResultCard)
from .updater.apply import ApplyResult
from .updater.controller import UpdateController, UpdateState

MAX_SELECTION = 5000


class MainWindow(ViewerWindow):
    def __init__(self):
        super().__init__()
        self.hotkeys: HotkeyManager | None = None
        self._overlay: QWidget | None = None
        self._after_capture: str | None = None
        self._popup: SelectionPopup | None = None
        self._picker: QWidget | None = None
        self._pending_windows: list[QWidget] = []
        self._was_visible = False
        self._toast_label: QLabel | None = None
        self._settings_dlg: SettingsDialog | None = None
        self._restored = False
        self._text_picker: TextPicker | None = None
        self._last_picked_text = ""
        self._palette: CommandPalette | None = None

        # v2.5：界面只发命令 id，所有执行路径（底栏 / 更多菜单 / 托盘 /
        # Ctrl+K 面板 / 设置页命令清单）汇到同一个 dispatch。
        self.request_command.connect(self.dispatch)
        self.request_palette.connect(self.open_palette)

        # 看图窗口上的按钮 → 应用级动作
        self.request_open.connect(self.open_dialog)
        self.request_settings.connect(self.open_settings)
        self.request_copy.connect(self.copy_current_image)
        self.request_edit.connect(self.edit_current)
        self.request_ocr.connect(self.ocr_current)
        self.request_translate.connect(self.translate_current)
        self.request_info.connect(self.show_info)
        self.request_frames.connect(lambda: self.gif_frames(self.current_path()))
        self.request_compare.connect(self.compare)
        self.request_slideshow.connect(self.slideshow)
        self.request_capture.connect(self.start_region)
        self.request_pick_text.connect(lambda: self.start_pick_text(False))
        self.request_pick_translate.connect(self.translate_copied_text)
        self.request_print.connect(self.print_current)
        self.request_wallpaper.connect(self.set_wallpaper)

        self._build_tray()
        # v2.6：更新控制器与提示卡保活；检查定时器由 main.py 正常启动时挂载。
        self._updater = UpdateController(self)
        self._theme_resolver = ThemeModeResolver(self)
        self._theme_resolver.changed.connect(self._on_system_theme_changed)
        self._prompt_card = UpdatePromptCard(self)
        self._progress_card = UpdateProgressCard(self)
        self._result_card = UpdateResultCard(self)
        self._prompt_card.chosen.connect(self._choose_update)
        self._progress_card.cancelled.connect(self._cancel_update)
        self._result_card.open_log.connect(self._open_update_log)
        self._updater.stateChanged.connect(self._on_update_state)
        self._updater.available.connect(self._on_update_available)
        self._updater.prompt.connect(self._on_update_prompt)
        self._updater.progress.connect(self._on_update_progress)
        self._updater.finished.connect(self._on_update_finished)
        self._updater.status.connect(self._on_update_status)
        self._restore_last()
        self.apply_theme()
        # 空闲时把 OCR 模型烫热（首次加载要 4~5 秒），别让用户点"识别"时干等
        QTimer.singleShot(2200, self._warm_ocr)

    def _warm_ocr(self):
        if not settings.ocr.get("warmup", True):
            return
        run_async(ocr_mod.warmup, lambda _ok: None, lambda _msg: None)

    # ------------------------------------------------------------ 主题
    def apply_theme(self, mode: str | None = None):
        """切换皮肤：重建全局 QSS + 刷新图标颜色（控件不用重建）。"""
        wanted = mode or settings.theme
        from .ui_shell.theme_mode import ThemeModeResolver
        effective = ThemeModeResolver.effective(wanted)
        theme.apply(QGuiApplication.instance(), effective, bool(settings.glass))
        super().apply_theme()
        self._sync_glass_all()
        dlg = getattr(self, "_settings_dlg", None)
        if dlg is not None:
            dlg.refresh_theme_icons()
        pal = getattr(self, "_palette", None)
        if pal is not None:
            pal.refresh_theme()

    @Slot(str)
    def _on_system_theme_changed(self, _mode: str):
        if settings.theme == "system":
            self.apply_theme("system")

    def start_update_checks(self) -> None:
        """main.py 正常启动时调用：30s 延迟 + 24h 间隔（关闭时零联网）。"""
        self._updater.start_delayed_check()
        if settings.theme == "system":
            self._theme_resolver.watch(self)

    def show_apply_result(self) -> None:
        """辅助进程写回结果后，下次启动读一次并出 toast（读完即删）。"""
        result = self._updater.read_apply_result()
        if result is None:
            return
        if result.ok:
            self.toast(f"已更新到 {result.version}", 4000)
        else:
            tip = "更新失败，已回退：" + result.error
            if "图库" in result.error:
                tip += "（程序文件已回退，图库数据未改动）"
            self.toast(tip + " · 可在设置里查看日志", 6000)

    # ------------------------------------------------------------ 云端更新
    @Slot(str)
    def _on_update_state(self, state: str):
        if state in ("Downloading", "Verifying"):
            self._progress_card.show()
        elif state not in ("Applying", "RollingBack"):
            self._progress_card.hide()

    @Slot(str)
    def _on_update_status(self, msg: str):
        self.tray.setToolTip(f"{APP_NAME} · {msg}")

    @Slot(object)
    def _on_update_available(self, info: dict):
        self._on_update_prompt("available", info)

    @Slot(str, object)
    def _on_update_prompt(self, mode: str, info: dict):
        if mode != "available":
            return
        self._prompt_card.show_available(info if isinstance(info, dict) else {})
        self._place_update_card(self._prompt_card)

    @Slot(int, int, str)
    def _on_update_progress(self, pct: int, total: int, label: str):
        self._progress_card.show_progress(pct, total, label)
        self._place_update_card(self._progress_card)

    @Slot(object)
    def _on_update_finished(self, result: ApplyResult):
        if not isinstance(result, ApplyResult) or result.ok:
            return
        self._result_card.show_result(result.error or "更新未完成，详情见 update.log")
        self._place_update_card(self._result_card)

    @Slot(str)
    def _choose_update(self, mode: str):
        self._prompt_card.hide()
        self._updater.choose(mode)

    @Slot()
    def _cancel_update(self):
        self._updater.cancel_download()
        self._progress_card.hide()

    def _check_update(self):
        # 用户主动点「检查更新」：强制联网，不受 24h 自动节流限制
        self._updater.check_now(force=True)

    def _rollback_update(self):
        self._updater.rollback()

    def _open_update_log(self):
        self._updater.open_log()

    def _place_update_card(self, card: QWidget) -> None:
        """右下角非模态浮卡，不抢焦点、不压画布。"""
        try:
            screen = QGuiApplication.primaryScreen()
            if screen is None:
                return
            geom = screen.availableGeometry()
            card.move(geom.right() - card.width() - 16,
                      geom.bottom() - card.height() - 16)
        except Exception:
            pass

    def _sync_glass_all(self):
        """换肤 / 切换磨玻璃后同步所有顶层窗（含设置窗、结果窗、截图窗）。

        正常启动由 main.py 置 letu_v3_shell=True 激活 v3 玻璃策略；直接构造
        窗口的自动化脚本保持 v2.5.1 实色基线，避免命中测试与截图断言漂移。
        """
        from . import glass
        from .ui_shell.contracts import GlassPolicy

        app = QGuiApplication.instance()
        v3 = bool(app is not None and app.property("letu_v3_shell"))
        for w in QApplication.topLevelWidgets():
            # 只处理自家无边框窗口；别去碰 QMenu / QToolTip 这类临时顶层控件，
            # 对它们调 winId() 会凭空造出原生窗口句柄。
            if not hasattr(w, "_sync_glass"):
                continue
            try:
                if v3 and hasattr(w, "resync_shell"):
                    w.resync_shell(bool(settings.glass))
                else:
                    policy = GlassPolicy()
                    w._glass_policy = policy
                    w._sync_glass()
                fn = getattr(w, "refresh_theme_icons", None)
                if fn is not None:
                    fn()
                for strip in w.findChildren(TitleStripView):
                    strip.refresh_theme()
            except Exception:
                pass

    def _cleanup(self) -> None:
        """退出顺序（R8）：先落盘设置 → 通知更新器 → 再关线程池。"""
        settings.save()
        try:
            self._updater.shutdown()
        except Exception:
            pass
        try:
            self._theme_resolver.stop()
        except Exception:
            pass

    # ------------------------------------------------------------ 托盘
    def _build_tray(self):
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(APP_NAME)
        self._tray_menu = QMenu()
        self.tray.setContextMenu(self._tray_menu)
        self.tray.activated.connect(self._on_tray)
        self.fill_tray_menu()
        self.tray.show()

    def _on_tray(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_main()

    def fill_tray_menu(self):
        """托盘也读同一份注册表：改键 / 新增功能时不再需要手工同步第二份清单。"""
        m = self._tray_menu
        m.clear()
        m.addAction("打开图片…", self.open_dialog)
        m.addAction("显示主窗口", self.show_main)
        m.addSeparator()
        for group in cmd_reg.GROUPS:
            items = [c for c in cmd_reg.by_group(group)
                     if c.id not in ("quick_view", "show_main")]
            if not items:
                continue
            sub = m.addMenu(group)
            for c in items:
                seq = cmd_reg.shortcut_text(c)
                act = QAction(f"{c.title}\t{seq}" if seq else c.title, sub)
                act.triggered.connect(lambda _=False, cid=c.id: self.dispatch(cid))
                sub.addAction(act)
        m.addSeparator()
        # v2.5.2：键位从注册表读，改键后重建托盘菜单时不再显示旧组合
        pal_cmd = cmd_reg.get("command_palette")
        pal_seq = cmd_reg.shortcut_text(pal_cmd) if pal_cmd is not None else ""
        m.addAction(f"搜索全部功能…（{pal_seq}）" if pal_seq else "搜索全部功能…",
                    self.open_palette)
        self._act_top = m.addAction("窗口置顶（被其它窗口挡住时开启）")
        self._act_top.setCheckable(True)
        self._act_top.setChecked(self.is_always_on_top())
        self._act_top.triggered.connect(self.set_always_on_top)
        m.addSeparator()
        m.addAction("设置…", self.open_settings)
        m.addAction("打开截图目录", self.open_save_dir)
        m.addSeparator()
        m.addAction("退出乐图", self._quit)

    def _quit(self):
        try:
            from . import translate as t
            t.stop_speaking()
        except Exception:
            pass
        settings.save()
        if self.hotkeys is not None:
            self.hotkeys.unregister_all()
        self.tray.hide()
        QGuiApplication.instance().quit()

    # ------------------------------------------------------------ 提示条
    def _keep(self, w: QWidget):
        """非模态窗口统一挂在控制器上，别指望局部变量替 Qt 保管对象。"""
        self._pending_windows.append(w)
        try:
            w.destroyed.connect(lambda *_: self._drop_window(w))
        except Exception:
            pass
        return w

    def _drop_window(self, w):
        try:
            self._pending_windows.remove(w)
        except (ValueError, RuntimeError):
            pass

    def toast(self, msg: str, ms: int = TOAST_MS):
        if not msg:
            return
        # 取字浮层是置顶窗口，会把主窗的提示条盖住 → 转投它自己的提示条
        picker = getattr(self, "_text_picker", None)
        if picker is not None and picker.isVisible():
            picker.show_note(msg, ms)
            return
        if self._toast_label is None:
            lb = QLabel(self)
            lb.setObjectName("toast")
            lb.setWordWrap(False)
            self._toast_label = lb
        lb = self._toast_label
        lb.setText(msg)
        lb.adjustSize()
        lb.setFixedSize(lb.sizeHint().width() + 28, lb.sizeHint().height() + 16)
        stage = self._stage
        origin = stage.mapTo(self, QPoint(0, 0))
        # 提示条浮在图片上方、底栏上方，两者都不遮
        bar_h = getattr(self, "bar", None).height() if hasattr(self, "bar") else 0
        lb.move(origin.x() + (stage.width() - lb.width()) // 2,
                origin.y() + stage.height() - bar_h - lb.height() - 16)
        lb.raise_()
        lb.show()
        QTimer.singleShot(ms, lb.hide)

    # ------------------------------------------------------------ 窗口
    def _hide_for_capture(self):
        self._was_visible = self.isVisible() and not self.isMinimized()
        if self._was_visible:
            self.hide()

    def _restore_window(self):
        if getattr(self, "_was_visible", False):
            self.show_main()
        self._was_visible = False

    def show_main(self):
        self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        # 常驻置顶的第三方窗口（游戏 / 悬浮球）会把底部胶囊盖住，用户看到
        # 按钮却点不动。呼出主窗时先短暂抬进置顶组，需要常驻就用菜单开关。
        if not self.is_always_on_top():
            set_topmost(self, True)
            QTimer.singleShot(1400, self._end_temp_top)

    def _end_temp_top(self):
        if not self.is_always_on_top():
            set_topmost(self, False)

    def _restore_last(self):
        """上次看的图还在就自动打开，让"看图软件"打开就有东西看。"""
        self._restored = True
        if not settings.viewer.get("restore_last", True):
            return
        p = Path(settings.last_image) if settings.last_image else None
        if p and p.is_file():
            QTimer.singleShot(30, lambda: self.open_path(p))

    # ------------------------------------------------------------ 快捷键
    def reload_hotkeys(self) -> dict[str, bool]:
        mgr = self.hotkeys
        if mgr is None:
            return {}
        if not settings.hotkeys_enabled:
            mgr.unregister_all()
            return {}
        result = mgr.register_all(settings.hotkeys)
        failed = [HOTKEY_LABELS.get(k, k) for k, ok in result.items() if not ok]
        if failed:
            QTimer.singleShot(1200, lambda: self.toast(
                "这些快捷键被别的软件占用了：" + "、".join(failed), 5000))
        return result

    # ------------------------------------------------------------ 命令分发（v2.5）
    def dispatch(self, cid: str):
        """所有界面路径的唯一执行入口。

        底栏按钮、分组菜单、托盘、Ctrl+K 面板、设置页命令清单都发命令 id 到这里；
        全局热键仍走 handle_action（那是 Win32 线程消息，语义不同）。
        """
        c = cmd_reg.get(cid)
        if c is None:
            self.toast(f"未登记的命令：{cid}")
            return
        if c.needs_image and self.stack.currentWidget() is not self.view:
            self.toast("先打开一张图片")
            return
        self._remember_command(cid)

        table = {
            # 创建
            "capture_region": lambda: self.start_capture("region"),
            "capture_window": lambda: self.start_capture("window"),
            "capture_full": lambda: self.start_capture("full"),
            "capture_delay": lambda: self.start_capture("region", delay=3),
            "capture_scroll": self.start_scroll_capture,
            "capture_record": self.start_record,
            "pin_clipboard": self.pin_clipboard,
            "color_picker": self.open_color_picker,
            "paste_image": self.paste_image,
            # 识别
            "ocr_current": self.ocr_current,
            "ocr_screen": lambda: self.start_capture("region", then="ocr"),
            "translate_current": self.translate_current,
            "translate_screen": lambda: self.start_capture("region", then="translate"),
            "translate_selection": lambda: self.grab_selection("translate"),
            "speak_selection": lambda: self.grab_selection("speak"),
            "lookup_selection": lambda: self.grab_selection("lookup"),
            "translate_doc": self.translate_document,
            "pick_text": lambda: self.start_pick_text(False),
            "pick_translate": self.translate_copied_text,
            # 编辑
            "edit": self.edit_current,
            "rotate": lambda: self.view.rotate(90),
            "flip_h": lambda: self.view.flip(True),
            "flip_v": lambda: self.view.flip(False),
            "reset_rotation": self.view.reset_rotation,
            # 输出
            "print": self.print_current,
            "wallpaper": lambda: self.set_wallpaper("fill"),
            "copy_image": self.copy_current_image,
            "save_as": self.save_current_as,
            "open_save_dir": self.open_save_dir,
            # 查看
            "open_image": self.open_dialog,
            "prev_image": self.prev,
            "next_image": self.next,
            "fit": self.view.fit,
            "actual_size": self.view.actual_size,
            "zoom_in": lambda: self.view.zoom(1.25),
            "zoom_out": lambda: self.view.zoom(1 / 1.25),
            "fit_window": self.fit_window_to_image,
            "fullscreen": self.toggle_fullscreen,
            "slideshow": self.slideshow,
            "info": self.show_info,
            "compare": self.compare,
            "frames": lambda: self.gif_frames(self.current_path()),
            "batch": self.batch_process,
            "duplicates": self.find_duplicates,
            "always_on_top": lambda: self.set_always_on_top(not self.is_always_on_top()),
            "quick_view": self.show_main,
            "show_main": self.show_main,
            # 系统
            "command_palette": self.open_palette,
            "settings": self.open_settings,
            "hotkeys_page": self.open_hotkeys_page,
            "check_update": self._check_update,
            "rollback_update": self._rollback_update,
            "open_update_log": self._open_update_log,
            "quit": self._quit,
        }
        fn = table.get(cid)
        if fn is None:
            self.toast(f"命令还没接上：{c.title}")
            return
        try:
            fn()
        except Exception as exc:
            QMessageBox.warning(self, "操作失败", f"{c.title} 出错：{exc}")

    def _remember_command(self, cid: str):
        """命令面板的「最近使用」，只存 id，改标题 / 改键都不影响。"""
        recent = [x for x in getattr(settings, "recent_commands", []) if x != cid]
        settings.recent_commands = [cid] + recent[:7]

    def open_palette(self):
        """Ctrl+K：复用同一个面板实例，避免反复开窗堆对象。"""
        if self._palette is None:
            self._palette = CommandPalette(self)
            self._palette.executed.connect(self.dispatch)
        self._palette.show_for(self, self.stack.currentWidget() is self.view)

    def open_hotkeys_page(self):
        self.open_settings()
        dlg = getattr(self, "_settings_dlg", None)
        if dlg is None:
            return
        for i in range(dlg.nav.count()):
            if "快捷键" in dlg.nav.item(i).text():
                dlg.nav.setCurrentRow(i)
                return

    def save_current_as(self):
        """把「屏幕上看到的那张」另存（含旋转 / 镜像 / 编辑结果）。"""
        img = self._output_image()
        if img is None or img.isNull():
            self.toast("先打开一张图片")
            return
        path = self.current_path()
        stem = path.stem if path is not None else "乐图图片"
        start = str(Path(settings.save_dir) / f"{stem}.png")
        f, _ = QFileDialog.getSaveFileName(
            self, "图片另存为", start,
            "PNG 图片 (*.png);;JPEG 图片 (*.jpg *.jpeg);;WEBP 图片 (*.webp);;BMP 图片 (*.bmp)")
        if not f:
            return
        out = img
        if Path(f).suffix.lower() in (".jpg", ".jpeg"):
            out = img.convertToFormat(QImage.Format.Format_RGB32)
        ok = out.save(f)
        self.toast(f"已另存为 {Path(f).name}" if ok else "保存失败，换个路径或格式试试", 3600)

    def handle_action(self, action: str):
        table = {
            "capture_region": lambda: self.start_capture("region"),
            "capture_window": lambda: self.start_capture("window"),
            "capture_full": lambda: self.start_capture("full"),
            "capture_delay": lambda: self.start_capture("region", delay=3),
            "capture_scroll": self.start_scroll_capture,
            "capture_record": self.start_record,
            "ocr_screen": lambda: self.start_capture("region", then="ocr"),
            "translate_screen": lambda: self.start_capture("region", then="translate"),
            "translate_selection": lambda: self.grab_selection("translate"),
            "speak_selection": lambda: self.grab_selection("speak"),
            "lookup_selection": lambda: self.grab_selection("lookup"),
            "translate_doc": self.translate_document,
            "quick_view": self.show_main,
            "pin_clipboard": self.pin_clipboard,
            "color_picker": self.open_color_picker,
            "show_main": self.show_main,
        }
        fn = table.get(action)
        if fn is None:
            self.toast(f"未实现的动作：{action}")
            return
        try:
            fn()
        except Exception as exc:
            QMessageBox.warning(self, "操作失败", f"{action} 出错：{exc}")

    # ------------------------------------------------------------ 截图
    def start_region(self):
        self.start_capture("region")

    def start_capture(self, mode: str = "region", delay: int = 0,
                      then: str | None = None):
        self._after_capture = then
        self._hide_for_capture()
        QTimer.singleShot(150, lambda: self._launch_overlay(mode, delay))

    def _launch_overlay(self, mode: str, delay: int):
        try:
            self._overlay = CaptureOverlay(mode, delay)
        except Exception as exc:
            QMessageBox.warning(self, "无法截图", f"屏幕抓取失败：{exc}")
            self._restore_window()
            return
        self._overlay.captured.connect(self._on_captured)
        self._overlay.cancelled.connect(self._restore_window)
        self._overlay.show()
        self._overlay.raise_()
        self._overlay.activateWindow()

    def _on_captured(self, img: QImage, area: QRect | None = None):
        if settings.auto_copy:
            QGuiApplication.clipboard().setImage(img)
        saved = ""
        if settings.auto_save:
            try:
                saved = save_image(img)
            except Exception as exc:
                self.toast(f"保存失败：{exc}")

        then = self._after_capture
        self._after_capture = None
        if then == "ocr":
            self.ocr_image(img)
            return
        if then == "translate":
            self.capture_translate(img)
            return
        if then == "pin":
            self.pin_image(img)
            self._restore_window()
            return

        # 默认走标注条：这就是 QQ 截图那套"框完直接标、标完发"的流程
        self.annotate(img, saved_note=saved, area=area)

    def annotate(self, img: QImage, saved_note: str = "", area: QRect | None = None):
        dlg = Annotator(img, saved_note=saved_note, area=area)
        try:
            dlg.exec()
        finally:
            res = dlg.result_image
            if res is not None:
                QGuiApplication.clipboard().setImage(res)
                if settings.auto_save:
                    try:
                        save_image(res, prefix="标注")
                    except Exception:
                        pass
                self.toast("标注结果已复制到剪贴板")
            self._restore_window()

    def start_scroll_capture(self):
        self._hide_for_capture()
        QTimer.singleShot(120, self._launch_scroll_picker)

    def _launch_scroll_picker(self):
        self._picker = RegionPicker("拖动选择要滚动截图的区域（如网页正文）")
        self._picker.picked.connect(self._on_scroll_region)
        self._picker.cancelled.connect(self._restore_window)
        self._picker.show()

    def _on_scroll_region(self, rect: QRect):
        bar = ScrollCaptureBar(rect)
        bar.finished.connect(self._on_scroll_done)
        bar.cancelled.connect(self._restore_window)
        bar.start()
        self._scroll_bar = bar

    def _on_scroll_done(self, img: QImage):
        QGuiApplication.clipboard().setImage(img)
        path = ""
        if settings.auto_save:
            try:
                path = save_image(img, prefix="长截图")
            except Exception:
                pass
        self.toast(f"长截图完成 {img.width()}×{img.height()}"
                   + (f" → {Path(path).name}" if path else ""))
        Annotator(img).exec()
        self._restore_window()

    def start_record(self):
        self._hide_for_capture()
        QTimer.singleShot(120, self._launch_record_picker)

    def _launch_record_picker(self):
        self._picker = RegionPicker("拖动选择要录制的区域")
        self._picker.picked.connect(self._on_record_region)
        self._picker.cancelled.connect(self._restore_window)
        self._picker.show()

    def _on_record_region(self, rect: QRect):
        opts = RecordOptions(rect=rect, fps=12, fmt="gif")
        bar = RecorderBar(opts)
        bar.done.connect(self._on_record_done)
        bar.cancelled.connect(self._restore_window)
        bar.start()
        self._rec_bar = bar

    def _on_record_done(self, path: str):
        self.toast(f"录制已保存：{Path(path).name}")
        self._restore_window()

    def open_color_picker(self):
        self._hide_for_capture()
        p = ColorPicker()
        p.picked.connect(self._on_color_picked)
        p.show()
        self._picker = p

    def _on_color_picked(self, hexv: str):
        self.toast(f"已复制颜色 {hexv}")
        QTimer.singleShot(60, self._restore_window)

    def open_ruler(self):
        self._hide_for_capture()
        r = Ruler()
        r.show()
        self._ruler = r
        QTimer.singleShot(300, lambda: self._watch_ruler(r))

    def _watch_ruler(self, r: QWidget):
        try:
            if r.isVisible():
                QTimer.singleShot(400, lambda: self._watch_ruler(r))
            else:
                self._restore_window()
        except RuntimeError:
            self._restore_window()

    # ------------------------------------------------------------ 识别 / 翻译
    def ocr_image(self, img: QImage):
        self.toast("正在识别文字…")
        lang = settings.ocr.get("lang", "ch")

        def work():
            blocks = ocr_mod.recognize(img, lang)
            return ocr_mod.blocks_to_text(blocks), len(blocks)

        def done(res):
            text, n = res
            self._restore_window()
            if not text.strip():
                QMessageBox.information(self, "没识别到文字",
                                        "这块区域里没有可识别的文字。\n"
                                        "试试放大区域、或先把文字调大一点再截。")
                return
            dlg = ImageResultDialogEx("文字识别", text, "", f"{n} 个文本块")
            self._keep(dlg)
            dlg.show()
            dlg.raise_()

        def fail(msg):
            self._restore_window()
            QMessageBox.warning(self, "识别失败", msg)

        run_async(work, done, fail)

    def ocr_current(self):
        path = self.current_path()
        if path is None or self.view.has_transform():
            img = self.view.displayed_image()
            if img is None:
                self.toast("先打开一张图片")
                return
            self.ocr_image(img)
            return
        try:
            img = formats.load(path).image
        except Exception as exc:
            QMessageBox.warning(self, "打不开", str(exc))
            return
        self.ocr_image(img)

    def capture_translate(self, img: QImage):
        self.toast("正在识别并翻译…")
        translator = tr_mod.Translator()
        s = settings.translate.get("source", "auto")
        t = settings.translate.get("target", "zh-CN")
        lang = settings.ocr.get("lang", "ch")

        def work():
            blocks = ocr_mod.recognize(img, lang)
            text = ocr_mod.blocks_to_text(blocks)
            if not text.strip():
                raise RuntimeError("没有识别到文字。可以放大区域或提高对比度后重截。")
            pairs = ocr_mod.translate_blocks(blocks, translator, s, t)
            return text, "\n".join(out for _b, out in pairs), translator.engine.name

        def done(res):
            text, translated, engine = res
            self._restore_window()
            d = ImageResultDialogEx("截图翻译", text, translated, engine)
            self._keep(d)
            d.show()
            d.raise_()

        def fail(msg):
            self._restore_window()
            QMessageBox.warning(self, "翻译失败", msg)

        run_async(work, done, fail)

    def translate_current(self):
        path = self.current_path()
        img = None
        if path is not None and not self.view.has_transform():
            try:
                img = formats.load(path).image
            except Exception:
                img = None
        if img is None:
            img = self.view.displayed_image()
        if img is None:
            self.toast("先打开一张图片")
            return
        self.capture_translate(img)

    # ------------------------------------------------------------ 光标取字 / 复制后翻译
    def start_pick_text(self, translate: bool = False):
        """在看图画布上拉起取字层：框选 → OCR → 复制到剪贴板。

        translate=True 时，识别结果还会顺手翻译并弹出结果窗。
        """
        if self.view.current_page is None:
            self.toast("先打开一张图片")
            return
        old = getattr(self, "_text_picker", None)
        if old is not None:
            try:
                old.close()
            except RuntimeError:
                pass
        self._text_picker = None

        def on_result(text: str, translated: str, error: str):
            if error:
                self.toast(f"取字失败：{error}", 4500)
                return
            if not text:
                self.toast("这块区域没识别到文字，换一块或把框拉大一点", 4200)
                return
            self._last_picked_text = text
            preview = " ".join(text.split())[:28]
            if translate and translated:
                d = ImageResultDialogEx("取字翻译", text, translated, "已复制到剪贴板")
                self._keep(d)
                d.show()
                d.raise_()
                self.toast(f"已复制并翻译：{preview}…", 4200)
            else:
                self.toast(f"已复制 {len(text)} 字：{preview}… 点「复制后翻译」可翻译", 4200)

        picker = TextPicker(self.view, on_result, translate=translate)
        try:
            picker.destroyed.connect(lambda *_: setattr(self, "_text_picker", None))
        except Exception:
            pass
        self._text_picker = picker
        picker.show()
        picker.raise_()
        picker.activateWindow()
        picker.setFocus()
        self.toast("取字模式：在图片上拖框选文字 · Esc 退出", 4200)

    def translate_copied_text(self):
        """「复制后翻译」：优先翻译剪贴板里刚复制的图片文字。

        剪贴板为空时不再干瞪眼，自动切到"取字并翻译"，让用户框一块文字。
        """
        text = QGuiApplication.clipboard().text().strip()
        if not text:
            text = getattr(self, "_last_picked_text", "").strip()
        if not text:
            self.toast("剪贴板里没有文字，已进入取字并翻译：请框选图片上的文字", 4500)
            self.start_pick_text(translate=True)
            return
        self._translate_plain_text(text)

    def _translate_plain_text(self, text: str):
        if len(text) > MAX_SELECTION:
            text = text[:MAX_SELECTION]
        self.toast("正在翻译复制的文字…")
        src = settings.translate.get("source", "auto")
        tgt = settings.translate.get("target", "zh-CN")

        def work():
            translator = tr_mod.Translator()
            return translator.translate(text, src, tgt).text, translator.engine.name

        def done(res):
            out, engine = res
            d = ImageResultDialogEx("复制后翻译", text, out or "（空）", engine)
            self._keep(d)
            d.show()
            d.raise_()

        def fail(msg):
            self.toast(f"翻译失败：{msg}", 4500)

        run_async(work, done, fail)

    def translate_document(self):
        f, _ = QFileDialog.getOpenFileName(
            self, "选择要翻译的文档", str(Path.home() / "Documents"),
            "文档 (*.docx *.pptx *.pdf);;所有文件 (*.*)")
        if not f:
            return
        src = Path(f)
        out_dir = Path(settings.save_dir)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            QMessageBox.warning(self, "保存目录不可用", str(exc))
            return
        target = out_dir / f"{src.stem}_译文{src.suffix}"
        translator = tr_mod.Translator()
        s = settings.translate.get("source", "auto")
        t = settings.translate.get("target", "zh-CN")
        self.toast(f"正在翻译 {src.name} …（大文档需要一会儿）", 6000)

        def work():
            ext = src.suffix.lower()
            if ext == ".docx":
                return tr_mod.translate_docx(src, target, translator, s, t, True)
            if ext == ".pptx":
                return tr_mod.translate_pptx(src, target, translator, s, t)
            if ext == ".pdf":
                return tr_mod.translate_pdf(src, target, translator, s, t)
            raise RuntimeError("目前支持 .docx / .pptx / .pdf")

        def done(n):
            self.toast(f"已翻译 {n} 段 → {target.name}", 6000)
            try:
                subprocess.Popen(["explorer", "/select,", str(target)])
            except Exception:
                pass

        run_async(work, done, lambda m: QMessageBox.warning(self, "文档翻译失败", m))

    # ------------------------------------------------------------ 划词三件套
    def grab_selection(self, mode: str):
        """模拟 Ctrl+C 取词，再按 mode 分流：translate / speak / lookup。"""
        clip = QGuiApplication.clipboard()
        before_mime = clip.mimeData()
        snapshot: dict[str, object] = {}
        if before_mime is not None:
            for fmt in ("text/plain", "text/html"):
                if before_mime.hasFormat(fmt):
                    snapshot[fmt] = bytes(before_mime.data(fmt))
            if before_mime.hasImage():
                snapshot["image"] = QImage(clip.image())
            if before_mime.hasUrls():
                snapshot["urls"] = [u.toString() for u in before_mime.urls()]
        before_text = clip.text()

        user32 = ctypes.windll.user32
        # 剪贴板序列号：每次剪贴板内容变化系统都会 +1。用它判断"这次 Ctrl+C 到底
        # 有没有复制到东西"，比"文本有没有变"准——选中文字恰好等于剪贴板内容时会误判。
        try:
            seq = int(user32.GetClipboardSequenceNumber())
        except Exception:
            seq = -1
        VK_CONTROL, VK_C, KEYUP = 0x11, 0x43, 0x0002
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
        user32.keybd_event(VK_C, 0, 0, 0)
        user32.keybd_event(VK_C, 0, KEYUP, 0)
        user32.keybd_event(VK_CONTROL, 0, KEYUP, 0)

        QTimer.singleShot(180, lambda: self._read_selection(
            before_text, snapshot, seq, 0, mode))

    def _read_selection(self, before_text: str, snapshot: dict, seq: int = -1,
                        attempt: int = 0, mode: str = "translate"):
        clip = QGuiApplication.clipboard()
        text = clip.text().strip()
        try:
            changed = seq >= 0 and int(
                ctypes.windll.user32.GetClipboardSequenceNumber()) != seq
        except Exception:
            changed = text != before_text.strip()
        if not changed and attempt < 4:
            QTimer.singleShot(140, lambda: self._read_selection(
                before_text, snapshot, seq, attempt + 1, mode))
            return

        # 还原用户原来的剪贴板内容，别把人家复制的东西弄丢
        try:
            if snapshot:
                md = QMimeData()
                for fmt, data in snapshot.items():
                    if fmt == "image":
                        md.setImageData(data)
                    elif fmt == "urls":
                        md.setUrls([QUrl(u) for u in data])
                    else:
                        md.setData(fmt, data)
                clip.setMimeData(md)
        except Exception:
            pass

        if not text or (not changed and text == before_text.strip()):
            self.toast("没有选中文字（先在别的窗口选中一段文字，再按快捷键）")
            return
        if len(text) > MAX_SELECTION:
            text = text[:MAX_SELECTION]

        if mode == "speak":
            tr_mod.speak(text, self._guess_lang(text),
                         settings.speak_rate, settings.speak_volume)
            self.toast("正在朗读选中的文字")
        elif mode == "lookup":
            self.open_dictionary(text)
        else:
            self.show_selection_popup(text)

    @staticmethod
    def _guess_lang(text: str) -> str:
        return "zh-CN" if any("\u4e00" <= c <= "\u9fff" for c in text) else "en-US"

    def show_selection_popup(self, text: str):
        popup = SelectionPopup(text)
        popup.lookupRequested.connect(self.open_dictionary)
        popup.fullTextRequested.connect(self.open_full_translation)
        popup.show_at(QCursor.pos())
        if self._popup is not None:
            try:
                self._popup.close()
            except Exception:
                pass
        self._popup = popup

    def open_full_translation(self, original: str, translated: str):
        """「完整翻译」结果窗由主窗口保活，避免局部变量被 Qt 立即回收。"""
        dlg = TextResultWindow("划词翻译", original, translated)
        self._keep(dlg)
        dlg.show()
        dlg.raise_()

    def open_dictionary(self, word: str):
        word = (word or "").strip()
        if not word:
            self.toast("没有选中单词")
            return
        # 取第一个词，长句查词典没意义
        token = word.split()[0][:40] if word.split() else word[:40]
        dlg = DictionaryWindow(token)
        dlg.show()
        dlg.raise_()
        self._pending_windows.append(dlg)

    # ------------------------------------------------------------ 贴图
    def pin_image(self, img: QImage):
        w = PinWindow(img)
        w.show()
        self._pending_windows.append(w)

    def pin_clipboard(self):
        img = QGuiApplication.clipboard().image()
        if img.isNull():
            self.toast("剪贴板里没有图片")
            return
        self.pin_image(img)

    def paste_image(self):
        """把剪贴板里的图片作为当前图打开（空状态 Ctrl+V 键帽 / 命令面板入口）。"""
        img = QGuiApplication.clipboard().image()
        if img.isNull():
            self.toast("剪贴板里没有图片")
            return
        self.show_image(img)

    # ------------------------------------------------------------ 看图动作
    def _output_image(self) -> QImage | None:
        """给打印 / 壁纸用的当前图，优先读原文件（保留原始分辨率与色彩）。

        旋转 / 镜像过就必须用「屏幕上看到的那张」，否则打印出来还是横着的原图。
        """
        if self.view.has_transform():
            shown = self.view.displayed_image()
            if shown is not None:
                return shown
        path = self.current_path()
        if path is not None:
            try:
                return formats.load(path).image
            except Exception:
                pass
        return self.view.current_page

    def print_current(self):
        img = self._output_image()
        if img is None or img.isNull():
            self.toast("先打开一张图片")
            return
        name = self.current_path().name if self.current_path() else "乐图"
        ok, msg = output.print_image(self, img, name)
        self.toast(msg, 3200)

    def set_wallpaper(self, style: str = "fill"):
        img = self._output_image()
        if img is None or img.isNull():
            self.toast("先打开一张图片")
            return
        ok, msg = output.set_wallpaper(img, style)
        self.toast(msg if ok else f"设置失败：{msg}", 4200)

    def copy_current_image(self):
        path = self.current_path()
        if path is None or self.view.has_transform():
            img = self.view.displayed_image()
            if img is None:
                self.toast("没有可复制的图片")
                return
            QGuiApplication.clipboard().setImage(img)
            self.toast("已复制当前显示效果" if self.view.has_transform()
                       else "已复制到剪贴板")
            return
        try:
            img = formats.load(path).image
        except Exception as exc:
            QMessageBox.warning(self, "打不开", str(exc))
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        mime.setImageData(img)
        QGuiApplication.clipboard().setMimeData(mime)
        self.toast(f"已复制 {path.name}")

    def edit_current(self):
        path = self.current_path()
        img = self.view.displayed_image()
        if img is None:
            self.toast("先打开一张图片")
            return
        dlg = EditorDialog(img, path, self)
        result = dlg.exec()
        # 编辑器构造时就把 result_image 初始化成原图副本，只看非 None 会把
        # 「取消 / X / Esc」也当成确认，白白替换掉主窗口当前图片。
        if result == QDialog.DialogCode.Accepted and dlg.result_image is not None:
            self.show_image(dlg.result_image)
            self.toast("编辑结果已应用（原文件未改动，保存时另存）")

    def show_info(self):
        from .dialogs import ExifDialog
        path = self.current_path()
        if path is None:
            self.toast("先打开一张图片")
            return
        data = {}
        try:
            if path.suffix.lower() in formats.RASTER_EXTS:
                data = formats.read_exif(path)
        except Exception:
            data = {}
        ExifDialog(path, data, self).exec()

    def compare(self):
        files = self.files
        if len(files) < 2:
            QMessageBox.information(self, "需要两张图", "当前文件夹里只有一张图，没法对比。")
            return
        from .viewer import CompareDialog
        a = self.current_path() or files[0]
        b = next((f for f in files if f != a), None)
        CompareDialog(a, b, self).exec()

    def slideshow(self):
        if not self.files:
            self.toast("先打开一张图片")
            return
        from .viewer import SlideshowWindow
        w = SlideshowWindow(self.files, max(0, self.index))
        self._keep(w)
        w.show()

    def gif_frames(self, path: Path | str | None = None):
        if path is None:
            f, _ = QFileDialog.getOpenFileName(
                self, "选择动图", settings.save_dir,
                "动图 (*.gif *.webp *.apng *.tif *.tiff);;所有文件 (*.*)")
            if not f:
                return
            path = f
        path = Path(path)
        if path.suffix.lower() not in (".gif", ".webp", ".apng", ".tif", ".tiff"):
            self.toast("这个格式不是多帧动图")
            return
        out = QFileDialog.getExistingDirectory(self, "选择导出目录",
                                               str(Path(settings.save_dir) / "frames"))
        if not out:
            return
        frame_dir = Path(out) / f"{path.stem}_frames"
        frame_dir.mkdir(parents=True, exist_ok=True)

        def work():
            frames = formats.gif_frames(path)
            for i, f in enumerate(frames):
                f.save(str(frame_dir / f"frame_{i:04d}.png"))
            return len(frames)

        run_async(work, lambda n: self.toast(f"已导出 {n} 帧到 {frame_dir.name}"),
                  lambda e: QMessageBox.warning(self, "导出失败", e))

    def batch_process(self):
        files, _ = QFileDialog.getOpenFileNames(self, "选择要批量处理的图片",
                                                settings.save_dir, formats.QUICK_FILTER)
        if files:
            BatchDialog([Path(f) for f in files], self).exec()

    def find_duplicates(self):
        d = QFileDialog.getExistingDirectory(self, "选择要查重的目录", settings.save_dir)
        if not d:
            return
        folder = Path(d)
        try:
            files = [p for p in folder.iterdir() if p.is_file() and formats.supported(p)]
        except Exception as exc:
            QMessageBox.warning(self, "读不了目录", str(exc))
            return
        if len(files) < 2:
            self.toast("这个目录里图片太少，没什么可查的")
            return
        DuplicateDialog(files, self).exec()

    def open_save_dir(self):
        d = Path(settings.save_dir)
        d.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(d)])

    # ------------------------------------------------------------ 设置
    def open_settings(self):
        if self._settings_dlg is not None:
            self._settings_dlg.show()
            self._settings_dlg.raise_()
            self._settings_dlg.activateWindow()
            return
        dlg = SettingsDialog(self)
        # 关闭即销毁：否则每开关一次设置就多留一个隐藏顶层窗口，
        # 换肤 / 磨玻璃刷新会不断给它们创建原生句柄。
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dlg.themeChanged.connect(self.apply_theme)
        # v2.5.2：一个入口统一刷新全局热键 / 窗口 QShortcut / 托盘 / 命令面板
        dlg.hotkeysChanged.connect(self._on_hotkeys_changed)
        dlg.settingsChanged.connect(self._apply_viewer_settings)
        self._settings_dlg = dlg
        dlg.finished.connect(self._on_settings_closed)
        dlg.show()

    def _on_settings_closed(self, _result):
        self._settings_dlg = None

    def _on_hotkeys_changed(self):
        """改键后五处视图同步：全局注册、窗口 QShortcut、托盘、面板、设置清单。

        设置页内部自己会刷新命令清单，这里负责窗口外的四个消费者。
        """
        self.reload_hotkeys()
        self.fill_tray_menu()
        self.rebind_shortcuts()
        pal = getattr(self, "_palette", None)
        if pal is not None:
            pal.refresh_shortcuts()

    def _apply_viewer_settings(self):
        self.view.set_smooth(bool(settings.viewer.get("smooth", True)))
        # 磨玻璃开关在设置里可能被改；重建 QSS 并刷新 DWM 材质
        self.apply_theme()

    # ------------------------------------------------------------ 拖放
    def dropEvent(self, e):
        md = e.mimeData()
        if md.hasUrls():
            for url in md.urls():
                p = Path(url.toLocalFile())
                if p.is_file():
                    self.open_path(p)
                    return
                if p.is_dir():
                    self.toast(f"拖入的是文件夹：{p.name}（可以拖单个文件进来）")
                    return
        elif md.hasImage():
            img = QGuiApplication.clipboard().image()
            if not img.isNull():
                self.show_image(img)
                return
        super().dropEvent(e)


class ImageResultDialogEx(TextResultWindow):
    """识别 / 翻译结果窗的统一入口（无边框、可拖动）。"""

    def __init__(self, title: str, top: str, bottom: str = "", info: str = ""):
        super().__init__(title, top, bottom, info)
        self.setWindowIcon(app_icon())
