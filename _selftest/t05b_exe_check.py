"""T05-b：用 SendInput 重测打包 exe 的真实交互。

t05_exe_check.py 用旧的 keybd_event，实测按键没有进入目标进程
（letu.log 在 "window revealed" 之后一条都没有，说明 Ctrl+, / Ctrl+Shift+S 都没到窗口）。
本脚本改成：
  * AttachThreadInput 强制抢前台（SetForegroundWindow 在后台进程里会被前台锁拒绝）；
  * SendInput（现代输入注入，走真实输入队列）；
  * 每步都用「日志增量 + 窗口枚举 + 窗口截图」三重取证，
    拒绝用「应该可以」下结论。

用法：python _selftest/t05b_exe_check.py
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
EXE = ROOT / "dist" / "乐图_v3.1.1" / "乐图.exe"
PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"
APP_DATA = Path(os.environ.get("APPDATA", "")) / "Letu"
SETTINGS = APP_DATA / "settings.json"
LOG = APP_DATA / "logs" / "letu.log"

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

VK_CTRL = 0x11
VK_SHIFT = 0x10
VK_S = 0x53
VK_COMMA = 0xBC
VK_ESC = 0x1B
VK_F4 = 0x73
VK_ALT = 0x12


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("ki", KEYBDINPUT)]


def _send(vk: int, up: bool) -> None:
    info = INPUT(
        type=1,
        ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0x0002 if up else 0,
                      time=0, dwExtraInfo=None),
    )
    user32.SendInput(1, ctypes.byref(info), ctypes.sizeof(INPUT))


def press(*codes: int, hold: float = 0.02) -> None:
    """按顺序按下、逆序抬起（SendInput 版本）。"""
    for code in codes:
        _send(code, False)
        time.sleep(hold)
    for code in reversed(codes):
        _send(code, True)
        time.sleep(hold)


def force_foreground(hwnd: int) -> bool:
    """后台进程调 SetForegroundWindow 会被前台锁静默拒绝，先挂到前台线程上。"""
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return True
    tid_fg = user32.GetWindowThreadProcessId(fg, None)
    tid_me = kernel32.GetCurrentThreadId()
    attached = False
    if tid_fg and tid_fg != tid_me:
        attached = bool(user32.AttachThreadInput(tid_me, tid_fg, True))
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    user32.SetFocus(hwnd)
    if attached:
        user32.AttachThreadInput(tid_me, tid_fg, False)
    time.sleep(0.4)
    return user32.GetForegroundWindow() == hwnd


def windows_of(pid: int, min_size: int = 200) -> list[tuple[int, tuple[int, int, int, int], str]]:
    found: list[tuple[int, tuple[int, int, int, int], str]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _cb(hwnd, _lp):  # noqa: ANN001
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid or not user32.IsWindowVisible(hwnd):
            return True
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        if width >= min_size and height >= min_size:
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            found.append((int(hwnd), (rect.left, rect.top, width, height), buf.value))
        return True

    user32.EnumWindows(_cb, 0)
    return found


def grab(hwnd: int, name: str, inset: int = 0) -> Path | None:
    """截取窗口外框区域（不含屏幕其余部分）。"""
    import mss
    import mss.tools

    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    region = {
        "left": rect.left + inset,
        "top": rect.top + inset,
        "width": max(40, rect.right - rect.left - inset * 2),
        "height": max(40, rect.bottom - rect.top - inset * 2),
    }
    target = SHOTS / name
    with mss.MSS() as sct:
        shot = sct.grab(region)
        mss.tools.to_png(shot.rgb, shot.size, output=str(target))
    return target


class LogTail:
    """读 letu.log 的增量文本。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.size = path.stat().st_size if path.exists() else 0

    def delta(self) -> str:
        if not self.path.exists():
            return ""
        with open(self.path, "rb") as handle:
            handle.seek(self.size)
            raw = handle.read()
            self.size += len(raw)
        return raw.decode("utf-8", errors="ignore")


def wait_for(predicate, timeout: float, step: float = 0.05) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return False


def main() -> int:
    if not EXE.exists():
        print("[t05b] 找不到 exe:", EXE)
        return 1
    print("[t05b] exe:", EXE.parent.name, f"{EXE.stat().st_size / 1024 / 1024:.1f} MB")

    backup = APP_DATA / "settings.json.t05bbak"
    if SETTINGS.exists():
        shutil.copy2(SETTINGS, backup)
        try:
            data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except ValueError:
            data = {}
        data.setdefault("windowState", {})
        data["windowState"]["route"] = "viewer"
        data["windowState"]["viewer"] = {
            "x": 120, "y": 90, "w": 1100, "h": 720, "maximized": False,
        }
        data["windowState"]["lastFile"] = str(PHOTO)
        SETTINGS.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[t05b] 哨兵几何 1100x720 @ (120,90) 已写入 settings.json")

    tail = LogTail(LOG)
    mtime_before = SETTINGS.stat().st_mtime if SETTINGS.exists() else 0.0

    start = time.time()
    proc = subprocess.Popen([str(EXE), str(PHOTO)], cwd=str(EXE.parent))
    print("[t05b] pid", proc.pid)

    t_win = None
    hwnd = 0
    deadline = time.time() + 40
    while time.time() < deadline:
        found = [w for w in windows_of(proc.pid) if w[1][2] < 1800]
        if found:
            hwnd, rect, title = found[0]
            t_win = time.time() - start
            print(f"[t05b] 主窗口 {t_win:.2f}s 几何={rect} 标题={title!r}")
            break
        time.sleep(0.05)
    if not hwnd:
        print("[t05b] FAIL 40s 内没有窗口")
        proc.kill()
        return 1

    # 等首帧：窗口区域出现大量非黑像素
    t_frame = None
    while time.time() - start < 45:
        import mss

        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        region = {
            "left": rect.left + 60, "top": rect.top + 60,
            "width": max(80, (rect.right - rect.left) // 2),
            "height": max(80, (rect.bottom - rect.top) // 2),
        }
        with mss.MSS() as sct:
            shot = sct.grab(region)
        data = shot.rgb
        step = 4 * 7
        lit = sum(1 for i in range(0, len(data), step) if data[i] + data[i + 1] + data[i + 2] > 60)
        total = len(range(0, len(data), step))
        if lit / total > 0.5:
            t_frame = time.time() - start
            break
        time.sleep(0.05)
    print(f"[t05b] 首帧 {t_frame:.2f}s" if t_frame else "[t05b] FAIL 没等到首帧")

    # 窗口几何是否来自 settings.json
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    geo = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    ok_geo = abs(geo[2] - 1100) <= 2 and abs(geo[3] - 720) <= 2
    print("[t05b] 几何按 settings.json 恢复:", ok_geo, geo)
    grab(hwnd, "t05-exe-viewer.png")

    focused = force_foreground(hwnd)
    print("[t05b] 抢到前台:", focused)

    # ---- Ctrl+, 进设置 ----
    tail.delta()
    press(VK_CTRL, VK_COMMA)
    time.sleep(2.2)
    log_settings = tail.delta()
    route_settings = "route=settings" in log_settings and "loadFinished" in log_settings
    print("[t05b] Ctrl+, 日志 route=settings:", route_settings)
    grab(hwnd, "t05-exe-settings.png")

    # ---- Ctrl+Shift+S 唤起覆盖层（全局热键，理论上不依赖前台）----
    press(VK_CTRL, VK_SHIFT, VK_S)
    overlay = 0
    deadline = time.time() + 14
    while time.time() < deadline:
        for item, (x, y, w, h), _title in windows_of(proc.pid, 800):
            if w >= 1800 and h >= 1000:
                overlay = item
                break
        if overlay:
            break
        time.sleep(0.1)
    print("[t05b] 覆盖层窗口:", overlay or "FAIL 没出现")
    shot_log = tail.delta()
    print("[t05b] 覆盖层日志 overlay shown:", "overlay shown" in shot_log)
    if overlay:
        time.sleep(1.0)
        grab(overlay, "t05-exe-overlay.png")
        # 在覆盖层里框选一块并保存，验证「能截图」
        user32.SetCursorPos(int(overlay and 460), 400)
        time.sleep(0.2)
        _drag(460, 300, 900, 620)
        time.sleep(1.2)
        grab(overlay, "t05-exe-overlay-selected.png")
        press(VK_ESC)
        gone = wait_for(
            lambda: not any(w[0] == overlay for w in windows_of(proc.pid, 200)), 10
        )
        print("[t05b] Esc 关掉覆盖层:", gone)

    # ---- Alt+F4 退出 ----
    force_foreground(hwnd)
    press(VK_ALT, VK_F4)
    try:
        code = proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        code = -1
        print("[t05b] FAIL 15s 没退出，已强杀")
    print("[t05b] 退出码:", code)
    time.sleep(1.2)
    mtime_after = SETTINGS.stat().st_mtime if SETTINGS.exists() else 0.0
    print("[t05b] settings.json 被重写:", mtime_after > mtime_before)

    if backup.exists():
        shutil.copy2(backup, SETTINGS)
        backup.unlink()
        print("[t05b] 配置已还原")

    print("[t05b] RESULT", json.dumps({
        "winAppear": round(t_win, 2) if t_win else None,
        "firstFrame": str(round(t_frame, 2)) if t_frame else None,
        "geometryRestored": ok_geo,
        "foreground": focused,
        "settingsRoute": route_settings,
        "overlay": bool(overlay),
        "exitCode": code,
        "settingsWritten": mtime_after > mtime_before,
    }, ensure_ascii=False))
    return 0


def _drag(x1: int, y1: int, x2: int, y2: int) -> None:
    user32.SetCursorPos(x1, y1)
    time.sleep(0.15)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
    steps = 18
    for index in range(1, steps + 1):
        user32.SetCursorPos(
            int(x1 + (x2 - x1) * index / steps), int(y1 + (y2 - y1) * index / steps)
        )
        time.sleep(0.02)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP


if __name__ == "__main__":
    sys.exit(main())
