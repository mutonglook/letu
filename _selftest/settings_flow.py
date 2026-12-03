"""设置页流程自检（T03 验收 3/4/7）。

全部走真实的 py.settings / py.app，顺序：
  1. 清空缓存 → 确认框取消（缓存大小不变）
  2. 恢复默认 → 确认框确认（39 项回到出厂值）
  3. 六类控件各写一个值（switch / segment / select / range / number / path）+ 快捷键
  4. 看图页即时生效：不重载页面即读到新值
  5. 检查更新 → toast「已是最新版本」+ 时间戳落库
  6. 设为默认 → 确认框取消（不写注册表）
  7. flush → 打印 settings.json 片段（重启后仍在的证据）

用法（建议指向临时目录，别写真实配置）：
    APPDATA=/c/temp/letu-persist python _selftest/settings_flow.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer",
)

from PySide6.QtCore import QCoreApplication, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import logging_setup, paths  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

RESULTS: dict[str, object] = {}
SHOT_DIR = Path(os.environ.get("TEMP", ".")) / "letu-shot-test"
MODALS: list[dict[str, object]] = []


def report(key: str, value: object) -> None:
    RESULTS[key] = value
    try:
        print(f"[flow] {key} = {json.dumps(value, ensure_ascii=False)}")
    except (TypeError, ValueError):
        print(f"[flow] {key} = {value}")


def unwrap(raw: str) -> object:
    envelope = json.loads(raw)
    return envelope.get("data")


def main() -> int:
    logging_setup.install()
    paths.ensure_dirs()
    SHOT_DIR.mkdir(parents=True, exist_ok=True)

    app = QApplication([])
    settings = Settings.defaults()
    window = MainWindow(settings=settings, dev=False)
    window.show_with_paths([])
    window.show_settings("perf")

    settings_page = window.settings_host.view.page()
    viewer_page = window.viewer_host.view.page()
    bridge = window.settings_bridge

    def js(page, code, then=None):
        page.runJavaScript(code, lambda result: then(result) if then else None)

    def set_value(key, value):
        payload = json.dumps({"key": key, "value": value, "origin": "ui"})
        data = unwrap(bridge.set(payload))
        report(f"set:{key}", data)
        return data

    def answer_modal(accept: bool, label: str, attempt: int = 0) -> None:
        dialog = QApplication.activeModalWidget()
        if dialog is None:
            if attempt > 45:
                report(f"modal:{label}", "not shown")
                return
            QTimer.singleShot(100, lambda: answer_modal(accept, label, attempt + 1))
            return
        entry = {
            "title": dialog.windowTitle(),
            "text": getattr(dialog, "text", lambda: "")(),
            "accepted": accept,
        }
        MODALS.append(entry)
        report(f"modal:{label}", entry)
        clicked = False
        if isinstance(dialog, QMessageBox) and accept:
            for button in dialog.buttons():
                if dialog.buttonRole(button) == QMessageBox.ButtonRole.AcceptRole:
                    button.click()
                    clicked = True
                    break
        if not clicked:
            if accept:
                dialog.accept()
            else:
                dialog.reject()

    # ------------------------------------------------------------------ 步骤
    def step_clear_cache_cancel() -> None:
        usage = unwrap(bridge.getCacheUsage("{}"))
        report("cache:before", usage)
        QTimer.singleShot(150, lambda: answer_modal(False, "clearCache"))
        js(
            settings_page,
            "document.querySelector('.row[data-key=\"cacheUsageBytes\"] "
            "[data-act=\"clearCache\"]').click();'clicked'",
        )
        QTimer.singleShot(2200, step_reset_confirm)

    def step_reset_confirm() -> None:
        js(settings_page, "Letu.settings.showPage('about');'about'")
        QTimer.singleShot(500, lambda: answer_modal(True, "reset"))
        QTimer.singleShot(700, lambda: js(
            settings_page,
            "document.querySelector('[data-act=\"reset\"]').click();'reset'",
        ))
        QTimer.singleShot(2400, step_after_reset)

    def step_after_reset() -> None:
        report(
            "resetBackToDefault",
            {
                "overlayOpacity": window._settings_service.get("overlayOpacity"),
                "scaleAlgorithm": window._settings_service.get("scaleAlgorithm"),
                "imageBorder": window._settings_service.get("imageBorder"),
            },
        )
        # 恢复默认之后再写 6 类控件，方便后面看 settings.json
        set_value("imageBorder", True)
        set_value("canvasBackground", "charcoal")
        set_value("scaleAlgorithm", "bicubic")
        set_value("overlayOpacity", 55)
        set_value("preloadNeighbors", 6)
        set_value("screenshotDir", str(SHOT_DIR))
        set_value("keyFitWindow", "Ctrl+F9")
        set_value("experienceProgram", True)
        QTimer.singleShot(900, step_live_viewer)

    def step_live_viewer() -> None:
        js(
            viewer_page,
            "JSON.stringify({opacity:__letu.State.settings.overlayOpacity,"
            "border:__letu.State.settings.imageBorder,"
            "noBorder:document.body.classList.contains('no-border'),"
            "charcoal:document.body.classList.contains('bg-charcoal'),"
            "fit:__letu.State.settings.keyFitWindow,"
            "alpha:getComputedStyle(document.documentElement)"
            ".getPropertyValue('--glass-alpha').trim()})",
            lambda result: (
                report("viewer:live", json.loads(result)),
                QTimer.singleShot(300, step_check_update),
            ),
        )

    def step_check_update() -> None:
        js(
            settings_page,
            "document.querySelector('[data-act=\"checkUpdate\"]').click();'update'",
        )
        QTimer.singleShot(1600, lambda: js(
            settings_page,
            "JSON.stringify({toast:document.getElementById('toast').textContent,"
            "shown:document.getElementById('toast').classList.contains('show'),"
            "checked:Letu.settings.state.values.updateLastChecked,"
            "desc:document.querySelector('.row[data-key=\"updateLastChecked\"] .d')"
            ".textContent})",
            step_update_report,
        ))

    def step_update_report(result) -> None:
        report("update", json.loads(result))
        QTimer.singleShot(200, lambda: js(settings_page, "Letu.settings.showPage('link');'link'"))
        QTimer.singleShot(700, lambda: answer_modal(False, "setDefaultApps"))
        QTimer.singleShot(900, lambda: js(
            settings_page,
            "document.querySelector('.row[data-key=\"assocRegistered\"] "
            "[data-act=\"setDefaultApps\"]').click();'default'",
        ))
        QTimer.singleShot(2600, step_pick_path)

    def step_pick_path() -> None:
        """路径行的「更改」必须弹系统目录对话框（react 到 pickFolder / pickSave）。"""
        js(settings_page, "Letu.settings.showPage('perf');'perf'")

        def watch(label: str, attempt: int = 0) -> None:
            dialog = QApplication.activeModalWidget()
            if dialog is None:
                if attempt > 45:
                    report(f"dialog:{label}", "not shown")
                    return
                QTimer.singleShot(100, lambda: watch(label, attempt + 1))
                return
            report(
                f"dialog:{label}",
                {"cls": type(dialog).__name__, "title": dialog.windowTitle()},
            )
            dialog.reject()

        QTimer.singleShot(800, lambda: watch("pickFolder"))
        QTimer.singleShot(1100, lambda: js(
            settings_page,
            "document.querySelector('.row[data-key=\"cacheDir\"] "
            "[data-act=\"pickPath\"]').click();'pick'",
        ))
        QTimer.singleShot(2800, step_pick_save)

    def step_pick_save() -> None:
        """默认保存位置走 pickSave：选一个目标文件后取所在目录。"""
        js(settings_page, "Letu.settings.showPage('ext');'ext'")

        def watch(label: str, attempt: int = 0) -> None:
            dialog = QApplication.activeModalWidget()
            if dialog is None:
                if attempt > 45:
                    report(f"dialog:{label}", "not shown")
                    return
                QTimer.singleShot(100, lambda: watch(label, attempt + 1))
                return
            report(
                f"dialog:{label}",
                {"cls": type(dialog).__name__, "title": dialog.windowTitle()},
            )
            dialog.reject()

        QTimer.singleShot(800, lambda: watch("pickSave"))
        QTimer.singleShot(1100, lambda: js(
            settings_page,
            "document.querySelector('.row[data-key=\"screenshotDir\"] "
            "[data-act=\"pickPath\"]').click();'pick'",
        ))
        QTimer.singleShot(2800, finish)

    def finish() -> None:
        window._settings_service.flush()
        target = paths.settings_file()
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        values = payload.get("values") or {}
        report("settingsFile", str(target))
        report(
            "persisted",
            {
                key: values.get(key)
                for key in (
                    "imageBorder",
                    "canvasBackground",
                    "scaleAlgorithm",
                    "overlayOpacity",
                    "preloadNeighbors",
                    "screenshotDir",
                    "keyFitWindow",
                    "experienceProgram",
                    "updateLastChecked",
                    "assocRegistered",
                )
            },
        )
        report("modals", MODALS)
        print("[flow] RESULT " + json.dumps(RESULTS, ensure_ascii=False))
        app.quit()

    QTimer.singleShot(2600, step_clear_cache_cancel)
    QTimer.singleShot(70000, app.quit)
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
