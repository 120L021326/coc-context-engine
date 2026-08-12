# CoC Context Engine

> A compiler-style TRPG context runtime for Hermes — turn open-ended player language into finite intent programs, execute only the active branch, and commit mechanics, state, history, and narration atomically.

[![CI](https://github.com/120L021326/coc-context-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/120L021326/coc-context-engine/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Plugin](https://img.shields.io/badge/coc__frame-6.2.0-6C5CE7)
![Status](https://img.shields.io/badge/status-experimental-orange)
[![License](https://img.shields.io/badge/license-CC%20BY--NC%204.0-lightgrey.svg)](LICENSE)

[中文](#中文) · [English](#english)

---

## 中文

### 为什么做这个项目

CoC 跑团会同时积累大量模组文本、角色状态、规则、线索、关系、分头场景和对话历史。把这些内容永久塞进同一个模型会话，会让上下文越来越长，也容易出现位置矛盾、遗忘行动、重复掷骰和隐藏信息泄露。

本项目探索一种不同的边界：模型负责理解自然语言和剧情裁定，引擎负责控制流、机械确定性和状态一致性。玩家仍可自由表达，不需要学习命令语言；模型把一条消息编译成有限 Intent IR，引擎只执行当前可达分支。

```mermaid
flowchart LR
    A["玩家自然语言"] --> B["模型编译 Intent IR"]
    B --> C["静态校验：DAG、授权、引用、上限"]
    C --> D["惰性执行当前分支"]
    D --> E{"安全边界？"}
    E -- "需要同步/决策/上下文" --> F["行动门或 continuation"]
    E -- "可原子结算" --> G["Resolution Form v11"]
    F --> D
    G --> H["状态 + 事件 + 叙事事务"]
    H --> I["确定性交付给玩家"]
```

### 核心能力

- **开放自然语言，有限控制流**：顺序、条件、旅行、暂停和终止进入 DAG；具体行动仍是开放文本。
- **结构化建卡审查**：模型把角色概念按真实来源、能力层级、技术适配、背景机械声明和非标准技能进行语义分类；引擎按模组策略审批，不扫描自然语言关键词。
- **行动真实性预检**：玩家声明不能凭空创造物品或既成事实；不存在、不可接触、时代错误的资源在掷骰前拒绝。严重且无铺垫的角色断裂会先暂停确认，而不是直接写进世界。
- **资源引用硬校验**：使用具体随身物品、工具或武器的步骤提交 `required_resources`；引擎只接受角色档案中的精确标签或当前可接触的 tracked item，失败时原子回滚。
- **惰性分支**：`如果失败就威胁` 只有在前一步失败时激活，未选择分支不掷骰、不产生事实。
- **统一多角色行动门**：战斗、追逐和倒计时等待所有玩家控制且可行动的 PC；单角色是同一机制的集合大小为 1。
- **跨场景并行**：互不重叠的局部门可以并行；全局计时启动时无损合并，冻结骰点不会重掷。
- **完整 lifecycle**：`idle → preparing → active` 覆盖选模组、建卡、开局、保存、关闭、恢复和放弃。
- **CoC 7e 适配器**：能力/对抗检定、奖惩骰、幸运、孤注一掷、SAN、疯狂、成长、战斗与追逐。
- **有限上下文组装**：稳定前缀放字段字典和规则核心；Route 只放当前/目的地场景、相关角色和规则；Volatile 只放游标、门、表单与唯一下一调用。
- **原子叙事**：Form v11 同时提交步骤结果、持久效果和连续场景叙事；delivery guard 只交付已提交文本。
- **事件账本**：当前快照放现在，`events.jsonl` 追加记录因果、骰点和已交付正文。
- **私有内容隔离**：商业模组、规则正文、角色和存档默认不进入 Git。

### 六个公开工具

| 工具 | 唯一职责 |
|---|---|
| `coc_context_catalog` | 列出无剧透模组、角色和存档 |
| `coc_context_setup` | 选择资料、建卡与开局 |
| `coc_context_turn` | `compile / continue / advance / decide / revise / develop` |
| `coc_context_resolve` | 只填写引擎签发的 Form v11 |
| `coc_context_rules` | 按稳定 `source_id` 有界只读查询规则 |
| `coc_context_session` | 保存、关闭、恢复和放弃 |

所有工具根 Schema 都是严格 JSON object，阶段互斥。模型不直接编辑 `context_state.json`，也不自行预测行动门或分支。

### Intent IR 示例

玩家说：`小明使用话术向男人套话，如果失败威胁男人。`

```json
{
  "operation": "compile",
  "programs": [{
    "character": "小明",
    "entry_step_id": "talk",
    "steps": [
      {
        "step_id": "talk",
        "kind": "act",
        "intent": "使用话术向该男子套取信息",
        "source_fragment": "小明使用话术向男人套话",
        "mechanics": {
          "kind": "ability_check",
          "ability_ref": {"kind": "skill", "id": "fast_talk"}
        },
        "transitions": {
          "success": {"kind": "end"},
          "failure": {"kind": "step", "step_id": "threaten"}
        },
        "failure_policy": "accept_and_branch"
      },
      {
        "step_id": "threaten",
        "kind": "act",
        "intent": "威胁该男子交代信息",
        "source_fragment": "如果失败威胁男人",
        "mechanics": {
          "kind": "ability_check",
          "ability_ref": {"kind": "skill", "id": "intimidate"}
        },
        "transitions": {
          "success": {"kind": "end"},
          "failure": {"kind": "end"}
        }
      }
    ]
  }]
}
```

能力检定只需要技能引用。玩家显式点名技能时直接使用；玩家只描述方法时，模型在
存在真实不确定性且一个技能直接、唯一匹配时选择该技能，不枚举候选项。引擎固定补齐 `1d100`、普通难度、以
`step.intent` 为唯一检定目的、标准成长语境以及通用成功/失败边界；只有当前规则或
已加载事实明确要求更高难度时，IR 才额外填写 `difficulty`。

成功时只执行 `talk`；失败时引擎接受冻结失败并激活 `threaten`，随后才执行独立的恐吓检定。`intimidate` 是模型依据行动语义作出的唯一能力选择；引擎不靠“威胁”等字符串理解剧情，控制流来自模型编译出的、带玩家原文授权的 IR。

### 安装

前置条件：Python 3.10+、Hermes Agent 源码安装、一个可用模型 Provider。建议为跑团建立独立 Hermes profile，使日常任务不加载 CoC 上下文。

#### Windows PowerShell

```powershell
git clone https://github.com/120L021326/coc-context-engine.git
Set-Location coc-context-engine
python -m pip install -r requirements.txt
./scripts/install-hermes.ps1 `
  -HermesHome "$env:LOCALAPPDATA\hermes" `
  -ProfileHome "$env:LOCALAPPDATA\hermes\profiles\coc"
python coc/scripts/doctor.py
python coc/scripts/check_context_contracts.py
```

先用 `-DryRun` 查看复制目标。安装器会备份已有同名插件，但不会改写用户的 `config.yaml`。

#### WSL / Linux

```bash
git clone https://github.com/120L021326/coc-context-engine.git
cd coc-context-engine
python3 -m pip install -r requirements.txt
./scripts/install-hermes.sh \
  --hermes-home "$HOME/.hermes" \
  --profile-home "$HOME/.hermes/profiles/coc"
python3 coc/scripts/doctor.py
python3 coc/scripts/check_context_contracts.py
```

把 [`examples/hermes-config-coc-frame.yaml`](examples/hermes-config-coc-frame.yaml) 合并到独立 CoC profile。关键设置是：

```yaml
agent:
  reasoning_effort: low
  max_turns: 30
  coding_context: off
  disabled_toolsets: [kanban]
platform_toolsets:
  cli: [context_engine, no_mcp]
memory:
  memory_enabled: false
  user_profile_enabled: false
code_execution:
  max_tool_calls: 30
context:
  engine: coc_frame
compression:
  enabled: false
```

`platform_toolsets.cli` 的专用 allowlist 很重要：它让该 profile 只向模型暴露六个上下文工具，不注入终端、文件搜索、通用 Skills 或 MCP 工具。`coding_context: off` 防止因为工作目录恰好是 Git 仓库而切换成编码代理。安装器在显式传入 `ProfileHome` 时还会备份并同步当前 CoC `SOUL.md`；它仍不会修改 `config.yaml`。

升级 Hermes 通常不会删除 profile 或配置，但源码目录内手工放置的插件可能被覆盖。重新运行安装脚本即可；它会为被替换插件创建时间戳备份。

### 内容目录

- `coc/mod/`：合法持有的模组原文件，仅作为私有输入。
- `coc/rules/`：合法持有的规则书原文件，仅作为私有输入。
- `coc/build/guides/`：预处理后的场景 guide 和 manifest。
- `coc/build/rules/`：按章节拆分、带页码的受控规则源。
- `coc/saves/characters/`：canonical `character.json` 与派生 `core.md`。
- `coc/saves/sessions/`：结构化存档。
- `skills/`：运行、Keeper、导入与工作区职责说明。

这些运行内容由 `.gitignore` 隔离。不要提交受版权保护的 PDF、完整提取文本或个人存档。

### 开发与验证

```bash
python -m unittest discover -s tests -v
python coc/scripts/check_context_contracts.py
python coc/scripts/doctor.py
python -m compileall -q plugins coc/scripts
```

CI 还会检查六工具 Schema、当前版本、examples 运行时、引用完整性、Skill 校验和旧协议回流。

### 扩展其他规则系统

`trpg_kernel` 只拥有 DAG、执行游标、门、事务、账本和交付。新系统适配器需要定义 mechanic Schema、结果域、冻结方式和系统状态效果；不应把自然语言剧情判断搬进内核。当前公开工具仍以 `coc_` 命名，因此其他系统适配器属于路线图，而非已经稳定的公共 API。

### 当前限制

- 这是实验性上下文工程，不是已定型的通用跑团产品。
- 自然语言到 IR 仍由模型完成；Schema 和 Skills 能约束结构，不能形式化证明所有剧情裁定正确。
- 普通 Markdown guide 的语义边界仍依赖 Keeper 模型遵守；最终输出通过原子提交防止未提交状态漂移。
- 暂不实现 QQ 成员与角色身份绑定，也不自动超时或替玩家代打。

---

## English

### What it is

CoC Context Engine is an experimental compiler-style runtime for long-form TRPG sessions on Hermes. It keeps open-ended player language at the table while compiling sequencing and conditions into finite Intent Programs. The model owns story semantics; the engine owns control flow, frozen mechanics, synchronization, transactions, and delivery.

Key properties:

- finite, acyclic per-character programs with source authorization;
- lazy branches — inactive paths never roll or narrate;
- semantic mechanic selection — players may name a skill or simply describe an approach; the model selects at most one direct match while the engine never keyword-matches prose;
- shared global gates for combat, chases, and countdowns;
- independent local gates for non-overlapping split scenes;
- complete `idle | preparing | active` lifecycle;
- CoC 7e checks, opposed rolls, SAN, insanity, development, Luck, and pushed rolls;
- routed context rather than a permanently growing prompt;
- atomic Form v11 state-and-narration commits;
- append-only event history and crash-safe delivery buffers;
- private-by-default commercial content and saves.

### Quick start

```bash
git clone https://github.com/120L021326/coc-context-engine.git
cd coc-context-engine
python -m pip install -r requirements.txt
python coc/scripts/doctor.py
python coc/scripts/check_context_contracts.py
```

Install into a Hermes source checkout with `scripts/install-hermes.ps1` on Windows or `scripts/install-hermes.sh` on Linux/WSL, pass the dedicated CoC profile directory to install the current `SOUL.md`, then merge the example profile config. The recommended `platform_toolsets.cli: [context_engine, no_mcp]` allowlist exposes only the six compiler-runtime tools; `agent.coding_context: off` prevents repository cwd detection from injecting the generic coding-agent prompt. The installer backs up existing plugin/SOUL files and never rewrites user YAML.

### Architecture contract

The six tools are phase-specific: catalog, setup, turn compilation/management, Form v11 resolution, bounded rules lookup, and session persistence. `context_state.json` uses schema v6 and is never directly model-writable. `intent_ir_version=1` and `resolution_form_version=11` are independently versioned contracts.

The generic `trpg_kernel` owns program validation and execution boundaries. The CoC adapter owns dice and game-specific mechanics. Adding another rule system means implementing the adapter boundary, not adding keyword branches to the kernel.

### Contributing

Please keep changes general: add a reproducible failing trace, fix the IR/kernel/adapter or generated contract, and add a regression test. Scenario-name, NPC-name, or phrase-specific runtime branches are not accepted.

### License

Code and original documentation are released under [CC BY-NC 4.0](LICENSE). Third-party game materials are not included and remain subject to their own licenses and copyright.
