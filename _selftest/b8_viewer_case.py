"""B8 续：看图页 78px 缩放滑杆的同一处错位。

缩略图页的滑杆 thumb 是 10px（viewer.css），所以补偿量 half = 5，
与设置页的 half = 6 不同 —— 两个地方各自写死并注释了对应关系。

做法与 b8_case.py 相同：把滑杆强制展开（`.zoom-slot` 平时 width:0，
只在 dock hover 时展开 78px），依次设 0 / 50 / 100，然后 4× 放大截图 +
像素级判定琥珀段有没有缺口 / 越过。

用法：
    python _selftest/b8_viewer_case.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SHOTS))

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer",
)

from PIL import Image  # noqa: E402
from PySide6.QtCore import QCoreApplication, QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from b8_case import grab_rect  # noqa: E402

from app import logging_setup, paths  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

HALF = 5  # viewer.css ::-webkit-slider-thumb width 10px / 2
VIEWER_IMAGE = SHOTS / "images" / "ridge-sunrise.jpg"


def analyse(image: Image.Image, pad: int) -> dict[str, object]:
    """与设置页同一套判定：滑块左缘是否顶到琥珀、右缘外是否有琥珀。"""
    width, height = image.size
    row_y = height // 2
    rows = range(max(0, row_y - 1), min(height, row_y + 2))
    thumb_xs: list[int] = []
    amber_xs: list[int] = []
    for y in rows:
        for x in range(width):
            r, g, b = image.getpixel((x, y))
            if r > 200 and g > 200 and b > 200:
                thumb_xs.append(x)
            elif r > 150 and 95 < g < 225 and b < 135:
                amber_xs.append(x)
    # 只留下「连续 ≥6 像素的白色段」：滑杆 thumb 是 10px 白圆点，
    # 而 dock 是玻璃底、图片可能有一片亮色，单颗白点不能当滑块
    runs: list[tuple[int, int]] = []
    for x in sorted(set(thumb_xs)):
        if runs and x == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], x)
        else:
            runs.append((x, x))
    runs = [(start, end) for start, end in runs if end - start + 1 >= 6]
    if runs:
        start, end = max(runs, key=lambda item: item[1] - item[0])
        thumb_xs = list(range(start, end + 1))
    else:
        thumb_xs = []
    out: dict[str, object] = {"w": width, "h": height}
    if not thumb_xs:
        out["thumb_found"] = False
        return out
    thumb_min = min(thumb_xs) - pad
    thumb_max = max(thumb_xs) - pad
    out.update({
        "thumb_found": True,
        "thumb_left": thumb_min,
        "thumb_right": thumb_max,
        "thumb_center": round(sum(thumb_xs) / len(thumb_xs) - pad, 1),
        "amber_pixels": len(amber_xs),
    })
    amber = [x - pad for x in amber_xs]
    left = [x for x in amber if x < thumb_min]
    right = [x for x in amber if x > thumb_max]
    out["gap_left"] = (thumb_min - max(left)) if left else None
    out["overshoot_right"] = (min(right) - thumb_max) if right else None
    return out


def main() -> int:
    logging_setup.install()
    paths.ensure_dirs()

    app = QApplication([])
    window = MainWindow(settings=Settings.defaults(), dev=False)
    window.settings.save = lambda: None
    window.show_with_paths([str(VIEWER_IMAGE)])

    host = window.viewer_host
    page = host.view.page()
    plan = [("min", 0), ("50", 50), ("max", 100)]
    results: list[dict[str, object]] = []
    failures: list[str] = []
    state = {"i": 0}

    def run_case() -> None:
        index = state["i"]
        if index >= len(plan):
            print()
            print(json.dumps(results, ensure_ascii=False, indent=2))
            if failures:
                print("FAIL")
                for item in failures:
                    print("  -", item)
            else:
                print("PASS 看图页缩放滑杆三档对齐")
            app.quit()
            return
        tag, value = plan[index]
        state["i"] = index + 1
        js = (
            "(function(){var slot=document.querySelector('.zoom-slot');"
            "if(slot){slot.style.width='78px';slot.style.margin='0 12px';}"
            "var idle=window.__letu&&window.__letu.getIdle();if(idle){idle.bump();}"
            "var input=document.getElementById('zoomSlider');"
            "if(!input){return JSON.stringify({error:'slider missing'});}"
            "input.value='" + str(value) + "';"
            "input.dispatchEvent(new Event('input',{bubbles:true}));"
            "var rect=input.getBoundingClientRect();"
            "return JSON.stringify({x:rect.left,y:rect.top,w:rect.width,h:rect.height,"
            "value:input.value,min:input.min,max:input.max,bg:input.style.background,"
            "zoom:window.__letu.State.zoom});})()"
        )

        def got(result) -> None:
            try:
                info = json.loads(result) if isinstance(result, str) else dict(result)
            except (TypeError, ValueError):
                failures.append(f"{tag}: JS 失败")
                QTimer.singleShot(200, run_case)
                return
            if info.get("error"):
                failures.append(f"{tag}: {info['error']}")
                QTimer.singleShot(200, run_case)
                return

            origin = host.view.mapToGlobal(QPoint(0, 0))
            pad = 6
            left = int(origin.x() + info["x"]) - pad
            top = int(origin.y() + info["y"]) - pad
            width = int(info["w"]) + pad * 2
            height = int(info["h"]) + pad * 2

            def shoot() -> None:
                image = grab_rect(window, left, top, width, height)
                image.save(SHOTS / f"_b8-zoom-raw-{tag}.png")
                image.resize(
                    (image.width * 4, image.height * 4), Image.Resampling.NEAREST
                ).save(SHOTS / f"shot-b8-zoom-{tag}.png")
                stats = analyse(image, pad)
                css_w = float(info["w"])
                lo = float(info.get("min") or 0)
                hi = float(info.get("max") or 100)
                percent = (float(info["value"]) - lo) / ((hi - lo) or 1.0)
                expected = HALF + (css_w - HALF * 2) * percent
                stats.update({
                    "tag": tag,
                    "value": info["value"],
                    "zoom": round(float(info.get("zoom") or 0), 3),
                    "css_w": css_w,
                    "percent": round(percent * 100, 1),
                    "expected_fill": round(expected, 2),
                })
                if stats.get("thumb_center") is not None:
                    stats["fill_vs_thumb"] = round(
                        expected - float(stats["thumb_center"]), 2
                    )
                results.append(stats)
                print(
                    f"[b8-zoom {tag}] value={info['value']} zoom={info.get('zoom'):.2f} "
                    f"w={css_w:.0f} thumbCenter={stats.get('thumb_center')} "
                    f"expectedFill={expected:.2f} delta={stats.get('fill_vs_thumb')} "
                    f"gap={stats.get('gap_left')} overshoot={stats.get('overshoot_right')}"
                )
                if not stats.get("thumb_found"):
                    failures.append(f"{tag}: 没找到滑块")
                else:
                    delta = stats.get("fill_vs_thumb")
                    if delta is None or abs(float(delta)) > 1.0:
                        failures.append(f"{tag}: 填充端点与滑块中心差 {delta}px")
                    if percent > 0.05 and (stats.get("gap_left") is None
                                           or int(stats["gap_left"]) > 2):
                        failures.append(f"{tag}: 琥珀离滑块有 {stats.get('gap_left')}px 缺口")
                QTimer.singleShot(320, run_case)

            QTimer.singleShot(700, shoot)

        page.runJavaScript(js, got)

    # 预热：先把 dock 唤醒并展开一次，避免第一帧还在布局 / 闲置淡出中
    def warmup() -> None:
        page.runJavaScript(
            "(function(){var slot=document.querySelector('.zoom-slot');"
            "if(slot){slot.style.width='78px';slot.style.margin='0 12px';}"
            "var idle=window.__letu&&window.__letu.getIdle();if(idle){idle.bump();}"
            "return 'warm';})()",
            lambda _r: None,
        )

    QTimer.singleShot(3600, warmup)
    QTimer.singleShot(5200, run_case)
    QTimer.singleShot(70000, app.quit)
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
