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

PLAY_MODES = {"solo", "multiplayer"}
ACTION_STATUSES = {"collecting", "resolving"}


def _sorted_unique(values: list[str] | tuple[str, ...] | None) -> list[str]:
    return sorted({str(value).strip() for value in values or [] if str(value).strip()}, key=str.casefold)


@dataclass
class ContextState:
    """Authoritative routing and volatile game state.

    Canonical story, scene, rule, and character source text remains in files.
    This object only stores routing decisions and facts learned during play.
    """

    schema_version: int = 1
    play_mode: str = "solo"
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
    player_locations: dict[str, str] = field(default_factory=dict)
    scene_states: dict[str, Any] = field(default_factory=dict)
    action_cycle: dict[str, Any] = field(default_factory=dict)
    dialogue_floor_turn: int = 0
    last_committed_turn: int = 0
    commit_tracking_started: bool = False
    dialogue_session_id: str = ""

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "ContextState":
        source = value or {}
        known_fields = cls.__dataclass_fields__
        state = cls(**{key: source[key] for key in known_fields if key in source})
        return state.normalized()

    def normalized(self) -> "ContextState":
        mode = str(self.play_mode or "").strip().lower()
        self.play_mode = mode if mode in PLAY_MODES else "solo"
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

        raw_locations = (
            self.player_locations if isinstance(self.player_locations, dict) else {}
        )
        self.player_locations = {
            player: str(raw_locations.get(player) or self.scene).strip()
            for player in self.active_players
            if str(raw_locations.get(player) or self.scene).strip()
        }
        current_scenes = set(self.player_locations.values())
        if self.scene and not current_scenes:
            current_scenes.add(self.scene)
        raw_scene_states = self.scene_states if isinstance(self.scene_states, dict) else {}
        normalized_scene_states: dict[str, Any] = {}
        for scene in sorted(current_scenes, key=str.casefold):
            raw = raw_scene_states.get(scene, {})
            raw = raw if isinstance(raw, dict) else {}
            default_phase = self.phase if scene == self.scene else "exploration"
            scene_phase = str(raw.get("phase", default_phase)).strip().lower()
            if scene_phase not in PHASES:
                scene_phase = "exploration"
            default_npcs = self.active_npcs if scene == self.scene else []
            normalized_scene_states[scene] = {
                "phase": scene_phase,
                "active_npcs": _sorted_unique(raw.get("active_npcs", default_npcs)),
                "scene_summary": str(raw.get("scene_summary", "")).strip(),
            }
        self.scene_states = normalized_scene_states

        if self.active_players:
            primary_scene = self.player_locations.get(self.active_players[0], self.scene)
            if primary_scene:
                self.scene = primary_scene
        primary_state = self.scene_states.get(self.scene, {})
        if primary_state:
            self.phase = str(primary_state.get("phase", self.phase))
            self.active_npcs = list(primary_state.get("active_npcs", []))
            self.scene_summary = str(primary_state.get("scene_summary", ""))

        raw_cycle = self.action_cycle if isinstance(self.action_cycle, dict) else {}
        try:
            cycle_number = max(1, int(raw_cycle.get("number", 1)))
        except (TypeError, ValueError):
            cycle_number = 1
        cycle_status = str(raw_cycle.get("status", "collecting")).strip().lower()
        if cycle_status not in ACTION_STATUSES:
            cycle_status = "collecting"
        raw_declared = raw_cycle.get("declared_actions", {})
        raw_declared = raw_declared if isinstance(raw_declared, dict) else {}
        declared_actions: dict[str, Any] = {}
        for player in self.active_players:
            raw_action = raw_declared.get(player)
            if isinstance(raw_action, str):
                raw_action = {"action": raw_action}
            if not isinstance(raw_action, dict):
                continue
            action = str(raw_action.get("action", "")).strip()
            if not action:
                continue
            declared_actions[player] = {
                "action": action,
                "scene": str(
                    raw_action.get("scene") or self.player_locations.get(player, self.scene)
                ).strip(),
            }
        raw_unable = raw_cycle.get("unable_to_act", {})
        raw_unable = raw_unable if isinstance(raw_unable, dict) else {}
        unable_to_act = {
            player: str(raw_unable.get(player) or "无法行动").strip()
            for player in self.active_players
            if player in raw_unable
        }
        for player in unable_to_act:
            declared_actions.pop(player, None)
        last_resolved = raw_cycle.get("last_resolved", {})
        raw_completion = raw_cycle.get("completion_pending", {})
        raw_completion = raw_completion if isinstance(raw_completion, dict) else {}
        resolution_summary = str(raw_completion.get("resolution_summary", "")).strip()
        try:
            requested_turn = max(0, int(raw_completion.get("requested_turn", 0)))
        except (TypeError, ValueError):
            requested_turn = 0
        completion_pending = (
            {
                "resolution_summary": resolution_summary,
                "requested_turn": requested_turn,
            }
            if cycle_status == "resolving" and resolution_summary
            else {}
        )
        self.action_cycle = {
            "number": cycle_number,
            "status": cycle_status,
            "declared_actions": declared_actions,
            "unable_to_act": unable_to_act,
            "resolution_committed": bool(
                raw_cycle.get("resolution_committed", False)
            )
            if cycle_status == "resolving"
            else False,
            "completion_pending": completion_pending,
            "last_resolved": dict(last_resolved)
            if isinstance(last_resolved, dict)
            else {},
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
        self.dialogue_session_id = str(self.dialogue_session_id or "").strip()
        self.schema_version = 1
        return self

    def to_dict(self) -> dict[str, Any]:
        self.normalized()
        return asdict(self)

    def scene_groups(self) -> dict[str, Any]:
        self.normalized()
        groups: dict[str, Any] = {}
        for scene in sorted(set(self.player_locations.values()), key=str.casefold):
            scene_state = self.scene_states.get(scene, {})
            groups[scene] = {
                "players": [
                    player
                    for player in self.active_players
                    if self.player_locations.get(player) == scene
                ],
                "phase": scene_state.get("phase", "exploration"),
                "active_npcs": list(scene_state.get("active_npcs", [])),
                "scene_summary": scene_state.get("scene_summary", ""),
            }
        return groups

    def action_gate(self) -> dict[str, Any]:
        self.normalized()
        cycle = self.action_cycle
        unable = cycle["unable_to_act"]
        declared = cycle["declared_actions"]
        required = [player for player in self.active_players if player not in unable]
        missing = [player for player in required if player not in declared]
        return {
            "enabled": self.play_mode == "multiplayer",
            "number": cycle["number"],
            "status": cycle["status"],
            "required_players": required,
            "missing_players": missing,
            "ready_for_resolution": (
                self.play_mode == "multiplayer"
                and cycle["status"] == "collecting"
                and not missing
            ),
            "resolution_committed": cycle["resolution_committed"],
            "completion_pending": bool(cycle["completion_pending"]),
            "required_delivery": cycle["completion_pending"].get(
                "resolution_summary", ""
            ),
            "declared_actions": declared,
            "unable_to_act": unable,
            "last_resolved": cycle["last_resolved"],
        }

    def context_view(self) -> dict[str, Any]:
        value = self.to_dict()
        value["scene_groups"] = self.scene_groups()
        value["action_gate"] = self.action_gate()
        return value


@dataclass
class PreparationState:
    """Durable pre-game lobby state without loading scenario secrets."""

    schema_version: int = 1
    play_mode: str = ""
    selected_module: str = ""
    active_players: list[str] = field(default_factory=list)
    character_creation: bool = False
    character_draft: dict[str, Any] = field(default_factory=dict)
    dialogue_floor_turn: int = 0
    last_committed_turn: int = 0
    dialogue_session_id: str = ""

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "PreparationState":
        source = value or {}
        known_fields = cls.__dataclass_fields__
        state = cls(**{key: source[key] for key in known_fields if key in source})
        return state.normalized()

    def normalized(self) -> "PreparationState":
        mode = str(self.play_mode or "").strip().lower()
        self.play_mode = mode if mode in PLAY_MODES else ""
        self.selected_module = str(self.selected_module or "").strip()
        self.active_players = _sorted_unique(self.active_players)
        self.character_creation = bool(self.character_creation)
        self.character_draft = (
            dict(self.character_draft)
            if isinstance(self.character_draft, dict)
            else {}
        )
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
        self.dialogue_session_id = str(self.dialogue_session_id or "").strip()
        self.schema_version = 1
        return self

    @property
    def missing(self) -> list[str]:
        missing: list[str] = []
        if not self.play_mode:
            missing.append("play_mode")
        if not self.selected_module:
            missing.append("module")
        if not self.active_players:
            missing.append("characters")
        return missing

    @property
    def status(self) -> str:
        if self.character_creation:
            return "character_creation"
        return "ready" if not self.missing else "preparing"

    def to_dict(self) -> dict[str, Any]:
        self.normalized()
        return asdict(self)
