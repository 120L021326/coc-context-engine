# CoC Context Engine v5.1.2

`coc_frame 5.1.2` 只公开 `catalog | setup | play | session` 四个工具，并用单一 `context_state.json` 表示 `idle | preparing | active` lifecycle。

活动世界的当前位置、事实、认知、关系、剧情线、物品、机械状态、行动资格、全局时钟、行动门和对话游标各有唯一字段。模型不能直接修改快照，只能填写引擎生成的专属 Resolution Form。

`play` 流程：

1. 一个真实玩家消息最多成功执行一次 `submit` 或 `continue`；多角色行动必须放进同一事务。
2. 首次提交同时冻结 ability check 的技能、目标值、`difficulty`、`adjudication_basis`、purpose、stakes 和骰点。
3. 全局战斗、追逐与倒计时行动门等待所有能行动 PC；局部行动门仍可在不重叠场景并行。
4. 表单 v5 要求一次提交 `action_outcomes + effects + narration`。`locked_check_results` 是完整 outcome 的冻结组成部分，因此复合行动仍能同时保存确定性结果。表单只内联本轮必填槽和紧凑策略；叙事块必须覆盖每个行动 PC，scope 匹配 effects 生效后的 scene/transit。
5. 成功 resolve 同一事务更新快照、追加 `events.jsonl`，并保存唯一 `delivery_text`。
6. resolved 后模型应逐字输出 `delivery_text`；`coc_delivery_guard 2.0.0` 在交付前阻断所有额外 CoC 工具，并把模型最终输出整体替换为同一文本。

Canonical 稳定前缀始终含 `core-check` 和完整技能表；战斗、追逐、理智等规则继续按结构 phase 与显式规则请求加载。`narrate_committed` 不再加载 guide、状态、字段字典或历史；恢复存档也不重新加载入口玩家描述。

客观事实的 `disclosure.scope` 精确使用 `keeper_only | all_characters | characters`；最后一种同时列出 `character_ids`。旧 `visibility` 状态和不可变事件仅在内部兼容读取，不再出现在公开工具 schema。

Schema、字段字典和 examples 的唯一检查入口：

```powershell
python coc/scripts/check_context_contracts.py --write
python -m unittest tests.test_context_frame -v
```
