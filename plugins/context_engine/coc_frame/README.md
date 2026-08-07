# CoC Context Engine v3

`coc_frame 2.0.0` 每次请求都重新组装稳定的 canonical、route 和 volatile 三段上下文。规则、总览、角色卡和仍被角色占用的完整场景不会被对话压缩；只有已提交的旧对话会被摘要。

公开工具只有四个：

- `coc_context_catalog(kinds)`：列出无剧透模组、角色与存档。
- `coc_context_setup(...)`：任意顺序选择模组和角色；资料齐全后 `start=true` 开局。
- `coc_context_play(...)`：提交 actions、checks、events 与 resolution；引擎决定同步范围。
- `coc_context_session(...)`：保存、恢复或丢弃状态。

`play` 不接受 `beat` 或 `participants`。战斗、追逐或倒计时自动启用全局 tick，所有能行动 PC 每 tick 声明 `act`、`pass` 或 `travel`。非计时中，普通动作立即结算；共同检定以 `checks.actors` 推导，事件以 `scope` 推导，互不重叠的局部节点可以并存。

运行状态是 `schema_version: 3` 的 `coc/saves/context_state.json`，包括 `timeline`、`eligibility`、`transits`、多个 `pending_beats` 和最近八个 `recent_beats`。旧 v1/v2 状态不会迁移。`live.md` 不会被读取或写入。
