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
- `coc_frame`：Hermes Context Engine；每轮重组有边界、可缓存、只压缩对话的上下文包。

## 目录结构

```text
coc-ai-keeper/
├── coc/                          # 可整体移动的运行时根
│   └── scripts/
│       ├── runtime_paths.py      # 统一的运行时根解析
│       ├── console_io.py         # 跨平台安全控制台输出
│       ├── doctor.py             # 环境自检
│       ├── dice.py               # CoC 7e 骰子
│       ├── extract_module.py     # PDF → 带页码标记文本
│       ├── extract_docx_pkg.py   # DOCX/Word 包 → 文本
│       ├── session_state.py      # live/context_state 初始化、查看和归档
│       └── context_frame_preview.py # 离线预览实际上下文包
├── plugins/context_engine/
│   └── coc_frame/                # Hermes 上下文选择插件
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
│   └── guides/<模组名>/                # manifest.json + 场景级 guide
├── saves/
│   ├── live.md                         # 当前会话的精简状态
│   ├── context_state.json               # 上下文路由与动态事实权威状态
│   ├── preparation_state.json           # 未开局的模组/角色/建卡准备状态
│   ├── characters/<角色名>.md          # 跨会话角色卡
│   ├── sessions/<存档ID>/               # manifest + state + live 命名存档
│   └── <模组名>-<日期>.md              # 旧版 fallback 归档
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

输出统一位于 `coc/build/modules/<模组名>.txt`。然后让 Agent 按 `coc-module-import` 将全文整理为 `coc/build/guides/<模组名>/` 下的 `manifest.json`、总览和场景文件。

## 开始和保存游戏

启用 `coc_frame` 后，Agent 会先主动询问并记录单人/多人模式，再分别列出模组、永久角色和存档；模式、模组与角色按任意顺序写入准备大厅，玩家明确开始后才根据 manifest 入口加载剧情。暂停时先提交事实，再创建命名存档并关闭活动局；新对话按存档 ID 原子恢复。`coc_context_start_session` 保留为模式、模组、角色和开始意图均已明确时的一步式兼容入口。

主要生命周期工具：

```text
coc_context_list_modules / list_characters / list_saves
coc_context_prepare_session → coc_context_begin_session
coc_context_submit_actions → coc_context_resolve_cycle  # 多人批量登记与原子结算
coc_context_save_session(close=true) → coc_context_resume_session
```

多人正常回合不再逐角色串联 `action_cycle → status → move → route → commit → complete`。一条已经包含全员确定性动作的消息（包括分头行动）可由 `coc_context_resolve_cycle` 一次提交；需要骰点时固定为 `submit_actions → dice.py → resolve_cycle`。旧的 action/move/route/commit 工具继续保留给撤回、纠错和兼容恢复。

以下命令只作为手工管理或未启用 Context Engine 时的兼容入口：

```bash
python coc/scripts/session_state.py init "模组名" --scene "01-开场.md"
python coc/scripts/session_state.py status
python coc/scripts/dice.py --roll "1d100" --target 55 --difficulty hard
python coc/scripts/session_state.py archive "模组名"
```

旧 `archive` 使用独占创建，连续归档不会覆盖已有文件，但启用 `coc_frame` 时应使用结构化 lifecycle 工具。

## Hermes 上下文工程

完整设计、每轮选择时序和跑团示例见 [`docs/上下文工程说明.md`](docs/上下文工程说明.md)；启用方法、配置样例和插件接口说明见 [`plugins/context_engine/coc_frame/README.md`](plugins/context_engine/coc_frame/README.md)。初始化一局游戏后，可以先离线查看实际将交给模型的消息：

```bash
python coc/scripts/context_frame_preview.py --incoming "我检查房门" --summary
```

插件不会把 Hermes 的累计对话原样发给模型，而是在**每次模型调用前**组装三帧：

| 顺序 | 帧 | 内容 | 何时变化 |
|---|---|---|---|
| 1 | canonical | Keeper 协议、核心检定、模组总览、角色/怪物附录、玩家固定设定 | 权威文件或出场玩家改变时 |
| 2 | route | 所有当前场景、核对笔记、各场景阶段完整规则、当前 NPC | 场景分组、阶段、规则包或出场 NPC 改变时 |
| 3 | volatile | `context_state.json`、`live.md`、角色数值、本轮工具结果、当前输入和对话窗口 | 几乎每轮 |

这样 canonical 和 route 形成稳定前缀，频繁变化的内容固定放在末尾。战斗规则只按路由装入一次；多人模式规则会自动、持续装入。角色分头时 Route 同时保留所有仍有人停留的场景，无人场景才被卸载。

只有已经通过 `coc_context_commit` 提交为持久状态的旧对话允许被摘录或移出请求。未提交对话放不进预算时会明确报错；规则、剧情总览、当前场景、角色设定和状态文件都不会被截断。场景切换由 `coc_context_transition_scene` 原子更新 JSON 与 `live.md`，把旧场景摘要保存到 `scene_history`，并用 `dialogue_floor_turn` 建立硬边界，使旧场景逐字对话也不再进入新场景请求。

idle 时引擎封闭失败并保留玩家输入和本轮工具轨迹。准备大厅只装入 Keeper 协议、已选角色和必要建卡规则，绝不装入模组总览或场景。正式开局、恢复和场景切换均原子更新活动状态；跨 Hermes 新对话时只重置对话轮次游标，已提交的剧情事实保持不变。

`play_mode=multiplayer` 时，探索、交谈、追逐和战斗都先收齐所有能行动角色的声明；收齐前工具层拒绝阶段推进、剧情事实提交和场景移动。统一结算可按 `scene_groups` 分别处理不同地点；结算后必须重新提交，并用覆盖所有角色的 `resolution_summary` 暂存完成请求。只有最终回复原样交付这份结果后才开启下一行动周期，因此不会在同一工具循环里清空旧动作、重复登记当前输入。QQ 群成员与角色的现实身份绑定暂不实现，玩家仍使用 `【角色名】` 署名。

配置样例同时关闭 Hermes 的独立 gateway transcript hygiene；这不影响 `coc_frame` 每次请求执行，但可以避免另一个压缩器绕过本项目的提交边界改写累计对话。

## 测试

测试不依赖 PyMuPDF，覆盖：

- 骰子表达式、奖惩骰、成功等级和困难/极限难度；
- 运行时根定位与模组名路径安全；
- DOCX 文本提取；
- 会话初始化与同秒多次归档防覆盖；
- canonical 骰子与 Skill 兼容入口。
- 三帧稳定性、规则去重、场景卸载、对话提交边界和预算封闭失败。
- manifest 校验、非剧透模组/角色/存档目录、任意顺序准备、原子开局/存档/恢复和活动局防覆盖。
- 跨 Hermes 对话游标重置、准备态剧情隔离和旧归档恢复兼容。

GitHub Actions 会在 Windows 和 Ubuntu、Python 3.10/3.12 上运行同一套测试。

## 内容与版权

本仓库不包含规则书、商业模组或模组剧情原文。规则速查为个人整理摘要，完整规则以正版规则书为准。`examples/` 仅包含原创的最小演示内容。

许可证：[CC BY-NC 4.0](LICENSE)（署名—非商业性使用）。
