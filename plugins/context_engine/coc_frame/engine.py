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
from .model import PHASES
from .routing import REQUESTABLE_RULES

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
        text = {"type": "string", "minLength": 1}
        character = {"type": "string", "minLength": 1, "description": "必须是当前 state.characters 中的精确角色名。"}
        spoken = {"type": "string", "description": "仅保存玩家实际说出的 PC 台词；没有则省略。"}
        action = {
            "description": "每项只能匹配 act、pass、travel 三种精确结构之一。不得把 to 放在 action 顶层。",
            "oneOf": [
                {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "character": character,
                        "kind": {"type": "string", "enum": ["act"]},
                        "intent": {**text, "description": "必填：忠实概括玩家本次要尝试的行动。"},
                        "spoken": spoken,
                    },
                    "required": ["character", "kind", "intent"],
                },
                {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "character": character,
                        "kind": {"type": "string", "enum": ["pass"]},
                        "intent": {"type": "string", "description": "可选；只能说明玩家明确放弃行动，不得替未回复角色填写。"},
                        "spoken": spoken,
                    },
                    "required": ["character", "kind"],
                },
                {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "character": character,
                        "kind": {"type": "string", "enum": ["travel"]},
                        "intent": {**text, "description": "必填：玩家声明的移动意图。"},
                        "spoken": spoken,
                        "travel": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "to": {**text, "description": "必填：目标 guide 文件名，如 02-旧灯塔.md；只登记目的地，不代表已经抵达或进入。"},
                                "required_progress": {"type": "integer", "minimum": 1, "description": "可选；只有计时赶路需要时才填写。"},
                            },
                            "required": ["to"],
                        },
                    },
                    "required": ["character", "kind", "intent", "travel"],
                },
            ],
        }
        check = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "id": {**text, "description": "本次检定的稳定唯一 ID；后续结算沿用工具返回的结果，不得用新 ID 重掷。"},
                "ability": {**text, "description": "能力/检定名称。提供 target 时必填，如侦查、理智。"},
                "dice": {"type": "string", "pattern": "^[0-9]*[dD][0-9]+([+-][0-9]+)?$", "description": "骰子表达式，如 1d100。"},
                "actors": {"type": "array", "minItems": 1, "uniqueItems": True, "items": character, "description": "实际接受此次检定的角色名；不是整个节点的 participants。"},
                "trigger": {"type": "string", "enum": ["declared", "automatic"], "description": "玩家行动触发用 declared；无需角色先声明的暗骰/SAN 等用 automatic。"},
                "target": {"type": "integer", "description": "角色卡当前能力值；有 target 才计算成功等级。"},
                "difficulty": {"type": "string", "enum": ["normal", "hard", "extreme"]},
                "bonus": {"type": "integer", "minimum": 0},
                "penalty": {"type": "integer", "minimum": 0},
                "hidden": {"type": "boolean"},
            },
            "required": ["id", "dice", "actors", "trigger"],
            "allOf": [{"if": {"required": ["target"]}, "then": {"required": ["ability"]}}],
        }
        scope = {
            "description": "global 不带 ids；characters/scenes 必须带非空 ids。",
            "oneOf": [
                {"type": "object", "additionalProperties": False, "properties": {"type": {"type": "string", "enum": ["global"]}}, "required": ["type"]},
                {"type": "object", "additionalProperties": False, "properties": {"type": {"type": "string", "enum": ["characters"]}, "ids": {"type": "array", "minItems": 1, "uniqueItems": True, "items": character}}, "required": ["type", "ids"]},
                {"type": "object", "additionalProperties": False, "properties": {"type": {"type": "string", "enum": ["scenes"]}, "ids": {"type": "array", "minItems": 1, "uniqueItems": True, "items": text}}, "required": ["type", "ids"]},
            ],
        }
        event = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "type": {**text, "description": "模型定义的事件标识。普通独立行动不要制造 event。"},
                "scope": scope,
                "response_required": {"type": "boolean", "description": "默认 true；事件生效前是否等待范围内角色回应。"},
            },
            "required": ["type", "scope"],
        }
        ruling = {
            "type": "object",
            "additionalProperties": False,
            "description": "只记录非掷骰裁定；检定成功/失败只写 outcomes，不重复写 ruling。",
            "properties": {
                "character": character,
                "basis": {**text, "description": "模型依据的场景事实、状态、持有物或资源。"},
                "ability": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"name": text, "value": {"type": "integer"}},
                    "required": ["name"],
                },
                "result": {**text, "description": "模型裁定的非骰结果。"},
            },
            "required": ["character", "basis", "result"],
        }
        string_array = {"type": "array", "uniqueItems": True, "items": {"type": "string"}}
        delta = {"type": "object", "additionalProperties": False, "properties": {"add": string_array, "remove": string_array}}
        scene_update = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "phase": {"type": "string", "enum": sorted(PHASES)},
                "summary": {"type": "string"},
                "npcs": string_array,
                "rules": {"type": "array", "uniqueItems": True, "items": {"type": "string", "enum": list(REQUESTABLE_RULES)}},
            },
        }
        eligibility = {
            "type": "object",
            "additionalProperties": False,
            "properties": {"can_act": {"type": "boolean"}, "reason": {"type": "string"}, "until_tick": {"type": "integer"}},
            "required": ["can_act"],
        }
        countdowns = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "remove": string_array,
                "set": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"remaining": {"type": "integer", "minimum": 1}, "scope": scope},
                        "required": ["remaining", "scope"],
                    },
                },
            },
        }
        resolution = {
            "type": "object",
            "additionalProperties": False,
            "description": "模型裁定后原子提交。outcomes 必须为本 beat 每个已登记 action 提供结果；失败检定也写 outcome。",
            "properties": {
                "outcomes": {"type": "object", "additionalProperties": {"type": "string", "minLength": 1}, "description": "角色名到玩家可见行动结果；存在已登记 action 时必须覆盖全部 action。纯自动检定/事件可为空对象。"},
                "rulings": {"type": "array", "items": ruling},
                "facts": {"type": "object", "additionalProperties": False, "properties": {"known_clues": delta, "unrevealed": delta, "pending": delta}},
                "moves": {"type": "object", "additionalProperties": {"type": "string", "minLength": 1}, "description": "仅在模型裁定地点确实改变时填写角色名到目标 guide 文件名。"},
                "character_states": {"type": "object", "additionalProperties": {"type": "object"}, "description": "按角色深合并的局部状态补丁；position 可写门外、室内或途中。"},
                "travel_progress": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0}, "description": "仅非全局计时时由模型选择的叙事赶路进度；不得代替 moves。"},
                "scenes": {"type": "object", "additionalProperties": scene_update},
                "eligibility": {"type": "object", "additionalProperties": eligibility},
                "countdowns": countdowns,
            },
            "required": ["outcomes"],
        }
        return [
            {
                "name": "coc_context_catalog",
                "description": "只在玩家尚未给出选择或询问可用项时调用一次。返回无剧透模组、角色、存档；返回后直接展示，不得在同一用户回合重复调用。",
                "parameters": {"type": "object", "additionalProperties": False, "properties": {"kinds": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string", "enum": ["modules", "characters", "saves"]}, "description": "省略时一次返回三类。"}}},
            },
            {
                "name": "coc_context_setup",
                "description": "仅用于新游戏的增量准备。已知模组/角色直接提交；start=true 只表示玩家明确要求开局。成功返回 next_step=narrate_opening 后直接叙述，不再 setup/play。不得用于恢复存档。",
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "minProperties": 1,
                    "properties": {
                        "module": {**text, "description": "catalog 返回的模组 id。"},
                        "characters": {"type": "array", "minItems": 1, "uniqueItems": True, "items": character},
                        "character_creation": {"type": "boolean"},
                        "character_draft": {"type": "object"},
                        "start": {"type": "boolean"},
                    },
                },
            },
            {
                "name": "coc_context_play",
                "description": "活动游戏唯一入口。严格调用链：确定性行动=actions+resolution 一次；需要检定=actions+checks，收到 needs_resolution 后仅用 target_beat_id+resolution；未加载目的地/规则同样两次；waiting_for 时仅用 target_beat_id+缺少角色的 actions。resolved 后只叙述，不再调用。不得提交 beat/participants。",
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "minProperties": 1,
                    "properties": {
                        "target_beat_id": {**text, "description": "只填写工具刚返回的 beat_id，用于补动作或提交结算。"},
                        "actions": {"type": "array", "minItems": 1, "uniqueItems": True, "items": action},
                        "checks": {"type": "array", "minItems": 1, "items": check},
                        "events": {"type": "array", "minItems": 1, "items": event},
                        "rules_needed": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string", "enum": list(REQUESTABLE_RULES)}, "description": "模型明确需要但当前 route 未加载的规则包；不从玩家文字推断。"},
                        "resolution": resolution,
                    },
                },
            },
            {
                "name": "coc_context_session",
                "description": "只处理存档生命周期，不推进剧情。save 保存当前状态；resume 恢复指定 v3 save；discard 必须玩家明确确认。恢复后直接按 next_step=narrate_resume 叙述。",
                "parameters": {
                    "type": "object",
                    "oneOf": [
                        {"type": "object", "additionalProperties": False, "properties": {"operation": {"type": "string", "enum": ["save"]}, "label": {"type": "string"}, "close": {"type": "boolean"}}, "required": ["operation"]},
                        {"type": "object", "additionalProperties": False, "properties": {"operation": {"type": "string", "enum": ["resume"]}, "save_id": {**text, "description": "catalog 返回的存档 id。"}}, "required": ["operation", "save_id"]},
                        {"type": "object", "additionalProperties": False, "properties": {"operation": {"type": "string", "enum": ["discard"]}, "confirm": {"type": "boolean", "enum": [True]}}, "required": ["operation", "confirm"]},
                    ],
                },
            },
        ]

    def _turn(self, kwargs: dict[str, Any]) -> int:
        messages = kwargs.get("messages") or kwargs.get("conversation_messages")
        if isinstance(messages, list): return dialogue_turn_count(messages)
        return self._last_observed_turn

    @staticmethod
    def _structural_hint(name: str, arguments: dict[str, Any]) -> str:
        if name != "coc_context_play":
            return ""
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
            self._validate_tool_arguments(name, args)
            store, turn = self._assembler().store, self._turn(kwargs)
            if name == "coc_context_catalog": result = store.catalog(args.get("kinds", []))
            elif name == "coc_context_setup": result = store.setup(module=args.get("module"), characters=args.get("characters"), character_creation=args.get("character_creation"), character_draft=args.get("character_draft"), start=bool(args.get("start", False)), dialogue_turn=turn, dialogue_session_id=self._session_id)
            elif name == "coc_context_play":
                if "beat" in args or "participants" in args: raise ValueError("v3 由引擎推导同步节点与参与者；不得提交 beat 或 participants")
                result = store.play(target_beat_id=args.get("target_beat_id"), actions=args.get("actions"), checks=args.get("checks"), events=args.get("events"), rules_needed=args.get("rules_needed"), resolution=args.get("resolution"), dialogue_turn=turn)
            elif name == "coc_context_session": result = store.session(operation=args.get("operation", ""), label=args.get("label", ""), close=bool(args.get("close", False)), save_id=args.get("save_id", ""), confirm=bool(args.get("confirm", False)), dialogue_turn=turn, dialogue_session_id=self._session_id)
            else: raise ValueError(f"未知 context engine tool: {name}")
            return json.dumps({"ok": True, "result": result}, ensure_ascii=False, sort_keys=True)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, sort_keys=True)
