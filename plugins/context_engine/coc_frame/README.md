# CoC Context Engine v4

`coc_frame 4.0.0` 每轮重建 canonical、route、volatile，只压缩已经结构化提交的旧对话。

公开工具只有 `coc_context_catalog`、`coc_context_setup`、`coc_context_play`、`coc_context_session`。除 catalog 外，所有工具都要求 `operation`；setup、play、session 用互斥 `oneOf` 分支，所有根 schema 均显式为 `type=object, additionalProperties=false`。

状态 schema v4 使用独立 `locations`、`positions`、`items` 与 `transits`。旅行只由 `travel_results` 表达，物品只由 `item_changes` 表达，机械角色状态只由 `character_updates` 表达。公开接口不存在 `moves`、`travel_progress`、通用 position 深合并或剧情关键词门禁。

`play` 返回 `next_call.operation`：

- `continue`：只补 `waiting_for` 角色的 actions；
- `resolve`：只提交同一 beat 的 resolution；
- `narrate`：禁止继续调用工具，只使用过滤后的 `narration_packet`。

未加载目的地先保存 beat，使下一次 Route 同时加载来源与目标 guide；模型再裁定 arrived、blocked 或 in_transit。hidden checks 保留在 durable beat 中，但不会进入玩家叙事包。

唯一公开契约源是 `contracts.py`。运行 `python coc/scripts/check_context_contracts.py --write` 确定性更新快照；CI 使用无参数模式检查快照与 examples。
