"""生成「截图演示」用的底图：一张有真实文字纹理的网页。

为什么要造这张图：马赛克只有在**有细节**的画面上才看得出效果，而自测图里
的 sample（ridge / forest / gradient）都是合成渐变，打码前后几乎没差别，
拿去给客户确认等于没演示。

用法：python _selftest/make_demo_page.py   → _selftest/images/demo-page.png
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "images" / "demo-page.png"
W, H = 1920, 1080

FONT = "C:/Windows/Fonts/msyh.ttc"
FONT_BOLD = "C:/Windows/Fonts/msyhbd.ttc"

TITLE = "乐图 3.0 · 使用说明"
LEAD = "第 4 章  截图与标注"
PARAS = [
    "按下 Ctrl+Shift+S 唤起覆盖层，拖拽框选要截取的区域；Esc 随时退出。",
    "选区建立后，工具条贴在选区右下角外侧；空间不足时自动翻到上方或内部。",
    "收起态只有四个键：保存、标注、复制、取消。复制是唯一的琥珀色主按钮。",
    "点「标注」展开 13 个工具：矩形、椭圆、箭头、直线、马克笔、马赛克、文字、",
    "编号、放大镜、裁剪、撤销、重做与贴图。两态高度都是 40px，切换不跳动。",
    "马赛克按 8px 采样块把细节抹平，块大小可调；用在证件号、手机号上最稳妥。",
    "编号是圆形徽章，连续编号（1、2、3……），按 R 可以把计数重置回 1。",
    "导出按选区中心所在屏幕的 devicePixelRatio 换算，多显示器下各屏独立计算。",
]
BODY = [
    "截图默认存到设置里的目录，文件名是「乐图截图-日期-时间.png」，同名不覆盖。",
    "复制到剪贴板后可以直接粘进聊天窗口；提示「已复制到剪贴板」即表示成功。",
    "覆盖层会采样选区外侧的亮度自动反色：亮底用深玻璃，暗底用浅玻璃。",
]


def main() -> int:
    image = Image.new("RGB", (W, H), "#FFFFFF")
    draw = ImageDraw.Draw(image)

    # 顶部导航条
    draw.rectangle((0, 0, W, 64), fill="#F4F5F7")
    draw.line((0, 64, W, 64), fill="#E3E5E8", width=1)
    logo = ImageFont.truetype(FONT_BOLD, 22)
    draw.rounded_rectangle((28, 18, 56, 46), radius=8, fill="#F0B429")
    draw.text((70, 20), "乐图", font=logo, fill="#1B1E22")
    nav = ImageFont.truetype(FONT, 15)
    for index, item in enumerate(("产品", "文档", "更新日志", "关于")):
        draw.text((150 + index * 92, 26), item, font=nav, fill="#5A6068")

    # 正文
    h1 = ImageFont.truetype(FONT_BOLD, 34)
    draw.text((300, 128), TITLE, font=h1, fill="#14171A")
    h2 = ImageFont.truetype(FONT_BOLD, 22)
    draw.text((300, 196), LEAD, font=h2, fill="#2A2F35")

    body = ImageFont.truetype(FONT, 17)
    y = 246
    for line in PARAS[:5]:
        draw.text((300, y), line, font=body, fill="#33383E")
        y += 34

    # 右侧一张浅色卡片，让画面有层次
    draw.rounded_rectangle((300, 430, 1120, 620), radius=12, fill="#FAFBFC", outline="#E5E7EA")
    draw.text((326, 452), "关键参数", font=ImageFont.truetype(FONT_BOLD, 16), fill="#1B1E22")
    mono = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 15)
    rows = [
        "mask          rgba(3, 5, 7, .76)",
        "outline       1px rgba(255, 255, 255, .95)",
        "toolbar       h40 · r999 / r12 · p4",
        "mosaic block  8 px · strength 0.55",
    ]
    for index, row in enumerate(rows):
        draw.text((326, 482 + index * 28), row, font=mono, fill="#40464D")

    y = 660
    for line in BODY:
        draw.text((300, y), line, font=body, fill="#33383E")
        y += 34

    # 底部细线，方便看出选区边界与马赛克块
    draw.line((300, 820, 1120, 820), fill="#E8EAED", width=2)
    small = ImageFont.truetype(FONT, 14)
    draw.text((300, 836), "乐图 v3.0.0 · 本地看图与截图工具 · 无需联网", font=small, fill="#8A9098")

    TARGET.parent.mkdir(parents=True, exist_ok=True)
    image.save(TARGET)
    print("saved", TARGET, image.size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
