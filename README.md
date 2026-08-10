# CoC AI 跑团（Hermes Skill）

面向《克苏鲁的呼唤》第七版的 Keeper Skill、场景 guide 工作流和 Hermes 上下文引擎。本仓库不包含规则书或商业模组正文。

## 项目定位

当前仓库的 `explore/context-engine-narrative` 分支用于探索两项相互依赖的能力：为长文本跑团按轮组装有限但完整的权威上下文，以及用结构化世界快照、事件账本和统一行动门支撑自然的多角色剧情叙事。它是实验性的上下文工程，而不是已经定型的通用跑团产品。

模型仍负责复杂剧情的语义裁定与文学叙述；引擎只负责上下文选择、骰点冻结、同步时钟、表单边界和原子状态一致性，不以自然语言关键词替代 Keeper 判断。

## v5 上下文工程

`coc_frame 5.0.2` 每轮按 canonical → route → volatile 重建上下文：

- Canonical：SOUL、Skill、核心规则、模组总览、角色卡和完整字段字典；
- Route：所有 active 场景、待裁定目的地和结构化请求的规则；
- Volatile：完整只读 `context_state.json`、当前行动门/表单、相关事件、有界对话和玩家输入。

持久数据分为 guide MD、当前世界快照和 `events.jsonl` 领域事件账本；`event_index.json` 只保存角色、场景和实体 ID 到账本字节位置的派生索引。模型裁定剧情，但不能直接修改状态；每个游戏行动固定经过 `submit/continue → resolution form → resolve → narrate`。

公开工具始终只有：

- `coc_context_catalog({"kinds":[...]})`
- `coc_context_setup({"operation":"...",...})`
- `coc_context_play({"operation":"submit|continue|resolve",...})`
- `coc_context_session({"operation":"save|resume|discard",...})`

一个角色与多个角色使用相同流程。战斗、追逐和倒计时自动建立全局行动门，等待所有能行动 PC。

`play.submit` 的 `checks/events/rules_needed` 与 `play.continue` 的 `checks` 都是非空才发送的可选字段；没有内容时必须省略，不能发送 `[]`。能力检定可预先声明可选 `stakes.fumble`，引擎会把冻结骰点映射到本次实际适用的 stake。

裁定表单把 ability check 的适用 stake 预填为 `locked_action_outcomes`，模型不得重算或改写。同一场景内的持久位置变化使用 `whereabouts_change.status=repositioned`；最终叙事调用只接收 guide 的标准“场景描述（玩家可读）”段、玩家安全状态视图和已提交 narration packet。

详见 [上下文工程说明](docs/上下文工程说明.md)、[插件说明](plugins/context_engine/coc_frame/README.md) 和 [调用案例](examples/context-tool-calls.json)。

## 验证

```powershell
python coc/scripts/check_context_contracts.py
python coc/scripts/doctor.py
python -m unittest discover -s tests -v
```

guide manifest 的 `schema_version: 1` 是独立目录格式。v4 活动状态和存档会自动备份并迁移为 v5；v4 已丢弃的历史无法恢复。
