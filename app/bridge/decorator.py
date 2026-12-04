"""`@bridge_method`：桥方法的统一出入口（arch §3.0 / §7.2）。

职责：
  * 参数一律 `str`（内容 JSON），_return_ 一律 `str`（统一信封）
  * 任何异常都转成 `{ok:false, error:{code,message,detail}}`，桥绝不向上抛
  * 计时 + payload 字节数写日志：`[bridge] viewer.openPaths bytes=132 ms=18 ok=True`
"""

from __future__ import annotations

import functools
import json
import time
from typing import Any, Callable

from PySide6.QtCore import Slot

from app import logging_setup
from app.models import BridgeError

log = logging_setup.get_logger("bridge")

_OK_TEMPLATE = {"ok": True, "data": {}, "error": None}


def bridge_error(code: str, message: str, detail: str | None = None) -> BridgeError:
    """便捷构造 BridgeError。"""
    return BridgeError(code, message, detail)


def _parse_payload(raw: str | None) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        # Python 内部直接调用（非 JS 入口）时允许传 dict
        return dict(raw)
    text = str(raw).strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise BridgeError("EPARAM", "参数不是合法 JSON", str(exc)) from exc
    if parsed is None:
        return {}
    if isinstance(parsed, dict):
        return parsed
    return {"value": parsed}


def bridge_method(name: str | None = None) -> Callable[[Callable[..., Any]], Any]:
    """把业务方法包装成 `Slot(str, result=str)` 的桥方法。"""

    def decorator(fn: Callable[..., Any]) -> Any:
        method_name = name or fn.__name__

        @functools.wraps(fn)
        def wrapper(self, raw_payload: str = "") -> str:
            started = time.perf_counter()
            size = len(raw_payload) if isinstance(raw_payload, str) else 0
            ok = True
            try:
                payload = _parse_payload(raw_payload)
                data = fn(self, payload)
                envelope = {
                    "ok": True,
                    "data": {} if data is None else data,
                    "error": None,
                }
            except BridgeError as err:
                ok = False
                log.warning("%s -> %s: %s", method_name, err.code, err.message)
                if err.detail:
                    log.debug("%s detail: %s", method_name, err.detail)
                envelope = {"ok": False, "data": None, "error": err.to_wire()}
            except Exception as exc:  # noqa: BLE001 - 桥层兜底，绝不抛出
                ok = False
                log.exception("%s crashed", method_name)
                envelope = {
                    "ok": False,
                    "data": None,
                    "error": {
                        "code": "EINTERNAL",
                        "message": "内部错误",
                        "detail": f"{type(exc).__name__}: {exc}",
                    },
                }
            elapsed = (time.perf_counter() - started) * 1000.0
            owner = type(self).__name__
            log.info(
                "[bridge] %s.%s bytes=%d ms=%.1f ok=%s",
                owner,
                method_name,
                size,
                elapsed,
                ok,
            )
            try:
                return json.dumps(envelope, ensure_ascii=False)
            except (TypeError, ValueError):
                return json.dumps(
                    {
                        "ok": False,
                        "data": None,
                        "error": {
                            "code": "EINTERNAL",
                            "message": "返回值无法序列化",
                            "detail": None,
                        },
                    },
                    ensure_ascii=False,
                )

        slot_fn = Slot(str, result=str)(wrapper)
        try:
            slot_fn.bridge_name = method_name  # type: ignore[attr-defined]
        except (AttributeError, TypeError):
            pass
        return slot_fn

    return decorator
