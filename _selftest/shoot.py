"""自测脚本 A：真进程 + 真键盘 + 窗口区域截图。

用于验证「用户真的按键会怎样」这类必须走原生事件链的验收项
（窗口置顶/焦点、键盘导航、F11、Esc 等）。

用法：
    python _selftest/shoot.py                                  # 空状态
    python _selftest/shoot.py _selftest/images/ridge-sunrise.jpg --tag open
    python _selftest/shoot.py <folder> --tag nav --keys RIGHT,RIGHT,END,HOME
    python _selftest/shoot.py <img> --tag full --keys F11,F11

截图只截应用窗口（先 SetForegroundWindow），避免其它窗口遮挡影响判读。
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent

VK = {
    "F11": 0x7A,
    "ESC": 0x1B,
    "RIGHT": 0x27,
    "LEFT": 0x25,
    "UP": 0x26,
    "DOWN": 0x28,
    "HOME": 0x24,
    "END": 0x23,
    "SPACE": 0x20,
    "T": 0x54,
    "I": 0x49,
    "R": 0x52,
    "F": 0x46,
    "0": 0x30,
    "1": 0x31,
    "PLUS": 0xBB,
    "MINUS": 0xBD,
    "TAB": 0x09,
    "RETURN": 0x0D,
}

KEYEVENTF_KEYUP = 0x0002
user32 = ctypes.windll.user32


MODIFIERS = {"CTRL": 0x11, "SHIFT": 0x10, "ALT": 0x12}


def press(key: str) -> None:
    """支持 "CTRL+O"、"SHIFT+R" 这类组合键。"""
    parts = [p.strip().upper() for p in key.split("+") if p.strip()]
    if not parts:
        return
    *mods, main = parts
    codes = []
    for name in mods:
        if name not in MODIFIERS:
            print(f"[shoot] unknown modifier {name}")
            return
        codes.append(MODIFIERS[name])
    code = VK.get(main)
    if not code and len(main) == 1 and ("A" <= main <= "Z" or "0" <= main <= "9"):
        code = ord(main)  # 字母/数字直接用 ASCII 虚拟键码
    if not code:
        print(f"[shoot] unknown key {main}")
        return
    for mod in codes:
        user32.keybd_event(mod, 0, 0, 0)
        time.sleep(0.03)
    user32.keybd_event(code, 0, 0, 0)
    time.sleep(0.06)
    user32.keybd_event(code, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.03)
    for mod in reversed(codes):
        user32.keybd_event(mod, 0, KEYEVENTF_KEYUP, 0)


def _windows_of(pid: int) -> list[int]:
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _cb(hwnd, _lparam):  # noqa: ANN001
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid:
            return True
        if not user32.IsWindowVisible(hwnd):
            return True
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if rect.right - rect.left > 200 and rect.bottom - rect.top > 200:
            found.append(int(hwnd))
        return True

    user32.EnumWindows(_cb, 0)
    return found


def find_window(pid: int, timeout: float = 20.0) -> int:
    deadline = time.time() + timeout
    while time.time() < deadline:
        windows = _windows_of(pid)
        if windows:
            return windows[0]
        time.sleep(0.25)
    return 0


def focus(hwnd: int) -> None:
    SW_RESTORE = 9
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)
    time.sleep(0.5)


def grab(hwnd: int, tag: str) -> Path:
    import mss
    import mss.tools

    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    region = {
        "left": max(0, rect.left),
        "top": max(0, rect.top),
        "width": max(120, rect.right - rect.left),
        "height": max(120, rect.bottom - rect.top),
    }
    target = SHOTS / f"shot-{tag}.png"
    print(
        f"[shoot] window rect {(rect.left, rect.top, rect.right, rect.bottom)} -> {region}"
    )
    with mss.mss() as sct:
        shot = sct.grab(region)
        mss.tools.to_png(shot.rgb, shot.size, output=str(target))
    print(f"[shoot] saved {target} ({shot.size[0]}x{shot.size[1]})")
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("target", nargs="?", default="")
    parser.add_argument("--tag", default="shot")
    parser.add_argument("--wait", type=float, default=5.0)
    parser.add_argument("--keys", default="")
    parser.add_argument("--extra", default="")
    parser.add_argument("--idle", type=float, default=0.0,
                        help="按键后再等这么多秒才截图（验证闲置淡出）")
    parser.add_argument("--mouse", action="store_true",
                        help="截图前把鼠标移到窗口内（验证鼠标一动工具条回来）")
    args = parser.parse_args()

    cmd = [sys.executable, "main.py"]
    if args.target:
        cmd.append(args.target)
    if args.extra:
        cmd.extend(args.extra.split())

    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"

    stdout_path = SHOTS / f"log-{args.tag}.txt"
    with open(stdout_path, "w", encoding="utf-8") as log_handle:
        proc = subprocess.Popen(
            cmd, cwd=str(ROOT), stdout=log_handle, stderr=subprocess.STDOUT, env=env
        )
        try:
            time.sleep(args.wait)
            hwnd = find_window(proc.pid)
            if not hwnd:
                print("[shoot] window not found")
                return 1
            focus(hwnd)
            if args.keys:
                for key in args.keys.split(","):
                    key = key.strip()
                    if key:
                        press(key)
                        time.sleep(0.45)
            if args.idle:
                time.sleep(args.idle)
            else:
                time.sleep(0.8)
            if args.mouse:
                # 真鼠标移动：鼠标从窗口外移进来，验证工具条重新出现
                rect = wt.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                user32.SetCursorPos(rect.left - 20, rect.top - 20)
                time.sleep(0.2)
                steps = 12
                for i in range(steps + 1):
                    x = rect.left - 20 + int((rect.right - rect.left) * i / steps)
                    y = rect.top + 30 + int((rect.bottom - rect.top) * 0.6 * i / steps)
                    user32.SetCursorPos(x, y)
                    time.sleep(0.04)
                time.sleep(0.5)
            grab(hwnd, args.tag)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    print(f"[shoot] app log -> {stdout_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
