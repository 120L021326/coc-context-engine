# CoC Context Engine v2

`coc_frame` 在每次模型调用前重建三段上下文，而不是发送累积聊天记录：

1. canonical：Keeper/SOUL、核心检定、模组总览、角色核心资料；
2. route：所有仍有角色停留的完整场景 guide、阶段规则和显式场景规则；
3. volatile：唯一的 `context_state.json`、当前输入、工具轨迹和仅对话的压缩窗口。

前两段按固定顺序放在前缀，动态信息始终在最后。因此剧情、场景、规则和角色资料不会被压缩；只有已提交的旧对话可以缩短。无角色停留的场景只留下 `scene_history` 摘要。

## 四个工具

- `coc_context_catalog(kinds)`：列出无剧透的模组、角色和存档元数据。
- `coc_context_setup(...)`：增量选择模组、角色或建卡草稿；`start=true` 直接开始。角色数量可以是 1 或更多，不存在游戏模式。
- `coc_context_play(...)`：唯一的活动局更新。`free` 动作立即结算；`combat`、`shared_check`、`scene_transition`、`world_event` 仅等待显式 `participants`。骰点在此工具内生成并以 check ID 持久化。
- `coc_context_session(operation=save|resume|discard, ...)`：保存、恢复或明确丢弃状态。存档可包含未完成的关键节点。

`play` 的结果为 `waiting_for` 时只征集列出的角色；有骰点时首次调用返回 `needs_resolution`，随后一次提交 `resolution`。没有低层的 action/route/move/commit 工具，也没有逐字交付冻结。

## 状态与兼容性

`schema_version: 2` 的 `context_state.json` 是唯一运行状态，包含 module、characters、locations、scenes、facts、character_states、pending_beat、last_beat、scene_history 和 dialogue。插件不会读取或写入 `live.md`，也不迁移 v1 状态；遇到 v1 会要求从 idle 开始新的 v2 跑团。

## 冒烟检查

```powershell
python -m unittest discover -s tests -v
python coc/scripts/doctor.py
```

在 Hermes 中确认工具列表只有 `catalog / setup / play / session`，用一个角色开局，再用两个角色在显式 `scene_transition` 节点测试等待与汇合。
