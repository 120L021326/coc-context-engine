"""CoC Context Engine v3 durable state."""
from __future__ import annotations
from dataclasses import asdict, dataclass, field
from typing import Any

PHASES = {"exploration", "combat", "sanity", "chase", "healing", "endgame"}
TIMED_PHASES = {"combat", "chase"}

def unique(values: list[str] | None) -> list[str]:
    return sorted({str(v).strip() for v in values or [] if str(v).strip()}, key=str.casefold)
def phase(value: str) -> str:
    value = str(value or "exploration").strip().lower()
    if value not in PHASES: raise ValueError(f"未知阶段: {value}")
    return value

@dataclass
class ContextState:
    schema_version: int = 3
    module: str = ""
    characters: list[str] = field(default_factory=list)
    locations: dict[str, str] = field(default_factory=dict)
    scenes: dict[str, dict[str, Any]] = field(default_factory=dict)
    facts: dict[str, list[str]] = field(default_factory=lambda: {"known_clues": [], "unrevealed": [], "pending": []})
    character_states: dict[str, Any] = field(default_factory=dict)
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
        if source and source.get("schema_version") != 3: raise ValueError("检测到旧运行状态；请从 idle 创建新的 v3 跑团")
        return cls(**{k: source[k] for k in cls.__dataclass_fields__ if k in source}).normalized()

    def normalized(self) -> "ContextState":
        self.schema_version = 3; self.module = str(self.module).strip(); self.characters = unique(self.characters)
        raw = self.locations if isinstance(self.locations, dict) else {}
        self.locations = {c: str(raw.get(c, "")).strip() for c in self.characters if str(raw.get(c, "")).strip()}
        scenes = self.scenes if isinstance(self.scenes, dict) else {}; self.scenes = {}
        for name in sorted(set(self.locations.values()) | {str(v.get("to", "")) for v in (self.transits or {}).values() if isinstance(v, dict)}, key=str.casefold):
            if not name: continue
            item = scenes.get(name, {}) if isinstance(scenes.get(name, {}), dict) else {}
            self.scenes[name] = {"phase": phase(item.get("phase", "exploration")), "npcs": unique(item.get("npcs", [])), "summary": str(item.get("summary", "")).strip(), "rules": unique(item.get("rules", []))}
        facts = self.facts if isinstance(self.facts, dict) else {}; self.facts = {k: unique(facts.get(k, [])) for k in ("known_clues", "unrevealed", "pending")}
        self.character_states = {c: v for c, v in (self.character_states or {}).items() if c in self.characters}
        raw_elig = self.eligibility if isinstance(self.eligibility, dict) else {}
        self.eligibility = {c: {"can_act": bool((raw_elig.get(c) or {}).get("can_act", True)), "reason": str((raw_elig.get(c) or {}).get("reason", "")).strip(), "until_tick": (raw_elig.get(c) or {}).get("until_tick")} for c in self.characters}
        timeline = self.timeline if isinstance(self.timeline, dict) else {}; self.timeline = {"tick": max(0, int(timeline.get("tick", 0) or 0)), "countdowns": dict(timeline.get("countdowns", {})) if isinstance(timeline.get("countdowns", {}), dict) else {}}
        self.transits = {c: {"from": str(v.get("from", self.locations.get(c, ""))).strip(), "to": str(v.get("to", "")).strip(), "progress": max(0, int(v.get("progress", 0) or 0)), "required": max(1, int(v.get("required", 1) or 1))} for c, v in (self.transits or {}).items() if c in self.characters and isinstance(v, dict) and str(v.get("to", "")).strip()}
        self.pending_beats = {str(k): dict(v) for k, v in (self.pending_beats or {}).items() if isinstance(v, dict)}
        self.recent_beats = [dict(v) for v in (self.recent_beats or []) if isinstance(v, dict)][-8:]
        self.scene_history = {str(k): str(v) for k, v in (self.scene_history or {}).items() if str(k).strip() and str(v).strip()}
        d = self.dialogue if isinstance(self.dialogue, dict) else {}; self.dialogue = {"session_id": str(d.get("session_id", "")), "floor_turn": max(0, int(d.get("floor_turn", 0) or 0)), "committed_turn": max(0, int(d.get("committed_turn", 0) or 0))}
        return self
    def to_dict(self) -> dict[str, Any]: return asdict(self.normalized())
    def recover_eligibility(self) -> None:
        """Apply deterministic, tick-based recovery before deriving a node."""
        for value in self.eligibility.values():
            until = value.get("until_tick")
            if not value["can_act"] and until is not None and int(until) <= self.timeline["tick"]:
                value.update(can_act=True, reason="", until_tick=None)

    def eligible(self) -> list[str]:
        return [c for c in self.characters if self.eligibility[c]["can_act"]]
    def timed(self) -> bool: return bool(self.timeline["countdowns"]) or any(s["phase"] in TIMED_PHASES for s in self.scenes.values())
    def scene_groups(self) -> dict[str, dict[str, Any]]:
        return {s: {"characters": [c for c in self.characters if self.locations.get(c) == s], "transits_to": [c for c, t in self.transits.items() if t["to"] == s], **v} for s, v in self.scenes.items()}

@dataclass
class PreparationState:
    schema_version: int = 3; module: str = ""; characters: list[str] = field(default_factory=list); character_creation: bool = False; character_draft: dict[str, Any] = field(default_factory=dict); dialogue: dict[str, Any] = field(default_factory=lambda: {"session_id": "", "floor_turn": 0, "committed_turn": 0})
    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "PreparationState":
        source=value or {}
        if source and source.get("schema_version") != 3: raise ValueError("检测到旧准备状态；请重新开始 v3 准备流程")
        return cls(**{k: source[k] for k in cls.__dataclass_fields__ if k in source}).normalized()
    def normalized(self) -> "PreparationState": self.schema_version=3; self.module=str(self.module).strip(); self.characters=unique(self.characters); return self
    @property
    def missing(self) -> list[str]: return [k for k,v in (("module",self.module),("characters",self.characters)) if not v]
    def to_dict(self) -> dict[str, Any]: return asdict(self.normalized())
