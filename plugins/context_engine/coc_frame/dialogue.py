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
    """Return the single allowed next step, rather than asking the model to parse a raw trace."""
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
            return {"mode": "bootstrap", "instruction": "If the player named a module and characters, call coc_context_setup directly; use catalog only when choices are unknown, or session resume for a named save."}
        if lifecycle == "preparing":
            return {"mode": "complete_setup", "instruction": "Use coc_context_setup only. Supply known choices, ask only for missing choices, and set start=true only when the player explicitly begins.", "missing": missing or []}
        return {"mode": "decide_and_commit", "instruction": "Use the loaded guide and state to adjudicate. Ordinary deterministic actions use one coc_context_play with actions+resolution. New destination travel or requested rules use a context-loading first call."}
    if not tool_result.get("ok"):
        return {"mode": "repair_tool_call", "instruction": "Use the public tool schema and the exact error below to make at most one corrected call. Preserve every player intent, never replace an action with pass, do not inspect files, and do not narrate parameter repair. If repair would change intent, ask the player instead of calling again.", "error": tool_result.get("error", "unknown tool error")}
    result = tool_result.get("result") or {}
    if tool_name == "coc_context_catalog":
        return {"mode": "use_catalog_result", "instruction": "The catalog call is complete. Never call catalog again in this user turn. Present the exact available data below and ask the player to choose. Call setup/session only if the player already supplied an unambiguous choice. Do not scan files.", "catalog": result}
    if tool_name == "coc_context_setup":
        if result.get("next_step") == "narrate_opening":
            return {"mode": "narrate_opening", "instruction": "The game is active. Narrate the player-readable opening from the loaded entry guide and ask what the characters do. Do not call setup or play."}
        return {"mode": "complete_setup", "instruction": "Use setup only for the listed missing information; do not call catalog for choices already supplied.", "missing": result.get("missing", [])}
    if tool_name == "coc_context_session":
        if result.get("next_step") == "narrate_resume":
            return {"mode": "narrate_resume", "instruction": "The save is active. Briefly restore the current situation from loaded state and ask for actions. Do not call setup."}
        return {"mode": result.get("next_step", "session_complete"), "instruction": "Report the completed session operation without advancing the story.", "session_result": result}
    status = result.get("status")
    if status == "waiting_for":
        return {"mode": "collect_actions", "instruction": "Ask only the listed characters for an action or explicit pass. Do not narrate resolution or call other tools.", "waiting_for": result.get("waiting_for", [])}
    if status == "needs_resolution":
        reason = result.get("reason", "missing_resolution")
        instruction = "Make exactly one coc_context_play with target_beat_id and the supplied resolution_hint."
        if reason == "context":
            instruction += " The requested destination guides/rules are now loaded: adjudicate from them, then submit moves, position patches, rulings, and outcomes."
        elif reason == "checks":
            instruction += " Use the saved check results; do not reroll."
        else:
            instruction += " Supply the missing structured resolution without rereading files."
        return {"mode": "commit_resolution", "reason": reason, "instruction": instruction, "beat_id": result.get("beat_id"), "destinations": result.get("destinations", []), "rules_loaded": result.get("rules_loaded", []), "checks": result.get("checks", {}), "resolution_hint": result.get("resolution_hint", {})}
    if status == "resolved":
        beat = result.get("recent_beat") or {}
        return {"mode": "narrate_committed", "instruction": "The listed player actions are consumed. Do not call tools. Show a short 【检定】 line for meaningful checks and a short 【裁定】 line for rulings, then narrate only the committed outcomes.", "consumed_actions": beat.get("actions", {}), "checks": beat.get("checks", {}), "rulings": beat.get("rulings", []), "outcomes": beat.get("outcomes", {}), "moves": beat.get("moves", {}), "positions": beat.get("character_states", {})}
    return {"mode": "continue", "instruction": "Follow the latest coc_context_play result without reading files or parsing prior tool calls."}
