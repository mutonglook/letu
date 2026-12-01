"""乐图 LeTu — 单代备份 / 原子回退（只覆盖 manifest.files[] 列出的程序文件）。

硬链接优先：同卷 os.link 瞬时完成且几乎不占空间；跨卷 OSError 回落 shutil.copy2。
替换必须使用"写临时 → os.replace"，否则硬链接快照会随目标一起被改写。
settings.json / library.db / 截图目录永远不进备份，也永不被替换。
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import BackupError
from .manifest import FileEntry
from .verify import sha256_file
from .version import Version

_PROTECTED = ("settings.json", "library.db", "update.log", "crash.log")


@dataclass
class BackupEntry:
    rel_path: str
    sha256: str
    size: int
    storage: str = "hardlink"
    snapshot_path: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> "BackupEntry":
        return cls(str(raw["rel_path"]), str(raw["sha256"]), int(raw["size"]),
                   str(raw.get("storage", "copy")), str(raw.get("snapshot_path", "")))


@dataclass
class BackupManifest:
    old_version: str
    target_version: str
    created_at: str
    entries: list[BackupEntry] = field(default_factory=list)
    schema: int = 1

    def to_dict(self) -> dict:
        data = asdict(self)
        return data

    @classmethod
    def from_dict(cls, raw: dict) -> "BackupManifest":
        return cls(str(raw["old_version"]), str(raw.get("target_version", "")),
                   str(raw.get("created_at", "")),
                   [BackupEntry.from_dict(e) for e in raw.get("entries", [])],
                   int(raw.get("schema", 1)))

    def write(self, path: Path) -> None:
        """原子写清单，避免辅助进程中断留下半份 JSON。"""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".backup_manifest_", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.to_dict(), fh, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    @classmethod
    def read(cls, path: Path) -> "BackupManifest":
        try:
            return cls.from_dict(json.loads(Path(path).read_text("utf-8")))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise BackupError(f"备份清单读取失败：{exc}") from exc


def _files(value) -> list[FileEntry]:
    out: list[FileEntry] = []
    for item in value or []:
        if isinstance(item, FileEntry):
            out.append(item)
        else:
            out.append(FileEntry(str(item["path"]), str(item["sha256"]),
                                 int(item["size"])))
    return out


def _assert_safe_rel(rel: str) -> str:
    norm = rel.replace("\\", "/")
    if (not norm or norm.startswith("/") or ".." in norm.split("/")
            or norm.startswith(("settings.json", "library.db"))):
        raise BackupError(f"拒绝备份用户数据或越界路径：{rel!r}")
    return norm


class BackupManager:
    """按单代目录 backup/<被替换的版本号>/ 管理快照。"""

    def __init__(self, backup_root: Path | None = None):
        from ..config import BACKUP_ROOT
        self.root = Path(backup_root or BACKUP_ROOT)

    def snapshot_dir(self, old_version: str) -> Path:
        return self.root / old_version

    def create(self, install_dir: Path, files: list, old_v: str, new_v: str) -> BackupManifest:
        """建一次快照；任一条失败只清理临时目录，保留上一代可用快照。

        先在同级临时目录写完整快照，全部文件校验通过后再原子换名成正式目录，
        避免"这次备份失败 → 上一代可回退的备份已被删掉"。
        """
        install = Path(install_dir)
        snap = self.snapshot_dir(old_v)
        tmp = self.root / f".tmp_{old_v}_{os.getpid()}"
        old = self.root / f".old_{old_v}_{os.getpid()}"
        manifest = BackupManifest(old_v, new_v,
                                  datetime.now(timezone.utc).replace(microsecond=0)
                                  .isoformat().replace("+00:00", "Z"))
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True, exist_ok=True)
            for fe in _files(files):
                rel = _assert_safe_rel(fe.path)
                if Path(rel).name in _PROTECTED:
                    raise BackupError(f"拒绝备份受保护的用户数据：{rel}")
                src = install / rel
                dst = tmp / rel
                if not src.is_file():
                    raise BackupError(f"待备份文件不存在：{src}")
                dst.parent.mkdir(parents=True, exist_ok=True)
                storage = "hardlink"
                try:
                    os.link(src, dst)
                except OSError:
                    storage = "copy"
                    shutil.copy2(src, dst)
                # files[] 里的 sha256 是**新版本**包内文件哈希，旧文件通常不同；
                # 备份清单记录的是快照实际内容哈希，回退时按它校验才正确。
                actual = sha256_file(dst)
                manifest.entries.append(BackupEntry(rel, actual, dst.stat().st_size,
                                                    storage, rel))
            manifest.write(tmp / "backup_manifest.json")
            # 临时快照完整可用后，才替换正式目录；中途失败可把旧目录换回来。
            if snap.exists():
                if old.exists():
                    shutil.rmtree(old, ignore_errors=True)
                os.replace(snap, old)
            try:
                os.replace(tmp, snap)
            except OSError:
                if old.exists() and not snap.exists():
                    os.replace(old, snap)
                raise
            shutil.rmtree(old, ignore_errors=True)
            return manifest
        except BackupError:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        except OSError as exc:
            shutil.rmtree(tmp, ignore_errors=True)
            if old.exists() and not snap.exists():
                os.replace(old, snap)
            raise BackupError(f"创建备份失败：{exc}") from exc

    def rollback(self, install_dir: Path, manifest: BackupManifest) -> list[str]:
        """按 sha256 校验快照后逐文件原子回写；返回成功还原的相对路径。"""
        install = Path(install_dir)
        snap = self.snapshot_dir(manifest.old_version)
        restored: list[str] = []
        try:
            for entry in manifest.entries:
                rel = _assert_safe_rel(entry.rel_path)
                src = snap / rel
                dst = install / rel
                if not src.is_file():
                    raise BackupError(f"快照缺失，拒绝回退：{src}")
                if sha256_file(src).lower() != entry.sha256.lower():
                    raise BackupError(f"快照校验失败，拒绝回退：{rel}")
                dst.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix=".letu_restore_", dir=str(dst.parent))
                try:
                    with os.fdopen(fd, "wb") as out, src.open("rb") as inp:
                        shutil.copyfileobj(inp, out)
                    if sha256_file(tmp).lower() != entry.sha256.lower():
                        raise BackupError(f"回退临时文件校验失败：{rel}")
                    os.replace(tmp, dst)
                finally:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
                restored.append(rel)
            return restored
        except OSError as exc:
            raise BackupError(f"回退失败：{exc}") from exc

    def prune(self, keep: int = 1, keep_version: str = "") -> None:
        """只保留最近 keep 代备份；keep_version 指定的那一代永不删除。

        删除顺序按版本号从新到旧（版本号不可解析时按 mtime 兜底），
        保证"即将用于回退的那一代"不会被误删。
        """
        keep = max(0, int(keep))
        try:
            dirs = [p for p in self.root.iterdir()
                    if p.is_dir() and not p.name.startswith(".")]
        except OSError:
            return

        def order_key(p: Path):
            try:
                return (1, Version.parse(p.name))
            except Exception:
                try:
                    return (0, Version(0, 0, 0, str(int(p.stat().st_mtime))))
                except OSError:
                    return (0, Version(0, 0, 0))

        dirs.sort(key=order_key, reverse=True)
        keep_names: set[str] = {keep_version} if keep_version else set()
        for p in dirs:
            if p.name in keep_names:
                continue
            if len(keep_names) < keep:
                keep_names.add(p.name)
                continue
            shutil.rmtree(p, ignore_errors=True)


__all__ = ["BackupEntry", "BackupManifest", "BackupManager"]
