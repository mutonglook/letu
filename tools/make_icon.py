"""生成乐图 3.0 应用图标：与标题栏 .logo 同源的 conic 渐变圆角方块 + 中央相框符号。
输出 resources/icon.ico（多尺寸）与 resources/logo.svg。
"""
import math, os
from PIL import Image, ImageDraw, ImageFilter

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources")
S = 512                      # 工作分辨率（4x 于最大 ico 尺寸，足够抗锯齿）
R = int(S * 0.28)            # 圆角半径
COLORS = [(255, 122, 69), (240, 180, 41), (60, 203, 127),
          (58, 160, 255), (168, 85, 247), (255, 122, 69)]
START = 210.0                # conic-gradient(from 210deg)

def conic():
    img = Image.new("RGBA", (S, S))
    px = img.load()
    n = len(COLORS)
    for y in range(S):
        dy = y - S / 2 + 0.5
        for x in range(S):
            dx = x - S / 2 + 0.5
            ang = (math.degrees(math.atan2(dy, dx)) + 360.0) % 360.0
            t = ((ang - START) % 360.0) / 360.0 * n
            i = int(t)
            f = t - i
            c0, c1 = COLORS[i % n], COLORS[(i + 1) % n]
            px[x, y] = (int(c0[0] + (c1[0] - c0[0]) * f),
                        int(c0[1] + (c1[1] - c0[1]) * f),
                        int(c0[2] + (c1[2] - c0[2]) * f), 255)
    return img

def radial_highlight():
    """radial-gradient(circle at 30% 25%, rgba(255,255,255,.55), transparent 60%)"""
    g = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(g)
    cx, cy = S * 0.30, S * 0.25
    steps = 160
    for i in range(steps, 0, -1):
        rr = S * 0.60 * i / steps
        a = int(140 * (1 - i / steps) ** 1.6)
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=a)
    return g.filter(ImageFilter.GaussianBlur(S * 0.02))

def frame_symbol(layer, alpha=236):
    """中央相框：圆角矩形 + 太阳点 + 山脊折线（对应 ui/common 的 image 图标）。"""
    d = ImageDraw.Draw(layer)
    w = int(S * 0.052)                       # 描边宽度
    pad = S * 0.255
    box = [pad, pad * 0.86, S - pad, S - pad * 0.86]
    rad = int(S * 0.052)
    d.rounded_rectangle(box, radius=rad, outline=(255, 255, 255, alpha), width=w)
    # 太阳
    sx, sy, sr = box[0] + (box[2] - box[0]) * 0.26, box[1] + (box[3] - box[1]) * 0.27, S * 0.043
    d.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(255, 255, 255, alpha))
    # 山脊（只画框内，用裁剪保证不越界）
    ridge = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ridge)
    pts = [(box[0] + w * 0.5, box[3] - (box[3] - box[1]) * 0.18),
           (box[0] + (box[2] - box[0]) * 0.36, box[1] + (box[3] - box[1]) * 0.40),
           (box[0] + (box[2] - box[0]) * 0.58, box[1] + (box[3] - box[1]) * 0.66),
           (box[0] + (box[2] - box[0]) * 0.74, box[1] + (box[3] - box[1]) * 0.48),
           (box[2] - w * 0.5, box[3] - (box[3] - box[1]) * 0.18)]
    rd.line(pts, fill=(255, 255, 255, alpha), width=w, joint="curve")
    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).rounded_rectangle([box[0] + w, box[1] + w, box[2] - w, box[3] - w],
                                        radius=max(1, rad - w // 2), fill=255)
    layer.paste(ridge, (0, 0), Image.composite(ridge.split()[3], Image.new("L", (S, S), 0), m))

def build():
    base = conic()
    # 高光
    hl = Image.new("RGBA", (S, S), (255, 255, 255, 255))
    hl.putalpha(radial_highlight())
    base = Image.alpha_composite(base, hl)
    # 内顶部 1px 亮边（box-shadow inset）
    top = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(top).rounded_rectangle([0, 0, S - 1, S - 1], radius=R,
                                          outline=(255, 255, 255, 70), width=max(2, S // 180))
    base = Image.alpha_composite(base, top)
    # 符号
    sym = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    frame_symbol(sym)
    base = Image.alpha_composite(base, sym)
    # 圆角裁剪
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=R, fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(base, (0, 0), mask)
    return out

if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    icon = build()
    icon.save(os.path.join(OUT, "icon-512.png"))
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)]
    icon.save(os.path.join(OUT, "icon.ico"), format="ICO", sizes=sizes)
    print("icon.ico ok", os.path.getsize(os.path.join(OUT, "icon.ico")), "bytes")
