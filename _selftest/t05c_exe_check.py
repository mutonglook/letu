"""T05-c：打包 exe 的「热键 → 覆盖层」与「设置页」实测（不依赖输入注入）。

背景：本机 shell 进程不在交互式输入桌面上，`SendInput` 恒返回 0（旧脚本
t05_exe_check.py 的 Ctrl+, / Ctrl+Shift+S 因此从没进过应用）。所以本脚本换成
与 Windows 投递路径等价的两种系统消息：

  * `PostThreadMessage(tid, WM_HOTKEY, 0xA100, 0)` —— 应用是用
    `RegisterHotKey(None, ...)` 注册的，WM_HOTKEY 本来就进线程队列，
    这和真实按键被系统转换后的结果完全一致；
  * `PostMessage(hwnd, WM_CLOSE, ...)` —— 与点标题栏关闭等价。

覆盖层里的拖拽选区需要真实鼠标（Chromium 只听原始输入），本脚本不做，
那一步由源码态 case（_selftest/shot_case.py / ui_shots.py）覆盖。

用法：python _selftest/t05c_exe_check.py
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
EXE = ROOT / "dist" / "乐图_v3.1.0" / "乐图.exe"
PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"
APP_DATA = Path(os.environ.get("APPDATA", "")) / "Letu"
SETTINGS = APP_DATA / "settings.json"
LOG = APP_DATA / "logs" / "letu.log"

user32 = ctypes.windll.user32
WM_HOTKEY = 0x0312
WM_CLOSE = 0x0010
HOTKEY_ID = 0xA100


def win_list(pid: int, min_size: int = 120) -> list[tuple[int, tuple[int, int, int, int], str]]:
    found: list[tuple[int, tuple[int, int, int, int], str]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _cb(hwnd, _lp):  # noqa: ANN001
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid or not user32.IsWindowVisible(hwnd):
            return True
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if width >= min_size and height >= min_size:
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            found.append((int(hwnd), (rect.left, rect.top, width, height), buf.value))
        return True

    user32.EnumWindows(_cb, 0)
    return found


def grab(hwnd: int, name: str) -> Path:
    import mss
    import mss.tools

    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    region = {
        "left": rect.left, "top": rect.top,
        "width": rect.right - rect.left, "height": rect.bottom - rect.top,
    }
    target = SHOTS / name
    with mss.MSS() as sct:
        shot = sct.grab(region)
        mss.tools.to_png(shot.rgb, shot.size, output=str(target))
    return target


def wait_for(predicate, timeout: float, step: float = 0.05) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return False


def launch(extra_route: str) -> tuple[subprocess.Popen, int]:
    """写哨兵配置 → 启动 → 返回 (进程, 主窗口句柄)。"""
    data = json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}
    data.setdefault("windowState", {})
    data["windowState"]["route"] = extra_route
    data["windowState"]["viewer"] = {"x": 140, "y": 100, "w": 1100, "h": 720, "maximized": False}
    data["windowState"]["settings"] = {"x": 140, "y": 100, "w": 1080, "h": 720, "maximized": False}
    data["windowState"]["lastFile"] = str(PHOTO)
    SETTINGS.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    start = time.time()
    proc = subprocess.Popen([str(EXE), str(PHOTO)], cwd=str(EXE.parent))
    hwnd = 0
    deadline = time.time() + 40
    while time.time() < deadline:
        main = [w for w in win_list(proc.pid) if w[1][2] < 1800]
        if main:
            hwnd = main[0][0]
            print(f"[t05c] 窗口出现 {time.time() - start:.2f}s 标题={main[0][2]!r} 几何={main[0][1]}")
            break
        time.sleep(0.05)
    return proc, hwnd


def log_tail(size: int) -> tuple[int, str]:
    if not LOG.exists():
        return 0, ""
    with open(LOG, "rb") as handle:
        handle.seek(size)
        raw = handle.read()
    return size + len(raw), raw.decode("utf-8", errors="ignore")


def main() -> int:
    if not EXE.exists():
        print("[t05c] 找不到 exe:", EXE)
        return 1

    backup = APP_DATA / "settings.json.t05cbak"
    if SETTINGS.exists():
        shutil.copy2(SETTINGS, backup)
    result: dict[str, object] = {}
    try:
        # ---------- 1) 看图路由 ----------
        proc, hwnd = launch("viewer")
        if not hwnd:
            print("[t05c] FAIL 没等到主窗口")
            proc.kill()
            return 1
        time.sleep(1.6)
        grab(hwnd, "t05-exe-viewer.png")
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        geo = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
        result["geometryRestored"] = abs(geo[2] - 1100) <= 2 and abs(geo[3] - 720) <= 2
        print("[t05c] 几何按 settings.json 恢复:", result["geometryRestored"], geo)

        # ---------- 2) 全局热键 → 截图覆盖层 ----------
        size, _ = log_tail(0)
        tid = user32.GetWindowThreadProcessId(hwnd, None)
        posted = bool(user32.PostThreadMessageW(tid, WM_HOTKEY, HOTKEY_ID, 0))
        print("[t05c] 投递 WM_HOTKEY:", posted, "tid", tid)

        overlay = 0
        deadline = time.time() + 15
        while time.time() < deadline:
            for item, (x, y, w, h), _title in win_list(proc.pid, 800):
                if w >= 1800 and h >= 1000:
                    overlay = item
                    break
            if overlay:
                break
            time.sleep(0.1)
        size, text = log_tail(size)
        print("[t05c] 覆盖层窗口:", overlay or "FAIL")
        print("[t05c] 日志已收到热键:", "hotkey fired action=screenshot" in text)
        result["overlay"] = bool(overlay)
        if overlay:
            time.sleep(1.6)
            grab(overlay, "t05-exe-overlay.png")
            user32.PostMessageW(overlay, WM_CLOSE, 0, 0)
            gone = wait_for(lambda: not any(w[0] == overlay for w in win_list(proc.pid, 200)), 10)
            print("[t05c] 覆盖层可关闭:", gone)
            result["overlayClosed"] = gone

        # ---------- 3) 设置页 ----------
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        try:
            code = proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = -1
        print("[t05c] 看图窗口关闭退出码:", code)
        result["viewerExitCode"] = code

        proc, hwnd = launch("settings")
        if not hwnd:
            print("[t05c] FAIL 设置路由没起窗口")
            return 1
        time.sleep(2.0)
        grab(hwnd, "t05-exe-settings.png")
        size, text = log_tail(0)
        print("[t05c] 设置页加载:", "loadFinished=True route=settings" in text)
        result["settingsPage"] = "loadFinished=True route=settings" in text

        mtime_before = SETTINGS.stat().st_mtime
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        try:
            code = proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = -1
        time.sleep(1.2)
        print("[t05c] 设置窗口关闭退出码:", code)
        print("[t05c] settings.json 被重写:", SETTINGS.stat().st_mtime > mtime_before)
        result["settingsExitCode"] = code
        result["settingsWritten"] = SETTINGS.stat().st_mtime > mtime_before
    finally:
        if backup.exists():
            shutil.copy2(backup, SETTINGS)
            backup.unlink()
            print("[t05c] 配置已还原")

    print("[t05c] RESULT", json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
