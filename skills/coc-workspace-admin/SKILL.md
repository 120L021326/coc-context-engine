---
name: coc-workspace-admin
description: 管理 CoC AI Keeper 运行时工作区时使用，包括定位或迁移 coc 根目录、合并模组与存档、核对脚本和索引、执行环境自检。
---

# CoC 工作区管理

管理 `coc7e-keeper` 的运行时目录。默认从脚本位置推导 `coc/` 根；需要覆盖时使用 `--root <路径>` 或 `COC_ROOT`。不得在脚本或 Skill 中记录固定盘符。

## 规范布局

```text
coc/
├── mod/<模组名>/
├── build/modules/<模组名>.txt
├── build/guides/<模组名>/
├── build/modules/
├── references/adventures/索引.md
├── saves/context_state.json
├── saves/events.jsonl
├── saves/event_index.json
├── saves/sessions/<存档 ID>/
├── saves/characters/<角色名>/character.json
├── saves/characters/<角色名>/core.md
└── scripts/
```

## 定位与自检

从仓库根运行：

```bash
python coc/scripts/doctor.py
python coc/scripts/session_state.py status
```

若只拿到独立的 `coc/` 目录，可在任意位置运行其中的脚本；脚本会用 `__file__` 定位根目录。不要依赖当前工作目录猜测盘符。

## 迁移

1. 只读列出源目录和目标目录的文件、数量与总体积。
2. 以内容完整的一边为目标基底。
3. 分别复制 `coc/mod/`、`coc/build/`、`coc/references/`、`coc/saves/`；同名文件先比较内容，不盲目覆盖。
4. 保留目标的 canonical `coc/scripts/`，除非已逐个比较并确认源脚本更新。
5. 合并 `coc/references/adventures/索引.md`，不要复制出第二份索引。
6. 运行 `doctor.py`、测试骰子，并列出存档。
7. 比较迁移前后的文件数和体积。只有用户明确授权时才能删除源目录。

## 合并规则

- 角色卡：同名时保留双方，先人工比较 HP、SAN、物品和成长标记。
- `context_state.json`：schema v6 单一 lifecycle、世界快照与 Intent Program 游标；`events.jsonl` 是活动局追加式事件账本；`event_index.json` 是可由账本重建的结构引用索引。命名存档同时保存三者。
- 角色档案：`<角色>/character.json` 是唯一可写事实源，`core.md` 是确定性阅读视图。运行时工作区只接受这一结构；发现其他结构时停止并报告，不读取或自动改写。
- 场末存档：同名时保留双方并添加时间后缀。
- guide：按模组整体比较；禁止把两种版本的场景文件静默混在一起。
- 提取文本和正版材料：通过文件大小或哈希核对，避免不完整复制。

## 路径实现约定

所有运行时脚本复用 `coc/scripts/runtime_paths.py`：显式 `--root` 优先，其次 `COC_ROOT`，最后使用脚本所在目录。新增脚本也必须遵守这一规则。

## 安全边界

- 中文和带空格路径始终使用引号。
- 删除前必须验证解析后的绝对路径位于用户指定的源目录中。
- 不删除角色卡、存档、正版 PDF 或展示材料来“解决冲突”。
- 迁移结果尚未验证时，保留源目录。
