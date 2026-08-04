#!/usr/bin/env python3
"""CoC 会话实时状态（live）管理脚本。

解决「角色档案与剧情进度没有及时本地更新」的问题：
守秘人（模型）在游戏过程中随时更新 saves/live.md（场景指针/线索/调查员状态），
本脚本负责骨架初始化、场末归档、状态查看。

用法:
  python session_state.py init <模组名>    # 创建/重置 saves/live.md 骨架
  python session_state.py archive <模组名>  # live.md → saves/<模组名>-<日期>.md 并重置
  python session_state.py status            # 打印 live.md 内容与最后同步时间
  python session_state.py list              # 列出 saves/ 下存档与角色卡
  python session_state.py reset             # 重置 live.md（不清角色卡）

约定:
  - 路径自动推导：以本脚本所在目录 coc/scripts 定位 coc/，不依赖盘符
  - live.md 位置: <coc>/saves/live.md（实时，每场一个）
  - 角色卡:      <coc>/saves/characters/<角色名>.md（跨场永久）
  - 场末存档:    <coc>/saves/<模组名>-<YYYY-MM-DD>.md
"""
import argparse
import os
import sys
import shutil
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))   # coc/scripts
COC = os.path.dirname(BASE)                          # coc/
SAVES_DIR = os.path.join(COC, "saves")
LIVE_PATH = os.path.join(SAVES_DIR, "live.md")

TEMPLATE = """# 实时状态（live）· {module}

> 最后同步：{ts} ｜ 场景指针：{scene}

## 当前场景
- 正在发生：
- 玩家已知线索（可展示）：
- 守秘人未揭示（禁止进入玩家选项）：

## 调查员
| 角色 | HP | SAN | MP | Luck | 状态 |
|---|---|---|---|---|---|
|  |  |  |  |  |  |

## 待办 / 出口
-

## 本场简史
-
"""


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def init_live(module, scene="（开场后填写场景文件名）"):
    os.makedirs(SAVES_DIR, exist_ok=True)
    with open(LIVE_PATH, "w", encoding="utf-8") as f:
        f.write(TEMPLATE.format(module=module, ts=now(), scene=scene))
    print(f"[✓] 已初始化 {LIVE_PATH}")


def archive(module):
    if not os.path.exists(LIVE_PATH):
        sys.exit("错误: saves/live.md 不存在，先运行 init")
    date = datetime.now().strftime("%Y-%m-%d")
    dest = os.path.join(SAVES_DIR, f"{module}-{date}.md")
    with open(LIVE_PATH, encoding="utf-8") as f:
        content = f.read()
    # 防覆盖：同日已有存档则加时间后缀
    if os.path.exists(dest):
        dest = os.path.join(SAVES_DIR, f"{module}-{date}-{datetime.now():%H%M}.md")
    with open(dest, "w", encoding="utf-8") as f:
        f.write(content)
    init_live(module)  # 重置 live.md
    print(f"[✓] 已归档 → {dest}\n[✓] live.md 已重置（新会话继续用）")


def status():
    if not os.path.exists(LIVE_PATH):
        sys.exit("saves/live.md 不存在")
    mtime = datetime.fromtimestamp(os.path.getmtime(LIVE_PATH)).strftime("%Y-%m-%d %H:%M")
    print(f"=== live.md（最后同步 {mtime}）===\n")
    with open(LIVE_PATH, encoding="utf-8") as f:
        print(f.read())


def reset():
    os.makedirs(SAVES_DIR, exist_ok=True)
    with open(LIVE_PATH, "w", encoding="utf-8") as f:
        f.write(TEMPLATE.format(module="", ts=now(), scene="（开场后填写场景文件名）"))
    print("live.md 已重置（角色卡未动）。")


def list_saves():
    if not os.path.isdir(SAVES_DIR):
        sys.exit("saves/ 不存在")
    print(f"saves/ 内容（{SAVES_DIR}）：")
    for root, dirs, files in os.walk(SAVES_DIR):
        for fn in sorted(files):
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, SAVES_DIR)
            mtime = datetime.fromtimestamp(os.path.getmtime(p)).strftime("%m-%d %H:%M")
            print(f"  - {rel}  ({mtime})")


def main():
    ap = argparse.ArgumentParser(description="CoC 会话实时状态管理")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser("init", help="初始化 live.md")
    p_init.add_argument("module", help="模组名")
    p_init.add_argument("--scene", default="（开场后填写场景文件名）", help="当前场景 guide 文件名")
    sub.add_parser("archive", help="归档 live.md 为场末存档").add_argument("module")
    sub.add_parser("status", help="查看 live.md")
    sub.add_parser("list", help="列出 saves/ 内容")
    sub.add_parser("reset", help="重置 live.md 骨架（不清角色卡）")
    args = ap.parse_args()
    if args.cmd == "init":
        init_live(args.module, args.scene)
    elif args.cmd == "archive":
        archive(args.module)
    elif args.cmd == "status":
        status()
    elif args.cmd == "list":
        list_saves()
    elif args.cmd == "reset":
        reset()


if __name__ == "__main__":
    main()
