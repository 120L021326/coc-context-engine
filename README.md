# CoC AI 跑团（Hermes Skill）

面向《克苏鲁的呼唤》第七版的 Keeper Skill、模组 guide 工作流和 Hermes 上下文引擎。本仓库不包含规则书或商业模组正文。

## v3 上下文工程

`coc_frame 2.0.0` 每次模型调用都重建 canonical、route、volatile 三段上下文：完整规则、guide、角色资料和仍有角色占用的场景保持完整；只有对话会压缩。一个或多个调查员均使用同一流程。

公开工具仅有 `coc_context_catalog`、`coc_context_setup`、`coc_context_play`、`coc_context_session`。`play` 只提交动作、检定、事件范围和结算结果；引擎根据场景阶段、位置、资格和影响范围推导同步节点。战斗、追逐、倒计时自动使用全局时间线。

详见 [上下文工程说明](docs/上下文工程说明.md) 与 [插件说明](plugins/context_engine/coc_frame/README.md)。

## 运行检查

```powershell
python coc/scripts/doctor.py
python -m unittest discover -s tests -v
```

每个可选模组位于 `coc/build/guides/<模组>/`，并需要 `manifest.json`、`00-总览.md` 与入口场景。角色卡位于 `coc/saves/characters/<角色>/core.md`。活动状态为 `coc/saves/context_state.json`；命名存档在 `coc/saves/sessions/`。

## 破坏性升级

v3 不迁移 v1/v2 活动状态或结构化存档。升级时保留角色卡、模组、guide 和规则文件，删除旧运行状态后从 idle 创建新的 v3 跑团。
