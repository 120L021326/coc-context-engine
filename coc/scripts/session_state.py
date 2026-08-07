#!/usr/bin/env python3
"""Retired v1 session-state command.

CoC Context Engine v3 owns live state through its four Hermes tools.  This
module deliberately has no writer for the former ``live.md`` format, so an
operator cannot accidentally recreate a v1 fallback after upgrading.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from console_io import safe_print
from runtime_paths import get_coc_root


RETIRED_MESSAGE = (
    "session_state.py 的 v1 live.md/archive 流程已移除；"
    "请在 Hermes 中使用 coc_context_session(save|resume|discard)。"
)


def status(root: Path) -> dict:
    path = root / "saves" / "context_state.json"
    if not path.is_file():
        return {"lifecycle": "idle"}
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("schema_version") != 3:
        return {"lifecycle": "retired-v1-state"}
    return {
        "lifecycle": "active",
        "module": value.get("module", ""),
        "characters": value.get("characters", []),
        "pending_beats": len(value.get("pending_beats", {})),
        "tick": (value.get("timeline") or {}).get("tick", 0),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="CoC Context Engine v3 状态只读检查")
    parser.add_argument("command", choices=["status", "init", "archive", "list"])
    parser.add_argument("module", nargs="?")
    parser.add_argument("--root")
    args = parser.parse_args()
    root = get_coc_root(args.root)
    if args.command == "status":
        safe_print(json.dumps(status(root), ensure_ascii=False, indent=2))
        return 0
    safe_print(RETIRED_MESSAGE)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
