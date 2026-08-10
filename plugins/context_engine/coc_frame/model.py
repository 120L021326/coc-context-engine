"""CoC Context Engine v5 state model.

The persisted document is a lifecycle envelope.  Story semantics live in the
``world`` snapshot; engine history lives in the append-only event ledger.
The model normalizes structure only and never adjudicates narrative meaning.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from typing import Any


PHASES = {"exploration", "combat", "sanity", "chase", "healing", "endgame"}
TIMED_PHASES = {"combat", "chase"}
LIFECYCLES = {"idle", "preparing", "active"}


def unique(values: list[str] | None) -> list[str]:
    return sorted({str(value).strip() for value in values or [] if str(value).strip()}, key=str.casefold)


def phase(value: str) -> str:
    result = str(value or "exploration").strip().lower()
    if result not in PHASES:
        raise ValueError(f"unknown scene phase: {result}")
    return result


def _mechanics(value: Any) -> dict[str, Any]:
    source = value if isinstance(value, dict) else {}
    stats = source.get("stats") if isinstance(source.get("stats"), dict) else {}
    return {
        "stats": {key: int(number) for key, number in stats.items() if key in {"hp", "san", "mp", "luck"}},
        "conditions": unique(source.get("conditions", [])),
        "notes": unique(source.get("notes", [])),
    }


def _records(value: Any) -> dict[str, dict[str, Any]]:
    return {
        str(key): deepcopy(row)
        for key, row in (value.items() if isinstance(value, dict) else [])
        if str(key).strip() and isinstance(row, dict)
    }


def _fact_disclosure(value: Any, characters: list[str], legacy_visibility: Any = None) -> dict[str, Any]:
    """Normalize exact fact disclosure while accepting one legacy v5 field."""
    if value is None:
        value = {"scope": "all_characters" if legacy_visibility == "shared" else "keeper_only"}
    if not isinstance(value, dict):
        raise ValueError("world fact disclosure must be an object")
    scope = str(value.get("scope", ""))
    if scope in {"keeper_only", "all_characters"}:
        if set(value) != {"scope"}: raise ValueError(f"{scope} disclosure only accepts scope")
        return {"scope": scope}
    if scope == "characters":
        if set(value) != {"scope", "character_ids"}: raise ValueError("characters disclosure requires exactly scope and character_ids")
        ids = unique(value.get("character_ids"))
        if not ids or not set(ids).issubset(characters): raise ValueError("characters disclosure contains no valid current characters")
        return {"scope": "characters", "character_ids": ids}
    raise ValueError("world fact disclosure.scope must be keeper_only, all_characters, or characters")


@dataclass
class SetupState:
    module_id: str = ""
    characters: list[str] = field(default_factory=list)
    character_creation_active: bool = False
    character_draft: dict[str, Any] = field(default_factory=dict)
    dialogue_cursor: dict[str, Any] = field(default_factory=lambda: {"session_id": "", "floor_turn": 0, "committed_turn": 0})

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "SetupState":
        source = value or {}
        unknown = set(source).difference(cls.__dataclass_fields__)
        if unknown: raise ValueError("unknown setup fields: " + ", ".join(sorted(unknown)))
        return cls(**{key: deepcopy(source[key]) for key in cls.__dataclass_fields__ if key in source}).normalized()

    def normalized(self) -> "SetupState":
        self.module_id = str(self.module_id).strip()
        self.characters = unique(self.characters)
        self.character_creation_active = bool(self.character_creation_active)
        self.character_draft = deepcopy(self.character_draft) if isinstance(self.character_draft, dict) else {}
        cursor = self.dialogue_cursor if isinstance(self.dialogue_cursor, dict) else {}
        self.dialogue_cursor = {
            "session_id": str(cursor.get("session_id", "")),
            "floor_turn": max(0, int(cursor.get("floor_turn", 0) or 0)),
            "committed_turn": max(0, int(cursor.get("committed_turn", 0) or 0)),
        }
        return self

    @property
    def missing(self) -> list[str]:
        return [name for name, present in (("module", bool(self.module_id)), ("characters", bool(self.characters))) if not present]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.normalized())


@dataclass
class WorldState:
    module_id: str = ""
    characters: list[str] = field(default_factory=list)
    character_whereabouts: dict[str, dict[str, Any]] = field(default_factory=dict)
    scene_records: dict[str, dict[str, Any]] = field(default_factory=dict)
    world_facts: dict[str, dict[str, Any]] = field(default_factory=dict)
    character_beliefs: dict[str, dict[str, Any]] = field(default_factory=dict)
    entity_relationships: dict[str, dict[str, Any]] = field(default_factory=dict)
    open_story_threads: dict[str, dict[str, Any]] = field(default_factory=dict)
    item_placements: dict[str, dict[str, Any]] = field(default_factory=dict)
    character_mechanics: dict[str, dict[str, Any]] = field(default_factory=dict)
    action_eligibility: dict[str, dict[str, Any]] = field(default_factory=dict)
    global_clock: dict[str, Any] = field(default_factory=lambda: {"tick": 0, "countdowns": {}})
    pending_action_gates: dict[str, dict[str, Any]] = field(default_factory=dict)
    dialogue_cursor: dict[str, Any] = field(default_factory=lambda: {"session_id": "", "floor_turn": 0, "committed_turn": 0})

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "WorldState":
        source = value or {}
        unknown = set(source).difference(cls.__dataclass_fields__)
        if unknown: raise ValueError("unknown world fields: " + ", ".join(sorted(unknown)))
        return cls(**{key: deepcopy(source[key]) for key in cls.__dataclass_fields__ if key in source}).normalized()

    def normalized(self) -> "WorldState":
        self.module_id = str(self.module_id).strip()
        self.characters = unique(self.characters)
        if not self.module_id or not self.characters:
            raise ValueError("active world requires module_id and at least one character")

        raw_whereabouts = self.character_whereabouts if isinstance(self.character_whereabouts, dict) else {}
        whereabouts: dict[str, dict[str, Any]] = {}
        for character in self.characters:
            row = raw_whereabouts.get(character)
            if not isinstance(row, dict):
                raise ValueError(f"character_whereabouts is missing {character}")
            status = str(row.get("status", ""))
            if status == "at_scene":
                unknown = set(row).difference({"status", "scene_id", "position_note"})
                if unknown: raise ValueError(f"{character} at_scene whereabouts has unknown fields: {', '.join(sorted(unknown))}")
                scene_id = str(row.get("scene_id", "")).strip()
                if not scene_id:
                    raise ValueError(f"{character} at_scene whereabouts requires scene_id")
                whereabouts[character] = {
                    "status": "at_scene",
                    "scene_id": scene_id,
                    "position_note": str(row.get("position_note", "场景内（未细分）")).strip() or "场景内（未细分）",
                }
            elif status == "traveling":
                unknown = set(row).difference({"status", "origin_scene_id", "destination_scene_id", "progress_ticks", "required_ticks", "position_note"})
                if unknown: raise ValueError(f"{character} traveling whereabouts has unknown fields: {', '.join(sorted(unknown))}")
                origin = str(row.get("origin_scene_id", "")).strip()
                destination = str(row.get("destination_scene_id", "")).strip()
                progress = max(0, int(row.get("progress_ticks", 0) or 0))
                required = max(1, int(row.get("required_ticks", 1) or 1))
                if not origin or not destination or progress >= required:
                    raise ValueError(f"{character} traveling whereabouts is incomplete or already due for resolution")
                whereabouts[character] = {
                    "status": "traveling",
                    "origin_scene_id": origin,
                    "destination_scene_id": destination,
                    "progress_ticks": progress,
                    "required_ticks": required,
                    "position_note": str(row.get("position_note", "途中")).strip() or "途中",
                }
            else:
                raise ValueError(f"{character} whereabouts.status must be at_scene or traveling")
        self.character_whereabouts = whereabouts

        scene_ids = self.referenced_scene_ids()
        raw_scenes = self.scene_records if isinstance(self.scene_records, dict) else {}
        self.scene_records = {}
        for scene_id in sorted(set(raw_scenes) | scene_ids, key=str.casefold):
            row = raw_scenes.get(scene_id, {}) if isinstance(raw_scenes.get(scene_id, {}), dict) else {}
            unknown = set(row).difference({"status", "phase", "npc_ids", "summary", "rule_bundle_ids"})
            if unknown: raise ValueError(f"scene_records.{scene_id} has unknown fields: {', '.join(sorted(unknown))}")
            self.scene_records[scene_id] = {
                "status": "active" if scene_id in scene_ids else "inactive",
                "phase": phase(row.get("phase", "exploration")),
                "npc_ids": unique(row.get("npc_ids", [])),
                "summary": str(row.get("summary", "")).strip(),
                "rule_bundle_ids": unique(row.get("rule_bundle_ids", [])),
            }

        raw_facts = _records(self.world_facts)
        self.world_facts = {}
        for fact_id, row in raw_facts.items():
            unknown = set(row).difference({"statement", "subject_refs", "disclosure", "visibility", "source_event_id"})
            if unknown: raise ValueError(f"world_facts.{fact_id} has unknown fields: {', '.join(sorted(unknown))}")
            if "disclosure" in row and "visibility" in row: raise ValueError(f"world_facts.{fact_id} cannot contain both disclosure and legacy visibility")
            self.world_facts[fact_id] = {
                "statement": str(row.get("statement", "")).strip(),
                "subject_refs": deepcopy(row.get("subject_refs") or []),
                "disclosure": _fact_disclosure(row.get("disclosure"), self.characters, row.get("visibility")),
                "source_event_id": str(row.get("source_event_id", "")).strip(),
            }
        raw_beliefs = self.character_beliefs if isinstance(self.character_beliefs, dict) else {}
        self.character_beliefs = {name: _records(raw_beliefs.get(name)) for name in self.characters}
        self.entity_relationships = _records(self.entity_relationships)
        self.open_story_threads = _records(self.open_story_threads)
        self.item_placements = _records(self.item_placements)

        raw_mechanics = self.character_mechanics if isinstance(self.character_mechanics, dict) else {}
        self.character_mechanics = {name: _mechanics(raw_mechanics.get(name)) for name in self.characters}
        raw_eligibility = self.action_eligibility if isinstance(self.action_eligibility, dict) else {}
        self.action_eligibility = {
            name: {
                "can_act": bool((raw_eligibility.get(name) or {}).get("can_act", True)),
                "reason": str((raw_eligibility.get(name) or {}).get("reason", "")).strip(),
                "restore_at_tick": (raw_eligibility.get(name) or {}).get("restore_at_tick"),
            }
            for name in self.characters
        }
        clock = self.global_clock if isinstance(self.global_clock, dict) else {}
        self.global_clock = {
            "tick": max(0, int(clock.get("tick", 0) or 0)),
            "countdowns": _records(clock.get("countdowns")),
        }
        gates = _records(self.pending_action_gates)
        gate_fields = {"status", "clock_scope", "required_characters", "actions_by_character", "checks_by_id", "events", "scene_ids", "rule_bundle_ids", "effect_commitments", "resolution_form"}
        action_fields = {"character", "kind", "intent", "spoken", "travel"}
        # Legacy fields are accepted only so unfinished forms can load and be
        # deterministically rebuilt without rerolling. New v8 forms use
        # structured check bases, locked results/effects, and engine-composed narration.
        form_fields = {"form_id", "form_contract_version", "state_version", "form_hash", "required_outcomes_for", "required_whereabouts_for", "allowed_characters", "allowed_scene_ids", "allowed_effect_kinds", "allowed_reference_ids", "creatable_reference_types", "applicable_stake_by_check", "locked_action_outcomes", "locked_check_results", "locked_effects", "required_effect_slots", "answer_template", "field_help", "effect_policy", "outcome_policy", "instruction"}
        for gate_id, gate in gates.items():
            unknown = set(gate).difference(gate_fields)
            if unknown: raise ValueError(f"pending_action_gates.{gate_id} has unknown fields: {', '.join(sorted(unknown))}")
            if gate.get("status") not in {"collecting_actions", "ready_to_resolve"} or gate.get("clock_scope") not in {"local", "global"}: raise ValueError(f"pending_action_gates.{gate_id} has invalid status or clock_scope")
            gate.setdefault("effect_commitments", [])
            for character, action in (gate.get("actions_by_character") or {}).items():
                unknown = set(action).difference(action_fields)
                if unknown: raise ValueError(f"pending_action_gates.{gate_id}.actions_by_character.{character} has unknown fields: {', '.join(sorted(unknown))}")
            form = gate.get("resolution_form")
            if form is not None:
                unknown = set(form).difference(form_fields)
                if unknown: raise ValueError(f"pending_action_gates.{gate_id}.resolution_form has unknown fields: {', '.join(sorted(unknown))}")
        self.pending_action_gates = gates
        cursor = self.dialogue_cursor if isinstance(self.dialogue_cursor, dict) else {}
        self.dialogue_cursor = {
            "session_id": str(cursor.get("session_id", "")),
            "floor_turn": max(0, int(cursor.get("floor_turn", 0) or 0)),
            "committed_turn": max(0, int(cursor.get("committed_turn", 0) or 0)),
        }
        return self

    def referenced_scene_ids(self) -> set[str]:
        result: set[str] = set()
        for row in self.character_whereabouts.values():
            if row.get("status") == "at_scene":
                result.add(str(row.get("scene_id", "")))
            else:
                result.update({str(row.get("origin_scene_id", "")), str(row.get("destination_scene_id", ""))})
        return {value for value in result if value}

    def character_scene(self, character: str) -> str:
        row = self.character_whereabouts[character]
        return str(row["scene_id"] if row["status"] == "at_scene" else row["origin_scene_id"])

    def eligible_characters(self) -> list[str]:
        return [name for name in self.characters if self.action_eligibility[name]["can_act"]]

    def recover_eligibility(self) -> None:
        tick = self.global_clock["tick"]
        for row in self.action_eligibility.values():
            restore = row.get("restore_at_tick")
            if not row["can_act"] and restore is not None and int(restore) <= tick:
                row.update(can_act=True, reason="", restore_at_tick=None)

    def timed(self) -> bool:
        return bool(self.global_clock["countdowns"]) or any(
            row["status"] == "active" and row["phase"] in TIMED_PHASES for row in self.scene_records.values()
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.normalized())


@dataclass
class ContextState:
    schema_version: int = 5
    state_version: int = 0
    lifecycle_state: str = "idle"
    setup: SetupState | None = None
    world: WorldState | None = None
    event_cursor: int = 0

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "ContextState":
        source = value or {}
        if source and source.get("schema_version") != 5:
            raise ValueError("legacy runtime state requires v4-to-v5 migration")
        unknown = set(source).difference({"schema_version", "state_version", "lifecycle_state", "setup", "world", "event_cursor"})
        if unknown: raise ValueError("unknown context state fields: " + ", ".join(sorted(unknown)))
        state = cls(
            schema_version=5,
            state_version=int(source.get("state_version", 0) or 0),
            lifecycle_state=str(source.get("lifecycle_state", "idle")),
            setup=SetupState.from_dict(source.get("setup")) if isinstance(source.get("setup"), dict) else None,
            world=WorldState.from_dict(source.get("world")) if isinstance(source.get("world"), dict) else None,
            event_cursor=int(source.get("event_cursor", 0) or 0),
        )
        return state.normalized()

    def normalized(self) -> "ContextState":
        self.schema_version = 5
        self.state_version = max(0, int(self.state_version))
        self.event_cursor = max(0, int(self.event_cursor))
        if self.lifecycle_state not in LIFECYCLES:
            raise ValueError("lifecycle_state must be idle, preparing, or active")
        if self.lifecycle_state == "idle":
            self.setup = None
            self.world = None
        elif self.lifecycle_state == "preparing":
            self.setup = (self.setup or SetupState()).normalized()
            self.world = None
        else:
            if self.world is None:
                raise ValueError("active lifecycle requires world")
            self.world = self.world.normalized()
            self.setup = None
        return self

    @property
    def is_active(self) -> bool:
        return self.lifecycle_state == "active" and self.world is not None

    def next_version(self) -> "ContextState":
        self.state_version += 1
        return self

    def to_dict(self) -> dict[str, Any]:
        self.normalized()
        return {
            "schema_version": 5,
            "state_version": self.state_version,
            "lifecycle_state": self.lifecycle_state,
            "setup": self.setup.to_dict() if self.setup else None,
            "world": self.world.to_dict() if self.world else None,
            "event_cursor": self.event_cursor,
        }
