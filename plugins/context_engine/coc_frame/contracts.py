"""Single DeepSeek-compatible JSON Schema source for the four v5 tools."""
from __future__ import annotations

from typing import Any

from .routing import REQUESTABLE_RULES
from .state_contract import EFFECT_CONTRACTS


TEXT = {"type": "string", "minLength": 1}
CHARACTER = {**TEXT, "description": "当前会话中的精确角色名。"}
STRING_ARRAY = {"type": "array", "uniqueItems": True, "items": TEXT}


def obj(properties: dict[str, Any], required: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    value: dict[str, Any] = {"type": "object", "additionalProperties": False, "properties": properties}
    if required: value["required"] = required
    value.update(extra); return value


def root(branches: list[dict[str, Any]]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    for branch in branches:
        for key, value in branch["properties"].items(): properties[key] = value if key not in properties else {}
    return {"type": "object", "additionalProperties": False, "properties": properties, "oneOf": branches}


def literal(value: str | bool) -> dict[str, Any]:
    return {"type": "boolean" if isinstance(value, bool) else "string", "enum": [value]}


def delta() -> dict[str, Any]:
    return obj({"add": STRING_ARRAY, "remove": STRING_ARRAY}, minProperties=1)


def reference() -> dict[str, Any]:
    return obj({"type": {"type": "string", "enum": ["character", "npc", "scene", "item", "fact", "thread"]}, "id": TEXT}, ["type", "id"])


def scope() -> dict[str, Any]:
    return {"oneOf": [obj({"type": literal("global")}, ["type"]), obj({"type": literal("characters"), "ids": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER}}, ["type", "ids"]), obj({"type": literal("scenes"), "ids": {"type": "array", "minItems": 1, "uniqueItems": True, "items": TEXT}}, ["type", "ids"])]}


def action() -> dict[str, Any]:
    spoken = {"type": "string", "description": "仅填写玩家实际说出的 PC 台词；没有则省略。"}
    intent = {**TEXT, "description": "按玩家原始声明的粒度记录意图，不得用 guide 隐藏内容扩写。"}
    return {"oneOf": [
        obj({"character": CHARACTER, "kind": literal("act"), "intent": intent, "spoken": spoken}, ["character", "kind", "intent"]),
        obj({"character": CHARACTER, "kind": literal("pass"), "spoken": spoken}, ["character", "kind"]),
        obj({"character": CHARACTER, "kind": literal("travel"), "intent": intent, "spoken": spoken, "travel": obj({"to": {**TEXT, "description": "目标场景 guide 文件名。"}, "required_ticks": {"type": "integer", "minimum": 2, "description": "仅在计时旅行需要多个时间片时填写。"}}, ["to"])}, ["character", "kind", "intent", "travel"]),
    ]}


def check() -> dict[str, Any]:
    common = {"id": TEXT, "dice": {"type": "string", "pattern": "^[0-9]*[dD][0-9]+([+-][0-9]+)?$"}, "actors": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER}, "trigger": {"type": "string", "enum": ["declared", "automatic"]}, "purpose": TEXT, "hidden": {"type": "boolean"}}
    ability = {**common, "kind": literal("ability"), "ability": TEXT, "target": {"type": "integer", "minimum": 0, "maximum": 100}, "difficulty": {"type": "string", "enum": ["normal", "hard", "extreme"]}, "bonus": {"type": "integer", "minimum": 0}, "penalty": {"type": "integer", "minimum": 0}, "stakes": obj({"success": TEXT, "failure": TEXT}, ["success", "failure"])}
    effect = {**common, "kind": literal("effect")}
    return {"oneOf": [obj(ability, ["id", "kind", "ability", "target", "dice", "actors", "trigger", "purpose", "stakes"]), obj(effect, ["id", "kind", "dice", "actors", "trigger", "purpose"])]}


def event() -> dict[str, Any]:
    return obj({"type": TEXT, "scope": scope(), "response_required": {"type": "boolean"}}, ["type", "scope"])


def effect() -> dict[str, Any]:
    operation = {"type": "string", "enum": ["upsert", "remove"]}
    holder = obj({"type": {"type": "string", "enum": ["character", "scene"]}, "id": TEXT}, ["type", "id"])
    branches = [
        obj({"kind": literal("keeper_ruling"), "character": CHARACTER, "basis": TEXT, "result": TEXT, "ability": obj({"name": TEXT, "value": {"type": "integer"}}, ["name"])}, ["kind", "character", "basis", "result"]),
        obj({"kind": literal("whereabouts_change"), "character": CHARACTER, "status": literal("arrived"), "scene_id": TEXT, "position_note": TEXT}, ["kind", "character", "status", "scene_id", "position_note"]),
        obj({"kind": literal("whereabouts_change"), "character": CHARACTER, "status": literal("blocked"), "position_note": TEXT, "basis": TEXT}, ["kind", "character", "status", "position_note", "basis"]),
        obj({"kind": literal("whereabouts_change"), "character": CHARACTER, "status": literal("traveling"), "destination_scene_id": TEXT, "position_note": TEXT}, ["kind", "character", "status", "destination_scene_id", "position_note"]),
        obj({"kind": literal("world_fact_change"), "operation": operation, "fact_id": TEXT, "statement": TEXT, "subject_refs": {"type": "array", "items": reference()}, "visibility": {"type": "string", "enum": ["keeper_only", "shared"]}}, ["kind", "operation", "fact_id"], allOf=[{"if": {"properties": {"operation": {"const": "upsert"}}}, "then": {"required": ["statement", "visibility"]}}]),
        obj({"kind": literal("character_belief_change"), "operation": operation, "character": CHARACTER, "belief_id": TEXT, "statement": TEXT, "stance": {"type": "string", "enum": ["believes", "suspects", "rejects"]}}, ["kind", "operation", "character", "belief_id"], allOf=[{"if": {"properties": {"operation": {"const": "upsert"}}}, "then": {"required": ["statement", "stance"]}}]),
        obj({"kind": literal("relationship_change"), "operation": operation, "relationship_id": TEXT, "from_ref": reference(), "to_ref": reference(), "relationship_kind": TEXT, "description": TEXT}, ["kind", "operation", "relationship_id"], allOf=[{"if": {"properties": {"operation": {"const": "upsert"}}}, "then": {"required": ["from_ref", "to_ref", "relationship_kind", "description"]}}]),
        obj({"kind": literal("story_thread_change"), "operation": operation, "thread_id": TEXT, "summary": TEXT, "related_refs": {"type": "array", "items": reference()}}, ["kind", "operation", "thread_id"], allOf=[{"if": {"properties": {"operation": {"const": "upsert"}}}, "then": {"required": ["summary"]}}]),
        obj({"kind": literal("item_placement_change"), "operation": {"type": "string", "enum": ["place", "transfer"]}, "item_id": TEXT, "label": TEXT, "holder": holder}, ["kind", "operation", "item_id", "holder"]),
        obj({"kind": literal("item_placement_change"), "operation": literal("consume"), "item_id": TEXT, "character": CHARACTER}, ["kind", "operation", "item_id", "character"]),
        obj({"kind": literal("mechanical_change"), "character": CHARACTER, "stats": obj({key: {"type": "integer"} for key in ("hp", "san", "mp", "luck")}, minProperties=1), "conditions": delta(), "notes": delta()}, ["kind", "character"], anyOf=[{"required": ["stats"]}, {"required": ["conditions"]}, {"required": ["notes"]}]),
        obj({"kind": literal("scene_record_change"), "scene_id": TEXT, "phase": {"type": "string", "enum": ["exploration", "combat", "sanity", "chase", "healing", "endgame"]}, "summary": {"type": "string"}, "npc_ids": delta(), "rule_bundle_ids": delta()}, ["kind", "scene_id"], minProperties=3),
        obj({"kind": literal("eligibility_change"), "character": CHARACTER, "can_act": {"type": "boolean"}, "reason": {"type": "string"}, "restore_at_tick": {"type": ["integer", "null"]}}, ["kind", "character", "can_act"]),
        obj({"kind": literal("clock_change"), "operation": literal("set"), "countdown_id": TEXT, "remaining_ticks": {"type": "integer", "minimum": 1}, "scope": scope()}, ["kind", "operation", "countdown_id", "remaining_ticks", "scope"]),
        obj({"kind": literal("clock_change"), "operation": literal("remove"), "countdown_id": TEXT}, ["kind", "operation", "countdown_id"]),
    ]
    for branch in branches:
        kind = branch["properties"]["kind"]["enum"][0]
        descriptions = EFFECT_CONTRACTS[kind]["fields"]
        for name, schema in branch["properties"].items():
            if isinstance(schema, dict) and name in descriptions:
                schema.setdefault("description", descriptions[name])
    return {"oneOf": branches}


def character_patch() -> dict[str, Any]:
    attributes = obj({name: {"type": "integer", "minimum": 1, "maximum": 100} for name in ("STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU")}, minProperties=1)
    return obj({"name": TEXT, "occupation": TEXT, "age": {"type": "integer", "minimum": 15}, "gender": {"type": "string"}, "creation_method": TEXT, "attributes": attributes, "luck": {"type": "integer", "minimum": 0, "maximum": 100}, "skills": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0, "maximum": 100}}, "background": {"type": "object", "additionalProperties": {"type": "string"}}, "equipment": {"type": "array", "items": {"type": "string"}}, "weapons": {"type": "array", "items": {"type": "object"}}}, minProperties=1)


def complete_character() -> dict[str, Any]:
    patch = character_patch(); properties = dict(patch["properties"])
    properties["attributes"] = obj({name: {"type": "integer", "minimum": 1, "maximum": 100} for name in ("STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU")}, ["STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU"])
    properties["background"] = {"type": "object", "minProperties": 2, "additionalProperties": {"type": "string", "minLength": 1}}
    return obj(properties, ["name", "occupation", "attributes", "luck", "skills", "background", "equipment"])


def get_tool_schemas() -> list[dict[str, Any]]:
    catalog = obj({"kinds": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string", "enum": ["modules", "characters", "saves"]}}}, ["kinds"])
    setup = root([
        obj({"operation": literal("select"), "module": TEXT, "characters": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER}}, ["operation"], anyOf=[{"required": ["module"]}, {"required": ["characters"]}]),
        obj({"operation": literal("begin_character")}, ["operation"]),
        obj({"operation": literal("update_character"), "patch": character_patch()}, ["operation", "patch"]),
        obj({"operation": literal("finalize_character"), "character": complete_character(), "add_to_session": {"type": "boolean"}}, ["operation", "character", "add_to_session"]),
        obj({"operation": literal("start"), "module": TEXT, "characters": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER}}, ["operation"]),
    ])
    submit = obj({"operation": literal("submit"), "actions": {"type": "array", "minItems": 1, "items": action()}, "checks": {"type": "array", "minItems": 1, "items": check()}, "events": {"type": "array", "minItems": 1, "items": event()}, "rules_needed": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string", "enum": list(REQUESTABLE_RULES)}}}, ["operation", "actions"])
    continue_call = obj({"operation": literal("continue"), "gate_id": TEXT, "actions": {"type": "array", "minItems": 1, "items": action()}, "checks": {"type": "array", "minItems": 1, "items": check()}}, ["operation", "gate_id", "actions"])
    answers = obj({"action_outcomes": {"type": "object", "minProperties": 1, "additionalProperties": TEXT}, "effects": {"type": "array", "items": effect()}}, ["action_outcomes", "effects"])
    resolve = obj({"operation": literal("resolve"), "form_id": TEXT, "state_version": {"type": "integer", "minimum": 0}, "form_hash": TEXT, "answers": answers}, ["operation", "form_id", "state_version", "form_hash", "answers"])
    play = root([submit, continue_call, resolve])
    session = root([obj({"operation": literal("save"), "label": {"type": "string"}, "close": {"type": "boolean"}}, ["operation"]), obj({"operation": literal("resume"), "save_id": TEXT}, ["operation", "save_id"]), obj({"operation": literal("discard"), "confirm": literal(True)}, ["operation", "confirm"])])
    return [
        {"name": "coc_context_catalog", "description": "仅列出无剧透模组、角色或存档。玩家选择已明确时不要调用。", "parameters": catalog},
        {"name": "coc_context_setup", "description": "仅处理 preparing lifecycle：选择模组/角色、建卡和开局。必须提供 operation。", "parameters": setup},
        {"name": "coc_context_play", "description": "active lifecycle 的唯一游戏入口。submit/continue 只登记玩家语义；resolve 只能复制引擎专属表单并填写 answers。不得提交原始状态字段。", "parameters": play},
        {"name": "coc_context_session", "description": "只处理 save、resume、discard。resume 仅能从 idle lifecycle 执行。", "parameters": session},
    ]
