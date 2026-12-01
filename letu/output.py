"""乐图 LeTu — 图片输出：打印、设为桌面壁纸。

放在独立模块里，是因为这两件事都要碰系统 API（打印对话框 / 注册表 / DWM 之外的
SystemParametersInfo），跟 UI 编排混在一起不好测，也不好做「不真的改用户桌面」的干跑测试。

打印走 Qt 原生打印对话框（Windows 上就是系统打印面板），图片按纸张居中、等比缩放，
不拉伸变形；壁纸则先落盘到 %APPDATA%\\LeTu\\wallpaper\\ 再通知系统刷新——
直接给内存里的 QImage 是不行的，SystemParametersInfo 只认文件路径，而且文件必须长期存在。
"""
from __future__ import annotations

import ctypes
import time
import uuid
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter

from .config import sub_dir

# Windows 壁纸摆放方式：注册表 HKCU\Control Panel\Desktop 的两个值
# WallpaperStyle / TileWallpaper。取自 Windows 官方取值，别自己编。
WALLPAPER_STYLES: dict[str, tuple[str, str]] = {
    "fill":    ("10", "0"),   # 填充（等比裁切，Win10/11 默认）
    "fit":     ("6", "0"),    # 适应（等比留边）
    "stretch": ("2", "0"),    # 拉伸（会变形）
    "tile":    ("0", "1"),    # 平铺
    "center":  ("0", "0"),    # 居中
}

SPI_SETDESKWALLPAPER = 0x0014
SPIF_UPDATEINIFILE = 0x0001
SPIF_SENDCHANGE = 0x0002


def wallpaper_path(unique: bool = False) -> Path:
    d = sub_dir("wallpaper")
    if not unique:
        return d / "letu_wallpaper.jpg"
    return d / f"letu_wallpaper_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.jpg"


def prepare_wallpaper(img: QImage) -> tuple[bool, str]:
    """把图片压成 JPEG 落盘，返回 (成功, 路径或错误)。"""
    if img is None or img.isNull():
        return False, "没有可设置的图片"
    try:
        # 每次换一个文件名：SystemParametersInfoW 传与当前壁纸相同的路径时
        # Windows 可能命中缓存不重读文件，换图 / 换样式就"没反应"。
        out = wallpaper_path(True)
        out.parent.mkdir(parents=True, exist_ok=True)
        # 去掉 alpha：JPEG 不支持透明，直接 save 会得到黑底
        rgb = img.convertToFormat(QImage.Format.Format_RGB32)
        if not rgb.save(str(out), "JPG", 95):
            return False, "壁纸文件写入失败"
        try:
            old = sorted(p for p in out.parent.glob("letu_wallpaper_*.jpg")
                         if p != out)
            for p in old[:-6]:      # 只留最近 6 份，别无限堆积
                p.unlink(missing_ok=True)
        except Exception:
            pass
        return True, str(out)
    except Exception as exc:
        return False, str(exc)


def set_wallpaper(img: QImage, style: str = "fill", apply: bool = True) -> tuple[bool, str]:
    """设为桌面壁纸。apply=False 只准备文件，不动系统（给自测用）。"""
    ok, path = prepare_wallpaper(img)
    if not ok:
        return False, path
    if not apply:
        return True, path
    try:
        import winreg

        ws, tile = WALLPAPER_STYLES.get(style, WALLPAPER_STYLES["fill"])
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop",
                           0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "WallpaperStyle", 0, winreg.REG_SZ, ws)
            winreg.SetValueEx(key, "TileWallpaper", 0, winreg.REG_SZ, tile)
    except Exception:
        # 写注册表失败不致命，SystemParametersInfo 仍会用当前样式刷新
        pass
    try:
        fn = ctypes.windll.user32.SystemParametersInfoW
        fn.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.LPCWSTR, wintypes.UINT]
        fn.restype = wintypes.BOOL
        ok = bool(fn(SPI_SETDESKWALLPAPER, 0, path,
                     SPIF_UPDATEINIFILE | SPIF_SENDCHANGE))
        return (True, "已设为桌面壁纸") if ok else (False, "系统拒绝设置壁纸")
    except Exception as exc:
        return False, f"设置壁纸失败：{exc}"


def print_image(parent, img: QImage, title: str = "乐图") -> tuple[bool, str]:
    """打开系统打印对话框并打印。取消不算失败。"""
    if img is None or img.isNull():
        return False, "没有可打印的图片"
    try:
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        from PySide6.QtWidgets import QDialog

        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setDocName(title)
        try:
            from PySide6.QtGui import QPageLayout
            printer.setPageOrientation(
                QPageLayout.Orientation.Landscape if img.width() > img.height()
                else QPageLayout.Orientation.Portrait)
        except Exception:
            pass
        dlg = QPrintDialog(printer, parent)
        dlg.setWindowTitle("打印图片")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False, "已取消打印"

        page = printer.pageRect(QPrinter.Unit.DevicePixel)
        w, h = img.width(), img.height()
        s = min(page.width() / w, page.height() / h)
        dw, dh = w * s, h * s
        target = QRectF(page.x() + (page.width() - dw) / 2,
                        page.y() + (page.height() - dh) / 2, dw, dh)
        p = QPainter(printer)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.drawImage(target, img)
        p.end()
        return True, "已送入打印队列"
    except Exception as exc:
        return False, f"打印失败：{exc}"
