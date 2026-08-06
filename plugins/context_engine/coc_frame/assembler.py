"""Build three deterministic, cache-friendly CoC context frames."""

from __future__ import annotations

import hashlib
import json
import os
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .dialogue import (
    build_dialogue_window,
    content_text,
    current_turn_tool_trace,
    dialogue_turn_count,
)
from .model import ContextState, PreparationState
from .routing import infer_rule_bundles, rule_path, select_rule_bundles
from .state_store import StateStore


class ContextAssemblyError(RuntimeError):
    pass


class ContextBudgetError(ContextAssemblyError):
    pass


@dataclass(frozen=True)
class AssembledContext:
    messages: list[dict[str, Any]]
    canonical_signature: str
    route_signature: str
    estimated_tokens: int
    observed_turn: int
    sources: tuple[str, ...]


def _normalize_text(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _estimate_tokens(messages: list[dict[str, Any]]) -> int:
    # Conservative for Chinese-heavy prompts: one Unicode character ~= one token.
    return sum(len(content_text(message.get("content"))) + 8 for message in messages)


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _safe_entity_name(value: str) -> str:
    """Accept a display name, but never let it become a path traversal."""

    name = str(value).strip()
    if not name or name in {".", ".."} or Path(name).name != name:
        raise ContextAssemblyError(f"角色名必须是单一路径名称: {value!r}")
    if any(separator in name for separator in ("/", "\\")):
        raise ContextAssemblyError(f"角色名不能包含路径分隔符: {value!r}")
    return name


class FrameAssembler:
    """Assemble canonical, route, and volatile messages in a fixed order."""

    def __init__(
        self,
        coc_root: Path,
        *,
        recent_messages: int = 12,
        dialogue_summary_chars: int = 3_000,
        dialogue_recent_chars: int = 8_000,
        reserve_output_tokens: int = 4_096,
    ):
        self.coc_root = Path(coc_root).expanduser().resolve()
        self.repository_root = self.coc_root.parent
        self.store = StateStore(self.coc_root)
        self.recent_messages = recent_messages
        self.dialogue_summary_chars = dialogue_summary_chars
        self.dialogue_recent_chars = dialogue_recent_chars
        self.reserve_output_tokens = reserve_output_tokens

    def _label(self, path: Path) -> str:
        resolved = path.resolve()
        try:
            return resolved.relative_to(self.repository_root).as_posix()
        except ValueError:
            return resolved.name

    def _source_block(self, path: Path, *, required: bool = True) -> tuple[str, str] | None:
        if not path.is_file():
            if required:
                raise ContextAssemblyError(f"缺少上下文源文件: {path}")
            return None
        label = self._label(path)
        content = _normalize_text(path.read_text(encoding="utf-8-sig"))
        return label, f"\n===== SOURCE: {label} =====\n{content}\n"

    def _overview_path(self, state: ContextState) -> Path:
        return self.store.guide_dir(state.module) / "00-总览.md"

    def _appendix_path(self, state: ContextState) -> Path | None:
        guide = self.store.guide_dir(state.module)
        preferred = guide / "附录-角色与怪物.md"
        if preferred.is_file():
            return preferred
        matches = sorted(guide.glob("附录*角色*.md"), key=lambda path: path.name.casefold())
        return matches[0] if matches else None

    def _character_core_path(self, name: str) -> Path | None:
        _safe_entity_name(name)
        return self.store.character_core_path(name)

    def _character_dynamic_path(self, name: str) -> Path | None:
        _safe_entity_name(name)
        return self.store.character_dynamic_path(name)

    def _npc_path(self, state: ContextState, name: str) -> Path | None:
        name = _safe_entity_name(name)
        guide = self.store.guide_dir(state.module)
        for directory in ("characters", "角色", "npcs", "NPC"):
            candidate = guide / directory / f"{name}.md"
            if candidate.is_file():
                return candidate
        return None

    def _canonical_body(self, state: ContextState) -> tuple[str, list[str]]:
        source_paths: list[tuple[Path, bool]] = [
            (self.repository_root / "SOUL.md", False),
            (self.repository_root / "skills" / "coc7e-keeper" / "SKILL.md", True),
            (rule_path(self.repository_root, "core-check"), True),
            (self._overview_path(state), True),
        ]
        appendix = self._appendix_path(state)
        if appendix:
            source_paths.append((appendix, False))
        for player in state.active_players:
            core = self._character_core_path(player)
            if core:
                source_paths.append((core, False))

        blocks: list[str] = []
        labels: list[str] = []
        for path, required in source_paths:
            block = self._source_block(path, required=required)
            if block:
                label, text = block
                labels.append(label)
                blocks.append(text)
        preamble = """<coc-context-frame tier="canonical">
以下内容是不可压缩的权威事实源。不得用对话摘要覆盖或改写它。
模组真相属于守秘人信息；只能按玩家已知状态逐步揭示。
任何新事实、数值变化或场景变化在旧对话退出上下文前必须提交到状态工具。
"""
        return preamble + "".join(blocks) + "</coc-context-frame>", labels

    def _route_body(self, state: ContextState, incoming_text: str) -> tuple[str, list[str]]:
        scene_groups = state.scene_groups()
        route_groups = {
            scene: {
                "players": group.get("players", []),
                "phase": group.get("phase", "exploration"),
                "active_npcs": group.get("active_npcs", []),
            }
            for scene, group in scene_groups.items()
        }
        paths: list[Path] = [
            self.store.resolve_scene(state.module, scene, must_exist=True)
            for scene in sorted(scene_groups, key=str.casefold)
        ]
        note = self.store.guide_dir(state.module) / "核对笔记.md"
        if note.is_file():
            paths.append(note)
        for bundle in select_rule_bundles(state, incoming_text):
            paths.append(rule_path(self.repository_root, bundle))
        for group in scene_groups.values():
            for npc in group.get("active_npcs", []):
                npc_path = self._npc_path(state, npc)
                if npc_path:
                    paths.append(npc_path)

        blocks: list[str] = []
        labels: list[str] = []
        seen: set[Path] = set()
        for path in paths:
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            label, text = self._source_block(path, required=True)  # type: ignore[misc]
            labels.append(label)
            blocks.append(text)
        preamble = f"""<coc-context-frame tier="route" module={json.dumps(state.module, ensure_ascii=False)}>
===== SCENE GROUPS =====
{_stable_json(route_groups)}

本帧只包含所有仍有活动调查员的当前场景、各场景阶段完整规则和当前角色资料。
已经无人停留的旧场景不在本轮上下文中。分头行动时按 scene_groups 分组主持，
不得把一个场景中的人物、威胁或未公开信息串到另一场景。
"""
        return preamble + "".join(blocks) + "</coc-context-frame>", labels

    def _dynamic_sources(self, state: ContextState) -> tuple[str, list[str]]:
        blocks: list[str] = []
        labels: list[str] = []
        live = self._source_block(self.store.live_path, required=True)
        if live:
            label, text = live
            labels.append(label)
            blocks.append(text)
        for player in state.active_players:
            path = self._character_dynamic_path(player)
            if path:
                label, text = self._source_block(path, required=False)  # type: ignore[misc]
                labels.append(label)
                blocks.append(text)
        return "".join(blocks), labels

    def _preparation_context(
        self,
        request_messages: list[dict[str, Any]],
        preparation: PreparationState,
        *,
        conversation_messages: list[dict[str, Any]] | None,
        incoming_message: dict[str, Any] | None,
        budget_tokens: int,
    ) -> AssembledContext:
        """Build a bounded lobby frame without loading module story sources."""

        incoming_text = self._incoming_text(request_messages, incoming_message)
        canonical_paths: list[tuple[Path, bool]] = [
            (self.repository_root / "SOUL.md", False),
            (self.repository_root / "skills" / "coc7e-keeper" / "SKILL.md", True),
        ]
        for player in preparation.active_players:
            core = self._character_core_path(player)
            if core:
                canonical_paths.append((core, False))

        canonical_blocks: list[str] = []
        canonical_labels: list[str] = []
        for path, required in canonical_paths:
            block = self._source_block(path, required=required)
            if block:
                label, text = block
                canonical_labels.append(label)
                canonical_blocks.append(text)
        canonical_body = """<coc-context-frame tier="canonical" lifecycle="preparing">
这是开局准备大厅。必须先确认 play_mode 是 solo 还是 multiplayer，再处理模组目录、
角色选择/创建和存档恢复；玩家尚未选择模式时要主动询问。不得开始剧情，
不得加载或猜测模组总览、入口场景、NPC 秘密和模组真相。
""" + "".join(canonical_blocks) + "</coc-context-frame>"

        creation_requested = preparation.character_creation or (
            "character-creation" in infer_rule_bundles(incoming_text)
        )
        route_paths = []
        if preparation.play_mode == "multiplayer":
            route_paths.append(rule_path(self.repository_root, "multiplayer"))
        if creation_requested:
            route_paths.extend([
                rule_path(self.repository_root, "character-creation"),
                rule_path(self.repository_root, "skills"),
            ])
        route_blocks: list[str] = []
        route_labels: list[str] = []
        for path in route_paths:
            label, text = self._source_block(path, required=True)  # type: ignore[misc]
            route_labels.append(label)
            route_blocks.append(text)
        route_body = f"""<coc-context-frame tier="route" lifecycle={json.dumps(preparation.status, ensure_ascii=False)}>
准备态只允许加载建卡规则和已选择角色；不加载任何剧情文件。
{''.join(route_blocks)}</coc-context-frame>"""

        dynamic_blocks: list[str] = []
        dynamic_labels: list[str] = []
        for player in preparation.active_players:
            path = self._character_dynamic_path(player)
            if path:
                label, text = self._source_block(path, required=False)  # type: ignore[misc]
                dynamic_labels.append(label)
                dynamic_blocks.append(text)

        preparation_value = preparation.to_dict()
        preparation_value["status"] = preparation.status
        preparation_value["missing"] = preparation.missing
        tool_trace = current_turn_tool_trace(request_messages, incoming_text)
        volatile_fixed = f"""<coc-context-frame tier="volatile" lifecycle="preparing">
===== PREPARATION STATE =====
{_stable_json(preparation_value)}
{''.join(dynamic_blocks)}
===== CURRENT TURN TOOL TRACE =====
{tool_trace or '（无）'}

===== CURRENT PLAYER INPUT =====
{incoming_text}
"""

        canonical_signature = _digest(canonical_body)
        route_signature = _digest(route_body)
        canonical_frame = canonical_body.replace(
            '<coc-context-frame tier="canonical"',
            f'<coc-context-frame tier="canonical" signature="{canonical_signature}"',
            1,
        )
        route_frame = route_body.replace(
            '<coc-context-frame tier="route"',
            f'<coc-context-frame tier="route" signature="{route_signature}"',
            1,
        )
        controls = [
            deepcopy(message)
            for message in request_messages
            if message.get("role") in {"system", "developer"}
        ]
        fixed_messages = controls + [
            {"role": "user", "content": canonical_frame},
            {"role": "user", "content": route_frame},
        ]

        budget_limited = budget_tokens > 0
        usable_tokens = (
            max(0, budget_tokens - self.reserve_output_tokens)
            if budget_limited
            else 0
        )
        fixed_estimate = _estimate_tokens(
            fixed_messages
            + [{"role": "user", "content": volatile_fixed + "</coc-context-frame>"}]
        )
        if budget_limited and fixed_estimate > usable_tokens:
            raise ContextBudgetError(
                "准备态权威上下文无法完整装入模型："
                f"至少约 {fixed_estimate} tokens，可用 {usable_tokens} tokens。"
            )
        if budget_limited:
            dialogue_budget = max(0, usable_tokens - fixed_estimate)
            summary_chars = min(self.dialogue_summary_chars, dialogue_budget // 3)
            recent_chars = min(
                self.dialogue_recent_chars, max(0, dialogue_budget - summary_chars)
            )
        else:
            summary_chars = self.dialogue_summary_chars
            recent_chars = self.dialogue_recent_chars
        window = build_dialogue_window(
            conversation_messages,
            incoming_text=incoming_text,
            dialogue_floor_turn=preparation.dialogue_floor_turn,
            last_committed_turn=preparation.last_committed_turn,
            recent_messages=self.recent_messages,
            summary_chars=summary_chars,
            recent_chars=recent_chars,
        )
        volatile_frame = volatile_fixed + f"""

===== COMPACTED OLDER DIALOGUE =====
{window.summary or '（无）'}

===== RECENT DIALOGUE =====
{window.recent or '（无）'}
</coc-context-frame>"""
        messages = fixed_messages + [{"role": "user", "content": volatile_frame}]
        estimated = _estimate_tokens(messages)
        if budget_limited and estimated > usable_tokens:
            if window.uncommitted_turns:
                raise ContextBudgetError(
                    "准备态未提交对话超过上下文预算，拒绝丢弃："
                    f"turns={list(window.uncommitted_turns)}。"
                    "请先调用 coc_context_prepare_session 提交角色草稿。"
                )
            volatile_frame = volatile_fixed + (
                "\n\n===== DIALOGUE =====\n"
                "（对话因预算不足已省略；准备状态未截断。）\n"
                "</coc-context-frame>"
            )
            messages = fixed_messages + [{"role": "user", "content": volatile_frame}]
            estimated = _estimate_tokens(messages)
        if budget_limited and estimated > usable_tokens:
            raise ContextBudgetError(
                f"移除准备对话后仍需约 {estimated} tokens，可用 {usable_tokens} tokens。"
            )
        return AssembledContext(
            messages=messages,
            canonical_signature=canonical_signature,
            route_signature=route_signature,
            estimated_tokens=estimated,
            observed_turn=window.total_turns + (1 if incoming_text else 0),
            sources=tuple(canonical_labels + route_labels + dynamic_labels),
        )

    @staticmethod
    def _incoming_text(
        request_messages: list[dict[str, Any]], incoming_message: dict[str, Any] | None
    ) -> str:
        if incoming_message:
            text = content_text(incoming_message.get("content")).strip()
            if text:
                return text
        for message in reversed(request_messages):
            if message.get("role") == "user":
                text = content_text(message.get("content")).strip()
                if text and not text.startswith("<coc-context-frame"):
                    return text
        return ""

    def assemble(
        self,
        request_messages: list[dict[str, Any]],
        *,
        conversation_messages: list[dict[str, Any]] | None = None,
        incoming_message: dict[str, Any] | None = None,
        budget_tokens: int = 0,
    ) -> AssembledContext:
        state = self.store.load_active()
        if state is None:
            preparation = self.store.load_preparation()
            if preparation is not None:
                return self._preparation_context(
                    request_messages,
                    preparation,
                    conversation_messages=conversation_messages,
                    incoming_message=incoming_message,
                    budget_tokens=budget_tokens,
                )
            raise ContextAssemblyError(
                "当前没有活动跑团或准备大厅。这是 bootstrap 状态：不要开始剧情；"
                "先主动询问玩家要进行 solo 还是 multiplayer 跑团，并用 "
                "coc_context_prepare_session(play_mode=...) 记录；"
                "按玩家意图使用 coc_context_list_modules、"
                "coc_context_list_characters、coc_context_list_saves，或调用 "
                "coc_context_prepare_session 记录模组/角色选择；"
                "从存档继续时调用 coc_context_resume_session。不要自行扫描剧情文件。"
            )
        incoming_text = self._incoming_text(request_messages, incoming_message)
        if not state.commit_tracking_started:
            # Migration baseline: live.md/context_state.json is assumed to
            # already contain the durable facts from turns preceding activation.
            state.last_committed_turn = dialogue_turn_count(
                conversation_messages, incoming_text=incoming_text
            )
            state.commit_tracking_started = True
            state = self.store.save(state)
        canonical_body, canonical_sources = self._canonical_body(state)
        route_body, route_sources = self._route_body(state, incoming_text)
        canonical_signature = _digest(canonical_body)
        route_signature = _digest(route_body)
        canonical_frame = canonical_body.replace(
            '<coc-context-frame tier="canonical">',
            f'<coc-context-frame tier="canonical" signature="{canonical_signature}">',
            1,
        )
        route_frame = route_body.replace(
            '<coc-context-frame tier="route"',
            f'<coc-context-frame tier="route" signature="{route_signature}"',
            1,
        )

        controls = [
            deepcopy(message)
            for message in request_messages
            if message.get("role") in {"system", "developer"}
        ]
        fixed_messages = controls + [
            {"role": "user", "content": canonical_frame},
            {"role": "user", "content": route_frame},
        ]
        dynamic_sources, dynamic_labels = self._dynamic_sources(state)
        tool_trace = current_turn_tool_trace(request_messages, incoming_text)
        state_json = _stable_json(state.context_view())
        multiplayer_guard = ""
        if state.play_mode == "multiplayer":
            multiplayer_guard = """
===== MULTIPLAYER ADVANCE GUARD =====
ACTION GATE 是推进世界时间的强制门禁。collecting 时只能登记/修改角色动作、澄清意图，
或提醒 missing_players；不得结算动作后果、让 NPC/怪物行动、移动角色、切换场景或进入下一周期。
正常流程只用两个高层入口：
1. 当前输入包含多名角色且已能确定完整结果（例如“甲去灯塔，乙留下”）时，直接调用一次
   coc_context_resolve_cycle(actions + movements/route_updates + commit + resolution_summary)。
2. 仍缺角色或需要骰点时，只调用一次 coc_context_submit_actions 批量登记当前输入；若返回
   missing_players 就停止工具并追问，若自动进入 resolving，则完成必要骰点后只调用一次
   coc_context_resolve_cycle（此时不再传 actions）。
不要例行调用 coc_context_status，不要调用 list_modules/search_files/终端查找活动局场景；ROUTING STATE
和已加载当前场景 SOURCE 是权威信息，移动目标直接使用场景 guide“出口”中的文件名或唯一别名。
coc_context_resolve_cycle 成功后停止调用一切工具，在最终回复中原样输出 required_delivery；
Hermes 确认玩家已看到后才进入下一周期。action_cycle/move_players/set_route/commit 是纠错兼容入口，
不用于正常串联流程。
completion_pending=true 时，不得把 CURRENT PLAYER INPUT 再登记到新周期，也不得声称任何角色缺席下一轮。
角色分处不同场景也仍属于同一行动周期：先收齐全体，再分别结算各场景。
"""
        volatile_fixed = f"""<coc-context-frame tier="volatile">
以下内容频繁变化；ROUTING STATE 是路由与游戏动态事实的权威源，优先于 live.md 和对话措辞。

===== ROUTING STATE =====
{state_json}
{multiplayer_guard}
{dynamic_sources}
===== CURRENT TURN TOOL TRACE =====
{tool_trace or '（无）'}

===== CURRENT PLAYER INPUT =====
{incoming_text}
"""

        budget_limited = budget_tokens > 0
        usable_tokens = max(0, budget_tokens - self.reserve_output_tokens) if budget_limited else 0
        fixed_estimate = _estimate_tokens(
            fixed_messages + [{"role": "user", "content": volatile_fixed + "</coc-context-frame>"}]
        )
        if budget_limited and fixed_estimate > usable_tokens:
            raise ContextBudgetError(
                "权威上下文无法在不截断的情况下装入模型："
                f"至少约 {fixed_estimate} tokens，可用 {usable_tokens} tokens。"
                "请拆分总览、附录或当前场景，不能让压缩器摘要这些事实源。"
            )

        if budget_limited:
            dialogue_budget = max(0, usable_tokens - fixed_estimate)
            summary_chars = min(self.dialogue_summary_chars, dialogue_budget // 3)
            recent_chars = min(
                self.dialogue_recent_chars, max(0, dialogue_budget - summary_chars)
            )
        else:
            summary_chars = self.dialogue_summary_chars
            recent_chars = self.dialogue_recent_chars
        window = build_dialogue_window(
            conversation_messages,
            incoming_text=incoming_text,
            dialogue_floor_turn=state.dialogue_floor_turn,
            last_committed_turn=state.last_committed_turn,
            recent_messages=self.recent_messages,
            summary_chars=summary_chars,
            recent_chars=recent_chars,
        )
        volatile_frame = volatile_fixed + f"""

===== COMPACTED OLDER DIALOGUE =====
{window.summary or '（无）'}

===== RECENT DIALOGUE =====
{window.recent or '（无）'}
</coc-context-frame>"""
        messages = fixed_messages + [{"role": "user", "content": volatile_frame}]
        estimated = _estimate_tokens(messages)
        if budget_limited and estimated > usable_tokens:
            # Only dialogue may be dropped; canonical, route, live, state, and current input stay exact.
            if window.uncommitted_turns:
                raise ContextBudgetError(
                    "未提交对话超过上下文预算，拒绝丢弃："
                    f"turns={list(window.uncommitted_turns)}。"
                    "请先调用 coc_context_commit。"
                )
            volatile_frame = volatile_fixed + "\n\n===== DIALOGUE =====\n（对话因预算不足已省略；权威状态未截断。）\n</coc-context-frame>"
            messages = fixed_messages + [{"role": "user", "content": volatile_frame}]
            estimated = _estimate_tokens(messages)
        if budget_limited and estimated > usable_tokens:
            raise ContextBudgetError(
                f"移除对话后仍需约 {estimated} tokens，可用 {usable_tokens} tokens；拒绝截断权威资料。"
            )
        return AssembledContext(
            messages=messages,
            canonical_signature=canonical_signature,
            route_signature=route_signature,
            estimated_tokens=estimated,
            observed_turn=window.total_turns + (1 if incoming_text else 0),
            sources=tuple(canonical_sources + route_sources + dynamic_labels),
        )


def resolve_coc_root(explicit: str | os.PathLike[str] | None = None) -> Path:
    raw = explicit or os.environ.get("COC_ROOT")
    if raw:
        return Path(raw).expanduser().resolve()
    current = Path.cwd().resolve()
    candidates = [current, current / "coc"]
    candidates.extend(parent / "coc" for parent in current.parents)
    for candidate in candidates:
        if candidate.name == "coc" and (candidate / "scripts").is_dir():
            return candidate.resolve()
        if (candidate / "scripts").is_dir() and (candidate / "saves").exists():
            return candidate.resolve()
    raise ContextAssemblyError(
        "找不到 coc 运行时根。请设置 COC_ROOT，或从包含 coc/ 的项目目录启动 Hermes。"
    )
