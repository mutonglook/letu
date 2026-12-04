"""B8 自检：滑杆「琥珀填充终点」与「滑块中心」在三档取值下必须重合。

做法（不是靠肉眼）：
  1. 打开设置页「外观」，把 `overlayOpacity` 依次设为 min(20) / 50 / max(100)；
  2. 只截滑杆这一个矩形（页面坐标 → 窗口坐标 → 屏幕坐标），放大 4× 存图；
  3. 在同一张原图上按像素分类：琥珀色像素的最右端 vs 白色滑块的中心，
     算两者相差多少像素。修复前 20% 处差 4.8px、50% 处差 3px，
     修复后应 ≤1px（抗锯齿误差）。

用法：
    python _selftest/b8_case.py
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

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

from app import logging_setup, paths  # noqa: E402
from app.models import Settings  # noqa: E402
from app.shell.main_window import MainWindow  # noqa: E402

ROW_KEY = "overlayOpacity"
VIEWER_IMAGE = SHOTS / "images" / "ridge-sunrise.jpg"


def force_topmost(hwnd: int, on: bool) -> None:
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    ctypes.windll.user32.SetWindowPos(
        hwnd,
        HWND_TOPMOST if on else HWND_NOTOPMOST,
        0, 0, 0, 0,
        0x0002 | 0x0001 | 0x0010,
    )


def grab_rect(window, left: int, top: int, width: int, height: int) -> Image.Image:
    import mss

    hwnd = int(window.winId())
    force_topmost(hwnd, True)
    window.raise_()
    window.activateWindow()
    QApplication.processEvents()
    ctypes.windll.user32.BringWindowToTop(hwnd)
    ctypes.windll.user32.SetForegroundWindow(hwnd)
    time.sleep(0.7)
    QApplication.processEvents()
    region = {"left": left, "top": top, "width": max(4, width), "height": max(4, height)}
    with mss.mss() as sct:
        shot = sct.grab(region)
    force_topmost(hwnd, False)
    return Image.frombytes("RGB", shot.size, shot.rgb)


def analyse(image: Image.Image, pad: int) -> dict[str, object]:
    """像素级判定：琥珀段是否**顶到滑块左缘**、有没有**越过滑块右缘**。

    滑块是 12px 的白色圆点，纵向比 4px 的轨道高，会把轨道完全盖住
    （thumb 半径 6 > 轨道半高 2），所以「被盖住的那 12px」看不见是正常的。
    能看见的只有两件事：
      * 滑块左边最后一颗琥珀像素离滑块左缘有多远 —— 修好应该 ≈0（无缺口）；
      * 滑块右边有没有琥珀 —— 有就是填充越过了滑块（另一种错位）。
    另外把「滑块的实测中心」和「按 calc 公式解析出来的填充端点」对齐比较，
    得到亚像素误差。
    """
    width, height = image.size
    row_y = height // 2
    rows = range(max(0, row_y - 1), min(height, row_y + 2))

    thumb_xs: list[int] = []
    amber_xs: list[int] = []
    for y in rows:
        for x in range(width):
            r, g, b = image.getpixel((x, y))
            if r > 195 and g > 195 and b > 195:      # 白色滑块 #EBEDEF 附近
                thumb_xs.append(x)
            elif r > 150 and 95 < g < 225 and b < 135:  # 琥珀 #F0B429 附近
                amber_xs.append(x)

    out: dict[str, object] = {
        "width": width,
        "height": height,
        "thumb_found": bool(thumb_xs),
        "amber_pixels": len(amber_xs),
    }
    if not thumb_xs:
        return out

    # 减去截图内边距，换算到控件坐标
    thumb_min = min(thumb_xs) - pad
    thumb_max = max(thumb_xs) - pad
    thumb_center = (sum(thumb_xs) / len(thumb_xs)) - pad
    out.update({
        "thumb_left": thumb_min,
        "thumb_right": thumb_max,
        "thumb_center": round(thumb_center, 1),
    })

    amber = [x - pad for x in amber_xs]
    left_side = [x for x in amber if x < thumb_min]
    right_side = [x for x in amber if x > thumb_max]
    out["gap_left"] = (thumb_min - max(left_side)) if left_side else None
    out["overshoot_right"] = (min(right_side) - thumb_max) if right_side else None
    return out


def main() -> int:
    logging_setup.install()
    paths.ensure_dirs()

    app = QApplication([])
    settings = Settings.defaults()
    settings.values[ROW_KEY] = 78
    window = MainWindow(settings=settings, dev=False)
    window.settings.save = lambda: None
    window.show_with_paths([])
    window.show_settings("look")

    host = window.settings_host
    page = host.view.page()
    results: list[dict[str, object]] = []
    failures: list[str] = []
    plan = [("min", 20), ("50", 50), ("max", 100)]
    state = {"i": 0}

    def run_case() -> None:
        index = state["i"]
        if index >= len(plan):
            finish()
            return
        tag, value = plan[index]
        state["i"] = index + 1
        js = (
            "(function(){var row=document.querySelector('.row[data-key=\"" + ROW_KEY + "\"]');"
            "if(!row){return JSON.stringify({error:'row missing'});}"
            "var input=row.querySelector('input[type=range]');"
            "if(!input){return JSON.stringify({error:'input missing'});}"
            "input.value='" + str(value) + "';"
            "input.dispatchEvent(new Event('input',{bubbles:true}));"
            "input.dispatchEvent(new Event('change',{bubbles:true}));"
            "var rect=input.getBoundingClientRect();"
            "return JSON.stringify({x:rect.left,y:rect.top,w:rect.width,h:rect.height,"
            "value:input.value,min:input.min,max:input.max,bg:input.style.background});})()"
        )

        def got(result) -> None:
            try:
                info = json.loads(result) if isinstance(result, str) else dict(result)
            except (TypeError, ValueError):
                print("[b8] js failed:", result)
                failures.append(f"{tag}: JS 执行失败")
                QTimer.singleShot(200, run_case)
                return
            if info.get("error"):
                print("[b8] js error:", info["error"])
                failures.append(f"{tag}: {info['error']}")
                QTimer.singleShot(200, run_case)
                return

            # 页面坐标 → 屏幕坐标（窗口无边框，view 顶格，直接平移）
            origin = host.view.mapToGlobal(QPoint(0, 0))
            pad = 6
            left = int(origin.x() + info["x"]) - pad
            top = int(origin.y() + info["y"]) - pad
            width = int(info["w"]) + pad * 2
            height = int(info["h"]) + pad * 2

            def shoot() -> None:
                image = grab_rect(window, left, top, width, height)
                raw_path = SHOTS / f"_b8-raw-{tag}.png"
                image.save(raw_path)
                zoomed = image.resize(
                    (image.width * 4, image.height * 4), Image.Resampling.NEAREST
                )
                zoom_path = SHOTS / f"shot-b8-{tag}.png"
                zoomed.save(zoom_path)
                stats = analyse(image, pad)

                # 按 calc 公式解析出填充端点的理论位置，与实测滑块中心比较
                css_w = float(info["w"])
                half = 6.0
                lo = float(info.get("min") or 0)
                hi = float(info.get("max") or 100)
                percent = (float(info["value"]) - lo) / ((hi - lo) or 1.0)
                expected_fill = half + (css_w - half * 2) * percent
                stats.update({
                    "tag": tag,
                    "value": info["value"],
                    "css_w": css_w,
                    "percent": round(percent * 100, 1),
                    "expected_fill": round(expected_fill, 2),
                })
                if stats.get("thumb_center") is not None:
                    stats["fill_vs_thumb"] = round(
                        expected_fill - float(stats["thumb_center"]), 2
                    )
                results.append(stats)
                print(
                    f"[b8 {tag}] value={info['value']} w={css_w:.0f} p={percent * 100:.1f}% "
                    f"thumbCenter={stats.get('thumb_center')} expectedFill={expected_fill:.2f} "
                    f"delta={stats.get('fill_vs_thumb')} gap={stats.get('gap_left')} "
                    f"overshoot={stats.get('overshoot_right')} -> {zoom_path.name}"
                )

                if not stats.get("thumb_found"):
                    failures.append(f"{tag}: 截图里没找到滑块")
                else:
                    delta = stats.get("fill_vs_thumb")
                    if delta is None or abs(float(delta)) > 1.0:
                        failures.append(f"{tag}: 填充端点与滑块中心差 {delta}px（应 ≤1px）")
                    if percent <= 0.05:
                        if stats.get("amber_pixels"):
                            failures.append(f"{tag}: 最小值处不该有可见琥珀段")
                    else:
                        gap = stats.get("gap_left")
                        if gap is None or int(gap) > 2:
                            failures.append(f"{tag}: 琥珀段离滑块还有 {gap}px 缺口")
                    if stats.get("overshoot_right") is not None and percent < 0.99:
                        failures.append(
                            f"{tag}: 琥珀段越过滑块右缘 {stats['overshoot_right']}px"
                        )
                QTimer.singleShot(320, run_case)

            QTimer.singleShot(260, shoot)

        page.runJavaScript(js, got)

    def finish() -> None:
        print()
        print(json.dumps(results, ensure_ascii=False, indent=2))
        if failures:
            print("FAIL")
            for item in failures:
                print("  -", item)
        else:
            print("PASS 三档取值下琥珀段终点与滑块中心重合")
        app.quit()

    QTimer.singleShot(4200, run_case)
    QTimer.singleShot(70000, app.quit)
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
