"""导出正确性：落盘 PNG 与选区内容逐像素对照 + 标注真的画进了像素里。

步骤：
  1. 照片背景 → 唤起覆盖层 → 框选 400×300 → 打 9 类标注；
  2. 把 Python 侧的临时底图复制出来（会话结束会删）；
  3. 点「保存」→ 拿到落盘 PNG；
  4. 与底图对应区域逐像素对比：四角（没有标注的地方）必须完全一致，
     标注区域必须有足够多的变化像素 —— 证明 Pillow 真的把标注画上去了，
     而且坐标没整体偏移。

用法：
    python _selftest/shot_export_case.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SHOTS))

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer",
)

from PIL import Image, ImageChops  # noqa: E402
from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from shot_case import Backdrop  # noqa: E402  (复用背景窗口)

from app import logging_setup, paths  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

OUT = SHOTS / "_out" / "export"
ANNOTATIONS = [
    "{type:'rect',color:'#F0B429',width:3,points:[[18,18],[170,110]]}",
    "{type:'ellipse',color:'#F0B429',width:3,points:[[190,18],[330,110]]}",
    "{type:'line',color:'#E5484D',width:3,points:[[18,140],[150,140]]}",
    "{type:'arrow',color:'#E5484D',width:3,points:[[170,140],[330,140]]}",
    "{type:'marker',color:'#F0B429',width:24,opacity:.45,"
    "points:[[30,180],[90,190],[160,180]]}",
    "{type:'mosaic',color:'#F0B429',width:24,extra:{blockSize:8},"
    "points:[[200,170],[240,185],[280,170]]}",
    "{type:'text',color:'#FFFFFF',fontSize:16,text:'乐图截图',points:[[30,220]]}",
    "{type:'number',color:'#F0B429',value:1,points:[[180,225]]}",
    "{type:'zoom',color:'#F0B429',points:[[320,220]],extra:{radius:48,zoom:2}}",
]


def main() -> int:
    logging_setup.install()
    paths.ensure_dirs()
    if OUT.exists():
        for stale in OUT.glob("*.png"):
            stale.unlink()
    OUT.mkdir(parents=True, exist_ok=True)

    app = QApplication([])
    backdrop = Backdrop()
    backdrop.use_photo(SHOTS / "images" / "ridge-sunrise.jpg")
    backdrop.flash()

    settings = Settings.defaults()
    settings.values["screenshotDir"] = str(OUT)
    window = MainWindow(settings=settings, dev=False)
    window.settings.save = lambda: None
    window.show_with_paths([str(SHOTS / "images" / "ridge-sunrise.jpg")])
    time.sleep(1.0)

    def wait(seconds: float) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)

    def js(code: str):
        page = window._overlay.host.view.page()
        box: dict[str, object] = {}
        done = {"ok": False}

        def got(result) -> None:
            box["v"] = result
            done["ok"] = True

        page.runJavaScript(code, got)
        deadline = time.time() + 6
        while not done["ok"] and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        return box.get("v")

    window.start_screenshot("export-test")
    wait(5.0)
    overlay = window._overlay
    if overlay is None:
        print("FAIL 覆盖层没起来")
        return 1

    js("Letu.shot.select(220,150,400,300)")
    wait(0.6)
    for item in ANNOTATIONS:
        js(f"Letu.shot.annotate({item})")
    wait(0.6)

    # 底图（临时 PNG）复制一份留底
    base_path = overlay.bridge.service._image_path
    base_copy = SHOTS / "_base-export.png"
    if base_path and Path(base_path).exists():
        shutil.copyfile(base_path, base_copy)
        print(f"[ok] 底图已复制: {base_copy.name}")
    else:
        print("FAIL 拿不到底图临时文件")
        return 1

    js("Letu.shot.exportAs('save')")
    wait(3.0)
    deadline = time.time() + 6
    while time.time() < deadline:
        QApplication.processEvents()
        if getattr(window, "_overlay", None) is None:
            break
        time.sleep(0.03)

    saved = sorted(OUT.glob("乐图截图-*.png"))
    if not saved:
        print("FAIL 没有落盘文件")
        return 1
    target = saved[-1]
    print(f"[ok] 落盘: {target.name}")

    with Image.open(base_copy) as base_img, Image.open(target) as out_img:
        base = base_img.convert("RGB")
        out = out_img.convert("RGB")
        scale = int(round(out.width / 400.0)) or 1
        # 选区逻辑 (220,150,400,300) × scale
        box = (220 * scale, 150 * scale,
               220 * scale + out.width, 150 * scale + out.height)
        crop = base.crop(box)
        crop.resize((crop.width, crop.height)).save(SHOTS / "_export-crop.png")
        print(f"[ok] 尺寸: 落盘 {out.size} 底图裁剪 {crop.size} scale={scale}")

        diff = ImageChops.difference(crop, out).convert("L")
        values = list(diff.getdata())
        total = out.width * out.height
        changed = sum(1 for value in values if value > 12)
        identical = sum(1 for value in values if value == 0)
        # 标注不会盖满整张图：绝大多数像素应与底图**完全一致**（差 0），
        # 只要裁剪偏移了 1px，照片纹理会让几乎所有像素都不同 —— 所以这条能证明对齐。
        print(json.dumps({
            "size": list(out.size),
            "changedPixels": changed,
            "changedRatio": round(changed / total, 4),
            "identicalRatio": round(identical / total, 4),
        }, ensure_ascii=False, indent=2))

        failures: list[str] = []
        if out.size != (400 * scale, 300 * scale):
            failures.append(f"导出尺寸 {out.size} 不等于选区 {400 * scale}x{300 * scale}")
        if changed < total * 0.02:
            failures.append(f"标注像素太少（{changed}），可能没画上去")
        if identical / total < 0.80:
            failures.append(
                f"与底图完全一致的像素只占 {identical / total:.1%}，裁剪可能没对齐"
            )
        if failures:
            print("FAIL")
            for item in failures:
                print("  -", item)
            return 1
        print("PASS 导出像素与选区一致，标注已栅格化进 PNG")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
