"""乐图 LeTu — 开机自启动（HKCU\\...\\Run）。

为什么用注册表 Run 键而不是"启动文件夹放快捷方式"：
- 不用创建/维护 .lnk，代码里几行就能增删查；
- 卸载（删目录）后残留只是一条指向不存在路径的注册表值，Windows 会自动忽略；
- 绿色版没有安装程序，跑不了安装器的自启选项。

注意：只写 HKCU，不需要管理员权限，也不影响其他用户。
"""
from __future__ import annotations

import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "LeTu"


def _app_cmd() -> str:
    """当前可执行文件的启动命令（打包后是 exe，源码模式是 python main.py）。"""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}" --tray'
    entry = Path(__file__).resolve().parent.parent / "main.py"
    # 源码模式用 pythonw 更接近真实体验（不弹控制台窗口）
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    runner = pyw if pyw.exists() else exe
    return f'"{runner}" "{entry}" --tray'


def is_enabled() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
            return bool(value)
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_enabled(on: bool) -> tuple[bool, str]:
    """返回 (是否成功, 说明)。失败不抛异常——设置项不该把程序弄崩。"""
    import winreg
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
            if on:
                winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, _app_cmd())
                return True, "已设置开机自启动"
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
            return True, "已取消开机自启动"
    except OSError as exc:
        return False, f"写入注册表失败：{exc}"


def refresh_if_enabled() -> None:
    """程序移动了位置（换目录/改文件名）时，把 Run 值里的路径同步过来。"""
    if not is_enabled():
        return
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
            want = _app_cmd()
            if value != want:
                winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, want)
    except OSError:
        pass
