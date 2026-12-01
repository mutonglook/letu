"""乐图 LeTu — manifest 解析与严格校验（无 Qt 依赖）。

解析失败一律抛 ManifestError，绝不返回"半解析"对象：更新包描述不完整时
无法可靠备份，宁可当作离线处理，也不能进入替换阶段。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

from . import ManifestError
from .version import Version

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SCHEMA = 1


@dataclass(frozen=True)
class FileEntry:
    """一个将被替换的程序文件（用户数据永不进这个列表）。"""

    path: str
    sha256: str
    size: int


@dataclass(frozen=True)
class PackageSpec:
    """与当前平台匹配的更新包。"""

    platform: str
    arch: str
    url: str
    sha256: str
    size: int
    files: tuple[FileEntry, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Manifest:
    version: str
    changelog: str = ""
    published_at: str = ""
    library_schema: int = 1
    packages: tuple[PackageSpec, ...] = field(default_factory=tuple)
    schema: int = _SCHEMA

    def validate(self) -> None:
        """再次校验不变量；非法时抛 ManifestError。"""
        if self.schema != _SCHEMA:
            raise ManifestError(f"不支持的 manifest schema：{self.schema}")
        Version.parse(self.version)
        if not self.packages:
            raise ManifestError("manifest 里没有任何可安装包")
        for pkg in self.packages:
            if not pkg.files:
                raise ManifestError(f"包 {pkg.url} 的 files[] 为空，无法安全备份")
            if not _SHA256_RE.match(pkg.sha256):
                raise ManifestError("包的 sha256 不是 64 位十六进制")
            if not isinstance(pkg.size, int) or pkg.size <= 0:
                raise ManifestError("包的 size 必须是正整数")

    def package_for(self, platform: str, arch: str) -> PackageSpec | None:
        """取与当前平台/架构匹配的包；没有则返回 None（视为"无可用更新"）。"""
        for pkg in self.packages:
            if pkg.platform == platform and pkg.arch == arch:
                return pkg
        return None


def _require_dict(value: object, name: str) -> dict:
    if not isinstance(value, dict):
        raise ManifestError(f"{name} 必须是对象")
    return value


def _require_str(obj: dict, key: str, where: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"{where}.{key} 缺失或不是非空字符串")
    return value.strip()


def _require_sha(obj: dict, key: str, where: str) -> str:
    value = _require_str(obj, key, where)
    if not _SHA256_RE.match(value):
        raise ManifestError(f"{where}.{key} 必须是 64 位十六进制 SHA-256")
    return value.lower()


def _require_int(obj: dict, key: str, where: str) -> int:
    value = obj.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ManifestError(f"{where}.{key} 必须是正整数")
    return value


def _safe_rel(path: str) -> str:
    """拒绝绝对路径与 ..，防止恶意 manifest 写入用户目录之外。"""
    if not path or path.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", path):
        raise ManifestError(f"非法文件路径：{path!r}")
    norm = path.replace("\\", "/")
    parts = norm.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ManifestError(f"非法文件路径：{path!r}")
    return "/".join(parts)


def parse(raw: bytes | str | dict, base_url: str = "") -> Manifest:
    """把 manifest 原始内容解析为 Manifest；任何非法字段立即抛错。"""
    if isinstance(raw, (bytes, bytearray)):
        try:
            data = json.loads(bytes(raw).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ManifestError(f"manifest 不是合法 UTF-8 JSON：{exc}") from exc
    elif isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ManifestError(f"manifest 不是合法 JSON：{exc}") from exc
    else:
        data = raw
    root = _require_dict(data, "manifest")
    schema = root.get("schema", _SCHEMA)
    if schema != _SCHEMA:
        raise ManifestError(f"不支持的 manifest schema：{schema}")
    version = _require_str(root, "version", "manifest")
    Version.parse(version)                      # 版本格式错误也算检查失败
    schema_lib = root.get("library_schema", 1)
    if not isinstance(schema_lib, int) or isinstance(schema_lib, bool) or schema_lib < 0:
        raise ManifestError("library_schema 必须是非负整数")
    raw_packages = root.get("packages")
    if not isinstance(raw_packages, list) or not raw_packages:
        raise ManifestError("packages 必须是非空数组")

    packages: list[PackageSpec] = []
    for i, item in enumerate(raw_packages):
        where = f"packages[{i}]"
        pkg = _require_dict(item, where)
        platform = _require_str(pkg, "platform", where)
        arch = _require_str(pkg, "arch", where)
        url = _require_str(pkg, "url", where)
        if base_url:
            # urljoin 以 manifest URL 为基准，相对路径自动落到其所在目录
            url = urljoin(base_url, url)
        if not url.lower().startswith(("http://", "https://")):
            raise ManifestError(f"{where}.url 必须是 http(s) 地址")
        sha = _require_sha(pkg, "sha256", where)
        size = _require_int(pkg, "size", where)
        raw_files = pkg.get("files")
        if not isinstance(raw_files, list) or not raw_files:
            raise ManifestError(f"{where}.files 必须是非空数组")
        files: list[FileEntry] = []
        seen: set[str] = set()
        for j, f in enumerate(raw_files):
            fwhere = f"{where}.files[{j}]"
            fe = _require_dict(f, fwhere)
            path = _safe_rel(_require_str(fe, "path", fwhere))
            if path in seen:
                raise ManifestError(f"{fwhere}.path 重复：{path}")
            seen.add(path)
            files.append(FileEntry(path, _require_sha(fe, "sha256", fwhere),
                                   _require_int(fe, "size", fwhere)))
        packages.append(PackageSpec(platform, arch, url, sha, size, tuple(files)))

    changelog = root.get("changelog", "")
    published = root.get("published_at", "")
    if not isinstance(changelog, str) or not isinstance(published, str):
        raise ManifestError("changelog / published_at 必须是字符串")
    manifest = Manifest(version, changelog, published, schema_lib,
                        tuple(packages), _SCHEMA)
    manifest.validate()
    return manifest


__all__ = ["Manifest", "PackageSpec", "FileEntry", "parse"]
