"""开发工具：把代码里画的应用图标导出成 assets/letu.png 与多尺寸 letu.ico。

跑法：python tools/make_icon.py
产物：
    assets/letu.png    256×256（README / 商店图用）
    assets/letu.ico    16/24/32/48/64/128/256 多尺寸（PyInstaller 的 exe 图标）

为什么要走这个脚本而不是直接放一张 png：
Windows 的 exe 图标、任务栏、托盘分别取不同尺寸，只塞一张 256 的图，
小尺寸会被系统硬缩，边缘糊成一团。多尺寸 ICO 每个规格都是现画的。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SIZES = (16, 24, 32, 48, 64, 128, 256)


def main() -> int:
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)          # QPixmap 需要 GUI 环境
    from letu.icons import app_pixmap

    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    tmp = assets / "_ico_tmp"
    tmp.mkdir(exist_ok=True)

    pngs = []
    for s in SIZES:
        pm = app_pixmap(s)
        p = tmp / f"{s}.png"
        pm.save(str(p), "PNG")
        pngs.append(p)

    app_pixmap(256).save(str(assets / "letu.png"), "PNG")

    from PIL import Image

    base = Image.open(pngs[-1]).convert("RGBA")
    base.save(str(assets / "letu.ico"), format="ICO",
              sizes=[(s, s) for s in SIZES])

    for p in pngs:
        p.unlink(missing_ok=True)
    tmp.rmdir()

    ico = assets / "letu.ico"
    print(f"saved {assets / 'letu.png'}  {assets / 'letu.png'}")
    print(f"saved {ico}  {ico.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
