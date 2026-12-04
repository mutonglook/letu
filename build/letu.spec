# -*- mode: python ; coding: utf-8 -*-
"""乐图 3.0 · PyInstaller 打包描述（onedir + 无控制台）。

目录约定：
  build/letu.spec      本文件
  build/build.ps1      一键打包脚本
  build/version_info.txt  Windows 版本资源

关键点：
  * onedir（不是 onefile）：QtWebEngine 的 icudtl.dat / *.pak / QtWebEngineProcess.exe
    在 onefile 下要解压到临时目录，冷启动会多 1–2 秒，且容易被杀软拦；
  * datas 必须收 `ui/`（HTML/CSS/JS 全部走 file:// 加载）和 `resources/`（图标、schema）；
  * `pillow_heif` 是二进制轮子（libheif），必须 collect_binaries 才不会 ImportError；
  * QtWebEngine 的 hiddenimports 少一个就会在运行时白屏。
"""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

ROOT = Path(SPECPATH).parent          # build/ -> 项目根
APP_NAME = "乐图"
BUNDLE_DIR = "乐图_v3.1.0"

datas = [
    (str(ROOT / "ui"), "ui"),
    (str(ROOT / "resources"), "resources"),
]

# pillow_heif 带 libheif / libde265 等原生库（PyInstaller 6 里没有
# collect_binaries 这个名字，等价物是 collect_all → datas + binaries + hiddenimports）
binaries = []
hidden_pkgs = []
try:
    heif_datas, heif_binaries, heif_hidden = collect_all("pillow_heif")
    datas += heif_datas
    binaries += heif_binaries
    hidden_pkgs += heif_hidden
except Exception as exc:              # noqa: BLE001 - 缺 wheel 时不该让打包整个挂掉
    print(f"[spec] collect_all('pillow_heif') failed: {exc}")
try:
    binaries += collect_dynamic_libs("PIL")
except Exception as exc:              # noqa: BLE001
    print(f"[spec] collect_dynamic_libs('PIL') failed: {exc}")

hiddenimports = [
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebChannel",
    "PySide6.QtNetwork",
    "PySide6.QtSvg",
    "PIL._imaging",
] + hidden_pkgs

# 明确排除：这些模块本工程一行都没用，但在装有 PySide6 全量包的环境里
# 会被 hook 顺手拖进来，白占 100MB+。
excludes = [
    "tkinter",
    "unittest",
    "pydoc_data",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtBluetooth",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtDesigner",
    "PySide6.QtGraphs",
    "PySide6.QtHelp",
    "PySide6.QtLocation",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtNfc",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtPositioning",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuickWidgets",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtSql",
    "PySide6.QtStateMachine",
    "PySide6.QtTest",
    "PySide6.QtTextToSpeech",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

# Qt 自带 40 多种语言的翻译（51MB），本工程只用中文界面 —— 只留 zh/en。
_KEEP_LANG = ("zh_CN", "zh_TW", "en")


def _prune(entries):
    kept = []
    for entry in entries:
        dest = str(entry[0]).replace("\\", "/")
        if "/translations/" in dest and not any(tag in dest for tag in _KEEP_LANG):
            continue
        kept.append(entry)
    return kept


a.datas = _prune(a.datas)
a.binaries = _prune(a.binaries)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                       # UPX 会破坏 Qt 的 DLL 签名，别开
    console=False,                   # --noconsole
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "resources" / "icon.ico"),
    version=str(ROOT / "build" / "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=BUNDLE_DIR,
)
