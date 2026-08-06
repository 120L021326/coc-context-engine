#!/usr/bin/env python3
"""Initialize, inspect, and archive the Markdown state of a CoC session."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from runtime_paths import get_coc_root, validate_component


TEMPLATE = """# 实时状态（live）· {module}

> 最后同步：{timestamp} ｜ 场景指针：{scene}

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


def now() -> datetime:
    return datetime.now()


def _console_print(
    *values: object,
    sep: str = " ",
    end: str = "\n",
    file=None,
) -> None:
    """Print without crashing when a legacy console cannot encode Unicode."""
    stream = file if file is not None else sys.stdout
    message = sep.join(str(value) for value in values) + end
    try:
        stream.write(message)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        escaped = message.encode(encoding, errors="backslashreplace").decode(encoding)
        stream.write(escaped)


def format_time(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M")


def state_paths(root: Path) -> tuple[Path, Path]:
    saves_dir = root / "saves"
    return saves_dir, saves_dir / "live.md"


def context_state_path(root: Path) -> Path:
    return root / "saves" / "context_state.json"


def init_context_state(module: str, scene: str, root: Path) -> Path:
    path = context_state_path(root)
    state = {
        "active_npcs": [],
        "active_players": [],
        "character_states": {},
        "commit_tracking_started": False,
        "dialogue_floor_turn": 0,
        "known_clues": [],
        "last_committed_turn": 0,
        "module": module,
        "pending": [],
        "phase": "exploration",
        "rule_bundles": [],
        "scene": scene,
        "scene_history": {},
        "scene_summary": "",
        "schema_version": 1,
        "unrevealed": [],
    }
    path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


def init_live(
    module: str,
    root: Path,
    scene: str = "（开场后填写场景文件名）",
    at: datetime | None = None,
    announce: bool = True,
) -> Path:
    module = validate_component(module, "模组名") if module else ""
    saves_dir, live_path = state_paths(root)
    saves_dir.mkdir(parents=True, exist_ok=True)
    content = TEMPLATE.format(
        module=module,
        timestamp=format_time(at or now()),
        scene=scene,
    )
    live_path.write_text(content, encoding="utf-8")
    init_context_state(module, scene, root)
    if announce:
        _console_print(f"[OK] 已初始化 {live_path}")
    return live_path


def _archive_candidates(saves_dir: Path, module: str, at: datetime):
    yield saves_dir / f"{module}-{at:%Y-%m-%d}.md"
    timestamp_base = saves_dir / f"{module}-{at:%Y-%m-%d-%H%M%S}.md"
    yield timestamp_base
    counter = 2
    while True:
        yield saves_dir / f"{module}-{at:%Y-%m-%d-%H%M%S}-{counter}.md"
        counter += 1


def archive(module: str, root: Path, at: datetime | None = None) -> Path:
    module = validate_component(module, "模组名")
    saves_dir, live_path = state_paths(root)
    if not live_path.exists():
        raise FileNotFoundError("coc/saves/live.md 不存在，请先运行 init")
    content = live_path.read_text(encoding="utf-8")
    archive_time = at or now()

    destination: Path | None = None
    for candidate in _archive_candidates(saves_dir, module, archive_time):
        if candidate.with_suffix(".context.json").exists():
            continue
        try:
            with candidate.open("x", encoding="utf-8") as stream:
                stream.write(content)
            destination = candidate
            break
        except FileExistsError:
            continue
    assert destination is not None

    context_path = context_state_path(root)
    if context_path.exists():
        context_destination = destination.with_suffix(".context.json")
        with context_destination.open("x", encoding="utf-8") as stream:
            stream.write(context_path.read_text(encoding="utf-8"))

    _console_print(f"[OK] 已归档 -> {destination}")
    init_live(module, root, at=archive_time, announce=False)
    _console_print("[OK] live.md 已重置（新会话继续使用）")
    return destination


def status(root: Path) -> str:
    _, live_path = state_paths(root)
    if not live_path.exists():
        raise FileNotFoundError("coc/saves/live.md 不存在")
    modified = datetime.fromtimestamp(live_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    content = live_path.read_text(encoding="utf-8")
    output = f"=== live.md（文件修改时间 {modified}）===\n\n{content}"
    context_path = context_state_path(root)
    if context_path.exists():
        context = json.loads(context_path.read_text(encoding="utf-8"))
        output += "\n\n=== context_state.json ===\n\n"
        output += json.dumps(context, ensure_ascii=False, indent=2, sort_keys=True)
    _console_print(output)
    return output


def reset(root: Path) -> Path:
    path = init_live("", root, announce=False)
    _console_print("live.md 已重置（角色卡未动）。")
    return path


def list_saves(root: Path) -> list[Path]:
    saves_dir, _ = state_paths(root)
    if not saves_dir.is_dir():
        _console_print(f"saves/ 不存在: {saves_dir}")
        return []
    _console_print(f"saves/ 内容（{saves_dir}）：")
    files = sorted(
        (path for path in saves_dir.rglob("*") if path.is_file()),
        key=lambda path: str(path.relative_to(saves_dir)).casefold(),
    )
    for path in files:
        relative = path.relative_to(saves_dir)
        modified = datetime.fromtimestamp(path.stat().st_mtime).strftime("%m-%d %H:%M")
        _console_print(f"  - {relative}  ({modified})")
    return files


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CoC 会话实时状态管理")
    parser.add_argument(
        "--root",
        help="coc 运行时根；默认由脚本位置推导，也可使用 COC_ROOT 环境变量",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    init_parser = subparsers.add_parser("init", help="初始化 live.md")
    init_parser.add_argument("module", help="模组名")
    init_parser.add_argument("--scene", default="（开场后填写场景文件名）", help="当前场景 guide 文件名")
    subparsers.add_parser("archive", help="归档 live.md 为场末存档").add_argument("module")
    subparsers.add_parser("status", help="查看 live.md")
    subparsers.add_parser("list", help="列出 saves/ 内容")
    subparsers.add_parser("reset", help="重置 live.md 骨架（不清角色卡）")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    root = get_coc_root(args.root)
    try:
        if args.command == "init":
            init_live(args.module, root, args.scene)
        elif args.command == "archive":
            archive(args.module, root)
        elif args.command == "status":
            status(root)
        elif args.command == "list":
            list_saves(root)
        elif args.command == "reset":
            reset(root)
    except (FileNotFoundError, ValueError) as exc:
        _console_print(f"错误: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
