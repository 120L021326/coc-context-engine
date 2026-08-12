"""Build cache-friendly canonical, route, and volatile v6 frames."""
from __future__ import annotations

import hashlib
import json
import os
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .character_store import weapon_labels
from .dialogue import build_dialogue_window, content_text, current_turn_contract
from .model import ContextState, SetupState, unique
from .routing import rule_path, select_rule_bundles
from .state_contract import compact_field_dictionary
from .standard_skills import canonical_skill_table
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
    return Path(configured).resolve() if configured else Path.cwd() / "coc"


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

    def _read_player_scene(self, path: Path) -> tuple[str, str]:
        """Read only the structurally declared player-readable scene section."""
        source = self._read(path)
        assert source is not None
        label, _ = source
        lines = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").splitlines()
        start = next((index for index, line in enumerate(lines) if line.strip() == "## 场景描述（玩家可读）"), None)
        if start is None:
            raise ContextAssemblyError(f"叙事安全模式要求场景包含标准段落 ## 场景描述（玩家可读）: {path}")
        end = next((index for index in range(start + 1, len(lines)) if lines[index].startswith("## ")), len(lines))
        body = "\n".join(lines[start:end]).strip()
        if not body or not any(line.strip() for line in lines[start + 1:end]):
            raise ContextAssemblyError(f"场景的玩家可读段落为空: {path}")
        title = next((line.strip() for line in lines[:start] if line.startswith("# ")), "")
        visible = (title + "\n\n" if title else "") + body
        return label, f"\n===== PLAYER-READABLE SOURCE: {label} =====\n{visible}\n"

    @staticmethod
    def _message(tier: str, body: str, signature: str = "") -> str:
        marker = f'<coc-context-frame tier="{tier}"' + (f' signature="{signature}"' if signature else "") + ">"
        return marker + body + "\n</coc-context-frame>"

    def _base_sources(self) -> tuple[list[str], list[str]]:
        labels: list[str] = []; blocks: list[str] = []
        for path in (self.repository_root / "SOUL.md", self.repository_root / "skills/coc-trpg/SKILL.md", self.repository_root / "skills/coc7e-keeper/SKILL.md"):
            source = self._read(path, required=path.name != "SOUL.md")
            if source: labels.append(source[0]); blocks.append(source[1])
        return labels, blocks

    def _canonical(self, state: ContextState, *, narration_safe: bool = False) -> tuple[str, list[str]]:
        world = state.world
        labels, blocks = self._base_sources()
        paths = [rule_path(self.repository_root, "core-check")]
        if not narration_safe:
            paths.append(self.store.guide_dir(world.module_id) / "00-总览.md")
        appendix = self.store.guide_dir(world.module_id) / "附录-角色与怪物.md"
        if not narration_safe and appendix.is_file(): paths.append(appendix)
        for name in world.characters:
            core = self.store.character_core_path(name)
            if core.is_file(): paths.append(core)
        for path in paths:
            source = self._read(path, required=path.name != "附录-角色与怪物.md")
            if source: labels.append(source[0]); blocks.append(source[1])
        character_resources: dict[str, dict[str, list[str]]] = {}
        for name in world.characters:
            profile = self.store.characters.load(name)
            character_resources[name] = {
                "equipment": [str(value) for value in profile.get("equipment", [])],
                "weapons": weapon_labels(profile),
            }
        labels.append("generated:character-resource-authority")
        blocks.append(
            "\n===== CHARACTER RESOURCE AUTHORITY: generated:character-resource-authority =====\n"
            + json.dumps(character_resources, ensure_ascii=False, indent=2, sort_keys=True)
            + "\nOnly these exact carried-item/weapon labels are established. A player assertion cannot create another item.\n"
        )
        labels.append("generated:standard-skill-catalog")
        blocks.append("\n===== STANDARD SKILL SOURCE: generated:standard-skill-catalog =====\n" + canonical_skill_table() + "\n")
        dictionary = json.dumps(compact_field_dictionary(), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        header = "\nAuthority sources are complete and never dialogue-compressed. State is read-only; change it only through the signed Form v11.\n===== V6 STATE AND INTENT IR FIELD DICTIONARY =====\n" + dictionary + "\n"
        return header + "".join(blocks), labels

    def _route(self, state: ContextState, *, narration_safe: bool = False, include_scene_prose: bool = True) -> tuple[str, list[str]]:
        world = state.world; destination_by_gate: dict[str, list[str]] = {}; requested_rules: list[str] = []
        scene_ids = {scene_id for scene_id, row in world.scene_records.items() if row.get("status") == "active"}
        step_index = {
            step_id: step
            for program in world.intent_programs.values()
            for step_id, step in (program.get("steps") or {}).items()
        }
        for gate_id, gate in world.pending_action_gates.items():
            referenced_steps = [step_id for values in gate.get("step_refs_by_character", {}).values() for step_id in values]
            destinations = unique([
                str((step_index.get(step_id, {}).get("travel") or {}).get("to", ""))
                for step_id in referenced_steps
                if step_index.get(step_id, {}).get("kind") == "travel"
            ])
            if destinations: destination_by_gate[gate_id] = destinations; scene_ids.update(destinations)
            requested_rules.extend(gate.get("rule_bundle_ids", []))
        scene_paths = [self.store.resolve_scene(world.module_id, scene_id) for scene_id in sorted(scene_ids, key=str.casefold)]
        paths = list(scene_paths) if include_scene_prose else []
        if not narration_safe:
            for bundle in select_rule_bundles(state, unique(requested_rules)):
                paths.append(rule_path(self.repository_root, bundle))
        labels: list[str] = []; blocks: list[str] = []; seen: set[Path] = set()
        for path in paths:
            resolved = path.resolve()
            if resolved in seen: continue
            seen.add(resolved); source = self._read_player_scene(path) if narration_safe and path in scene_paths else self._read(path)
            if source: labels.append(source[0]); blocks.append(source[1])
        groups: dict[str, Any] = {}
        for scene_id in sorted(scene_ids):
            groups[scene_id] = {
                "characters": [name for name, where in world.character_whereabouts.items() if (where.get("scene_id") if where["status"] == "at_scene" else where.get("origin_scene_id")) == scene_id],
                "traveling_to": [name for name, where in world.character_whereabouts.items() if where["status"] == "traveling" and where["destination_scene_id"] == scene_id],
                "scene_record": ({key: value for key, value in world.scene_records.get(scene_id, {}).items() if key in {"status", "phase"}} if narration_safe else world.scene_records.get(scene_id, {})),
            }
        route = "\n===== ACTIVE SCENE GROUPS =====\n" + json.dumps(groups, ensure_ascii=False, indent=2, sort_keys=True)
        route += "\n===== PENDING DESTINATION GUIDES =====\n" + json.dumps(destination_by_gate, ensure_ascii=False, indent=2, sort_keys=True)
        if narration_safe and include_scene_prose:
            route += "\nNarration-safe route: only player-readable scene prose is present. Add no guide detail absent from the committed narration packet.\n" + "".join(blocks)
        elif narration_safe:
            route += "\nResume-safe route: scene prose is intentionally absent; use only committed summaries and events.\n"
        else:
            route += "\nA destination guide supplies facts for Keeper adjudication; it never proves arrival or entry. Keep scene knowledge separated.\n" + "".join(blocks)
        return route, labels

    @staticmethod
    def _narration_state(state: ContextState) -> dict[str, Any]:
        """Expose only player-safe current state during final prose generation."""
        world = state.world
        return {
            "schema_version": state.schema_version,
            "state_version": state.state_version,
            "lifecycle_state": state.lifecycle_state,
            "world": {
                "module_id": world.module_id,
                "characters": deepcopy(world.characters),
                "character_whereabouts": deepcopy(world.character_whereabouts),
                "scene_records": {scene_id: {key: deepcopy(value) for key, value in record.items() if key in {"status", "phase"}} for scene_id, record in world.scene_records.items()},
                "world_facts": {ident: deepcopy(record) for ident, record in world.world_facts.items() if (record.get("disclosure") or {}).get("scope") != "keeper_only"},
                "character_beliefs": deepcopy(world.character_beliefs),
                "item_placements": deepcopy(world.item_placements),
                "character_mechanics": deepcopy(world.character_mechanics),
                "action_eligibility": deepcopy(world.action_eligibility),
                "global_clock": deepcopy(world.global_clock),
            },
            "event_cursor": state.event_cursor,
        }

    def _player_known_view(
        self,
        state: ContextState,
        events: list[dict[str, Any]],
        *,
        include_scene_prose: bool = True,
    ) -> dict[str, Any]:
        """Build an explicit safe surface for table clarifications.

        The full Keeper route remains available for adjudication, but answers to
        no-action questions must be grounded only in this view.
        """
        if not state.is_active or not state.world:
            return {}
        world = state.world
        readable_scenes: dict[str, str] = {}
        if include_scene_prose:
            for scene_id in sorted(world.referenced_scene_ids(), key=str.casefold):
                source = self._read_player_scene(self.store.resolve_scene(world.module_id, scene_id))
                if source:
                    readable_scenes[scene_id] = source[1].strip()
        disclosed = {
            ident: deepcopy(row)
            for ident, row in world.world_facts.items()
            if (row.get("disclosure") or {}).get("scope") != "keeper_only"
        }
        delivered = [
            {"sequence": row.get("sequence"), "event_id": row.get("event_id"), "delivery_text": row.get("delivery_text")}
            for row in events[-12:]
            if str(row.get("delivery_text", "")).strip()
        ]
        return {
            "characters": list(world.characters),
            "character_resources": {
                name: {
                    "equipment": [str(value) for value in self.store.characters.load(name).get("equipment", [])],
                    "weapons": weapon_labels(self.store.characters.load(name)),
                }
                for name in world.characters
            },
            "character_whereabouts": deepcopy(world.character_whereabouts),
            "world_facts": disclosed,
            "character_beliefs": deepcopy(world.character_beliefs),
            "recent_delivery": delivered,
            "player_readable_scenes": readable_scenes,
        }

    def _preparing(self, setup: SetupState) -> tuple[str, str, list[str]]:
        labels, blocks = self._base_sources()
        for name in setup.characters:
            source = self._read(self.store.character_core_path(name), required=False)
            if source: labels.append(source[0]); blocks.append(source[1])
        dictionary = json.dumps(compact_field_dictionary(), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        labels.append("generated:standard-skill-catalog")
        blocks.append("\n===== STANDARD SKILL SOURCE: generated:standard-skill-catalog =====\n" + canonical_skill_table() + "\n")
        canonical = "\nSpoiler-free setup context. Do not load story guides.\n===== V6 STATE AND INTENT IR FIELD DICTIONARY =====\n" + dictionary + "\n" + "".join(blocks)
        route = "\n===== SETUP =====\n" + json.dumps({**setup.to_dict(), "missing": setup.missing, "choices": self.store.setup_choices(setup)}, ensure_ascii=False, indent=2, sort_keys=True)
        if setup.character_creation_active:
            for bundle in ("character-creation",):
                source = self._read(rule_path(self.repository_root, bundle)); labels.append(source[0]); route += source[1]
        return canonical, route, labels

    def _idle(self) -> tuple[str, str, list[str]]:
        labels, blocks = self._base_sources()
        dictionary = json.dumps(compact_field_dictionary(), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        return "\nSpoiler-free idle context.\n===== V6 STATE AND INTENT IR FIELD DICTIONARY =====\n" + dictionary + "\n" + "".join(blocks), "\n===== LIFECYCLE_STATE =====\nidle\n", labels

    def _relevant_events(self, state: ContextState, limit: int = 12) -> list[dict[str, Any]]:
        if not state.is_active: return []
        refs: set[str] = set(state.world.characters)
        world = state.world
        refs.update(world.referenced_scene_ids())
        refs.update(world.world_facts)
        refs.update(world.entity_relationships)
        refs.update(world.open_story_threads)
        refs.update(world.item_placements)
        for records in (world.world_facts, world.entity_relationships, world.open_story_threads):
            refs.update(str(row.get("source_event_id", "")) for row in records.values())
        for beliefs in world.character_beliefs.values():
            refs.update(beliefs)
            refs.update(str(row.get("source_event_id", "")) for row in beliefs.values())
        refs.discard("")
        return self.store.relevant_events(refs, recent=limit)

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
        incoming = self._incoming(request_messages, incoming_message); state = self.store.load_state(); missing: list[str] = []
        contract_messages = conversation_messages if conversation_messages is not None else request_messages
        preliminary_missing = state.setup.missing if state.lifecycle_state == "preparing" and state.setup else []
        idle_resources = None
        if state.lifecycle_state == "idle":
            idle_resources = {
                "modules": self.store.module_catalog(),
                "characters": self.store.character_catalog(),
            }
        contract = current_turn_contract(
            contract_messages,
            incoming,
            lifecycle=state.lifecycle_state,
            missing=preliminary_missing,
            idle_resources=idle_resources,
            character_creation_active=bool(state.setup and state.setup.character_creation_active),
        )
        if state.lifecycle_state == "preparing" and state.setup:
            contract["setup_choices"] = self.store.setup_choices(state.setup)
        if state.is_active and state.world.pending_action_gates and contract.get("mode") in {"compile_intent", "compile_after_rule_lookup"}:
            rows = []
            for gate_id, gate in state.world.pending_action_gates.items():
                next_call = self.store.pending_next_call(gate_id)
                waiting = sorted(set(gate.get("required_characters", [])).difference(gate.get("step_refs_by_character", {})))
                rows.append({
                    "gate_id": gate_id,
                    "status": gate.get("status"),
                    "clock_scope": gate.get("clock_scope"),
                    "waiting_for": waiting,
                    "next_call": next_call,
                })
            if len(rows) == 1:
                row = rows[0]
                operation = str((row["next_call"] or {}).get("operation") or ((row["next_call"] or {}).get("arguments") or {}).get("operation", ""))
                if operation == "continue":
                    contract = {
                        "mode": "continue_intent_gate",
                        "allowed_tools": ["coc_context_turn"],
                        "required_operation": "continue_or_independent_compile",
                        "gate_id": row["gate_id"],
                        "waiting_for": row["waiting_for"],
                        "next_call": row["next_call"],
                        "instruction": "PREFLIGHT_FIRST exactly as in the runtime contract: reject absent/inaccessible concrete resources and severe unexplained character discontinuity with zero tool calls. If preflight passes and the player declared a waiting_for character, compile only that program into next_call; concrete item/tool/weapon use requires exact required_resources. If the player explicitly acts with a different character in a non-overlapping scene, use one independent compile; the engine validates separation. Never predict or replace gate membership.",
                    }
                elif operation == "decide":
                    contract = {
                        "mode": "decide_frozen_check",
                        "allowed_tools": ["coc_context_turn"],
                        "required_operation": "decide",
                        "gate_id": row["gate_id"],
                        "next_call": row["next_call"],
                        "instruction": "Map only the player's explicit choice into the signed decision call. Do not recompile the program or reconsider the check.",
                    }
                else:
                    contract = {
                        "mode": "resolve_intent_batch",
                        "allowed_tools": ["coc_context_resolve"],
                        "gate_id": row["gate_id"],
                        "next_call": row["next_call"],
                        "instruction": "WRITE_FORM_NOW: fill the signed placeholders once and resolve. No schema recap, candidates, reroll, outcome rehearsal, hidden causal explanation, or file inspection.",
                    }
            else:
                contract["pending_action_gates"] = rows
                contract["allowed_tools"] = ["coc_context_turn", "coc_context_resolve"]
                contract["instruction"] = "Use the matching engine-issued next_call. A new compile is legal only for an explicitly named character and scene that do not overlap any local gate; the engine decides. Do not predict participants or scope."
        controls = [deepcopy(item) for item in request_messages if item.get("role") in {"system", "developer"}]
        if contract.get("mode") == "deliver_committed":
            volatile = "\n===== TURN CONTRACT =====\n" + json.dumps(contract, ensure_ascii=False, sort_keys=True)
            messages = controls + [{"role": "user", "content": self._message("volatile", volatile)}]
            return AssembledContext(messages, "", "", _token_estimate(messages), 0, tuple())
        narration_safe = contract.get("mode") in {"narrate_opening", "narrate_resume"}
        if state.lifecycle_state == "active":
            canonical, canonical_labels = self._canonical(state, narration_safe=narration_safe); route, route_labels = self._route(state, narration_safe=narration_safe, include_scene_prose=contract.get("mode") != "narrate_resume"); labels = canonical_labels + route_labels
            cursor = state.world.dialogue_cursor; volatile_state: Any = self._narration_state(state) if narration_safe else state.to_dict(); relevant_events = [] if narration_safe else self._relevant_events(state)
        elif state.lifecycle_state == "preparing":
            canonical, route, labels = self._preparing(state.setup); cursor = state.setup.dialogue_cursor; volatile_state = state.to_dict(); relevant_events = []; missing = state.setup.missing
        else:
            canonical, route, labels = self._idle(); cursor = {"floor_turn": 0, "committed_turn": 0}; volatile_state = state.to_dict(); relevant_events = []
        canonical_sig, route_sig = _signature(canonical), _signature(route)
        fixed = controls + [{"role": "user", "content": self._message("canonical", canonical, canonical_sig)}, {"role": "user", "content": self._message("route", route, route_sig)}]
        budget_limited = budget_tokens > 0; usable = max(0, budget_tokens - self.reserve_output_tokens) if budget_limited else 0; fixed_cost = _token_estimate(fixed)
        if budget_limited and fixed_cost > usable: raise ContextBudgetError(f"权威上下文需要约 {fixed_cost} tokens，预算仅 {usable}")
        remaining = max(0, usable - fixed_cost) if budget_limited else self.dialogue_summary_chars + self.dialogue_recent_chars
        window = build_dialogue_window(conversation_messages, incoming_text=incoming, dialogue_floor_turn=cursor["floor_turn"], last_committed_turn=cursor["committed_turn"], recent_messages=self.recent_messages, summary_chars=min(self.dialogue_summary_chars, remaining // 3), recent_chars=min(self.dialogue_recent_chars, remaining))
        volatile = "\n===== TURN CONTRACT =====\n" + json.dumps(contract, ensure_ascii=False, sort_keys=True)
        if state.lifecycle_state == "active":
            volatile += "\n===== PLAYER-KNOWN VIEW (ONLY SOURCE FOR NO-ACTION CLARIFICATIONS) =====\n" + json.dumps(
                self._player_known_view(
                    state,
                    relevant_events,
                    include_scene_prose=contract.get("mode") != "narrate_resume",
                ),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        volatile += "\n===== COMPLETE CURRENT STATE (READ ONLY) =====\n" + json.dumps(volatile_state, ensure_ascii=False, indent=2, sort_keys=True)
        volatile += "\n===== RELEVANT COMMITTED EVENTS =====\n" + json.dumps(relevant_events, ensure_ascii=False, indent=2, sort_keys=True)
        volatile += "\n===== COMPACTED OLDER DIALOGUE =====\n" + (window.summary or "(none)") + "\n===== RECENT DIALOGUE =====\n" + (window.recent or "(none)") + "\n===== CURRENT PLAYER INPUT =====\n" + incoming
        messages = fixed + [{"role": "user", "content": self._message("volatile", volatile)}]; estimated = _token_estimate(messages)
        if budget_limited and estimated > usable: raise ContextBudgetError("完整 schema v6 状态、权威资料和未提交对话超出预算；拒绝静默截断")
        return AssembledContext(messages, canonical_sig, route_sig, estimated, window.total_turns + (1 if incoming else 0), tuple(labels))
