"""Dialogue windowing and the single legal schema-v6 compiler phase."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


_SPACE = re.compile(r"\s+")
_DELIVERY_GUARD_ERRORS = {
    "当前玩家回合已经结算，只能交付 committed narration。",
    "当前玩家回合的目录/准备步骤已经完成，或唯一修复机会已用尽；请交付当前结果并等待新玩家消息。",
}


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
    return "" if content is None else str(content)


def normalized_excerpt(text: str, limit: int) -> str:
    compact = _SPACE.sub(" ", text).strip()
    return compact if len(compact) <= limit else compact[: max(0, limit - 1)].rstrip() + "…"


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
        value = content_text(message.get("content")).strip()
        if not value or value.startswith("<coc-context-frame"):
            continue
        if role == "user":
            turn += 1
        if turn:
            rows.append((turn, "玩家" if role == "user" else "守秘人", value))
    return rows


def dialogue_turn_count(messages: list[dict[str, Any]] | None, *, incoming_text: str = "") -> int:
    rows = _dialogue_rows(messages)
    if incoming_text and rows and rows[-1][1] == "玩家" and rows[-1][2] == incoming_text:
        rows.pop()
    return max((row[0] for row in rows), default=0)


def latest_assistant_turn(messages: list[dict[str, Any]] | None) -> tuple[int, str]:
    return next(((turn, text) for turn, label, text in reversed(_dialogue_rows(messages)) if label == "守秘人"), (0, ""))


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
    rows = _dialogue_rows(messages)
    if incoming_text and rows and rows[-1][1] == "玩家" and rows[-1][2] == incoming_text:
        rows.pop()
    total = max((row[0] for row in rows), default=0)
    rows = [row for row in rows if row[0] > max(0, dialogue_floor_turn)]
    committed = [row for row in rows if row[0] <= last_committed_turn]
    uncommitted = [row for row in rows if row[0] > last_committed_turn]
    recent_committed = committed[-max(0, recent_messages):] if recent_messages else []
    older = committed[: len(committed) - len(recent_committed)]
    summary: list[str] = []
    used = 0
    for turn, label, text in reversed(older):
        line = f"- T{turn} {label}: {normalized_excerpt(text, 240)}"
        if used + len(line) + 1 > summary_chars:
            break
        summary.append(line)
        used += len(line) + 1
    summary.reverse()
    uncommitted_lines = [f"T{turn} {label}: {text}" for turn, label, text in uncommitted]
    uncommitted_size = sum(len(line) + 2 for line in uncommitted_lines)
    if uncommitted_size > recent_chars:
        raise UncommittedDialogueOverflow(
            "未提交对话无法安全装入动态帧；先用 coc_context_turn 编译当前玩家意图，或保存当前节点。"
        )
    remaining = recent_chars - uncommitted_size
    recent_lines: list[str] = []
    used = 0
    for turn, label, text in reversed(recent_committed):
        line = f"T{turn} {label}: {text}"
        if used + len(line) + 2 > remaining:
            break
        recent_lines.append(line)
        used += len(line) + 2
    recent_lines.reverse()
    recent_lines.extend(uncommitted_lines)
    return DialogueWindow("\n".join(summary), "\n\n".join(recent_lines), total, tuple(sorted({row[0] for row in uncommitted})))


def current_turn_tool_results(request_messages: list[dict[str, Any]] | None, incoming_text: str) -> list[tuple[str, dict[str, Any]]]:
    messages = request_messages or []
    boundary = -1
    for index, message in enumerate(messages):
        if message.get("role") == "user" and content_text(message.get("content")) == incoming_text:
            boundary = index
    tail = messages[boundary + 1:] if boundary >= 0 else []
    names: dict[str, str] = {}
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
                names[ident] = name
    results: list[tuple[str, dict[str, Any]]] = []
    for message in tail:
        if message.get("role") != "tool":
            continue
        try:
            payload = json.loads(content_text(message.get("content")))
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            ident = str(message.get("tool_call_id") or "")
            results.append((str(message.get("name") or message.get("tool_name") or names.get(ident) or ""), payload))
    return results


def current_turn_contract(
    request_messages: list[dict[str, Any]] | None,
    incoming_text: str,
    *,
    lifecycle: str = "active",
    missing: list[str] | None = None,
    idle_resources: dict[str, Any] | None = None,
    character_creation_active: bool = False,
) -> dict[str, Any]:
    """Return one compiler phase; never infer a second action submission."""
    results = current_turn_tool_results(request_messages, incoming_text)
    blocked_by_delivery_guard = False
    while results and str(results[-1][1].get("error", "")).strip() in _DELIVERY_GUARD_ERRORS:
        blocked_by_delivery_guard = True
        results.pop()
    if blocked_by_delivery_guard and not results:
        return {
            "mode": "delivery_guard_terminal",
            "allowed_tools": [],
            "tool_calls_allowed": False,
            "instruction": "STOP_TOOLS: emit one short final placeholder now. The delivery guard will replace it with the already committed player-safe result. Do not repair, retry, or explain the blocked call.",
        }
    if not results:
        if lifecycle == "idle":
            resources = idle_resources or {}
            matched_modules: dict[str, dict[str, Any]] = {}
            for row in resources.get("modules") or []:
                if not isinstance(row, dict):
                    continue
                module_id, title = str(row.get("id", "")).strip(), str(row.get("title", "")).strip()
                if module_id and (module_id in incoming_text or (title and title in incoming_text)):
                    matched_modules[module_id] = row
            matched_characters = [
                str(row.get("name", "")).strip()
                for row in resources.get("characters") or []
                if isinstance(row, dict) and str(row.get("name", "")).strip() in incoming_text
            ]
            matched_characters.sort(key=incoming_text.find)
            if len(matched_modules) == 1 or (not matched_modules and matched_characters):
                arguments: dict[str, Any] = {"operation": "select"}
                if len(matched_modules) == 1:
                    arguments["module"] = next(iter(matched_modules))
                if matched_characters:
                    arguments["characters"] = matched_characters
                return {
                    "mode": "select_exact_idle_resources",
                    "allowed_tools": ["coc_context_setup"],
                    "next_call": {"tool": "coc_context_setup", "arguments": arguments},
                    "instruction": "CALL_NOW: copy next_call exactly once. These are exact catalog identities, not inferred story semantics. Do not catalog again, rewrite identifiers, add defaults, or reconsider the selection.",
                }
            return {
                "mode": "bootstrap",
                "allowed_tools": ["coc_context_catalog", "coc_context_setup", "coc_context_session"],
                "default_catalog_call": {
                    "tool": "coc_context_catalog",
                    "arguments": {"kinds": ["modules", "characters", "saves"]},
                },
                "instruction": "CALL_NOW: a generic request to start/play copies default_catalog_call exactly, so module, existing characters, and saves are all shown. If the player explicitly asks for only one catalog kind, query only that kind. Known module/characters -> setup once; named save -> resume once. An explicit character-creation request uses begin_character; when that same message already states a concept or fields, include patch plus a faithful concept_assessment so the engine can approve or refuse it immediately. Never classify by keyword or omit a claimed real capability. Omit rule_options/opening unless explicitly supplied. No written plan or reconsideration.",
            }
        if lifecycle == "preparing":
            if character_creation_active:
                return {
                    "mode": "build_character",
                    "allowed_tools": ["coc_context_setup", "coc_context_rules"],
                    "instruction": "CHARACTER_CONCEPT_FIRST: faithfully classify the complete player-authored concept into concept_assessment; never weaken a real claimed power into flavor and never infer a real power from a costume, stage persona, belief, or delusion. Do not match keywords. Call update_character with the current patch and complete assessment, or finalize_character only when every required character field is ready. The engine owns approval against character_creation_policy. One call only; a policy refusal ends the turn.",
                }
            if missing:
                return {"mode": "complete_setup", "allowed_tools": ["coc_context_setup", "coc_context_rules"], "missing": missing, "instruction": "CALL_NOW: submit only the missing setup choice. If characters are missing and the player proposes creating a new character instead of naming an existing one, use begin_character; include patch plus a faithful concept_assessment when this message already contains concept details so policy review happens now. Query one rule source only for a missing mechanical detail. No written plan."}
            return {
                "mode": "start_prepared_session",
                "allowed_tools": ["coc_context_setup"],
                "next_call": {"tool": "coc_context_setup", "arguments": {"operation": "start"}},
                "instruction": "CALL_NOW: if this new player message confirms the prepared selection, copy next_call exactly. If it changes a choice, make one select call instead. Do not choose an opening hook or restate defaults; the engine owns defaults.",
            }
        return {
            "mode": "compile_intent",
            "allowed_tools": ["coc_context_turn", "coc_context_rules", "coc_context_session"],
            "required_operation": "compile",
            "reasoning_policy": "First silently preflight objective feasibility, concrete resource ownership/access, and only severe unexplained character discontinuity. A failed preflight produces one brief player-facing refusal and zero tool calls. Otherwise use exactly one short sentence containing only the number of programs, whether the player supplied a branch, and any single inferred ability ID; never calculate or mention a base/target value, candidate skills, gate membership, Form fields, or inactive outcomes.",
            "instruction": "PREFLIGHT_FIRST: a player action cannot create an item, weapon, ability, location, or accomplished fact. Any concrete carried tool/item/weapon must exactly exist in CHARACTER RESOURCE AUTHORITY; any important scene item must be currently accessible in world.item_placements. An absent, inaccessible, anachronistic, or technically impossible prerequisite means REFUSE_NOW with no tool, roll, narration, or state change. Also pause and refuse an irreversible mass-harm, sudden-betrayal, or self-destructive proposal that clearly breaks established occupation/background/motive/recent conduct without prior setup; ask for motivation or explicit confirmation in a new player message. Do not block merely risky, illegal, immoral, low-probability, or plot-disrupting choices. COMPILE_NOW only after preflight passes: call once, except when a necessary check has no single clearly matching ability; then ask only for the method and do not call. PROGRAM_ROOT_EXACT={character,entry_step_id,steps}; step fields belong only inside steps[]. Every act using a concrete resource MUST include required_resources with exact carried_item.label or accessible tracked_item.item_id; omit it otherwise. Emit one program per named PC. Explicit applicable ability wins; otherwise, when exactly one ability directly matches, select that one closest ability_ref; for example, coercing a resistant person normally maps to intimidate. The engine never infers skills from keywords. If meaningful uncertainty is absent, use deterministic. Generic failure covers fumble unless the player gave a distinct fumble branch. Never predict a gate, enumerate skills, inspect files, prewrite outcomes, or rehearse branches.",
        }

    tool_name, payload = results[-1]
    if payload.get("action") == "block":
        return {"mode": "wait_for_player", "allowed_tools": [], "tool_calls_allowed": False, "instruction": "Stop; do not repair or retry."}
    if not payload.get("ok"):
        if payload.get("next_step") == "wait_for_player":
            return {"mode": "wait_for_player", "allowed_tools": [], "tool_calls_allowed": False, "error": payload.get("error"), "diagnostic_id": payload.get("diagnostic_id"), "instruction": "Report only the public error and diagnostic ID."}
        return {"mode": "repair_tool_call", "allowed_tools": [tool_name] if tool_name else [], "error_path": payload.get("error_path"), "repair": payload.get("repair"), "instruction": "Make one same-tool structural repair at error_path; do not reconsider story semantics."}

    result = payload.get("result") or {}
    if tool_name == "coc_context_catalog":
        return {"mode": "show_catalog", "allowed_tools": [], "tool_calls_allowed": False, "delivery_text": result.get("delivery_text", ""), "instruction": "DELIVER_NOW: output delivery_text verbatim and stop. An exact displayed module title is a valid setup reference, so the next turn copies the player's title directly without reconstructing another ID."}
    if tool_name == "coc_context_setup":
        if result.get("next_step") == "narrate_opening":
            return {
                "mode": "narrate_opening",
                "allowed_tools": [],
                "tool_calls_allowed": False,
                "opening": result.get("opening", {}),
                "instruction": "DELIVER_NOW: first state the exact public premise and every named PC motive from opening, then narrate only the player-readable entry scene. End with exactly '<角色名自然连接>接下来想怎么做？' (for example '小明和小红接下来想怎么做？'). Do not add any other closing question. Use exact PC names and never second-person PC pronouns outside quoted dialogue; never self-correct inside the prose.",
            }
        if result.get("next_step") in {"collect_character", "continue_character"}:
            return {
                "mode": result["next_step"],
                "allowed_tools": [],
                "tool_calls_allowed": False,
                "character_draft": (result.get("setup") or {}).get("character_draft", {}),
                "instruction": "DELIVER_NOW: briefly acknowledge that the current concept passed the selected policy. Ask only for missing character fields, or ask for confirmation to finalize when the draft is complete. Do not call another tool in this player turn and do not claim the character was created yet.",
            }
        missing_after = result.get("missing", [])
        if missing_after:
            return {"mode": "complete_setup", "allowed_tools": [], "tool_calls_allowed": False, "missing": missing_after, "instruction": "DELIVER_NOW: ask only for the returned missing choice and wait."}
        return {
            "mode": "confirm_prepared_setup",
            "allowed_tools": [],
            "tool_calls_allowed": False,
            "instruction": "DELIVER_NOW: state the selected module and exact character names, then ask only ‘确认以默认无剧透开场开始吗？’ and wait. The next confirmation starts immediately with the engine default; do not mention choosing hooks, rule options, or any additional setup step.",
        }
    if tool_name == "coc_context_session":
        return {"mode": result.get("next_step", "session_complete"), "allowed_tools": [], "tool_calls_allowed": False, "session_result": result, "instruction": "Report the returned session state without another tool."}
    if tool_name == "coc_context_rules":
        allowed = ["coc_context_setup"] if result.get("lifecycle_state") == "preparing" else ["coc_context_turn", "coc_context_session"]
        return {"mode": "use_rule_once", "allowed_tools": allowed, "rule_lookup": result, "instruction": "Use this excerpt once, then make the one lifecycle-legal call."}

    status = result.get("status")
    if status == "collecting_actions":
        return {"mode": "collect_programs", "allowed_tools": [], "tool_calls_allowed": False, "next_call": result.get("next_call", {}), "instruction": "Ask only programs_required_for and wait for a later player message."}
    if status == "awaiting_check_decision":
        return {"mode": "ask_check_decision", "allowed_tools": [], "tool_calls_allowed": False, "delivery_text": result.get("delivery_text", ""), "next_call": result.get("next_call", {}), "instruction": "Present only delivery_text and wait; do not choose or narrate the result."}
    if status == "ready_to_resolve":
        return {"mode": "fill_form_v11", "allowed_tools": ["coc_context_resolve"], "next_call": result.get("next_call", {}), "reasoning_policy": "Exactly one short sentence: fill the issued Form v11. Do not discuss the action, NPC response, alternatives, state fields, effects, references, dice, stakes, guide facts, or narration before calling.", "instruction": "WRITE_FORM_NOW: fill each signed step_outcome once, keep narration as the issued outcome_ref order, and call resolve. Put shared environment and immediate NPC response in the relevant outcome; there is no free prose field. Structural references may use only exact IDs in allowed_reference_ids; never invent a reference. A newly revealed fact may omit subject_refs or use already allowed character/scene refs. No schema recap, candidate list, dice/stake recalculation, outcome rehearsal, or file inspection. Every outcome is player-visible: include only observable results or information this step lawfully reveals, never hidden causal explanations."}
    if status == "continuation_ready":
        return {"mode": "advance_compiled_program", "allowed_tools": ["coc_context_turn"], "next_call": result.get("next_call", {}), "instruction": "Copy the signed advance call exactly; do not expose buffered narration."}
    if status == "resolved":
        return {"mode": "deliver_committed", "allowed_tools": [], "tool_calls_allowed": False, "delivery_text": result.get("delivery_text", ""), "instruction": "DELIVER_NOW: output delivery_text verbatim. Zero analysis, zero tool calls, then stop."}
    if status in {"program_cancelled", "program_revised", "program_replaced"}:
        return {"mode": "wait_for_player", "allowed_tools": [], "tool_calls_allowed": False, "instruction": "Briefly report the program change and wait."}
    return {"mode": "stop", "allowed_tools": [], "tool_calls_allowed": False, "instruction": "Do not infer a call from older traces."}
