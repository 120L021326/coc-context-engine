# CoC 7e AI 守秘人（Keeper）Skill 包

为 LLM 代理（以 [Hermes Agent](https://hermes-agent.nousresearch.com/docs) 为参考实现）设计的《克苏鲁的呼唤》第七版 TRPG 主持 Skill 集：让 AI 担任守秘人（Keeper），主持跑团、扮演 NPC、裁定规则、真实掷骰、追踪调查员状态与剧情进度。

## 功能特性

- **AI 守秘人主持规范**（`coc7e-keeper`）：叙事主持、规则裁定、信息隔离（不剧透）、检定报告格式、状态即时同步、单人/多人群跑适配、防主线拖慢的推进纪律。
- **可选灵魂文件**（`SOUL.md`）：仓库根目录附一份 AI 守秘人人格定义（身份/信念/声音/边界），支持 SOUL.md 标准的 agent 运行时可加载它获得一致的守秘人灵魂，与 `coc7e-keeper` skill 配合使用。
- **规则速查**（`references/01-09`）：核心检定、角色创建、技能表、战斗、理智与疯狂、追逐、怪物速查、治疗与伤害、主持要点——按需加载，不用翻整本规则书。
- **真实掷骰**（`scripts/dice.py`）：百分骰、奖励/惩罚骰、伤害骰、属性生成、目标检定与成功等级判定，绝不编造骰值。
- **模组导入流水线**（`coc-module-import`）：PDF → 提取文本 → 大模型直接输出场景级 guide（场景文件带目的/出口，便于多轮对话主持）。
- **会话状态管理**（`session_state.py`）：实时状态 `live.md`、场末归档、角色卡持久化。
- **终局文本**（`coc7e-endgame`）：模组主线完成后撰写 Replay + 后日谈 + 结算的收尾仪式（少而精，非长篇小说）。
- **工作区管理**（`coc-workspace-admin`）：CoC 工作目录的定位、迁移、合并与脚本对账（基于 `__file__` 自动推导路径，可整体移动）。
- **docx 提取**（`extract_docx_pkg.py`）：提取 Word 版模组/资料包文本，补充 PDF 流水线。

## 目录结构

```
coc-ai-keeper/
├── coc/                          # 运行时项目根（用户自备内容放这里）
│   └── scripts/                  # 工具脚本（自动定位项目根，可整体移动）
│       ├── dice.py               # CoC 7e 骰子
│       ├── extract_module.py     # 模组 PDF → 文本（依赖 pymupdf）
│       ├── extract_docx_pkg.py   # Word 模组包 → 文本
│       └── session_state.py      # live.md 初始化/归档/查看
└── skills/                       # Hermes skill 目录（拷入你的 skills 目录即可）
    ├── coc7e-keeper/
    │   ├── SKILL.md              # AI 守秘人主持规范
    │   ├── references/           # 规则速查 + 多人模式规范
    │   ├── scripts/dice.py
    │   └── templates/            # 存档模板、调查员卡
    ├── coc-module-import/
    │   └── SKILL.md              # 模组导入流程
    ├── coc7e-endgame/
    │   ├── SKILL.md              # 终局文本（Replay+后日谈+结算）
    │   └── references/           # 终局文本范例
    └── coc-workspace-admin/
        └── SKILL.md              # 工作区迁移/合并/对账
```

## 快速开始

### 1. 部署

把 `skills/coc7e-keeper/` 与 `skills/coc-module-import/` 拷入你的 Hermes 技能目录（如 `~/AppData/Local/hermes/profiles/<profile>/skills/games/`），在 Hermes 中加载 `coc7e-keeper` 即可开始主持。

### 2. 准备项目根

`coc/` 是运行时目录，按你的实际部署位置调整 skill 内所有 `coc/...` 相对路径（示例命令都以仓库根为工作目录）：

```
coc/
├── mod/<模组名>/                 # 模组 PDF + 展示材料/地图（用户自备正版）
├── rules/                        # 规则书 PDF（用户自备正版）
├── build/
│   ├── extracted/                # 规则书提取文本（用户自备）
│   ├── modules/<模组名>.txt      # 模组提取文本（extract_module.py 生成）
│   └── guides/<模组名>/          # 场景级 guide（coc-module-import 生成）
├── saves/
│   ├── live.md                   # 实时状态
│   ├── characters/<角色名>.md    # 角色卡（永久）
│   └── <模组名>-<日期>.md        # 场末存档
└── references/adventures/索引.md # 模组清单（用户自建）
```

### 3. 导入第一个模组

```bash
python coc/scripts/extract_module.py "模组名"     # 提取文本（需 pip install pymupdf）
python coc/scripts/session_state.py init "模组名" # 初始化实时状态
```

然后让 LLM 按 `coc-module-import` skill 的流程通读提取文本，输出场景级 guide 到 `build/guides/<模组名>/`。

### 4. 开跑

```bash
python coc/scripts/dice.py --roll "1d100" --target 55   # 检定
python coc/scripts/session_state.py status              # 查看实时状态
python coc/scripts/session_state.py archive "模组名"    # 场末归档
```

## 内容与版权说明

- 本仓库**不含**任何规则书、模组 PDF 或模组剧情原文——`mod/`、`rules/`、`build/`、`saves/` 均为运行时目录，已在 `.gitignore` 中排除。
- `references/01-09` 为基于 CoC 7e 规则书整理的**个人速查笔记**（数值与规则摘要），供主持参考；完整规则请以正版规则书为准。
- 模组剧情内容（`references/adventures/`）由用户自备正版模组 PDF 后按导入流程生成，不入库。

## 许可证

[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)（署名-非商业性使用）

任何人可以自由复制、修改、分享本仓库内容，但必须保留署名，且**未经作者允许不得商用**。完整条款见 `LICENSE`。
