"""核心逻辑自测：图库索引 / 批量处理 / 重复图 / 编辑参数 / 滚动拼接。

不碰真实用户目录，全部在临时目录里造数据。
跑法：python tests/test_core.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtGui import QGuiApplication, QImage  # noqa: E402

app = QGuiApplication(sys.argv)

from letu import editor, library  # noqa: E402

fails: list[str] = []


def check(name: str, ok: bool, detail: str = ""):
    print(f"{'✓' if ok else '✗'} {name}{('  ' + detail) if detail else ''}")
    if not ok:
        fails.append(name)


def make_images(tmp: Path) -> list[Path]:
    from PIL import Image, ImageDraw
    paths = []
    for i in range(4):
        im = Image.new("RGB", (240 + i * 10, 160), (250, 250, 252))
        d = ImageDraw.Draw(im)
        d.rectangle([10, 10, 200, 140], outline=(47, 124, 246), width=3)
        d.text((30, 70), f"LE-TU-{i}", fill=(20, 20, 20))
        p = tmp / f"pic_{i}.png"
        im.save(p)
        paths.append(p)
    # 两张"重复图"：同一张图缩放后另存，感知哈希应判为同组
    base = Image.open(paths[0]).resize((180, 120))
    dup = tmp / "pic_0_copy.png"
    base.save(dup)
    paths.append(dup)
    return paths


def test_library(tmp: Path, files: list[Path]):
    db = tmp / "test.db"
    lib = library.Library(db)
    n = lib.index_folder(tmp, recursive=False)
    check("图库索引", n >= len(files), f"索引 {n} 个文件")

    recs = lib.query(folder=str(tmp))
    check("图库查询", len(recs) == n)

    lib.set_rating(str(files[0]), 5)
    lib.add_tag(str(files[0]), "封面")
    top = lib.query(folder=str(tmp), min_rating=5)
    check("评分与标签", len(top) == 1 and "封面" in top[0].tags)

    fav = lib.toggle_favorite(str(files[1]))
    check("收藏", fav and len(lib.query(folder=str(tmp), favorite_only=True)) == 1)
    check("标签汇总", "封面" in lib.all_tags())
    lib.close()


def test_batch(tmp: Path, files: list[Path]):
    out = tmp / "out"
    r1 = library.batch_convert(files, out, "webp", 88)
    check("批量转 WebP", r1.ok == len(files) and not r1.failed, f"{r1.ok} 个")

    r2 = library.batch_resize(files, out / "small", max_side=100)
    ok = r2.ok == len(files)
    if ok:
        from PIL import Image
        with Image.open(r2.outputs[0]) as im:
            ok = max(im.size) <= 100
    check("批量缩放", ok)

    r3 = library.batch_compress(files, out / "cmp", target_kb=60)
    ok = r3.ok == len(files)
    if ok:
        sizes = [Path(p).stat().st_size / 1024 for p in r3.outputs]
        ok = all(s < 200 for s in sizes)
    check("批量压缩", ok, f"最大 {max(sizes):.0f}KB" if r3.outputs else "")

    plan = library.batch_rename(files[:2], "IMG_{nnn}", 1, dry_run=True)
    check("改名预览", len(plan) == 2 and plan[0][1].name == "IMG_001.png")
    library.batch_rename(files[:2], "IMG_{nnn}", 1, dry_run=False)
    check("改名执行", (tmp / "IMG_001.png").exists())


def test_dedupe(tmp: Path):
    files = [p for p in tmp.glob("*.png")]
    groups = library.find_duplicates(files, threshold=6)
    check("重复图识别", any(len(g) > 1 for g in groups),
          f"{len(groups)} 组，最大组 {max((len(g) for g in groups), default=0)}")

    h1 = library.dhash(files[0])
    h2 = library.dhash(files[0])
    check("感知哈希稳定", h1 == h2 and h1 is not None)
    check("汉明距离自反", library.hamming(h1, h1) == 0)


def test_editor():
    img = QImage(400, 300, QImage.Format.Format_RGB32)
    img.fill(0xFF334455)
    p = editor.EditParams(brightness=30, contrast=20, saturation=-40, filter="黑白")
    out = editor.apply_params(img, p)
    check("编辑调色", out.width() == 400 and not out.isNull())

    p2 = editor.EditParams(crop=(10, 10, 100, 80), rotate=90)
    out2 = editor.apply_params(img, p2)
    check("裁剪+旋转", out2.width() == 80 and out2.height() == 100,
          f"{out2.width()}x{out2.height()}")

    p3 = editor.EditParams(wm_text="乐图", wm_pos="右下", wm_size=24, wm_tile=False)
    out3 = editor.apply_params(img, p3)
    check("水印", not out3.isNull())


def test_stitch():
    """造两张有重叠的竖图，验证拼接后的总高度。"""
    from PySide6.QtGui import QColor, QPainter
    from letu.scrollcap import Stitcher

    def band(start: int, h: int) -> QImage:
        im = QImage(200, h, QImage.Format.Format_RGB32)
        im.fill(QColor("#ffffff"))
        p = QPainter(im)
        for y in range(0, h, 10):
            p.fillRect(0, y, 200, 3, QColor((start + y) % 200, 80, 160))
        p.end()
        return im

    full = band(0, 600)
    a = full.copy(0, 0, 200, 300)
    b = full.copy(0, 200, 200, 300)      # 与 a 重叠 100 行
    st = Stitcher()
    st.add(a)
    st.add(b)
    check("滚动拼接", st.total_h == 500, f"总高 {st.total_h}（期望 500）")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="letu_core_"))
    print(f"临时目录 {tmp}\n")
    files = make_images(tmp)
    test_library(tmp, files)
    test_batch(tmp, files)
    test_dedupe(tmp)
    test_editor()
    test_stitch()
    print()
    if fails:
        print(f"失败 {len(fails)} 项：{', '.join(fails)}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
