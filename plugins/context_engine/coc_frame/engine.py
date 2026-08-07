"""Hermes adapter exposing exactly four deliberately high-level CoC tools."""

from __future__ import annotations

import json
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

from .assembler import FrameAssembler, resolve_coc_root
from .dialogue import content_text, current_turn_tool_trace, dialogue_turn_count

try:
    from agent.context_engine import ContextEngine
except ImportError:  # standalone tests
    class ContextEngine:  # type: ignore[no-redef]
        def get_status(self) -> dict[str, Any]: return {}
        def on_session_reset(self) -> None: pass


class CocFrameEngine(ContextEngine):
    """Every provider call receives canonical → route → volatile, never raw history."""
    threshold_percent = 0.95
    protect_first_n = protect_last_n = 0
    emit_automatic_compaction_status = False

    def __init__(self, coc_root: str | Path | None = None):
        self._explicit_root = Path(coc_root).resolve() if coc_root else None
        self._assemblers: dict[Path, FrameAssembler] = {}; self._lock = threading.RLock(); self._session_id = ""
        self._last_canonical_signature = self._last_route_signature = ""; self._last_sources: tuple[str, ...] = (); self._last_observed_turn = 0
        self.last_prompt_tokens = self.last_completion_tokens = self.last_total_tokens = 0
        self.threshold_tokens = self.context_length = self.compression_count = 0

    @property
    def name(self) -> str: return "coc_frame"
    def is_available(self) -> bool: return True
    def update_from_response(self, usage: dict[str, Any]) -> None:
        """Required ContextEngine lifecycle hook; selection itself is stateless per request."""
        self.last_prompt_tokens = int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0)
        self.last_completion_tokens = int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0)
        self.last_total_tokens = int(usage.get("total_tokens", self.last_prompt_tokens + self.last_completion_tokens) or 0)
    def _assembler(self) -> FrameAssembler:
        root = resolve_coc_root(self._explicit_root)
        with self._lock:
            return self._assemblers.setdefault(root, FrameAssembler(root))

    @staticmethod
    def _error(request: list[dict[str, Any]], message: str) -> list[dict[str, Any]]:
        controls = [item for item in request if item.get("role") in {"system", "developer"}]
        current = next((deepcopy(item) for item in reversed(request) if item.get("role") == "user" and not content_text(item.get("content")).startswith("<coc-context-frame")), None)
        incoming = content_text(current.get("content")).strip() if current else ""
        trace = current_turn_tool_trace(request, incoming)
        return controls + ([current] if current else []) + [{"role": "user", "content": f"<coc-context-error>\nCoC authoritative context assembly failed. Stop narration; do not invent story or rules. {message}\n{trace}\n</coc-context-error>"}]

    def select_context(self, request_messages: list[dict[str, Any]], *, conversation_messages: list[dict[str, Any]] | None = None, incoming_message: dict[str, Any] | None = None, budget_tokens: int = 0) -> list[dict[str, Any]]:
        try:
            assembler = self._assembler()
            if self._session_id: assembler.store.bind_dialogue_session(self._session_id)
            result = assembler.assemble(request_messages, conversation_messages=conversation_messages, incoming_message=incoming_message, budget_tokens=budget_tokens)
        except Exception as exc:
            return self._error(request_messages, str(exc))
        with self._lock:
            self._last_canonical_signature, self._last_route_signature = result.canonical_signature, result.route_signature
            self._last_sources, self._last_observed_turn = result.sources, result.observed_turn
        return result.messages

    def should_compress(self, prompt_tokens: int | None = None) -> bool: return False
    def should_compress_preflight(self, messages: list[dict[str, Any]]) -> bool: return False
    def should_compress_info(self, prompt_tokens: int | None = None) -> tuple[bool, str | None]: return False, "coc_frame rebuilds bounded context each call"
    def compress(self, messages: list[dict[str, Any]], **_: Any) -> list[dict[str, Any]]: return messages
    def has_content_to_compress(self, messages: list[dict[str, Any]]) -> bool: return False
    def prune_tool_results_only(self, messages: list[dict[str, Any]], **_: Any) -> tuple[list[dict[str, Any]], int]: return messages, 0

    def on_session_start(self, session_id: str, **_: Any) -> None:
        self._session_id = session_id
        try: self._assembler().store.bind_dialogue_session(session_id)
        except Exception: pass

    def on_session_reset(self) -> None:
        try: super().on_session_reset()
        except AttributeError: pass
        self._session_id = ""; self._last_canonical_signature = self._last_route_signature = ""; self._last_sources = (); self._last_observed_turn = 0

    def get_status(self) -> dict[str, Any]:
        status = dict(super().get_status()) if hasattr(super(), "get_status") else {}
        status.update({"engine": self.name, "session_id": self._session_id, "canonical_signature": self._last_canonical_signature, "route_signature": self._last_route_signature, "observed_turn": self._last_observed_turn, "sources": list(self._last_sources)})
        return status

    def get_tool_schemas(self) -> list[dict[str, Any]]:
        return [
            {"name": "coc_context_catalog", "description": "List non-spoiler module metadata, saved character names, and/or v3 save metadata. Use only in idle/setup.", "parameters": {"type": "object", "properties": {"kinds": {"type": "array", "items": {"type": "string", "enum": ["modules", "characters", "saves"]}}}}},
            {"name": "coc_context_setup", "description": "Incrementally select a module and characters or record a character-creation draft. Set start=true only when the players explicitly begin. One character is valid; never ask for a mode.", "parameters": {"type": "object", "properties": {"module": {"type": "string"}, "characters": {"type": "array", "items": {"type": "string"}}, "character_creation": {"type": "boolean"}, "character_draft": {"type": "object"}, "start": {"type": "boolean"}}}},
            {"name": "coc_context_play", "description": "The only active-game mutation. Submit semantic actions, checks, events, and resolution. The engine derives synchronization and waiting characters. Never submit beat kind or participants. For a deterministic ordinary action, decide its result from the loaded guide FIRST and make ONE call containing actions + resolution (including any player-visible facts). A travel target is checked only for an existing guide file: whether the character reaches it, is stopped at an entrance, or can enter is Keeper adjudication in resolution, never a fixed engine gate. Never make an action-only call and narrate new facts afterwards. For a check: first call actions+checks, then use the returned resolution_hint in exactly one target_beat_id follow-up. A first request may include independent ordinary acts beside a check; they do not expand waiting. Do not inspect files or call other tools.", "parameters": {"type": "object", "properties": {"target_beat_id": {"type": "string", "description": "Required only to resolve or continue the beat ID returned by play."}, "actions": {"type": "array", "items": {"type": "object", "properties": {"character": {"type": "string"}, "kind": {"type": "string", "enum": ["act", "pass", "travel"]}, "intent": {"type": "string"}, "spoken": {"type": "string"}, "travel": {"type": "object", "properties": {"to": {"type": "string"}, "required_progress": {"type": "integer", "minimum": 1}}}}, "required": ["character", "kind"]}}, "checks": {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "string"}, "dice": {"type": "string"}, "actors": {"type": "array", "items": {"type": "string"}}, "trigger": {"type": "string", "enum": ["declared", "automatic"]}, "target": {"type": "integer"}, "difficulty": {"type": "string", "enum": ["normal", "hard", "extreme"]}, "bonus": {"type": "integer"}, "penalty": {"type": "integer"}, "hidden": {"type": "boolean"}}, "required": ["id", "dice", "actors"]}}, "events": {"type": "array", "items": {"type": "object", "properties": {"type": {"type": "string"}, "scope": {"type": "object", "properties": {"type": {"type": "string", "enum": ["characters", "scenes", "global"]}, "ids": {"type": "array", "items": {"type": "string"}}}, "required": ["type"]}, "response_required": {"type": "boolean"}}, "required": ["type", "scope"]}}, "resolution": {"type": "object", "description": "Required with deterministic actions. Minimum: {outcomes:{character:'result'}}. Also add all newly player-visible clues under facts.known_clues.add."}}}},
            {"name": "coc_context_session", "description": "Save an active v3 snapshot (including pending beats and timeline), resume a v3 save, or discard active/setup state with confirmation.", "parameters": {"type": "object", "properties": {"operation": {"type": "string", "enum": ["save", "resume", "discard"]}, "label": {"type": "string"}, "close": {"type": "boolean"}, "save_id": {"type": "string"}, "confirm": {"type": "boolean"}}, "required": ["operation"]}},
        ]

    def _turn(self, kwargs: dict[str, Any]) -> int:
        messages = kwargs.get("messages") or kwargs.get("conversation_messages")
        if isinstance(messages, list): return dialogue_turn_count(messages)
        return self._last_observed_turn

    def handle_tool_call(self, name: str, arguments: dict[str, Any] | None = None, **kwargs: Any) -> str:
        args = arguments or {}
        try:
            store, turn = self._assembler().store, self._turn(kwargs)
            if name == "coc_context_catalog": result = store.catalog(args.get("kinds", []))
            elif name == "coc_context_setup": result = store.setup(module=args.get("module"), characters=args.get("characters"), character_creation=args.get("character_creation"), character_draft=args.get("character_draft"), start=bool(args.get("start", False)), dialogue_turn=turn, dialogue_session_id=self._session_id)
            elif name == "coc_context_play":
                if "beat" in args or "participants" in args: raise ValueError("v3 由引擎推导同步节点与参与者；不得提交 beat 或 participants")
                result = store.play(target_beat_id=args.get("target_beat_id"), actions=args.get("actions"), checks=args.get("checks"), events=args.get("events"), resolution=args.get("resolution"), dialogue_turn=turn)
            elif name == "coc_context_session": result = store.session(operation=args.get("operation", ""), label=args.get("label", ""), close=bool(args.get("close", False)), save_id=args.get("save_id", ""), confirm=bool(args.get("confirm", False)), dialogue_turn=turn, dialogue_session_id=self._session_id)
            else: raise ValueError(f"未知 context engine tool: {name}")
            return json.dumps({"ok": True, "result": result}, ensure_ascii=False, sort_keys=True)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, sort_keys=True)
