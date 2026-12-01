"""乐图 LeTu — 语义化版本比较（无第三方依赖）。

规则：
    - 主/次/补丁号按数字比较，前导 v 忽略，补丁号可省略（2.6 == 2.6.0）。
    - pre-release 低于同名正式版；rc1 < rc2 < 正式版。
    - 禁止降级：is_newer_than() 只在新版本严格更高时返回 True。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import total_ordering

from . import ManifestError

_VERSION_RE = re.compile(
    r"^v?(\d+)\.(\d+)(?:\.(\d+))?(?:-([0-9A-Za-z][0-9A-Za-z.\-]*))?$"
)


@total_ordering
@dataclass(frozen=True)
class Version:
    """一个可比较的版本号。"""

    major: int
    minor: int
    patch: int = 0
    pre: str = ""

    @classmethod
    def parse(cls, text: str) -> "Version":
        """解析版本字符串；非法输入抛 ManifestError，绝不返回半解析对象。"""
        if not isinstance(text, str):
            raise ManifestError(f"版本号必须是字符串：{text!r}")
        m = _VERSION_RE.match(text.strip())
        if m is None:
            raise ManifestError(f"版本号格式非法：{text!r}")
        major, minor, patch, pre = m.groups()
        return cls(int(major), int(minor), int(patch or 0), (pre or "").strip(".-"))

    def _key(self) -> tuple:
        return (self.major, self.minor, self.patch, self.pre)

    def __eq__(self, other: object) -> bool:
        try:
            return self._key() == _coerce(other)._key()
        except Exception:
            return NotImplemented

    def __lt__(self, other: object) -> bool:
        a = self._key()
        b = _coerce(other)._key()
        if a[:3] != b[:3]:
            return a[:3] < b[:3]
        # 没有 pre = 正式版，排序时高于任何 pre-release
        if not a[3] and not b[3]:
            return False
        if not a[3]:
            return False
        if not b[3]:
            return True
        return _pre_key(a[3]) < _pre_key(b[3])

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        return f"{base}-{self.pre}" if self.pre else base

    def is_newer_than(self, other: "Version | str") -> bool:
        """严格高于 other 才返回 True（杜绝降级）。"""
        return self > _coerce(other)


def _coerce(value: "Version | str") -> Version:
    return value if isinstance(value, Version) else Version.parse(value)


def _pre_key(pre: str) -> tuple:
    """rc1 / beta.2 这类标识按数字段 + 文本段混合比较。

    rc10 必须大于 rc2：把每段再拆成"字母串/数字串"交替片段，数字片段按 int
    比较。此前把 rc10 整段当字符串，"rc10" < "rc2" 字典序成立但语义错误，
    会导致 2.6.0-rc10 被误判为比 rc2 更旧、收不到更新提示。
    """
    parts: list[tuple[int, object]] = []
    for chunk in re.split(r"[.\-]", pre):
        if not chunk:
            continue
        # 把 "rc10" 拆成 ["rc", "10"]，"beta2" 拆成 ["beta", "2"]
        for piece in re.findall(r"\d+|[^\d]+", chunk):
            if piece.isdigit():
                parts.append((0, int(piece)))
            else:
                parts.append((1, piece.lower()))
    return tuple(parts)


def compare(a: "Version | str", b: "Version | str") -> int:
    """返回 -1 / 0 / 1，分别表示 a < b / a == b / a > b。"""
    va, vb = _coerce(a), _coerce(b)
    if va < vb:
        return -1
    if va > vb:
        return 1
    return 0


__all__ = ["Version", "compare"]
