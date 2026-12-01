"""乐图 LeTu — 注册为 Windows 的图片打开方式（默认看图程序）。

现实约束（必须说清楚，否则用户会以为按钮坏了）：
Windows 8 起，文件关联的最终决定权被系统收走了（UserChoice 带哈希校验），
**没有任何第三方软件可以静默把自己设成默认看图程序**——能做到这点的只有
用户自己在"设置 → 默认应用"里点一下，或者安装器调用系统 UI。

所以乐图做的是规范里允许的那部分：
1. 注册 ProgID `LeTu.Image`，写好打开命令和图标；
2. 给常见图片扩展名加 `OpenWithProgids` 条目 → 右键"打开方式"里出现乐图，
   并且"始终使用"点一次就生效；
3. 声明 `RegisteredApplications` + `Capabilities` → 乐图会出现在
   Windows 设置的"默认应用 → 按文件类型/按应用"列表里；
4. 一键跳到系统设置页，剩下那一步交给用户点。

全部只写 HKEY_CURRENT_USER，不需要管理员权限。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

PROGID = "LeTu.Image"
APP_KEY = "LeTu.Capabilities"
APP_LABEL = "乐图"

# 这些扩展名注册"用乐图打开"。图片类为主，顺带把 CAD / PDF 也带上——
# 乐图本来就能开，多一个入口不亏。
EXTENSIONS = [
    # 只注册 formats._ALL_EXTS 真正能解码的扩展名；.avif/.jxl 引擎不支持，
    # 注册后双击只会报"不支持"，违反 README §4 的诚实能力表。
    ".png", ".jpg", ".jpeg", ".jfif", ".bmp", ".gif", ".webp", ".tif", ".tiff",
    ".ico", ".svg", ".heic", ".heif", ".psd", ".psb",
    ".cr2", ".cr3", ".nef", ".arw", ".dng", ".raf", ".rw2", ".orf", ".pef",
    ".dxf", ".dwg", ".ai", ".eps", ".cdr", ".pdf",
]


def exe_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    return Path(sys.executable)


def app_command() -> str:
    """右键"打开方式"实际执行的命令行。"""
    if getattr(sys, "frozen", False):
        return f'"{exe_path()}" "%1"'
    entry = Path(__file__).resolve().parent.parent / "main.py"
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    return f'"{pyw if pyw.exists() else exe}" "{entry}" "%1"'


def _icon() -> str:
    if getattr(sys, "frozen", False):
        return f'"{exe_path()}",0'
    ico = Path(__file__).resolve().parent.parent / "assets" / "letu.ico"
    return f'"{ico}",0' if ico.exists() else f'"{exe_path()}",0'


def exe_name() -> str:
    """注册 Applications 条目时用的可执行文件名（打包前后要对得上）。"""
    return Path(sys.executable).name if getattr(sys, "frozen", False) else "乐图.exe"


def register() -> tuple[bool, str]:
    """把乐图注册进系统的"打开方式"。返回 (成功, 说明)。"""
    import winreg as wr

    try:
        cls = wr.CreateKeyEx(wr.HKEY_CURRENT_USER, r"Software\Classes", 0,
                             wr.KEY_ALL_ACCESS)

        # 1) ProgID：双击时真正执行什么
        with wr.CreateKeyEx(cls, PROGID, 0, wr.KEY_ALL_ACCESS) as k:
            wr.SetValueEx(k, "", 0, wr.REG_SZ, "乐图图片")
            with wr.CreateKeyEx(k, r"DefaultIcon", 0, wr.KEY_ALL_ACCESS) as ik:
                wr.SetValueEx(ik, "", 0, wr.REG_SZ, _icon())
            with wr.CreateKeyEx(k, r"shell\open\command", 0, wr.KEY_ALL_ACCESS) as ck:
                wr.SetValueEx(ck, "", 0, wr.REG_SZ, app_command())
        with wr.CreateKeyEx(cls, PROGID + r"\Application", 0, wr.KEY_ALL_ACCESS) as k:
            wr.SetValueEx(k, "ApplicationName", 0, wr.REG_SZ, APP_LABEL)
            wr.SetValueEx(k, "ApplicationIcon", 0, wr.REG_SZ, _icon())

        # 2) 扩展名 → OpenWithProgids（右键"打开方式"里出现乐图）
        for ext in EXTENSIONS:
            try:
                with wr.CreateKeyEx(cls, rf"{ext}\OpenWithProgids", 0,
                                    wr.KEY_ALL_ACCESS) as k:
                    wr.SetValueEx(k, PROGID, 0, wr.REG_NONE, b"")
            except OSError:
                continue          # 某个扩展名被策略锁了，跳过，不影响其他

        # 3) Applications 条目：任务栏/打开方式的备选列表里带上乐图
        exe_name_ = exe_name()
        with wr.CreateKeyEx(cls, rf"Applications\{exe_name_}", 0, wr.KEY_ALL_ACCESS) as k:
            wr.SetValueEx(k, "FriendlyAppName", 0, wr.REG_SZ, APP_LABEL)
            with wr.CreateKeyEx(k, r"shell\open\command", 0, wr.KEY_ALL_ACCESS) as ck:
                wr.SetValueEx(ck, "", 0, wr.REG_SZ, app_command())
            with wr.CreateKeyEx(k, r"SupportedTypes", 0, wr.KEY_ALL_ACCESS) as sk:
                for ext in EXTENSIONS:
                    wr.SetValueEx(sk, ext, 0, wr.REG_SZ, "")

        # 4) RegisteredApplications + Capabilities：
        #    这一步让乐图出现在 Win11「设置 → 默认应用」的应用列表里
        with wr.CreateKeyEx(wr.HKEY_CURRENT_USER, rf"Software\{APP_KEY}", 0,
                            wr.KEY_ALL_ACCESS) as cap:
            wr.SetValueEx(cap, "ApplicationName", 0, wr.REG_SZ, APP_LABEL)
            wr.SetValueEx(cap, "ApplicationIcon", 0, wr.REG_SZ, _icon())
            wr.SetValueEx(cap, "ApplicationDescription", 0, wr.REG_SZ,
                          "看图 · 截图 · 识别 · 翻译")
            with wr.CreateKeyEx(cap, "FileAssociations", 0, wr.KEY_ALL_ACCESS) as fa:
                for ext in EXTENSIONS:
                    wr.SetValueEx(fa, ext, 0, wr.REG_SZ, PROGID)
        with wr.CreateKeyEx(wr.HKEY_CURRENT_USER, r"Software\RegisteredApplications", 0,
                            wr.KEY_ALL_ACCESS) as ra:
            wr.SetValueEx(ra, "LeTu", 0, wr.REG_SZ, rf"Software\{APP_KEY}")

        try:
            cls.Close()
        except Exception:
            pass
        return True, "已注册为图片打开方式"
    except OSError as exc:
        return False, f"注册失败：{exc}"


def _delete_tree(root, path: str) -> None:
    """连子树一起删。

    winreg.DeleteKey 遇到还有子键的键会直接报 OSError——之前"取消注册"没删干净
    就是这个原因（DefaultIcon 子键还在，ProgID 键就一直在，is_registered 永远为真）。
    """
    import winreg as wr

    try:
        with wr.OpenKey(root, path, 0, wr.KEY_ALL_ACCESS) as k:
            while True:
                try:
                    sub = wr.EnumKey(k, 0)
                except OSError:
                    break
                _delete_tree(root, rf"{path}\{sub}")
    except OSError:
        return
    try:
        wr.DeleteKey(root, path)
    except OSError:
        pass


def unregister() -> tuple[bool, str]:
    import winreg as wr

    try:
        for ext in EXTENSIONS:
            try:
                with wr.OpenKey(wr.HKEY_CURRENT_USER,
                                rf"Software\Classes\{ext}\OpenWithProgids", 0,
                                wr.KEY_ALL_ACCESS) as k:
                    wr.DeleteValue(k, PROGID)
            except OSError:
                pass
        # 两个 ProgID 分支（ProgID 与 ProgID\Application 其实是同一棵树，删一次就够，
        # 但分两行更保险：Application 也可能被单独写脏）
        _delete_tree(wr.HKEY_CURRENT_USER, rf"Software\Classes\{PROGID}")
        _delete_tree(wr.HKEY_CURRENT_USER, rf"Software\Classes\Applications\{exe_name()}")
        _delete_tree(wr.HKEY_CURRENT_USER, rf"Software\Classes\Applications\乐图.exe")
        _delete_tree(wr.HKEY_CURRENT_USER, rf"Software\{APP_KEY}")
        try:
            with wr.OpenKey(wr.HKEY_CURRENT_USER, r"Software\RegisteredApplications", 0,
                            wr.KEY_ALL_ACCESS) as ra:
                wr.DeleteValue(ra, "LeTu")
        except OSError:
            pass
        return True, "已取消注册"
    except OSError as exc:
        return False, f"取消注册失败：{exc}"


def is_registered() -> bool:
    import winreg as wr
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, rf"Software\Classes\{PROGID}", 0):
            return True
    except OSError:
        return False


def open_default_apps_settings() -> bool:
    """跳到系统"默认应用"设置页，让用户自己把乐图设为默认。"""
    for uri in ("ms-settings:defaultapps?registeredAppUser=LeTu",
                "ms-settings:defaultapps"):
        try:
            os.startfile(uri)       # noqa: S606 (本地系统设置页，非外部输入)
            return True
        except OSError:
            continue
    return False
