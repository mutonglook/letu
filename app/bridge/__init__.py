"""bridge 薄适配层：只做 JSON 解析/序列化、线程切换、信号转发。"""

from __future__ import annotations

from app.bridge.decorator import bridge_error, bridge_method

__all__ = ["bridge_method", "bridge_error"]
