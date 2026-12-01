"""格式引擎自测：现造样本文件，逐个过一遍 loader，打印 层级/引擎/尺寸。

跑法：  python tests/test_formats.py
要求：  无需显示器（QT_QPA_PLATFORM=offscreen 由脚本自行设置）
"""
from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtGui import QGuiApplication  # noqa: E402

app = QGuiApplication(sys.argv)

from letu import formats  # noqa: E402


def make_samples(tmp: Path) -> list[Path]:
    from PIL import Image, ImageDraw
    import pymupdf

    files: list[Path] = []
    base = Image.new("RGB", (320, 200), (245, 246, 248))
    d = ImageDraw.Draw(base)
    d.rectangle([20, 20, 300, 180], outline=(47, 124, 246), width=4)
    d.text((40, 90), "LeTu 乐图", fill=(20, 20, 20))
    files.append(_save(base, tmp / "sample.png", "PNG"))
    files.append(_save(base, tmp / "sample.jpg", "JPEG"))
    files.append(_save(base.convert("RGBA"), tmp / "sample.webp", "WEBP"))

    gif_frames = []
    for i in range(5):
        f = base.copy()
        ImageDraw.Draw(f).ellipse([20 + i * 40, 40, 90 + i * 40, 110], fill=(255, 120, 60))
        gif_frames.append(f)
    gif = tmp / "sample.gif"
    gif_frames[0].save(gif, save_all=True, append_images=gif_frames[1:], duration=120)

    (tmp / "sample.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="260">'
        '<rect width="400" height="260" fill="#ffffff"/>'
        '<circle cx="120" cy="130" r="80" fill="#2f7cf6"/>'
        '<text x="220" y="140" font-size="34" fill="#111">LeTu</text></svg>', "utf-8")
    files.append(tmp / "sample.svg")

    import ezdxf
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    msp.add_line((0, 0), (420, 0))
    msp.add_line((420, 0), (420, 297))
    msp.add_line((420, 297), (0, 297))
    msp.add_line((0, 297), (0, 0))
    msp.add_circle((210, 150), 70)
    msp.add_text("LETU CAD 图纸", height=12).set_placement((120, 60))
    msp.add_lwpolyline([(60, 220), (140, 220), (160, 250), (60, 250)], close=True)
    dxf = tmp / "sample.dxf"
    doc.saveas(dxf)
    files.append(dxf)

    pdf = pymupdf.open()
    for i in range(3):
        page = pdf.new_page(width=595, height=842)
        page.insert_text((72, 100), f"LeTu PDF page {i + 1}", fontsize=24)
    pdf.save(tmp / "sample.pdf")
    pdf.close()
    files.append(tmp / "sample.pdf")

    try:
        multi = [base.copy(), base.rotate(90, expand=True)]
        tif = tmp / "sample.tif"
        multi[0].save(tif, save_all=True, append_images=multi[1:])
        files.append(tif)
    except Exception:
        pass

    try:
        from psd_tools import PSDImage
        psd_img = Image.new("RGBA", (300, 180), (30, 30, 32, 255))
        dd = ImageDraw.Draw(psd_img)
        dd.ellipse([40, 40, 160, 160], fill=(255, 90, 60, 255))
        psd = PSDImage.frompil(psd_img)
        p = tmp / "sample.psd"
        psd.save(p)
        files.append(p)
    except Exception as exc:
        print(f"  (跳过 PSD 样本：{exc})")

    return [f for f in files if f.exists()]


def _save(img, path: Path, fmt: str) -> Path:
    img.save(path, fmt)
    return path


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="letu_test_"))
    files = make_samples(tmp)
    print(f"样本目录：{tmp}\n")
    ok = fail = 0
    print(f"{'文件':<16}{'层级':<8}{'引擎':<22}{'尺寸':<14}{'页/帧':<6}")
    print("-" * 74)
    for f in files:
        try:
            res = formats.load(f, max_side=1600)
            img = res.image
            print(f"{f.name:<16}{res.tier:<8}{res.engine:<22}"
                  f"{img.width()}x{img.height():<8}{res.page_count:<6}")
            if res.note:
                print(f"    └ {res.note.splitlines()[0]}")
            ok += 1
        except Exception as exc:
            print(f"{f.name:<16}FAIL  {type(exc).__name__}: {str(exc)[:90]}")
            fail += 1
            if os.environ.get("LETU_DEBUG"):
                traceback.print_exc()
    print("-" * 74)
    print(f"通过 {ok} / 失败 {fail}")
    print("\n运行期能力自检：")
    for k, v in formats.capability_report().items():
        print(f"  {k:<14}{'可用' if v else '缺失'}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
