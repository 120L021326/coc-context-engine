---
name: coc-trpg
description: 通过 coc_frame Context Engine v4 的四个严格工具运行 CoC 7e 游戏，包括目录、准备/建卡、推进和存档生命周期。
---

# CoC Context Runtime v4

`<coc-context-frame>` 已提供完整权威资料。不要重复 `skill_view`，不要搜索或读取磁盘 guide、规则、角色卡和状态。四工具缺失时停止并要求重启 Hermes；禁止文件 fallback、手工骰子和直接写状态。

| 工具 | 必需结构 | 用途 | 返回后 |
|---|---|---|---|
| `coc_context_catalog` | `{"kinds":[...]}` | 未知选择时列模组、角色、存档 | 展示一次，不重复 catalog |
| `coc_context_setup` | `{"operation":"...",...}` | 新局选择、建卡、开局 | 严格按 `next_step` |
| `coc_context_play` | `{"operation":"...",...}` | 活动游戏唯一状态入口 | 严格按 `next_call` |
| `coc_context_session` | `{"operation":"...",...}` | 保存、恢复、丢弃 | 恢复后直接叙述 |

玩家已明确选择时不调用 catalog。setup 的 operation 只能是 `select | begin_character | update_character | finalize_character | start`。`start` 返回 `next_step=narrate_opening` 后停止调用工具并叙述开场。session 只能是 `save | resume | discard`；resume 返回 `narrate_resume` 后不调用 setup。

play 只有三条调用路径：

```json
{"operation":"submit","actions":[...],"checks":[...],"events":[...],"rules_needed":[...]}
{"operation":"continue","target_beat_id":"工具返回的 ID","actions":[...],"checks":[...]}
{"operation":"resolve","target_beat_id":"工具返回的 ID","resolution":{"outcomes":{...}}}
```

- `submit`：新动作。确定性且上下文已完整时可同时带 `resolution`；有 checks 时禁止带 resolution。
- `continue`：只补工具 `waiting_for` 中缺少角色的 actions，可附这些新动作的 checks。不得带 events、rules 或 resolution。
- `resolve`：只带既有 `target_beat_id + resolution`；不得重发 actions/checks，不得用新 ID 重掷。
- `actions[].intent` 保持玩家原话的粒度；不要把“调查房间”改写成 guide 中具体线索的检查清单。具体发现只写入 resolution。
- action 的旅行目标必须是 `actions[].travel.to`；只有计时旅行才用 `required_ticks`，普通旅行省略。不要提交 beat、participants、moves 或 travel_progress。
- ability check 必须在掷骰前给出 `ability,target,dice,actors,trigger,purpose,stakes.success,stakes.failure`；effect check 不含 target/stakes。
- 每个 travel action 在 resolution 中恰有一个 `travel_results`：`arrived | blocked | in_transit`。
- 旅行角色的场景与精确位置完全由 `travel_results.destination/position` 提交；旅行角色禁止出现在 `position_updates`。`position_updates` 仅用于非旅行角色确实发生的场景内移动，未移动时省略。
- 分头行动中仅某个角色获知的信息写 `resolution.knowledge.<角色>.add`；`facts.known_clues` 只保存世界事实或所有 PC 已共享的信息。
- 物品仅在玩家明确拿取、转交、丢弃或使用时提交 `item_changes`；发现物品不等于取得。

工具返回 `waiting_for` 时询问列出的精确角色名；返回 `needs_resolution` 时直接遵循 `next_call.arguments + next_call.resolution_contract`，不要重新推导 Schema，也不要添加无变化的可选字段；返回 `resolved` 后工具权限结束，只使用 `narration_packet` 叙述。
