"""Single semantic dictionary for every model-visible v5 state field.

Runtime validation, the canonical prompt, documentation export, and CI all
consume this module so field names cannot silently drift.
"""
from __future__ import annotations

from typing import Any


def field(
    path: str,
    meaning: str,
    *,
    written_by: str = "engine",
    model_writable: bool = False,
    changed_through: str | None = None,
    invariant: str = "",
    example: Any = None,
    common_error: str = "",
    data_type: str = "由 JSON Schema 精确定义",
    allowed_values: str = "仅允许运行时 JSON Schema 接受的值",
    null_and_missing: str = "字段缺失表示当前不适用；只有明确声明可为 null 的字段才使用 null",
    boundary: str = "不得代替其他专属字段，也不得直接编辑状态快照",
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "field": path,
        "meaning": meaning,
        "written_by": written_by,
        "model_writable": model_writable,
        "data_type": data_type,
        "allowed_values": allowed_values,
        "null_and_missing": null_and_missing,
        "boundary": boundary,
        "invariant": invariant or "只能通过字段声明的专属效果或引擎流程改变",
        "example": example if example is not None else "以本字段的 schema 类型填写；具体值必须来自当前表单允许范围",
        "common_error": common_error or "绕过专属表单直接修改快照，或把相邻职责字段写到这里",
    }
    if changed_through:
        value["changed_through"] = changed_through
    return value


FIELD_DICTIONARY: list[dict[str, Any]] = [
    field("schema_version", "持久状态格式版本；v5 固定为整数 5。", invariant="模型不得修改。", example=5),
    field("state_version", "每次成功状态提交后递增的乐观锁版本。", invariant="resolve 必须回传表单记录的相同版本。", example=12),
    field("lifecycle_state", "整场游戏生命周期，只能是 idle、preparing 或 active。", invariant="行动门状态不得写入这里。", example="active"),
    field("setup", "仅 preparing 时存在的开局与建卡准备数据；其他 lifecycle 为 null。"),
    field("setup.module_id", "已选择的无剧透模组目录 ID；空字符串表示尚未选择。", example="雾港来信"),
    field("setup.characters", "已选择加入本局的精确角色名数组。", example=["小明", "小红"]),
    field("setup.character_creation_active", "是否正处于建卡资料收集流程。", example=False),
    field("setup.character_draft", "尚未完成的建卡草稿；只由 setup 工具更新。"),
    field("setup.dialogue_cursor", "准备阶段对话压缩边界。"),
    field("setup.dialogue_cursor.session_id", "当前 Hermes 对话 ID。"),
    field("setup.dialogue_cursor.floor_turn", "本次对话允许完全省略的最早回合下界。"),
    field("setup.dialogue_cursor.committed_turn", "已经结构化提交、因此允许压缩的最后玩家回合。"),
    field("world", "仅 active 时存在的完整当前世界快照；模型只读。"),
    field("world.module_id", "当前活动模组的 guide 目录 ID。", example="雾港来信"),
    field("world.characters", "本局全部 PC 的精确角色名；一个角色是同一集合流程的特例。", example=["小明", "小红"]),
    field("world.character_whereabouts", "每个 PC 当前去向的唯一来源；地点、局部位置和旅行不得在其他字段重复表示。", changed_through="whereabouts_change"),
    field("world.character_whereabouts.*.status", "角色去向形态：at_scene 表示锚定场景；traveling 表示计时赶路。", invariant="决定同一对象允许出现的其余字段。", example="at_scene"),
    field("world.character_whereabouts.*.scene_id", "角色当前实际锚定的场景 guide ID；不表示已经进入建筑内部。", changed_through="whereabouts_change", invariant="仅 status=at_scene 时存在。", example="02-旧灯塔.md", common_error="角色在门外仍可锚定该场景，不能据此推断已经进入。"),
    field("world.character_whereabouts.*.position_note", "角色在锚定场景内或旅途中的精确叙事位置。", changed_through="whereabouts_change", example="旧灯塔外的上锁入口"),
    field("world.character_whereabouts.*.origin_scene_id", "计时旅行的来源场景 guide ID。", invariant="仅 status=traveling 时存在。"),
    field("world.character_whereabouts.*.destination_scene_id", "计时旅行的目标场景 guide ID。", invariant="仅 status=traveling 时存在。"),
    field("world.character_whereabouts.*.progress_ticks", "已完成的旅行时间片数量。", invariant="必须小于 required_ticks。"),
    field("world.character_whereabouts.*.required_ticks", "抵达前总共需要的旅行时间片数量。", invariant="必须大于 0。"),
    field("world.scene_records", "模组中已进入过或当前被引用的场景运行记录。", changed_through="scene_record_change"),
    field("world.scene_records.*.status", "场景是否需要完整加载：active 或 inactive。", invariant="角色所在地、旅行起终点必须为 active。"),
    field("world.scene_records.*.phase", "该场景当前机械阶段：exploration、combat、sanity、chase、healing 或 endgame。", changed_through="scene_record_change"),
    field("world.scene_records.*.npc_ids", "当前在该场景中的 NPC 稳定 ID。", changed_through="scene_record_change"),
    field("world.scene_records.*.summary", "离开并重新加载场景时所需的唯一当前摘要，不保存完整历史。", changed_through="scene_record_change"),
    field("world.scene_records.*.rule_bundle_ids", "该场景阶段稳定需要加载的规则包结构 ID。", changed_through="scene_record_change"),
    field("world.world_facts", "Keeper 视角下已在运行世界中成立的客观事实；每项以稳定事实 ID 为键。", changed_through="world_fact_change"),
    field("world.world_facts.*.statement", "客观事实的简短完整陈述。", example="港务登记簿缺少一页"),
    field("world.world_facts.*.subject_refs", "事实涉及的角色、NPC、场景、物品或剧情线结构引用。"),
    field("world.world_facts.*.subject_refs.*.type", "事实引用的实体类别：character、npc、scene、item、fact 或 thread。"),
    field("world.world_facts.*.subject_refs.*.id", "事实引用实体的稳定 ID。"),
    field("world.world_facts.*.visibility", "事实可见范围：keeper_only 或 shared。", invariant="keeper_only 事实不得直接进入玩家叙事。"),
    field("world.world_facts.*.source_event_id", "首次建立或最后替换该事实的事件 ID。"),
    field("world.character_beliefs", "按角色隔离的认知记录；相信、怀疑或否认均不自动改变客观事实。", changed_through="character_belief_change"),
    field("world.character_beliefs.*.*.statement", "该角色当前持有的命题陈述。"),
    field("world.character_beliefs.*.*.stance", "角色对命题的态度：believes、suspects 或 rejects。"),
    field("world.character_beliefs.*.*.source_event_id", "角色形成该认知的事件 ID。"),
    field("world.entity_relationships", "角色与 NPC 等实体间当前有效的有方向关系记录。", changed_through="relationship_change"),
    field("world.entity_relationships.*.from_ref", "关系发出方的结构引用。"),
    field("world.entity_relationships.*.from_ref.type", "关系发出方实体类别。"),
    field("world.entity_relationships.*.from_ref.id", "关系发出方稳定 ID。"),
    field("world.entity_relationships.*.to_ref", "关系指向方的结构引用。"),
    field("world.entity_relationships.*.to_ref.type", "关系指向方实体类别。"),
    field("world.entity_relationships.*.to_ref.id", "关系指向方稳定 ID。"),
    field("world.entity_relationships.*.kind", "关系类别，如 trust、hostility、debt 或 kinship。"),
    field("world.entity_relationships.*.description", "当前关系状态的简短剧情描述。"),
    field("world.entity_relationships.*.source_event_id", "最近改变该关系的事件 ID。"),
    field("world.open_story_threads", "尚未解决且可能影响后续上下文选择的剧情问题。", changed_through="story_thread_change"),
    field("world.open_story_threads.*.summary", "未决问题的简短描述。"),
    field("world.open_story_threads.*.related_refs", "与该剧情线相关的结构引用。"),
    field("world.open_story_threads.*.related_refs.*.type", "剧情线相关实体类别。"),
    field("world.open_story_threads.*.related_refs.*.id", "剧情线相关实体稳定 ID。"),
    field("world.open_story_threads.*.source_event_id", "建立或最近更新该剧情线的事件 ID。"),
    field("world.item_placements", "重要物品当前位置的唯一来源；发现物品不等于取得。", changed_through="item_placement_change"),
    field("world.item_placements.*.label", "重要物品的玩家可见名称。"),
    field("world.item_placements.*.holder", "物品位置，type 只能是 character 或 scene，id 为对应稳定 ID。"),
    field("world.item_placements.*.holder.type", "物品持有位置类别：character 或 scene。"),
    field("world.item_placements.*.holder.id", "持有角色的精确名称或场景 guide ID。"),
    field("world.character_mechanics", "每个角色当前机械数值和状态，不保存位置、物品或认知。", changed_through="mechanical_change"),
    field("world.character_mechanics.*.stats", "仅保存 hp、san、mp、luck 的当前整数值。"),
    field("world.character_mechanics.*.stats.hp", "角色当前生命值整数。"),
    field("world.character_mechanics.*.stats.san", "角色当前理智值整数。"),
    field("world.character_mechanics.*.stats.mp", "角色当前魔法值整数。"),
    field("world.character_mechanics.*.stats.luck", "角色当前幸运值整数。"),
    field("world.character_mechanics.*.conditions", "会影响规则或行动资格的机械状态集合。"),
    field("world.character_mechanics.*.notes", "其他需要持久化的简短机械备注。"),
    field("world.action_eligibility", "每个 PC 当前能否在行动门中声明行动。", changed_through="eligibility_change"),
    field("world.action_eligibility.*.can_act", "角色当前能否声明 act、travel 或 pass。"),
    field("world.action_eligibility.*.reason", "can_act=false 时的规则性原因。"),
    field("world.action_eligibility.*.restore_at_tick", "可选的自动恢复全局 tick；null 表示不自动恢复。"),
    field("world.global_clock", "全局战斗、追逐和倒计时使用的唯一时间来源。", changed_through="clock_change"),
    field("world.global_clock.tick", "每次完整全局行动门结算后递增一次的时间片。"),
    field("world.global_clock.countdowns", "仍在活动的明确倒计时记录。"),
    field("world.global_clock.countdowns.*.remaining_ticks", "倒计时剩余的全局时间片数。"),
    field("world.global_clock.countdowns.*.scope", "倒计时影响的角色、场景或全局结构范围。"),
    field("world.global_clock.countdowns.*.scope.type", "范围类型：global、characters 或 scenes。"),
    field("world.global_clock.countdowns.*.scope.ids", "characters/scenes 范围内的精确 ID；global 时字段缺失。"),
    field("world.pending_action_gates", "尚未提交为历史事件的角色行动事务。"),
    field("world.pending_action_gates.*.status", "行动门阶段：collecting_actions 或 ready_to_resolve。"),
    field("world.pending_action_gates.*.clock_scope", "同步范围：global 或 local；由引擎推导。"),
    field("world.pending_action_gates.*.required_characters", "必须明确声明行动的 PC；由引擎推导，模型不得填写。"),
    field("world.pending_action_gates.*.actions_by_character", "已经按玩家原意登记的角色行动。"),
    field("world.pending_action_gates.*.actions_by_character.*.character", "声明该行动的精确角色名。"),
    field("world.pending_action_gates.*.actions_by_character.*.kind", "行动语义类型：act、travel 或玩家明确 pass。"),
    field("world.pending_action_gates.*.actions_by_character.*.intent", "玩家声明的行动意图；不得用隐藏 guide 内容扩写。"),
    field("world.pending_action_gates.*.actions_by_character.*.spoken", "玩家实际说出的 PC 台词；没有时字段缺失。"),
    field("world.pending_action_gates.*.actions_by_character.*.travel", "仅 travel 行动存在的目标和可选计时需求。"),
    field("world.pending_action_gates.*.actions_by_character.*.travel.to", "目标场景 guide ID。"),
    field("world.pending_action_gates.*.actions_by_character.*.travel.required_ticks", "计时旅行需要的总时间片；普通旅行时字段缺失。"),
    field("world.pending_action_gates.*.checks_by_id", "已经执行并冻结结果的检定；相同 ID 不得重掷。"),
    field("world.pending_action_gates.*.checks_by_id.*.kind", "检定类型：ability 或 effect。"),
    field("world.pending_action_gates.*.checks_by_id.*.ability", "ability 检定使用的能力名称。"),
    field("world.pending_action_gates.*.checks_by_id.*.target", "ability 检定者当前能力值。"),
    field("world.pending_action_gates.*.checks_by_id.*.difficulty", "请求的检定难度：normal、hard 或 extreme。"),
    field("world.pending_action_gates.*.checks_by_id.*.adjudication_basis", "首次提交时冻结的检定依据：当前技能、工具与环境为何支持该难度；不得引用模组预期路线。"),
    field("world.pending_action_gates.*.checks_by_id.*.expression", "引擎实际执行的骰子表达式。"),
    field("world.pending_action_gates.*.checks_by_id.*.total", "冻结后的骰点总值。"),
    field("world.pending_action_gates.*.checks_by_id.*.level", "CoC 检定成功等级；效果骰不出现。"),
    field("world.pending_action_gates.*.checks_by_id.*.passed", "是否达到声明难度；效果骰不出现。"),
    field("world.pending_action_gates.*.checks_by_id.*.actors", "该检定涉及的精确角色名。"),
    field("world.pending_action_gates.*.checks_by_id.*.trigger", "declared 表示主动检定；automatic 表示无需角色另行声明。"),
    field("world.pending_action_gates.*.checks_by_id.*.purpose", "掷骰前确定的唯一不确定问题。"),
    field("world.pending_action_gates.*.checks_by_id.*.stakes", "掷骰前确定的成功、失败和可选大失败边界。"),
    field("world.pending_action_gates.*.checks_by_id.*.stakes.success", "该检定成功时允许回答 purpose 的结果边界。"),
    field("world.pending_action_gates.*.checks_by_id.*.stakes.failure", "该检定失败时允许回答 purpose 的结果边界；不得事后扩大代价。"),
    field("world.pending_action_gates.*.checks_by_id.*.stakes.fumble", "可选的大失败结果边界；缺失时大失败沿用 failure。"),
    field("world.pending_action_gates.*.checks_by_id.*.hidden", "为 true 时不得生成玩家可见检定行。"),
    field("world.pending_action_gates.*.checks_by_id.*.detail", "引擎产生的骰面或奖惩骰明细。"),
    field("world.pending_action_gates.*.checks_by_id.*.detail.rolls", "普通骰表达式的每枚骰子结果。"),
    field("world.pending_action_gates.*.checks_by_id.*.detail.modifier", "普通骰表达式的整数修正值。"),
    field("world.pending_action_gates.*.checks_by_id.*.detail.ones", "CoC 奖惩骰共用的个位骰。"),
    field("world.pending_action_gates.*.checks_by_id.*.detail.tens", "CoC 奖惩骰产生的全部十位骰。"),
    field("world.pending_action_gates.*.checks_by_id.*.detail.candidates", "个位与十位组合得到的候选 1D100 结果。"),
    field("world.pending_action_gates.*.events", "导致局部或全局同步的结构化事件声明。"),
    field("world.pending_action_gates.*.events.*.type", "事件的稳定语义类别，由模型显式声明，不进行关键词推断。"),
    field("world.pending_action_gates.*.events.*.scope", "事件的结构化影响范围；引擎据此推导行动门成员。"),
    field("world.pending_action_gates.*.events.*.scope.type", "范围类型：global、characters 或 scenes。"),
    field("world.pending_action_gates.*.events.*.scope.ids", "characters/scenes 范围内的精确结构 ID；global 时字段缺失。"),
    field("world.pending_action_gates.*.events.*.response_required", "范围内角色是否必须在事件生效前声明行动；缺失时按 true。"),
    field("world.pending_action_gates.*.scene_ids", "该行动事务可能读取或修改的场景 ID；由引擎推导。"),
    field("world.pending_action_gates.*.rule_bundle_ids", "模型为该事务明确请求的规则包 ID。"),
    field("world.pending_action_gates.*.resolution_form", "行动齐全后生成的本次专属只写表单；collecting_actions 时为 null。"),
    field("world.pending_action_gates.*.resolution_form.form_id", "本表单稳定 ID；resolve 必须原样回传。"),
    field("world.pending_action_gates.*.resolution_form.form_contract_version", "裁定表单合同版本；v5.1.0 生成整数 3。旧表单在下次使用时由引擎确定性重建且不重掷。"),
    field("world.pending_action_gates.*.resolution_form.state_version", "生成表单时的快照版本；resolve 必须原样回传。"),
    field("world.pending_action_gates.*.resolution_form.form_hash", "表单允许范围的内容摘要；只读防篡改标记。"),
    field("world.pending_action_gates.*.resolution_form.required_outcomes_for", "answers.action_outcomes 必须精确覆盖的角色。"),
    field("world.pending_action_gates.*.resolution_form.required_whereabouts_for", "必须提供 whereabouts_change 的旅行角色。"),
    field("world.pending_action_gates.*.resolution_form.allowed_characters", "本表单效果允许引用的角色集合。"),
    field("world.pending_action_gates.*.resolution_form.allowed_scene_ids", "本表单效果允许引用的场景集合。"),
    field("world.pending_action_gates.*.resolution_form.allowed_effect_kinds", "本表单允许填写的状态效果类型。"),
    field("world.pending_action_gates.*.resolution_form.allowed_reference_ids", "按实体类别列出本表单可以引用的现有稳定 ID。"),
    field("world.pending_action_gates.*.resolution_form.creatable_reference_types", "本表单 effects 可先创建再引用的实体类别。"),
    field("world.pending_action_gates.*.resolution_form.applicable_stake_by_check", "按检定 ID 给出冻结结果实际适用的预声明 stake，模型无需重新推导。"),
    field("world.pending_action_gates.*.resolution_form.applicable_stake_by_check.*.result_level", "冻结后的 CoC 成功等级。"),
    field("world.pending_action_gates.*.resolution_form.applicable_stake_by_check.*.passed_declared_difficulty", "该骰点是否达到 check.difficulty 声明的难度。"),
    field("world.pending_action_gates.*.resolution_form.applicable_stake_by_check.*.source", "实际采用的 stakes 键：success、failure 或 fumble。"),
    field("world.pending_action_gates.*.resolution_form.applicable_stake_by_check.*.text", "action_outcome 不得超出的预声明结果边界。"),
    field("world.pending_action_gates.*.resolution_form.locked_action_outcomes", "引擎根据冻结 ability check 和适用 stake 预填的角色结果；resolve 必须逐字保留。"),
    field("world.pending_action_gates.*.resolution_form.locked_action_outcomes.*", "指定角色不可改写的检定结果文本；多个检定按 check ID 稳定组合。"),
    field("world.pending_action_gates.*.resolution_form.required_effect_slots", "必须提交的状态效果槽；每槽从 choose_exactly_one 复制一个互斥模板。"),
    field("world.pending_action_gates.*.resolution_form.required_effect_slots.*.slot_id", "本表单内必填效果槽的稳定 ID。"),
    field("world.pending_action_gates.*.resolution_form.required_effect_slots.*.kind", "该槽唯一允许的效果类型。"),
    field("world.pending_action_gates.*.resolution_form.required_effect_slots.*.character", "该必填槽对应的精确角色名。"),
    field("world.pending_action_gates.*.resolution_form.required_effect_slots.*.choose_exactly_one", "互斥可选分支；必须复制其中一个 template。"),
    field("world.pending_action_gates.*.resolution_form.required_effect_slots.*.choose_exactly_one.*.meaning", "该分支表示的剧情状态边界。"),
    field("world.pending_action_gates.*.resolution_form.required_effect_slots.*.choose_exactly_one.*.template", "字段层级完整的可复制效果对象。"),
    field("world.pending_action_gates.*.resolution_form.answer_template", "可直接复制到 resolve.answers 的基础模板；替换 outcomes，占用必填效果槽时再复制对应分支模板。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.action_outcomes", "精确覆盖 required_outcomes_for 的角色结果映射。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.effects", "专属状态效果数组；没有必填槽或额外变化时为空。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration", "与 outcomes、effects 同一事务提交的最终玩家叙事。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration.blocks", "按结算后感知边界分组的最终叙事块；每个行动 PC 恰好出现一次。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration.blocks.*.scope", "叙事块对应的 scene 或 transit 互斥范围。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration.blocks.*.scope.kind", "scene 表示锚定场景；transit 表示仍在计时旅行。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration.blocks.*.scope.scene_id", "scene scope 中 effects 生效后的实际场景 ID。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration.blocks.*.scope.origin_scene_id", "transit scope 中实际旅行起点。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration.blocks.*.scope.destination_scene_id", "transit scope 中实际旅行目的地。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration.blocks.*.characters", "本叙事块覆盖的精确行动 PC 名；跨块不得重复。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration.blocks.*.text", "已经提交、将原样交付的最终剧情正文；对应冻结 outcome 必须逐字出现。"),
    field("world.pending_action_gates.*.resolution_form.answer_template.narration.closing_mode", "ask_actions 由引擎追加下一步行动提问；none 不追加。"),
    field("world.pending_action_gates.*.resolution_form.field_help", "本表单效果类型的确切短说明。"),
    field("world.pending_action_gates.*.resolution_form.instruction", "填写当前表单时唯一有效的操作指令。"),
    field("world.dialogue_cursor", "Hermes 对话窗口的会话 ID、摘要下界和已提交回合。"),
    field("world.dialogue_cursor.session_id", "当前 Hermes 对话 ID。"),
    field("world.dialogue_cursor.floor_turn", "恢复存档后新的对话压缩下界。"),
    field("world.dialogue_cursor.committed_turn", "已经由成功 submit/continue 取得行动提交所有权、因此不得再次新建提交且允许压缩的最后玩家回合。"),
    field("event_cursor", "已经反映在当前快照中的最后事件序号；启动时用于重放账本尾部。"),
    field("events.jsonl.*.schema_version", "单条领域事件记录格式版本；当前为 1。"),
    field("events.jsonl.*.sequence", "追加式账本中的严格递增事件序号。"),
    field("events.jsonl.*.event_id", "领域事件稳定 ID，也是事实与认知的因果引用。"),
    field("events.jsonl.*.kind", "事件记录类型，如 resolved_action_gate 或 imported_v4_event。"),
    field("events.jsonl.*.gate_id", "产生该事件的行动门 ID。"),
    field("events.jsonl.*.gate", "结算时冻结的完整行动门、玩家声明与骰点。"),
    field("events.jsonl.*.action_outcomes", "本事件中每个已声明角色的确定结果。"),
    field("events.jsonl.*.effects", "经专属表单验证并已经原子应用的状态效果。"),
    field("events.jsonl.*.narration", "与本事件结构化结果同时提交的最终叙事 blocks 和 closing_mode。"),
    field("events.jsonl.*.delivery_text", "引擎由检定行、裁定行、叙事 blocks 和下一步提问确定性生成的唯一交付文本。"),
    field("events.jsonl.*.created_at", "事件提交的带时区 ISO 时间。"),
    field("events.jsonl.*.state_version_after", "事件成功提交后的状态版本。"),
]


EFFECT_KINDS = (
    "action_outcome",
    "keeper_ruling",
    "whereabouts_change",
    "world_fact_change",
    "character_belief_change",
    "relationship_change",
    "story_thread_change",
    "item_placement_change",
    "mechanical_change",
    "scene_record_change",
    "eligibility_change",
    "clock_change",
)


EFFECT_HELP: dict[str, str] = {
    "action_outcome": "为一个已提交行动写入本轮确定结果；不直接修改其他状态。",
    "keeper_ruling": "记录真正影响行动可能性的非骰剧情裁定；普通行动、没有掷骰或重复检定结果不得使用。",
    "whereabouts_change": "唯一允许改变角色场景、场景内位置或计时旅行的效果。",
    "world_fact_change": "新增、替换或移除客观世界事实。",
    "character_belief_change": "只改变指定角色的相信、怀疑或否认，不改变世界事实。",
    "relationship_change": "新增、替换或移除一条有方向实体关系。",
    "story_thread_change": "新增、更新或解决一个开放剧情问题。",
    "item_placement_change": "取得、转交、放下或消耗重要物品；发现不等于取得。",
    "mechanical_change": "改变 HP、SAN、MP、Luck、机械状态或备注。",
    "scene_record_change": "改变场景阶段、NPC、摘要或稳定规则包。",
    "eligibility_change": "改变角色能否行动及可选恢复 tick。",
    "clock_change": "建立、更新或移除明确倒计时。",
}


def effect_contract(meaning: str, fields: dict[str, str], variants: list[dict[str, Any]]) -> dict[str, Any]:
    """Machine-readable, prompt-safe contract shared by schemas and forms."""
    return {"meaning": meaning, "fields": fields, "variants": variants}


EFFECT_CONTRACTS: dict[str, dict[str, Any]] = {
    "keeper_ruling": effect_contract(EFFECT_HELP["keeper_ruling"], {
        "kind": "固定为 keeper_ruling。", "character": "裁定直接涉及的精确 PC 名。", "basis": "已加载场景事实、持有物、状态或能力依据。", "result": "该依据导致的确定裁定结果。", "ability": "只有实际使用角色能力但未掷骰时才填写的能力对象。", "ability.name": "实际使用的能力名。", "ability.value": "可选的当前能力整数值；未知时省略。",
    }, [{"when": "记录有意义的非骰裁定", "required": ["kind", "character", "basis", "result"], "optional": ["ability"]}]),
    "whereabouts_change": effect_contract(EFFECT_HELP["whereabouts_change"], {
        "kind": "固定为 whereabouts_change。", "character": "位置发生变化的精确角色名。", "status": "互斥结果 arrived、blocked、traveling 或 repositioned。", "scene_id": "arrived 时等于 action.travel.to；repositioned 时必须等于角色当前锚定场景。", "destination_scene_id": "traveling 时必须等于 action.travel.to。", "position_note": "结算后的精确叙事位置。", "basis": "blocked 时角色为何没有改变锚定场景。",
    }, [
        {"when": "arrived", "required": ["kind", "character", "status", "scene_id", "position_note"], "forbidden": ["destination_scene_id", "basis"]},
        {"when": "blocked", "required": ["kind", "character", "status", "position_note", "basis"], "forbidden": ["scene_id", "destination_scene_id"]},
        {"when": "traveling", "required": ["kind", "character", "status", "destination_scene_id", "position_note"], "forbidden": ["scene_id", "basis"]},
        {"when": "repositioned", "required": ["kind", "character", "status", "scene_id", "position_note"], "forbidden": ["destination_scene_id", "basis"]},
    ]),
    "world_fact_change": effect_contract(EFFECT_HELP["world_fact_change"], {
        "kind": "固定为 world_fact_change。", "operation": "upsert 建立/替换；remove 删除。", "fact_id": "稳定客观事实 ID。", "statement": "upsert 时的完整客观陈述。", "subject_refs": "事实涉及的结构引用数组。", "visibility": "keeper_only 或 shared。",
    }, [{"when": "upsert", "required": ["kind", "operation", "fact_id", "statement", "visibility"], "optional": ["subject_refs"]}, {"when": "remove", "required": ["kind", "operation", "fact_id"]}]),
    "character_belief_change": effect_contract(EFFECT_HELP["character_belief_change"], {
        "kind": "固定为 character_belief_change。", "operation": "upsert 建立/替换；remove 删除。", "character": "形成认知的精确角色名。", "belief_id": "该角色认知空间内的稳定 ID。", "statement": "upsert 时角色持有的命题。", "stance": "believes、suspects 或 rejects。",
    }, [{"when": "upsert", "required": ["kind", "operation", "character", "belief_id", "statement", "stance"]}, {"when": "remove", "required": ["kind", "operation", "character", "belief_id"]}]),
    "relationship_change": effect_contract(EFFECT_HELP["relationship_change"], {
        "kind": "固定为 relationship_change。", "operation": "upsert 建立/替换；remove 删除。", "relationship_id": "稳定关系 ID。", "from_ref": "有方向关系的发出方结构引用。", "to_ref": "有方向关系的指向方结构引用。", "relationship_kind": "关系类别；写入状态后字段名为 kind。", "description": "当前关系的剧情描述。",
    }, [{"when": "upsert", "required": ["kind", "operation", "relationship_id", "from_ref", "to_ref", "relationship_kind", "description"]}, {"when": "remove", "required": ["kind", "operation", "relationship_id"]}]),
    "story_thread_change": effect_contract(EFFECT_HELP["story_thread_change"], {
        "kind": "固定为 story_thread_change。", "operation": "upsert 新增/更新；remove 表示该问题不再开放。", "thread_id": "稳定剧情线 ID。", "summary": "upsert 时未决问题的当前描述。", "related_refs": "相关结构引用数组。",
    }, [{"when": "upsert", "required": ["kind", "operation", "thread_id", "summary"], "optional": ["related_refs"]}, {"when": "remove", "required": ["kind", "operation", "thread_id"]}]),
    "item_placement_change": effect_contract(EFFECT_HELP["item_placement_change"], {
        "kind": "固定为 item_placement_change。", "operation": "place、transfer 或 consume。", "item_id": "重要物品稳定 ID。", "label": "首次 place 时的玩家可见物品名。", "holder": "place/transfer 后唯一持有位置。", "holder.type": "character 或 scene。", "holder.id": "精确角色名或场景 guide ID。", "character": "consume 时必须是当前持有该物品的角色。",
    }, [{"when": "place/transfer", "required": ["kind", "operation", "item_id", "holder"], "optional": ["label"]}, {"when": "consume", "required": ["kind", "operation", "item_id", "character"]}]),
    "mechanical_change": effect_contract(EFFECT_HELP["mechanical_change"], {
        "kind": "固定为 mechanical_change。", "character": "被更新的精确角色名。", "stats": "hp/san/mp/luck 到新当前整数值的部分对象。", "conditions": "机械状态 add/remove 差量。", "notes": "机械备注 add/remove 差量。",
    }, [{"when": "机械数值或状态发生变化", "required": ["kind", "character"], "at_least_one": ["stats", "conditions", "notes"]}]),
    "scene_record_change": effect_contract(EFFECT_HELP["scene_record_change"], {
        "kind": "固定为 scene_record_change。", "scene_id": "已允许场景的 guide ID。", "phase": "新的 exploration/combat/sanity/chase/healing/endgame 阶段。", "summary": "该场景新的唯一当前摘要。", "npc_ids": "NPC 稳定 ID 的 add/remove 差量。", "rule_bundle_ids": "场景稳定规则包 ID 的 add/remove 差量。",
    }, [{"when": "场景运行记录发生变化", "required": ["kind", "scene_id"], "at_least_one": ["phase", "summary", "npc_ids", "rule_bundle_ids"]}]),
    "eligibility_change": effect_contract(EFFECT_HELP["eligibility_change"], {
        "kind": "固定为 eligibility_change。", "character": "资格变化的精确角色名。", "can_act": "角色目前能否进入行动门。", "reason": "不能行动的机械原因；能行动时可为空。", "restore_at_tick": "自动恢复的全局 tick；null 表示不自动恢复。",
    }, [{"when": "行动资格改变", "required": ["kind", "character", "can_act"], "optional": ["reason", "restore_at_tick"]}]),
    "clock_change": effect_contract(EFFECT_HELP["clock_change"], {
        "kind": "固定为 clock_change。", "operation": "set 建立/替换；remove 删除。", "countdown_id": "稳定倒计时 ID。", "remaining_ticks": "set 时的正整数剩余时间片。", "scope": "set 时的 global/characters/scenes 结构范围。",
    }, [{"when": "set", "required": ["kind", "operation", "countdown_id", "remaining_ticks", "scope"]}, {"when": "remove", "required": ["kind", "operation", "countdown_id"]}]),
}


def compact_field_dictionary() -> dict[str, Any]:
    """Factor repeated defaults while keeping every field's exact semantics."""
    defaults: dict[str, Any] = {
        "data_type": "由 JSON Schema 精确定义",
        "allowed_values": "仅允许运行时 JSON Schema 接受的值",
        "written_by": "engine",
        "model_writable": False,
        "null_and_missing": "字段缺失表示当前不适用；只有明确声明可为 null 的字段才使用 null",
        "boundary": "不得代替其他专属字段，也不得直接编辑状态快照",
        "invariant": "只能通过字段声明的专属效果或引擎流程改变",
        "example": "以本字段的 schema 类型填写；具体值必须来自当前表单允许范围",
        "common_error": "绕过专属表单直接修改快照，或把相邻职责字段写到这里",
    }
    rows = []
    for source in FIELD_DICTIONARY:
        row = {key: value for key, value in source.items() if key not in defaults or value != defaults[key]}
        rows.append(row)
    return {"defaults_apply_to_every_field": defaults, "fields": rows}


def undocumented_fields(paths: set[str]) -> set[str]:
    documented = {row["field"] for row in FIELD_DICTIONARY}
    return paths.difference(documented)
