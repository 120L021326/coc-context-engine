---
name: coc-trpg
description: 通过 coc_frame Context Engine v3 运行 CoC 7e 游戏；用于列出模组/角色/存档、准备开局、推进游戏和保存恢复。
---

# CoC Context Runtime

`<coc-context-frame>` 已包含本轮完整权威资料。不要重复 `skill_view`，不要读取磁盘上的 guide、规则、角色卡或状态文件。

| 工具 | 何时使用 | 完成后 |
|---|---|---|
| `coc_context_catalog` | 玩家询问有哪些模组、角色或存档，或尚未给出选择 | 展示结果；选择明确后再 setup/resume |
| `coc_context_setup` | 新游戏选择模组、角色、建卡草稿或明确开局 | 按 `next_step` 补资料或直接叙述开场 |
| `coc_context_play` | 活动游戏中的动作、检定、规则请求和状态提交 | 严格执行返回的 `TURN CONTRACT` |
| `coc_context_session` | 保存、恢复或丢弃 | 报告结果；恢复后叙述当前局面 |

玩家已明确模组和角色时直接 setup，不先 catalog。`start=true` 只用于玩家明确开始新游戏；resume 只用 session。

四工具最小调用示例：

```json
{"kinds":["modules","characters","saves"]}
{"module":"catalog 返回的 module id","characters":["精确角色名"],"start":true}
{"operation":"save","label":"可选名称","close":false}
{"operation":"resume","save_id":"catalog 返回的 save id"}
{"operation":"discard","confirm":true}
```

第一行只传给 `catalog`，第二行只传给 `setup`，后三行分别是 `session` 的三种 operation。不要把不同工具的字段混用。catalog 返回后直接展示；setup 返回 `next_step=narrate_opening`、session 返回 `next_step=narrate_resume` 后直接叙述，当前用户回合不再调用工具。

## `play` 的严格结构

每项 action 只能使用一种结构；字段不可换层级：

```json
{"character":"甲","kind":"act","intent":"玩家声明的行动"}
{"character":"甲","kind":"pass"}
{"character":"甲","kind":"travel","intent":"玩家声明的移动","travel":{"to":"NN-场景.md"}}
```

- `act/travel` 的 `intent` 必填；只有玩家明确放弃才用 `pass`。
- `travel.to` 必须嵌套在 `travel` 对象内；`required_progress` 可选，仅计时赶路需要时填写。
- 检定必须提交 `id,dice,actors,trigger`；有 `target` 时同时提交 `ability`。检定成败写入 `outcomes`，不重复写成 `rulings`。
- `rulings` 只记录不靠掷骰的场景、状态、持有物或资源裁定。

严格按工具返回状态继续：

| 情形/返回 | 本次或下一次唯一调用 |
|---|---|
| 普通确定性行动 | 一次 `play(actions, resolution)` |
| 需要检定 | `play(actions, checks)` → `needs_resolution` 后 `play(target_beat_id, resolution)` |
| 未加载目的地或规则 | `play(actions, rules_needed?)` → guide/规则加载后 `play(target_beat_id, resolution)` |
| `waiting_for` | 只提交 `play(target_beat_id, actions=[缺少角色])` |
| `resolved` | 不再调用工具，只叙述已提交结果 |

第二次结算调用不要重发 actions/checks，不得用新 check ID 重掷。一次玩家输入中可把多名角色的行动放在同一个 actions 数组；不要逐角色拆成多次调用。不要向玩家播报参数修正过程。

引擎只处理掷骰、同步、结构校验和状态写入。剧情裁定由 Keeper 写入 resolution。不得提交 beat/participants，不得把未执行的玩家行动改成 `pass`。

四个工具缺失时停止游戏并要求重启 Hermes。禁止使用 `live.md`、`session_state.py`、手工骰子、文件直写或任何 fallback 推进游戏。
