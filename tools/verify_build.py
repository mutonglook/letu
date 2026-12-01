"""打包版实机验证：启动 dist/乐图/乐图.exe，带图打开，抓屏确认界面。

跑法：python tools/verify_build.py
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


def sample_image() -> Path:
    from PIL import Image, ImageDraw, ImageFont

    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / "_build_sample.png"
    im = Image.new("RGB", (1000, 640), (247, 249, 252))
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 42)
    f2 = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 22)
    d.rounded_rectangle([40, 40, 960, 600], radius=28, fill=(255, 255, 255))
    d.text((90, 110), "乐图 2.5.2 打包版自检", font=f, fill=(28, 32, 40))
    d.text((92, 190), "一键区域截图 · 分组菜单 · Ctrl+K 命令面板", font=f2, fill=(100, 108, 120))
    d.rectangle([90, 270, 910, 520], fill=(32, 35, 40))
    d.text((130, 360), "LE TU  /  READY", font=f, fill=(226, 230, 236))
    im.save(p)
    return p


def raise_letu():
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
    return found


def main() -> int:
    exe = ROOT / "dist" / "乐图" / "乐图.exe"
    if not exe.is_file():
        print("✗ 找不到打包产物", exe)
        return 1
    sample = sample_image()

    proc = subprocess.Popen([str(exe), str(sample)])
    time.sleep(7)
    alive = proc.poll() is None
    wins = raise_letu()
    time.sleep(1.2)
    from PIL import ImageGrab

    shot = ImageGrab.grab()
    path = OUT / "10_build_viewer.png"
    shot.save(path)
    print(f"{'✓' if alive else '✗'} 打包版进程存活: {alive}")
    print(f"{'✓' if wins else '✗'} 找到乐图窗口: {len(wins)} 个")
    print(f"  实机截图: {path}  {shot.width}×{shot.height}")
    try:
        proc.terminate()
        proc.wait(timeout=8)
    except Exception:
        pass
    sample.unlink(missing_ok=True)
    return 0 if (alive and wins) else 1


if __name__ == "__main__":
    sys.exit(main())
