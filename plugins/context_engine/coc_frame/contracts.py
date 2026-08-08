"""Single public JSON-Schema source for the four CoC context tools."""
from __future__ import annotations

from typing import Any

from .model import PHASES
from .routing import REQUESTABLE_RULES


TEXT = {"type": "string", "minLength": 1}
CHARACTER = {**TEXT, "description": "当前会话中的精确角色名。"}
STRING_ARRAY = {"type": "array", "uniqueItems": True, "items": {"type": "string"}}
INTENT = {
    **TEXT,
    "description": "按玩家原始声明的粒度记录意图；不得用 guide 中的具体线索反向扩写成玩家未声明的动作清单。",
}


def _object(properties: dict[str, Any], required: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "object", "additionalProperties": False, "properties": properties}
    if required:
        result["required"] = required
    result.update(extra)
    return result


def _operation_root(branches: list[dict[str, Any]]) -> dict[str, Any]:
    """Keep a DeepSeek-compatible object root without weakening branch exactness."""
    properties: dict[str, Any] = {}
    for branch in branches:
        for key, value in branch.get("properties", {}).items():
            properties[key] = value if key not in properties else {}
    return {"type": "object", "additionalProperties": False, "properties": properties, "oneOf": branches}


def _literal(value: str | bool) -> dict[str, Any]:
    return {"type": "boolean" if isinstance(value, bool) else "string", "enum": [value]}


def _delta() -> dict[str, Any]:
    return _object({"add": STRING_ARRAY, "remove": STRING_ARRAY}, minProperties=1)


def _scope() -> dict[str, Any]:
    return {
        "oneOf": [
            _object({"type": _literal("global")}, ["type"]),
            _object({"type": _literal("characters"), "ids": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER}}, ["type", "ids"]),
            _object({"type": _literal("scenes"), "ids": {"type": "array", "minItems": 1, "uniqueItems": True, "items": TEXT}}, ["type", "ids"]),
        ]
    }


def _action() -> dict[str, Any]:
    spoken = {"type": "string", "description": "仅填写玩家实际说出的角色台词；没有则省略。"}
    return {
        "oneOf": [
            _object({"character": CHARACTER, "kind": _literal("act"), "intent": INTENT, "spoken": spoken}, ["character", "kind", "intent"]),
            _object({"character": CHARACTER, "kind": _literal("pass"), "spoken": spoken}, ["character", "kind"]),
            _object(
                {
                    "character": CHARACTER,
                    "kind": _literal("travel"),
                    "intent": INTENT,
                    "spoken": spoken,
                    "travel": _object(
                        {
                            "to": {**TEXT, "description": "目标场景 guide 的结构 ID，例如 02-旧灯塔.md。"},
                            "required_ticks": {
                                "type": "integer",
                                "minimum": 1,
                                "description": "仅用于战斗、追逐、倒计时或明确需要多个时间片的计时旅行；普通旅行必须省略。",
                            },
                        },
                        ["to"],
                    ),
                },
                ["character", "kind", "intent", "travel"],
            ),
        ]
    }


def _check() -> dict[str, Any]:
    common = {
        "id": TEXT,
        "dice": {"type": "string", "pattern": "^[0-9]*[dD][0-9]+([+-][0-9]+)?$"},
        "actors": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER},
        "trigger": {"type": "string", "enum": ["declared", "automatic"]},
        "purpose": TEXT,
        "hidden": {"type": "boolean"},
    }
    ability = {
        **common,
        "kind": _literal("ability"),
        "ability": TEXT,
        "target": {"type": "integer", "minimum": 0, "maximum": 100},
        "difficulty": {"type": "string", "enum": ["normal", "hard", "extreme"]},
        "bonus": {"type": "integer", "minimum": 0},
        "penalty": {"type": "integer", "minimum": 0},
        "stakes": _object({"success": TEXT, "failure": TEXT}, ["success", "failure"]),
    }
    effect = {**common, "kind": _literal("effect")}
    return {
        "oneOf": [
            _object(ability, ["id", "kind", "ability", "target", "dice", "actors", "trigger", "purpose", "stakes"]),
            _object(effect, ["id", "kind", "dice", "actors", "trigger", "purpose"]),
        ]
    }


def _event() -> dict[str, Any]:
    return _object({"type": TEXT, "scope": _scope(), "response_required": {"type": "boolean"}}, ["type", "scope"])


def _resolution() -> dict[str, Any]:
    ruling = _object(
        {
            "character": CHARACTER,
            "basis": TEXT,
            "ability": _object({"name": TEXT, "value": {"type": "integer"}}, ["name"]),
            "result": TEXT,
        },
        ["character", "basis", "result"],
    )
    travel_result = {
        "oneOf": [
            _object({"character": CHARACTER, "status": _literal("arrived"), "destination": TEXT, "position": TEXT}, ["character", "status", "destination", "position"]),
            _object({"character": CHARACTER, "status": _literal("blocked"), "position": TEXT, "basis": TEXT}, ["character", "status", "position", "basis"]),
            _object({"character": CHARACTER, "status": _literal("in_transit"), "destination": TEXT, "position": TEXT}, ["character", "status", "destination", "position"]),
        ]
    }
    item_change = {
        "oneOf": [
            _object({"operation": _literal("acquire"), "item_id": TEXT, "label": TEXT, "character": CHARACTER, "from_scene": TEXT}, ["operation", "item_id", "label", "character", "from_scene"]),
            _object({"operation": _literal("transfer"), "item_id": TEXT, "from_character": CHARACTER, "to_character": CHARACTER}, ["operation", "item_id", "from_character", "to_character"]),
            _object({"operation": _literal("drop"), "item_id": TEXT, "character": CHARACTER, "to_scene": TEXT}, ["operation", "item_id", "character", "to_scene"]),
            _object({"operation": _literal("consume"), "item_id": TEXT, "character": CHARACTER}, ["operation", "item_id", "character"]),
        ]
    }
    character_update = _object(
        {
            "stats": _object({key: {"type": "integer"} for key in ("hp", "san", "mp", "luck")}, minProperties=1),
            "conditions": _delta(),
            "notes": _delta(),
        },
        minProperties=1,
    )
    scene_update = _object(
        {
            "phase": {"type": "string", "enum": sorted(PHASES)},
            "summary": {"type": "string"},
            "npcs": _delta(),
            "rules": _delta(),
        },
        minProperties=1,
    )
    eligibility = _object({"can_act": {"type": "boolean"}, "reason": {"type": "string"}, "until_tick": {"type": ["integer", "null"]}}, ["can_act"])
    countdowns = _object(
        {
            "remove": STRING_ARRAY,
            "set": {
                "type": "object",
                "additionalProperties": _object({"remaining": {"type": "integer", "minimum": 1}, "scope": _scope()}, ["remaining", "scope"]),
            },
        },
        minProperties=1,
    )
    return _object(
        {
            "outcomes": {
                "type": "object",
                "description": "按精确角色名记录每个已提交 action 的裁定结果。",
                "additionalProperties": TEXT,
            },
            "rulings": {"type": "array", "items": ruling},
            "facts": _object(
                {key: _delta() for key in ("known_clues", "unrevealed", "pending")},
                minProperties=1,
                description="世界事实或目前所有 PC 已共享的信息；分头行动中仅某个角色获知的内容必须写入 knowledge。",
            ),
            "knowledge": {
                "type": "object",
                "minProperties": 1,
                "description": "按精确角色名记录仅该角色当前知道的信息增删；用于分头行动的感知隔离。",
                "additionalProperties": _delta(),
            },
            "travel_results": {"type": "array", "minItems": 1, "items": travel_result},
            "item_changes": {"type": "array", "minItems": 1, "items": item_change},
            "position_updates": {
                "type": "object",
                "description": "可选；只记录非旅行角色在原场景内确实发生的局部位置变化。旅行角色的位置只能写在 travel_results.position；角色未移动时省略。",
                "additionalProperties": TEXT,
            },
            "character_updates": {"type": "object", "additionalProperties": character_update},
            "scenes": {"type": "object", "additionalProperties": scene_update},
            "eligibility": {"type": "object", "additionalProperties": eligibility},
            "countdowns": countdowns,
        },
        ["outcomes"],
    )


def _character_patch() -> dict[str, Any]:
    attributes = _object({name: {"type": "integer", "minimum": 1, "maximum": 100} for name in ("STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU")}, minProperties=1)
    return _object(
        {
            "name": TEXT,
            "occupation": TEXT,
            "age": {"type": "integer", "minimum": 15},
            "gender": {"type": "string"},
            "creation_method": TEXT,
            "attributes": attributes,
            "luck": {"type": "integer", "minimum": 0, "maximum": 100},
            "skills": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0, "maximum": 100}},
            "background": {"type": "object", "additionalProperties": {"type": "string"}},
            "equipment": {"type": "array", "items": {"type": "string"}},
            "weapons": {"type": "array", "items": {"type": "object"}},
        },
        minProperties=1,
    )


def _complete_character() -> dict[str, Any]:
    patch = _character_patch()
    attributes = _object({name: {"type": "integer", "minimum": 1, "maximum": 100} for name in ("STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU")}, ["STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU"])
    properties = dict(patch["properties"])
    properties["attributes"] = attributes
    properties["background"] = {"type": "object", "minProperties": 2, "additionalProperties": {"type": "string", "minLength": 1}}
    return _object(properties, ["name", "occupation", "attributes", "luck", "skills", "background", "equipment"])


def get_tool_schemas() -> list[dict[str, Any]]:
    catalog = _object(
        {"kinds": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string", "enum": ["modules", "characters", "saves"]}}},
        ["kinds"],
    )
    setup = _operation_root(
        [
            _object({"operation": _literal("select"), "module": TEXT, "characters": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER}}, ["operation"], anyOf=[{"required": ["module"]}, {"required": ["characters"]}]),
            _object({"operation": _literal("begin_character")}, ["operation"]),
            _object({"operation": _literal("update_character"), "patch": _character_patch()}, ["operation", "patch"]),
            _object({"operation": _literal("finalize_character"), "character": _complete_character(), "add_to_session": {"type": "boolean"}}, ["operation", "character", "add_to_session"]),
            _object({"operation": _literal("start"), "module": TEXT, "characters": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER}}, ["operation"]),
        ]
    )
    action, check, event, resolution = _action(), _check(), _event(), _resolution()
    submit = _object(
        {
            "operation": _literal("submit"),
            "actions": {"type": "array", "minItems": 1, "items": action},
            "checks": {"type": "array", "minItems": 1, "items": check},
            "events": {"type": "array", "minItems": 1, "items": event},
            "rules_needed": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string", "enum": list(REQUESTABLE_RULES)}},
            "resolution": resolution,
        },
        ["operation"],
        allOf=[
            {"anyOf": [{"required": ["actions"]}, {"required": ["checks"]}, {"required": ["events"]}]},
            {"not": {"required": ["checks", "resolution"]}},
        ],
    )
    play = _operation_root(
        [
            submit,
            _object({"operation": _literal("continue"), "target_beat_id": TEXT, "actions": {"type": "array", "minItems": 1, "items": action}, "checks": {"type": "array", "minItems": 1, "items": check}}, ["operation", "target_beat_id", "actions"]),
            _object({"operation": _literal("resolve"), "target_beat_id": TEXT, "resolution": resolution}, ["operation", "target_beat_id", "resolution"]),
        ]
    )
    session = _operation_root(
        [
            _object({"operation": _literal("save"), "label": {"type": "string"}, "close": {"type": "boolean"}}, ["operation"]),
            _object({"operation": _literal("resume"), "save_id": TEXT}, ["operation", "save_id"]),
            _object({"operation": _literal("discard"), "confirm": _literal(True)}, ["operation", "confirm"]),
        ]
    )
    return [
        {"name": "coc_context_catalog", "description": "列出无剧透模组、角色或 v4 存档。每个玩家回合最多调用一次；选择已明确时不要调用。", "parameters": catalog},
        {"name": "coc_context_setup", "description": "新游戏准备与建卡。必须提供 operation；开局返回 narrate_opening 后停止调用工具并直接叙述。", "parameters": setup},
        {"name": "coc_context_play", "description": "活动游戏唯一状态入口。submit 登记新语义；continue 只补 waiting_for；resolve 只结算既有 beat。模型裁定剧情，引擎验证结构一致性。", "parameters": play},
        {"name": "coc_context_session", "description": "只处理 save、resume、discard。恢复返回 narrate_resume 后直接叙述，不调用 setup。", "parameters": session},
    ]
