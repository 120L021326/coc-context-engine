"""Finite intent-program IR shared by TRPG rule-system adapters.

Natural language stays opaque.  The kernel validates only control flow,
ownership, bounds, and structural authorization; it never keyword-matches a
story decision.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any, Callable


INTENT_IR_VERSION = 1
MAX_STEPS_PER_PROGRAM = 16
MAX_STEPS_PER_TURN = 32


class IntentProgramError(ValueError):
    """A structurally invalid finite intent program."""

    def __init__(self, message: str, *, path: str = "$") -> None:
        super().__init__(message)
        self.error_path = path


def _obj(
    properties: dict[str, Any],
    required: list[str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
    }
    if required:
        value["required"] = required
    value.update(extra)
    return value


def _literal(value: str) -> dict[str, Any]:
    return {"type": "string", "enum": [value]}


def _endpoint_schema() -> dict[str, Any]:
    return {
        "oneOf": [
            _obj({"kind": _literal("end")}, ["kind"]),
            _obj(
                {
                    "kind": _literal("step"),
                    "step_id": {"type": "string", "minLength": 1},
                },
                ["kind", "step_id"],
            ),
        ]
    }


def intent_program_schema(
    mechanic_schema: dict[str, Any],
    effect_template_schema: dict[str, Any],
    event_schema: dict[str, Any],
    rule_ids: list[str],
) -> dict[str, Any]:
    """Return the sole public JSON Schema for intent programs."""

    text = {"type": "string", "minLength": 1}
    required_resource = {
        "oneOf": [
            _obj(
                {
                    "kind": _literal("carried_item"),
                    "label": {
                        **text,
                        "description": "逐字复制该角色 CHARACTER RESOURCE AUTHORITY 中的装备或武器标签。",
                    },
                },
                ["kind", "label"],
            ),
            _obj(
                {
                    "kind": _literal("tracked_item"),
                    "item_id": {
                        **text,
                        "description": "逐字复制当前 world.item_placements 中由该角色持有或位于同场景的 item_id。",
                    },
                },
                ["kind", "item_id"],
            ),
        ]
    }
    common = {
        "step_id": {
            **text,
            "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$",
            "description": "本次活动程序中唯一且稳定的步骤 ID；建议包含角色短名。",
        },
        "source_fragment": {
            **text,
            "maxLength": 300,
            "description": "逐字或忠实摘录玩家为本步骤提供的授权片段；不得补写玩家没有声明的决定。",
        },
        "spoken": {
            "type": "string",
            "description": "仅填写玩家真实说出的 PC 台词；没有则省略。",
        },
        "mechanics": mechanic_schema,
        "transitions": {
            "type": "object",
            "minProperties": 1,
            "additionalProperties": _endpoint_schema(),
            "description": (
                "结果码到下一步骤或结束的有限映射。必须使用 mechanic 的精确结果码："
                "deterministic=completed|blocked；ability_check/opposed_check=success|failure|fumble；"
                "effect_roll/sanity=completed；keeper_ruling=其 result_codes；"
                "travel=arrived|blocked|traveling；pass=completed。不得用 success 表示确定性步骤完成。"
                "检定只需 success 与 failure；未单列 fumble 时引擎自动沿 failure 端点，只有玩家明确区分大失败后续时才提交 fumble。"
            ),
        },
        "failure_policy": {
            "type": "string",
            "enum": ["ask_player", "accept_and_branch"],
            "description": "仅检定步骤可用。玩家明确声明失败后续时使用 accept_and_branch；否则省略并询问玩家。",
        },
        "rules_needed": {
            "type": "array",
            "minItems": 1,
            "uniqueItems": True,
            "items": {"type": "string", "enum": rule_ids},
            "description": "可选；仅在本步骤确实需要额外短规则包时提供，空时省略。",
        },
        "event": event_schema,
        "effect_templates": {
            "type": "array",
            "minItems": 1,
            "items": effect_template_schema,
            "description": "可选；把已确定的持久变化绑定到本步骤结果，未命中分支不会应用。",
        },
        "required_resources": {
            "type": "array",
            "minItems": 1,
            "items": required_resource,
            "description": (
                "可选但语义强制：步骤使用任何具体随身物品、工具或武器时必须列出每项资源。"
                "carried_item 必须来自该角色权威装备/武器标签；tracked_item 必须是角色当前可接触的重要物品。"
                "没有使用具体资源时完全省略，禁止用本字段让不存在的物品成为事实。"
            ),
        },
    }
    act = _obj(
        {
            **common,
            "kind": _literal("act"),
            "intent": {
                **text,
                "description": "玩家授权的完整即时意图；具体剧情语义保持开放文本。",
            },
        },
        ["step_id", "kind", "intent", "source_fragment", "transitions"],
    )
    travel = _obj(
        {
            **common,
            "kind": _literal("travel"),
            "intent": text,
            "travel": _obj(
                {
                    "to": {**text, "description": "目标场景 guide ID。"},
                    "required_ticks": {"type": "integer", "minimum": 2},
                },
                ["to"],
            ),
        },
        ["step_id", "kind", "intent", "source_fragment", "travel", "transitions"],
    )
    passed = _obj(
        {
            "step_id": common["step_id"],
            "kind": _literal("pass"),
            "source_fragment": common["source_fragment"],
            "spoken": common["spoken"],
            "transitions": common["transitions"],
        },
        ["step_id", "kind", "source_fragment", "transitions"],
    )
    return _obj(
        {
            "character": {
                **text,
                "description": "精确角色名；同一 compile/continue 中每名角色只能有一个程序。",
            },
            "entry_step_id": common["step_id"],
            "steps": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_STEPS_PER_PROGRAM,
                "items": {"oneOf": [act, travel, passed]},
            },
        },
        ["character", "entry_step_id", "steps"],
        description=(
            "Intent Program 根对象严格且仅有 character、entry_step_id、steps 三个字段；"
            "kind、intent、source_fragment、mechanics、transitions 等全部属于 steps[] 中的步骤，"
            "绝不能复制到程序根。"
        ),
    )


def step_result_domain(
    step: dict[str, Any],
    adapter_domain: Callable[[dict[str, Any]], set[str]],
) -> set[str]:
    if step.get("kind") == "travel":
        return {"arrived", "blocked", "traveling"}
    if step.get("kind") == "pass":
        return {"completed"}
    mechanics = step.get("mechanics")
    if not mechanics or mechanics.get("kind") == "deterministic":
        return {"completed", "blocked"}
    return set(adapter_domain(step))


def _reachable(entry: str, steps: dict[str, dict[str, Any]]) -> tuple[set[str], bool]:
    visited: set[str] = set()
    visiting: set[str] = set()
    cyclic = False

    def walk(step_id: str) -> None:
        nonlocal cyclic
        if step_id in visiting:
            cyclic = True
            return
        if step_id in visited:
            return
        visiting.add(step_id)
        for endpoint in (steps[step_id].get("transitions") or {}).values():
            if endpoint.get("kind") == "step":
                walk(str(endpoint.get("step_id", "")))
        visiting.remove(step_id)
        visited.add(step_id)

    walk(entry)
    return visited, cyclic


def compile_intent_programs(
    rows: Any,
    *,
    known_characters: set[str],
    existing_step_ids: set[str],
    source_turn: int,
    id_factory: Callable[[str, int], str],
    adapter_domain: Callable[[dict[str, Any]], set[str]],
) -> list[dict[str, Any]]:
    """Validate and normalize a compile call without executing mechanics."""

    if not isinstance(rows, list) or not rows:
        raise IntentProgramError("programs must be a non-empty array")
    if len(rows) > len(known_characters):
        raise IntentProgramError("programs contain more entries than active characters")
    total_steps = sum(len(row.get("steps", [])) for row in rows if isinstance(row, dict))
    if total_steps > MAX_STEPS_PER_TURN:
        raise IntentProgramError(f"one player message may compile at most {MAX_STEPS_PER_TURN} steps")

    seen_characters: set[str] = set()
    seen_steps = set(existing_step_ids)
    compiled: list[dict[str, Any]] = []
    for index, raw in enumerate(rows):
        if not isinstance(raw, dict):
            raise IntentProgramError("each intent program must be an object", path=f"programs[{index}]")
        character = str(raw.get("character", "")).strip()
        if character not in known_characters:
            raise IntentProgramError("intent program references an unknown character", path=f"programs[{index}].character")
        if character in seen_characters:
            raise IntentProgramError("each character may have only one program in a compile call", path=f"programs[{index}].character")
        seen_characters.add(character)
        raw_steps = raw.get("steps")
        if not isinstance(raw_steps, list) or not 1 <= len(raw_steps) <= MAX_STEPS_PER_PROGRAM:
            raise IntentProgramError(f"each program requires 1-{MAX_STEPS_PER_PROGRAM} steps", path=f"programs[{index}].steps")
        steps: dict[str, dict[str, Any]] = {}
        for step_index, raw_step in enumerate(raw_steps):
            step_path = f"programs[{index}].steps[{step_index}]"
            if not isinstance(raw_step, dict):
                raise IntentProgramError("each program step must be an object", path=step_path)
            step = deepcopy(raw_step)
            step_id = str(step.get("step_id", "")).strip()
            if not step_id or step_id in seen_steps or step_id in steps:
                raise IntentProgramError("step IDs must be non-empty and unique across active programs", path=f"{step_path}.step_id")
            seen_steps.add(step_id)
            source = str(step.get("source_fragment", "")).strip()
            if not source:
                raise IntentProgramError("every step requires a source_fragment", path=f"{step_path}.source_fragment")
            transitions = step.get("transitions")
            if not isinstance(transitions, dict) or not transitions:
                raise IntentProgramError("every step requires at least one transition", path=f"{step_path}.transitions")
            domain = step_result_domain(step, adapter_domain)
            unknown_results = set(transitions).difference(domain)
            if unknown_results:
                first = sorted(unknown_results)[0]
                raise IntentProgramError(
                    "transition result is not valid for this step; allowed result codes: " + ", ".join(sorted(domain)),
                    path=f"{step_path}.transitions.{first}",
                )
            if step.get("kind") == "pass" and any(endpoint.get("kind") != "end" for endpoint in transitions.values()):
                raise IntentProgramError("pass must be terminal")
            policy = step.get("failure_policy")
            if policy is not None:
                if policy not in {"ask_player", "accept_and_branch"}:
                    raise IntentProgramError("failure_policy must be ask_player or accept_and_branch")
                if "failure" not in domain:
                    raise IntentProgramError("failure_policy is only valid for a check step")
                if policy == "accept_and_branch":
                    endpoint = transitions.get("failure")
                    if not isinstance(endpoint, dict) or endpoint.get("kind") != "step":
                        raise IntentProgramError("accept_and_branch requires a player-authorized failure step")
            steps[step_id] = step

        entry = str(raw.get("entry_step_id", "")).strip()
        if entry not in steps:
            raise IntentProgramError("entry_step_id must reference a step in the same program")
        for step in steps.values():
            for endpoint in step["transitions"].values():
                if endpoint.get("kind") == "step" and str(endpoint.get("step_id", "")) not in steps:
                    raise IntentProgramError("transition references a missing step")
        reachable, cyclic = _reachable(entry, steps)
        if cyclic:
            raise IntentProgramError("intent programs must be acyclic")
        if reachable != set(steps):
            raise IntentProgramError("intent program contains unreachable steps")
        program_id = id_factory(character, index)
        compiled.append(
            {
                "ir_version": INTENT_IR_VERSION,
                "program_id": program_id,
                "character": character,
                "source_turn": max(0, int(source_turn)),
                "status": "ready",
                "entry_step_id": entry,
                "current_step_id": entry,
                "steps": steps,
                "pause": None,
                "compiled_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
        )
    return compiled


def program_step(program: dict[str, Any], step_id: str | None = None) -> dict[str, Any]:
    ident = str(step_id or program.get("current_step_id", ""))
    steps = program.get("steps") or {}
    if ident not in steps:
        raise IntentProgramError("program cursor references a missing step")
    return steps[ident]
