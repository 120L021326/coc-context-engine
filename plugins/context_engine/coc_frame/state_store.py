"""Persistent routing state and recoverable scene transitions."""

from __future__ import annotations

import json
import hashlib
import os
import re
import shutil
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .model import ContextState, PreparationState
from .routing import RULE_FILES, normalize_phase


_MODULE_RE = re.compile(r"^#\s*实时状态（live）·\s*(.+?)\s*$", re.MULTILINE)
_SCENE_RE = re.compile(r"场景指针：([^\r\n]+)")
_LIVE_HEADER_RE = re.compile(
    r"^>\s*最后同步：.*?｜\s*场景指针：[^\r\n]+$", re.MULTILINE
)
_MANIFEST_NAME = "manifest.json"


def _initial_live_text(module: str, scene: str, active_players: list[str]) -> str:
    player_rows = [f"| {name} |  |  |  |  |  |" for name in active_players]
    if not player_rows:
        player_rows = ["|  |  |  |  |  |  |"]
    return f"""# 实时状态（live）· {module}

> 最后同步：{datetime.now():%Y-%m-%d %H:%M} ｜ 场景指针：{scene}

## 当前场景
- 正在发生：
- 玩家已知线索（可展示）：
- 守秘人未揭示（禁止进入玩家选项）：

## 调查员
| 角色 | HP | SAN | MP | Luck | 状态 |
|---|---|---|---|---|---|
{chr(10).join(player_rows)}

## 待办 / 出口
-

## 本场简史
-
"""


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    content = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    _atomic_write_text(path, content)


def _split_semicolon_values(text: str) -> list[str]:
    value = text.strip()
    if not value:
        return []
    return [part.strip() for part in re.split(r"[；;]", value) if part.strip()]


def _parse_live_section_value(content: str, label: str) -> list[str]:
    match = re.search(rf"^-\s*{re.escape(label)}：\s*(.*)$", content, re.MULTILINE)
    return _split_semicolon_values(match.group(1)) if match else []


def _replace_live_section_value(content: str, label: str, values: list[str]) -> str:
    pattern = re.compile(rf"^-\s*{re.escape(label)}：\s*.*$", re.MULTILINE)
    replacement = f"- {label}：{'；'.join(values)}"
    return pattern.sub(replacement, content, count=1) if pattern.search(content) else content


def _parse_live_players(content: str) -> tuple[list[str], dict[str, Any]]:
    section = re.search(r"^## 调查员\s*$([\s\S]*?)(?=^## |\Z)", content, re.MULTILINE)
    if not section:
        return [], {}
    players: list[str] = []
    states: dict[str, Any] = {}
    for line in section.group(1).splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 6 or cells[0] in {"角色", "---", ""} or set(cells[0]) == {"-"}:
            continue
        name = cells[0]
        players.append(name)
        states[name] = {
            "hp": cells[1],
            "san": cells[2],
            "mp": cells[3],
            "luck": cells[4],
            "status": cells[5],
        }
    return players, states


def infer_state_from_live(content: str) -> ContextState:
    module_match = _MODULE_RE.search(content)
    scene_match = _SCENE_RE.search(content)
    players, character_states = _parse_live_players(content)
    return ContextState(
        module=module_match.group(1).strip() if module_match else "",
        scene=scene_match.group(1).strip() if scene_match else "",
        active_players=players,
        known_clues=_parse_live_section_value(content, "玩家已知线索（可展示）"),
        unrevealed=_parse_live_section_value(content, "守秘人未揭示（禁止进入玩家选项）"),
        character_states=character_states,
    ).normalized()


def _safe_component(value: str, label: str) -> str:
    value = str(value).strip()
    if not value or value in {".", ".."} or Path(value).name != value:
        raise ValueError(f"{label}必须是单一路径名称: {value!r}")
    if any(separator in value for separator in ("/", "\\")):
        raise ValueError(f"{label}不能包含路径分隔符: {value}")
    return value


def _safe_file_within(root: Path, candidate: Path) -> Path | None:
    root = root.resolve()
    try:
        resolved = candidate.resolve()
        resolved.relative_to(root)
    except (OSError, ValueError):
        return None
    return resolved if resolved.is_file() else None


class StateStore:
    """Read and atomically update ``coc/saves/context_state.json``."""

    def __init__(self, coc_root: Path):
        self.coc_root = Path(coc_root).expanduser().resolve()
        self.saves_dir = self.coc_root / "saves"
        self.live_path = self.saves_dir / "live.md"
        self.state_path = self.saves_dir / "context_state.json"
        self.preparation_path = self.saves_dir / "preparation_state.json"
        self.sessions_dir = self.saves_dir / "sessions"
        self.journal_path = self.saves_dir / ".context_transition.pending.json"
        self._lock = threading.RLock()

    def _recover_transition(self) -> None:
        if not self.journal_path.exists():
            return
        journal = json.loads(self.journal_path.read_text(encoding="utf-8"))
        operation = journal.get("operation", "write_active")
        if operation == "clear_active":
            self.state_path.unlink(missing_ok=True)
            self.live_path.unlink(missing_ok=True)
        elif operation == "write_active":
            _atomic_write_json(self.state_path, journal["state"])
            _atomic_write_text(self.live_path, journal["live"])
        else:
            raise ValueError(f"未知状态恢复操作: {operation!r}")
        if journal.get("clear_preparation"):
            self.preparation_path.unlink(missing_ok=True)
        self.journal_path.unlink(missing_ok=True)

    def _write_active(
        self,
        state: ContextState,
        live: str,
        *,
        clear_preparation: bool = False,
    ) -> ContextState:
        normalized = state.normalized()
        journal = {
            "operation": "write_active",
            "state": normalized.to_dict(),
            "live": live,
            "clear_preparation": clear_preparation,
        }
        _atomic_write_json(self.journal_path, journal)
        self._recover_transition()
        return normalized

    def _clear_active(self, *, clear_preparation: bool = False) -> None:
        journal = {
            "operation": "clear_active",
            "clear_preparation": clear_preparation,
        }
        _atomic_write_json(self.journal_path, journal)
        self._recover_transition()

    @staticmethod
    def _is_active_state(state: ContextState) -> bool:
        return bool(
            state.module
            and state.scene
            and not state.scene.startswith("（")
        )

    def load_active(self) -> ContextState | None:
        """Load a valid active session without creating bootstrap files."""

        with self._lock:
            self._recover_transition()
            if self.state_path.exists():
                state = ContextState.from_dict(
                    json.loads(self.state_path.read_text(encoding="utf-8"))
                )
                return state if self._is_active_state(state) else None
            if not self.live_path.exists():
                return None
            state = infer_state_from_live(self.live_path.read_text(encoding="utf-8"))
            if not self._is_active_state(state):
                return None
            self.save(state)
            return state

    def require_active(self) -> ContextState:
        state = self.load_active()
        if state is None:
            raise ValueError("当前没有活动跑团；该工具只能在 active 生命周期使用。")
        return state

    def load(self) -> ContextState:
        with self._lock:
            self._recover_transition()
            if self.state_path.exists():
                return ContextState.from_dict(
                    json.loads(self.state_path.read_text(encoding="utf-8"))
                )
            content = self.live_path.read_text(encoding="utf-8") if self.live_path.exists() else ""
            state = infer_state_from_live(content)
            self.save(state)
            return state

    def save(self, state: ContextState) -> ContextState:
        with self._lock:
            normalized = state.normalized()
            _atomic_write_json(self.state_path, normalized.to_dict())
            return normalized

    def load_preparation(self) -> PreparationState | None:
        with self._lock:
            if not self.preparation_path.is_file():
                return None
            value = json.loads(self.preparation_path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError("preparation_state.json 必须是 JSON 对象")
            return PreparationState.from_dict(value)

    def save_preparation(self, state: PreparationState) -> PreparationState:
        with self._lock:
            normalized = state.normalized()
            _atomic_write_json(self.preparation_path, normalized.to_dict())
            return normalized

    def bind_dialogue_session(self, session_id: str) -> None:
        """Reset request-local turn cursors when Hermes starts a new chat."""

        session_id = str(session_id or "").strip()
        if not session_id:
            return
        with self._lock:
            active = self.load_active()
            if active and active.dialogue_session_id != session_id:
                migrated_without_session_id = not active.dialogue_session_id
                active.dialogue_session_id = session_id
                active.dialogue_floor_turn = 0
                active.last_committed_turn = 0
                # Old schema/state had no Hermes session identity. Let the
                # assembler baseline an already-existing transcript once;
                # a known different id is a genuinely new chat and starts T1.
                active.commit_tracking_started = not migrated_without_session_id
                self.save(active)
            preparation = self.load_preparation()
            if preparation and preparation.dialogue_session_id != session_id:
                preparation.dialogue_session_id = session_id
                preparation.dialogue_floor_turn = 0
                preparation.last_committed_turn = 0
                self.save_preparation(preparation)

    def character_exists(self, name: str) -> bool:
        name = _safe_component(name, "调查员名")
        return bool(self.character_legacy_path(name) or self.character_core_path(name))

    def character_core_path(self, name: str) -> Path | None:
        name = _safe_component(name, "调查员名")
        root = self.saves_dir / "characters"
        return _safe_file_within(root, root / name / "core.md")

    def character_legacy_path(self, name: str) -> Path | None:
        name = _safe_component(name, "调查员名")
        root = self.saves_dir / "characters"
        return _safe_file_within(root, root / f"{name}.md")

    def character_dynamic_path(self, name: str) -> Path | None:
        name = _safe_component(name, "调查员名")
        root = self.saves_dir / "characters"
        return (
            _safe_file_within(root, root / name / "state.json")
            or self.character_legacy_path(name)
        )

    def list_characters(self) -> dict[str, list[dict[str, Any]]]:
        """List character identifiers without loading full character sheets."""

        root = self.saves_dir / "characters"
        entries: dict[str, dict[str, Any]] = {}
        if root.is_dir():
            for path in sorted(root.glob("*.md"), key=lambda item: item.name.casefold()):
                name = _safe_component(path.stem, "调查员名")
                if self.character_legacy_path(name) is None:
                    continue
                entries[name] = {
                    "id": name,
                    "format": "legacy_markdown",
                    "has_core": True,
                    "has_state": True,
                }
            for directory in sorted(
                (path for path in root.iterdir() if path.is_dir()),
                key=lambda item: item.name.casefold(),
            ):
                name = _safe_component(directory.name, "调查员名")
                core = self.character_core_path(name) is not None
                dynamic = self.character_dynamic_path(name) is not None
                if not (core or dynamic):
                    continue
                entries[name] = {
                    "id": name,
                    "format": "split",
                    "has_core": core,
                    "has_state": dynamic,
                }
        characters: list[dict[str, Any]] = []
        unavailable: list[dict[str, str]] = []
        for name in sorted(entries, key=str.casefold):
            entry = entries[name]
            if entry["format"] == "split" and not entry["has_core"]:
                unavailable.append({"id": name, "reason": "缺少 core.md"})
            else:
                characters.append(entry)
        return {"characters": characters, "unavailable": unavailable}

    def guide_dir(self, module: str) -> Path:
        module = _safe_component(module, "模组名")
        guides_root = (self.coc_root / "build" / "guides").resolve()
        candidate = (guides_root / module).resolve()
        try:
            candidate.relative_to(guides_root)
        except ValueError as exc:
            raise ValueError(f"模组目录越出 guides 根目录: {module}") from exc
        return candidate

    def load_module_manifest(self, module: str) -> dict[str, Any]:
        module = _safe_component(module, "模组名")
        guide = self.guide_dir(module)
        manifest_path = guide / _MANIFEST_NAME
        if not manifest_path.is_file():
            raise FileNotFoundError(f"模组 {module!r} 缺少 {_MANIFEST_NAME}")
        try:
            value = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"模组 {module!r} 的 manifest.json 不是有效 JSON") from exc
        if not isinstance(value, dict):
            raise ValueError(f"模组 {module!r} 的 manifest.json 必须是对象")
        if value.get("schema_version") != 1:
            raise ValueError(f"模组 {module!r} 的 manifest schema_version 必须为 1")

        manifest_id = _safe_component(value.get("id", ""), "manifest.id")
        if manifest_id != module:
            raise ValueError(
                f"manifest.id 必须与 guide 目录名一致: {manifest_id!r} != {module!r}"
            )
        title = str(value.get("title", "")).strip()
        player_summary = str(value.get("player_summary", "")).strip()
        entry_scene = _safe_component(value.get("entry_scene", ""), "entry_scene")
        if not title:
            raise ValueError(f"模组 {module!r} 的 manifest.title 不能为空")
        if not player_summary:
            raise ValueError(f"模组 {module!r} 的 manifest.player_summary 不能为空")
        if not (guide / "00-总览.md").is_file():
            raise FileNotFoundError(f"模组 {module!r} 缺少 00-总览.md")
        try:
            self.resolve_scene(module, entry_scene, must_exist=True)
        except FileNotFoundError as exc:
            raise FileNotFoundError(
                f"模组 {module!r} 的 manifest.entry_scene 文件不存在"
            ) from exc
        return {
            "schema_version": 1,
            "id": manifest_id,
            "title": title,
            "player_summary": player_summary,
            "entry_scene": entry_scene,
        }

    def list_modules(self) -> dict[str, list[dict[str, Any]]]:
        """Return a non-spoiler catalog without reading module overview text."""

        ready: list[dict[str, Any]] = []
        unavailable: list[dict[str, Any]] = []
        guide_ids: set[str] = set()
        guides_root = self.coc_root / "build" / "guides"
        if guides_root.is_dir():
            for guide in sorted(
                (path for path in guides_root.iterdir() if path.is_dir()),
                key=lambda path: path.name.casefold(),
            ):
                module = guide.name
                guide_ids.add(module)
                try:
                    manifest = self.load_module_manifest(module)
                except (FileNotFoundError, ValueError) as exc:
                    unavailable.append({"id": module, "reason": str(exc)})
                    continue
                ready.append(
                    {
                        "id": manifest["id"],
                        "title": manifest["title"],
                        "player_summary": manifest["player_summary"],
                    }
                )

        source_ids: dict[str, set[str]] = {}
        modules_root = self.coc_root / "mod"
        if modules_root.is_dir():
            for path in modules_root.iterdir():
                if path.is_dir():
                    source_ids.setdefault(path.name, set()).add("source_package")
        extracted_root = self.coc_root / "build" / "modules"
        if extracted_root.is_dir():
            for path in extracted_root.glob("*.txt"):
                if path.is_file():
                    source_ids.setdefault(path.stem, set()).add("extracted_text")

        ready_ids = {item["id"] for item in ready}
        needs_import = [
            {"id": module, "sources": sorted(sources)}
            for module, sources in sorted(source_ids.items(), key=lambda item: item[0].casefold())
            if module not in ready_ids and module not in guide_ids
        ]
        return {
            "ready": ready,
            "needs_import": needs_import,
            "unavailable": unavailable,
        }

    def _preparation_result(self, state: PreparationState) -> dict[str, Any]:
        value = state.to_dict()
        value["status"] = state.status
        value["missing"] = state.missing
        if state.selected_module:
            manifest = self.load_module_manifest(state.selected_module)
            value["module"] = {
                "id": manifest["id"],
                "title": manifest["title"],
                "player_summary": manifest["player_summary"],
            }
        else:
            value["module"] = None
        return value

    def prepare_session(
        self,
        *,
        module: str | None = None,
        active_players: list[str] | None = None,
        character_creation: bool | None = None,
        character_draft: dict[str, Any] | None = None,
        clear_character_draft: bool = False,
        last_committed_turn: int | None = None,
        dialogue_session_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a durable lobby without entering scenario content."""

        with self._lock:
            active = self.load_active()
            if active:
                raise ValueError(
                    "已有活动跑团，不能进入准备大厅："
                    f"module={active.module!r}, scene={active.scene!r}。"
                    "请先保存并关闭或明确结束当前跑团。"
                )
            state = self.load_preparation() or PreparationState()
            if module is not None:
                selected = str(module).strip()
                if selected:
                    state.selected_module = self.load_module_manifest(selected)["id"]
                else:
                    state.selected_module = ""
            if active_players is not None:
                players = [
                    _safe_component(name, "调查员名") for name in active_players
                ]
                missing = [name for name in players if not self.character_exists(name)]
                if missing:
                    raise FileNotFoundError(
                        "调查员角色卡不存在: " + ", ".join(missing)
                    )
                state.active_players = players
            if character_creation is not None:
                state.character_creation = bool(character_creation)
            if clear_character_draft:
                state.character_draft = {}
            if character_draft is not None:
                if not isinstance(character_draft, dict):
                    raise ValueError("character_draft 必须是 JSON 对象")
                state.character_draft = {**state.character_draft, **character_draft}
            if last_committed_turn is not None:
                state.last_committed_turn = max(
                    state.last_committed_turn, int(last_committed_turn)
                )
            if dialogue_session_id is not None:
                state.dialogue_session_id = str(dialogue_session_id).strip()
            return self._preparation_result(self.save_preparation(state))

    def begin_session(
        self,
        *,
        dialogue_floor_turn: int = 0,
        dialogue_session_id: str = "",
    ) -> ContextState:
        """Promote a complete preparation lobby to an active scenario."""

        with self._lock:
            preparation = self.load_preparation()
            if preparation is None:
                raise ValueError(
                    "尚无准备大厅；先调用 coc_context_prepare_session 选择模组和角色。"
                )
            if preparation.character_creation:
                raise ValueError("角色仍在创建中；保存角色卡并结束建卡后才能开始。")
            if preparation.missing:
                raise ValueError(
                    "开局准备尚未完成，缺少: " + ", ".join(preparation.missing)
                )
            return self.start_session(
                preparation.selected_module,
                active_players=preparation.active_players,
                dialogue_floor_turn=dialogue_floor_turn,
                dialogue_session_id=dialogue_session_id,
                clear_preparation=True,
            )

    def lifecycle_status(self) -> dict[str, Any]:
        with self._lock:
            active = self.load_active()
            preparation = self.load_preparation()
            if active:
                return {
                    "lifecycle": "active",
                    "active": active.to_dict(),
                    "preparation": (
                        self._preparation_result(preparation)
                        if preparation
                        else None
                    ),
                }
            if preparation:
                return {
                    "lifecycle": preparation.status,
                    "active": None,
                    "preparation": self._preparation_result(preparation),
                }
            return {"lifecycle": "idle", "active": None, "preparation": None}

    def start_session(
        self,
        module: str,
        *,
        active_players: list[str] | None = None,
        dialogue_floor_turn: int = 0,
        dialogue_session_id: str = "",
        clear_preparation: bool = True,
    ) -> ContextState:
        """Atomically initialize a manifest-backed session without overwriting one."""

        with self._lock:
            self._recover_transition()
            current = self.load_active()
            if current:
                raise ValueError(
                    "已有活动跑团，拒绝覆盖："
                    f"module={current.module!r}, scene={current.scene!r}。"
                    "请先保存并关闭或结束当前跑团。"
                )

            manifest = self.load_module_manifest(module)
            players = [
                _safe_component(name, "调查员名") for name in (active_players or [])
            ]
            if not players:
                raise ValueError(
                    "开局至少需要一个调查员；请先选择或创建角色。"
                )
            missing = [name for name in players if not self.character_exists(name)]
            if missing:
                raise FileNotFoundError("调查员角色卡不存在: " + ", ".join(missing))
            floor = max(0, int(dialogue_floor_turn))
            state = ContextState(
                module=manifest["id"],
                scene=manifest["entry_scene"],
                phase="exploration",
                active_players=players,
                dialogue_floor_turn=floor,
                last_committed_turn=floor,
                commit_tracking_started=True,
                dialogue_session_id=str(dialogue_session_id or "").strip(),
            ).normalized()
            live = _initial_live_text(state.module, state.scene, state.active_players)
            return self._write_active(
                state, live, clear_preparation=clear_preparation
            )

    def resolve_scene(self, module: str, scene: str, *, must_exist: bool = True) -> Path:
        guide_dir = self.guide_dir(module).resolve()
        candidate = (guide_dir / scene).resolve()
        try:
            candidate.relative_to(guide_dir)
        except ValueError as exc:
            raise ValueError(f"场景路径越出 guide 目录: {scene}") from exc
        if must_exist and not candidate.is_file():
            raise FileNotFoundError(f"场景文件不存在: {candidate}")
        return candidate

    def set_route(
        self,
        *,
        phase: str | None = None,
        active_players: list[str] | None = None,
        active_npcs: list[str] | None = None,
        rule_bundles: list[str] | None = None,
    ) -> ContextState:
        with self._lock:
            state = self.require_active()
            if phase is not None:
                state.phase = normalize_phase(phase)
            if active_players is not None:
                players = [
                    _safe_component(name, "调查员名") for name in active_players
                ]
                missing = [name for name in players if not self.character_exists(name)]
                if missing:
                    raise FileNotFoundError(
                        "调查员角色卡不存在: " + ", ".join(missing)
                    )
                state.active_players = players
            if active_npcs is not None:
                state.active_npcs = [
                    _safe_component(name, "NPC 名") for name in active_npcs
                ]
            if rule_bundles is not None:
                bundles = [str(value).strip() for value in rule_bundles]
                unknown = sorted(set(bundles).difference(RULE_FILES))
                if unknown:
                    raise ValueError("未知规则包: " + ", ".join(unknown))
                state.rule_bundles = bundles
            return self.save(state)

    @staticmethod
    def _apply_list_delta(current: list[str], add: list[str] | None, remove: list[str] | None) -> list[str]:
        values = set(current)
        values.update(str(item).strip() for item in add or [] if str(item).strip())
        values.difference_update(str(item).strip() for item in remove or [])
        return sorted(values, key=str.casefold)

    def commit(
        self,
        *,
        known_clues_add: list[str] | None = None,
        known_clues_remove: list[str] | None = None,
        unrevealed_add: list[str] | None = None,
        unrevealed_remove: list[str] | None = None,
        pending_add: list[str] | None = None,
        pending_remove: list[str] | None = None,
        scene_summary: str | None = None,
        character_states: dict[str, Any] | None = None,
        last_committed_turn: int | None = None,
    ) -> ContextState:
        with self._lock:
            state = self.require_active()
            state.known_clues = self._apply_list_delta(
                state.known_clues, known_clues_add, known_clues_remove
            )
            state.unrevealed = self._apply_list_delta(
                state.unrevealed, unrevealed_add, unrevealed_remove
            )
            state.pending = self._apply_list_delta(state.pending, pending_add, pending_remove)
            if scene_summary is not None:
                state.scene_summary = scene_summary
            if character_states:
                for name, value in character_states.items():
                    existing = state.character_states.get(name)
                    if isinstance(existing, dict) and isinstance(value, dict):
                        state.character_states[name] = {**existing, **value}
                    else:
                        state.character_states[name] = value
            if last_committed_turn is not None:
                state.last_committed_turn = max(
                    state.last_committed_turn,
                    state.dialogue_floor_turn,
                    int(last_committed_turn),
                )
            state = state.normalized()
            if not self.live_path.exists():
                return self.save(state)
            live = self.live_path.read_text(encoding="utf-8")
            live = _replace_live_section_value(
                live, "玩家已知线索（可展示）", state.known_clues
            )
            live = _replace_live_section_value(
                live, "守秘人未揭示（禁止进入玩家选项）", state.unrevealed
            )
            journal = {"state": state.to_dict(), "live": live}
            _atomic_write_json(self.journal_path, journal)
            _atomic_write_json(self.state_path, journal["state"])
            _atomic_write_text(self.live_path, journal["live"])
            self.journal_path.unlink(missing_ok=True)
            return state

    def transition_scene(
        self,
        next_scene: str,
        *,
        expected_scene: str | None = None,
        scene_summary: str | None = None,
        phase: str = "exploration",
        dialogue_floor_turn: int | None = None,
    ) -> ContextState:
        """Atomically advance the route and live pointer with crash recovery."""

        with self._lock:
            state = self.require_active()
            if expected_scene is not None and state.scene != expected_scene:
                raise ValueError(
                    f"场景指针已变化；期望 {expected_scene!r}，实际 {state.scene!r}"
                )
            self.resolve_scene(state.module, next_scene, must_exist=True)
            if not self.live_path.exists():
                raise FileNotFoundError(f"实时状态不存在: {self.live_path}")

            previous_scene = state.scene
            if scene_summary is not None and str(scene_summary).strip():
                state.scene_history[previous_scene] = str(scene_summary).strip()
            state.scene = str(next_scene).strip()
            state.phase = normalize_phase(phase)
            state.rule_bundles = []
            state.active_npcs = []
            state.scene_summary = ""
            if dialogue_floor_turn is None:
                dialogue_floor_turn = state.last_committed_turn
            state.dialogue_floor_turn = max(0, int(dialogue_floor_turn))
            state.last_committed_turn = max(
                state.last_committed_turn, state.dialogue_floor_turn
            )
            state = state.normalized()

            live = self.live_path.read_text(encoding="utf-8")
            replacement = (
                f"> 最后同步：{datetime.now():%Y-%m-%d %H:%M} ｜ 场景指针：{state.scene}"
            )
            if _LIVE_HEADER_RE.search(live):
                live = _LIVE_HEADER_RE.sub(replacement, live, count=1)
            else:
                raise ValueError("live.md 缺少可更新的场景指针行")

            journal = {"state": state.to_dict(), "live": live}
            _atomic_write_json(self.journal_path, journal)
            _atomic_write_json(self.state_path, journal["state"])
            _atomic_write_text(self.live_path, journal["live"])
            self.journal_path.unlink(missing_ok=True)
            return state

    @staticmethod
    def _public_save_metadata(value: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": value["id"],
            "label": value["label"],
            "module": value["module"],
            "module_title": value["module_title"],
            "active_players": list(value.get("active_players", [])),
            "saved_at": value["saved_at"],
            "format": value.get("format", "session_directory"),
        }

    @staticmethod
    def _normalize_save_metadata(value: Any) -> dict[str, Any]:
        if not isinstance(value, dict) or value.get("schema_version") != 1:
            raise ValueError("存档 manifest schema_version 必须为 1")
        normalized = dict(value)
        for key in ("id", "label", "module", "module_title", "saved_at"):
            text = str(normalized.get(key, "")).strip()
            if not text:
                raise ValueError(f"存档 manifest.{key} 不能为空")
            normalized[key] = text
        players = normalized.get("active_players", [])
        if not isinstance(players, list):
            raise ValueError("存档 manifest.active_players 必须是数组")
        normalized["active_players"] = [
            _safe_component(name, "调查员名") for name in players
        ]
        normalized["format"] = str(
            normalized.get("format", "session_directory")
        ).strip()
        return normalized

    def _next_save_id(self, at: datetime) -> str:
        base = f"save-{at:%Y%m%d-%H%M%S}"
        candidate = base
        counter = 2
        while (self.sessions_dir / candidate).exists():
            candidate = f"{base}-{counter}"
            counter += 1
        return candidate

    def save_session(self, *, label: str = "", close: bool = False) -> dict[str, Any]:
        """Write an immutable active-session snapshot, optionally returning to idle."""

        with self._lock:
            state = self.load_active()
            if state is None:
                raise ValueError("当前没有可保存的活动跑团。")
            if not self.live_path.is_file():
                raise FileNotFoundError(f"实时状态不存在: {self.live_path}")
            manifest = self.load_module_manifest(state.module)
            saved_at = datetime.now().astimezone()
            display_label = str(label or "").strip() or (
                f"{manifest['title']} {saved_at:%Y-%m-%d %H:%M}"
            )
            if len(display_label) > 160:
                raise ValueError("存档名称不能超过 160 个字符")
            save_id = self._next_save_id(saved_at)
            metadata = {
                "schema_version": 1,
                "id": save_id,
                "label": display_label,
                "module": state.module,
                "module_title": manifest["title"],
                "active_players": list(state.active_players),
                "saved_at": saved_at.isoformat(timespec="seconds"),
                "scene": state.scene,
                "format": "session_directory",
            }

            self.sessions_dir.mkdir(parents=True, exist_ok=True)
            temporary = Path(
                tempfile.mkdtemp(prefix=".session-save.", dir=str(self.sessions_dir))
            )
            destination = self.sessions_dir / save_id
            try:
                _atomic_write_json(temporary / "manifest.json", metadata)
                _atomic_write_json(temporary / "context_state.json", state.to_dict())
                _atomic_write_text(
                    temporary / "live.md",
                    self.live_path.read_text(encoding="utf-8"),
                )
                os.replace(temporary, destination)
            finally:
                if temporary.exists():
                    shutil.rmtree(temporary)

            if close:
                self._clear_active(clear_preparation=True)
            result = self._public_save_metadata(metadata)
            result["closed"] = bool(close)
            return result

    def _load_directory_save(
        self, directory: Path
    ) -> tuple[dict[str, Any], ContextState, str]:
        sessions_root = self.sessions_dir.resolve()
        try:
            directory = directory.resolve()
            directory.relative_to(sessions_root)
        except (OSError, ValueError) as exc:
            raise ValueError("存档目录越出 sessions 根目录") from exc
        manifest_path = directory / "manifest.json"
        state_path = directory / "context_state.json"
        live_path = directory / "live.md"
        if not (manifest_path.is_file() and state_path.is_file() and live_path.is_file()):
            raise FileNotFoundError("存档缺少 manifest.json、context_state.json 或 live.md")
        metadata = self._normalize_save_metadata(
            json.loads(manifest_path.read_text(encoding="utf-8"))
        )
        save_id = _safe_component(metadata.get("id", ""), "存档 ID")
        if save_id != directory.name:
            raise ValueError("存档 manifest.id 与目录名不一致")
        state = ContextState.from_dict(
            json.loads(state_path.read_text(encoding="utf-8"))
        )
        live = live_path.read_text(encoding="utf-8")
        self._validate_snapshot(metadata, state, live)
        return metadata, state, live

    def _validate_snapshot(
        self, metadata: dict[str, Any], state: ContextState, live: str
    ) -> None:
        if not self._is_active_state(state):
            raise ValueError("存档缺少有效模组或场景")
        if str(metadata.get("module", "")).strip() != state.module:
            raise ValueError("存档 manifest.module 与状态模组不一致")
        self.load_module_manifest(state.module)
        self.resolve_scene(state.module, state.scene, must_exist=True)
        live_state = infer_state_from_live(live)
        if live_state.module != state.module or live_state.scene != state.scene:
            raise ValueError("存档 live.md 与 context_state.json 的模组/场景不一致")

    def _legacy_saves(self) -> list[tuple[dict[str, Any], Path, Path]]:
        values: list[tuple[dict[str, Any], Path, Path]] = []
        if not self.saves_dir.is_dir():
            return values
        for context_path in sorted(
            self.saves_dir.glob("*.context.json"), key=lambda path: path.name.casefold()
        ):
            base_name = context_path.name[: -len(".context.json")]
            live_path = self.saves_dir / f"{base_name}.md"
            if not live_path.is_file():
                continue
            digest = hashlib.sha256(context_path.name.encode("utf-8")).hexdigest()[:12]
            try:
                state = ContextState.from_dict(
                    json.loads(context_path.read_text(encoding="utf-8"))
                )
            except (ValueError, TypeError, json.JSONDecodeError):
                continue
            try:
                module_title = self.load_module_manifest(state.module)["title"]
            except (FileNotFoundError, ValueError):
                module_title = state.module
            modified = datetime.fromtimestamp(context_path.stat().st_mtime).astimezone()
            metadata = {
                "schema_version": 1,
                "id": f"legacy-{digest}",
                "label": base_name,
                "module": state.module,
                "module_title": module_title,
                "active_players": list(state.active_players),
                "saved_at": modified.isoformat(timespec="seconds"),
                "scene": state.scene,
                "format": "legacy_archive",
            }
            values.append((metadata, context_path, live_path))
        return values

    def list_saves(self) -> dict[str, list[dict[str, Any]]]:
        """Return save metadata without loading story or scene contents."""

        ready: list[dict[str, Any]] = []
        unavailable: list[dict[str, str]] = []
        if self.sessions_dir.is_dir():
            for directory in sorted(
                (
                    path
                    for path in self.sessions_dir.iterdir()
                    if path.is_dir() and not path.name.startswith(".")
                ),
                key=lambda path: path.name.casefold(),
            ):
                try:
                    metadata, _, _ = self._load_directory_save(directory)
                    ready.append(self._public_save_metadata(metadata))
                except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
                    unavailable.append({"id": directory.name, "reason": str(exc)})
        for metadata, _, _ in self._legacy_saves():
            ready.append(self._public_save_metadata(metadata))
        ready.sort(key=lambda item: (item["saved_at"], item["id"]), reverse=True)
        return {"ready": ready, "unavailable": unavailable}

    def _load_save_by_id(
        self, save_id: str
    ) -> tuple[dict[str, Any], ContextState, str]:
        save_id = _safe_component(save_id, "存档 ID")
        sessions_root = self.sessions_dir.resolve()
        directory = (sessions_root / save_id).resolve()
        try:
            directory.relative_to(sessions_root)
        except ValueError as exc:
            raise ValueError("存档目录越出 sessions 根目录") from exc
        if directory.is_dir():
            return self._load_directory_save(directory)
        for metadata, context_path, live_path in self._legacy_saves():
            if metadata["id"] != save_id:
                continue
            state = ContextState.from_dict(
                json.loads(context_path.read_text(encoding="utf-8"))
            )
            live = live_path.read_text(encoding="utf-8")
            self._validate_snapshot(metadata, state, live)
            return metadata, state, live
        raise FileNotFoundError(f"找不到存档: {save_id}")

    def resume_session(
        self,
        save_id: str,
        *,
        dialogue_floor_turn: int = 0,
        dialogue_session_id: str = "",
    ) -> ContextState:
        """Atomically restore a validated snapshot without overwriting an active run."""

        with self._lock:
            active = self.load_active()
            if active:
                raise ValueError(
                    "已有活动跑团，拒绝覆盖；请先保存并关闭或明确结束当前跑团。"
                )
            _, state, live = self._load_save_by_id(save_id)
            floor = max(0, int(dialogue_floor_turn))
            state.dialogue_floor_turn = floor
            state.last_committed_turn = floor
            state.commit_tracking_started = True
            state.dialogue_session_id = str(dialogue_session_id or "").strip()
            return self._write_active(state, live, clear_preparation=True)

    def close_session(self, *, confirm: bool = False) -> dict[str, Any]:
        """Clear active/preparation state without deleting characters or saves."""

        if not confirm:
            raise ValueError("关闭会话会丢弃未存档进度；必须显式传入 confirm=true。")
        with self._lock:
            had_active = self.load_active() is not None
            had_preparation = self.load_preparation() is not None
            self._clear_active(clear_preparation=True)
            return {
                "lifecycle": "idle",
                "cleared_active": had_active,
                "cleared_preparation": had_preparation,
            }
