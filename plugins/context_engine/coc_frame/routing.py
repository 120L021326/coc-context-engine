"""Deterministic phase and rule-bundle routing."""

from __future__ import annotations

import re
from pathlib import Path

from .model import ContextState, PHASES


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
    "multiplayer": "skills/coc7e-keeper/references/多人模式.md",
    "endgame": "skills/coc7e-endgame/SKILL.md",
}

RULE_ORDER = tuple(RULE_FILES)

PHASE_RULES = {
    "exploration": (),
    "combat": ("combat",),
    "sanity": ("sanity",),
    "chase": ("chase",),
    "healing": ("healing",),
    "character_creation": ("character-creation", "skills"),
    "endgame": ("endgame",),
}

_KEYWORD_RULES = {
    "combat": re.compile(r"战斗|攻击|开枪|射击|挥刀|挥拳|反击|闪避|格斗|伤害|先攻", re.I),
    "sanity": re.compile(r"\bSAN\b|理智|疯狂|恐惧症|躁狂|恐怖检定", re.I),
    "chase": re.compile(r"追逐|追赶|逃跑|追车|追上|甩开", re.I),
    "healing": re.compile(r"急救|医学|治疗|包扎|重伤|濒死|恢复\s*HP", re.I),
    "character-creation": re.compile(r"建卡|创建角色|调查员创建|职业技能点", re.I),
}


def normalize_phase(value: str) -> str:
    phase = str(value).strip().lower()
    if phase not in PHASES:
        raise ValueError(f"未知阶段: {value}")
    return phase


def infer_rule_bundles(text: str) -> set[str]:
    return {bundle for bundle, pattern in _KEYWORD_RULES.items() if pattern.search(text or "")}


def select_rule_bundles(state: ContextState, incoming_text: str) -> list[str]:
    selected = set(PHASE_RULES.get(state.phase, ()))
    for scene_state in state.scene_states.values():
        if isinstance(scene_state, dict):
            selected.update(PHASE_RULES.get(str(scene_state.get("phase", "")), ()))
    if state.play_mode == "multiplayer":
        selected.add("multiplayer")
    selected.update(state.rule_bundles)
    selected.update(infer_rule_bundles(incoming_text))
    selected.discard("core-check")  # core-check lives in the canonical frame.
    unknown = selected.difference(RULE_FILES)
    if unknown:
        raise ValueError(f"未知规则包: {', '.join(sorted(unknown))}")
    return [name for name in RULE_ORDER if name in selected]


def rule_path(repository_root: Path, bundle: str) -> Path:
    try:
        relative = RULE_FILES[bundle]
    except KeyError as exc:
        raise ValueError(f"未知规则包: {bundle}") from exc
    return repository_root / Path(relative)
