# CoC Context Engine v5.2.0

`coc_frame 5.2.0` 是 Hermes 的请求级 Context Engine，只公开四个工具：`catalog | setup | play | session`。单一 schema v5 状态表示 `idle | preparing | active` lifecycle；模型只能通过严格工具和专属 Resolution Form 改变状态。

## 请求组装

- Canonical：Runtime/Keeper Skill、字段字典、核心检定与技能表；
- Route：活动场景、旅行目的地和结构化选择的规则包；
- Volatile：完整当前快照、行动门、相关事件、有界对话与玩家输入。

场景路由、规则选择和行动门使用结构字段，不从自然语言关键词推断剧情。

## Play 契约

1. 同一玩家消息最多成功执行一次 `submit/continue`；多角色声明放进同一事务。
2. Keeper 先走固定裁定阶梯：明显结果直接交付；信息锚点没有进一步 guide/state 支持内容时不掷骰、不补造线索；只有结果边界已受当前事实或规则支持的真实不确定性才建立 ability check。首次提交冻结技能、目标、难度、结构化 `adjudication_basis`、stakes 和骰点。
3. 每个 action 只结算玩家明确声明的原子意图；开门不自动进入、发现不自动取得。任何场景内位置变化必须同时绑定 `whereabouts_change/repositioned`。
4. 战斗、追逐和倒计时等待所有可行动 PC；一名 PC 使用完全相同的门结构。
5. v8 表单提交 `action_outcomes + effects + narration`。非旅行 `effect_commitments` 生成锁定效果；旅行结果由目标 guide 加载后的必填槽决定。
6. narration block 只保存 scope、characters 和可选 `lead_in`。引擎确定性追加每名角色 outcome，结果不会由模型和引擎重复生成。
7. resolve 原子更新快照、追加 `events.jsonl` 并生成唯一 `delivery_text`。

`adjudication_basis` 的 `ability_reason` 与 `difficulty_reason` 必填；后者必须点明具体阻力及其难度映射，不能只写“典型/常规挑战”。只有存在 bonus/penalty 时才填写 `modifier_reason`。完整依据保存在 gate 和 ledger 中，玩家检定行只显示必要机械信息。

`position_note` 只保存空间锚点；可变环境状态进入 `world_fact_change`。客观事实使用精确 disclosure，重要物品由 `item_placement_change` 唯一表示 holder。

`coc_delivery_guard 2.0.0` 在原子结果交付前阻断额外 CoC 工具，并把模型最终输出替换为 committed `delivery_text`。guard 缺失时，TURN CONTRACT 仍要求模型逐字复制工具结果。

确定性 Schema、字段字典和 examples 检查：

```bash
python coc/scripts/check_context_contracts.py
python -m unittest tests.test_context_frame -v
```
