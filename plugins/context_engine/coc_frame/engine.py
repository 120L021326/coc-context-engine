"""Hermes ContextEngine adapter for deterministic CoC context frames."""

from __future__ import annotations

import json
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

from .assembler import FrameAssembler, resolve_coc_root
from .dialogue import (
    content_text,
    current_turn_tool_trace,
    dialogue_turn_count,
    latest_assistant_turn,
)
from .model import PHASES, PLAY_MODES
from .routing import RULE_FILES

try:  # Hermes is not a dependency of the standalone repository test suite.
    from agent.context_engine import ContextEngine
except ImportError:  # pragma: no cover - exercised indirectly outside Hermes.
    class ContextEngine:  # type: ignore[no-redef]
        last_prompt_tokens = 0
        last_completion_tokens = 0
        last_total_tokens = 0
        threshold_tokens = 0
        context_length = 0
        compression_count = 0

        def get_status(self) -> dict[str, Any]:
            return {
                "last_prompt_tokens": self.last_prompt_tokens,
                "threshold_tokens": self.threshold_tokens,
                "context_length": self.context_length,
                "compression_count": self.compression_count,
            }

        def on_session_reset(self) -> None:
            self.last_prompt_tokens = 0
            self.last_completion_tokens = 0
            self.last_total_tokens = 0
            self.compression_count = 0


class CocFrameEngine(ContextEngine):
    """Replace append-only history with three cache-stable CoC frames."""

    threshold_percent = 0.95
    protect_first_n = 0
    protect_last_n = 0
    emit_automatic_compaction_status = False

    def __init__(self, coc_root: str | Path | None = None):
        self._explicit_root = Path(coc_root).resolve() if coc_root else None
        self._assemblers: dict[Path, FrameAssembler] = {}
        self._lock = threading.RLock()
        self._session_id = ""
        self._last_canonical_signature = ""
        self._last_route_signature = ""
        self._last_sources: tuple[str, ...] = ()
        self._last_observed_turn = 0
        self.last_prompt_tokens = 0
        self.last_completion_tokens = 0
        self.last_total_tokens = 0
        self.threshold_tokens = 0
        self.context_length = 0
        self.compression_count = 0

    @property
    def name(self) -> str:
        return "coc_frame"

    def is_available(self) -> bool:
        # Root resolution is intentionally lazy: Hermes may discover plugins
        # before it has switched to the session workspace.
        return True

    def _root(self) -> Path:
        return resolve_coc_root(self._explicit_root)

    def _assembler(self) -> FrameAssembler:
        root = self._root()
        with self._lock:
            if root not in self._assemblers:
                self._assemblers[root] = FrameAssembler(root)
            return self._assemblers[root]

    @staticmethod
    def _safe_error_context(
        request_messages: list[dict[str, Any]], message: str
    ) -> list[dict[str, Any]]:
        controls = [
            item
            for item in request_messages
            if item.get("role") in {"system", "developer"}
        ]
        current_input = next(
            (
                deepcopy(item)
                for item in reversed(request_messages)
                if item.get("role") == "user"
                and not str(item.get("content", "")).startswith("<coc-context-frame")
            ),
            None,
        )
        incoming_text = (
            content_text(current_input.get("content")).strip()
            if current_input
            else ""
        )
        tool_trace = current_turn_tool_trace(request_messages, incoming_text)
        trace_block = (
            "\n\n本轮已经执行的工具调用与结果（可据此继续 bootstrap，"
            "不得重复调用已成功的工具）：\n"
            f"{tool_trace}"
            if tool_trace
            else ""
        )
        safe_messages = controls + ([current_input] if current_input else [])
        safe_messages.append(
            {
                "role": "user",
                "content": (
                    "<coc-context-error>\n"
                    "CoC 权威上下文组装失败。停止主持，不得凭记忆补写剧情或规则；"
                    "请按错误原因进入 bootstrap、修复来源或向用户报告：\n"
                    f"{message}{trace_block}\n"
                    "</coc-context-error>"
                ),
            }
        )
        return safe_messages

    def select_context(
        self,
        request_messages: list[dict[str, Any]],
        *,
        conversation_messages: list[dict[str, Any]] | None = None,
        incoming_message: dict[str, Any] | None = None,
        budget_tokens: int = 0,
    ) -> list[dict[str, Any]]:
        try:
            assembler = self._assembler()
            if self._session_id:
                assembler.store.bind_dialogue_session(self._session_id)
            incoming_text = content_text(
                (incoming_message or {}).get("content")
            ).strip()
            conversation = conversation_messages or []
            delivered_turn, delivered_text = latest_assistant_turn(conversation)
            delivery_index = next(
                (
                    index
                    for index in range(len(conversation) - 1, -1, -1)
                    if conversation[index].get("role") == "assistant"
                    and content_text(conversation[index].get("content")).strip()
                ),
                -1,
            )
            incoming_index = next(
                (
                    index
                    for index in range(len(conversation) - 1, -1, -1)
                    if conversation[index].get("role") == "user"
                    and content_text(conversation[index].get("content")).strip()
                    == incoming_text
                ),
                -1,
            )
            # During a tool loop an assistant tool-call row can contain prose.
            # Reconcile here only once a later user turn proves that prose was
            # part of a finished prior turn; normal completion uses the hook.
            delivery_precedes_current_input = (
                incoming_index < 0 or delivery_index < incoming_index
            )
            if delivered_text and delivery_precedes_current_input:
                assembler.store.finalize_action_cycle_delivery(
                    delivered_text, delivered_turn=delivered_turn
                )
            assembled = assembler.assemble(
                request_messages,
                conversation_messages=conversation_messages,
                incoming_message=incoming_message,
                budget_tokens=budget_tokens or self.context_length,
            )
        # Hermes treats an uncaught plugin exception as a reason to keep the
        # original request. That would leak the append-only transcript back
        # into the provider call, so this engine deliberately fails closed.
        except Exception as exc:
            incoming_text = content_text(
                (incoming_message or {}).get("content")
            ).strip()
            with self._lock:
                self._last_observed_turn = dialogue_turn_count(
                    conversation_messages, incoming_text=incoming_text
                ) + (1 if incoming_text else 0)
            return self._safe_error_context(request_messages, str(exc))
        with self._lock:
            self._last_canonical_signature = assembled.canonical_signature
            self._last_route_signature = assembled.route_signature
            self._last_sources = assembled.sources
            self._last_observed_turn = assembled.observed_turn
        return assembled.messages

    def update_from_response(self, usage: dict[str, Any]) -> None:
        self.last_prompt_tokens = int(
            usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0
        )
        self.last_completion_tokens = int(
            usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0
        )
        self.last_total_tokens = int(
            usage.get(
                "total_tokens", self.last_prompt_tokens + self.last_completion_tokens
            )
            or 0
        )

    def should_compress(self, prompt_tokens: int = None) -> bool:
        # select_context() already builds a bounded request on every provider call.
        return False

    def should_compress_preflight(self, messages: list[dict[str, Any]]) -> bool:
        return False

    def should_compress_info(self, prompt_tokens: int = None) -> tuple[bool, str | None]:
        return False, "coc_frame 每轮重建请求上下文，不压缩权威资料"

    def compress(
        self,
        messages: list[dict[str, Any]],
        current_tokens: int | None = None,
        focus_topic: str | None = None,
        force: bool = False,
        memory_context: str = "",
    ) -> list[dict[str, Any]]:
        # Persisted transcript is an audit log. Request-local dialogue compaction
        # happens in FrameAssembler; never rewrite the canonical session history.
        return messages

    def has_content_to_compress(self, messages: list[dict[str, Any]]) -> bool:
        return False

    def prune_tool_results_only(
        self,
        messages: list[dict[str, Any]],
        current_tokens: int | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        return messages, 0

    def on_session_start(self, session_id: str, **kwargs: Any) -> None:
        self._session_id = session_id
        try:
            self._assembler().store.bind_dialogue_session(session_id)
        except Exception:
            # Root and runtime files may not be available until Hermes switches
            # into the session workspace; select_context() retries lazily.
            pass

    def on_session_reset(self) -> None:
        try:
            super().on_session_reset()
        except AttributeError:  # fallback test shim
            pass
        with self._lock:
            self._session_id = ""
            self._last_canonical_signature = ""
            self._last_route_signature = ""
            self._last_sources = ()
            self._last_observed_turn = 0

    def on_turn_complete(
        self,
        messages: list[dict[str, Any]],
        usage: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Confirm staged multiplayer completion after its final text exists."""

        if kwargs.get("interrupted") or kwargs.get("failed"):
            return
        delivered_turn, delivered_text = latest_assistant_turn(messages)
        if delivered_text:
            self._assembler().store.finalize_action_cycle_delivery(
                delivered_text, delivered_turn=delivered_turn
            )

    def get_status(self) -> dict[str, Any]:
        try:
            status = dict(super().get_status())
        except AttributeError:
            status = {}
        status.update(
            {
                "engine": self.name,
                "session_id": self._session_id,
                "canonical_signature": self._last_canonical_signature,
                "route_signature": self._last_route_signature,
                "observed_turn": self._last_observed_turn,
                "sources": list(self._last_sources),
            }
        )
        return status

    def get_tool_schemas(self) -> list[dict[str, Any]]:
        action_item = {
            "type": "object",
            "properties": {
                "character": {"type": "string"},
                "action": {"type": "string"},
                "unable_reason": {"type": "string"},
            },
            "required": ["character"],
        }
        commit_properties = {
            "known_clues_add": {"type": "array", "items": {"type": "string"}},
            "known_clues_remove": {"type": "array", "items": {"type": "string"}},
            "unrevealed_add": {"type": "array", "items": {"type": "string"}},
            "unrevealed_remove": {"type": "array", "items": {"type": "string"}},
            "pending_add": {"type": "array", "items": {"type": "string"}},
            "pending_remove": {"type": "array", "items": {"type": "string"}},
            "scene_summary": {"type": "string"},
            "scene_summaries": {
                "type": "object",
                "description": (
                    "本次原子结算移动前或移动后场景的摘要；"
                    "最后一名调查员离开的场景会自动归档到 scene_history。"
                ),
            },
            "character_states": {"type": "object"},
        }
        return [
            {
                "name": "coc_context_list_modules",
                "description": "仅在开局 bootstrap 时列出可直接主持的非剧透模组目录，以及仍需导入或配置无效的模组；活动局中不得用它查找场景。",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "coc_context_list_characters",
                "description": "只列出永久角色库中的调查员名称和存储格式，不读取或返回完整角色卡。",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "coc_context_list_saves",
                "description": "列出可恢复的命名存档元数据，不返回场景正文、线索或秘密。",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "coc_context_prepare_session",
                "description": "增量记录单人/多人模式、模组、已有角色或建卡草稿；停留在准备大厅，不加载剧情。未确认 play_mode 时必须先询问玩家。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "play_mode": {
                            "type": "string",
                            "enum": sorted(PLAY_MODES),
                        },
                        "module": {"type": "string"},
                        "active_players": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "character_creation": {"type": "boolean"},
                        "character_draft": {"type": "object"},
                        "clear_character_draft": {"type": "boolean"},
                    },
                },
            },
            {
                "name": "coc_context_begin_session",
                "description": "玩家明确开始且准备大厅已有模组和角色后，按 manifest 入口原子开局。",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "coc_context_start_session",
                "description": "兼容的一步式开局；模组和角色均已确定时按 manifest 入口原子开始。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "play_mode": {
                            "type": "string",
                            "enum": sorted(PLAY_MODES),
                        },
                        "module": {"type": "string"},
                        "active_players": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": 1,
                        },
                    },
                    "required": ["play_mode", "module", "active_players"],
                },
            },
            {
                "name": "coc_context_status",
                "description": "仅在恢复、报错或状态确有歧义时查看生命周期和活动状态；正常行动流程直接依据每轮 ROUTING STATE，不要例行调用。",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "coc_context_save_session",
                "description": "把已提交的活动局保存为不可变命名快照；close=true 时保存后返回 idle。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string"},
                        "close": {"type": "boolean"},
                    },
                },
            },
            {
                "name": "coc_context_resume_session",
                "description": "从存档 ID 原子恢复活动局；已有活动局时拒绝覆盖。",
                "parameters": {
                    "type": "object",
                    "properties": {"save_id": {"type": "string"}},
                    "required": ["save_id"],
                },
            },
            {
                "name": "coc_context_close_session",
                "description": "不创建存档地清除活动局和准备大厅；为防误操作必须 confirm=true。",
                "parameters": {
                    "type": "object",
                    "properties": {"confirm": {"type": "boolean"}},
                    "required": ["confirm"],
                },
            },
            {
                "name": "coc_context_set_route",
                "description": "在探索/战斗/理智/追逐等阶段变化时更新下一次上下文路由。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "scene": {
                            "type": "string",
                            "description": "分头行动时指定要更新的当前场景。",
                        },
                        "phase": {"type": "string", "enum": sorted(PHASES)},
                        "active_players": {"type": "array", "items": {"type": "string"}},
                        "active_npcs": {"type": "array", "items": {"type": "string"}},
                        "rule_bundles": {
                            "type": "array",
                            "items": {"type": "string", "enum": list(RULE_FILES)},
                        },
                    },
                },
            },
            {
                "name": "coc_context_action_cycle",
                "description": "多人行动周期的低层兼容/纠错入口。正常流程优先使用 coc_context_submit_actions 和 coc_context_resolve_cycle，避免逐角色、begin、commit、complete 的多轮工具调用。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "operation": {
                            "type": "string",
                            "enum": [
                                "declare",
                                "mark_unable",
                                "withdraw",
                                "begin_resolution",
                                "complete",
                            ],
                        },
                        "character": {"type": "string"},
                        "action": {"type": "string"},
                        "reason": {"type": "string"},
                        "resolution_summary": {
                            "type": "string",
                            "maxLength": 6000,
                            "description": (
                                "仅 complete 使用：覆盖所有活动角色的完整玩家可见结算文本；"
                                "工具成功后必须停止调用工具，并在最终回复中原样输出。"
                            ),
                        },
                    },
                    "required": ["operation"],
                },
            },
            {
                "name": "coc_context_submit_actions",
                "description": "多人局的常规动作登记入口：把当前玩家消息中一名或多名角色的动作一次性原子登记；收齐全体后自动进入统一结算。missing_players 非空时停止工具并只追问缺失角色。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "actions": {
                            "type": "array",
                            "items": action_item,
                            "minItems": 1,
                            "description": "每项必须且只能包含 action 或 unable_reason 之一。",
                        },
                        "auto_begin_resolution": {"type": "boolean"},
                    },
                    "required": ["actions"],
                },
            },
            {
                "name": "coc_context_resolve_cycle",
                "description": "多人局首选的原子结算入口：一次完成可选的全员动作登记、分头移动、分场景路由、事实提交和玩家可见结算冻结，替代 move/set_route/commit/complete 串联。场景可用 guide 出口文件名或唯一别名。成功后立即停止一切工具，原样输出 required_delivery。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "resolution_summary": {
                            "type": "string",
                            "maxLength": 6000,
                            "description": "逐一覆盖所有活动角色、准备直接展示给玩家的完整结果。",
                        },
                        "actions": {
                            "type": "array",
                            "items": action_item,
                            "minItems": 1,
                            "description": "仅 collecting 快路径使用，且本批必须补齐全部角色；已 resolving 时省略。",
                        },
                        "movements": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "players": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                        "minItems": 1,
                                    },
                                    "next_scene": {
                                        "type": "string",
                                        "description": "当前场景 guide 中的出口文件名或唯一人类别名。",
                                    },
                                    "expected_scene": {"type": "string"},
                                    "scene_summaries": {"type": "object"},
                                    "phase": {
                                        "type": "string",
                                        "enum": sorted(PHASES),
                                    },
                                },
                                "required": ["players", "next_scene"],
                            },
                        },
                        "route_updates": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "scene": {"type": "string"},
                                    "phase": {
                                        "type": "string",
                                        "enum": sorted(PHASES),
                                    },
                                    "active_npcs": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                },
                            },
                        },
                        "commit": {
                            "type": "object",
                            "properties": commit_properties,
                        },
                    },
                    "required": ["resolution_summary"],
                },
            },
            {
                "name": "coc_context_move_players",
                "description": "低层兼容/纠错入口：统一结算期间移动调查员。正常结算优先把 movements 交给 coc_context_resolve_cycle。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "players": {"type": "array", "items": {"type": "string"}},
                        "next_scene": {
                            "type": "string",
                            "description": "guide 场景文件名或唯一人类别名。",
                        },
                        "expected_scene": {"type": "string"},
                        "scene_summaries": {"type": "object"},
                        "phase": {"type": "string", "enum": sorted(PHASES)},
                    },
                    "required": ["players", "next_scene"],
                },
            },
            {
                "name": "coc_context_commit",
                "description": "提交线索、未揭示项、待办和角色动态状态；多人正常结算优先把这些字段放进 coc_context_resolve_cycle.commit。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "known_clues_add": {"type": "array", "items": {"type": "string"}},
                        "known_clues_remove": {"type": "array", "items": {"type": "string"}},
                        "unrevealed_add": {"type": "array", "items": {"type": "string"}},
                        "unrevealed_remove": {"type": "array", "items": {"type": "string"}},
                        "pending_add": {"type": "array", "items": {"type": "string"}},
                        "pending_remove": {"type": "array", "items": {"type": "string"}},
                        "scene_summary": {"type": "string"},
                        "scene_summaries": {"type": "object"},
                        "character_states": {"type": "object"},
                        "last_committed_turn": {"type": "integer", "minimum": 0},
                    },
                },
            },
            {
                "name": "coc_context_transition_scene",
                "description": "整队同场时原子切换全队 scene；多人局必须先收齐动作并进入统一结算，分头移动改用 coc_context_move_players。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "next_scene": {"type": "string"},
                        "expected_scene": {"type": "string"},
                        "scene_summary": {"type": "string"},
                        "phase": {"type": "string", "enum": sorted(PHASES)},
                    },
                    "required": ["next_scene"],
                },
            },
        ]

    def _tool_observed_turn(self, kwargs: dict[str, Any]) -> int:
        tool_messages = kwargs.get("messages") or kwargs.get("conversation_messages")
        return (
            dialogue_turn_count(tool_messages)
            if tool_messages
            else self._last_observed_turn
        )

    def handle_tool_call(self, name: str, args: dict[str, Any], **kwargs: Any) -> str:
        try:
            store = self._assembler().store
            response_key = "state"
            if name == "coc_context_list_modules":
                result: Any = store.list_modules()
                response_key = "result"
            elif name == "coc_context_list_characters":
                result = store.list_characters()
                response_key = "result"
            elif name == "coc_context_list_saves":
                result = store.list_saves()
                response_key = "result"
            elif name == "coc_context_prepare_session":
                prepare_args = dict(args)
                prepare_args.setdefault(
                    "last_committed_turn", self._tool_observed_turn(kwargs)
                )
                prepare_args.setdefault("dialogue_session_id", self._session_id)
                result = store.prepare_session(**prepare_args)
                response_key = "result"
            elif name == "coc_context_begin_session":
                result = store.begin_session(
                    dialogue_floor_turn=self._tool_observed_turn(kwargs),
                    dialogue_session_id=self._session_id,
                ).context_view()
            elif name == "coc_context_start_session":
                start_args = dict(args)
                if not str(start_args.get("play_mode", "")).strip():
                    raise ValueError(
                        "必须先询问并确认单人还是多人跑团，再提供 play_mode。"
                    )
                start_args["dialogue_floor_turn"] = self._tool_observed_turn(kwargs)
                start_args["dialogue_session_id"] = self._session_id
                result = store.start_session(**start_args).context_view()
            elif name == "coc_context_status":
                result = store.lifecycle_status()
                response_key = "result"
            elif name == "coc_context_save_session":
                active = store.load_active()
                if active is None:
                    raise ValueError("当前没有可保存的活动跑团。")
                observed = self._tool_observed_turn(kwargs)
                if observed > active.last_committed_turn:
                    raise ValueError(
                        "当前对话仍有未提交轮次；先调用 coc_context_commit "
                        f"提交到 T{observed}，再创建存档。"
                    )
                result = store.save_session(**args)
                response_key = "result"
            elif name == "coc_context_resume_session":
                result = store.resume_session(
                    args.get("save_id", ""),
                    dialogue_floor_turn=self._tool_observed_turn(kwargs),
                    dialogue_session_id=self._session_id,
                ).context_view()
            elif name == "coc_context_close_session":
                result = store.close_session(**args)
                response_key = "result"
            elif name == "coc_context_set_route":
                result = store.set_route(**args).context_view()
            elif name == "coc_context_action_cycle":
                operation = str(args.get("operation", "")).strip().lower()
                cycle_args = dict(args)
                if operation == "complete":
                    active = store.require_active()
                    observed = self._tool_observed_turn(kwargs)
                    if observed > active.last_committed_turn:
                        raise ValueError(
                            "完成行动周期前必须先用 coc_context_commit 提交本轮事实到 "
                            f"T{observed}。"
                        )
                    cycle_args["completion_turn"] = observed
                result = store.update_action_cycle(**cycle_args)
                response_key = "result"
            elif name == "coc_context_submit_actions":
                result = store.submit_actions(**args)
                response_key = "result"
            elif name == "coc_context_resolve_cycle":
                resolve_args = dict(args)
                resolve_args["completion_turn"] = self._tool_observed_turn(kwargs)
                result = store.resolve_action_cycle(**resolve_args)
                response_key = "result"
            elif name == "coc_context_move_players":
                move_args = dict(args)
                move_args.setdefault(
                    "dialogue_floor_turn", self._tool_observed_turn(kwargs)
                )
                result = store.move_players(**move_args).context_view()
            elif name == "coc_context_commit":
                commit_args = dict(args)
                if "last_committed_turn" not in commit_args:
                    commit_args["last_committed_turn"] = self._tool_observed_turn(
                        kwargs
                    )
                result = store.commit(**commit_args).context_view()
            elif name == "coc_context_transition_scene":
                transition_args = dict(args)
                if "dialogue_floor_turn" not in transition_args:
                    transition_args["dialogue_floor_turn"] = (
                        self._tool_observed_turn(kwargs)
                    )
                result = store.transition_scene(**transition_args).context_view()
            else:
                return json.dumps(
                    {"ok": False, "error": f"未知 context engine tool: {name}"},
                    ensure_ascii=False,
                    sort_keys=True,
                )
            return json.dumps(
                {"ok": True, response_key: result},
                ensure_ascii=False,
                sort_keys=True,
            )
        except Exception as exc:
            return json.dumps(
                {"ok": False, "error": str(exc)}, ensure_ascii=False, sort_keys=True
            )
