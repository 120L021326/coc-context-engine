# CoC AI 跑团（Hermes Skill）

面向《克苏鲁的呼唤》第七版的 Keeper Skill、模组 guide 工作流和 Hermes 上下文引擎。仓库不包含规则书或商业模组正文。

## v2 上下文工程

`coc_frame 1.0.0` 每次模型调用都以固定顺序构造：完整的规则/模组/角色 canonical，所有当前场景及阶段规则 route，以及仅压缩对话的 volatile 状态帧。剧情、场景、规则和角色资料不会被自动压缩；无人停留的旧场景会归入 `scene_history`。

所有跑团都是角色集合：一个角色只是集合大小为 1，不存在 solo 或 multiplayer 模式。

| 工具 | 用途 |
|---|---|
| `coc_context_catalog` | 无剧透列出模组、角色、存档 |
| `coc_context_setup` | 选择模组/角色或建卡草稿，`start=true` 开局 |
| `coc_context_play` | 唯一游戏推进、骰点、场景迁移和原子状态提交 |
| `coc_context_session` | 保存、恢复或丢弃会话 |

普通探索与对话的 `free` 动作一次调用即可结算。战斗、共同检定、场景切换和重要事件使用显式参与者节点，只等待相关角色。详情见 [上下文工程说明](docs/上下文工程说明.md) 和 [插件说明](plugins/context_engine/coc_frame/README.md)。

## 运行

```powershell
python coc/scripts/doctor.py
python -m unittest discover -s tests -v
```

模组 guide 位于 `coc/build/guides/<模组名>/`，每个可用模组至少需要：

```text
manifest.json        # schema_version=1、id、title、player_summary、entry_scene
00-总览.md
<入口场景>.md
```

角色卡位于 `coc/saves/characters/<角色名>/core.md`；可选动态数值文件是同目录 `state.json`。运行中的 v2 会话只写入 `coc/saves/context_state.json` 和 `coc/saves/sessions/`。

## 破坏性升级

v2 不兼容旧的 `live.md`、`.context.json`、旧会话快照和 `solo/multiplayer` 状态。升级部署前请停止 Hermes，并按发布说明删除这些 v1 运行状态；角色卡、guide、模组与规则文件应保留。
