"""Atomically deliver the narration committed by the CoC context engine."""
from __future__ import annotations

import json
import logging
import threading
from typing import Any


logger = logging.getLogger(__name__)
_lock = threading.RLock()
_pending: dict[str, dict[str, str]] = {}
_turn_flow: dict[tuple[str, str], dict[str, Any]] = {}
_BLOCK_MESSAGE = "当前玩家回合已经结算，只能交付 committed narration。"
_TURN_BLOCK_MESSAGE = "当前玩家回合的目录/准备步骤已经完成，或唯一修复机会已用尽；请交付当前结果并等待新玩家消息。"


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
    if not tool_name.startswith("coc_context_") or not session_id:
        return
    payload = _payload(result)
    body = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    if tool_name == "coc_context_catalog" and str(body.get("delivery_text", "")).strip():
        with _lock:
            _pending[session_id] = {
                "turn_id": str(turn_id or ""),
                "delivery_text": str(body["delivery_text"]).strip(),
            }
    if not payload.get("ok") and payload.get("next_step") == "wait_for_player":
        public_error = str(payload.get("error") or "CoC 工具未能安全完成；未修改世界状态。").strip()
        diagnostic_id = str(payload.get("diagnostic_id") or "unavailable").strip()
        with _lock:
            _pending[session_id] = {
                "turn_id": str(turn_id or ""),
                "delivery_text": f"{public_error}\n诊断 ID：{diagnostic_id}",
            }
    if turn_id:
        key = (session_id, str(turn_id))
        with _lock:
            flow = _turn_flow.setdefault(key, {"failures": 0, "repair_tool": "", "terminal": False})
            if not payload.get("ok"):
                flow["failures"] = int(flow.get("failures", 0)) + 1
                flow["repair_tool"] = tool_name
                if payload.get("next_step") == "wait_for_player" or flow["failures"] >= 2:
                    flow["terminal"] = True
            else:
                # A successful correction completes the failed operation.  A later
                # submit -> resolve phase gets its own single structural repair;
                # otherwise one repaired submit would consume the resolve repair and
                # leave Hermes in a permanent pre-tool block loop.
                flow["failures"] = 0
                flow["repair_tool"] = ""
                status = body.get("status")
                if tool_name in {"coc_context_catalog", "coc_context_setup", "coc_context_session"} or status in {"collecting_actions", "awaiting_check_decision", "resolved"}:
                    flow["terminal"] = True
    if tool_name not in {"coc_context_turn", "coc_context_resolve"}:
        return
    body = payload.get("result") if payload.get("ok") else None
    if not isinstance(body, dict) or body.get("status") not in {"awaiting_check_decision", "resolved"}:
        return
    delivery_text = str(body.get("delivery_text", "")).strip()
    if not delivery_text:
        return
    with _lock:
        _pending[session_id] = {"turn_id": str(turn_id or ""), "delivery_text": delivery_text}


def _before_tool(*, tool_name: str = "", session_id: str = "", turn_id: str = "", **_: Any) -> dict[str, str] | None:
    if not tool_name.startswith("coc_context_") or not session_id:
        return None
    with _lock:
        pending = session_id in _pending
    if pending:
        return {"action": "block", "message": _BLOCK_MESSAGE}
    if turn_id:
        with _lock:
            flow = _turn_flow.get((session_id, str(turn_id)))
            if flow and (flow.get("terminal") or (flow.get("failures") == 1 and flow.get("repair_tool") != tool_name)):
                _pending.setdefault(
                    session_id,
                    {"turn_id": str(turn_id), "delivery_text": _TURN_BLOCK_MESSAGE},
                )
                return {"action": "block", "message": _TURN_BLOCK_MESSAGE}
    return None


def _transform(*, response_text: str = "", session_id: str = "", **_: Any) -> str | None:
    if not session_id:
        return None
    with _lock:
        pending = _pending.pop(session_id, None)
        for key in [key for key in _turn_flow if key[0] == session_id]:
            _turn_flow.pop(key, None)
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
