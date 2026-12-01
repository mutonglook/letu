"""开发工具：把 v2.0 的六个界面真实渲染成 PNG，用于设计走查。

跑法：python tools/screenshots.py
产物：docs/screenshots/*.png

   1_viewer_light   看图主窗（白天皮肤）
   2_viewer_dark    看图主窗（夜晚皮肤）
   3_empty          空状态引导页
   4_settings       设置窗（纯文字化，白天）
   5_annotate       截图标注（原地定格，工具条浮在图下方）
   6a_popup         划词浮窗
   6b_result        结果窗
   7_settings_dark  设置窗（夜晚，验证深色不再露白）

注意：需要可用的桌面会话（不是 offscreen），否则字体与控件渲染不完整。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

OUT = ROOT / "docs" / "screenshots"


def wait(app: QApplication, ms: int) -> None:
    """等界面稳定，同时让后台线程真正跑起来。

    不能用 QTest.qWait：它会让主线程长时间占着 GIL，QThreadPool 里的
    解码任务几乎拿不到 CPU，截出来就是空画布。
    """
    import time
    t0 = time.time()
    while (time.time() - t0) * 1000 < ms:
        app.processEvents()
        time.sleep(0.008)


def make_samples(tmp: Path) -> Path:
    """造几张有内容感的样例图，避免截出来一片空白。"""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    f_big = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 46)
    f_mid = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 24)

    # 1) 产品海报（主窗默认打开这张）
    im = Image.new("RGB", (1400, 900), (245, 247, 250))
    d = ImageDraw.Draw(im)
    for i in range(900):
        d.line([(0, i), (1400, i)], fill=(240 - i // 20, 244 - i // 30, 252))
    d.rounded_rectangle([80, 120, 1320, 780], radius=36, fill=(255, 255, 255))
    d.text((150, 200), "乐图 LeTu", font=f_big, fill=(28, 32, 40))
    d.text((152, 280), "看得清每一张图，截图与翻译随手就来", font=f_mid, fill=(110, 118, 130))
    d.rounded_rectangle([150, 380, 640, 700], radius=20, fill=(47, 124, 246))
    d.text((200, 430), "Ctrl+Alt+A", font=f_mid, fill=(255, 255, 255))
    d.text((200, 490), "区域截图", font=f_big, fill=(255, 255, 255))
    d.ellipse([760, 400, 1180, 700], outline=(47, 124, 246), width=8)
    d.text((830, 520), "看图", font=f_big, fill=(47, 124, 246))
    im.save(tmp / "01_poster.png")

    # 2) 界面截图风格
    im2 = Image.new("RGB", (1200, 800), (250, 250, 252))
    d2 = ImageDraw.Draw(im2)
    d2.rectangle([0, 0, 1200, 56], fill=(32, 34, 38))
    for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        d2.ellipse([16 + i * 26, 20, 32 + i * 26, 36], fill=c)
    for i in range(4):
        d2.rounded_rectangle([40, 90 + i * 70, 560, 140 + i * 70], radius=10,
                             fill=(240, 243, 248))
        d2.text((60, 105 + i * 70), f"待办事项 {i + 1}", font=f_mid, fill=(60, 66, 76))
    d2.rounded_rectangle([620, 90, 1160, 700], radius=14, fill=(232, 240, 254))
    d2.text((700, 360), "预览区", font=f_big, fill=(120, 140, 170))
    im2.save(tmp / "02_ui.png")

    # 3) 照片风格（模糊渐变）
    im3 = Image.new("RGB", (1200, 900), (255, 255, 255))
    d3 = ImageDraw.Draw(im3)
    for i in range(40):
        x0, y0 = 120 + i * 14, 120 + i * 10
        x1, y1 = 1080 - i * 16, 820 - i * 12
        if x1 - x0 < 20 or y1 - y0 < 20:
            break
        d3.ellipse([x0, y0, x1, y1],
                   outline=(240 - i * 2, 170 - i, 120 + i * 2), width=3)
    im3 = im3.filter(ImageFilter.GaussianBlur(1.2))
    im3.save(tmp / "03_abstract.png")

    # 4) 图表
    im4 = Image.new("RGB", (1000, 700), (255, 255, 255))
    d4 = ImageDraw.Draw(im4)
    d4.text((60, 50), "季度增长", font=f_mid, fill=(30, 30, 30))
    for i, h in enumerate([180, 260, 340, 420]):
        d4.rectangle([100 + i * 180, 600 - h, 220 + i * 180, 600], fill=(47, 124, 246))
    im4.save(tmp / "04_chart.png")

    return tmp


def on_backdrop(pm, dark: bool = False, pad: int = 34):
    """把带透明边的窗口渲染贴到渐变底上。

    直接 grab 出来的 PNG 阴影区是透明的，看图时什么都看不出；
    垫一层"桌面"才能看见投影和圆角。
    """
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPixmap

    w, h = pm.width() + pad * 2, pm.height() + pad * 2
    out = QImage(w, h, QImage.Format.Format_ARGB32)
    p = QPainter(out)
    g = QLinearGradient(0, 0, w, h)
    if dark:
        g.setColorAt(0.0, QColor("#2b2f36"))
        g.setColorAt(1.0, QColor("#14171b"))
    else:
        g.setColorAt(0.0, QColor("#eef1f6"))
        g.setColorAt(1.0, QColor("#cfd6e0"))
    p.fillRect(QRectF(0, 0, w, h), g)
    p.drawPixmap(pad, pad, pm)
    p.end()
    return QPixmap.fromImage(out)


def on_glass_backdrop(pm, pad: int = 34):
    """垫一层彩色「桌面」，用来展示半透明磨玻璃：纯色底看不出透不透。"""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPixmap, QRadialGradient

    w, h = pm.width() + pad * 2, pm.height() + pad * 2
    out = QImage(w, h, QImage.Format.Format_ARGB32)
    p = QPainter(out)
    g = QLinearGradient(0, 0, w, h)
    g.setColorAt(0.0, QColor("#dbe7ff"))
    g.setColorAt(1.0, QColor("#f5dfe8"))
    p.fillRect(QRectF(0, 0, w, h), g)
    for cx, cy, r, col in ((w * 0.18, h * 0.22, w * 0.30, "#4f8cf7"),
                           (w * 0.82, h * 0.30, w * 0.26, "#f0a020"),
                           (w * 0.68, h * 0.86, w * 0.34, "#2fb37a"),
                           (w * 0.30, h * 0.82, w * 0.22, "#a466d8")):
        rg = QRadialGradient(QPointF(cx, cy), r)
        c = QColor(col)
        rg.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), 205))
        rg.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
        p.setBrush(rg)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), r, r)
    p.drawPixmap(pad, pad, pm)
    p.end()
    return QPixmap.fromImage(out)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="letu_shot_"))
    make_samples(work)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    from letu import theme
    from letu.config import settings
    from letu.viewer_window import ViewerWindow

    old_theme = settings.theme
    old_last = settings.last_image
    theme.apply(app, "light")

    shots: list[tuple[str, object]] = []
    opened: list[object] = []

    # ---- 1) 白天皮肤看图
    win = ViewerWindow()
    win.resize(1240, 820)
    win.open_path(work / "01_poster.png")
    win.show()
    wait(app, 900)
    shots.append(("1_viewer_light", on_backdrop(win.grab())))

    # ---- 2) 夜晚皮肤（同一窗口切皮肤，验证只换 QSS 不重建）
    settings.theme = "dark"
    theme.apply(app, "dark")
    win.apply_theme()
    wait(app, 500)
    shots.append(("2_viewer_dark", on_backdrop(win.grab(), dark=True)))
    win.close()

    # ---- 3) 空状态
    settings.theme = "light"
    theme.apply(app, "light")
    empty = ViewerWindow()
    empty.resize(1000, 700)
    empty.show()
    wait(app, 500)
    shots.append(("3_empty", on_backdrop(empty.grab())))
    empty.close()

    # ---- 4) 设置窗
    from letu.settings_dialog import SettingsDialog

    cfg = SettingsDialog(win)
    cfg.resize(860, 620)
    cfg.show()
    wait(app, 600)
    shots.append(("4_settings", on_backdrop(cfg.grab())))
    cfg.close()

    # ---- 4b) 设置窗（夜晚）：这一张专门守着"深色不露白底"这条
    settings.theme = "dark"
    theme.apply(app, "dark")
    cfg_dark = SettingsDialog()
    cfg_dark.resize(860, 620)
    cfg_dark.show()
    wait(app, 600)
    shots.append(("7_settings_dark", on_backdrop(cfg_dark.grab(), dark=True)))
    cfg_dark.close()
    settings.theme = "light"
    theme.apply(app, "light")

    # ---- 5) 截图标注（无边框浮层 + 底部工具条）
    from PySide6.QtGui import QImage

    from letu.capture import Annotator

    img = QImage(str(work / "02_ui.png"))
    from PySide6.QtCore import QRect

    ann = Annotator(img, area=QRect(120, 90, int(img.width() / (img.devicePixelRatioF() or 1)),
                                    int(img.height() / (img.devicePixelRatioF() or 1))))
    ann.show()
    wait(app, 700)
    # 垫一层桌面底：1px 黑描边和外投影都是画在透明留白上的，
    # 直接存透明 PNG 在普通看图器里根本看不出来。
    shots.append(("5_annotate", on_backdrop(ann.grab(), pad=40)))
    # 颜色 / 线宽折叠面板展开的样子
    ann.toggle_panel("color", ann.btn_color)
    wait(app, 350)
    shots.append(("5b_annotate_panel", on_backdrop(ann.grab(), pad=40)))
    ann.toggle_panel("width", ann.btn_width)
    wait(app, 350)
    shots.append(("5c_annotate_width", on_backdrop(ann.grab(), pad=40)))
    ann.close()

    # ---- 6) 划词浮窗 + 结果窗
    from letu.selection import SelectionPopup, TextResultWindow

    pop = SelectionPopup("resolution")
    pop.show_at(win.mapToGlobal(win.rect().center()))
    wait(app, 300)
    pop.lbl_dst.setText("n. 分辨率；决心；解决")
    wait(app, 200)
    shots.append(("6a_popup", on_backdrop(pop.grab(), pad=24)))
    pop.close()

    res = TextResultWindow(
        "划词翻译",
        "Resolution — the smallest detail an image can hold.",
        "分辨率 —— 一张图片能容纳的最小细节。",
        "dictionaryapi.dev · 词典")
    res.resize(720, 480)
    res.show()
    wait(app, 600)
    shots.append(("6b_result", on_backdrop(res.grab())))
    res.close()

    # ---- 8) 底部工具条特写 + 9) 光标取字浮层
    from letu.textpick import TextPicker

    win2 = ViewerWindow()
    win2.resize(1240, 820)
    win2.open_path(work / "01_poster.png")
    win2.show()
    wait(app, 650)
    shots.append(("8_pill", on_backdrop(win2.bar.grab(), pad=18)))
    pk = TextPicker(win2.view, lambda *_a: None)
    pk.show()
    wait(app, 320)
    shots.append(("9_pick_text", pk.grab()))
    pk.close()
    win2.close()

    # ---- 10) 图片编辑窗（验证"点铅笔能进编辑状态"）
    from letu.editor import EditorDialog

    win3 = ViewerWindow()
    win3.resize(1240, 820)
    win3.open_path(work / "02_ui.png")
    win3.show()
    wait(app, 500)
    ed = EditorDialog(win3.view.current_page, win3.current_path(), win3)
    ed.resize(1080, 760)
    ed.show()
    wait(app, 700)
    shots.append(("10_editor", on_backdrop(ed.grab())))
    # 带标记的成品：矩形框 + 箭头 + 序号 + 文字，验证标记真的烘焙进结果
    from letu.editor import Mark
    ed._on_mark(Mark("rect", [(0.19, 0.22), (0.42, 0.62)], "#e0453c", 8))
    ed._on_mark(Mark("arrow", [(0.46, 0.34), (0.64, 0.34)], "#2f7cf6", 8))
    ed._on_mark(Mark("number", [(0.66, 0.20)], "#e0453c", 8))
    ed._on_mark(Mark("text", [(0.45, 0.72)], "#1a1a1a", 5, "这里需要重点标记"))
    wait(app, 320)
    shots.append(("12_editor_marked", on_backdrop(ed.grab())))
    ed.close()
    win3.close()

    # ---- 11) 磨玻璃效果：把半透明窗口垫在彩色「桌面」上
    win4 = ViewerWindow()
    win4.resize(1240, 820)
    win4.open_path(work / "01_poster.png")
    win4.show()
    wait(app, 700)
    shots.append(("11_glass", on_glass_backdrop(win4.grab())))
    win4.close()

    # ---- 13 / 14) v2.5 命令面板（默认 + 搜索态）
    from letu.palette import CommandPalette

    pal = CommandPalette()
    pal.show()
    wait(app, 450)
    shots.append(("13_palette", on_glass_backdrop(pal.grab(), pad=24)))
    pal.edit.setText("打印")
    wait(app, 280)
    shots.append(("14_palette_search", on_glass_backdrop(pal.grab(), pad=24)))
    pal.close()

    # ---- 15) 渐进披露：按任务分组的「更多」菜单
    menu = win.build_more_menu()
    menu.ensurePolished()
    shots.append(("15_more_menu", on_backdrop(menu.grab(), pad=24)))
    # v2.5.2：提示条已删除，改拍底部工具条（截图按钮在这里一键直达）
    shots.append(("16_tool_bar", on_backdrop(win.bar.grab(), pad=12)))

    for name, pm in shots:
        path = OUT / f"{name}.png"
        pm.save(str(path))
        print("saved", path.name, pm.width(), "x", pm.height())

    # 出图过程会改 settings（主题、last_image），结束后原样还回去
    settings.theme = old_theme
    settings.last_image = old_last
    theme.apply(app, old_theme)
    settings.save()
    return 0


if __name__ == "__main__":
    sys.exit(main())
