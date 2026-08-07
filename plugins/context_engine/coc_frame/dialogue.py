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
    lines: list[str] = []
    for message in tail:
        role = message.get("role")
        if role == "tool":
            name = message.get("name") or message.get("tool_call_id") or "tool"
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


def current_turn_contract(request_messages: list[dict[str, Any]] | None, incoming_text: str) -> dict[str, Any]:
    """Return the single allowed next step, rather than asking the model to parse a raw trace."""
    messages = request_messages or []
    boundary = -1
    for index, message in enumerate(messages):
        if message.get("role") == "user" and content_text(message.get("content")) == incoming_text:
            boundary = index
    tail = messages[boundary + 1 :] if boundary >= 0 else []
    tool_result: dict[str, Any] | None = None
    for message in reversed(tail):
        if message.get("role") != "tool":
            continue
        try:
            value = json.loads(content_text(message.get("content")))
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            tool_result = value
            break
    if not tool_result:
        return {"mode": "decide_and_commit", "instruction": "Read the loaded guide once. For deterministic actions make one coc_context_play with actions+resolution; for checks make one roll call."}
    if not tool_result.get("ok"):
        return {"mode": "repair_tool_call", "instruction": "Correct only the reported context-tool error, then call coc_context_play once.", "error": tool_result.get("error", "unknown tool error")}
    result = tool_result.get("result") or {}
    status = result.get("status")
    if status == "waiting_for":
        return {"mode": "collect_actions", "instruction": "Ask only the listed characters for an action or explicit pass. Do not narrate resolution or call other tools.", "waiting_for": result.get("waiting_for", [])}
    if status in {"needs_resolution", "ready_for_resolution"}:
        return {"mode": "commit_resolution", "instruction": "Make exactly one coc_context_play with target_beat_id and the supplied resolution_hint. Do not inspect files or call other tools.", "beat_id": result.get("beat_id"), "resolution_hint": result.get("resolution_hint", {})}
    if status == "resolved":
        beat = result.get("recent_beat") or {}
        arrivals = {character: action.get("travel", {}).get("to") for character, action in (beat.get("actions") or {}).items() if action.get("kind") == "travel"}
        return {"mode": "narrate_committed", "instruction": "Narrate only the already committed outcomes. Do not call coc_context_play again. For an arrival, use the newly loaded destination scene guide; do not invent or pre-resolve its next action.", "outcomes": beat.get("outcomes", {}), "arrivals": arrivals}
    return {"mode": "continue", "instruction": "Follow the latest coc_context_play result without reading files or parsing prior tool calls."}
