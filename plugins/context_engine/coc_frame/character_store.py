"""Canonical investigator profiles.

``character.json`` is the only writable investigator source.  ``core.md`` is
always a deterministic projection for humans and the Keeper model.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any

from .character_creation import normalize_character_concept
from .standard_skills import standard_skill_id


ATTRIBUTES = ("STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU")


def weapon_labels(profile: dict[str, Any]) -> list[str]:
    """Return stable, player-visible labels for a profile's weapon records."""
    result: list[str] = []
    for row in profile.get("weapons", []):
        if isinstance(row, str):
            label = row.strip()
        elif isinstance(row, dict):
            label = next(
                (
                    str(row.get(key, "")).strip()
                    for key in ("label", "name", "id", "weapon")
                    if str(row.get(key, "")).strip()
                ),
                "",
            )
        else:
            label = ""
        if label and label not in result:
            result.append(label)
    return result


def carried_item_labels(profile: dict[str, Any]) -> list[str]:
    """Return the exact labels accepted by action resource grounding."""
    result: list[str] = []
    for value in [*profile.get("equipment", []), *weapon_labels(profile)]:
        label = str(value).strip()
        if label and label not in result:
            result.append(label)
    return result


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".character.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n"); handle.flush(); os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def _atomic_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".character.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(value.rstrip() + "\n"); handle.flush(); os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def skill_id(label: str) -> str:
    clean = str(label).strip()
    standard = standard_skill_id(clean)
    if standard: return standard
    ascii_name = re.sub(r"[^a-z0-9]+", "_", clean.casefold()).strip("_")
    if ascii_name: return ascii_name
    return "custom_" + hashlib.sha256(clean.encode("utf-8")).hexdigest()[:12]


def derive(attributes: dict[str, int], skills: dict[str, dict[str, Any]], age: int = 0) -> dict[str, Any]:
    strength_size = attributes["STR"] + attributes["SIZ"]
    if strength_size <= 64: db, build = "-2", -2
    elif strength_size <= 84: db, build = "-1", -1
    elif strength_size <= 124: db, build = "0", 0
    elif strength_size <= 164: db, build = "1d4", 1
    elif strength_size <= 204: db, build = "1d6", 2
    else:
        steps = 1 + (strength_size - 205) // 80; db, build = f"{1 + steps}d6", 2 + steps
    mov = 7 if attributes["STR"] < attributes["SIZ"] and attributes["DEX"] < attributes["SIZ"] else 9 if attributes["STR"] > attributes["SIZ"] and attributes["DEX"] > attributes["SIZ"] else 8
    if age >= 40: mov = max(1, mov - min(5, 1 + (age - 40) // 10))
    mythos = int((skills.get("cthulhu_mythos") or {}).get("value", 0))
    return {
        "hp_max": (attributes["CON"] + attributes["SIZ"]) // 10,
        "san_max": max(0, 99 - mythos), "mp_max": attributes["POW"] // 5,
        "mov": mov, "db": db, "build": build, "dodge": attributes["DEX"] // 2,
    }


def normalize_profile(value: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict): raise ValueError("character profile must be an object")
    if value.get("schema_version") != 1: raise ValueError("character.json schema_version must be 1")
    identity = value.get("identity") if isinstance(value.get("identity"), dict) else {}
    name = str(identity.get("name", "")).strip(); occupation = str(identity.get("occupation", "")).strip()
    if not name or not occupation: raise ValueError("character identity requires name and occupation")
    raw_attributes = value.get("attributes") if isinstance(value.get("attributes"), dict) else {}
    if set(raw_attributes) != set(ATTRIBUTES): raise ValueError("character attributes must contain the eight CoC attributes exactly")
    attributes = {key: int(raw_attributes[key]) for key in ATTRIBUTES}
    raw_skills = value.get("skills") if isinstance(value.get("skills"), dict) else {}
    skills: dict[str, dict[str, Any]] = {}
    for ident, row in raw_skills.items():
        if not isinstance(row, dict): raise ValueError(f"skill {ident} must be an object")
        skill_ident = str(ident).strip(); label = str(row.get("label", "")).strip()
        if not skill_ident or not label: raise ValueError("each skill requires stable id and label")
        skills[skill_ident] = {"id": skill_ident, "label": label, "value": int(row.get("value", 0)), "development_mark": bool(row.get("development_mark", False))}
    skills.setdefault("cthulhu_mythos", {"id": "cthulhu_mythos", "label": "克苏鲁神话", "value": 0, "development_mark": False})
    derived = derive(attributes, skills, int(identity.get("age", 0) or 0))
    raw_stats = value.get("stats") if isinstance(value.get("stats"), dict) else {}
    stats = {
        "hp": int(raw_stats.get("hp", derived["hp_max"])),
        "san": min(int(raw_stats.get("san", attributes["POW"])), derived["san_max"]),
        "mp": int(raw_stats.get("mp", derived["mp_max"])),
        "luck": min(99, max(0, int(raw_stats.get("luck", 0)))),
    }
    sanity = value.get("sanity") if isinstance(value.get("sanity"), dict) else {}
    raw_concept = value.get("concept_assessment")
    concept = {} if raw_concept in (None, {}) else normalize_character_concept(raw_concept)
    insanity = sanity.get("insanity") if isinstance(sanity.get("insanity"), dict) else None
    habituation: dict[str, dict[str, Any]] = {}
    for ident, row in (sanity.get("habituation") or {}).items():
        if isinstance(row, dict):
            habituation[str(ident)] = {"label": str(row.get("label", ident)), "accumulated_loss": max(0, int(row.get("accumulated_loss", 0))), "maximum_loss": max(0, int(row.get("maximum_loss", 0)))}
    result = {
        "schema_version": 1, "revision": max(1, int(value.get("revision", 1))),
        "identity": deepcopy(identity), "attributes": attributes, "derived": derived,
        "skills": skills, "stats": stats,
        "conditions": sorted({str(item).strip() for item in value.get("conditions", []) if str(item).strip()}),
        "notes": sorted({str(item).strip() for item in value.get("notes", []) if str(item).strip()}),
        "sanity": {
            "day_id": str(sanity.get("day_id", "session-day-1")),
            "day_start_san": int(sanity.get("day_start_san", stats["san"])),
            "day_loss": max(0, int(sanity.get("day_loss", 0))),
            "habituation": habituation, "insanity": deepcopy(insanity),
            "mental_hardening": bool(sanity.get("mental_hardening", False)),
        },
        "processed_development_ids": sorted({str(item) for item in value.get("processed_development_ids", []) if str(item).strip()}),
        "background": deepcopy(value.get("background") if isinstance(value.get("background"), dict) else {}),
        "equipment": [str(item) for item in value.get("equipment", [])],
        "weapons": deepcopy(value.get("weapons") if isinstance(value.get("weapons"), list) else []),
        "concept_assessment": concept,
    }
    result["identity"]["name"] = name; result["identity"]["occupation"] = occupation
    return result


def profile_from_character(character: dict[str, Any], concept_assessment: dict[str, Any] | None = None) -> dict[str, Any]:
    identity = {"name": str(character["name"]), "occupation": str(character["occupation"])}
    for key in ("age", "gender", "creation_method"):
        if key in character: identity[key] = deepcopy(character[key])
    skills: dict[str, dict[str, Any]] = {}
    for label, raw in character.get("skills", {}).items():
        ident = skill_id(str(label)); skills[ident] = {"label": str(label), "value": int(raw), "development_mark": False}
    profile = {
        "schema_version": 1, "revision": 1, "identity": identity,
        "attributes": {key: int(character["attributes"][key]) for key in ATTRIBUTES},
        "skills": skills, "stats": {"luck": int(character["luck"])},
        "conditions": [], "notes": [], "sanity": {}, "processed_development_ids": [],
        "background": deepcopy(character.get("background", {})),
        "equipment": deepcopy(character.get("equipment", [])), "weapons": deepcopy(character.get("weapons", [])),
        "concept_assessment": deepcopy(concept_assessment or {}),
    }
    return normalize_profile(profile)


def mechanics_from_profile(profile: dict[str, Any]) -> dict[str, Any]:
    profile = normalize_profile(profile)
    return {key: deepcopy(profile[key]) for key in ("attributes", "derived", "skills", "stats", "conditions", "notes", "sanity", "processed_development_ids")} | {"character_revision": profile["revision"]}


def render_core(profile: dict[str, Any]) -> str:
    profile = normalize_profile(profile); identity = profile["identity"]
    attributes = "\n".join(f"- {key}: {value} / {value // 2} / {value // 5}" for key, value in profile["attributes"].items())
    skills = "\n".join(f"- {row['label']} [{ident}]: {row['value']} / {row['value'] // 2} / {row['value'] // 5}{' ✓' if row['development_mark'] else ''}" for ident, row in sorted(profile["skills"].items()))
    background = "\n".join(f"- {key}: {value}" for key, value in profile["background"].items()) or "- （无）"
    equipment = "\n".join(f"- {item}" for item in profile["equipment"]) or "- （无）"
    weapons = "\n".join(f"- {item}" for item in weapon_labels(profile)) or "- （无）"
    concept = profile.get("concept_assessment") or {}
    concept_lines = []
    if concept:
        concept_lines.extend(
            (
                f"- 概念摘要: {concept['summary']}",
                f"- 来源类别: {concept['origin_type']}",
                f"- 能力层级: {concept['capability_tier']}",
                f"- 技术适配: {concept['technology_fit']}",
                f"- 设定适配: {concept['setting_fit']}",
            )
        )
        if concept["setting_conflicts"]:
            concept_lines.append("- 设定冲突: " + "、".join(concept["setting_conflicts"]))
        if concept["supernatural_traits"]:
            concept_lines.append("- 超自然特质: " + "、".join(concept["supernatural_traits"]))
        if concept["background_mechanical_claims"]:
            concept_lines.append("- 背景机械声明: " + "、".join(concept["background_mechanical_claims"]))
        if concept["nonstandard_skills"]:
            concept_lines.append("- 非标准技能分类: " + "、".join(f"{row['label']}={row['category']}" for row in concept["nonstandard_skills"]))
    concept_text = "\n".join(concept_lines) if concept_lines else "- （旧角色档案：未做结构化概念审查）"
    optional = "\n".join(f"- {key}: {identity[key]}" for key in ("age", "gender", "creation_method") if key in identity)
    d, s = profile["derived"], profile["stats"]
    return f"""# {identity['name']}

## 基本资料

- 职业: {identity['occupation']}
{optional}

## 属性（常规 / 困难 / 极难）

{attributes}

## 派生值与当前值

- HP: {s['hp']} / {d['hp_max']}
- SAN: {s['san']} / {d['san_max']}
- MP: {s['mp']} / {d['mp_max']}
- Luck: {s['luck']}
- MOV: {d['mov']}
- DB: {d['db']}
- Build: {d['build']}
- 闪避: {d['dodge']}

## 已训练或已成长技能（稳定 ID / 常规 / 困难 / 极难）

{skills}

未列出的标准技能仍可按 Canonical 标准技能目录中的基础值使用。

## 背景

{background}

## 角色概念审查

{concept_text}

## 装备

{equipment}

## 武器

{weapons}
"""


class CharacterStore:
    def __init__(self, saves_dir: Path):
        self.root = Path(saves_dir) / "characters"

    def directory(self, name: str) -> Path: return self.root / str(name)
    def profile_path(self, name: str) -> Path: return self.directory(name) / "character.json"
    def core_path(self, name: str) -> Path: return self.directory(name) / "core.md"

    def list_names(self) -> list[str]:
        names = {path.name for path in self.root.iterdir() if path.is_dir() and (path / "character.json").is_file()} if self.root.is_dir() else set()
        return sorted(names, key=str.casefold)

    def load(self, name: str) -> dict[str, Any]:
        path = self.profile_path(name)
        if path.is_file(): return normalize_profile(json.loads(path.read_text(encoding="utf-8")))
        raise FileNotFoundError(f"canonical character profile does not exist: {name}")

    def create(self, profile: dict[str, Any]) -> dict[str, Any]:
        profile = normalize_profile(profile); name = profile["identity"]["name"]; target = self.directory(name)
        if target.exists(): raise FileExistsError(f"character already exists and will not be overwritten: {name}")
        self.root.mkdir(parents=True, exist_ok=True); temporary = Path(tempfile.mkdtemp(dir=self.root, prefix=".character."))
        try:
            _atomic_json(temporary / "character.json", profile); _atomic_text(temporary / "core.md", render_core(profile)); os.replace(temporary, target)
        finally:
            if temporary.exists(): shutil.rmtree(temporary)
        return profile

    def save(self, profile: dict[str, Any], *, expected_revision: int) -> dict[str, Any]:
        profile = normalize_profile(profile); name = profile["identity"]["name"]; current = self.load(name)
        if int(current["revision"]) != int(expected_revision): raise ValueError(f"character revision conflict for {name}")
        profile["revision"] = int(expected_revision) + 1; profile = normalize_profile(profile)
        _atomic_json(self.profile_path(name), profile); _atomic_text(self.directory(name) / "core.md", render_core(profile)); return profile
