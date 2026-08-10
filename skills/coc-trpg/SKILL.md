---
name: coc-trpg
description: 通过 coc_frame Context Engine v5.1.2 的四个严格工具运行 CoC 7e 游戏，包括目录、准备/建卡、行动门、原子裁定叙事和存档恢复。
---

# CoC Context Runtime v5.1.2

`<coc-context-frame>` 已完整加载本轮权威资料、只读状态、字段字典和唯一 TURN CONTRACT。不要重读 Skill、搜索 guide/规则/状态、重建调用历史或使用磁盘 fallback。四工具缺失时停止并要求重启 Hermes。

| 当前需求 | 唯一工具 | 成功后 |
|---|---|---|
| 选择未知 | `coc_context_catalog` | 展示一次，等待选择 |
| `idle/preparing` 新局或建卡 | `coc_context_setup` | 严格执行 `next_step` |
| `active` 玩家行动 | `coc_context_play` | 严格复制 `next_call` |
| 保存、恢复、放弃 | `coc_context_session` | 恢复后按已提交摘要叙述 |

Lifecycle 只有 `idle | preparing | active`。`waiting_for | ready_to_resolve` 是行动门状态，不是 lifecycle。

## 一个玩家消息的唯一流程

1. 静默映射该消息中全部 PC 行动并直接执行一次 `submit`，不要先向玩家解释工具计划。成功后本消息已取得一次行动提交所有权，禁止再次 `submit/continue`。
2. 先分开同一行动中的确定性部分与真正不确定的问题。确定性拿取、无争议动作、明显感官事实和基本布局不检定；不得为了紧张感掷骰。确需检定时，只选能直接回答 purpose 的能力，禁止因为数值更高而改用不相关技能，并在同一次 submit 冻结 `ability`、`target`、`difficulty`、`adjudication_basis`、`purpose` 与完整 stakes。
3. `events` 只用于真实且有结构化影响范围的同步事件；`rules_needed` 只在确需额外规则包时使用。未使用的可选字段完全省略，禁止发送空数组。
4. 工具返回 `waiting_for` 时，只向缺少声明的角色提问并结束本轮；后续真实玩家消息才能 `continue`。
5. 工具返回 resolve 表单时，原样复制 ID、版本与 hash。把每条 `locked_check_results.text` 逐字放入对应角色的完整 outcome，同时补上同一行动中已成立的确定性部分。先填全部 `required_effect_slots`，只为本次行动直接造成的持久变化增加可选 effect；分场景事实使用精确 `disclosure`。正文只能增加不改变未来状态的瞬时感官修辞，不得在 stakes 之外制造永久损坏。沿用 guide 的空间锚点与稳定 ID，同一回合只调用一次 `resolve`。
6. `resolved` 后不再调用工具或创作剧情。把返回的 `delivery_text` 逐字作为完整回答输出；交付插件会独立强制同一文本，即使插件未加载也不得输出占位符。

最小 submit：

```json
{"operation":"submit","actions":[{"character":"小明","kind":"act","intent":"检查钥匙"}]}
```

带检定 submit：

```json
{"operation":"submit","actions":[{"character":"小红","kind":"act","intent":"尝试撬门"}],"checks":[{"id":"xiaohong-locksmith","kind":"ability","ability":"机械维修","target":70,"difficulty":"normal","adjudication_basis":"小红有机械维修能力和可用工具，旧锁结构支持普通难度尝试","dice":"1d100","actors":["小红"],"trigger":"declared","purpose":"判断小红能否在不破坏锁具的情况下撬开门","stakes":{"success":"小红打开门锁","failure":"门锁没有打开"}}]}
```

`continue` 模板中的 `actions: []` 只是待填写占位符，填好前不得调用。`resolve.answers.effects` 是唯一允许为空的必填数组。模型永远不直接编辑 `context_state.json`；`pass` 只能来自玩家明确放弃；发现物品不等于取得。
