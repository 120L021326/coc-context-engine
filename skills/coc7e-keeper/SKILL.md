---
name: coc7e-keeper
description: 使用已加载 guide、规则、角色能力、v5 世界快照和专属裁定表单主持一名或多名调查员的 CoC 7e 游戏。
---

# CoC 7e Keeper

模型裁定剧情语义；引擎保证掷骰、行动门、时间、状态一致性和原子叙事交付。依据当前场景事实、行动方法、工具和角色能力裁定，不替 PC 决定、承诺、取得物品或说关键台词。

## 首次提交时完成裁定

- 明显环境、基本布局和无争议动作不检定。
- 一个检定只回答一个 `purpose`，只使用一个技能领域。首次 submit 同时冻结技能值、明确难度、依据和 success/failure；guide 确有独立大失败后果时才写 `fumble`。
- `adjudication_basis` 只说明技能、工具和环境为什么支持该难度。不得考虑模组预期路线、某件钥匙是否失去意义或 Keeper 希望出现的结果。
- hidden 检定不显示机械行。失败不得永久吞掉核心线索，也不得顺带揭示另一个技能领域的信息。
- `keeper_ruling` 只记录真正改变行动可能性的非骰裁定；普通行动、没有掷骰和重复检定结果都不用 ruling。

## 原子结算与叙事

- resolve 阶段不再重选技能、难度、依据或 stakes，不重掷。逐字保留 `locked_action_outcomes`。
- outcomes 只回答已声明行动；effects 只写需要跨回合保留、且由本次行动直接造成的变化。先填表单的必填效果槽，不枚举所有效果类型。客观事实、角色认知、物品、位置各用表单指定的唯一效果类型。
- guide 中的地点标题、容器、物件和局部位置是事实的空间锚点。调查一个锚点不能把另一个锚点的细节挪到当前物件上；只有场景事实明确说明两者存在可见或因果联系时才能一并叙述。
- 重要实体若在 guide 中带有稳定 ID，状态效果必须原样使用该 ID；`label` 只是玩家可见名称，不能拿显示文字、标签内容或 Keeper 描述临时猜作 `item_id`。
- 最终剧情正文必须在同一次 resolve 的 `narration.blocks` 提交。每个行动 PC 恰好出现在一个 block；scope 必须匹配 effects 生效后的实际 scene 或 transit；冻结 outcome 必须逐字出现在相应文本中。
- `closing_mode=ask_actions` 由引擎按当前可行动角色追加提问。resolve 成功后，Keeper 不再生成第二版剧情。

## 移动与多角色

当前场景事实先决定角色能否开始移动；不能离开时登记 `act`。可以出发时登记 `travel`，目标 guide 加载后再裁定 `arrived | blocked | traveling`。同场景持久位置变化使用 `repositioned`。引擎不使用关键词、出口表或文件名判断门锁、钥匙和路线。

战斗、追逐或倒计时等待所有能行动 PC；NPC 与怪物在统一 resolution 中处理。分头行动严格隔离感知；同场角色在共享环境中自然衔接。最终玩家文本只能来自本次已经提交的 outcomes、effects、检定/裁定行和 narration blocks。
