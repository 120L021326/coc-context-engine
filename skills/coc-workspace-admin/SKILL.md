---
name: coc-workspace-admin
description: Use when 管理 CoC 工作目录：迁移/合并工作区、脚本与索引对账。
---

# CoC 工作目录管理（workspace admin）

与 `coc7e-keeper`（主持游戏）、`coc-module-import`（导入 PDF 建 guide）互补；本 skill 管工作区本身：定位、迁移、合并、对账。

## 规范布局（canonical layout）

```
<coc root>/
├── mod/<模组名>/            # 模组 PDF + 展示材料和地图/（中文文件名常见，务必引号）
├── build/guides/<模组名>/   # 场景级 guide：00-总览 + NN-场景 + 附录 + 核对笔记
├── build/modules/<模组名>.txt  # 模组提取文本
├── build/extracted/         # 规则书提取文本（keeper_01~16 等）
├── references/adventures/索引.md  # 模组登记表（唯一登记处）
├── saves/live.md            # 实时状态（场景指针/线索/调查员简表）
├── saves/<模组名>-<日期>.md # 场末存档
├── saves/characters/<角色名>.md  # 角色卡（跨模组永久）
└── scripts/                 # dice.py, extract_module.py, extract_docx_pkg.py, session_state.py
```

2026-08-04 起 canonical 位置 = `D:\hermes-project\coc`（C 盘副本已删）。**位置是状态**：以记忆条目 + 现场 `ls` 为准，不要在其他文件里硬编码盘符。

## 迁移/合并流程（两个 coc 目录合一）

1. **先摸清两边**：`find <src> -maxdepth 3 | sort` 看全貌；`du -sh` 看体积；分别读两边 `scripts/` 与 `references/adventures/索引.md` 判断哪边是主目录（内容全的一边为基底）。
2. **复制模组资产**：`mod/<模组名>/`、`build/modules/<模组名>.txt`、`build/guides/<模组名>/` 逐项 `cp -r`（中文路径必须加引号）。
3. **脚本对账**：`diff` 同名脚本；保留功能全的版本，但把硬编码路径改成可移植版（见下节）。
4. **索引合并**：以主目录索引为基底 `patch` 追加新模组行；保留原文件换行风格（CRLF 文件 patch 会自动保留）。
5. **验证**（删源之前必做）：两边文件数、体积一致（`find -type f | wc -l`、`du -sh`）；跑一次 `python scripts/session_state.py list` 自检路径推导。
6. **确认无误才删源**：`rm -rf <源目录>`，删除后 `ls` 确认不存在。
7. **更新记忆**：工作目录条目改写为新盘符，否则下次会话仍找旧盘。

## 脚本对账：session_state.py 可移植路径模式

陷阱：旧版把路径硬编码（如 `SAVES_DIR = r"D:\hermes-project\coc\saves"`），盘符一变就废、还误导新会话。
正确模式（基于 `__file__` 自动推导，放哪都能跑）：

```python
BASE = os.path.dirname(os.path.abspath(__file__))   # coc/scripts
COC = os.path.dirname(BASE)                          # coc/
SAVES_DIR = os.path.join(COC, "saves")
LIVE_PATH = os.path.join(SAVES_DIR, "live.md")
```

功能面：`init <模组名>` / `archive <模组名>` / `status` / `list` / `reset`；`archive` 同日已存在时加 `-HHMM` 后缀防覆盖。合并版已落在 `D:\hermes-project\coc\scripts\session_state.py`。

## 验证命令速查

```bash
find <dir> -type f | wc -l          # 文件数对比
du -sh <dir>                        # 体积对比
python scripts/session_state.py list  # 自检：正确列出 saves/ 内容即路径推导 OK
```

## 陷阱

- git-bash 用 `/d/...` 路径访问 D 盘；中文文件名/目录一律加引号。
- 删源目录是危险操作：**先完整验证再删**；删除后必须 `ls` 确认。
- 迁移完成后立刻更新记忆，否则后续会话仍按旧盘符找文件。
- 主持类 skill（coc7e-keeper）内部用相对路径 `coc/...`（cwd = coc 父目录），迁移盘符不影响它们——不需要改 skill，只改记忆。
- 规则书/角色卡/存档可能只存在于主目录（旧盘），迁移前 `find` 全貌，别漏 `saves/characters/`。
