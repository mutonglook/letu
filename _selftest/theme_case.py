"""浅色主题自检：即时切换、持久化、三页面 + 覆盖层截图、状态图。

用法：python _selftest/theme_case.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SHOTS = Path(__file__).resolve().parent
PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"
SETTINGS = Path(os.environ.get("APPDATA", "")) / "Letu" / "settings.json"

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer",
)

from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from app import logging_setup  # noqa: E402
from app.bridge.app_bridge import resolve_theme  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402


def pump(milliseconds: int) -> None:
    deadline = time.time() + milliseconds / 1000.0
    while time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


def js(page, code: str):
    box: dict[str, object] = {"done": False, "value": None}

    def got(value) -> None:
        box["value"] = value
        box["done"] = True

    page.runJavaScript(code, got)
    deadline = time.time() + 6
    while not box["done"] and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    return box["value"]


def grab(widget, name: str) -> None:
    image = widget.grab()
    if not image.save(str(SHOTS / name)):
        raise RuntimeError(f"截图失败 {name}")


def main() -> int:
    logging_setup.install()
    backup = SETTINGS.with_suffix(".json.themebak")
    if SETTINGS.exists():
        shutil.copy2(SETTINGS, backup)

    failures: list[str] = []
    app = QApplication([])
    settings = Settings.defaults()
    window = MainWindow(settings=settings, dev=False)
    window.show_with_paths([str(PHOTO)])
    pump(1800)

    viewer_page = window.viewer_host.view.page()
    settings_page = window.settings_host.view.page()

    def root_theme(page) -> str:
        value = js(page, "document.documentElement.getAttribute('data-theme')")
        return str(value or "")

    def check(label: str, actual, expected) -> None:
        ok = actual == expected
        print(f"[theme] {label}: {actual!r} (期望 {expected!r}) {'OK' if ok else 'FAIL'}")
        if not ok:
            failures.append(label)

    def set_theme(value: str) -> None:
        raw = window.app_bridge.setTheme(json.dumps({"value": value}))
        payload = json.loads(raw) if isinstance(raw, str) else raw
        if not payload.get("ok"):
            raise RuntimeError(f"setTheme({value}) 失败: {payload}")
        pump(600)

    check("resolve(system) 可执行", resolve_theme("system") in ("dark", "light"), True)
    check("resolve(light)", resolve_theme("light"), "light")
    check("resolve(dark)", resolve_theme("dark"), "dark")

    check("初始 viewer 主题", root_theme(viewer_page), "dark")
    check("初始 settings 主题", root_theme(settings_page), "dark")

    # ---------- 浅色：右键菜单路径（AppBridge.setTheme） ----------
    set_theme("light")
    check("浅色 viewer 即时生效", root_theme(viewer_page), "light")
    check("浅色 settings 即时生效", root_theme(settings_page), "light")
    env = json.loads(window.app_bridge.getEnvInfo("{}"))
    check("getEnvInfo.theme", env["data"]["theme"], "light")
    check("getEnvInfo.resolved", env["data"]["resolved"], "light")
    check("lightSupported", env["data"]["lightSupported"], True)

    js(viewer_page, "__letu.loadImage()")
    for _ in range(40):
        if js(viewer_page, "!!(window.__letu.State.image && "
                           "document.getElementById('photo').classList.contains('ready'))"):
            break
        pump(150)
    print("[theme] light viewer state", js(
        viewer_page,
        "JSON.stringify({img:!!__letu.State.image,w:__letu.State.displayW,"
        "photo:document.getElementById('photo').className,"
        "wrap:document.getElementById('photoWrap').className})"
    ))
    js(viewer_page, "__letu.getIdle().bump(); "
                    "document.getElementById('win').classList.add('ui')")
    pump(200)
    grab(window, "ui-light-viewer.png")
    js(viewer_page, "__letu.openGallery()")
    pump(900)
    grab(window, "ui-light-gallery.png")
    js(viewer_page, "__letu.backToViewer()")
    pump(1600)
    window.show_settings("general")
    pump(800)
    grab(window, "ui-light-settings.png")

    # 状态图：测试专用样式，仅用于把 hover / 选中 / 禁用 / 焦点 四态同屏取证
    js(settings_page, """(function(){
      var s = document.createElement('style');
      s.id = 'theme-state-demo';
      s.textContent = '#state-demo{display:flex;gap:12px;padding:14px 0}'
        + '#state-demo div{flex:1;height:44px;border-radius:var(--r-sm);'
        + 'display:grid;place-items:center;font-size:12px;border:1px solid var(--line)}'
        + '#state-demo .hover{background:var(--hover-bg);color:var(--tx-1)}'
        + '#state-demo .selected{background:var(--accent-dim);color:var(--accent-fg)}'
        + '#state-demo .disabled{opacity:.38;color:var(--tx-2)}'
        + '#state-demo .focus{outline:2px solid var(--focus-ring);outline-offset:2px;'
        + 'color:var(--tx-1)}';
      document.head.appendChild(s);
      var host = document.getElementById('pageBody');
      var strip = document.createElement('div');
      strip.id = 'state-demo';
      [['hover','hover','悬停 Hover'],['selected','selected','选中 Selected'],
       ['disabled','disabled','禁用 Disabled'],['focus','focus','焦点 Focus']]
        .forEach(function (item) {
          var node = document.createElement('div');
          node.className = item[0];
          node.textContent = item[2];
          strip.appendChild(node);
        });
      host.insertBefore(strip, host.firstChild);
      return 'ok';
    })()""")
    pump(300)
    grab(window, "ui-light-states.png")
    js(settings_page, "var s=document.getElementById('theme-state-demo');if(s)s.remove();"
                      "var d=document.getElementById('state-demo');if(d)d.remove()")

    # ---------- 截图覆盖层跟随全局主题 ----------
    window.show_viewer()
    pump(400)
    if window.start_screenshot("theme-selftest"):
        pump(1400)
        overlay = getattr(window, "_overlay", None)
        if overlay is None:
            failures.append("截图覆盖层没起来")
        else:
            shot_page = overlay.host.view.page()
            check("覆盖层浅色令牌", root_theme(shot_page), "light")
            # 覆盖层 luma 反色机制必须独立存在
            js(shot_page, "JSON.stringify({luma:typeof Letu.shot.theme})")
            js(shot_page, "Letu.shot.select(260,150,660,420)")
            pump(900)
            grab(overlay, "ui-light-shot.png")
            js(shot_page, "Letu.shot.cancel()")
            pump(1200)
    else:
        failures.append("start_screenshot 返回 False")

    # ---------- 深色：设置页路径（SettingsBridge.set） ----------
    raw = window.settings_bridge.set(json.dumps({"key": "theme", "value": "dark", "origin": "ui"}))
    payload = json.loads(raw) if isinstance(raw, str) else raw
    print("[theme] settings.set(theme=dark)", payload)
    pump(700)
    check("深色 viewer 即时生效", root_theme(viewer_page), "dark")
    check("深色 settings 即时生效", root_theme(settings_page), "dark")
    for _ in range(30):
        if js(viewer_page, "!!(window.__letu.State.image && "
                           "document.getElementById('photo').classList.contains('ready'))"):
            break
        pump(150)
    js(viewer_page, "__letu.getIdle().bump(); "
                    "document.getElementById('win').classList.add('ui')")
    pump(200)
    grab(window, "ui-dark-viewer.png")
    js(viewer_page, "__letu.openGallery()")
    pump(900)
    grab(window, "ui-dark-gallery.png")
    js(viewer_page, "__letu.backToViewer()")
    pump(1600)
    window.show_settings("general")
    pump(700)
    grab(window, "ui-dark-settings.png")

    # 深色覆盖层对比图（luma 反色机制独立于全局主题，这里只取暗色底上的表现）
    window.show_viewer()
    pump(400)
    if window.start_screenshot("theme-selftest-dark"):
        pump(1400)
        overlay = getattr(window, "_overlay", None)
        if overlay is not None:
            shot_page = overlay.host.view.page()
            check("覆盖层深色令牌", root_theme(shot_page), "dark")
            js(shot_page, "Letu.shot.select(260,150,660,420)")
            pump(900)
            grab(overlay, "ui-dark-shot.png")
            js(shot_page, "Letu.shot.cancel()")
            pump(1200)

    # ---------- 跟随系统 ----------
    set_theme("system")
    expected = resolve_theme("system")
    check("system viewer 解析", root_theme(viewer_page), expected)
    check("system settings 解析", root_theme(settings_page), expected)

    # ---------- 持久化 ----------
    set_theme("light")
    window._settings_service.flush()
    data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    check("settings.json theme=light", (data.get("values") or {}).get("theme"), "light")
    reloaded = Settings.load()
    check("重启后仍是 light", reloaded.get("theme"), "light")

    window.request_close()
    pump(600)
    if backup.exists():
        shutil.copy2(backup, SETTINGS)
        backup.unlink()
        print("[theme] 原 settings.json 已还原")

    print(json.dumps({"failures": failures}, ensure_ascii=False))
    print("PASS 浅色主题" if not failures else "FAIL " + "; ".join(failures))
    app.quit()
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
