"""Small, single-source data model for CoC Context Engine v2."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


PHASES = {"exploration", "combat", "sanity", "chase", "healing", "endgame"}
BEAT_KINDS = {"free", "combat", "shared_check", "scene_transition", "world_event"}


def unique(values: list[str] | None) -> list[str]:
    return sorted({str(value).strip() for value in values or [] if str(value).strip()}, key=str.casefold)


def phase(value: str) -> str:
    value = str(value or "exploration").strip().lower()
    if value not in PHASES:
        raise ValueError(f"未知阶段: {value}")
    return value


@dataclass
class ContextState:
    """The only durable live-game state. Source markdown remains authoritative."""

    schema_version: int = 2
    module: str = ""
    characters: list[str] = field(default_factory=list)
    locations: dict[str, str] = field(default_factory=dict)
    scenes: dict[str, dict[str, Any]] = field(default_factory=dict)
    facts: dict[str, list[str]] = field(
        default_factory=lambda: {"known_clues": [], "unrevealed": [], "pending": []}
    )
    character_states: dict[str, Any] = field(default_factory=dict)
    pending_beat: dict[str, Any] | None = None
    last_beat: dict[str, Any] = field(default_factory=dict)
    scene_history: dict[str, str] = field(default_factory=dict)
    dialogue: dict[str, Any] = field(
        default_factory=lambda: {"session_id": "", "floor_turn": 0, "committed_turn": 0}
    )

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "ContextState":
        source = value or {}
        if source and source.get("schema_version") != 2:
            raise ValueError("检测到 v1 运行状态；请从 idle 创建新的 v2 跑团")
        fields = cls.__dataclass_fields__
        return cls(**{key: source[key] for key in fields if key in source}).normalized()

    def normalized(self) -> "ContextState":
        self.schema_version = 2
        self.module = str(self.module).strip()
        self.characters = unique(self.characters)
        raw_locations = self.locations if isinstance(self.locations, dict) else {}
        self.locations = {
            character: str(raw_locations.get(character, "")).strip()
            for character in self.characters
            if str(raw_locations.get(character, "")).strip()
        }
        raw_scenes = self.scenes if isinstance(self.scenes, dict) else {}
        self.scenes = {}
        for name in sorted(set(self.locations.values()), key=str.casefold):
            raw = raw_scenes.get(name, {}) if isinstance(raw_scenes.get(name, {}), dict) else {}
            self.scenes[name] = {
                "phase": phase(raw.get("phase", "exploration")),
                "npcs": unique(raw.get("npcs", [])),
                "summary": str(raw.get("summary", "")).strip(),
                "rules": unique(raw.get("rules", [])),
            }
        raw_facts = self.facts if isinstance(self.facts, dict) else {}
        self.facts = {key: unique(raw_facts.get(key, [])) for key in ("known_clues", "unrevealed", "pending")}
        self.character_states = {
            character: value for character, value in (self.character_states or {}).items()
            if character in self.characters
        }
        self.scene_history = {
            str(key).strip(): str(value).strip()
            for key, value in (self.scene_history or {}).items()
            if str(key).strip() and str(value).strip()
        }
        raw_dialogue = self.dialogue if isinstance(self.dialogue, dict) else {}
        self.dialogue = {
            "session_id": str(raw_dialogue.get("session_id", "")).strip(),
            "floor_turn": max(0, int(raw_dialogue.get("floor_turn", 0) or 0)),
            "committed_turn": max(0, int(raw_dialogue.get("committed_turn", 0) or 0)),
        }
        self.dialogue["floor_turn"] = min(self.dialogue["floor_turn"], self.dialogue["committed_turn"])
        if self.pending_beat is not None and not isinstance(self.pending_beat, dict):
            raise ValueError("pending_beat 必须是对象")
        self.last_beat = dict(self.last_beat) if isinstance(self.last_beat, dict) else {}
        return self

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.normalized())

    def scene_groups(self) -> dict[str, dict[str, Any]]:
        groups: dict[str, dict[str, Any]] = {}
        for scene_name in sorted(self.scenes, key=str.casefold):
            groups[scene_name] = {
                "characters": [name for name in self.characters if self.locations.get(name) == scene_name],
                **self.scenes[scene_name],
            }
        return groups


@dataclass
class PreparationState:
    """Spoiler-free setup lobby. It intentionally has no play mode."""

    schema_version: int = 2
    module: str = ""
    characters: list[str] = field(default_factory=list)
    character_creation: bool = False
    character_draft: dict[str, Any] = field(default_factory=dict)
    dialogue: dict[str, Any] = field(default_factory=lambda: {"session_id": "", "floor_turn": 0, "committed_turn": 0})

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "PreparationState":
        source = value or {}
        if source and source.get("schema_version") != 2:
            raise ValueError("检测到 v1 准备状态；请重新开始 v2 准备流程")
        fields = cls.__dataclass_fields__
        return cls(**{key: source[key] for key in fields if key in source}).normalized()

    def normalized(self) -> "PreparationState":
        self.schema_version = 2
        self.module = str(self.module).strip()
        self.characters = unique(self.characters)
        self.character_creation = bool(self.character_creation)
        self.character_draft = dict(self.character_draft) if isinstance(self.character_draft, dict) else {}
        raw = self.dialogue if isinstance(self.dialogue, dict) else {}
        self.dialogue = {"session_id": str(raw.get("session_id", "")).strip(), "floor_turn": max(0, int(raw.get("floor_turn", 0) or 0)), "committed_turn": max(0, int(raw.get("committed_turn", 0) or 0))}
        return self

    @property
    def missing(self) -> list[str]:
        return [name for name, value in (("module", self.module), ("characters", self.characters)) if not value]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.normalized())
