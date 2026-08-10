# CoC AI 跑团（Hermes Skill）

面向《克苏鲁的呼唤》第七版的 Keeper Skill、场景 guide 工作流和 Hermes 上下文引擎。本仓库不包含规则书或商业模组正文。

## v5 上下文工程

`coc_frame 5.0.1` 每轮按 canonical → route → volatile 重建上下文：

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

详见 [上下文工程说明](docs/上下文工程说明.md)、[插件说明](plugins/context_engine/coc_frame/README.md) 和 [调用案例](examples/context-tool-calls.json)。

## 验证

```powershell
python coc/scripts/check_context_contracts.py
python coc/scripts/doctor.py
python -m unittest discover -s tests -v
```

guide manifest 的 `schema_version: 1` 是独立目录格式。v4 活动状态和存档会自动备份并迁移为 v5；v4 已丢弃的历史无法恢复。
