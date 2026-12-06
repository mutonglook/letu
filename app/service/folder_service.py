"""目录扫描与排序（arch §2.4）。

扩展名白名单 + 自然排序（`2.jpg` 排在 `10.jpg` 前）。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from app import logging_setup
from app.models import BridgeError, FolderInfo, ImageItem
from app.service import ext_policy

log = logging_setup.get_logger("folder")

_NATURAL_RE = re.compile(r"(\d+)")


# Python 3.11+ 默认限制十进制整数不超过 4300 位；超长数字文件名会让 int() 抛
# ValueError，进而使整目录扫描失败。这里为自然排序保留一个足够大的安全上限，
# 超限段用「长度 + 原文」比较，仍能稳定排序且不崩（v3.1.1）。
_MAX_SORT_DIGITS = 4000


def natural_key(text: str) -> tuple:
    """把字符串切成「文本/数字」交替的元组，实现自然排序。"""
    parts = _NATURAL_RE.split(str(text).lower())
    key: list[object] = []
    for index, part in enumerate(parts):
        if index % 2 == 1:
            if len(part) > _MAX_SORT_DIGITS:
                # 超长数字串：用 (长度, 原文) 作为代理键，避免 int() 溢出上限。
                key.append((1, len(part), part))
            else:
                key.append((1, int(part), ""))
        else:
            key.append((0, 0, part))
    return tuple(key)


def is_supported(name: str) -> bool:
    """白名单来自设置（ext_policy），不再用写死的 config.SUPPORTED_EXTS。"""
    suffix = Path(name).suffix.lstrip(".").lower()
    return suffix in ext_policy.active_set()


def _make_item(path: Path) -> ImageItem:
    suffix = path.suffix.lstrip(".").lower()
    item = ImageItem.from_path(str(path), ext=suffix, is_raw=ext_policy.is_raw_ext(suffix))
    return item


def scan(
    folder: str,
    recursive: bool = False,
    exts: list[str] | None = None,
    sort: str = "name",
) -> list[ImageItem]:
    """扫描目录，返回 ImageItem 列表（不逐张解码）。"""
    root = Path(folder)
    if not root.exists():
        raise BridgeError("ENOENT", "文件夹不存在")
    if not root.is_dir():
        raise BridgeError("EPARAM", "路径不是文件夹")

    # 设置里的开关随时可能被改（HEIC/AVIF 关掉、RAW 恒关），所以每次都现取。
    # 前端传了 exts 过滤器时取交集：过滤器只能变窄，不能把设置关掉的格式放回来。
    active = ext_policy.active_set()
    if exts:
        # exts 来自前端 filter，元素可能是 None/数字/对象：先转字符串再归一化，
        # 避免 None.lower() 抛 AttributeError 冒泡（v3.1.1）。
        requested = {
            str(ext).lower().lstrip(".")
            for ext in exts
            if ext is not None and str(ext).strip()
        }
        allowed = active & requested
    else:
        allowed = set(active)
    if not allowed:
        raise BridgeError("EUNSUPPORTED", "当前设置下没有可用的图片格式")
    items: list[ImageItem] = []

    try:
        if recursive:
            for current, _dirs, files in os.walk(root):
                for name in files:
                    suffix = Path(name).suffix.lstrip(".").lower()
                    if suffix in allowed:
                        items.append(_make_item(Path(current) / name))
        else:
            with os.scandir(root) as entries:
                for entry in entries:
                    try:
                        if not entry.is_file():
                            continue
                    except OSError:
                        continue
                    suffix = Path(entry.name).suffix.lstrip(".").lower()
                    if suffix in allowed:
                        items.append(_make_item(Path(entry.path)))
    except PermissionError as exc:
        raise BridgeError("EPERM", "没有权限读取该文件夹", str(exc)) from exc
    except OSError as exc:
        raise BridgeError("EIO", "读取文件夹失败", str(exc)) from exc

    log.info("scan folder=%s files=%d recursive=%s sort=%s", root.name, len(items), recursive, sort)
    return sort_items(items, sort)


def sort_items(items: list[ImageItem], sort: str) -> list[ImageItem]:
    mode = str(sort or "name")
    if mode == "mtime":
        return sorted(items, key=lambda i: (i.mtime, natural_key(i.name)))
    if mode == "size":
        return sorted(items, key=lambda i: (i.size_bytes, natural_key(i.name)))
    return sorted(items, key=lambda i: natural_key(i.name))


def _common_parent(paths: list[Path]) -> Path | None:
    if not paths:
        return None
    parents = {p.parent for p in paths}
    if len(parents) == 1:
        return parents.pop()
    return None


def _path_key(path: str) -> str:
    """比较用的键：绝对路径 + 归一化大小写（Windows 不区分）。"""
    return os.path.normcase(os.path.abspath(str(path)))


def expand_paths(
    paths: list[str],
    sort: str = "name",
) -> tuple[list[ImageItem], FolderInfo, int]:
    """把「文件 + 文件夹」混合的路径列表展开成图片列表。

    arch §5.1：**打开单个文件时扫描其同级目录**，这样「上一张/下一张」才有邻居。
    返回 (items, folder, index)；index 是第一个被显式请求的文件在图中的位置。
    """
    if not paths:
        raise BridgeError("EPARAM", "没有可打开的文件")

    items: list[ImageItem] = []
    seen: set[str] = set()
    skipped: list[str] = []

    def add(item: ImageItem) -> None:
        key = _path_key(item.path)
        if key in seen:
            return
        seen.add(key)
        items.append(item)

    dirs: list[Path] = []
    files: list[Path] = []
    for raw in paths:
        target = Path(str(raw))
        if not target.exists():
            log.warning("skip missing path: %s", target.name)
            continue
        if target.is_dir():
            dirs.append(target)
            continue
        if not is_supported(target.name):
            reason = ext_policy.unavailable_reason(target.name)
            log.warning("skip unsupported file: %s (%s)", target.name, reason or "格式不在白名单")
            skipped.append(reason or "格式不在白名单")
            continue
        files.append(target)

    first_key: str | None = None

    for folder in dirs:
        for item in scan(str(folder), False, None, sort):
            add(item)

    if files:
        first_key = _path_key(str(files[0]))
        # 同级目录：整目录载入（能左右翻），显式文件仍然保底加入
        if len({_path_key(str(f.parent)) for f in files}) == 1:
            for item in scan(str(files[0].parent), False, None, sort):
                add(item)
        for target in files:
            add(_make_item(target))

    if not items:
        # 把「因为设置关掉」的原因带出去，用户才知道为什么双击没反应
        detail = next((reason for reason in skipped if reason), "")
        if detail:
            raise BridgeError("EUNSUPPORTED", detail, detail)
        raise BridgeError("EUNSUPPORTED", "这些文件里没有可显示的图片")

    items = sort_items(items, sort)

    index = 0
    if first_key is not None:
        for position, item in enumerate(items):
            if _path_key(item.path) == first_key:
                index = position
                break

    common = _common_parent([Path(item.path) for item in items])
    if common is not None:
        folder = FolderInfo.from_folder(str(common), items, sort, False)
    else:
        folder = FolderInfo(
            path=None,
            name="多个位置",
            total=len(items),
            total_bytes=sum(i.size_bytes for i in items),
            sort=sort,
            recursive=False,
        )
    return items, folder, index
