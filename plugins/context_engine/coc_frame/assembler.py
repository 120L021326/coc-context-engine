"""Three cache-friendly frames: canonical, route, then volatile dialogue/state."""

from __future__ import annotations

import hashlib
import json
import os
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .dialogue import build_dialogue_window, content_text, current_turn_contract
from .model import ContextState, PreparationState, unique
from .routing import rule_path, select_rule_bundles
from .state_store import StateStore


class ContextAssemblyError(RuntimeError): pass
class ContextBudgetError(ContextAssemblyError): pass


@dataclass(frozen=True)
class AssembledContext:
    messages: list[dict[str, Any]]
    canonical_signature: str
    route_signature: str
    estimated_tokens: int
    observed_turn: int
    sources: tuple[str, ...]


def resolve_coc_root(explicit: Path | None = None) -> Path:
    if explicit: return explicit.resolve()
    configured = os.environ.get("COC_ROOT")
    if configured: return Path(configured).resolve()
    return Path.cwd() / "coc"


def _token_estimate(messages: list[dict[str, Any]]) -> int:
    return sum(len(content_text(item.get("content"))) + 8 for item in messages)


def _signature(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


class FrameAssembler:
    def __init__(self, coc_root: Path, *, recent_messages: int = 12, dialogue_summary_chars: int = 3000, dialogue_recent_chars: int = 8000, reserve_output_tokens: int = 4096):
        self.coc_root = Path(coc_root).resolve(); self.repository_root = self.coc_root.parent
        self.store = StateStore(self.coc_root); self.recent_messages = recent_messages
        self.dialogue_summary_chars = dialogue_summary_chars; self.dialogue_recent_chars = dialogue_recent_chars; self.reserve_output_tokens = reserve_output_tokens

    def _read(self, path: Path, *, required: bool = True) -> tuple[str, str] | None:
        if not path.is_file():
            if required: raise ContextAssemblyError(f"缺少上下文源文件: {path}")
            return None
        try: label = path.resolve().relative_to(self.repository_root).as_posix()
        except ValueError: label = path.name
        text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
        return label, f"\n===== SOURCE: {label} =====\n{text}\n"

    def _message(self, tier: str, body: str, signature: str = "") -> str:
        marker = f'<coc-context-frame tier="{tier}"' + (f' signature="{signature}"' if signature else "") + ">"
        return marker + body + "\n</coc-context-frame>"

    def _canonical(self, state: ContextState) -> tuple[str, list[str]]:
        paths = [self.repository_root / "SOUL.md", self.repository_root / "skills" / "coc-trpg" / "SKILL.md", self.repository_root / "skills" / "coc7e-keeper" / "SKILL.md", rule_path(self.repository_root, "core-check"), self.store.guide_dir(state.module) / "00-总览.md"]
        appendix = self.store.guide_dir(state.module) / "附录-角色与怪物.md"
        if appendix.is_file(): paths.append(appendix)
        for name in state.characters:
            core = self.store.character_core_path(name)
            if core.is_file(): paths.append(core)
        labels: list[str] = []; blocks: list[str] = []
        for path in paths:
            source = self._read(path, required=path.name not in {"SOUL.md", "附录-角色与怪物.md"})
            if source: labels.append(source[0]); blocks.append(source[1])
        return "\nAuthority sources are complete and never dialogue-compressed. Do not reveal unrevealed facts.\n" + "".join(blocks), labels

    def _route(self, state: ContextState, incoming: str) -> tuple[str, list[str]]:
        pending_destinations: dict[str, list[str]] = {}
        pending_rules: list[str] = []
        for beat_id, beat in state.pending_beats.items():
            destinations = unique([str(action.get("travel", {}).get("to", "")) for action in beat.get("declarations", {}).values() if action.get("kind") == "travel"])
            if destinations:
                pending_destinations[beat_id] = destinations
            pending_rules.extend(beat.get("rules_needed", []))
        scene_names = sorted(set(state.scenes) | {scene for values in pending_destinations.values() for scene in values}, key=str.casefold)
        paths = [self.store.resolve_scene(state.module, scene) for scene in scene_names]
        for bundle in select_rule_bundles(state, unique(pending_rules)): paths.append(rule_path(self.repository_root, bundle))
        labels: list[str] = []; blocks: list[str] = []
        seen: set[Path] = set()
        for path in paths:
            if path.resolve() in seen: continue
            seen.add(path.resolve()); source = self._read(path)
            if source: labels.append(source[0]); blocks.append(source[1])
        groups = json.dumps(state.scene_groups(), ensure_ascii=False, sort_keys=True, indent=2)
        pending = json.dumps(pending_destinations, ensure_ascii=False, sort_keys=True, indent=2)
        return "\n===== LIVE SCENE GROUPS =====\n" + groups + "\n===== PENDING DESTINATION GUIDES =====\n" + pending + "\nLive and pending destination scenes are complete. A pending destination is context for model adjudication, not proof that a character arrived or entered. Do not mix information across scene groups.\n" + "".join(blocks), labels

    def _preparation(self, preparation: PreparationState, incoming: str) -> tuple[str, str, list[str]]:
        paths = [self.repository_root / "SOUL.md", self.repository_root / "skills" / "coc-trpg" / "SKILL.md", self.repository_root / "skills" / "coc7e-keeper" / "SKILL.md"]
        for name in preparation.characters:
            path = self.store.character_core_path(name)
            if path.is_file(): paths.append(path)
        labels: list[str] = []; blocks: list[str] = []
        for path in paths:
            source = self._read(path, required=path.name != "SOUL.md")
            if source: labels.append(source[0]); blocks.append(source[1])
        canonical = "\nThis is spoiler-free setup. Do not load module overview, scenes, or secrets.\n" + "".join(blocks)
        route = "\n===== SETUP STATE =====\n" + json.dumps({**preparation.to_dict(), "missing": preparation.missing}, ensure_ascii=False, indent=2, sort_keys=True)
        if preparation.character_creation_active:
            for bundle in ("character-creation", "skills"):
                source = self._read(rule_path(self.repository_root, bundle)); labels.append(source[0]); route += source[1]  # type: ignore[index]
        return canonical, route, labels

    def _idle(self) -> tuple[str, str, list[str]]:
        paths = [self.repository_root / "SOUL.md", self.repository_root / "skills" / "coc-trpg" / "SKILL.md", self.repository_root / "skills" / "coc7e-keeper" / "SKILL.md"]
        labels: list[str] = []; blocks: list[str] = []
        for path in paths:
            source = self._read(path, required=path.name != "SOUL.md")
            if source: labels.append(source[0]); blocks.append(source[1])
        canonical = "\nThis is spoiler-free idle/bootstrap context. Do not load story files.\n" + "".join(blocks)
        return canonical, "\n===== LIFECYCLE =====\nidle\n", labels

    @staticmethod
    def _incoming(request: list[dict[str, Any]], incoming: dict[str, Any] | None) -> str:
        if incoming:
            text = content_text(incoming.get("content")).strip()
            if text: return text
        for item in reversed(request):
            if item.get("role") == "user":
                text = content_text(item.get("content")).strip()
                if text and not text.startswith("<coc-context-frame"): return text
        return ""

    def assemble(self, request_messages: list[dict[str, Any]], *, conversation_messages: list[dict[str, Any]] | None = None, incoming_message: dict[str, Any] | None = None, budget_tokens: int = 0) -> AssembledContext:
        incoming = self._incoming(request_messages, incoming_message)
        active = self.store.load_active(); preparation = self.store.load_preparation()
        if active:
            canonical, canonical_labels = self._canonical(active); route, route_labels = self._route(active, incoming); volatile_state: Any = active.to_dict(); labels = canonical_labels + route_labels
            floor, committed = active.dialogue["floor_turn"], active.dialogue["committed_turn"]
            lifecycle, missing = "active", []
        elif preparation:
            canonical, route, labels = self._preparation(preparation, incoming)  # type: ignore[arg-type]
            volatile_state = preparation.to_dict()  # type: ignore[union-attr]
            floor, committed = preparation.dialogue["floor_turn"], preparation.dialogue["committed_turn"]  # type: ignore[union-attr]
            lifecycle, missing = "preparing", preparation.missing
        else:
            canonical, route, labels = self._idle()
            volatile_state = {"lifecycle": "idle"}
            floor = committed = 0
            lifecycle, missing = "idle", []
        canonical_sig, route_sig = _signature(canonical), _signature(route)
        controls = [deepcopy(item) for item in request_messages if item.get("role") in {"system", "developer"}]
        fixed = controls + [{"role": "user", "content": self._message("canonical", canonical, canonical_sig)}, {"role": "user", "content": self._message("route", route, route_sig)}]
        budget_limited = budget_tokens > 0
        usable = max(0, budget_tokens - self.reserve_output_tokens) if budget_limited else 0
        fixed_cost = _token_estimate(fixed)
        if budget_limited and fixed_cost > usable: raise ContextBudgetError(f"权威上下文需要约 {fixed_cost} tokens，预算仅 {usable}")
        remaining = max(0, usable - fixed_cost) if budget_limited else self.dialogue_summary_chars + self.dialogue_recent_chars
        window = build_dialogue_window(conversation_messages, incoming_text=incoming, dialogue_floor_turn=floor, last_committed_turn=committed, recent_messages=self.recent_messages, summary_chars=min(self.dialogue_summary_chars, remaining // 3), recent_chars=min(self.dialogue_recent_chars, remaining))
        pending_hint = ""
        if active:
            waits = []
            for beat_id, pending in active.pending_beats.items():
                missing = [name for name in pending.get("participants", []) if name not in pending.get("declarations", {})]
                waits.append({"id": beat_id, "mode": pending.get("mode"), "gate_members": pending.get("participants", []), "declared_characters": sorted(pending.get("declarations", {})), "waiting_for": missing, "scenes": pending.get("scenes", []), "next_call": self.store.pending_next_call(beat_id)})
            pending_hint = "\n===== TIME AND SYNCHRONIZATION =====\n" + json.dumps({"timeline": active.timeline, "eligibility": active.eligibility, "transits": active.transits, "pending_beats": waits}, ensure_ascii=False, sort_keys=True) + "\nSubmit story semantics, never beat kinds or participants.\n"
        # request_messages is the already-selected API request and may omit the
        # assistant/tool pair from earlier iterations in this same user turn.
        # Hermes passes the durable, complete trajectory separately.
        contract_messages = conversation_messages if conversation_messages is not None else request_messages
        contract = current_turn_contract(contract_messages, incoming, lifecycle=lifecycle, missing=missing)
        volatile = "\n===== TURN CONTRACT =====\n" + json.dumps(contract, ensure_ascii=False, sort_keys=True) + "\n===== STRUCTURED STATE =====\n" + json.dumps(volatile_state, ensure_ascii=False, indent=2, sort_keys=True) + pending_hint + "\n===== COMPACTED OLDER DIALOGUE =====\n" + (window.summary or "(none)") + "\n===== RECENT DIALOGUE =====\n" + (window.recent or "(none)") + "\n===== CURRENT PLAYER INPUT =====\n" + incoming
        messages = fixed + [{"role": "user", "content": self._message("volatile", volatile)}]
        estimated = _token_estimate(messages)
        if budget_limited and estimated > usable: raise ContextBudgetError("在不截断权威资料和未提交对话的前提下，动态帧超出预算")
        return AssembledContext(messages, canonical_sig, route_sig, estimated, window.total_turns + (1 if incoming else 0), tuple(labels))
