"""CoC Context Engine schema-v6 state model.

The persisted document is a lifecycle envelope.  Story semantics live in the
``world`` snapshot; engine history lives in the append-only event ledger.
The model normalizes structure only and never adjudicates narrative meaning.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from typing import Any

from .trpg_kernel import INTENT_IR_VERSION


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
    attributes = source.get("attributes") if isinstance(source.get("attributes"), dict) else {}
    skills = source.get("skills") if isinstance(source.get("skills"), dict) else {}
    normalized_skills: dict[str, dict[str, Any]] = {}
    for ident, row in skills.items():
        if not isinstance(row, dict): continue
        label = str(row.get("label", ident)).strip()
        normalized_skills[str(ident)] = {"id": str(ident), "label": label, "value": int(row.get("value", 0)), "development_mark": bool(row.get("development_mark", False))}
    sanity = source.get("sanity") if isinstance(source.get("sanity"), dict) else {}
    habituation: dict[str, dict[str, Any]] = {}
    for ident, row in (sanity.get("habituation") or {}).items():
        if isinstance(row, dict):
            habituation[str(ident)] = {"label": str(row.get("label", ident)), "accumulated_loss": max(0, int(row.get("accumulated_loss", 0))), "maximum_loss": max(0, int(row.get("maximum_loss", 0)))}
    return {
        "stats": {key: int(number) for key, number in stats.items() if key in {"hp", "san", "mp", "luck"}},
        "conditions": unique(source.get("conditions", [])),
        "notes": unique(source.get("notes", [])),
        "character_revision": max(0, int(source.get("character_revision", 0) or 0)),
        "attributes": {key: int(number) for key, number in attributes.items() if key in {"STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU"}},
        "derived": deepcopy(source.get("derived") if isinstance(source.get("derived"), dict) else {}),
        "skills": normalized_skills,
        "sanity": {
            "day_id": str(sanity.get("day_id", "session-day-1")),
            "day_start_san": int(sanity.get("day_start_san", stats.get("san", 0)) or 0),
            "day_loss": max(0, int(sanity.get("day_loss", 0) or 0)),
            "habituation": habituation,
            "insanity": deepcopy(sanity.get("insanity") if isinstance(sanity.get("insanity"), dict) else None),
            "mental_hardening": bool(sanity.get("mental_hardening", False)),
        },
        "processed_development_ids": unique(source.get("processed_development_ids", [])),
    }


def _rule_options(value: Any = None) -> dict[str, Any]:
    source = value if isinstance(value, dict) else {}
    sanity = source.get("sanity") if isinstance(source.get("sanity"), dict) else {}
    return {
        "sanity": {
            "mental_hardening": bool(sanity.get("mental_hardening", False)),
            "multiple_checks": bool(sanity.get("multiple_checks", False)),
        },
        "luck_spending": bool(source.get("luck_spending", False)),
    }


def _records(value: Any) -> dict[str, dict[str, Any]]:
    return {
        str(key): deepcopy(row)
        for key, row in (value.items() if isinstance(value, dict) else [])
        if str(key).strip() and isinstance(row, dict)
    }


def _fact_disclosure(value: Any, characters: list[str]) -> dict[str, Any]:
    """Validate the explicit disclosure boundary for a current world fact."""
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
    character_concept_assessment: dict[str, Any] = field(default_factory=dict)
    rule_options: dict[str, Any] = field(default_factory=_rule_options)
    rule_options_explicit: bool = False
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
        self.character_concept_assessment = deepcopy(self.character_concept_assessment) if isinstance(self.character_concept_assessment, dict) else {}
        self.rule_options = _rule_options(self.rule_options)
        self.rule_options_explicit = bool(self.rule_options_explicit)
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
    rule_options: dict[str, Any] = field(default_factory=_rule_options)
    action_eligibility: dict[str, dict[str, Any]] = field(default_factory=dict)
    global_clock: dict[str, Any] = field(default_factory=lambda: {"tick": 0, "countdowns": {}})
    intent_programs: dict[str, dict[str, Any]] = field(default_factory=dict)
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
            unknown = set(row).difference({"statement", "subject_refs", "disclosure", "source_event_id"})
            if unknown: raise ValueError(f"world_facts.{fact_id} has unknown fields: {', '.join(sorted(unknown))}")
            self.world_facts[fact_id] = {
                "statement": str(row.get("statement", "")).strip(),
                "subject_refs": deepcopy(row.get("subject_refs") or []),
                "disclosure": _fact_disclosure(row.get("disclosure"), self.characters),
                "source_event_id": str(row.get("source_event_id", "")).strip(),
            }
        raw_beliefs = self.character_beliefs if isinstance(self.character_beliefs, dict) else {}
        self.character_beliefs = {name: _records(raw_beliefs.get(name)) for name in self.characters}
        self.entity_relationships = _records(self.entity_relationships)
        self.open_story_threads = _records(self.open_story_threads)
        self.item_placements = _records(self.item_placements)

        raw_mechanics = self.character_mechanics if isinstance(self.character_mechanics, dict) else {}
        self.character_mechanics = {name: _mechanics(raw_mechanics.get(name)) for name in self.characters}
        self.rule_options = _rule_options(self.rule_options)
        raw_eligibility = self.action_eligibility if isinstance(self.action_eligibility, dict) else {}
        self.action_eligibility = {
            name: {
                "can_act": bool((raw_eligibility.get(name) or {}).get("can_act", True)),
                "reason": str((raw_eligibility.get(name) or {}).get("reason", "")).strip(),
                "restore_at_tick": (raw_eligibility.get(name) or {}).get("restore_at_tick"),
                "controller": str((raw_eligibility.get(name) or {}).get("controller", "player")) if str((raw_eligibility.get(name) or {}).get("controller", "player")) in {"player", "keeper", "none"} else "player",
            }
            for name in self.characters
        }
        clock = self.global_clock if isinstance(self.global_clock, dict) else {}
        self.global_clock = {
            "tick": max(0, int(clock.get("tick", 0) or 0)),
            "countdowns": _records(clock.get("countdowns")),
        }
        programs = _records(self.intent_programs)
        program_fields = {"ir_version", "program_id", "character", "source_turn", "status", "entry_step_id", "current_step_id", "steps", "pause", "compiled_at"}
        step_fields = {"step_id", "kind", "intent", "source_fragment", "spoken", "mechanics", "transitions", "failure_policy", "travel", "rules_needed", "event", "effect_templates", "required_resources"}
        active_step_ids: set[str] = set()
        for program_id, program in programs.items():
            unknown = set(program).difference(program_fields)
            if unknown:
                raise ValueError(f"intent_programs.{program_id} has unknown fields: {', '.join(sorted(unknown))}")
            if program.get("ir_version") != INTENT_IR_VERSION or program.get("program_id") != program_id:
                raise ValueError(f"intent_programs.{program_id} has an invalid IR version or ID")
            if program.get("character") not in self.characters:
                raise ValueError(f"intent_programs.{program_id} has an unknown character")
            if program.get("status") not in {"ready", "running", "paused", "completed", "cancelled"}:
                raise ValueError(f"intent_programs.{program_id} has an invalid status")
            steps = program.get("steps")
            if not isinstance(steps, dict) or not steps:
                raise ValueError(f"intent_programs.{program_id} requires steps")
            for step_id, step in steps.items():
                if not isinstance(step, dict) or step.get("step_id") != step_id:
                    raise ValueError(f"intent_programs.{program_id}.steps has an invalid step")
                unknown_step = set(step).difference(step_fields)
                if unknown_step:
                    raise ValueError(f"intent_programs.{program_id}.steps.{step_id} has unknown fields: {', '.join(sorted(unknown_step))}")
                if step_id in active_step_ids:
                    raise ValueError("intent step IDs must be unique across active programs")
                active_step_ids.add(step_id)
            if program.get("entry_step_id") not in steps:
                raise ValueError(f"intent_programs.{program_id} entry step is missing")
            if program.get("status") in {"ready", "running", "paused"} and program.get("current_step_id") not in steps:
                raise ValueError(f"intent_programs.{program_id} cursor is missing")
        self.intent_programs = programs
        gates = _records(self.pending_action_gates)
        gate_fields = {"status", "clock_scope", "required_characters", "step_refs_by_character", "checks_by_id", "sanity_by_id", "check_decisions", "decision_options", "engine_locked_effects", "locked_step_results", "events", "scene_ids", "rule_bundle_ids", "resolution_form", "continuation_token", "delivery_buffer"}
        form_fields = {"form_id", "form_contract_version", "state_version", "form_hash", "step_refs", "required_results_for", "required_outcomes_for", "required_whereabouts_for", "allowed_characters", "allowed_scene_ids", "allowed_effect_kinds", "allowed_reference_ids", "applicable_stake_by_check", "locked_step_results", "locked_check_results", "locked_sanity_results", "locked_effects", "sanity_response_requirements", "required_effect_slots", "answer_template", "effect_policy", "outcome_policy", "visible_information_policy", "instruction"}
        for gate_id, gate in gates.items():
            unknown = set(gate).difference(gate_fields)
            if unknown: raise ValueError(f"pending_action_gates.{gate_id} has unknown fields: {', '.join(sorted(unknown))}")
            if gate.get("status") not in {"collecting_actions", "awaiting_check_decision", "ready_to_resolve"} or gate.get("clock_scope") not in {"local", "global"}: raise ValueError(f"pending_action_gates.{gate_id} has invalid status or clock_scope")
            gate.setdefault("sanity_by_id", {})
            gate.setdefault("check_decisions", {})
            gate.setdefault("decision_options", {})
            gate.setdefault("engine_locked_effects", [])
            gate.setdefault("locked_step_results", {})
            gate.setdefault("delivery_buffer", [])
            if not isinstance(gate["delivery_buffer"], list) or any(not isinstance(value, str) for value in gate["delivery_buffer"]):
                raise ValueError(f"pending_action_gates.{gate_id}.delivery_buffer must be a string array")
            refs = gate.get("step_refs_by_character") or {}
            if not isinstance(refs, dict):
                raise ValueError(f"pending_action_gates.{gate_id}.step_refs_by_character must be an object")
            for character, step_ids in refs.items():
                if character not in self.characters or not isinstance(step_ids, list) or not step_ids:
                    raise ValueError(f"pending_action_gates.{gate_id} has invalid step references")
                if any(step_id not in active_step_ids for step_id in step_ids):
                    raise ValueError(f"pending_action_gates.{gate_id} references a missing intent step")
            form = gate.get("resolution_form")
            if form is not None:
                unknown = set(form).difference(form_fields)
                if unknown: raise ValueError(f"pending_action_gates.{gate_id}.resolution_form has unknown fields: {', '.join(sorted(unknown))}")
                if form.get("form_contract_version") != 11:
                    raise ValueError(f"pending_action_gates.{gate_id}.resolution_form must use form_contract_version=11")
        global_ids = [gate_id for gate_id, gate in gates.items() if gate.get("clock_scope") == "global"]
        if len(global_ids) > 1 or (global_ids and len(gates) > 1):
            raise ValueError("a global action gate must be the only pending gate")
        local_rows = list(gates.items())
        for index, (left_id, left) in enumerate(local_rows):
            if not set(left.get("required_characters", [])).issubset(self.characters):
                raise ValueError(f"pending_action_gates.{left_id} requires an unknown character")
            for right_id, right in local_rows[index + 1 :]:
                if set(left.get("step_refs_by_character", {})).intersection(right.get("step_refs_by_character", {})):
                    raise ValueError(f"local action gates {left_id} and {right_id} share a character")
                if set(left.get("scene_ids", [])).intersection(right.get("scene_ids", [])):
                    raise ValueError(f"local action gates {left_id} and {right_id} share a scene")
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
        return [name for name in self.characters if self.action_eligibility[name]["can_act"] and self.action_eligibility[name].get("controller", "player") == "player"]

    def recover_eligibility(self) -> None:
        tick = self.global_clock["tick"]
        for name, row in self.action_eligibility.items():
            restore = row.get("restore_at_tick")
            if restore is not None and int(restore) <= tick:
                row.update(can_act=True, reason="", restore_at_tick=None, controller="player")
                insanity = self.character_mechanics.get(name, {}).get("sanity", {}).get("insanity")
                if isinstance(insanity, dict) and insanity.get("phase") == "bout":
                    insanity["phase"] = "underlying"
                    insanity["remaining_rounds"] = 0

    def timed(self) -> bool:
        return bool(self.global_clock["countdowns"]) or any(
            row["status"] == "active" and row["phase"] in TIMED_PHASES for row in self.scene_records.values()
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.normalized())


@dataclass
class ContextState:
    schema_version: int = 6
    state_version: int = 0
    lifecycle_state: str = "idle"
    setup: SetupState | None = None
    world: WorldState | None = None
    event_cursor: int = 0

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "ContextState":
        source = value or {}
        if source and source.get("schema_version") != 6:
            raise ValueError("context_state.schema_version must be 6")
        unknown = set(source).difference({"schema_version", "state_version", "lifecycle_state", "setup", "world", "event_cursor"})
        if unknown: raise ValueError("unknown context state fields: " + ", ".join(sorted(unknown)))
        state = cls(
            schema_version=6,
            state_version=int(source.get("state_version", 0) or 0),
            lifecycle_state=str(source.get("lifecycle_state", "idle")),
            setup=SetupState.from_dict(source.get("setup")) if isinstance(source.get("setup"), dict) else None,
            world=WorldState.from_dict(source.get("world")) if isinstance(source.get("world"), dict) else None,
            event_cursor=int(source.get("event_cursor", 0) or 0),
        )
        return state.normalized()

    def normalized(self) -> "ContextState":
        self.schema_version = 6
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
            "schema_version": 6,
            "state_version": self.state_version,
            "lifecycle_state": self.lifecycle_state,
            "setup": self.setup.to_dict() if self.setup else None,
            "world": self.world.to_dict() if self.world else None,
            "event_cursor": self.event_cursor,
        }
