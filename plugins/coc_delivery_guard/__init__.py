"""Atomically deliver the narration committed by the CoC context engine."""
from __future__ import annotations

import json
import logging
import threading
from typing import Any


logger = logging.getLogger(__name__)
_lock = threading.RLock()
_pending: dict[str, dict[str, str]] = {}
_BLOCK_MESSAGE = "当前玩家回合已经结算，只能交付 committed narration。"


def _payload(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _after_tool(*, tool_name: str = "", result: Any = None, session_id: str = "", turn_id: str = "", **_: Any) -> None:
    if tool_name != "coc_context_play" or not session_id:
        return
    payload = _payload(result)
    body = payload.get("result") if payload.get("ok") else None
    if not isinstance(body, dict) or body.get("status") != "resolved":
        return
    delivery_text = str(body.get("delivery_text", "")).strip()
    if not delivery_text:
        return
    with _lock:
        _pending[session_id] = {"turn_id": str(turn_id or ""), "delivery_text": delivery_text}


def _before_tool(*, tool_name: str = "", session_id: str = "", **_: Any) -> dict[str, str] | None:
    if not tool_name.startswith("coc_context_") or not session_id:
        return None
    with _lock:
        pending = session_id in _pending
    if pending:
        return {"action": "block", "message": _BLOCK_MESSAGE}
    return None


def _transform(*, response_text: str = "", session_id: str = "", **_: Any) -> str | None:
    if not session_id:
        return None
    with _lock:
        pending = _pending.pop(session_id, None)
    if not pending:
        return None
    delivery_text = pending["delivery_text"]
    if "你" in delivery_text or "两位" in delivery_text:
        logger.warning("Committed CoC narration contains an existing second-person PC-reference diagnostic")
    return delivery_text


def register(ctx) -> None:
    ctx.register_hook("pre_tool_call", _before_tool)
    ctx.register_hook("post_tool_call", _after_tool)
    ctx.register_hook("transform_llm_output", _transform)
