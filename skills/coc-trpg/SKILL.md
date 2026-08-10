---
name: coc-trpg
description: 通过 coc_frame Context Engine v5.2.0 的四个严格工具运行 CoC 7e 游戏，包括目录、准备与建卡、统一行动门、原子裁定叙事及存档恢复。
---

# CoC Context Runtime v5.2.0

把 `<coc-context-frame>` 视为本轮唯一权威输入。不要搜索 guide、规则、状态或源码，不要重复加载 Skill，也不要使用磁盘 fallback。四个工具缺失时停止游戏并要求重启 Hermes。

| 需求 | 唯一工具 | 成功后 |
|---|---|---|
| 选择未知 | `coc_context_catalog` | 展示一次并等待玩家选择 |
| `idle/preparing` 选择、建卡、开局 | `coc_context_setup` | 严格执行 `next_step` |
| `active` 处理玩家行动 | `coc_context_play` | 严格复制 `next_call` |
| 保存、恢复、放弃 | `coc_context_session` | 恢复后按已提交摘要叙述 |

Lifecycle 只有 `idle | preparing | active`。`waiting_for | ready_to_resolve` 是行动门状态，不是 lifecycle。

## 一个玩家消息的流程

1. 静默把该消息中所有明确 PC 行动放入一次 `submit`。调用参数就是完整对象；`operation` 必须是字符串。成功后本消息不得再次 `submit/continue`。
2. 按 Keeper Skill 静默完成一次裁定，不在 Runtime 流程中复述裁定方案。玩家声明的方法和意图边界是最终输入：不得替角色换方法或追加下一步动作。
3. 确需检定时，一次 check 只回答一个 purpose，并在首次提交中一次确定能力、难度、结构化依据、修正与 stakes；不要在多个技能间择优。
4. 确定的非旅行持久变化使用 `effect_commitments`：确定性变化绑定 action，条件变化绑定精确 check stake。旅行结果只能等待表单的 `required_effect_slots`。
5. `events` 只用于真实同步事件，`rules_needed` 只请求本轮确需的额外规则。未使用的 `checks/events/rules_needed/effect_commitments` 必须完全省略，禁止发送 `[]`。
6. `waiting_for` 时只询问返回的缺少角色并结束。只有后续真实玩家消息才能 `continue`。
7. `ready_to_resolve` 后直接复制 `next_call.arguments`，只替换显式占位符和必填效果槽。不要重算骰点、重选裁定、重建 JSON 或复述状态。
8. narration block 必须保留 `scope + characters`。仅有必要的瞬时感官或动作衔接才增加非空 `lead_in`；不要在其中复述 outcome 或写入持久变化。引擎会把每个 `action_outcome` 恰好追加一次。
9. `resolved` 后停止工具调用与二次创作，逐字交付 `delivery_text`。

最小提交：

```json
{"operation":"submit","actions":[{"character":"调查员甲","kind":"act","intent":"检查桌面"}]}
```

能力检定的 `adjudication_basis` 必须使用下面的嵌套结构：

```json
{
  "ability_reason":"该能力为何能直接回答 purpose",
  "difficulty_reason":"当前任务或 guide 中的具体阻力，以及它为何对应 difficulty",
  "modifier_reason":"仅在存在 bonus/penalty 时填写"
}
```

`bonus/penalty` 没有值时省略；存在任一修正时 `modifier_reason` 必填，否则必须省略。`continue` 模板中的 `actions: []` 只是待填写占位符；`resolve.answers.effects` 是唯一允许为空的必填数组。

`position_note` 只写角色的纯空间锚点；门锁、照明、损坏或 NPC 状态等可变环境信息只能通过对应的结构化 effect 提交。

## 一次决定原则

- submit 前只形成一份最终决定：每名角色的 action、必要 check、真实同步 event、额外 rules 和确定的 effect commitments。不在可见 reasoning 中解释决策卡，不写 “Wait / Actually / reconsider” 式回退。
- 不在 reasoning 中列候选技能或难度、复述 Schema/状态、生成多个 JSON 草稿或反复推翻已确定字段。若不能立即从玩家方法确定唯一技能，不得靠比较数值择优；重新检查裁定阶梯并选择“不检定”，或只在意图确实不明确时向玩家澄清。
- resolve 的 outcome 占位符只填写 submit 前已经决定的结果；不得重读 guide 再找一种结果。“没有更多受支持信息”的首次决定必须原样保持。
- action 只结算玩家明确声明的原子意图：开锁或开门不自动进入，发现不自动取得，抵达不自动进入内部。若 intent 明确包含场景内移动，结果必须同时绑定 `whereabouts_change/repositioned`。
- resolve 阶段只填写返回表单；精确 repair 最多复制一次。`next_step=wait_for_player` 时不修复、不重试。
- 模型不直接编辑状态；`pass` 只能来自玩家明确放弃；看见或发现物品不等于取得。
