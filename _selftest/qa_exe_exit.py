"""QA：打包 exe 的真实进程退出洁净度（WM_HOTKEY 覆盖层 → WM_CLOSE → 日志扫描）。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
EXE = ROOT / "dist" / "乐图_v3.1.1" / "乐图.exe"
PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"
APPDATA = Path(os.environ.get("APPDATA", ""))
SETTINGS = APPDATA / "Letu" / "settings.json"
LOG = APPDATA / "Letu" / "logs" / "letu.log"
user32 = ctypes.windll.user32
WM_HOTKEY, WM_CLOSE, HOTKEY_ID = 0x0312, 0x0010, 0xA100


def windows(pid):
    out = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            r = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            if r.right - r.left >= 200 and r.bottom - r.top >= 200:
                out.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    return out


def main():
    if not EXE.exists():
        print("[EXE] FAIL 找不到 exe")
        return 1
    bak = SETTINGS.with_suffix(".json.qaexebak")
    if SETTINGS.exists():
        shutil.copy2(SETTINGS, bak)
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}
        data.setdefault("windowState", {})
        data["windowState"]["route"] = "viewer"
        data["windowState"]["lastFile"] = str(PHOTO)
        SETTINGS.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        size = LOG.stat().st_size if LOG.exists() else 0
        p = subprocess.Popen([str(EXE), str(PHOTO)], cwd=str(EXE.parent))
        hwnd = 0
        for _ in range(200):
            ws = windows(p.pid)
            if ws:
                hwnd = ws[0]
                break
            time.sleep(0.1)
        print(f"[EXE] 主窗口 hwnd={hwnd}")
        if not hwnd:
            p.kill()
            return 1
        time.sleep(1.5)
        tid = user32.GetWindowThreadProcessId(hwnd, None)
        posted = bool(user32.PostThreadMessageW(tid, WM_HOTKEY, HOTKEY_ID, 0))
        time.sleep(1.5)
        overlays = [h for h in windows(p.pid) if h != hwnd]
        print(f"[EXE] hotkey posted={posted}, overlay={len(overlays)}")
        for h in overlays:
            user32.PostMessageW(h, WM_CLOSE, 0, 0)
        time.sleep(1.0)
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        try:
            code = p.wait(timeout=25)
        except subprocess.TimeoutExpired:
            p.kill()
            code = -1
        with open(LOG, "rb") as fh:
            fh.seek(size)
            tail = fh.read().decode("utf-8", errors="ignore")
        tb = tail.count("Traceback")
        okf = tail.count("ok=False")
        lines = [ln for ln in tail.splitlines() if "ERROR" in ln or "Traceback" in ln][-6:]
        print(f"[EXE] {'PASS' if code == 0 and tb == 0 and okf == 0 else 'FAIL'} "
              f"exitCode={code}, Traceback={tb}, ok=False={okf}, errLines={lines}")
    finally:
        if bak.exists():
            shutil.copy2(bak, SETTINGS)
            bak.unlink()
            print("[EXE] 配置已还原")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
