"""Rule routing for v3: phase and explicit scene rules decide the stable route."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .model import ContextState, phase


RULE_FILES = {
    "core-check": "skills/coc7e-keeper/references/01-核心检定.md",
    "character-creation": "skills/coc7e-keeper/references/02-角色创建.md",
    "skills": "skills/coc7e-keeper/references/03-技能表.md",
    "combat": "skills/coc7e-keeper/references/04-战斗.md",
    "sanity": "skills/coc7e-keeper/references/05-理智与疯狂.md",
    "chase": "skills/coc7e-keeper/references/06-追逐.md",
    "monsters": "skills/coc7e-keeper/references/07-怪物速查.md",
    "healing": "skills/coc7e-keeper/references/08-治疗与伤害.md",
    "keeper": "skills/coc7e-keeper/references/09-主持要点.md",
    "endgame": "skills/coc7e-endgame/SKILL.md",
}
RULE_ORDER = tuple(RULE_FILES)
PHASE_RULES = {"exploration": (), "combat": ("combat",), "sanity": ("sanity",), "chase": ("chase",), "healing": ("healing",), "endgame": ("endgame",)}
KEYWORDS = {
    "sanity": re.compile(r"\bSAN\b|理智|疯狂|恐惧", re.I),
    "healing": re.compile(r"急救|医学|治疗|包扎|重伤", re.I),
}


def rule_path(repository_root: Path, bundle: str) -> Path:
    if bundle not in RULE_FILES:
        raise ValueError(f"未知规则包: {bundle}")
    return repository_root / RULE_FILES[bundle]


def select_rule_bundles(state: ContextState, incoming_text: str = "") -> list[str]:
    selected: set[str] = set()
    for scene in state.scenes.values():
        selected.update(PHASE_RULES.get(phase(scene.get("phase", "exploration")), ()))
        selected.update(scene.get("rules", []))
    selected.update(name for name, pattern in KEYWORDS.items() if pattern.search(incoming_text or ""))
    selected.discard("core-check")
    unknown = selected.difference(RULE_FILES)
    if unknown: raise ValueError("未知规则包: " + ", ".join(sorted(unknown)))
    return [name for name in RULE_ORDER if name in selected]
