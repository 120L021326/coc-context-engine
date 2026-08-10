# CoC Context Engine for Hermes

<p align="center">
  <strong>为长篇、多角色、强状态的 CoC 跑团构建可控上下文。</strong><br>
  A bounded-context and structured-narrative engine for long-running Call of Cthulhu games on Hermes.
</p>

<p align="center">
  <a href="https://github.com/120L021326/coc-context-engine/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/120L021326/coc-context-engine/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10--3.12-3776AB?logo=python&logoColor=white">
  <img alt="coc_frame" src="https://img.shields.io/badge/coc__frame-5.2.0-6f42c1">
  <img alt="Status" src="https://img.shields.io/badge/status-experimental-orange">
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-CC%20BY--NC%204.0-lightgrey"></a>
</p>

<p align="center"><a href="#中文">中文</a> · <a href="#english">English</a></p>

---

<a id="中文"></a>

## 中文

### 为什么需要上下文引擎？

CoC 跑团包含大量模组文本、复杂规则、角色状态、调查线索、分头行动和长期对话。把全部内容永久塞进同一对话，会逐渐带来剧情遗忘、人物串线、规则重复加载和自动压缩误伤关键资料等问题。

`coc_frame 5.2.0` 不把模型当成数据库。它在每次 API 请求前重新组装一个有明确边界的上下文包：

- 稳定前缀：主持人格、工具契约、完整字段字典、核心检定与技能表；
- 场景路由：当前角色所在场景、旅行目的地和结构化选择的规则包；
- 易变后缀：完整世界快照、当前行动门、相关事件、有界对话和本轮玩家输入。

旧场景在无人停留后退出当前 route，但已提交事实进入结构化状态与追加式事件账本。模型负责剧情语义；引擎只负责机械确定性、同步和状态一致性。

> 这是一个用于探索有限上下文组装、结构化世界状态和结构化剧情叙事的实验项目，不是已经定型的通用跑团产品。

### 核心能力

- **四个高层工具**：只公开 `catalog | setup | play | session`，不让模型直接编辑 JSON。
- **完整 lifecycle**：覆盖目录查询、选模组、建卡、开局、游玩、保存关闭、恢复和放弃。
- **单一世界快照**：位置、事实、角色认知、关系、剧情线、物品、机械状态、行动资格和时钟各有唯一字段。
- **多角色统一行动门**：一个角色是角色集合大小为 1 的特例；战斗、追逐和倒计时等待所有可行动 PC。
- **分头行动与全局时间线**：不同场景保持感知隔离；全局计时中每个可行动 PC 共享同一 tick。
- **场景级 guide 路由**：只加载当前情景需要的完整场景和规则，不通过玩家文本关键词裁定剧情。
- **冻结骰点与专属表单**：技能、难度、依据、stakes 和骰点在首次提交后冻结，不允许重掷或反向改写。
- **有界裁定**：明显事实不掷骰；信息检定只能交付当前 guide/状态已支持的结果边界，模型不能为了让行动“值得检定”而补造线索。
- **原子意图边界**：只结算玩家明确声明的动作；开门不自动进入、发现不自动取得，位置变化必须与结构化状态同步。
- **原子叙事交付**：outcomes、effects、叙事分组和 `delivery_text` 在同一事务提交；最终结果只出现一次。
- **追加式事件账本**：`events.jsonl` 保存不可修改的裁定、因果和效果，当前快照不会无限膨胀。
- **缓存友好**：稳定资料位于前缀，频繁变化的对话和状态位于后端，提高提示缓存命中率。

### 架构

```mermaid
flowchart LR
    U["玩家消息"] --> H["Hermes Agent"]
    H --> T["4 个 CoC 工具"]
    T --> S["schema v5 世界快照"]
    T --> E["追加式事件账本"]
    S --> A["coc_frame 组装器"]
    E --> A
    G["当前场景 guides"] --> A
    R["按需规则包"] --> A
    D["有界对话"] --> A
    A --> P["canonical → route → volatile"]
    P --> M["模型裁定"]
    M --> T
    T --> X["原子 delivery_text"]
    X --> U
```

典型玩家行动只需要一次 `submit` 和一次 `resolve`。旅行到尚未加载的目标场景时，第一次调用登记目标并加载 guide，第二次才由模型结合目标事实裁定抵达、受阻或仍在途中。

### 安装前提

- Windows 10/11，或 WSL/Linux；
- Python 3.10–3.12；
- 已安装并可运行的 [Hermes Agent](https://github.com/NousResearch/hermes-agent)；
- Git；
- 用户自行拥有并导入的模组材料。仓库不包含商业模组、受版权保护的规则书或个人存档。

### Windows 安装

```powershell
git clone https://github.com/120L021326/coc-context-engine.git
Set-Location coc-context-engine
python -m pip install -r requirements.txt

# 先查看将要部署的路径，再执行安装
.\scripts\install-hermes.ps1 -DryRun
.\scripts\install-hermes.ps1

hermes plugins enable coc-delivery-guard
python coc\scripts\doctor.py
```

脚本默认寻找 `%LOCALAPPDATA%\hermes\hermes-agent`。自定义 Hermes 目录时使用：

```powershell
.\scripts\install-hermes.ps1 -HermesHome "D:\path\to\hermes"
```

### WSL / Linux 安装

```bash
git clone https://github.com/120L021326/coc-context-engine.git
cd coc-context-engine
python3 -m pip install -r requirements.txt

bash scripts/install-hermes.sh --dry-run
bash scripts/install-hermes.sh

hermes plugins enable coc-delivery-guard
python3 coc/scripts/doctor.py
```

脚本默认寻找 `${HERMES_HOME:-$HOME/.hermes}/hermes-agent`。自定义目录时使用：

```bash
bash scripts/install-hermes.sh --hermes-home /path/to/hermes
```

两个安装脚本都会校验路径、备份已有插件并创建被 `.gitignore` 排除的运行目录，但**不会修改用户的 `config.yaml`**。

### Hermes 配置

把 [`examples/hermes-config-coc-frame.yaml`](examples/hermes-config-coc-frame.yaml) 合并到当前 Hermes profile。关键配置如下：

```yaml
agent:
  max_turns: 30
  reasoning_effort: low

code_execution:
  max_tool_calls: 30

context:
  engine: coc_frame

compression:
  enabled: false

plugins:
  enabled:
    - coc-delivery-guard
```

Context Engine 不会自动激活，必须显式设置 `context.engine: coc_frame`。随后从仓库根目录启动 Hermes；也可以设置：

```powershell
$env:COC_ROOT = (Resolve-Path .\coc).Path
```

```bash
export COC_ROOT="$(pwd)/coc"
```

修改配置或插件后重启 Hermes。开始测试时可输入“我想玩跑团”，确认 Agent 只调用一次 `coc_context_catalog`。

### 导入模组

把合法持有的 PDF 放入 `coc/mod/<模组名>/`，然后运行：

```bash
python coc/scripts/extract_module.py "<模组名>"
```

之后使用 [`coc-module-import`](skills/coc-module-import/SKILL.md) 的流程生成：

```text
coc/build/guides/<模组名>/
├── manifest.json
├── 00-总览.md
├── 01-开场.md
├── 02-场景.md
└── 附录-角色与怪物.md
```

`manifest.json` 必须提供无剧透简介和真实存在的 `entry_scene`。场景 guide 记录地点事实、条件内容、稳定实体 ID 和关联场景，但不建立机器剧情门禁；能否移动、开门或使用物品始终由 Keeper 结合当前状态裁定。

### 四工具速览

| 工具 | 用途 |
|---|---|
| `coc_context_catalog` | 查询无剧透模组、角色和存档目录 |
| `coc_context_setup` | 选择资料、创建角色并开始游戏 |
| `coc_context_play` | 提交行动、冻结检定、处理行动门并原子结算 |
| `coc_context_session` | 保存、恢复或明确放弃当前游戏 |

完整 JSON Schema 可在 [`examples/context-tools.schema.json`](examples/context-tools.schema.json) 查看；所有 operation 示例位于 [`examples/context-tool-calls.json`](examples/context-tool-calls.json)。

### 开发与验证

```bash
python coc/scripts/check_context_contracts.py
python -m unittest discover -s tests -v
python coc/scripts/doctor.py
```

更新唯一 Schema 源后，使用以下命令确定性刷新快照：

```bash
python coc/scripts/check_context_contracts.py --write
```

CI 在 Windows 和 Ubuntu、Python 3.10 与 3.12 上验证工具 Schema、examples、字段字典、版本一致性、真实工具冒烟流程和单元测试。

### 当前边界

- 不实现 QQ 成员与角色的一一绑定；群组输入按明确角色名处理。
- 引擎不使用自然语言关键词决定剧情结果，也不能证明任意自由文本的文学语义正确；剧情裁定仍由模型负责。
- 引擎可以硬限制工具调用、骰点和状态事务，但不能保证不同模型供应商生成的内部 reasoning 长度；建议使用 `reasoning_effort: low`，并以真实 trace 评估所选模型。
- 普通 Markdown guide 仍需要可靠的预处理质量和清晰的玩家可读/守秘人信息边界。
- `coc_delivery_guard` 是原子交付的 Hermes 侧保护；缺失时工具仍返回完整 `delivery_text`，但无法在宿主层强制替换模型输出。

欢迎通过 Issues 提交可复现的工具调用 trace、Schema 冲突或跨场景状态问题。请勿上传版权模组正文、个人 API key 或实际玩家隐私数据。

本项目采用 [CC BY-NC 4.0](LICENSE) 许可。

---

<a id="english"></a>

## English

### Why a context engine?

Long-running CoC games combine large scenario texts, dense rules, character state, clues, split parties, and an ever-growing conversation. Keeping all of that in one permanent prompt eventually causes forgotten facts, leaked knowledge between characters, duplicate rule loading, and destructive dialogue compression.

`coc_frame 5.2.0` rebuilds a bounded request package before every model call:

- **Canonical prefix:** Keeper behavior, tool contract, complete field dictionary, core checks, and skills;
- **Route:** active scene guides, pending destinations, and structurally selected rules;
- **Volatile suffix:** the complete current snapshot, action gate, relevant events, bounded dialogue, and current player message.

The model owns narrative semantics. The engine owns deterministic mechanics, synchronization, atomic state updates, and context selection.

> This repository is an experimental context-engineering project, not a finished general-purpose virtual tabletop product.

### Highlights

- Four high-level tools instead of direct JSON editing;
- A complete new-game, character-creation, play, save, close, resume, and discard lifecycle;
- One unambiguous field for each category of world state;
- The same action-gate model for one or many characters;
- Global combat/chase/countdown ticks across split scenes;
- Scene-level guide routing without narrative keyword matching;
- Frozen rolls, declared difficulty, structured adjudication basis, and predeclared stakes;
- Bounded adjudication: obvious facts do not roll, and information checks cannot manufacture facts beyond the loaded guide/state;
- Atomic intent boundaries: opening is not entering, discovery is not acquisition, and spatial narration must match structured state;
- Atomic outcomes, effects, narration grouping, and final delivery;
- An append-only event ledger plus a bounded current snapshot;
- A cache-friendly stable prefix and volatile suffix.

### Install on Windows

```powershell
git clone https://github.com/120L021326/coc-context-engine.git
Set-Location coc-context-engine
python -m pip install -r requirements.txt
.\scripts\install-hermes.ps1 -DryRun
.\scripts\install-hermes.ps1
hermes plugins enable coc-delivery-guard
python coc\scripts\doctor.py
```

The script detects `%LOCALAPPDATA%\hermes\hermes-agent`. Pass `-HermesHome` for a custom checkout.

### Install on WSL / Linux

```bash
git clone https://github.com/120L021326/coc-context-engine.git
cd coc-context-engine
python3 -m pip install -r requirements.txt
bash scripts/install-hermes.sh --dry-run
bash scripts/install-hermes.sh
hermes plugins enable coc-delivery-guard
python3 coc/scripts/doctor.py
```

The script detects `${HERMES_HOME:-$HOME/.hermes}/hermes-agent`. Pass `--hermes-home` for a custom checkout. Both installers back up existing plugin directories and never rewrite `config.yaml`.

### Configure Hermes

Merge [`examples/hermes-config-coc-frame.yaml`](examples/hermes-config-coc-frame.yaml) into the active Hermes profile. At minimum:

```yaml
agent:
  max_turns: 30
  reasoning_effort: low
code_execution:
  max_tool_calls: 30
context:
  engine: coc_frame
compression:
  enabled: false
plugins:
  enabled:
    - coc-delivery-guard
```

Run Hermes from the repository root, or point `COC_ROOT` to the repository's `coc` directory. Restart Hermes after plugin or configuration changes.

### Bring your own scenario

Copyrighted scenario books, commercial rules, personal saves, and player data are intentionally excluded. Put legally owned source files under `coc/mod/<module>/`, extract them with `coc/scripts/extract_module.py`, and follow the [`coc-module-import`](skills/coc-module-import/SKILL.md) workflow to create scene guides and a spoiler-free `manifest.json`.

### Tool surface

| Tool | Responsibility |
|---|---|
| `coc_context_catalog` | List spoiler-free modules, characters, and saves |
| `coc_context_setup` | Select resources, create characters, and start a game |
| `coc_context_play` | Submit actions, freeze checks, coordinate gates, and resolve atomically |
| `coc_context_session` | Save, resume, or discard a session |

See the generated [tool schemas](examples/context-tools.schema.json), [operation examples](examples/context-tool-calls.json), and the detailed [context-engine design](docs/上下文工程说明.md).

### Development

```bash
python coc/scripts/check_context_contracts.py
python -m unittest discover -s tests -v
python coc/scripts/doctor.py
```

CI runs on Windows and Ubuntu with Python 3.10 and 3.12. It verifies public schemas, examples, field documentation, version alignment, a real temporary runtime flow, and the complete test suite.

The engine can hard-limit tool calls, rolls, and state transactions, but it cannot guarantee the amount of internal reasoning generated by every model provider. Use `reasoning_effort: low` and evaluate the selected model with real traces.

Reproducible traces and structural bug reports are welcome. Do not attach copyrighted scenario text, API keys, or player private data.

Licensed under [CC BY-NC 4.0](LICENSE).
