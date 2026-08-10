"""Single DeepSeek-compatible JSON Schema source for the four v5 tools."""
from __future__ import annotations

from typing import Any

from .routing import REQUESTABLE_RULES
from .state_contract import EFFECT_CONTRACTS


TEXT = {"type": "string", "minLength": 1}
CHARACTER = {**TEXT, "description": "当前会话中的精确角色名。"}
STRING_ARRAY = {"type": "array", "uniqueItems": True, "items": TEXT}
OMIT_EMPTY = "可选字段；仅在至少有一项时发送。没有内容时必须完全省略该字段，不得发送空数组 []。"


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


def disclosure() -> dict[str, Any]:
    """Exact player-knowledge boundary for an objective world fact."""
    return {"oneOf": [
        obj({"scope": literal("keeper_only")}, ["scope"]),
        obj({"scope": literal("all_characters")}, ["scope"]),
        obj({"scope": literal("characters"), "character_ids": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER}}, ["scope", "character_ids"]),
    ]}


def action() -> dict[str, Any]:
    spoken = {"type": "string", "description": "仅填写玩家实际说出的 PC 台词；没有则省略。"}
    intent = {**TEXT, "description": "按玩家原始声明的粒度记录唯一意图，不得用 guide 隐藏内容扩写，也不得自动追加下一步动作。开锁/开门不等于跨过入口，发现不等于取得，抵达地点不等于进入内部；只有玩家原话明确包含后续动作时才一并记录。"}
    return {"oneOf": [
        obj({"character": CHARACTER, "kind": literal("act"), "intent": intent, "spoken": spoken}, ["character", "kind", "intent"]),
        obj({"character": CHARACTER, "kind": literal("pass"), "spoken": spoken}, ["character", "kind"]),
        obj({"character": CHARACTER, "kind": literal("travel"), "intent": intent, "spoken": spoken, "travel": obj({"to": {**TEXT, "description": "目标场景 guide 文件名。"}, "required_ticks": {"type": "integer", "minimum": 2, "description": "仅在计时旅行需要多个时间片时填写。"}}, ["to"])}, ["character", "kind", "intent", "travel"]),
    ]}


def check() -> dict[str, Any]:
    purpose = {**TEXT, "description": "只写一个真正不确定、且其结果边界已由当前 guide、世界状态或规则支持的问题，并且只使用一个技能领域。确定性拿取、无争议动作、明显感官事实和基本布局不建立检定；不得为了使行动值得掷骰而创造新线索、新事实或第二个问题。"}
    common = {"id": TEXT, "dice": {"type": "string", "pattern": "^[0-9]*[dD][0-9]+([+-][0-9]+)?$"}, "actors": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER}, "trigger": {"type": "string", "enum": ["declared", "automatic"]}, "purpose": purpose, "hidden": {"type": "boolean"}}
    stakes = obj({
        "success": {**TEXT, "description": "达到声明难度时允许的完整结果边界；只回答 action.intent 与 purpose，不得替角色追加下一步动作。开锁/开门不自动使角色跨过入口，发现不自动取得，抵达不自动进入内部。结果必须能从当前 guide、世界状态、规则或声明动作的直接机械结果得到，不得新造日期、身份、关系、物品或线索。大成功、极限、困难和普通成功均不得超出此边界。若成功是否造成永久破坏有意义，必须在掷骰前明确写入。"},
        "failure": {**TEXT, "description": "未达到声明难度时允许的普通失败边界；必须受同一已加载信息边界约束，不得在掷骰后扩大代价。"},
        "fumble": {**TEXT, "description": "可选；仅当大失败确有不同且已预先确定的后果时填写。省略时大失败沿用 failure。"},
    }, ["success", "failure"])
    basis = obj({
        "ability_reason": {
            **TEXT,
            "maxLength": 160,
            "description": "用当前行动方法和能力职责说明该能力为何能直接回答 purpose；不得仅写角色擅长或数值较高。",
        },
        "difficulty_reason": {
            **TEXT,
            "maxLength": 200,
            "description": "引用当前任务、guide、状态或规则中的具体阻力，并说明该阻力为何对应声明的 difficulty；不得只写‘典型/常规挑战’，也不得使用紧张感、模组路线或期望结果作为依据。",
        },
        "modifier_reason": {
            **TEXT,
            "maxLength": 160,
            "description": "仅在填写 bonus 或 penalty 时说明当前工具、方法、协助、伤势或环境为何产生该临时修正；没有修正时省略。",
        },
    }, ["ability_reason", "difficulty_reason"])
    ability_name = {**TEXT, "description": "能直接回答 purpose 的唯一能力或属性名；不得因为数值更高而改用只负责观察、但不能解释专业含义的技能。"}
    ability = {**common, "kind": literal("ability"), "ability": ability_name, "target": {"type": "integer", "minimum": 0, "maximum": 100, "description": "角色当前该项能力或属性的精确值。"}, "difficulty": {"type": "string", "enum": ["normal", "hard", "extreme"], "description": "任务本身内在阻力对应的难度：普通、困难或极难。不得为了制造紧张感、保护模组路线或补偿奖惩骰而改变；情境有利/不利只写 bonus/penalty。"}, "adjudication_basis": basis, "bonus": {"type": "integer", "minimum": 1, "description": "可选；仅表示工具、方法、协助或环境带来的奖励骰数量。没有奖励骰时完全省略。"}, "penalty": {"type": "integer", "minimum": 1, "description": "可选；仅表示工具、方法、伤势或环境带来的惩罚骰数量。没有惩罚骰时完全省略。"}, "stakes": stakes}
    effect = {**common, "kind": literal("effect")}
    ability_branch = obj(
        ability,
        ["id", "kind", "ability", "target", "difficulty", "adjudication_basis", "dice", "actors", "trigger", "purpose", "stakes"],
        allOf=[
            {
                "if": {"anyOf": [{"required": ["bonus"]}, {"required": ["penalty"]}]},
                "then": {"properties": {"adjudication_basis": {"required": ["modifier_reason"]}}},
            },
            {
                "if": {"not": {"anyOf": [{"required": ["bonus"]}, {"required": ["penalty"]}]}},
                "then": {
                    "properties": {
                        "adjudication_basis": {"not": {"required": ["modifier_reason"]}},
                    },
                },
            },
        ],
    )
    return {"oneOf": [ability_branch, obj(effect, ["id", "kind", "dice", "actors", "trigger", "purpose"])]}


def effect_commitment() -> dict[str, Any]:
    """A model-declared durable effect trigger, frozen before resolution.

    The engine deliberately does not infer these triggers from natural-language
    intents or stake text.  The Keeper declares the semantic link once and the
    form later locks only the effects whose trigger actually applies.
    """
    action_trigger = obj({
        "kind": literal("action"),
        "character": CHARACTER,
    }, ["kind", "character"])
    check_trigger = obj({
        "kind": literal("check_stake"),
        "check_id": TEXT,
        "stake": {"type": "string", "enum": ["success", "failure", "fumble"]},
    }, ["kind", "check_id", "stake"])
    return obj({
        "trigger": {
            "oneOf": [action_trigger, check_trigger],
            "description": "action 表示该角色声明中不依赖骰点的确定性持久变化；check_stake 表示只在指定检定实际采用该 stake 时发生。任何场景内位置变化都必须用 whereabouts_change/repositioned 绑定，不能只写进 outcome。travel 的 arrived/blocked/traveling 不得在这里提前声明，必须等待目的地上下文并从 resolution form 的 required_effect_slots 选择。",
        },
        "effect": effect(),
    }, ["trigger", "effect"])


def narration() -> dict[str, Any]:
    scene_scope = obj({"kind": literal("scene"), "scene_id": TEXT}, ["kind", "scene_id"])
    transit_scope = obj({"kind": literal("transit"), "origin_scene_id": TEXT, "destination_scene_id": TEXT}, ["kind", "origin_scene_id", "destination_scene_id"])
    block = obj({
        "scope": {"oneOf": [scene_scope, transit_scope]},
        "characters": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER},
        "lead_in": {
            **TEXT,
            "maxLength": 500,
            "description": "可选的瞬时感官或动作衔接，只在确有内容时填写；不得复述 action_outcomes，也不得引入持久损坏、取得、位置、事实或机械变化。最终结果由引擎唯一追加。",
        },
    }, ["scope", "characters"])
    return obj({
        "blocks": {"type": "array", "minItems": 1, "items": block},
        "closing_mode": {"type": "string", "enum": ["ask_actions", "none"], "description": "ask_actions 由引擎按当前可行动角色生成提问；none 不追加提问。"},
    }, ["blocks", "closing_mode"])


def event() -> dict[str, Any]:
    return obj({"type": TEXT, "scope": scope(), "response_required": {"type": "boolean"}}, ["type", "scope"])


def effect() -> dict[str, Any]:
    operation = {"type": "string", "enum": ["upsert", "remove"]}
    holder = obj({"type": {"type": "string", "enum": ["character", "scene"]}, "id": TEXT}, ["type", "id"])
    branches = [
        obj({"kind": literal("keeper_ruling"), "character": CHARACTER, "basis": TEXT, "result": TEXT, "ability": obj({"name": TEXT, "value": {"type": "integer"}}, ["name"])}, ["kind", "character", "basis", "result"], description="仅记录真正影响行动可能性的非骰裁定。普通确定性行动、仅仅没有掷骰、或重复检定结果都不得使用。"),
        obj({"kind": literal("whereabouts_change"), "character": CHARACTER, "status": literal("arrived"), "scene_id": TEXT, "position_note": TEXT}, ["kind", "character", "status", "scene_id", "position_note"]),
        obj({"kind": literal("whereabouts_change"), "character": CHARACTER, "status": literal("blocked"), "position_note": TEXT, "basis": TEXT}, ["kind", "character", "status", "position_note", "basis"]),
        obj({"kind": literal("whereabouts_change"), "character": CHARACTER, "status": literal("traveling"), "destination_scene_id": TEXT, "position_note": TEXT}, ["kind", "character", "status", "destination_scene_id", "position_note"]),
        obj({"kind": literal("whereabouts_change"), "character": CHARACTER, "status": literal("repositioned"), "scene_id": TEXT, "position_note": TEXT}, ["kind", "character", "status", "scene_id", "position_note"]),
        obj({"kind": literal("world_fact_change"), "operation": operation, "fact_id": TEXT, "statement": TEXT, "subject_refs": {"type": "array", "items": reference()}, "disclosure": disclosure()}, ["kind", "operation", "fact_id"], allOf=[{"if": {"properties": {"operation": {"const": "upsert"}}}, "then": {"required": ["statement", "disclosure"]}}]),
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
        for name, original_schema in list(branch["properties"].items()):
            # TEXT and other small schema fragments are reused while building the
            # public contract.  Copy before adding field-specific help so one
            # effect description cannot leak into unrelated tool fields.
            schema = dict(original_schema) if isinstance(original_schema, dict) else original_schema
            branch["properties"][name] = schema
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
    submit = obj({
        "operation": literal("submit"),
        "actions": {"type": "array", "minItems": 1, "items": action(), "description": "本次玩家明确声明的一个或多个角色行动。"},
        "checks": {"type": "array", "minItems": 1, "items": check(), "description": OMIT_EMPTY + " 一旦 Keeper 决定需要检定，必须与对应 action 放在本次 submit；不得等待 resolution form。"},
        "events": {"type": "array", "minItems": 1, "items": event(), "description": OMIT_EMPTY + " 只用于确实存在且具有结构化影响范围的剧情事件；不得用于包装互不依赖的角色行动。"},
        "rules_needed": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string", "enum": list(REQUESTABLE_RULES)}, "description": OMIT_EMPTY + " 只请求当前 route 尚未稳定加载但本次确实需要的规则包。"},
        "effect_commitments": {"type": "array", "minItems": 1, "items": effect_commitment(), "description": OMIT_EMPTY + " 只声明本轮已经能够确定的持久状态语义：明确拿取等确定变化绑定 action；检定 stake 中预先声明的持久后果绑定 check_stake。travel 的 arrived/blocked/traveling 永远不在这里填写，必须等目的地 guide 加载后从表单 required_effect_slots 选择。位置只记录空间锚点，门锁、照明、损坏等可变环境状态只写 world_fact_change，不得在 position_note 双写。引擎不从自然语言推断。"},
    }, ["operation", "actions"])
    continue_call = obj({
        "operation": literal("continue"),
        "gate_id": TEXT,
        "actions": {"type": "array", "minItems": 1, "items": action(), "description": "只填写 waiting_for 中本次新声明角色的行动；工具模板中的 [] 是待填写占位符，填好前不得调用。"},
        "checks": {"type": "array", "minItems": 1, "items": check(), "description": OMIT_EMPTY + " 只能包含这些新 actions 对应的检定。"},
        "effect_commitments": {"type": "array", "minItems": 1, "items": effect_commitment(), "description": OMIT_EMPTY + " 只能绑定本次新增 action 或 check；确定性持久变化绑定 action，stake 的持久后果绑定 check_stake。travel 的 arrived/blocked/traveling 不得提前绑定。"},
    }, ["operation", "gate_id", "actions"])
    answers = obj({"action_outcomes": {"type": "object", "minProperties": 1, "additionalProperties": TEXT}, "effects": {"type": "array", "items": effect(), "description": "必填数组；必须保留表单预填的 locked_effects。只有模板本身为空且没有其他状态变化时发送 []；这是空可选字段省略规则的唯一数组例外。"}, "narration": narration()}, ["action_outcomes", "effects", "narration"])
    resolve = obj({"operation": literal("resolve"), "form_id": TEXT, "state_version": {"type": "integer", "minimum": 0}, "form_hash": TEXT, "answers": answers}, ["operation", "form_id", "state_version", "form_hash", "answers"])
    play = root([submit, continue_call, resolve])
    session = root([obj({"operation": literal("save"), "label": {"type": "string"}, "close": {"type": "boolean"}}, ["operation"]), obj({"operation": literal("resume"), "save_id": TEXT}, ["operation", "save_id"]), obj({"operation": literal("discard"), "confirm": literal(True)}, ["operation", "confirm"])])
    return [
        {"name": "coc_context_catalog", "description": "仅列出无剧透模组、角色或存档。玩家选择已明确时不要调用。", "parameters": catalog},
        {"name": "coc_context_setup", "description": "仅处理 preparing lifecycle：选择模组/角色、建卡和开局。必须提供 operation。", "parameters": setup},
        {"name": "coc_context_play", "description": "active lifecycle 的唯一游戏入口。同一玩家消息只能成功 submit/continue 一次。可选字段无内容时必须省略，不能发送 []。检定与 effect_commitments 在首次提交时确定；引擎据此锁定适用 stake 和持久效果。ready_to_resolve 后必须逐字段复制 next_call.arguments；narration block 仅可增加可选 lead_in，结果由引擎从 action_outcomes 唯一合成。", "parameters": play},
        {"name": "coc_context_session", "description": "只处理 save、resume、discard。resume 仅能从 idle lifecycle 执行。", "parameters": session},
    ]
