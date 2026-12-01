"""开发工具：把当前图标集画成一张对照图，方便肉眼检查线条粗细与辨识度。

跑法：python tools/glyph_sheet.py
产物：docs/screenshots/0_glyphs.png（浅色一行、深色一行，各 20px 实际尺寸）
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

GLYPHS = ["prev", "next", "rotate", "edit", "ocr", "translate", "textpick",
          "copy", "folder_open", "print", "wallpaper", "more", "sliders",
          "select", "sq", "circle", "arrow", "pen", "hl", "text_tool",
          "number", "mosaic", "blur", "undo", "redo", "zoom_in", "zoom_out", "fit", "search"]


def main() -> int:
    app = QApplication(sys.argv)
    from letu import theme
    from letu.icons import app_pixmap, glyph_pixmap

    size, gap, box = 20, 62, 34
    w = box + gap * len(GLYPHS) + 24
    h = 220
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.fillRect(img.rect(), QColor("#ffffff"))

    f = QFont("Microsoft YaHei UI", 7)
    p.setFont(f)
    for row, (bg, fg, label) in enumerate([("#ffffff", "#3b3f45", "浅色"),
                                           ("#2b2b2b", "#c8ccd2", "深色")]):
        y = 10 + row * 100
        p.fillRect(QRectF(6, y - 4, w - 12, 92), QColor(bg))
        p.setPen(QColor(fg))
        p.drawText(QPointF(12, y + 76), label)
        for i, name in enumerate(GLYPHS):
            pm = glyph_pixmap(name, fg, size)
            x = 12 + i * gap
            p.drawPixmap(QPointF(x, y + 8), pm)
            p.drawText(QPointF(x - 6, y + 84), name[:9])

    # 应用图标各尺寸
    p.setPen(QColor("#5d5d5d"))
    for i, s in enumerate((16, 24, 32, 48, 64, 96)):
        p.drawPixmap(QPointF(14 + i * 62, 200 - (s // 2) - 8), app_pixmap(s))
    p.end()

    out = ROOT / "docs" / "screenshots" / "0_glyphs.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out))
    print("saved", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
