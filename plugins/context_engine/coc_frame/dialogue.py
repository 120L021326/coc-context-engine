"""Dialogue-only compaction for volatile context frames."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


_SPACE = re.compile(r"\s+")


def content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                if isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif item.get("type") not in {"image", "image_url"}:
                    parts.append(json.dumps(item, ensure_ascii=False, sort_keys=True))
            elif item is not None:
                parts.append(str(item))
        return "\n".join(parts)
    if content is None:
        return ""
    return str(content)


def normalized_excerpt(text: str, limit: int) -> str:
    compact = _SPACE.sub(" ", text).strip()
    if len(compact) <= limit:
        return compact
    return compact[: max(0, limit - 1)].rstrip() + "…"


@dataclass(frozen=True)
class DialogueWindow:
    summary: str
    recent: str
    total_turns: int
    uncommitted_turns: tuple[int, ...]


class UncommittedDialogueOverflow(ValueError):
    pass


def _dialogue_rows(messages: list[dict[str, Any]] | None) -> list[tuple[int, str, str]]:
    rows: list[tuple[int, str, str]] = []
    turn = 0
    for message in messages or []:
        role = message.get("role")
        if role not in {"user", "assistant"}:
            continue
        text = content_text(message.get("content")).strip()
        if not text or text.startswith("<coc-context-frame"):
            continue
        if role == "user":
            turn += 1
        if turn == 0:
            continue
        label = "玩家" if role == "user" else "守秘人"
        rows.append((turn, label, text))
    return rows


def dialogue_turn_count(
    messages: list[dict[str, Any]] | None, *, incoming_text: str = ""
) -> int:
    rows = _dialogue_rows(messages)
    if incoming_text and rows and rows[-1][1] == "玩家" and rows[-1][2] == incoming_text:
        rows.pop()
    return max((row[0] for row in rows), default=0)


def latest_assistant_turn(
    messages: list[dict[str, Any]] | None,
) -> tuple[int, str]:
    """Return the newest completed assistant turn from a durable transcript."""

    for turn, label, text in reversed(_dialogue_rows(messages)):
        if label == "守秘人" and text:
            return turn, text
    return 0, ""


def build_dialogue_window(
    messages: list[dict[str, Any]] | None,
    *,
    incoming_text: str = "",
    dialogue_floor_turn: int = 0,
    last_committed_turn: int = 0,
    recent_messages: int = 12,
    summary_chars: int = 3_000,
    recent_chars: int = 8_000,
) -> DialogueWindow:
    """Keep recent dialogue verbatim-ish and compact only older dialogue.

    The complete transcript remains in Hermes' session database. This function
    affects only the request-local volatile frame.
    """

    rows = _dialogue_rows(messages)
    if incoming_text and rows and rows[-1][1] == "玩家" and rows[-1][2] == incoming_text:
        rows.pop()
    total_turns = max((row[0] for row in rows), default=0)
    rows = [row for row in rows if row[0] > max(0, dialogue_floor_turn)]
    committed = [row for row in rows if row[0] <= last_committed_turn]
    uncommitted = [row for row in rows if row[0] > last_committed_turn]

    recent_count = max(0, recent_messages)
    recent_committed = committed[-recent_count:] if recent_count else []
    recent_rows = recent_committed + uncommitted
    older = committed[: len(committed) - len(recent_committed)]

    summary_lines: list[str] = []
    used = 0
    for turn, label, text in reversed(older):
        line = f"- T{turn} {label}: {normalized_excerpt(text, 240)}"
        if used + len(line) + 1 > summary_chars:
            break
        summary_lines.append(line)
        used += len(line) + 1
    summary_lines.reverse()

    uncommitted_lines = [
        f"T{turn} {label}: {text.strip()}" for turn, label, text in uncommitted
    ]
    uncommitted_size = sum(len(line) + 2 for line in uncommitted_lines)
    if uncommitted_size > recent_chars:
        turns = sorted({turn for turn, _, _ in uncommitted})
        raise UncommittedDialogueOverflow(
            "未提交对话无法在不丢失事实的情况下装入动态帧："
            f"turns={turns}，需要 {uncommitted_size} 字符，可用 {recent_chars}。"
            "先用 coc_context_play 提交本轮事实，或保存当前节点后再允许压缩这些轮次。"
        )

    committed_lines: list[str] = []
    remaining = recent_chars - uncommitted_size
    used = 0
    for turn, label, text in reversed(recent_committed):
        line = f"T{turn} {label}: {text.strip()}"
        if used + len(line) + 2 > remaining:
            break
        committed_lines.append(line)
        used += len(line) + 2
    committed_lines.reverse()
    recent_lines = committed_lines + uncommitted_lines
    return DialogueWindow(
        "\n".join(summary_lines),
        "\n\n".join(recent_lines),
        total_turns,
        tuple(sorted({turn for turn, _, _ in uncommitted})),
    )


def current_turn_tool_trace(
    request_messages: list[dict[str, Any]] | None,
    incoming_text: str,
    *,
    max_chars: int = 8_000,
) -> str:
    """Render tool-loop events after the current incoming user message."""

    messages = request_messages or []
    boundary = -1
    for index, message in enumerate(messages):
        if message.get("role") == "user" and content_text(message.get("content")) == incoming_text:
            boundary = index
    tail = messages[boundary + 1 :] if boundary >= 0 else []
    call_names: dict[str, str] = {}
    for message in tail:
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            function = call.get("function") or {}
            ident = str(call.get("call_id") or call.get("id") or "")
            name = str(function.get("name") or "") if isinstance(function, dict) else ""
            if ident and name:
                call_names[ident] = name
    lines: list[str] = []
    for message in tail:
        role = message.get("role")
        if role == "tool":
            ident = str(message.get("tool_call_id") or "")
            name = message.get("name") or message.get("tool_name") or call_names.get(ident) or ident or "tool"
            lines.append(f"TOOL {name}:\n{content_text(message.get('content'))}")
        elif role == "assistant" and message.get("tool_calls"):
            lines.append(
                "ASSISTANT TOOL CALLS:\n"
                + json.dumps(message["tool_calls"], ensure_ascii=False, sort_keys=True)
            )
        elif role == "assistant" and content_text(message.get("content")).strip():
            lines.append(f"ASSISTANT PARTIAL:\n{content_text(message.get('content'))}")
    trace = "\n\n".join(lines)
    return normalized_excerpt(trace, max_chars) if trace else ""


def current_turn_contract(request_messages: list[dict[str, Any]] | None, incoming_text: str, *, lifecycle: str = "active", missing: list[str] | None = None) -> dict[str, Any]:
    """Return the only legal next step for the current v5 lifecycle/tool trace."""
    messages = request_messages or []
    boundary = -1
    for index, message in enumerate(messages):
        if message.get("role") == "user" and content_text(message.get("content")) == incoming_text:
            boundary = index
    tail = messages[boundary + 1 :] if boundary >= 0 else []
    call_names: dict[str, str] = {}
    for message in tail:
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            function = call.get("function") or {}
            ident = str(call.get("call_id") or call.get("id") or "")
            name = str(function.get("name") or "") if isinstance(function, dict) else ""
            if ident and name:
                call_names[ident] = name
    tool_result: dict[str, Any] | None = None
    tool_name = ""
    for message in reversed(tail):
        if message.get("role") != "tool":
            continue
        try:
            value = json.loads(content_text(message.get("content")))
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            tool_result = value
            ident = str(message.get("tool_call_id") or "")
            tool_name = str(message.get("name") or message.get("tool_name") or call_names.get(ident) or "")
            break
    if not tool_result:
        if lifecycle == "idle":
            return {"mode": "bootstrap", "lifecycle_state": "idle", "allowed_tools": ["coc_context_catalog", "coc_context_setup", "coc_context_session"], "instruction": "Unknown choices: catalog once. Known new-game choices: one setup operation. Named save: session resume."}
        if lifecycle == "preparing":
            return {"mode": "complete_setup", "lifecycle_state": "preparing", "allowed_tools": ["coc_context_setup"], "missing": missing or [], "instruction": "Use exactly one setup operation: select, begin_character, update_character, finalize_character, or start."}
        return {
            "mode": "submit_semantics", "lifecycle_state": "active",
            "allowed_tools": ["coc_context_play", "coc_context_session"],
            "minimal_call": {"tool": "coc_context_play", "arguments": {"operation": "submit", "actions": ["<player-declared actions>"]}},
            "optional_nonempty_fields": ["checks", "events", "rules_needed"],
            "decision_card": ["Copy every player-declared action once, preserving deterministic and uncertain parts", "Do not roll deterministic acquisition, unopposed actions, obvious sensory facts, or basic layout", "For each remaining uncertainty use only an ability that directly answers it; never substitute a higher unrelated skill", "Add real scoped events or missing rules only when necessary; omit every other optional field and submit once"],
            "instruction": "Map the player message silently once, then make one submit immediately with no prose preface. Never add a check merely for tension. A check answers one uncertainty in one directly applicable ability domain; if no applicable ability exists, give only the deterministic limited information instead of shopping for a higher skill. Freeze difficulty, adjudication_basis and complete stakes now, including any irreversible success consequence. Never use events to group independent actions. Omit every empty optional field; never send checks/events/rules_needed as []. Never send state fields, participants, gate scope, answers, or resolution.",
        }
    if not tool_result.get("ok"):
        if tool_result.get("next_step") == "wait_for_player":
            return {"mode": "wait_for_player", "allowed_tools": [], "tool_calls_allowed": False, "next_step": "wait_for_player", "instruction": "This player message already owns one structured submission. Do not repair, retry, or call another CoC tool. Wait for a new player message."}
        contract = {"mode": "repair_tool_call", "allowed_tools": [tool_name] if tool_name else [], "error": tool_result.get("error", "unknown tool error")}
        if tool_result.get("repair"):
            contract["repair"] = tool_result["repair"]
            contract["instruction"] = "Make exactly one corrected call by copying repair. Do not add fields, inspect files, reread skills, or reconstruct schema."
        else:
            contract["instruction"] = "Correct only the named structural error once. Do not invent an event or other optional field, inspect files, reread skills, or reconstruct schema."
        return contract
    result = tool_result.get("result") or {}
    if tool_name == "coc_context_catalog":
        return {"mode": "show_catalog", "allowed_tools": [], "tool_calls_allowed": False, "instruction": "Present this catalog once and ask for the missing choice. Use exact character names; do not scan files.", "catalog": result}
    if tool_name == "coc_context_setup":
        if result.get("next_step") == "narrate_opening":
            return {"mode": "narrate_opening", "allowed_tools": [], "tool_calls_allowed": False, "instruction": "Narrate only the narration-safe player-readable entry section, name every PC explicitly, then ask each named PC what they do. Never use 你、你们、两位 for PCs. Do not call setup or play."}
        return {"mode": result.get("next_step", "complete_setup"), "allowed_tools": ["coc_context_setup"], "instruction": "Continue with exactly one setup operation or ask only for missing player input.", "missing": result.get("missing", [])}
    if tool_name == "coc_context_session":
        if result.get("next_step") == "narrate_resume":
            return {"mode": "narrate_resume", "allowed_tools": [], "tool_calls_allowed": False, "instruction": "Briefly restore only the narration-safe situation using every exact PC name, then ask the named PCs for actions. Never use 你、你们、两位 for PCs. Do not call setup."}
        return {"mode": result.get("next_step", "session_complete"), "allowed_tools": [], "tool_calls_allowed": False, "instruction": "Report the session operation without advancing the story.", "session_result": result}
    status = result.get("status")
    if status == "waiting_for":
        return {"mode": "collect_actions", "allowed_tools": [], "tool_calls_allowed": False, "required_operation": "continue", "gate_id": result.get("gate_id"), "instruction": "Ask only waiting_for characters, then stop. A later real player message may copy next_call and fill only its actions array.", "waiting_for": result.get("waiting_for", []), "next_call": result.get("next_call", {})}
    if status == "ready_to_resolve":
        return {"mode": "fill_resolution_form", "allowed_tools": ["coc_context_play"], "required_operation": "resolve", "gate_id": result.get("gate_id"), "instruction": "Copy next_call.arguments and resolve once with no prose preface. Every locked_check_results text remains verbatim inside the corresponding complete action_outcome; add deterministic parts of the same declared action instead of letting the check replace them. Fill required effect slots and add an optional effect only for a durable change directly caused by the action. Use exact fact disclosure for split-scene knowledge. Do not enumerate effect kinds. Narration may add only transient sensory color; it cannot add irreversible damage or any future state absent from outcomes and effects. Preserve exact spatial anchors and stable IDs. Do not recalculate or reconsider submit.", "next_call": result.get("next_call", {}), "destinations": result.get("destinations", []), "rules_loaded": result.get("rules_loaded", []), "checks": result.get("checks", {})}
    if status == "resolved":
        return {"mode": "narrate_committed", "allowed_tools": [], "tool_calls_allowed": False, "instruction": "Copy delivery_text verbatim as the entire response. Do not call any tool, add a preface, summarize, or create more story text. The delivery guard independently enforces the same committed text when installed.", "delivery_text": result.get("delivery_text", "")}
    return {"mode": "stop", "allowed_tools": [], "tool_calls_allowed": False, "instruction": "Do not infer a new call from older traces."}
