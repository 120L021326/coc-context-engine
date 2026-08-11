"""Canonical semantic dictionary for schema v6, Intent IR v1, and Form v11."""
from __future__ import annotations

from typing import Any


def field(
    path: str,
    meaning: str,
    *,
    written_by: str = "engine",
    model_writable: bool = False,
    changed_through: str | None = None,
    invariant: str = "只能通过签发的阶段工具或 Form v11 改变",
    example: Any = None,
    common_error: str = "直接编辑状态快照，或把相邻职责写入本字段",
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "field": path,
        "meaning": meaning,
        "written_by": written_by,
        "model_writable": model_writable,
        "missing": "缺失表示当前不适用；只有 schema 明确允许时才使用 null",
        "boundary": "本字段是其语义的唯一来源，不得用近义字段重复表达",
        "invariant": invariant,
        "example": example if example is not None else "遵循公开 JSON Schema 与当前签发表单",
        "common_error": common_error,
    }
    if changed_through:
        row["changed_through"] = changed_through
    return row


FIELD_DICTIONARY: list[dict[str, Any]] = [
    field("schema_version", "持久状态格式版本，固定为整数 6。", invariant="模型不得修改", example=6),
    field("state_version", "每次成功事务提交后递增的乐观锁版本。", invariant="resolve 必须回传签发表单中的版本", example=12),
    field("lifecycle_state", "唯一生命周期：idle、preparing 或 active。", example="active"),
    field("setup", "仅 preparing 时存在的选择、建卡草稿与对话游标。"),
    field("world", "仅 active 时存在的完整当前世界快照；模型只读。"),
    field("event_cursor", "快照已包含的最后事件序号。"),
    field("world.module_id", "当前 guide 目录的稳定模组 ID。"),
    field("world.characters", "本局 PC 精确名称集合；单角色是集合大小为一。"),
    field("world.character_whereabouts", "每名 PC 的场景锚点、局部位置或计时旅行的唯一来源。", changed_through="whereabouts_change"),
    field("world.character_whereabouts.*.status", "互斥为 at_scene 或 traveling。"),
    field("world.character_whereabouts.*.scene_id", "at_scene 时的场景 guide ID，不表示已进入建筑内部。"),
    field("world.character_whereabouts.*.position_note", "纯空间锚点；门锁、损坏等环境状态属于 world_facts。"),
    field("world.character_whereabouts.*.origin_scene_id", "traveling 时的来源场景。"),
    field("world.character_whereabouts.*.destination_scene_id", "traveling 时的目的场景。"),
    field("world.character_whereabouts.*.progress_ticks", "已经完成的旅行时间片。"),
    field("world.character_whereabouts.*.required_ticks", "抵达所需的总时间片，必须大于 progress_ticks。"),
    field("world.scene_records", "访问过或当前引用场景的唯一运行记录。", changed_through="scene_record_change"),
    field("world.scene_records.*.status", "active 表示 Route 必须加载；inactive 表示仅保留摘要。"),
    field("world.scene_records.*.phase", "exploration、combat、sanity、chase、healing 或 endgame。"),
    field("world.scene_records.*.npc_ids", "当前场景 NPC 稳定 ID。"),
    field("world.scene_records.*.summary", "该场景唯一当前摘要，不保存完整历史。"),
    field("world.scene_records.*.rule_bundle_ids", "该场景稳定需要的短规则包 ID。"),
    field("world.world_facts", "Keeper 视角下当前成立的客观事实。", changed_through="world_fact_change"),
    field("world.world_facts.*.statement", "客观事实的完整当前陈述。"),
    field("world.world_facts.*.subject_refs", "事实涉及的结构引用。"),
    field("world.world_facts.*.disclosure", "keeper_only、all_characters 或精确角色范围。"),
    field("world.world_facts.*.source_event_id", "最后建立或替换事实的事件 ID。"),
    field("world.character_beliefs", "按角色隔离的相信、怀疑或否认；不改变客观事实。", changed_through="character_belief_change"),
    field("world.entity_relationships", "实体之间当前有效的有方向关系。", changed_through="relationship_change"),
    field("world.open_story_threads", "尚未解决、会影响后续上下文选择的剧情问题。", changed_through="story_thread_change"),
    field("world.item_placements", "重要物品当前位置的唯一来源；发现不等于取得。", changed_through="item_placement_change"),
    field("world.character_mechanics", "HP、SAN、MP、Luck、属性、技能、状态与机械备注。"),
    field("world.character_mechanics.*.stats", "当前 hp、san、mp、luck。", changed_through="mechanical_change"),
    field("world.character_mechanics.*.attributes", "八项属性的当前永久值。"),
    field("world.character_mechanics.*.skills", "以稳定 ID 为键的技能值与成长标记。"),
    field("world.character_mechanics.*.sanity", "日损失、习惯恐惧、疯狂和精神固化状态。", changed_through="sanity_state_change"),
    field("world.rule_options", "开局冻结的 SAN 与幸运可选规则。"),
    field("world.action_eligibility", "PC 当前能否声明行动以及控制者。", changed_through="eligibility_change"),
    field("world.action_eligibility.*.can_act", "角色当前是否可行动。"),
    field("world.action_eligibility.*.controller", "player、keeper 或 none；非 player 不占玩家声明门。"),
    field("world.action_eligibility.*.reason", "不能行动或控制权改变的机械原因。"),
    field("world.action_eligibility.*.restore_at_tick", "可选自动恢复 tick。"),
    field("world.global_clock", "战斗、追逐与明确倒计时的唯一全局时钟。"),
    field("world.global_clock.tick", "完整全局行动门结算次数。"),
    field("world.global_clock.countdowns", "活动倒计时记录。", changed_through="clock_change"),
    field("world.intent_programs", "已编译但尚未完全结束的 Intent Program。"),
    field("world.intent_programs.*.ir_version", "Intent IR 版本，固定为 1。", example=1),
    field("world.intent_programs.*.program_id", "引擎生成的活动程序 ID。"),
    field("world.intent_programs.*.character", "该程序唯一拥有者的精确 PC 名。"),
    field("world.intent_programs.*.source_turn", "授权该程序的真实玩家回合。"),
    field("world.intent_programs.*.status", "ready、running、paused、completed 或 cancelled。"),
    field("world.intent_programs.*.entry_step_id", "程序唯一入口步骤。"),
    field("world.intent_programs.*.current_step_id", "下一待执行步骤；结束时为空。"),
    field("world.intent_programs.*.steps", "以 step_id 为键的有限 DAG 步骤表。"),
    field("world.intent_programs.*.steps.*.kind", "act、travel 或 pass。", written_by="model", model_writable=True, changed_through="coc_context_turn.compile"),
    field("world.intent_programs.*.steps.*.intent", "本步骤完整即时意图的开放文本。", written_by="model", model_writable=True, changed_through="coc_context_turn.compile"),
    field("world.intent_programs.*.steps.*.source_fragment", "玩家授权本步骤的原话片段；不得补写未声明决定。", written_by="model", model_writable=True, changed_through="coc_context_turn.compile"),
    field("world.intent_programs.*.steps.*.spoken", "仅玩家真实说出的 PC 台词；没有则省略。", written_by="model", model_writable=True),
    field("world.intent_programs.*.steps.*.mechanics", "本步骤唯一机械定义，由 CoC 适配器解释。", written_by="model", model_writable=True),
    field("world.intent_programs.*.steps.*.transitions", "结果码到下一步骤或 end 的有限映射。", written_by="model", model_writable=True),
    field("world.intent_programs.*.steps.*.failure_policy", "仅显式失败预案使用 accept_and_branch；否则省略。", written_by="model", model_writable=True),
    field("world.intent_programs.*.steps.*.travel", "travel 步骤的目标 guide 与可选所需 tick。", written_by="model", model_writable=True),
    field("world.intent_programs.*.pause", "程序暂停原因或签发 continuation token；无暂停时为 null。"),
    field("world.pending_action_gates", "尚未提交为事件的同步事务。"),
    field("world.pending_action_gates.*.status", "collecting_actions、awaiting_check_decision 或 ready_to_resolve。"),
    field("world.pending_action_gates.*.clock_scope", "local 或 global，由引擎推导。"),
    field("world.pending_action_gates.*.required_characters", "必须声明程序的玩家控制且可行动 PC，由引擎推导。"),
    field("world.pending_action_gates.*.step_refs_by_character", "本批次每个角色按顺序执行的 step_id 引用。"),
    field("world.pending_action_gates.*.checks_by_id", "已执行并冻结的 CoC 检定；键等于 step_id。"),
    field("world.pending_action_gates.*.sanity_by_id", "已独立执行并冻结的 SAN 结果；键等于 step_id。"),
    field("world.pending_action_gates.*.check_decisions", "玩家已作出的 accept、spend_luck 或 push 决策。"),
    field("world.pending_action_gates.*.decision_options", "引擎签发的合法检定选择；模型不得自行计算。"),
    field("world.pending_action_gates.*.engine_locked_effects", "SAN、幸运、成长标记等必须原样提交的效果。"),
    field("world.pending_action_gates.*.locked_step_results", "引擎已经确定、模型不得改写的步骤结果码。"),
    field("world.pending_action_gates.*.events", "会产生同步范围的结构化事件。"),
    field("world.pending_action_gates.*.scene_ids", "本事务可能读取或修改的场景 ID。"),
    field("world.pending_action_gates.*.rule_bundle_ids", "活动步骤显式请求的短规则包 ID。"),
    field("world.pending_action_gates.*.resolution_form", "ready_to_resolve 时唯一有效的 Form v11。"),
    field("world.pending_action_gates.*.continuation_token", "签发的同一程序续执行令牌。"),
    field("world.pending_action_gates.*.delivery_buffer", "已原子提交但尚未到玩家边界的正文批次数组。"),
    field("world.pending_action_gates.*.resolution_form.form_contract_version", "结算表单版本，固定为 11。", example=11),
    field("world.pending_action_gates.*.resolution_form.step_refs", "本表单步骤到程序、角色和种类的只读引用。"),
    field("world.pending_action_gates.*.resolution_form.required_results_for", "必须填写结果码的精确 step_id 集合。"),
    field("world.pending_action_gates.*.resolution_form.required_outcomes_for", "必须填写完整即时结果的精确 step_id 集合。"),
    field("world.pending_action_gates.*.resolution_form.locked_step_results", "不可改写的步骤结果码。"),
    field("world.pending_action_gates.*.resolution_form.locked_check_results", "不可改写的适用 stake 文本。"),
    field("world.pending_action_gates.*.resolution_form.locked_sanity_results", "不可改写的 SAN 数值结果。"),
    field("world.pending_action_gates.*.resolution_form.locked_effects", "必须原样复制的引擎效果。"),
    field("world.pending_action_gates.*.resolution_form.required_effect_slots", "必须从互斥模板中精确选一的效果槽。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.step_results", "按 step_id 填写结果码；锁定值不得修改。", written_by="model", model_writable=True),
    field("world.pending_action_gates.*.resolution_form.answer_template.step_outcomes", "按 step_id 填写完整即时结果。", written_by="model", model_writable=True),
    field("world.pending_action_gates.*.resolution_form.answer_template.sanity_responses", "仅填写要求的不由自主动作或疯狂表现。", written_by="model", model_writable=True),
    field("world.pending_action_gates.*.resolution_form.answer_template.effects", "复制锁定效果并补充合法持久变化。", written_by="model", model_writable=True),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration", "按场景/旅途组织的连续叙事 segments。", written_by="model", model_writable=True),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration.blocks.*.segments.*.step_id", "outcome_ref 引用的 step_id；每个执行步骤恰好一次。", written_by="model", model_writable=True),
    field("world.dialogue_cursor", "Hermes 会话 ID、压缩下界与已取得玩家回合所有权的游标。"),
    field("events.jsonl.*", "追加式不可变领域事件；v6 intent_batch_resolved 使用事件 schema 2。"),
]


EFFECT_KINDS = (
    "action_outcome", "keeper_ruling", "whereabouts_change", "world_fact_change",
    "character_belief_change", "relationship_change", "story_thread_change",
    "item_placement_change", "mechanical_change", "skill_mark_change",
    "sanity_state_change", "sanity_option_change", "scene_record_change",
    "eligibility_change", "clock_change",
)

EFFECT_HELP: dict[str, str] = {
    "action_outcome": "步骤结果只写入 step_outcomes，不作为状态效果。",
    "keeper_ruling": "记录真正影响行动可能性的非骰裁定。",
    "whereabouts_change": "唯一允许改变场景、场景内位置或计时旅行的效果。",
    "world_fact_change": "新增、替换或移除客观世界事实。",
    "character_belief_change": "只改变指定角色认知，不改变世界事实。",
    "relationship_change": "新增、替换或移除有方向实体关系。",
    "story_thread_change": "新增、更新或解决开放剧情问题。",
    "item_placement_change": "改变重要物品唯一当前位置；发现不等于取得。",
    "mechanical_change": "改变 HP、SAN、MP、Luck、机械状态或备注。",
    "skill_mark_change": "引擎锁定技能成长标记。",
    "sanity_state_change": "引擎原子提交 SAN、疯狂和习惯恐惧状态。",
    "sanity_option_change": "在规则启用且玩家同意时激活精神固化。",
    "scene_record_change": "改变场景阶段、NPC、摘要或规则包。",
    "eligibility_change": "改变角色能否行动及恢复 tick。",
    "clock_change": "建立、更新或移除倒计时。",
}


def effect_contract(meaning: str, fields: dict[str, str], variants: list[dict[str, Any]]) -> dict[str, Any]:
    return {"meaning": meaning, "fields": fields, "variants": variants}


def _simple(kind: str, fields: dict[str, str], required: list[str], *, variants: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return effect_contract(EFFECT_HELP[kind], {"kind": f"固定为 {kind}。", **fields}, variants or [{"required": ["kind", *required]}])


EFFECT_CONTRACTS: dict[str, dict[str, Any]] = {
    "keeper_ruling": _simple("keeper_ruling", {"character": "精确 PC 名。", "basis": "当前事实依据。", "result": "裁定结果。", "ability": "确实使用但未掷骰的可选能力。"}, ["character", "basis", "result"]),
    "whereabouts_change": _simple("whereabouts_change", {"character": "精确 PC 名。", "status": "arrived、blocked、traveling 或 repositioned。", "scene_id": "arrived/repositioned 的场景。", "destination_scene_id": "traveling 的目的地。", "position_note": "纯空间锚点。", "basis": "blocked 的依据。"}, [], variants=[
        {"when": "arrived", "required": ["kind", "character", "status", "scene_id", "position_note"]},
        {"when": "blocked", "required": ["kind", "character", "status", "position_note", "basis"]},
        {"when": "traveling", "required": ["kind", "character", "status", "destination_scene_id", "position_note"]},
        {"when": "repositioned", "required": ["kind", "character", "status", "scene_id", "position_note"]},
    ]),
    "world_fact_change": _simple("world_fact_change", {"operation": "upsert 或 remove。", "fact_id": "稳定 ID。", "statement": "客观陈述。", "subject_refs": "相关引用。", "disclosure": "精确知情范围。"}, ["operation", "fact_id"]),
    "character_belief_change": _simple("character_belief_change", {"operation": "upsert 或 remove。", "character": "精确 PC 名。", "belief_id": "稳定 ID。", "statement": "角色认知。", "stance": "believes、suspects 或 rejects。"}, ["operation", "character", "belief_id"]),
    "relationship_change": _simple("relationship_change", {"operation": "upsert 或 remove。", "relationship_id": "稳定 ID。", "from_ref": "发出方。", "to_ref": "指向方。", "relationship_kind": "类别。", "description": "当前描述。"}, ["operation", "relationship_id"]),
    "story_thread_change": _simple("story_thread_change", {"operation": "upsert 或 remove。", "thread_id": "稳定 ID。", "summary": "当前未决问题。", "related_refs": "相关引用。"}, ["operation", "thread_id"]),
    "item_placement_change": _simple("item_placement_change", {"operation": "place、transfer 或 consume。", "item_id": "稳定 ID。", "label": "首次追踪的显示名。", "holder": "唯一新位置。", "character": "consume 时当前持有人。"}, ["operation", "item_id"]),
    "mechanical_change": _simple("mechanical_change", {"character": "精确 PC 名。", "stats": "数值补丁。", "conditions": "状态差量。", "notes": "备注差量。"}, ["character"]),
    "skill_mark_change": _simple("skill_mark_change", {"character": "精确 PC 名。", "skill_id": "稳定技能 ID。", "marked": "标记布尔值。"}, ["character", "skill_id", "marked"]),
    "sanity_state_change": _simple("sanity_state_change", {"character": "精确 PC 名。", "stats": "新 SAN。", "sanity": "完整 SAN 状态。", "conditions": "疯狂状态差量。"}, ["character", "stats", "sanity"]),
    "sanity_option_change": _simple("sanity_option_change", {"character": "精确 PC 名。", "mental_hardening": "字面值 true。"}, ["character", "mental_hardening"]),
    "scene_record_change": _simple("scene_record_change", {"scene_id": "guide ID。", "phase": "新阶段。", "summary": "当前摘要。", "npc_ids": "NPC 差量。", "rule_bundle_ids": "规则包差量。"}, ["scene_id"]),
    "eligibility_change": _simple("eligibility_change", {"character": "精确 PC 名。", "can_act": "是否可行动。", "controller": "player、keeper 或 none。", "reason": "机械原因。", "restore_at_tick": "恢复 tick。"}, ["character", "can_act"]),
    "clock_change": _simple("clock_change", {"operation": "set 或 remove。", "countdown_id": "稳定 ID。", "remaining_ticks": "剩余 tick。", "scope": "结构范围。"}, ["operation", "countdown_id"]),
}


def compact_field_dictionary() -> dict[str, Any]:
    defaults = {
        "written_by": "engine",
        "model_writable": False,
        "missing": "缺失表示当前不适用；只有 schema 明确允许时才使用 null",
        "boundary": "本字段是其语义的唯一来源，不得用近义字段重复表达",
        "invariant": "只能通过签发的阶段工具或 Form v11 改变",
        "example": "遵循公开 JSON Schema 与当前签发表单",
        "common_error": "直接编辑状态快照，或把相邻职责写入本字段",
    }
    return {
        "versions": {"state": 6, "intent_ir": 1, "resolution_form": 11},
        "defaults_apply_to_every_field": defaults,
        "fields": [{key: value for key, value in row.items() if defaults.get(key) != value} for row in FIELD_DICTIONARY],
    }


def undocumented_fields(paths: set[str]) -> set[str]:
    return paths.difference({row["field"] for row in FIELD_DICTIONARY})
