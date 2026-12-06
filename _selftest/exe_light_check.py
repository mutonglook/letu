"""打包后浅色主题验证：确认 bundle 内 UI 真的是浅色，不是源码态假象。

做法（不依赖输入注入，本机 shell 不在交互输入桌面）：
  1. 备份 settings.json，写入哨兵 values.theme='light'；
  2. 预设 route=viewer 启动 exe → 抓看图窗口 → 统计亮像素占比判浅色；
  3. 预设 route=settings 再启动一次 → 抓设置窗口 → 同样判浅色；
  4. 两次都 WM_CLOSE 退出，还原 settings.json。

暗色主题背景是 #0E0F10（亮像素占比极低），浅色是 #F4F5F6（> 60%），
因此亮度判据足以证明 bundle 里的数据主题令牌确实切到了 light。

用法：python _selftest/exe_light_check.py
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import subprocess
import time
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent
EXE = ROOT / "dist" / "乐图_v3.1.1" / "乐图.exe"
PHOTO = SHOTS / "images" / "ridge-sunrise.jpg"
APP_DATA = Path(os.environ.get("APPDATA", "")) / "Letu"
SETTINGS = APP_DATA / "settings.json"
LOG = APP_DATA / "logs" / "letu.log"

user32 = ctypes.windll.user32
WM_CLOSE = 0x0010


def win_list(pid: int) -> list[tuple[int, tuple[int, int, int, int], str]]:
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
        if width < 400 or height < 300:
            return True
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


def brightness(path: Path, ui_only: bool = False) -> dict:
    """统计窗口截图亮度。

    ui_only=True 时只取顶部标题栏 + 左右舞台留白（排除中央照片），
    否则深色照片会把浅色主题的窗口整体亮度拉低，造成误判。
    """
    im = Image.open(path).convert("RGB")
    w, h = im.size
    if ui_only:
        # 顶部 8% 标题栏 + 左右各 8% 舞台留白（照片一般居中占 60% 宽）
        bands = [
            (0, 0, w, int(h * 0.08)),
            (0, int(h * 0.12), int(w * 0.08), h),
            (int(w * 0.92), int(h * 0.12), w, h),
        ]
        px = []
        for box in bands:
            px.extend(im.crop(box).getdata())
    else:
        im.thumbnail((480, 320))
        px = list(im.getdata())
    lit = sum(1 for r, g, b in px if (r + g + b) / 3 > 200)
    dark = sum(1 for r, g, b in px if (r + g + b) / 3 < 60)
    total = len(px) or 1
    return {
        "litRatio": round(lit / total, 3),
        "darkRatio": round(dark / total, 3),
        "size": [w, h],
        "scope": "ui-bands" if ui_only else "full",
    }


def launch_route(route: str) -> tuple[subprocess.Popen, int]:
    """写哨兵 → 按指定路由启动 → 返回 (进程, 主窗口句柄)。"""
    data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    data.setdefault("values", {})["theme"] = "light"
    data.setdefault("windowState", {})["route"] = route
    data["windowState"]["viewer"] = {
        "x": 140, "y": 90, "w": 1100, "h": 720, "maximized": False,
    }
    data["windowState"]["settings"] = {
        "x": 140, "y": 90, "w": 1080, "h": 720, "maximized": False,
    }
    data["windowState"]["lastFile"] = str(PHOTO)
    SETTINGS.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    proc = subprocess.Popen([str(EXE), str(PHOTO)], cwd=str(EXE.parent))
    hwnd = 0
    deadline = time.time() + 45
    while time.time() < deadline:
        mains = [w for w in win_list(proc.pid) if w[1][2] < 1800]
        if mains:
            hwnd = mains[0][0]
            break
        time.sleep(0.1)
    return proc, hwnd


def close(proc: subprocess.Popen, hwnd: int) -> int:
    if hwnd:
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    try:
        return proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        return -1


def main() -> int:
    if not EXE.exists():
        print("[exe-light] 找不到 exe:", EXE)
        return 1

    backup = APP_DATA / "settings.json.exelightbak"
    original = SETTINGS.read_bytes() if SETTINGS.exists() else None
    if original is not None:
        backup.write_bytes(original)

    result: dict = {}
    failures: list[str] = []
    try:
        # ---------- 看图页 ----------
        proc, hwnd = launch_route("viewer")
        if not hwnd:
            failures.append("看图窗口没出现")
        else:
            time.sleep(2.0)
            path = grab(hwnd, "t05-exe-light-viewer.png")
            result["viewer"] = brightness(path, ui_only=True)
            print("[exe-light] viewer brightness (UI 区域)", result["viewer"])
            if result["viewer"]["litRatio"] < 0.70:
                failures.append(f"打包看图页 UI 不是浅色: {result['viewer']}")
            result["viewerExit"] = close(proc, hwnd)

        time.sleep(1.0)

        # ---------- 设置页 ----------
        proc2, hwnd2 = launch_route("settings")
        if not hwnd2:
            failures.append("设置窗口没出现")
        else:
            time.sleep(2.0)
            path2 = grab(hwnd2, "t05-exe-light-settings.png")
            result["settings"] = brightness(path2)
            print("[exe-light] settings brightness", result["settings"])
            if result["settings"]["litRatio"] < 0.55:
                failures.append(f"打包设置页不是浅色: {result['settings']}")
            result["settingsExit"] = close(proc2, hwnd2)

        # ---------- 日志：bundle 内主题解析 ----------
        log = LOG.read_text(encoding="utf-8", errors="ignore") if LOG.exists() else ""
        hits = [line for line in log.splitlines()
                if "theme changed" in line.lower() and "light" in line.lower()]
        result["themeLog"] = hits[-2:]
        print("[exe-light] 日志 light 主题行", hits[-2:] if hits else "无")
        if not hits:
            failures.append("日志未见 bundle 内 light 主题切换")
    finally:
        if original is not None:
            SETTINGS.write_bytes(original)
        elif SETTINGS.exists():
            SETTINGS.unlink()
        if backup.exists():
            backup.unlink()
        print("[exe-light] 配置已还原")

    print("[exe-light] RESULT", json.dumps(result, ensure_ascii=False))
    if failures:
        print("FAIL " + "; ".join(failures))
        return 1
    print("PASS 打包 exe 浅色主题")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
