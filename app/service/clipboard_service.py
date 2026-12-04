"""图片 / 文本进剪贴板（arch §2.4）。

图片走 Qt 原生 `QClipboard.setImage`（Windows 上会转成 DIB + PNG 两种格式，
画图、微信、飞书都认）。不用 ctypes 手搓 CF_DIB —— Qt 已经处理了。

只做「搬运」，不做像素处理：传进来的 `Image` 必须是**物理像素**的成品。
"""

from __future__ import annotations

from PIL import Image
from PySide6.QtGui import QClipboard, QGuiApplication, QImage, QPixmap

from app import logging_setup

log = logging_setup.get_logger("service.clipboard")


def pil_to_qimage(image: Image.Image) -> QImage:
    """PIL → QImage（RGBA8888，按行对齐；返回深拷贝，避免缓冲被回收）。"""
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    buffer = QImage(
        data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888
    )
    # QImage 构造是零拷贝，data 离开作用域就悬空 —— 必须 copy()
    return buffer.copy()


def copy_image(image: Image.Image) -> dict[str, object]:
    """把 PIL 图片写进系统剪贴板，返回像素尺寸供前端校验。"""
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:  # 极端情况：无 GUI 会话
        return {"ok": False, "width": 0, "height": 0}

    qimage = pil_to_qimage(image)
    if qimage.isNull():
        log.warning("clipboard image is null, PIL size=%s", image.size)
        return {"ok": False, "width": 0, "height": 0}

    # Qt 在 Windows 上会同时写入 CF_DIB / CF_DIBV5 / image/png，
    # 画图、微信、飞书都认；自己再拼 mimeData 反而会把已有格式冲掉（试过，读回 0x0）。
    clipboard.setImage(qimage)

    log.info("clipboard image %dx%d", qimage.width(), qimage.height())
    return {"ok": True, "width": int(qimage.width()), "height": int(qimage.height())}


def clipboard_image_size() -> dict[str, int]:
    """读回剪贴板里的图片尺寸（自检用：证明真的写进去了）。"""
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:
        return {"width": 0, "height": 0}
    image = clipboard.image()
    return {"width": int(image.width()), "height": int(image.height())}


def copy_text(text: str) -> bool:
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:
        return False
    clipboard.setText(str(text or ""))
    return True


def clipboard_text() -> str:
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:
        return ""
    return str(clipboard.text() or "")


def has_image() -> bool:
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:
        return False
    return not clipboard.image().isNull()


def to_pixmap(image: Image.Image) -> QPixmap:
    """给贴图窗口用的 Pixmap。"""
    return QPixmap.fromImage(pil_to_qimage(image))


__all__ = [
    "QClipboard",
    "clipboard_image_size",
    "clipboard_text",
    "copy_image",
    "copy_text",
    "has_image",
    "pil_to_qimage",
    "to_pixmap",
]
