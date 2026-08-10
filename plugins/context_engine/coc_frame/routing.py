"""Rule routing for v5: only structured scene state and explicit requests."""

from __future__ import annotations

from pathlib import Path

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
REQUESTABLE_RULES = (
    "skills", "combat", "sanity", "chase", "monsters", "healing", "keeper", "endgame",
)
PHASE_RULES = {"exploration": (), "combat": ("combat",), "sanity": ("sanity",), "chase": ("chase",), "healing": ("healing",), "endgame": ("endgame",)}
def rule_path(repository_root: Path, bundle: str) -> Path:
    if bundle not in RULE_FILES:
        raise ValueError(f"未知规则包: {bundle}")
    return repository_root / RULE_FILES[bundle]


def select_rule_bundles(state: ContextState, requested: list[str] | None = None) -> list[str]:
    selected: set[str] = set()
    if not state.is_active or not state.world:
        return []
    for scene in state.world.scene_records.values():
        if scene.get("status") != "active":
            continue
        selected.update(PHASE_RULES.get(phase(scene.get("phase", "exploration")), ()))
        selected.update(scene.get("rule_bundle_ids", []))
    selected.update(requested or [])
    selected.discard("core-check")
    unknown = selected.difference(RULE_FILES)
    if unknown: raise ValueError("未知规则包: " + ", ".join(sorted(unknown)))
    return [name for name in RULE_ORDER if name in selected]
