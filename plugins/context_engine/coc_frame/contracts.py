"""Single DeepSeek-compatible JSON Schema source for six v6 compiler tools."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from .coc_adapter import mechanic_result_domain
from .character_creation import character_concept_schema
from .rule_library import RULE_SOURCE_IDS
from .routing import REQUESTABLE_RULES
from .state_contract import EFFECT_CONTRACTS
from .trpg_kernel import intent_program_schema


TEXT = {"type": "string", "minLength": 1}
CHARACTER = {**TEXT, "description": "当前会话中的精确角色名。"}
MODULE_REFERENCE = {**TEXT, "description": "模组结构引用。优先精确复制 coc_context_catalog 返回的 modules[].id 或 modules[].setup_call；引擎也会把唯一完全相等的展示 title 确定性规范化为 canonical module_id，不进行模糊匹配。"}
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


def check() -> dict[str, Any]:
    purpose = {**TEXT, "description": "只写一个真正不确定、且其结果边界已由当前 guide、世界状态或规则支持的问题，并且只使用一个技能领域。优先承接玩家最近明确提出的单一未解决目标，不得把身份、动机、关系和其他秘密合并成一次检定。确定性拿取、无争议动作、明显感官事实和基本布局不建立检定；不得为了使行动值得掷骰而创造新线索、新事实或第二个问题。"}
    dice = {"type": "string", "pattern": "^[0-9]*[dD][0-9]+([+-][0-9]+)?$"}
    ability_ref = {"oneOf": [
        obj({"kind": literal("skill"), "id": {**TEXT, "description": "稳定技能 ID。模型只选择 ID；训练值、基础值和目标值均由引擎私有解析，不在 compile 阶段读取或讨论。"}}, ["kind", "id"]),
        obj({"kind": literal("attribute"), "id": {"type": "string", "enum": ["STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU"], "description": "八项属性的稳定 ID；引擎据此读取当前值。"}}, ["kind", "id"]),
    ], "description": "角色档案能力引用。模型只提交 kind/id，不提交 target。"}
    common = {
        "id": {**TEXT, "description": "本行动门内唯一且重试稳定的检定 ID；已有 ID 会复用冻结结果而不是重掷。"},
        "dice": {**dice, "description": "检定骰表达式；能力/对抗检定通常固定为 1d100。"},
        "character": CHARACTER,
        "trigger": {"type": "string", "enum": ["declared", "automatic"], "description": "declared 需要对应玩家 action；automatic 不要求角色另行声明。"},
        "purpose": purpose,
        "hidden": {"type": "boolean", "description": "可选；true 时仍结算并入账，但不生成玩家可见检定行。"},
    }
    stakes = obj({
        "success": {**TEXT, "description": "达到声明难度时允许的完整结果边界；只回答 action.intent 与 purpose，不得替角色追加下一项独立行动。开锁/开门不自动使角色跨过入口，发现不自动取得，抵达不自动进入内部。结果必须能从当前 guide、世界状态、规则或声明动作的直接机械结果得到，不得新造日期、身份、关系、物品或线索。大成功、极限、困难和普通成功均不得超出此边界。若成功是否造成永久破坏有意义，必须在掷骰前明确写入。"},
        "failure": {**TEXT, "description": "未达到声明难度时允许的普通失败边界；只表示没有解决 purpose，不得抹去无条件可见的基础事实，也不得把未发现异常写成对象确定正常。必须受同一已加载信息边界约束，不得在掷骰后扩大代价。"},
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
    push_stakes = obj({"failure": TEXT, "fumble": TEXT}, ["failure"], description="可选；默认省略。只有当前 guide、状态或规则明确支持一个具体且独立的孤注一掷失败后果时才填写，并在第一次掷骰前冻结；不得仅为提供 push 选项而临时创造后果。")
    ability = {**common, "kind": literal("ability"), "ability_ref": ability_ref, "difficulty": {"type": "string", "enum": ["normal", "hard", "extreme"], "description": "任务内在阻力对应的普通、困难或极难要求；不是角色能力值。"}, "adjudication_basis": basis, "development_context": obj({"kind": literal("standard")}, ["kind"], description="普通技能检定的成长语境；资格仍由引擎按骰点、奖励骰和后续决策推导。"), "bonus": {"type": "integer", "minimum": 1, "description": "奖励骰数量；存在时 modifier_reason 必填，且本检定不产生成长标记。"}, "penalty": {"type": "integer", "minimum": 1, "description": "惩罚骰数量；存在时 modifier_reason 必填。"}, "stakes": stakes, "push_stakes": push_stakes}
    effect = {**common, "kind": literal("effect")}
    ability_branch = obj(
        ability,
        ["id", "kind", "character", "ability_ref", "difficulty", "adjudication_basis", "development_context", "dice", "trigger", "purpose", "stakes"],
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
    opponent = {"oneOf": [
        obj({"kind": literal("character"), "character": CHARACTER, "ability_ref": ability_ref}, ["kind", "character", "ability_ref"]),
        obj({"kind": literal("npc"), "npc_id": TEXT, "label": TEXT, "ability": TEXT, "target": {"type": "integer", "minimum": 0, "maximum": 100}}, ["kind", "npc_id", "label", "ability", "target"]),
    ]}
    opposed = obj({**common, "kind": literal("opposed"), "ability_ref": ability_ref, "opponent": opponent, "adjudication_basis": basis, "development_context": obj({"kind": literal("opposed")}, ["kind"]), "bonus": {"type": "integer", "minimum": 1}, "penalty": {"type": "integer", "minimum": 1}, "stakes": stakes}, ["id", "kind", "character", "ability_ref", "opponent", "adjudication_basis", "development_context", "dice", "trigger", "purpose", "stakes"])
    effect_branch = obj({"id": TEXT, "kind": literal("effect"), "dice": dice, "actors": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER}, "trigger": {"type": "string", "enum": ["declared", "automatic"]}, "purpose": purpose, "hidden": {"type": "boolean"}}, ["id", "kind", "dice", "actors", "trigger", "purpose"])
    return {"oneOf": [ability_branch, opposed, effect_branch]}


def rule_options() -> dict[str, Any]:
    return obj({
        "sanity": obj({"mental_hardening": {"type": "boolean", "description": "是否开放精神固化可选规则；角色仍需满足条件并由玩家明确同意。"}, "multiple_checks": {"type": "boolean", "description": "是否开放多重理智检定；默认应为 false。"}}, ["mental_hardening", "multiple_checks"]),
        "luck_spending": {"type": "boolean", "description": "是否允许玩家在引擎提供合法选项时花费 Luck 调整失败检定。"},
    }, ["sanity", "luck_spending"])


def sanity_request() -> dict[str, Any]:
    expression = {"type": "string", "pattern": "^(0|[1-9][0-9]*|[0-9]*[dD][0-9]+([+-][0-9]+)?)$", "description": "SAN 损失表达式，如 0、1、1d6 或 1d10+2；由引擎掷骰。"}
    source = obj({"id": {**TEXT, "description": "跨遭遇稳定的 SAN 来源 ID，用于习惯恐惧累计。"}, "label": {**TEXT, "description": "玩家可见的 SAN 来源名称。"}}, ["id", "label"])
    loss = obj({"success": {**expression, "description": "SAN 检定成功时的损失表达式。"}, "failure": {**expression, "description": "SAN 检定失败时的损失表达式，也是该来源习惯上限和大失败最大损失的依据。"}}, ["success", "failure"])
    common = {
        "id": {**TEXT, "description": "本行动门内唯一且重试稳定的 SAN 请求 ID。"},
        "character": CHARACTER,
        "day_id": {**TEXT, "description": "模组内当前日期的稳定 ID；变化时引擎重置日初 SAN 与当日累计。"},
        "bout_mode": {"type": "string", "enum": ["real_time", "summary"], "description": "real_time 逐时间片处理疯狂发作与控制权；summary 用总结式表现，不建立实时控制门。"},
        "reason": {**TEXT, "description": "角色本次为何实际感知到该 SAN 来源；不能替代 source.id。"},
    }
    checked = obj({**common, "kind": literal("check"), "source": source, "loss": loss}, ["kind", "id", "character", "source", "loss", "day_id", "bout_mode", "reason"])
    component = obj({"source": source, "loss": loss}, ["source", "loss"], description="一个独立组成威胁及其成功/失败损失。")
    multiple = obj({**common, "kind": literal("check"), "components": {"type": "array", "minItems": 2, "items": component, "description": "至少两个 source.id 互不相同的组成威胁。"}}, ["kind", "id", "character", "components", "day_id", "bout_mode", "reason"], description="仅当 setup.rule_options.sanity.multiple_checks=true 时使用；引擎为每个组成威胁独立执行 SAN 检定和损失计算，再采用最高的实际 SAN 损失。")
    direct = obj({**common, "kind": literal("direct_loss"), "source": source, "loss": expression}, ["kind", "id", "character", "source", "loss", "day_id", "bout_mode", "reason"])
    return {"oneOf": [checked, multiple, direct]}


def _without_properties(schema: dict[str, Any], names: set[str]) -> dict[str, Any]:
    value = deepcopy(schema)
    value["properties"] = {key: row for key, row in value.get("properties", {}).items() if key not in names}
    value["required"] = [key for key in value.get("required", []) if key not in names]
    return value


def mechanic() -> dict[str, Any]:
    """CoC-specific mechanic payload embedded in the generic Intent IR."""

    deterministic = obj(
        {"kind": literal("deterministic")},
        ["kind"],
        description="确定性即时动作；transitions 只能使用 completed 或 blocked，正常完成必须写 completed。",
    )
    ruling = obj(
        {
            "kind": literal("keeper_ruling"),
            "question": {
                **TEXT,
                "maxLength": 240,
                "description": "只能由当前 guide/state 回答的一个有限语义问题；引擎不解释其自然语言。",
            },
            "result_codes": {
                "type": "array",
                "minItems": 2,
                "maxItems": 5,
                "uniqueItems": True,
                "items": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,31}$"},
                "description": "Keeper 在 Form v11 中只能选择其中一个结果码。",
            },
        },
        ["kind", "question", "result_codes"],
    )

    branches = check()["oneOf"]
    full_ability = _without_properties(branches[0], {"id", "character", "trigger"})
    ability = obj(
        {
            "kind": literal("ability_check"),
            "ability_ref": full_ability["properties"]["ability_ref"],
            "difficulty": {
                "type": "string",
                "enum": ["normal", "hard", "extreme"],
                "description": "可选；仅当前规则或明确客观阻力要求非普通难度时填写。省略固定为 normal。",
            },
            "hidden": full_ability["properties"]["hidden"],
            "bonus": full_ability["properties"]["bonus"],
            "penalty": full_ability["properties"]["penalty"],
            "push_stakes": {
                **full_ability["properties"]["push_stakes"],
                "description": "可选；仅当前 guide/state 已明确一个独立孤注一掷失败后果时填写。普通检定省略。",
            },
        },
        ["kind", "ability_ref"],
        description="最小 CoC 能力检定引用。玩家点名适用技能时直接引用；玩家只描述行动方法时，模型在结果确有意义的不确定性且存在唯一直接匹配能力时选择一个最贴近的 ability_ref。引擎固定使用 1d100、step.intent 作为单一目的、普通难度和通用成功/失败边界，并解析训练值或基础值。模型不得枚举候选技能，也不得在 compile 中撰写 purpose、stakes、adjudication_basis、target、dice 或 development_context。transitions 使用 success/failure；fumble 可选，省略时沿 failure。",
    )
    opposed = _without_properties(branches[1], {"id", "character", "trigger"})
    opposed["properties"]["kind"] = literal("opposed_check")
    opposed["description"] = "CoC 对抗检定；玩家可以明确点名能力，也可以只描述行动方法，由模型在存在唯一直接匹配能力且确有对抗时选择该能力。不得枚举候选技能或从期望结果反推能力。transitions 使用 success/failure；fumble 可选，省略时自动沿 failure 端点。"
    effect_roll = _without_properties(branches[2], {"id", "actors", "trigger"})
    effect_roll["properties"]["kind"] = literal("effect_roll")
    effect_roll["description"] = "效果骰；transitions 只能使用 completed。"

    sanity_branches: list[dict[str, Any]] = []
    for branch in sanity_request()["oneOf"]:
        payload = _without_properties(branch, {"id", "character"})
        sanity_branches.append(payload)
    sanity = obj(
        {
            "kind": literal("sanity"),
            "request": {"oneOf": sanity_branches},
        },
        ["kind", "request"],
        description="独立 SAN 流程；transitions 只能使用 completed。",
    )
    return {
        "oneOf": [deterministic, ruling, ability, opposed, effect_roll, sanity],
        "description": "可选；省略等价于 deterministic。显式点名适用技能时直接引用；未点名时，模型依据行动语义和当前阻力最多选择一个唯一直接匹配的能力。结果没有意义的不确定性时使用 deterministic；无法确定唯一能力时要求玩家补充方法，不枚举候选技能。条件后续只能使用自身 source_fragment 授权的行动，但可由模型为该行动独立选择唯一匹配 mechanic。检定只在步骤实际激活后由引擎掷骰；引擎不以关键词判断技能。",
    }


def effect_template() -> dict[str, Any]:
    """A durable effect template bound to one IR step result code."""

    return obj(
        {
            "when": {
                **TEXT,
                "maxLength": 64,
                "description": "本步骤的一个合法结果码；只有该结果实际生效时才锁定 effect。",
            },
            "effect": effect(),
        },
        ["when", "effect"],
    )


def narration() -> dict[str, Any]:
    scene_scope = obj({"kind": literal("scene"), "scene_id": TEXT}, ["kind", "scene_id"])
    transit_scope = obj({"kind": literal("transit"), "origin_scene_id": TEXT, "destination_scene_id": TEXT}, ["kind", "origin_scene_id", "destination_scene_id"])
    segment = obj(
        {"kind": literal("outcome_ref"), "step_id": TEXT},
        ["kind", "step_id"],
        description="在此位置插入该步骤唯一权威 step_outcome；每个已执行步骤必须且只能引用一次。共享环境、动作衔接和 NPC 即时回应直接写入相应 step_outcome，不另写重复 prose。",
    )
    block = obj({
        "scope": {"oneOf": [scene_scope, transit_scope]},
        "characters": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER},
        "segments": {"type": "array", "minItems": 1, "items": segment, "description": "连续叙事的步骤顺序；精确包含本 block 所有执行步骤的 outcome_ref，不接受自由 prose。"},
    }, ["scope", "characters", "segments"])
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
        obj({"kind": literal("skill_mark_change"), "character": CHARACTER, "skill_id": TEXT, "marked": {"type": "boolean"}}, ["kind", "character", "skill_id", "marked"], description="引擎生成的成长标记；模型只能从 locked_effects 原样复制。"),
        obj({"kind": literal("sanity_state_change"), "character": CHARACTER, "stats": obj({"san": {"type": "integer", "minimum": 0}}, ["san"]), "sanity": {"type": "object"}, "conditions": delta()}, ["kind", "character", "stats", "sanity"], description="引擎生成的 SAN 原子状态；模型只能从 locked_effects 原样复制。"),
        obj({"kind": literal("sanity_option_change"), "character": CHARACTER, "mental_hardening": literal(True)}, ["kind", "character", "mental_hardening"], description="仅在启用可选规则、角色满足条件且玩家明确同意时激活精神固化。"),
        obj({"kind": literal("scene_record_change"), "scene_id": TEXT, "phase": {"type": "string", "enum": ["exploration", "combat", "sanity", "chase", "healing", "endgame"]}, "summary": {"type": "string"}, "npc_ids": delta(), "rule_bundle_ids": delta()}, ["kind", "scene_id"], minProperties=3),
        obj({"kind": literal("eligibility_change"), "character": CHARACTER, "can_act": {"type": "boolean"}, "controller": {"type": "string", "enum": ["player", "keeper", "none"]}, "reason": {"type": "string"}, "restore_at_tick": {"type": ["integer", "null"]}}, ["kind", "character", "can_act"]),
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
    """Return the six phase-specific v6 public tools."""

    catalog = obj(
        {
            "kinds": {
                "type": "array",
                "minItems": 1,
                "uniqueItems": True,
                "items": {"type": "string", "enum": ["modules", "characters", "saves"]},
            }
        },
        ["kinds"],
    )
    concept_ref = {"$ref": "#/$defs/character_concept_assessment"}
    setup = root(
        [
            obj(
                {
                    "operation": literal("select"),
                    "module": MODULE_REFERENCE,
                    "characters": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER},
                    "rule_options": rule_options(),
                },
                ["operation"],
                anyOf=[{"required": ["module"]}, {"required": ["characters"]}, {"required": ["rule_options"]}],
            ),
            obj(
                {"operation": literal("begin_character"), "patch": character_patch(), "concept_assessment": concept_ref},
                ["operation"],
                dependentRequired={"patch": ["concept_assessment"]},
            ),
            obj(
                {"operation": literal("update_character"), "patch": character_patch(), "concept_assessment": concept_ref},
                ["operation", "patch", "concept_assessment"],
            ),
            obj(
                {"operation": literal("finalize_character"), "character": complete_character(), "concept_assessment": concept_ref, "add_to_session": {"type": "boolean"}},
                ["operation", "character", "concept_assessment", "add_to_session"],
            ),
            obj(
                {
                    "operation": literal("start"),
                    "module": MODULE_REFERENCE,
                    "characters": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER},
                    "rule_options": rule_options(),
                    "opening": obj(
                        {
                            "hook_id": TEXT,
                            "character_motives": {
                                "type": "object",
                                "minProperties": 1,
                                "additionalProperties": {**TEXT, "maxLength": 240},
                            },
                        },
                        ["hook_id", "character_motives"],
                    ),
                },
                ["operation"],
            ),
        ]
    )
    setup["$defs"] = {"character_concept_assessment": character_concept_schema()}

    program = intent_program_schema(mechanic(), effect_template(), event(), list(REQUESTABLE_RULES))
    # One shared definition keeps the provider-visible compiler contract small.
    # compile, continue, and revise all reference this exact schema instead of
    # serializing three independent copies that can drift or waste prompt tokens.
    program_ref = {"$ref": "#/$defs/intent_program"}
    programs = {"type": "array", "minItems": 1, "items": program_ref}
    compile_call = obj({"operation": literal("compile"), "programs": programs}, ["operation", "programs"])
    continue_call = obj({"operation": literal("continue"), "gate_id": TEXT, "programs": programs}, ["operation", "gate_id", "programs"])
    advance = obj({"operation": literal("advance"), "continuation_token": TEXT}, ["operation", "continuation_token"])
    decision = {
        "oneOf": [
            obj({"check_id": TEXT, "choice": literal("accept")}, ["check_id", "choice"]),
            obj(
                {"check_id": TEXT, "choice": literal("spend_luck"), "desired_level": {"type": "string", "enum": ["normal", "hard", "extreme"]}},
                ["check_id", "choice", "desired_level"],
            ),
            obj({"check_id": TEXT, "choice": literal("push"), "approach": TEXT}, ["check_id", "choice", "approach"]),
        ]
    }
    decide = obj(
        {
            "operation": literal("decide"),
            "gate_id": TEXT,
            "decisions": {"type": "array", "minItems": 1, "items": decision},
        },
        ["operation", "gate_id", "decisions"],
    )
    revise = obj(
        {
            "operation": literal("revise"),
            "program_id": TEXT,
            "command": {"type": "string", "enum": ["skip", "cancel", "replace"]},
            "replacement": program_ref,
        },
        ["operation", "program_id", "command"],
        allOf=[
            {
                "if": {"properties": {"command": {"enum": ["replace"]}}},
                "then": {"required": ["replacement"]},
                "else": {"not": {"required": ["replacement"]}},
            }
        ],
    )
    develop = obj(
        {
            "operation": literal("develop"),
            "development_id": TEXT,
            "characters": {"type": "array", "minItems": 1, "uniqueItems": True, "items": CHARACTER},
            "recover_luck": {"type": "boolean"},
        },
        ["operation", "development_id", "characters", "recover_luck"],
    )
    turn = root([compile_call, continue_call, advance, decide, revise, develop])
    turn["$defs"] = {"intent_program": program}

    sanity_response = obj({"involuntary_action": TEXT, "bout_manifestation": TEXT}, minProperties=1)
    answers = obj(
        {
            "step_results": {"type": "object", "minProperties": 1, "additionalProperties": TEXT},
            "step_outcomes": {"type": "object", "minProperties": 1, "additionalProperties": TEXT},
            "sanity_responses": {"type": "object", "additionalProperties": sanity_response},
            "effects": {"type": "array", "items": effect()},
            "narration": narration(),
        },
        ["step_results", "step_outcomes", "sanity_responses", "effects", "narration"],
    )
    resolve = obj(
        {"form_id": TEXT, "state_version": {"type": "integer", "minimum": 0}, "form_hash": TEXT, "answers": answers},
        ["form_id", "state_version", "form_hash", "answers"],
    )
    rules = obj(
        {
            "source_id": {"type": "string", "enum": list(RULE_SOURCE_IDS)},
            "query": {"type": "string", "minLength": 2, "maxLength": 200},
        },
        ["source_id", "query"],
    )
    session = root(
        [
            obj({"operation": literal("save"), "label": {"type": "string"}, "close": {"type": "boolean"}}, ["operation"]),
            obj({"operation": literal("resume"), "save_id": TEXT}, ["operation", "save_id"]),
            obj({"operation": literal("discard"), "confirm": literal(True)}, ["operation", "confirm"]),
        ]
    )
    return [
        {"name": "coc_context_catalog", "description": "idle 时列出无剧透模组、角色或存档。泛化开局请求必须一次查询 modules、characters、saves；玩家明确只问某类时才查询子集。", "parameters": catalog},
        {"name": "coc_context_setup", "description": "处理 idle/preparing 的选择、建卡与开局；严格执行 next_step。", "parameters": setup},
        {"name": "coc_context_turn", "description": "编译和管理有限 Intent Program：compile/continue/advance/decide/revise/develop。", "parameters": turn},
        {"name": "coc_context_resolve", "description": "只填写引擎签发的 Form v11；步骤结果、效果和叙事原子提交。", "parameters": resolve},
        {"name": "coc_context_rules", "description": "按稳定 source_id 只读查询一项详细规则，不修改世界状态。", "parameters": rules},
        {"name": "coc_context_session", "description": "处理 save、resume、discard；save.close=true 表示保存后关闭当前活动局。", "parameters": session},
    ]
