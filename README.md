# CoC AI 跑团（Hermes Skill）

面向《克苏鲁的呼唤》第七版的 Keeper Skill、场景 guide 工作流和 Hermes 上下文引擎。本仓库不包含规则书或商业模组正文。

## v4 上下文工程

`coc_frame 4.0.1` 在每次模型调用前重建 canonical → route → volatile 三段上下文。SOUL、Skill、核心规则、模组总览和角色卡形成稳定前缀；route 完整加载仍有角色占用的场景、待裁定目的地和明确请求的规则；volatile 放结构化状态、当前 beat 专属下一步合同与有界对话。只有已经提交的旧对话会被压缩。

公开工具严格只有四个：

- `coc_context_catalog({"kinds":[...]})`
- `coc_context_setup({"operation":"...",...})`
- `coc_context_play({"operation":"submit|continue|resolve",...})`
- `coc_context_session({"operation":"save|resume|discard",...})`

模型负责全部剧情语义裁定；引擎只负责 schema、骰点、同步、时间线、旅行/物品一致性和原子状态提交。一个角色与多个角色使用相同流程。详见 [上下文工程说明](docs/上下文工程说明.md)、[插件说明](plugins/context_engine/coc_frame/README.md) 与 [可验证调用案例](examples/context-tool-calls.json)。

## 运行检查

```powershell
python coc/scripts/check_context_contracts.py
python coc/scripts/doctor.py
python -m unittest discover -s tests -v
```

模组 guide 位于 `coc/build/guides/<模组>/`，需要 `manifest.json`、`00-总览.md` 与入口场景。guide manifest 的 `schema_version: 1` 是独立目录格式，不是运行状态版本。角色卡兼容 `coc/saves/characters/<角色>.md` 与 `coc/saves/characters/<角色>/core.md`。

## 破坏性升级

v4 不迁移 v3 活动状态或结构化存档。部署时保留角色卡、模组、guide、规则和展示材料，删除 `context_state.json`、`preparation_state.json` 与 `saves/sessions/` 中的 v3 存档，再从 idle 创建新会话。
