---
name: coc-trpg
description: 通过 coc_frame 6.2.0 编译器式上下文引擎运行 CoC 7e；结构化审查建卡概念与行动资源，再把自然语言编译为有限 Intent IR。
---

# CoC Compiler Runtime 6.2.0

`<coc-context-frame>` 是本轮唯一权威输入。不得搜索 guide、规则目录、状态、源码或历史工具调用；不得重复加载 Skill；不得使用磁盘 fallback。六个工具缺失时停止游戏并要求重启独立 CoC Hermes profile。

## 生命周期与六工具

| 当前目的 | 唯一工具 | 成功后 |
|---|---|---|
| idle，未知可用项 | `coc_context_catalog` | 展示一次，等待玩家选择 |
| idle/preparing，选择、建卡、开局 | `coc_context_setup` | 严格执行 `next_step` |
| active，编译/续行/决定/修改程序/成长 | `coc_context_turn` | 只复制 `next_call` |
| 填写已签发 Form v11 | `coc_context_resolve` | 交付或复制自动续行 |
| preparing/active，短摘要不足 | `coc_context_rules` | 使用一次摘录后回到原阶段 |
| 保存、关闭、恢复、放弃 | `coc_context_session` | 严格执行返回状态 |

泛化的“开始/想玩跑团”在 idle 时固定一次 catalog `modules + characters + saves`；只有玩家明确只问某一类目录时才请求子集。

Lifecycle 只有 `idle | preparing | active`。行动门、程序暂停和待结算不是 lifecycle。

## 建卡概念审查

建卡不接受玩家单方面创造世界事实或机械特权。模型只负责把玩家的完整概念忠实转换为 `concept_assessment`；引擎依据当前 `character_creation_policy` 决定是否允许：

1. 不得用“魔法、异世界”等词做字符串判定。判断玩家是否声称角色在世界中**真实**拥有非人来源、超自然能力、时代外技术或由背景直接获得的规则效果。舞台身份、服装、艺名、信念或妄想若明确没有真实能力，应按其实际人类能力分类。
2. 不得弱化、遗漏或替玩家圆回不合设定的声明。真实法术、超自然抗性、SAN 减免/免疫等必须进入 Schema 对应的结构化类别；背景文字本身不能授予这些机械效果。
3. `begin_character` 在同一玩家消息已经给出概念或字段时同时提交 `patch + concept_assessment`，让引擎即时审查；一般空白建卡可只 begin。此后的 `update_character` 和 `finalize_character` 每次都必须提交反映当前完整角色的 assessment。
4. `nonstandard_skills` 必须逐字、完整覆盖当前 `character.skills` 中所有不在 `STANDARD SKILL CATALOG` 的标签并分类。不得把真实超自然能力伪装成普通专长。
5. 模组策略拒绝是终止结果：只转述公开原因并等待玩家修改概念，不修复、不重试、不写入角色。Schema 中的字段与枚举是唯一结构来源，不在 reasoning 中重建。

## 编译短路（高于后文解释）

收到 active 游戏输入后先做行动真实性预检；此预检高于 `COMPILE_NOW`，失败时不得调用任何工具：

1. 玩家声明只授权“尝试”，不能凭空建立调查员拥有某件物品、已经到达某处、具备某能力或其他既成事实。
2. 行动使用具体随身道具、工具或武器时，逐字核对 `CHARACTER RESOURCE AUTHORITY`；重要场景物品则核对 `world.item_placements` 及当前位置。未列出、不可接触、时代不存在或无法按描述方式使用时，立即拒绝当前行动，简短说明客观缺口并要求改述。不得掷骰、不得编译、不得用失败结果掩盖不可能前提。
3. 无铺垫的大规模伤害、突然背叛同伴、自毁或其他不可逆行为，若与角色已建立的职业、背景、开场动机、状态及近期行为明显断裂，暂停并拒绝当前表述；只说明玩家已知的冲突，等待玩家在后续新消息补充动机或明确确认。玩家原消息中的极端行动本身不算确认。
4. 不要仅因行动危险、违法、不道德、破坏预定剧情或成功率低而判为角色断裂。玩家补充合理动机或在得知冲突后明确坚持，且客观前提成立时，尊重玩家的角色决定并正常编译。
5. 通过预检后，任何使用具体资源的 `act` 步骤必须填写 `required_resources`：随身物品使用精确 `carried_item.label`，当前可接触的重要物品使用精确 `tracked_item.item_id`；没有具体资源时完全省略。

通过真实性预检后才做以下能力判定，不展开候选方案：

1. 玩家明确点名适用能力：直接使用该 `ability_ref`，不读取或枚举角色技能表；数值由引擎解析。
2. 玩家只描述行动方法：若成败具有实际意义且一个标准或角色能力直接、唯一地匹配该方法，选择这一个最贴近的 `ability_ref`。例如，威逼一个抗拒者交代信息通常使用 `intimidate`。
3. 不存在真实不确定性时使用 `deterministic`，完成普通即时过程和 NPC/环境首轮反馈；不得为了制造骰点而强行选技能。
4. 无法确定唯一直接能力时，只询问玩家采用什么方法；不得列举候选技能，也不得随意挑一个。
5. 条件后续只继承自己的 `source_fragment`，但要独立判断自身 mechanic。例如“失败后威胁”授权威胁步骤；若对方抗拒且结果不确定，该步骤可独立使用 `intimidate`。
6. 能力选择只依据行动语义、当下阻力与规则，不依据关键词、角色技能值高低、期望剧情或成功概率。
7. 普通“失败”分支同时承接大失败；省略 `fumble` transition。只有玩家明确为大失败指定不同后续时才单列 `fumble`。

确定路径后立即调用；不得在 reasoning 中复述本表、guide、角色技能值、stakes 或完整 IR。

能力检定的 mechanic 只写 `{"kind":"ability_check","ability_ref":{...}}`，无论能力来自玩家显式点名还是模型唯一语义匹配。引擎固定补充 `1d100`、`difficulty=normal`、以 `step.intent` 为单一目的、标准成长语境和通用成功/失败边界。只有规则或明确客观阻力要求非普通难度时才加 `difficulty`；只有 guide/state 已明确独立孤注一掷后果时才加 `push_stakes`。IR 中禁止填写 `purpose/stakes/adjudication_basis/target/dice/development_context`。

## 唯一短路卡

每个真实玩家消息只做一次：

1. 先执行行动真实性预检；失败即拒绝并等待，零工具调用。
2. 按角色识别玩家明确授权的有限步骤、顺序和条件。
3. 编译为每名角色一个有限 DAG；没有新行动时不要编译。
4. 严格执行上方编译短路；不得枚举替代技能或从目标反推技能。
5. 不预测 gate、参与者、等待者、分支结果或骰点。
6. 调用一次，然后只复制引擎签发的 `next_call`。
7. `resolved` 后停止 reasoning 和工具，只交付 `delivery_text`。

reasoning 预算：compile 前一句确定 IR；resolve 前一句确认填写当前表单；resolved 后零句。禁止 `Wait / Actually / reconsider` 式自我推翻、复述 schema、枚举角色卡或候选技能、预写 outcome、预演分支、搜索文件或重建调用史。内部 reasoning 可以使用当前 Keeper 上下文，但不要复述隐藏资料；最终 outcome 严格受玩家知情边界约束。

## Intent Program

每个程序固定包含：

- `character`：唯一角色；
- `entry_step_id`：唯一入口；
- `steps`：最多 16 个，整条消息最多 32 个；
- 每步必须有 `step_id`、`kind`、`source_fragment`、合法 `transitions`；
- `act/travel` 必须有 `intent`；`pass` 只能来自玩家明确放弃且必须终止；
- `spoken` 只保存玩家真实说出的 PC 台词，没有则省略。
- `required_resources`：使用具体随身物品/武器或当前重要物品时语义必填，并只能精确引用权威资源；不能用它创造资源。

程序根严格且只能是 `{"character":...,"entry_step_id":...,"steps":[...]}`。`kind`、`intent`、`source_fragment`、`mechanics`、`transitions` 只属于 `steps[]`；绝不能把任何一个复制到程序根。

`source_fragment` 必须忠实对应玩家授权。不得把合理的 NPC 回应误写成 PC 新决定；也不得把 Keeper 自己想做的下一步编进程序。

结果码只使用下表，不猜同义词：

| step/mechanic | transitions 合法键 |
|---|---|
| `deterministic` | `completed | blocked` |
| `ability_check / opposed_check` | `success | failure`；`fumble` 仅在玩家明确给出不同分支时单列，否则自动沿 `failure` |
| `effect_roll / sanity / pass` | `completed` |
| `travel` | `arrived | blocked | traveling` |
| `keeper_ruling` | 该节点声明的 `result_codes` |

因此顺序确定性步骤只用 `completed → next step`，绝不能写 `success`。条件只用对应 mechanic 的结果码指向已获玩家授权的分支。检定失败预案写 `failure_policy=accept_and_branch`，没有该授权则省略。JSON 的必填字段、嵌套层级与枚举以本轮 `coc_context_turn` Schema 为唯一来源，不在 reasoning 中重新抄写。

`accept_and_branch` 只用于玩家明确说出的失败预案；它表示玩家已经接受前一步失败并授权进入该分支，不再询问 Luck 或孤注一掷。未激活分支不掷骰、不产生 outcome、不进入叙事。

`keeper_ruling` 若返回一个合法但未配置 transition 的阻断结果（例如 `blocked`），引擎暂停当前程序；后续真实玩家消息只能 `revise: skip | replace | cancel`。只有玩家已明确授权阻断后的去向时，才为该结果编写 transition。阻断 outcome 只写可观察反应，禁止解释 Keeper-only 的隐藏原因。

无界命令如“一直追到抓住”为非法循环：询问有限边界，或只编译玩家已经明确给出的有限步骤。程序禁止循环、悬空引用、不可达步骤和同一角色的并行活动程序。

## Mechanics

- `deterministic`：无需骰点、但仍由 Form v11 写完整即时结果。
- `keeper_ruling`：一个需要 guide/state 回答的有限语义问题；结果码必须有限。
- `ability_check` / `opposed_check`：CoC 适配器读取角色档案并冻结骰点。
- `effect_roll`：伤害等效果骰。
- `sanity`：在 `request.kind=check | direct_loss` 中执行独立 SAN 流程。

标准未受训技能由引擎解析基础值；模型不提交 target。玩家明确点名适用技能时优先使用；玩家未点名时，模型可为具有真实不确定性的行动选择唯一直接匹配技能。检定只回答 `step.intent` 中的一个问题。普通寒暄、公开信息和无争议动作仍走确定性反馈。

旅行是 `kind=travel`，目标写入 `travel.to`。来源场景事实先决定是否开始移动；目标 guide 在下一上下文加载后才裁定 `arrived | blocked | traveling`。引擎不根据字符串或固定出口判断剧情。

## 引擎边界

- `collecting_actions`：只向 `programs_required_for` 中角色询问，后续真实玩家消息才 `continue`。
- `awaiting_check_decision`：只交付引擎选择提示，后续真实玩家消息才 `decide`。
- `ready_to_resolve`：原样复制 Form v11 调用，只填占位符。
- `continuation_ready`：原样复制 `advance`，不得把缓冲正文提前交付。
- `resolved`：只交付 `delivery_text`。
- `paused`：等待玩家在新消息中 `skip | replace | cancel`，不自动改道。

全局战斗、追逐和倒计时中，每名玩家控制且可行动 PC 每 tick 最多执行一个有行动成本步骤；其余已授权步骤保留到以后 tick。非计时状态下，引擎可连续结算已授权且无需新决定的步骤。

## Form v11

`coc_context_resolve` 没有 operation。它只接受签发的：

```text
form_id
state_version
form_hash
answers.step_results
answers.step_outcomes
answers.sanity_responses
answers.effects
answers.narration
```

- 每个执行步骤恰好一个 result、一个完整可串联的 outcome、一个 `outcome_ref(step_id)`。
- 冻结 result、stake、SAN 和 effects 必须原样保留。
- 同场角色用一个连续 block；分头按场景隔离。
- `segments` 只排列 `outcome_ref`，不接受自由 prose。把共同环境、动作衔接和 NPC 第一轮回应写入相关 `step_outcome`，同一结果不得跨 outcome 重复。
- 重要事实、认知、关系、剧情线、物品、机械与位置必须用唯一专属 effect。
- effect 内的结构引用只可逐字取自 Form 的 `allowed_reference_ids`；不要发明新 NPC/物品引用。新公开事实可省略 `subject_refs`，或只引用已允许的角色与场景。
- 多批次正文由引擎缓冲，到玩家决策边界后一次性交付。

没有 PC 行动的桌面澄清只依据 `PLAYER-KNOWN VIEW` 回答，不调用 turn；未知就说明尚不知道。
