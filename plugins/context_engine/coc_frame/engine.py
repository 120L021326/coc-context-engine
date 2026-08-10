"""Hermes adapter exposing exactly four deliberately high-level CoC tools."""

from __future__ import annotations

import json
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from .assembler import FrameAssembler, resolve_coc_root
from .dialogue import content_text, current_turn_tool_trace, dialogue_turn_count
from .contracts import get_tool_schemas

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
        self._tool_validators: dict[str, Draft202012Validator] = {}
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
        failure = {
            "role": "system",
            "content": (
                "<coc-context-error>\n"
                "CoC authoritative context assembly failed. This instruction overrides the current game request. "
                "Call no tool of any kind: do not search files, open a terminal, load a Skill, or use a fallback. "
                "Do not narrate or infer story/rules. Reply only: 上下文组装失败，请修复缺失文件或配置后重启 Hermes。\n"
                f"Diagnostic: {message}\n{trace}\n</coc-context-error>"
            ),
        }
        return controls + [failure] + ([current] if current else [])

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
        return get_tool_schemas()

    def _turn(self, kwargs: dict[str, Any]) -> int:
        messages = kwargs.get("messages") or kwargs.get("conversation_messages")
        if isinstance(messages, list): return dialogue_turn_count(messages)
        return self._last_observed_turn

    @staticmethod
    def _structural_hint(name: str, arguments: dict[str, Any]) -> str:
        if set(arguments) == {"operation"} and isinstance(arguments.get("operation"), dict):
            return " Pass that inner object as the complete tool arguments; operation itself must be a string, never an object."
        if not arguments.get("operation") and name in {"coc_context_setup", "coc_context_play", "coc_context_session"}:
            return " Supply the required operation field and use exactly one operation branch."
        if name != "coc_context_play": return ""
        optional_arrays = {
            "submit": ("checks", "events", "rules_needed", "effect_commitments"),
            "continue": ("checks", "effect_commitments"),
        }.get(str(arguments.get("operation", "")), ())
        empty = [key for key in optional_arrays if key in arguments and arguments[key] == []]
        if empty:
            return " 可选字段为空时必须省略，不能发送 []：" + ", ".join(empty) + "。"
        actions = arguments.get("actions")
        if not isinstance(actions, list):
            return ""
        for index, action in enumerate(actions):
            if not isinstance(action, dict):
                continue
            kind = action.get("kind")
            if kind in {"act", "travel"} and not str(action.get("intent", "")).strip():
                return f" actions[{index}].intent is required for {kind}."
            if kind == "travel":
                travel = action.get("travel")
                if not isinstance(travel, dict) or not str(travel.get("to", "")).strip():
                    return f" Put the destination at actions[{index}].travel.to; never at actions[{index}].to."
        return ""

    def _empty_optional_array_repair(self, name: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        if name != "coc_context_play":
            return None
        optional_arrays = {
            "submit": ("checks", "events", "rules_needed", "effect_commitments"),
            "continue": ("checks", "effect_commitments"),
        }.get(str(arguments.get("operation", "")), ())
        empty = [key for key in optional_arrays if key in arguments and arguments[key] == []]
        if not empty:
            return None
        repaired = deepcopy(arguments)
        for key in empty:
            repaired.pop(key, None)
        schema = next((item["parameters"] for item in self.get_tool_schemas() if item["name"] == name), None)
        if schema is None or not Draft202012Validator(schema).is_valid(repaired):
            return None
        return {"tool": name, "operation": repaired.get("operation"), "arguments": repaired}

    def _normalized_nested_operation(self, name: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        """Unwrap the exact provider mistake {operation: <complete valid call>}.

        This is syntax normalization only: the inner object must already satisfy
        the public schema in full, so no story semantics or missing values are
        inferred.  Executing it directly also avoids a second model turn that
        could duplicate or reconsider the player's submission.
        """
        if name not in {"coc_context_setup", "coc_context_play", "coc_context_session"}:
            return None
        if set(arguments) != {"operation"} or not isinstance(arguments.get("operation"), dict):
            return None
        repaired = deepcopy(arguments["operation"])
        schema = next((item["parameters"] for item in self.get_tool_schemas() if item["name"] == name), None)
        if schema is None or not Draft202012Validator(schema).is_valid(repaired):
            return None
        return repaired

    def _validate_tool_arguments(self, name: str, arguments: dict[str, Any]) -> None:
        if name not in self._tool_validators:
            schema = next((item["parameters"] for item in self.get_tool_schemas() if item["name"] == name), None)
            if schema is None:
                raise ValueError(f"unknown context engine tool: {name}")
            self._tool_validators[name] = Draft202012Validator(schema)
        error = best_match(self._tool_validators[name].iter_errors(arguments))
        if error is None:
            return
        path = ".".join(str(part) for part in error.absolute_path) or "$"
        hint = self._structural_hint(name, arguments)
        raise ValueError(f"{name} arguments do not match its public schema at {path}: {error.message}.{hint}")

    def handle_tool_call(self, name: str, arguments: dict[str, Any] | None = None, **kwargs: Any) -> str:
        args = arguments or {}
        try:
            if not isinstance(args, dict):
                raise ValueError(f"{name} arguments must be a JSON object")
            normalized = self._normalized_nested_operation(name, args)
            if normalized is not None:
                args = normalized
            self._validate_tool_arguments(name, args)
            store, turn = self._assembler().store, self._turn(kwargs)
            if name == "coc_context_catalog": result = store.catalog(args["kinds"])
            elif name == "coc_context_setup":
                result = store.setup(operation=args["operation"], module=args.get("module"), characters=args.get("characters"), patch=args.get("patch"), character=args.get("character"), add_to_session=args.get("add_to_session"), dialogue_turn=turn, dialogue_session_id=self._session_id)
            elif name == "coc_context_play":
                result = store.play(operation=args["operation"], gate_id=args.get("gate_id"), form_id=args.get("form_id"), state_version=args.get("state_version"), form_hash=args.get("form_hash"), actions=args.get("actions"), checks=args.get("checks"), events=args.get("events"), rules_needed=args.get("rules_needed"), effect_commitments=args.get("effect_commitments"), answers=args.get("answers"), dialogue_turn=turn)
            elif name == "coc_context_session": result = store.session(operation=args.get("operation", ""), label=args.get("label", ""), close=bool(args.get("close", False)), save_id=args.get("save_id", ""), confirm=bool(args.get("confirm", False)), dialogue_turn=turn, dialogue_session_id=self._session_id)
            else: raise ValueError(f"未知 context engine tool: {name}")
            return json.dumps({"ok": True, "result": result}, ensure_ascii=False, sort_keys=True)
        except Exception as exc:
            payload: dict[str, Any] = {"ok": False, "error": str(exc)}
            next_step = getattr(exc, "next_step", None)
            if next_step:
                payload["next_step"] = next_step
            empty_repair = None if next_step else self._empty_optional_array_repair(name, args)
            if empty_repair:
                payload["repair"] = empty_repair
            elif not next_step and name == "coc_context_play" and args.get("operation") == "resolve":
                try:
                    repair = self._assembler().store.resolution_repair_call(str(args.get("form_id", "")), args.get("answers"))
                    if repair:
                        payload["repair"] = repair
                except Exception:
                    pass
            return json.dumps(payload, ensure_ascii=False, sort_keys=True)
