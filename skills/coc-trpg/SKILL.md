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

普通确定性动作以一次 `play(actions + resolution)` 提交。检定先提交 actions/checks，未加载的目的地或规则先提交 actions/`rules_needed`；收到 `needs_resolution` 后只用返回的 `beat_id` 再提交一次 resolution。`waiting_for` 只征集列出的角色；`resolved` 只叙述已经提交的结果，不再调用工具。

引擎只处理掷骰、同步、结构校验和状态写入。剧情裁定由 Keeper 写入 resolution。不得提交 beat/participants，不得把未执行的玩家行动改成 `pass`。

四个工具缺失时停止游戏并要求重启 Hermes。禁止使用 `live.md`、`session_state.py`、手工骰子、文件直写或任何 fallback 推进游戏。
