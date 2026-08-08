"""CoC Context Engine v4 durable state.

The state contains facts, not adjudication logic.  Narrative feasibility remains
the Keeper model's responsibility; this module only normalizes durable structure.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


PHASES = {"exploration", "combat", "sanity", "chase", "healing", "endgame"}
TIMED_PHASES = {"combat", "chase"}


def unique(values: list[str] | None) -> list[str]:
    return sorted({str(value).strip() for value in values or [] if str(value).strip()}, key=str.casefold)


def phase(value: str) -> str:
    result = str(value or "exploration").strip().lower()
    if result not in PHASES:
        raise ValueError(f"unknown scene phase: {result}")
    return result


def _mechanical_state(value: Any) -> dict[str, Any]:
    source = value if isinstance(value, dict) else {}
    stats = source.get("stats") if isinstance(source.get("stats"), dict) else {}
    return {
        "stats": {key: int(number) for key, number in stats.items() if key in {"hp", "san", "mp", "luck"}},
        "conditions": unique(source.get("conditions", [])),
        "notes": unique(source.get("notes", [])),
    }


@dataclass
class ContextState:
    schema_version: int = 4
    module: str = ""
    characters: list[str] = field(default_factory=list)
    locations: dict[str, str] = field(default_factory=dict)
    positions: dict[str, str] = field(default_factory=dict)
    scenes: dict[str, dict[str, Any]] = field(default_factory=dict)
    facts: dict[str, list[str]] = field(default_factory=lambda: {"known_clues": [], "unrevealed": [], "pending": []})
    knowledge: dict[str, list[str]] = field(default_factory=dict)
    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    character_states: dict[str, dict[str, Any]] = field(default_factory=dict)
    eligibility: dict[str, dict[str, Any]] = field(default_factory=dict)
    timeline: dict[str, Any] = field(default_factory=lambda: {"tick": 0, "countdowns": {}})
    transits: dict[str, dict[str, Any]] = field(default_factory=dict)
    pending_beats: dict[str, dict[str, Any]] = field(default_factory=dict)
    recent_beats: list[dict[str, Any]] = field(default_factory=list)
    scene_history: dict[str, str] = field(default_factory=dict)
    dialogue: dict[str, Any] = field(default_factory=lambda: {"session_id": "", "floor_turn": 0, "committed_turn": 0})

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "ContextState":
        source = value or {}
        if source and source.get("schema_version") != 4:
            raise ValueError("legacy runtime state detected; create a new v4 session from idle")
        known = {key: source[key] for key in cls.__dataclass_fields__ if key in source}
        return cls(**known).normalized()

    def normalized(self) -> "ContextState":
        self.schema_version = 4
        self.module = str(self.module).strip()
        self.characters = unique(self.characters)

        locations = self.locations if isinstance(self.locations, dict) else {}
        self.locations = {name: str(locations.get(name, "")).strip() for name in self.characters if str(locations.get(name, "")).strip()}
        missing_locations = set(self.characters).difference(self.locations)
        if missing_locations:
            raise ValueError("every character requires one anchored location: " + ", ".join(sorted(missing_locations)))
        positions = self.positions if isinstance(self.positions, dict) else {}
        self.positions = {name: str(positions.get(name, "")).strip() or "场景内（未细分）" for name in self.characters}

        transits = self.transits if isinstance(self.transits, dict) else {}
        self.transits = {
            name: {
                "from": self.locations.get(name, ""),
                "to": str(value.get("to", "")).strip(),
                "progress": max(0, int(value.get("progress", 0) or 0)),
                "required": max(1, int(value.get("required", 1) or 1)),
            }
            for name, value in transits.items()
            if name in self.characters and isinstance(value, dict) and str(value.get("to", "")).strip()
        }
        if any(value["progress"] >= value["required"] for value in self.transits.values()):
            raise ValueError("a transit progress must remain below its required ticks")

        scenes = self.scenes if isinstance(self.scenes, dict) else {}
        loaded = set(self.locations.values()) | {value["to"] for value in self.transits.values()}
        self.scenes = {}
        for name in sorted({item for item in loaded if item}, key=str.casefold):
            value = scenes.get(name, {}) if isinstance(scenes.get(name, {}), dict) else {}
            self.scenes[name] = {
                "phase": phase(value.get("phase", "exploration")),
                "npcs": unique(value.get("npcs", [])),
                "summary": str(value.get("summary", "")).strip(),
                "rules": unique(value.get("rules", [])),
            }

        facts = self.facts if isinstance(self.facts, dict) else {}
        self.facts = {key: unique(facts.get(key, [])) for key in ("known_clues", "unrevealed", "pending")}
        knowledge = self.knowledge if isinstance(self.knowledge, dict) else {}
        self.knowledge = {name: unique(knowledge.get(name, [])) for name in self.characters}

        raw_items = self.items if isinstance(self.items, dict) else {}
        self.items = {}
        for item_id, value in raw_items.items():
            if not isinstance(value, dict):
                continue
            holder = value.get("holder") if isinstance(value.get("holder"), dict) else {}
            holder_type, holder_id = str(holder.get("type", "")), str(holder.get("id", "")).strip()
            if holder_type not in {"character", "scene"} or not holder_id:
                continue
            if holder_type == "character" and holder_id not in self.characters:
                raise ValueError(f"item {item_id} has an unknown character holder")
            self.items[str(item_id)] = {"label": str(value.get("label", item_id)).strip(), "holder": {"type": holder_type, "id": holder_id}}

        raw_states = self.character_states if isinstance(self.character_states, dict) else {}
        self.character_states = {name: _mechanical_state(raw_states.get(name)) for name in self.characters}
        raw_eligibility = self.eligibility if isinstance(self.eligibility, dict) else {}
        self.eligibility = {
            name: {
                "can_act": bool((raw_eligibility.get(name) or {}).get("can_act", True)),
                "reason": str((raw_eligibility.get(name) or {}).get("reason", "")).strip(),
                "until_tick": (raw_eligibility.get(name) or {}).get("until_tick"),
            }
            for name in self.characters
        }
        timeline = self.timeline if isinstance(self.timeline, dict) else {}
        self.timeline = {
            "tick": max(0, int(timeline.get("tick", 0) or 0)),
            "countdowns": dict(timeline.get("countdowns", {})) if isinstance(timeline.get("countdowns"), dict) else {},
        }
        self.pending_beats = {str(key): dict(value) for key, value in (self.pending_beats or {}).items() if isinstance(value, dict)}
        self.recent_beats = [dict(value) for value in (self.recent_beats or []) if isinstance(value, dict)][-8:]
        self.scene_history = {str(key): str(value) for key, value in (self.scene_history or {}).items() if str(key).strip() and str(value).strip()}
        dialogue = self.dialogue if isinstance(self.dialogue, dict) else {}
        self.dialogue = {
            "session_id": str(dialogue.get("session_id", "")),
            "floor_turn": max(0, int(dialogue.get("floor_turn", 0) or 0)),
            "committed_turn": max(0, int(dialogue.get("committed_turn", 0) or 0)),
        }
        return self

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.normalized())

    def recover_eligibility(self) -> None:
        for value in self.eligibility.values():
            until = value.get("until_tick")
            if not value["can_act"] and until is not None and int(until) <= self.timeline["tick"]:
                value.update(can_act=True, reason="", until_tick=None)

    def eligible(self) -> list[str]:
        return [name for name in self.characters if self.eligibility[name]["can_act"]]

    def timed(self) -> bool:
        return bool(self.timeline["countdowns"]) or any(scene["phase"] in TIMED_PHASES for scene in self.scenes.values())

    def scene_groups(self) -> dict[str, dict[str, Any]]:
        return {
            scene: {
                "characters": [name for name in self.characters if self.locations.get(name) == scene],
                "positions": {name: self.positions.get(name, "") for name in self.characters if self.locations.get(name) == scene},
                "transits_to": [name for name, transit in self.transits.items() if transit["to"] == scene],
                **value,
            }
            for scene, value in self.scenes.items()
        }


@dataclass
class PreparationState:
    schema_version: int = 4
    module: str = ""
    characters: list[str] = field(default_factory=list)
    character_creation_active: bool = False
    character_draft: dict[str, Any] = field(default_factory=dict)
    dialogue: dict[str, Any] = field(default_factory=lambda: {"session_id": "", "floor_turn": 0, "committed_turn": 0})

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "PreparationState":
        source = value or {}
        if source and source.get("schema_version") != 4:
            raise ValueError("legacy preparation state detected; restart the v4 setup flow")
        known = {key: source[key] for key in cls.__dataclass_fields__ if key in source}
        return cls(**known).normalized()

    def normalized(self) -> "PreparationState":
        self.schema_version = 4
        self.module = str(self.module).strip()
        self.characters = unique(self.characters)
        self.character_creation_active = bool(self.character_creation_active)
        self.character_draft = dict(self.character_draft) if isinstance(self.character_draft, dict) else {}
        return self

    @property
    def missing(self) -> list[str]:
        return [key for key, value in (("module", self.module), ("characters", self.characters)) if not value]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.normalized())
