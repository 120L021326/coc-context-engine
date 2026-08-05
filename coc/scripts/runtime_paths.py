#!/usr/bin/env python3
"""Shared path helpers for CoC runtime scripts."""

from __future__ import annotations

import os
from pathlib import Path


ENV_COC_ROOT = "COC_ROOT"


def get_coc_root(explicit: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the runtime root.

    Resolution order: explicit CLI value, COC_ROOT environment variable, then
    the parent directory of this scripts/ folder.
    """

    raw = explicit or os.environ.get(ENV_COC_ROOT)
    if raw:
        return Path(raw).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


def validate_component(value: str, label: str = "名称") -> str:
    """Validate a user-provided value before using it as one path segment."""

    value = value.strip()
    if not value or value in {".", ".."}:
        raise ValueError(f"{label}不能为空或为 . / ..")
    if Path(value).name != value or any(sep in value for sep in ("/", "\\")):
        raise ValueError(f"{label}不能包含路径分隔符: {value}")
    return value
