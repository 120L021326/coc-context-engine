# CoC Context Engine v5

`coc_frame 5.0.2` 公开四个工具，并通过单一 `context_state.json` 表示 `idle | preparing | active` lifecycle。

活动世界使用不重叠字段：`character_whereabouts`、`scene_records`、`world_facts`、`character_beliefs`、`entity_relationships`、`open_story_threads`、`item_placements`、`character_mechanics`、`action_eligibility`、`global_clock`、`pending_action_gates` 和 `dialogue_cursor`。

`play` 协议：

1. `submit` 只登记玩家语义；
2. `continue` 只补行动门缺少的角色；
3. 引擎冻结检定并返回带 `form_id + state_version + form_hash` 的专属 `resolution_form`；
4. `resolve` 只填写表单 `answers`；
5. 成功后同时追加 `events.jsonl`、更新快照并返回 `narration_packet`。

`submit.checks/events/rules_needed` 和 `continue.checks` 只在非空时发送；空值必须省略。错误调用会得到删除空字段后的精确 repair，且不会建立行动门或掷骰。ability check 的 `stakes` 支持可选 `fumble`；resolution form v2 将冻结结果的适用边界预填为 `locked_action_outcomes`，resolve 改写时会原子拒绝。

旅行用 `arrived | blocked | traveling`；同一场景内的持久位置移动用 `repositioned`，两者仍只修改唯一的 `character_whereabouts`。最终 prose 调用使用 narration-safe frame：不加载模组总览、NPC 附录、Keeper guide 段、keeper-only 事实或历史事件正文。

全局战斗、追逐和倒计时行动门由引擎推导所有能行动 PC。事件先追加到账本，快照随后原子替换；若进程在两者之间中断，启动时按 `event_cursor` 重放尾部。`event_index.json` 保存结构引用与 JSONL 字节偏移，Route/Volatile 只读取相关和近期事件；派生索引可以随时重建。

状态字段字典和 effect 语义契约位于 `state_contract.py`；`contracts.py` 直接复用 effect 契约生成字段说明，并作为四工具 JSON Schema 的唯一导出入口。运行：

```powershell
python coc/scripts/check_context_contracts.py --write
python -m unittest tests.test_context_frame -v
```

`plugins/coc_delivery_guard` 是独立普通 Hermes 插件，用于确定性补齐遗漏的玩家可见检定/裁定行；它不改写模型剧情正文。
