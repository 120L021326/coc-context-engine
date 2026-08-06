"""Data model for the CoC context router."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


PHASES = {
    "exploration",
    "combat",
    "sanity",
    "chase",
    "healing",
    "character_creation",
    "endgame",
}


def _sorted_unique(values: list[str] | tuple[str, ...] | None) -> list[str]:
    return sorted({str(value).strip() for value in values or [] if str(value).strip()}, key=str.casefold)


@dataclass
class ContextState:
    """Authoritative routing and volatile game state.

    Canonical story, scene, rule, and character source text remains in files.
    This object only stores routing decisions and facts learned during play.
    """

    schema_version: int = 1
    module: str = ""
    scene: str = ""
    phase: str = "exploration"
    active_players: list[str] = field(default_factory=list)
    active_npcs: list[str] = field(default_factory=list)
    rule_bundles: list[str] = field(default_factory=list)
    known_clues: list[str] = field(default_factory=list)
    unrevealed: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    scene_summary: str = ""
    scene_history: dict[str, str] = field(default_factory=dict)
    character_states: dict[str, Any] = field(default_factory=dict)
    dialogue_floor_turn: int = 0
    last_committed_turn: int = 0
    commit_tracking_started: bool = False

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "ContextState":
        source = value or {}
        known_fields = cls.__dataclass_fields__
        state = cls(**{key: source[key] for key in known_fields if key in source})
        return state.normalized()

    def normalized(self) -> "ContextState":
        self.module = str(self.module).strip()
        self.scene = str(self.scene).strip()
        phase = str(self.phase).strip().lower()
        self.phase = phase if phase in PHASES else "exploration"
        self.active_players = _sorted_unique(self.active_players)
        self.active_npcs = _sorted_unique(self.active_npcs)
        self.rule_bundles = _sorted_unique(self.rule_bundles)
        self.known_clues = _sorted_unique(self.known_clues)
        self.unrevealed = _sorted_unique(self.unrevealed)
        self.pending = _sorted_unique(self.pending)
        self.scene_summary = str(self.scene_summary).strip()
        self.scene_history = {
            str(key).strip(): str(value).strip()
            for key, value in sorted(
                (self.scene_history or {}).items(), key=lambda item: str(item[0]).casefold()
            )
            if str(key).strip() and str(value).strip()
        }
        self.character_states = {
            str(key): value
            for key, value in sorted(
                (self.character_states or {}).items(), key=lambda item: str(item[0]).casefold()
            )
        }
        try:
            self.dialogue_floor_turn = max(0, int(self.dialogue_floor_turn))
        except (TypeError, ValueError):
            self.dialogue_floor_turn = 0
        try:
            self.last_committed_turn = max(0, int(self.last_committed_turn))
        except (TypeError, ValueError):
            self.last_committed_turn = 0
        self.dialogue_floor_turn = min(
            self.dialogue_floor_turn, self.last_committed_turn
        )
        self.commit_tracking_started = bool(self.commit_tracking_started)
        self.schema_version = 1
        return self

    def to_dict(self) -> dict[str, Any]:
        self.normalized()
        return asdict(self)
