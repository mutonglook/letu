# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置 —— 产出 64 位 Windows 绿色版（onedir）。

为什么用 onedir 而不是 onefile：
    onefile 每次启动要把几百兆解压到临时目录，冷启动 8~15 秒，
    对"手比脑子快"的截图工具是致命的；onedir 启动 1~2 秒，杀软误报也更低。
    发布时把整个 dist/乐图 目录打成 zip 即可。

体积控制经验（踩过的坑）：
    ❌ collect_dynamic_libs("PySide6") —— 会把 Qt 全量 DLL（含 WebEngine 100MB+）搬进来，
       排除模块只影响 import，不影响手工收集的 DLL；最终目录会到 800MB+。
    ❌ collect_all(每个重包) —— 会把包自带 tests / samples / 版面 AI 模型 / 开发头文件
       一起塞进来。v2.5.1 实测 dist/乐图 = 545,672,327 B（520.4 MiB），其中
       _internal 528,806,385 B；大头是 cv2 127MB、pymupdf 104MB、onnxruntime 52MB。
    ✅ v2.5.2 改为"逐包精确收集 + 事后剪枝"：只收运行时真正会读的数据文件和
       动态库；保留 OCR 模型、PyMuPDF 渲染 DLL、cv2 视频编码 DLL、HEIC/RAW/DWG/PSD
       所需文件；剔除 tests/samples/i18n、PyMuPDF 版面 AI 的 40+MB onnx、开发头文件、
       我们没用的 AVIF/x265 编码库和 Qt Quick/QML 残留 DLL。UPX 依旧不开（杀软误报）。
       优化后体积以 QA 打包实测记录为准。
"""
import os
from pathlib import Path

from PyInstaller.utils.hooks import (collect_data_files, collect_dynamic_libs,
                                     collect_submodules)

ROOT = os.path.dirname(SPECPATH)
datas, binaries, hiddenimports = [], [], []


# ---------------------------------------------------------------------------
# v2.5.2 体积优化：收集前过滤 + 收集后剪枝
# ---------------------------------------------------------------------------
def _keep(item) -> bool:
    """返回 False 表示这个文件/模块对已声明能力没有贡献，不进包。"""
    path = str(item).replace("\\", "/")
    junk = ("/tests/", "/test/", "/samples/", "/examples/", "/docs/",
            "/doc/", "/__pycache__/", "/i18n/", "/mupdf-devel/")
    if any(p in path for p in junk):
        return False
    if path.endswith((".pyc", ".pyo", ".md", ".rst", ".ipynb")):
        return False
    # PDF 只做渲染 / 取字 / 转换，不用 PyMuPDF 的版面识别（table/layout AI）。
    # 这些 onnx 合计约 40MB，删掉不影响 PDF 预览、拆帧、文字提取。
    if "/pymupdf/layout/resources/onnx/" in path:
        return False
    return True


def _skip_module(name: str) -> bool:
    """submodule 收集时跳过工具 / 数据集 / 测试，避免把离线工具链搬进包。"""
    low = name.lower()
    skip = (".tests", ".test", ".samples", ".examples", ".tools", ".datasets",
            ".quantization", ".transformers", "._")
    return any(s in low for s in skip)


def _add_collected(pkg: str, *, with_submodules: bool = True) -> None:
    """精确收集一个第三方包：数据文件 + 动态库 + 必要隐藏模块。

    docx / pptx 是纯 Python + 少量模板；它们以前也在 collect_all 名单里，
    实际只需要模板数据，全量收集纯属浪费。edge_tts 同理（纯 Python）。
    """
    global datas, binaries, hiddenimports
    datas += [(src, dst) for src, dst in collect_data_files(pkg) if _keep(src)]
    binaries += [(src, dst) for src, dst in collect_dynamic_libs(pkg) if _keep(src)]
    if with_submodules:
        hiddenimports += [m for m in collect_submodules(pkg) if not _skip_module(m)]


# 必须带模型 / DLL / 模板的包。OCR 模型在 rapidocr_onnxruntime/models 下，
# 一定保留；onnxruntime 的 capi DLL、pymupdf 的 mupdfcpp64.dll、cv2 的
# opencv_videoio_ffmpeg*.dll（MP4 录制）也都在 collect_dynamic_libs 里。
for _pkg in ("rapidocr_onnxruntime", "onnxruntime", "pymupdf", "ezdxf",
             "psd_tools", "pillow_heif", "rawpy", "cv2", "docx", "pptx",
             "edge_tts"):
    try:
        _add_collected(_pkg)
    except Exception:
        # 某个可选包没装时不要中断打包，运行时有对应的降级分支
        pass

# ezdxf 的 addons.formats 会在运行时按扩展名再 import，静态扫描看不到；
# 显式列出来，保证 DWG / DXF 预览能力不因为"瘦身"而丢失。
hiddenimports += [
    "ezdxf", "ezdxf.bbox", "ezdxf.addons.drawing",
    "ezdxf.addons.drawing.config", "ezdxf.addons.drawing.layout",
    "ezdxf.addons.drawing.pymupdf",
]

datas += [
    (os.path.join(ROOT, "assets", "letu.ico"), "assets"),
    (os.path.join(ROOT, "assets", "letu.png"), "assets"),
]

hiddenimports += ["PySide6.QtSvg", "PySide6.QtPrintSupport", "edge_tts", "aiohttp"]

# v2.6.0：更新器 + 呈现层子包必须在 PYZ/TOC 里显式可见，
# 辅助进程 --apply-update / --selfcheck 走的是无界面分支，静态扫描看不到。
hiddenimports += [
    "letu.updater", "letu.updater.version", "letu.updater.manifest",
    "letu.updater.http", "letu.updater.verify", "letu.updater.backup",
    "letu.updater.apply", "letu.updater.log", "letu.updater.controller",
    "letu.ui_shell", "letu.ui_shell.contracts", "letu.ui_shell.title_strip",
    "letu.ui_shell.footer_bar", "letu.ui_shell.empty_state",
    "letu.ui_shell.theme_mode", "letu.ui_shell.update_panels",
]

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "tkinter", "matplotlib", "scipy", "pandas", "IPython", "pytest",
        # imageio_ffmpeg 自带 100MB+ ffmpeg 二进制；我们的 GIF 走 Pillow、
        # MP4 走 OpenCV，不需要它（recorder 里已做 Pillow 兜底）
        "imageio_ffmpeg", "imageio.plugins.ffmpeg", "imageio.plugins.pyav",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick", "PySide6.Qt3DCore", "PySide6.Qt3DRender",
        "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtQuick",
        "PySide6.QtQml", "PySide6.QtQuickWidgets", "PySide6.QtCharts",
        "PySide6.QtDataVisualization", "PySide6.QtDesigner", "PySide6.QtBluetooth",
        "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtSerialPort",
        "PySide6.QtTest", "PySide6.QtUiTools", "PySide6.QtHelp",
    ],
    noarchive=False,
)

# PySide6 的 hook 会把一些"可能用到"的 DLL 也带进来；我们已经排除了对应
# 模块，留下 DLL 只是死重量。按文件名剪掉，不影响 QtWidgets / QtSvg / QtPrintSupport。
_UNUSED_DLL_NAMES = {
    "opengl32sw.dll",           # 软件 OpenGL 回退，QGraphicsView 用不到
    "Qt6Quick.dll", "Qt6Qml.dll", "Qt6QmlMeta.dll",
    "Qt6QmlModels.dll", "Qt6QmlWorkerScript.dll", "Qt6Pdf.dll",
}
_kept_binaries = []
for entry in a.binaries:
    src = str(entry[0]).replace("\\", "/")
    name = Path(src).name
    if name in _UNUSED_DLL_NAMES or name.startswith("libx265-"):
        continue                 # x265 是 HEIC/AVIF *编码* 库，我们只解码 HEIC
    if "/PIL/_avif" in src:
        continue                 # AVIF 不在已声明能力里，HEIC 由 pillow_heif 提供
    _kept_binaries.append(entry)
a.binaries = _kept_binaries
a.datas = [e for e in a.datas if _keep(e[0])]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="乐图",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # UPX 会显著提高杀软误报率，宁可不压
    console=False,
    disable_windowed_traceback=False,
    icon=os.path.join(ROOT, "assets", "letu.ico"),
    version=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="乐图",
)
