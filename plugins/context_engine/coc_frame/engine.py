"""Hermes adapter exposing six phase-specific CoC compiler tools."""

from __future__ import annotations

import json
import logging
import threading
import traceback
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from .assembler import FrameAssembler, resolve_coc_root
from .dialogue import content_text, current_turn_contract, current_turn_tool_results, dialogue_turn_count
from .contracts import get_tool_schemas
from .errors import CocPublicError
from .trpg_kernel.intent_ir import IntentProgramError
from .rule_library import lookup_rule
from .state_store import PlayerTurnAlreadyStructuredError


logger = logging.getLogger(__name__)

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

    def _record_diagnostic(self, exc: BaseException, *, operation: str) -> str:
        diagnostic_id = uuid.uuid4().hex[:12]
        try:
            root = resolve_coc_root(self._explicit_root)
            path = root / "logs" / "context-engine-errors.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            record = {
                "diagnostic_id": diagnostic_id,
                "at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "operation": operation,
                "exception_type": type(exc).__name__,
                "message": str(exc),
                "traceback": traceback.format_exc(),
            }
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        except Exception:
            logger.exception("Could not persist CoC diagnostic %s", diagnostic_id)
        return diagnostic_id

    @staticmethod
    def _error(request: list[dict[str, Any]], diagnostic_id: str) -> list[dict[str, Any]]:
        controls = [item for item in request if item.get("role") in {"system", "developer"}]
        current = next((deepcopy(item) for item in reversed(request) if item.get("role") == "user" and not content_text(item.get("content")).startswith("<coc-context-frame")), None)
        failure = {
            "role": "system",
            "content": (
                "<coc-context-error>\n"
                "CoC authoritative context assembly failed. This instruction overrides the current game request. "
                "Call no tool of any kind: do not search files, open a terminal, load a Skill, or use a fallback. "
                "Do not narrate or infer story/rules. Reply only: "
                f"上下文组装失败（诊断 ID：{diagnostic_id}），请检查本地日志并修复配置后重启 Hermes。\n"
                "</coc-context-error>"
            ),
        }
        return controls + [failure] + ([current] if current else [])

    def select_context(self, request_messages: list[dict[str, Any]], *, conversation_messages: list[dict[str, Any]] | None = None, incoming_message: dict[str, Any] | None = None, budget_tokens: int = 0) -> list[dict[str, Any]]:
        try:
            assembler = self._assembler()
            if self._session_id: assembler.store.bind_dialogue_session(self._session_id)
            result = assembler.assemble(request_messages, conversation_messages=conversation_messages, incoming_message=incoming_message, budget_tokens=budget_tokens)
        except Exception as exc:
            return self._error(request_messages, self._record_diagnostic(exc, operation="assemble_context"))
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
    def _incoming_for_tools(messages: list[dict[str, Any]]) -> str:
        for message in reversed(messages):
            if message.get("role") != "user":
                continue
            value = content_text(message.get("content")).strip()
            if value and not value.startswith("<coc-context-frame"):
                return value
        return ""

    def _enforce_turn_contract(self, name: str, kwargs: dict[str, Any]) -> None:
        messages = kwargs.get("messages") or kwargs.get("conversation_messages")
        if not isinstance(messages, list) or not messages:
            return
        incoming = self._incoming_for_tools(messages)
        if not incoming:
            return
        state = self._assembler().store.load_state()
        if state.is_active and state.world.pending_action_gates:
            issued = [
                self._assembler().store.pending_next_call(gate_id)
                for gate_id in state.world.pending_action_gates
            ]
            allowed_pending = {str(row.get("tool")) for row in issued if isinstance(row, dict) and row.get("tool")}
            if all(gate.get("clock_scope") == "local" for gate in state.world.pending_action_gates.values()):
                # The store performs the authoritative character/scene overlap
                # check.  This only lets an independent local compile reach it.
                allowed_pending.add("coc_context_turn")
            if name not in allowed_pending:
                raise PlayerTurnAlreadyStructuredError(
                    "an intent gate already owns the turn; use only its engine-issued next_call"
                )
            return
        missing = state.setup.missing if state.lifecycle_state == "preparing" and state.setup else []
        contract = current_turn_contract(
            messages,
            incoming,
            lifecycle=state.lifecycle_state,
            missing=missing,
            character_creation_active=bool(state.setup and state.setup.character_creation_active),
        )
        results = current_turn_tool_results(messages, incoming)
        consecutive_failures = 0
        for _, result in reversed(results):
            if result.get("ok"):
                break
            consecutive_failures += 1
        if contract.get("mode") == "repair_tool_call" and consecutive_failures >= 2:
            raise PlayerTurnAlreadyStructuredError("the single setup/tool repair was already used; wait for new player input")
        if contract.get("tool_calls_allowed") is False:
            raise PlayerTurnAlreadyStructuredError("the current turn contract is terminal; present its result and wait for new player input")
        allowed = set(contract.get("allowed_tools") or [])
        if allowed and name not in allowed:
            raise PlayerTurnAlreadyStructuredError(f"{name} is not allowed in current turn mode={contract.get('mode')}; wait for new player input")

    @staticmethod
    def _empty_optional_fields(name: str, arguments: dict[str, Any]) -> list[str]:
        return []

    @staticmethod
    def _schema_error_path(schema: dict[str, Any], error: Any, arguments: dict[str, Any]) -> str:
        """Return the most specific player-safe structural path.

        jsonschema reports a root-level ``oneOf`` error for an invalid operation
        branch, even when the useful cause is a nested extra/missing property.
        Select only the branch named by ``operation``, then descend to its most
        specific leaf.  Values and story text are never returned.
        """

        candidates: list[Any] = []

        def visit(node: Any) -> None:
            candidates.append(node)
            for child in getattr(node, "context", ()):
                visit(child)

        visit(error)
        operation = arguments.get("operation")
        branch_index: int | None = None
        for index, branch in enumerate(schema.get("oneOf", [])):
            enum = ((branch.get("properties") or {}).get("operation") or {}).get("enum", [])
            if operation in enum:
                branch_index = index
                break
        if branch_index is not None:
            matched = [
                row
                for row in candidates
                if list(getattr(row, "absolute_schema_path", ()))[:2] == ["oneOf", branch_index]
            ]
            if matched:
                candidates = matched
        candidates.sort(
            key=lambda row: (
                len(list(getattr(row, "absolute_path", ()))),
                1 if getattr(row, "validator", "") in {"additionalProperties", "required"} else 0,
                len(list(getattr(row, "absolute_schema_path", ()))),
            ),
            reverse=True,
        )
        chosen = candidates[0]
        parts = [str(part) for part in getattr(chosen, "absolute_path", ())]
        instance = getattr(chosen, "instance", None)
        if getattr(chosen, "validator", "") == "additionalProperties" and isinstance(instance, dict):
            allowed = set((getattr(chosen, "schema", {}) or {}).get("properties", {}))
            extras = sorted(set(instance).difference(allowed))
            if extras:
                parts.append(extras[0])
        elif getattr(chosen, "validator", "") == "required" and isinstance(instance, dict):
            missing = [str(key) for key in (getattr(chosen, "validator_value", ()) or ()) if key not in instance]
            if missing:
                parts.append(sorted(missing)[0])
        return ".".join(parts) or "$"

    def _validate_tool_arguments(self, name: str, arguments: dict[str, Any]) -> None:
        if name in {"coc_context_setup", "coc_context_turn", "coc_context_session"}:
            operation = arguments.get("operation")
            if not isinstance(operation, str) or not operation.strip():
                raise CocPublicError(
                    "invalid_tool_arguments",
                    "工具调用缺少有效的必填 operation 字段。",
                    path="operation",
                )
        if name not in self._tool_validators:
            schema = next((item["parameters"] for item in self.get_tool_schemas() if item["name"] == name), None)
            if schema is None:
                raise CocPublicError("unknown_tool", "指定工具不属于 CoC Context Engine 的六个公开工具。", path="$", next_step="wait_for_player")
            self._tool_validators[name] = Draft202012Validator(schema)
        empty_fields = self._empty_optional_fields(name, arguments)
        if empty_fields:
            raise CocPublicError(
                "empty_optional_field",
                "可选字段没有内容时必须省略，不能提交空数组。",
                path=empty_fields[0],
            )
        error = best_match(self._tool_validators[name].iter_errors(arguments))
        if error is None:
            return
        path = self._schema_error_path(schema, error, arguments)
        raise CocPublicError("invalid_tool_arguments", "工具参数不符合公开 JSON Schema。", path=path)

    def handle_tool_call(self, name: str, arguments: dict[str, Any] | None = None, **kwargs: Any) -> str:
        args = arguments or {}
        try:
            if not isinstance(args, dict):
                raise CocPublicError("arguments_not_object", "工具参数必须是 JSON 对象。", path="$")
            self._validate_tool_arguments(name, args)
            self._enforce_turn_contract(name, kwargs)
            store, turn = self._assembler().store, self._turn(kwargs)
            if name == "coc_context_catalog": result = store.catalog(args["kinds"])
            elif name == "coc_context_setup":
                result = store.setup(operation=args["operation"], module=args.get("module"), characters=args.get("characters"), patch=args.get("patch"), character=args.get("character"), concept_assessment=args.get("concept_assessment"), add_to_session=args.get("add_to_session"), rule_options=args.get("rule_options"), opening=args.get("opening"), dialogue_turn=turn, dialogue_session_id=self._session_id)
            elif name == "coc_context_turn":
                result = store.turn(
                    operation=args["operation"],
                    programs=args.get("programs"),
                    gate_id=args.get("gate_id"),
                    continuation_token=args.get("continuation_token"),
                    decisions=args.get("decisions"),
                    program_id=args.get("program_id"),
                    command=args.get("command"),
                    replacement=args.get("replacement"),
                    development_id=args.get("development_id", ""),
                    characters=args.get("characters"),
                    recover_luck=bool(args.get("recover_luck", False)),
                    dialogue_turn=turn,
                )
            elif name == "coc_context_resolve":
                result = store.resolve(
                    form_id=args["form_id"],
                    state_version=args["state_version"],
                    form_hash=args["form_hash"],
                    answers=args["answers"],
                    dialogue_turn=turn,
                )
            elif name == "coc_context_rules":
                lifecycle = store.load_state().lifecycle_state
                if lifecycle not in {"preparing", "active"}:
                    raise ValueError("rule lookup requires lifecycle_state=preparing or active")
                result = lookup_rule(store.coc_root, args["source_id"], args["query"])
                result.update(lifecycle_state=lifecycle, next_step="complete_setup" if lifecycle == "preparing" else "compile_turn")
            elif name == "coc_context_session": result = store.session(operation=args.get("operation", ""), label=args.get("label", ""), close=bool(args.get("close", False)), save_id=args.get("save_id", ""), confirm=bool(args.get("confirm", False)), dialogue_turn=turn, dialogue_session_id=self._session_id)
            else: raise ValueError(f"未知 context engine tool: {name}")
            return json.dumps({"ok": True, "result": result}, ensure_ascii=False, sort_keys=True)
        except Exception as exc:
            diagnostic_id = self._record_diagnostic(exc, operation=f"tool:{name}:{args.get('operation', '')}")
            if isinstance(exc, CocPublicError):
                error_code, message = exc.error_code, exc.public_message
                error_path = exc.error_path or "$"
                next_step = exc.next_step
            elif isinstance(exc, PlayerTurnAlreadyStructuredError):
                error_code, message, error_path, next_step = (
                    "player_turn_closed",
                    "当前玩家消息已经完成允许的结构化操作；请等待新的玩家输入。",
                    "$",
                    "wait_for_player",
                )
            elif isinstance(exc, IntentProgramError):
                error_code, message, error_path, next_step = (
                    "invalid_intent_program",
                    "Intent Program 的 transition 结果码与 mechanic 不一致；确定性步骤用 completed/blocked，检定用 success/failure/fumble，旅行用 arrived/blocked/traveling；未修改世界状态。",
                    exc.error_path,
                    None,
                )
            elif isinstance(exc, ValueError):
                error_code, message, error_path, next_step = (
                    "invalid_operation_semantics",
                    "提交内容与当前 CoC 状态或专属表单不一致；未修改世界状态。",
                    "$",
                    None,
                )
            else:
                error_code, message, error_path, next_step = (
                    "tool_operation_failed",
                    "CoC 工具未能安全完成；未修改世界状态。",
                    "$",
                    "wait_for_player",
                )
            payload: dict[str, Any] = {
                "ok": False,
                "error_code": error_code,
                "error": message,
                "error_path": error_path,
                "diagnostic_id": diagnostic_id,
                "next_step": next_step or "repair_once",
            }
            if not next_step:
                repair_action = (
                    "补充或修正必填 operation 字段；其他已提交字段保持不变。"
                    if error_path == "operation"
                    else "只把 error_path 指向的 transition 键替换为该 mechanic 的合法结果码；不得改变 intent、mechanics 或其他步骤。"
                    if error_code == "invalid_intent_program"
                    else "只修正 error_path 指向的结构；其他剧情语义保持不变。"
                )
                payload["repair"] = {
                    "tool": name,
                    "operation": str(args.get("operation", "")) if isinstance(args.get("operation"), str) else "",
                    "error_path": error_path,
                    "allowed_structure_action": repair_action,
                }
            return json.dumps(payload, ensure_ascii=False, sort_keys=True)
