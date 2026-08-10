"""One-turn delivery guard for committed CoC mechanical lines."""
from __future__ import annotations

import json
import logging
import threading
from collections import defaultdict
from typing import Any


logger = logging.getLogger(__name__)
_lock = threading.RLock()
_pending: dict[str, list[str]] = defaultdict(list)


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


def _after_tool(*, tool_name: str = "", result: Any = None, session_id: str = "", **_: Any) -> None:
    if tool_name != "coc_context_play" or not session_id:
        return
    payload = _payload(result)
    body = payload.get("result") if payload.get("ok") else None
    if not isinstance(body, dict) or body.get("status") != "resolved":
        return
    packet = body.get("narration_packet")
    lines = packet.get("required_display_lines") if isinstance(packet, dict) else None
    if not isinstance(lines, list):
        return
    with _lock:
        for line in lines:
            text = str(line).strip()
            if text and text not in _pending[session_id]:
                _pending[session_id].append(text)


def _transform(*, response_text: str = "", session_id: str = "", **_: Any) -> str | None:
    if not response_text or not session_id:
        return None
    with _lock:
        required = _pending.pop(session_id, [])
    missing = [line for line in required if line not in response_text]
    if "你" in response_text or "两位" in response_text:
        logger.warning("CoC narration may substitute a pronoun or group label for exact PC names; response was not rewritten")
    if not missing:
        return None
    return "\n".join(missing) + "\n\n" + response_text


def register(ctx) -> None:
    ctx.register_hook("post_tool_call", _after_tool)
    ctx.register_hook("transform_llm_output", _transform)
