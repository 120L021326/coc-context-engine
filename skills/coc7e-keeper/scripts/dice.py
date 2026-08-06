#!/usr/bin/env python3
"""Compatibility entry point for the canonical CoC runtime dice script."""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path


def find_canonical_script() -> Path:
    candidates: list[Path] = []
    if os.environ.get("COC_ROOT"):
        candidates.append(Path(os.environ["COC_ROOT"]) / "scripts" / "dice.py")
    candidates.append(Path.cwd() / "coc" / "scripts" / "dice.py")
    candidates.append(Path(__file__).resolve().parents[3] / "coc" / "scripts" / "dice.py")

    current = Path(__file__).resolve()
    for candidate in candidates:
        resolved = candidate.expanduser().resolve()
        if resolved != current and resolved.is_file():
            return resolved
    searched = "\n  - ".join(str(path) for path in candidates)
    raise SystemExit(
        "找不到 canonical dice.py。请在仓库根运行，或设置 COC_ROOT。"
        f"\n已检查：\n  - {searched}"
    )


if __name__ == "__main__":
    canonical_script = find_canonical_script()
    scripts_dir = str(canonical_script.parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    runpy.run_path(str(canonical_script), run_name="__main__")
