"""乐图 LeTu — 更新日志（1MB × 3 轮转，零匿名统计）。

只写阶段 / 版本 / URL / 耗时 / 结果码 / 错误摘要；任何看起来像密钥、
token、密码的字段都会被掩码，绝不把翻译服务密钥写进用户可见日志。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit, urlunsplit

from ..config import UPDATE_LOG, data_dir

_MAX_BYTES = 1024 * 1024
_KEEP = 3
_SECRET_HINTS = ("secret", "key", "token", "password", "passwd", "credential")
_SECRET_VALUE_RE = re.compile(
    r"(?i)\b(token|key|secret|sig|signature|password|passwd|credential)=([^&\s#]+)")


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _scrub_url(text: str) -> str:
    """URL 只留 scheme://host/path，查询串里的签名 / token 一律截断。"""
    try:
        parts = urlsplit(text)
        if parts.scheme and parts.netloc:
            return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except ValueError:
        pass
    return text


def _scrub(kv: Mapping[str, object] | None) -> dict:
    out: dict = {}
    for key, value in (kv or {}).items():
        if any(h in str(key).lower() for h in _SECRET_HINTS):
            out[key] = "***"
            continue
        text = str(value)
        if str(key).lower() in ("url", "manifest_url", "update_url"):
            text = _scrub_url(text)
        # 不只按 key 名：值里出现 ?token= / &sig= 这类也掩码，防止签名地址明文落盘
        text = _SECRET_VALUE_RE.sub(lambda m: f"{m.group(1)}=***", text)
        out[key] = text[:500] + "…" if len(text) > 500 else text
    return out


def rotate(path: Path = UPDATE_LOG, *, max_bytes: int = _MAX_BYTES,
           keep: int = _KEEP) -> None:
    """超过上限时轮转：update.log.1 最新，最多保留 keep 份。"""
    if not path.exists() or path.stat().st_size < max_bytes:
        return
    try:
        for i in range(keep - 1, 0, -1):
            src = path if i == 1 else path.with_name(f"{path.name}.{i - 1}")
            dst = path.with_name(f"{path.name}.{i}")
            if src.exists():
                os.replace(src, dst)
    except OSError:
        pass                     # 日志轮转失败不能拖垮更新主流程


class UpdateLog:
    """更新流程的唯一日志出口（无 Qt 依赖，辅助进程可直接用）。"""

    def __init__(self, path: Path = UPDATE_LOG):
        self.path = Path(path)

    def log(self, stage: str, msg: str, kv: Mapping[str, object] | None = None) -> None:
        record = {
            "ts": _utc_now(),
            "stage": str(stage),
            "msg": str(msg),
            **_scrub(kv),
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            rotate(self.path)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass                     # 日志失败不能拖垮更新主流程

    def open_dir(self) -> bool:
        """在资源管理器里打开日志所在目录（失败返回 False，不弹错误框）。"""
        try:
            target = self.path.parent if self.path.parent.exists() else data_dir()
            if os.name == "nt":
                subprocess.Popen(["explorer", str(target)])
            return True
        except OSError:
            return False


_DEFAULT = UpdateLog()


def log(stage: str, msg: str, kv: Mapping[str, object] | None = None) -> None:
    """模块级便捷入口，供业务模块写日志。"""
    _DEFAULT.log(stage, msg, kv)


def open_dir() -> bool:
    return _DEFAULT.open_dir()


__all__ = ["UpdateLog", "log", "open_dir", "rotate"]
