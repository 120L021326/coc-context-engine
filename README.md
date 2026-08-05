# CoC 7e AI 守秘人（Keeper）Skill 包

为 LLM Agent（以 [Hermes Agent](https://hermes-agent.nousresearch.com/docs) 为参考实现）设计的《克苏鲁的呼唤》第七版主持 Skill 集。AI 可担任守秘人、扮演 NPC、裁定规则、真实掷骰，并持久追踪调查员状态与剧情进度。

## 功能

- `coc7e-keeper`：叙事主持、规则裁定、信息隔离、状态同步、单人/多人适配和主线推进纪律。
- `SOUL.md`：可选的 AI 守秘人人格定义。
- `references/01-09`：按需加载的检定、建卡、技能、战斗、理智、追逐、怪物、伤害和主持速查。
- `coc-module-import`：PDF/DOCX → 提取文本 → 场景级 guide。
- `coc7e-endgame`：主线完成后的 Replay、后日谈与结算。
- `coc-workspace-admin`：工作区定位、迁移、合并与自检。
- `coc/scripts/`：骰子、PDF/DOCX 提取、会话状态和环境诊断工具。

## 目录结构

```text
coc-ai-keeper/
├── coc/                          # 可整体移动的运行时根
│   └── scripts/
│       ├── runtime_paths.py      # 统一的运行时根解析
│       ├── doctor.py             # 环境自检
│       ├── dice.py               # CoC 7e 骰子
│       ├── extract_module.py     # PDF → 带页码标记文本
│       ├── extract_docx_pkg.py   # DOCX/Word 包 → 文本
│       └── session_state.py      # live.md 初始化、查看和归档
├── skills/
│   ├── coc7e-keeper/
│   ├── coc-module-import/
│   ├── coc7e-endgame/
│   └── coc-workspace-admin/
├── examples/                     # 无版权的上下文控制示例
└── tests/                        # 标准库 unittest 测试
```

## 路径契约

所有文档和命令均以**仓库根目录为当前工作目录**，运行时路径统一写成 `coc/...`。

每个运行时脚本按以下顺序确定 `coc` 根：

1. 命令行 `--root <路径>`；
2. 环境变量 `COC_ROOT`；
3. 脚本自身所在的 `coc/scripts/` 的父目录。

因此整个 `coc/` 可以移动，不需要修改脚本中的盘符。普通使用不必传 `--root`。

## 安装与自检

```bash
python -m pip install -r requirements.txt
python coc/scripts/doctor.py
python -m unittest discover -s tests -v
```

将 `skills/` 下所需 Skill 复制到 Agent 的技能目录。运行时必须保留 `coc/scripts/`；`skills/coc7e-keeper/scripts/dice.py` 是兼容入口，会转发到唯一的 canonical 实现 `coc/scripts/dice.py`。

## 运行时目录

用户自备内容位于 `coc/`：

```text
coc/
├── mod/<模组名>/                      # PDF/DOCX + 展示材料和地图/
├── rules/                              # 正版规则书 PDF
├── build/
│   ├── extracted/                      # 规则书提取文本
│   ├── modules/<模组名>.txt            # 模组提取文本
│   └── guides/<模组名>/                # 场景级 guide
├── saves/
│   ├── live.md                         # 当前会话的精简状态
│   ├── characters/<角色名>.md          # 跨会话角色卡
│   └── <模组名>-<日期>.md              # 场末归档
└── references/adventures/索引.md       # 用户自己的模组索引
```

这些目录由 `.gitignore` 排除，不会意外提交正版内容和个人存档。

## 导入模组

PDF 模组：

```bash
python coc/scripts/extract_module.py "模组名"
python coc/scripts/extract_module.py "模组名" --all  # 同时显示章节边界候选
```

Word 模组包：

```bash
python coc/scripts/extract_docx_pkg.py "模组名"
python coc/scripts/extract_docx_pkg.py --input "某个目录或文件.docx" --output "输出.txt"
```

输出统一位于 `coc/build/modules/<模组名>.txt`。然后让 Agent 按 `coc-module-import` 将全文整理为 `coc/build/guides/<模组名>/` 下的场景文件。

## 开始和保存游戏

```bash
python coc/scripts/session_state.py init "模组名" --scene "01-开场.md"
python coc/scripts/session_state.py status
python coc/scripts/dice.py --roll "1d100" --target 55 --difficulty hard
python coc/scripts/session_state.py archive "模组名"
```

`archive` 使用独占创建，连续归档不会覆盖已有文件。

## 测试

测试不依赖 PyMuPDF，覆盖：

- 骰子表达式、奖惩骰、成功等级和困难/极限难度；
- 运行时根定位与模组名路径安全；
- DOCX 文本提取；
- 会话初始化与同秒多次归档防覆盖；
- canonical 骰子与 Skill 兼容入口。

GitHub Actions 会在 Windows 和 Ubuntu、Python 3.10/3.12 上运行同一套测试。

## 内容与版权

本仓库不包含规则书、商业模组或模组剧情原文。规则速查为个人整理摘要，完整规则以正版规则书为准。`examples/` 仅包含原创的最小演示内容。

许可证：[CC BY-NC 4.0](LICENSE)（署名—非商业性使用）。
