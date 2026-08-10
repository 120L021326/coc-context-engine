---
name: coc-trpg
description: 通过 coc_frame Context Engine v5 的四个严格工具运行 CoC 7e 游戏，包括目录、准备/建卡、行动门、专属裁定表单和存档恢复。
---

# CoC Context Runtime v5.0.2

`<coc-context-frame>` 已加载权威资料、只读状态和字段字典。不要重读 Skill、搜索 guide/规则/状态、重建调用历史或使用磁盘 fallback。四工具缺失时停止并要求重启 Hermes。

| 情况 | 工具 | 调用后 |
|---|---|---|
| 选择未知 | `coc_context_catalog` | 展示一次并询问选择 |
| `idle/preparing` 新局或建卡 | `coc_context_setup` | 执行 `next_step` |
| `active` 游戏行动 | `coc_context_play` | 复制唯一 `next_call` |
| 保存、恢复、放弃 | `coc_context_session` | 恢复后直接叙述 |

Lifecycle 只有 `idle | preparing | active`；`waiting_for | ready_to_resolve` 是行动门状态。

## Play 单次流程

1. 按玩家原话构造全部 actions。
2. 若 Keeper 决定需要检定，在同一次 `submit` 中加入 checks；一个 check 只回答一个不确定问题和一个技能领域。
3. 仅为真实且有结构化影响范围的同步事件加入 events；不要用 event 包装独立行动。
4. 仅在确需额外规则包时加入 rules_needed。
5. 可选字段没有内容时完全省略，绝不发送 `checks:[]`、`events:[]` 或 `rules_needed:[]`。
6. 调用一次，然后复制工具返回的唯一 `next_call`。不要讨论其他调用结构；`resolved` 后停止工具调用并叙述。

最小调用：

```json
{"operation":"submit","actions":[{"character":"小明","kind":"act","intent":"检查钥匙"}]}
```

带检定调用：

```json
{"operation":"submit","actions":[{"character":"小红","kind":"act","intent":"尝试撬门"}],"checks":[{"id":"xiaohong-locksmith","kind":"ability","ability":"机械维修","target":70,"dice":"1d100","actors":["小红"],"trigger":"declared","purpose":"判断小红能否在不破坏锁具的情况下撬开门","stakes":{"success":"小红打开门锁","failure":"门锁没有打开","fumble":"工具卡死并在锁芯留下明显损伤"}}]}
```

`continue` 只补 `waiting_for` 角色；返回模板中的 `actions:[]` 是待填写占位符，填好前不得调用。`resolve` 必须复制 `next_call.arguments`：`locked_action_outcomes` 对应的 outcome 已由冻结骰点确定，不得修改或重新计算；只替换其他占位文本并使用表单允许的 effect。`answers.effects` 必填且无状态变化时明确填写 `[]`。

模型不直接编辑 `context_state.json`。`pass` 只能来自玩家明确放弃。发现物品不等于取得。`start → narrate_opening` 与 `resume → narrate_resume` 后直接叙述。
