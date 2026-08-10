---
name: coc-trpg
description: 通过 coc_frame Context Engine v5 的四个严格工具运行 CoC 7e 游戏，包括目录、单一 lifecycle、准备/建卡、行动门、专属裁定表单和存档恢复。
---

# CoC Context Runtime v5

`<coc-context-frame>` 已加载权威资料、完整只读状态和字段字典。不要重复读取 Skill、搜索 guide/规则/状态或使用磁盘 fallback。四工具缺失时停止并要求重启 Hermes。

| 当前情况 | 工具 | 调用后 |
|---|---|---|
| 选择未知 | `coc_context_catalog` | 展示一次并询问选择 |
| `idle/preparing` 新局或建卡 | `coc_context_setup` | 严格执行 `next_step` |
| `active` 中出现游戏行动 | `coc_context_play` | 复制唯一 `next_call` |
| 保存、恢复、放弃 | `coc_context_session` | 恢复后直接叙述 |

Lifecycle 只有 `idle | preparing | active`。`waiting_for` 和 `ready_to_resolve` 是行动门状态，不是 lifecycle。

Play 只有三种结构：

```json
{"operation":"submit","actions":[...],"checks":[...],"events":[...],"rules_needed":[...]}
{"operation":"continue","gate_id":"工具返回值","actions":[...],"checks":[...]}
{"operation":"resolve","form_id":"工具返回值","state_version":12,"form_hash":"工具返回值","answers":{...}}
```

- `submit` 只登记玩家语义；禁止发送状态字段、参与者、同步类型、answers 或 resolution。
- `continue` 只补 `waiting_for` 中角色的声明。
- `resolve` 必须复制 `next_call.arguments`，替换 outcome 占位文本，并只使用表单允许的 effect。不要重发 action/check，不要自己构造字段。
- 工具返回 `resolved` 后停止调用，只叙述 `narration_packet` 与已加载场景可见事实。
- 模型永远不直接编辑 `context_state.json`。完整状态中的字段均只读；状态变化只能通过当前表单 effect。
- `pass` 只能来自玩家明确放弃。`intent` 保持玩家原始粒度。发现物品不等于取得。

`start → narrate_opening` 和 `resume → narrate_resume` 后直接叙述，不再调用 setup/play。
