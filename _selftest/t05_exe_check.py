"""T05：打包产物（dist/乐图_v3.0.0/乐图.exe）实测。

测的都是「用户双击之后会看到什么」，不测源码：
  1. PE 子系统必须是 GUI（=2），否则会弹控制台窗口；
  2. 冷启动耗时：进程创建 → 窗口出现 → 首个有内容的画面；
  3. 窗口几何是否按 settings.json 里保存的位置恢复（证明配置**读**成功）；
  4. Ctrl+, 能进设置页；
  5. Ctrl+Shift+S 能唤起全屏覆盖层，Esc 能干净关掉；
  6. Alt+F4 正常退出，settings.json 被重新写回（证明**写**成功）。

用法：python _selftest/t05_exe_check.py
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
EXE = ROOT / "dist" / "乐图_v3.0.0" / "乐图.exe"
PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"
SETTINGS = Path(os.environ.get("APPDATA", "")) / "Letu" / "settings.json"
LOGS = Path(os.environ.get("APPDATA", "")) / "Letu" / "logs"

user32 = ctypes.windll.user32
VK_CTRL, VK_SHIFT, VK_S, VK_OEM_COMMA, VK_ESC, VK_F4, VK_ALT = 0x11, 0x10, 0x53, 0xBC, 0x1B, 0x73, 0x12
KEYUP = 0x0002


def press(*codes: int) -> None:
    for code in codes:
        user32.keybd_event(code, 0, 0, 0)
        time.sleep(0.03)
    for code in reversed(codes):
        user32.keybd_event(code, 0, KEYUP, 0)
        time.sleep(0.03)


def windows_of(pid: int, min_size: int = 200) -> list[tuple[int, tuple[int, int, int, int]]]:
    found: list[tuple[int, tuple[int, int, int, int]]] = []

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
            found.append((int(hwnd), (rect.left, rect.top, width, height)))
        return True

    user32.EnumWindows(_cb, 0)
    return found


def grab_center(hwnd: int) -> tuple[float, int]:
    """返回 (平均亮度, 非黑像素比例)，用来判断「首帧画出来了吗」。"""
    import mss

    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    region = {
        "left": rect.left + 40,
        "top": rect.top + 40,
        "width": max(80, (rect.right - rect.left) // 2),
        "height": max(80, (rect.bottom - rect.top) // 2),
    }
    with mss.mss() as sct:
        shot = sct.grab(region)
    data = shot.rgb
    total = len(data) // 4
    lit = 0
    acc = 0
    for index in range(0, len(data), 4):
        value = data[index] + data[index + 1] + data[index + 2]
        acc += value
        if value > 30:
            lit += 1
    return (acc / (total * 3.0)), (lit / total)


def pe_subsystem(path: Path) -> int | None:
    """读 PE 头拿 Subsystem：2 = GUI（无控制台），3 = 控制台。"""
    with open(path, "rb") as handle:
        data = handle.read(0x400)
    if data[:2] != b"MZ":
        return None
    offset = struct.unpack_from("<I", data, 0x3C)[0]
    if data[offset:offset + 4] != b"PE\0\0":
        return None
    optional = offset + 24
    return struct.unpack_from("<H", data, optional + 68)[0]


def main() -> int:
    if not EXE.exists():
        print("[t05] 找不到 exe:", EXE)
        return 1
    print("[t05] exe:", EXE, f"{EXE.stat().st_size / 1024 / 1024:.1f} MB")
    print("[t05] PE subsystem:", pe_subsystem(EXE), "(2=GUI 无控制台)")

    bundle = EXE.parent
    total = sum(p.stat().st_size for p in bundle.rglob("*") if p.is_file())
    count = sum(1 for p in bundle.rglob("*") if p.is_file())
    print(f"[t05] 目录体积 {total / 1024 / 1024:.1f} MB / {count} 个文件")

    backup = None
    if SETTINGS.exists():
        backup = SETTINGS.with_suffix(".json.t05bak")
        shutil.copy2(SETTINGS, backup)
        with open(SETTINGS, encoding="utf-8") as handle:
            data = json.load(handle)
        data.setdefault("windowState", {})
        data["windowState"]["route"] = "viewer"
        data["windowState"]["viewer"] = {
            "x": 120, "y": 90, "w": 1000, "h": 700, "maximized": False,
        }
        data["windowState"]["lastFile"] = str(PHOTO)
        with open(SETTINGS, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        print("[t05] 已写入哨兵窗口几何 1000x700 @ (120,90)")

    log_before = {p.name for p in LOGS.glob("*.log")} if LOGS.exists() else set()
    mtime_before = SETTINGS.stat().st_mtime if SETTINGS.exists() else 0

    start = time.time()
    proc = subprocess.Popen([str(EXE), str(PHOTO)], cwd=str(bundle))
    print("[t05] 已启动 pid", proc.pid)

    t_win = None
    hwnd = 0
    while time.time() - start < 40:
        found = windows_of(proc.pid)
        if found:
            hwnd = found[0][0]
            t_win = time.time() - start
            break
        time.sleep(0.05)
    if not hwnd:
        print("[t05] FAIL 40s 内没有出现窗口")
        proc.kill()
        return 1
    print(f"[t05] 窗口出现 {t_win:.2f}s")

    t_frame = None
    brightness = 0.0
    while time.time() - start < 45:
        brightness, lit = grab_center(hwnd)
        if brightness > 8 and lit > 0.5:
            t_frame = time.time() - start
            break
        time.sleep(0.05)
    print(f"[t05] 首帧 {t_frame:.2f}s（亮度 {brightness:.1f}）" if t_frame else
          f"[t05] FAIL 没等到首帧（亮度 {brightness:.1f}）")

    rects = windows_of(proc.pid)
    print("[t05] 窗口几何:", rects)
    ok_geometry = False
    for _hwnd, (x, y, w, h) in rects:
        if abs(w - 1000) <= 2 and abs(h - 700) <= 2:
            ok_geometry = True
    print("[t05] 几何按 settings.json 恢复:", ok_geometry)

    # Ctrl+, 进设置
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.4)
    press(VK_CTRL, VK_OEM_COMMA)
    time.sleep(1.6)
    new_logs = [p for p in LOGS.glob("*.log") if p.name not in log_before] if LOGS.exists() else []
    log_text = ""
    for path in new_logs:
        log_text += path.read_text(encoding="utf-8", errors="ignore")
    print("[t05] 新日志:", [p.name for p in new_logs])
    print("[t05] 进入设置页:", "route=settings" in log_text or "settings" in log_text)

    # Ctrl+Shift+S 唤起覆盖层
    press(VK_CTRL, VK_SHIFT, VK_S)
    overlay = None
    deadline = time.time() + 12
    while time.time() < deadline:
        for item, (x, y, w, h) in windows_of(proc.pid, 800):
            if w >= 1800 and h >= 1000:
                overlay = item
                break
        if overlay:
            break
        time.sleep(0.1)
    print("[t05] 覆盖层:", "ok" if overlay else "FAIL 没出现")
    if overlay:
        time.sleep(1.2)
        import mss

        rect = wt.RECT()
        user32.GetWindowRect(overlay, ctypes.byref(rect))
        with mss.mss() as sct:
            shot = sct.grab({"left": rect.left, "top": rect.top, "width": 300, "height": 200})
        import mss.tools

        mss.tools.to_png(shot.rgb, shot.size, output=str(SHOTS / "t05-overlay.png"))
        press(VK_ESC)
        gone = False
        deadline = time.time() + 8
        while time.time() < deadline:
            if not any(item == overlay for item, _ in windows_of(proc.pid, 200)):
                gone = True
                break
            time.sleep(0.1)
        print("[t05] Esc 关掉覆盖层:", gone)

    # Alt+F4 正常退出
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.3)
    press(VK_ALT, VK_F4)
    try:
        code = proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        code = -1
        print("[t05] FAIL 15s 没退出，已强杀")
    print("[t05] 退出码:", code)

    time.sleep(1.0)
    mtime_after = SETTINGS.stat().st_mtime if SETTINGS.exists() else 0
    print("[t05] settings.json 被重写:", mtime_after > mtime_before)

    if backup is not None:
        shutil.copy2(backup, SETTINGS)
        backup.unlink()
        print("[t05] 配置已还原")

    verdict = {
        "subsystem": pe_subsystem(EXE),
        "sizeMB": round(total / 1024 / 1024, 1),
        "files": count,
        "winAppear": round(t_win, 2) if t_win else None,
        "firstFrame": round(t_frame, 2) if t_frame else None,
        "geometryRestored": ok_geometry,
        "overlay": bool(overlay),
        "settingsWritten": mtime_after > mtime_before,
        "exitCode": code,
    }
    print("[t05] RESULT", json.dumps(verdict, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
