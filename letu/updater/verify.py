"""乐图 LeTu — SHA-256 完整性校验（分块读，恒定时间比较）。"""
from __future__ import annotations

import hashlib
import hmac
from pathlib import Path

from . import VerifyError
from .manifest import _SHA256_RE

_CHUNK = 1024 * 1024


def sha256_file(path: Path) -> str:
    """分块计算文件 SHA-256，避免把整个更新包读进内存。"""
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as fh:
            while True:
                block = fh.read(_CHUNK)
                if not block:
                    break
                digest.update(block)
    except OSError as exc:
        raise VerifyError(f"无法读取待校验文件：{exc}") from exc
    return digest.hexdigest()


def verify(path: Path, expected: str) -> bool:
    """逐字节比对，不匹配返回 False（不会执行任何更新包）。"""
    if not isinstance(expected, str) or not _SHA256_RE.match(expected):
        raise VerifyError("manifest 里的 sha256 格式非法")
    return hmac.compare_digest(sha256_file(path), expected.lower())


__all__ = ["sha256_file", "verify"]
