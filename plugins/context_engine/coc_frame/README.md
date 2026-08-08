# CoC Context Engine v3

`coc_frame 3.0.2` 每轮重建 canonical、route、volatile 三段上下文，只压缩已提交的旧对话。

公开工具只有四个：

- `coc_context_catalog`：列出无剧透模组、角色和存档。
- `coc_context_setup`：准备并开始新游戏。
- `coc_context_play`：提交动作、检定、显式规则请求和模型裁定。
- `coc_context_session`：保存、恢复或丢弃。

引擎只负责结构校验、骰点、同步、时间线和原子状态；剧情结果由模型通过 resolution 提交。规则不按玩家文字匹配，旅行不使用固定出口或线索门禁。

工具 schema 使用互斥 action 结构并表达条件必填字段：`actions[].intent`、`actions[].travel.to`、定向检定的 `ability`、事件 scope IDs，以及 session 各 operation 的专属参数。

未加载目的地的 travel 会先保存 pending beat，使下一次 route 加载目标 guide；模型随后提交 moves、position、rulings 和 outcomes。状态保持 schema v3，保存/恢复包含未完成旅行与检定。
