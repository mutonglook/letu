"""打包后自检（REG-01 / REG-03）：PYZ 收集 / CLI / 本地静态源链路。

跑法：
    python tools/verify_update.py                 # 源码树自检
    python tools/verify_update.py --exe 乐图.exe   # 打包产物自检（onedir）
    python tools/verify_update.py --check-url http://127.0.0.1:8000/update.json
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

UPDATER_MODULES = (
    "letu.updater", "letu.updater.version", "letu.updater.manifest",
    "letu.updater.http", "letu.updater.verify", "letu.updater.backup",
    "letu.updater.apply", "letu.updater.log", "letu.updater.controller",
)
SHELL_MODULES = (
    "letu.ui_shell", "letu.ui_shell.contracts", "letu.ui_shell.title_strip",
    "letu.ui_shell.footer_bar", "letu.ui_shell.empty_state",
    "letu.ui_shell.theme_mode", "letu.ui_shell.update_panels",
)


def check_modules() -> list[str]:
    errors: list[str] = []
    for name in UPDATER_MODULES + SHELL_MODULES:
        try:
            __import__(name)
        except Exception as exc:                    # noqa: BLE001
            errors.append(f"模块无法导入：{name}（{exc}）")
    return errors


def check_spec() -> list[str]:
    errors: list[str] = []
    text = (ROOT / "build" / "letu.spec").read_text("utf-8")
    for name in UPDATER_MODULES + SHELL_MODULES:
        if f'"{name}"' not in text:
            errors.append(f"letu.spec hiddenimports 缺少：{name}")
    if "upx=False" not in text:
        errors.append("打包配置启用了 UPX（会提高杀软误报率）")
    return errors


def check_cli(exe: str | None) -> list[str]:
    errors: list[str] = []
    cmd = [exe, "--version"] if exe else [sys.executable, str(ROOT / "main.py"), "--version"]
    try:
        # Windows 控制台输出可能是 GBK；强制 replace 解码，避免解码异常
        # 让 stdout/stderr 变成 None，进而把自检脚本自己搞崩。
        out = subprocess.run(cmd, capture_output=True, text=True,
                             encoding="utf-8", errors="replace",
                             timeout=20, check=False)
        stdout, stderr = out.stdout or "", out.stderr or ""
        if out.returncode != 0 or "2.6.1" not in (stdout + stderr):
            errors.append(f"--version 异常：{stdout.strip()} {stderr.strip()}")
    except (OSError, subprocess.SubprocessError) as exc:
        errors.append(f"--version 无法执行：{exc}")
    if exe:
        cmd = [exe, "--selfcheck"]
        try:
            out = subprocess.run(cmd, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace",
                                 timeout=20, check=False)
            if out.returncode != 0:
                errors.append("--selfcheck 返回非零")
        except (OSError, subprocess.SubprocessError) as exc:
            errors.append(f"--selfcheck 无法执行：{exc}")
    return errors


def check_url(url: str) -> list[str]:
    """可选：对本地静态服务器跑一遍检查→解析→校验链路。"""
    errors: list[str] = []
    try:
        from letu.updater.http import fetch
        from letu.updater.manifest import parse
        raw = fetch(url, timeout=5)
        m = parse(raw, url)
        if not m.version:
            errors.append("manifest 缺少版本")
    except Exception as exc:                        # noqa: BLE001
        errors.append(f"更新源链路失败：{exc}")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="乐图更新器打包自检")
    ap.add_argument("--exe", default="", help="打包后的 乐图.exe 路径")
    ap.add_argument("--check-url", default="", help="可选：静态 manifest URL")
    args = ap.parse_args()

    errors: list[str] = []
    errors += check_modules()
    errors += check_spec()
    errors += check_cli(args.exe or None)
    if args.check_url:
        errors += check_url(args.check_url)

    if errors:
        print("自检失败：")
        for e in errors:
            print("  -", e)
        return 1
    print("更新器自检通过：模块收集 / CLI / manifest 链路均正常")
    return 0


if __name__ == "__main__":
    sys.exit(main())
