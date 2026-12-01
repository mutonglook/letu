"""乐图 LeTu — 云端更新器（纯逻辑层，除 controller.py 外禁止 import Qt）。

异常层级：
    UpdateError
      ├── NetworkError      DNS / 超时 / HTTP 错误
      ├── ManifestError     manifest 解析或字段校验失败
      ├── VerifyError       SHA-256 校验基础设施错误
      ├── BackupError       备份 / 回退失败
      └── CancelledError    用户取消下载
"""
from __future__ import annotations


class UpdateError(Exception):
    """更新流程的基类异常。面向用户的文案由上层转换，这里只保留技术原因。"""


class NetworkError(UpdateError):
    """网络请求失败（DNS / 超时 / HTTP 4xx-5xx / 证书错误）。"""


class ManifestError(UpdateError):
    """更新描述文件非法或不完整。"""


class VerifyError(UpdateError):
    """完整性校验无法完成（与"校验不匹配"不同，后者返回 False）。"""


class BackupError(UpdateError):
    """备份、原子替换或回退失败。"""


class CancelledError(UpdateError):
    """用户取消了下载。"""


__all__ = [
    "UpdateError", "NetworkError", "ManifestError", "VerifyError",
    "BackupError", "CancelledError",
]
