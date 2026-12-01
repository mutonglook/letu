"""v2.5.2 实机截图：纯蓝背景 + 打包版看图窗口置顶 + 全屏抓屏。

参考 v2.5.1 的 17_border_v251.png 做法，产物：
    docs/screenshots/18_final_v252.png
用来肉眼确认：截图按钮常驻、底部提示条消失、窗口外侧无光晕。
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "docs" / "screenshots"

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                wintypes.UINT]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]


def sample_image() -> Path:
    from PIL import Image, ImageDraw, ImageFont

    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / "_qa_v252_sample.png"
    im = Image.new("RGB", (1000, 640), (247, 249, 252))
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 44)
    f2 = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 24)
    d.rounded_rectangle([40, 40, 960, 600], radius=28, fill=(255, 255, 255))
    d.text((90, 120), "乐图 2.5.2 打包版", font=f, fill=(28, 32, 40))
    d.text((92, 210), "一键区域截图 · 无提示条 · 实色细边框", font=f2, fill=(96, 104, 118))
    d.rectangle([90, 290, 910, 520], fill=(32, 35, 40))
    d.text((130, 380), "LE TU  /  QA FINAL", font=f, fill=(226, 230, 236))
    im.save(p)
    return p


def raise_letu() -> list[int]:
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lparam):
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        if "乐图" in buf.value:
            found.append(int(hwnd))
        return True

    user32.EnumWindows(cb, 0)
    for h in found:
        user32.SetWindowPos(wintypes.HWND(h), wintypes.HWND(-1),
                            0, 0, 0, 0, 0x0001 | 0x0002)
    if found:
        try:
            user32.SetForegroundWindow(wintypes.HWND(found[0]))
        except Exception:
            pass
    return found


def pump(seconds: float) -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    t0 = time.time()
    while (time.time() - t0) < seconds:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication, QWidget

    exe = ROOT / "dist" / "乐图" / "乐图.exe"
    if not exe.is_file():
        print("✗ 找不到打包产物", exe)
        return 1
    sample = sample_image()
    app = QApplication(sys.argv)
    bg = QWidget()
    # 普通层级即可盖住桌面与其它应用；若用 WindowStaysOnBottomHint，
    # WorkBuddy 自己的窗口会浮在蓝底前面，拍出来就不是干净的对照背景。
    bg.setWindowFlags(Qt.WindowType.FramelessWindowHint)
    bg.setStyleSheet(f"QWidget {{ background: {QColor(11, 122, 219).name()}; }}")
    bg.showFullScreen()
    bg.raise_()
    bg.activateWindow()
    app.processEvents()
    pump(0.5)

    proc = subprocess.Popen([str(exe), str(sample)])
    try:
        pump(7.0)
        # 反复置顶，防止前台应用（WorkBuddy）把乐图盖回去
        for _ in range(6):
            wins = raise_letu()
            pump(0.4)
        pump(0.6)
        from PIL import ImageGrab

        shot = ImageGrab.grab()
        path = OUT / "18_final_v252.png"
        shot.save(path)
        print(f"进程存活: {proc.poll() is None} / 找到乐图窗口: {len(wins)} 个")
        print(f"实机截图: {path}  {shot.width}×{shot.height}")
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            pass
        bg.close()
        sample.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
