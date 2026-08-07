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

from .model import PLAY_MODES, ContextState, PreparationState
from .routing import RULE_FILES, normalize_phase


_MODULE_RE = re.compile(r"^#\s*实时状态（live）·\s*(.+?)\s*$", re.MULTILINE)
_SCENE_RE = re.compile(r"场景指针：([^\r\n]+)")
_LIVE_HEADER_RE = re.compile(
    r"^>\s*最后同步：.*?｜\s*场景指针：[^\r\n]+$", re.MULTILINE
)
_LIVE_LOCATIONS_RE = re.compile(
    r"^## 调查员位置\s*$[\s\S]*?(?=^## |\Z)", re.MULTILINE
)
_MANIFEST_NAME = "manifest.json"


def _initial_live_text(module: str, scene: str, active_players: list[str]) -> str:
    player_rows = [f"| {name} |  |  |  |  |  |" for name in active_players]
    location_rows = [f"| {name} | {scene} |" for name in active_players]
    if not player_rows:
        player_rows = ["|  |  |  |  |  |  |"]
    if not location_rows:
        location_rows = ["|  |  |"]
    return f"""# 实时状态（live）· {module}

> 最后同步：{datetime.now():%Y-%m-%d %H:%M} ｜ 场景指针：{scene}

## 当前场景
- 正在发生：
- 玩家已知线索（可展示）：
- 守秘人未揭示（禁止进入玩家选项）：

## 调查员位置
| 角色 | 当前场景 |
|---|---|
{chr(10).join(location_rows)}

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


def _render_live_locations(player_locations: dict[str, str]) -> str:
    rows = [
        f"| {player} | {scene} |"
        for player, scene in sorted(player_locations.items(), key=lambda item: item[0].casefold())
    ]
    if not rows:
        rows = ["|  |  |"]
    return (
        "## 调查员位置\n"
        "| 角色 | 当前场景 |\n"
        "|---|---|\n"
        + "\n".join(rows)
        + "\n\n"
    )


def _sync_live_routing(content: str, state: ContextState) -> str:
    replacement = (
        f"> 最后同步：{datetime.now():%Y-%m-%d %H:%M} ｜ 场景指针：{state.scene}"
    )
    if _LIVE_HEADER_RE.search(content):
        content = _LIVE_HEADER_RE.sub(replacement, content, count=1)
    else:
        raise ValueError("live.md 缺少可更新的场景指针行")
    locations = _render_live_locations(state.player_locations)
    if _LIVE_LOCATIONS_RE.search(content):
        return _LIVE_LOCATIONS_RE.sub(locations, content, count=1)
    investigator_heading = re.search(r"^## 调查员\s*$", content, re.MULTILINE)
    if investigator_heading:
        return (
            content[: investigator_heading.start()]
            + locations
            + content[investigator_heading.start() :]
        )
    return content.rstrip() + "\n\n" + locations


def _normalize_play_mode(value: str) -> str:
    mode = str(value or "").strip().lower()
    if mode not in PLAY_MODES:
        raise ValueError("play_mode 必须是 solo 或 multiplayer")
    return mode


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
                if active.action_cycle.get("completion_pending"):
                    active.action_cycle["completion_pending"]["requested_turn"] = 0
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
        play_mode: str | None = None,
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
            if play_mode is not None:
                state.play_mode = _normalize_play_mode(play_mode)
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
                play_mode=preparation.play_mode,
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
                    "active": active.context_view(),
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
        play_mode: str = "solo",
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
            mode = _normalize_play_mode(play_mode)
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
                play_mode=mode,
                module=manifest["id"],
                scene=manifest["entry_scene"],
                phase="exploration",
                active_players=players,
                player_locations={
                    player: manifest["entry_scene"] for player in players
                },
                scene_states={
                    manifest["entry_scene"]: {
                        "phase": "exploration",
                        "active_npcs": [],
                        "scene_summary": "",
                    }
                },
                action_cycle={
                    "number": 1,
                    "status": "collecting",
                    "declared_actions": {},
                    "unable_to_act": {},
                    "resolution_committed": False,
                    "completion_pending": {},
                    "last_resolved": {},
                },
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

    def resolve_scene_reference(self, module: str, reference: str) -> str:
        """Resolve an exact filename or an unambiguous human scene alias."""

        reference = _safe_component(reference, "场景引用")
        exact = self.resolve_scene(module, reference, must_exist=False)
        if exact.is_file():
            return exact.name

        def keys(name: str) -> tuple[str, str]:
            stem = Path(name).stem.casefold().strip()
            title = re.sub(r"^\d+\s*[-_.、 ]\s*", "", stem).strip()
            return stem, title

        query_stem, query_title = keys(reference)
        candidates: list[str] = []
        for path in sorted(
            self.guide_dir(module).glob("*.md"), key=lambda item: item.name.casefold()
        ):
            stem, title = keys(path.name)
            if path.name.startswith("00-") or path.name in {"核对笔记.md"}:
                continue
            if (
                query_stem in {stem, title}
                or query_title in {stem, title}
                or (query_title and query_title in title)
            ):
                candidates.append(path.name)
        if len(candidates) == 1:
            return candidates[0]
        if not candidates:
            raise FileNotFoundError(
                f"guide 中找不到场景引用 {reference!r}；请使用当前场景 guide 的出口名称。"
            )
        raise ValueError(
            f"场景引用 {reference!r} 不唯一: " + ", ".join(candidates)
        )

    def set_route(
        self,
        *,
        scene: str | None = None,
        phase: str | None = None,
        active_players: list[str] | None = None,
        active_npcs: list[str] | None = None,
        rule_bundles: list[str] | None = None,
    ) -> ContextState:
        with self._lock:
            state = self.require_active()
            if (
                state.play_mode == "multiplayer"
                and state.action_cycle.get("completion_pending")
                and any(
                    value is not None
                    for value in (
                        scene,
                        phase,
                        active_players,
                        active_npcs,
                        rule_bundles,
                    )
                )
            ):
                raise ValueError(
                    "本轮结算摘要正在等待玩家可见交付；现在只能输出最终回复，不能再修改路由。"
                )
            if (
                state.play_mode == "multiplayer"
                and state.action_cycle.get("status") != "resolving"
                and (phase is not None or active_npcs is not None)
            ):
                raise ValueError(
                    "多人局只有收齐全体动作并 begin_resolution 后，"
                    "才能改变场景阶段或活动 NPC。"
                )
            if active_players is not None:
                if (
                    state.play_mode == "multiplayer"
                    and state.action_cycle.get("status") == "resolving"
                ):
                    raise ValueError("统一结算期间不能更换活动调查员；请先完成当前行动周期。")
                players = [
                    _safe_component(name, "调查员名") for name in active_players
                ]
                missing = [name for name in players if not self.character_exists(name)]
                if missing:
                    raise FileNotFoundError(
                        "调查员角色卡不存在: " + ", ".join(missing)
                    )
                state.active_players = players
                state = state.normalized()

            route_scene = _safe_component(scene, "场景名") if scene is not None else None
            current_scenes = set(state.player_locations.values())
            if route_scene is not None:
                self.resolve_scene(state.module, route_scene, must_exist=True)
                if route_scene not in current_scenes:
                    raise ValueError(
                        f"场景 {route_scene!r} 当前没有活动调查员；请先移动角色。"
                    )
            elif len(current_scenes) == 1:
                route_scene = next(iter(current_scenes))
            elif phase is not None or active_npcs is not None:
                raise ValueError("调查员正在分头行动；更新阶段或 NPC 时必须显式指定 scene。")

            if route_scene is not None and (phase is not None or active_npcs is not None):
                scene_state = dict(state.scene_states.get(route_scene, {}))
                if phase is not None:
                    scene_state["phase"] = normalize_phase(phase)
                if active_npcs is not None:
                    scene_state["active_npcs"] = [
                        _safe_component(name, "NPC 名") for name in active_npcs
                    ]
                state.scene_states[route_scene] = scene_state
                if state.play_mode == "multiplayer":
                    state.action_cycle["resolution_committed"] = False
            if rule_bundles is not None:
                bundles = [str(value).strip() for value in rule_bundles]
                unknown = sorted(set(bundles).difference(RULE_FILES))
                if unknown:
                    raise ValueError("未知规则包: " + ", ".join(unknown))
                state.rule_bundles = bundles
            return self.save(state.normalized())

    @staticmethod
    def _apply_list_delta(current: list[str], add: list[str] | None, remove: list[str] | None) -> list[str]:
        values = set(current)
        values.update(str(item).strip() for item in add or [] if str(item).strip())
        values.difference_update(str(item).strip() for item in remove or [])
        return sorted(values, key=str.casefold)

    def _apply_action_entries(
        self, state: ContextState, actions: list[dict[str, Any]]
    ) -> None:
        if not isinstance(actions, list) or not actions:
            raise ValueError("actions 必须是非空数组。")
        prepared: list[tuple[str, str, str]] = []
        seen: set[str] = set()
        for item in actions:
            if not isinstance(item, dict):
                raise ValueError("actions 的每一项必须是 JSON 对象。")
            name = _safe_component(item.get("character", ""), "调查员名")
            if name in seen:
                raise ValueError(f"同一批动作中重复出现调查员 {name!r}。")
            seen.add(name)
            if name not in state.active_players:
                raise ValueError(f"调查员 {name!r} 不在当前活动队伍中。")
            action = str(item.get("action", "")).strip()
            unable_reason = str(item.get("unable_reason", "")).strip()
            if bool(action) == bool(unable_reason):
                raise ValueError(
                    f"调查员 {name!r} 必须且只能提供 action 或 unable_reason 之一。"
                )
            prepared.append((name, action, unable_reason))

        cycle = state.action_cycle
        for name, action, unable_reason in prepared:
            if unable_reason:
                cycle["declared_actions"].pop(name, None)
                cycle["unable_to_act"][name] = unable_reason
            else:
                cycle["unable_to_act"].pop(name, None)
                cycle["declared_actions"][name] = {
                    "action": action,
                    "scene": state.player_locations.get(name, state.scene),
                }

    @staticmethod
    def _begin_resolution_in_state(state: ContextState) -> None:
        gate = state.action_gate()
        cycle = state.action_cycle
        if gate["missing_players"]:
            raise ValueError(
                "尚未收齐所有能行动角色的动作: "
                + ", ".join(gate["missing_players"])
            )
        by_scene: dict[str, Any] = {}
        for name, value in cycle["declared_actions"].items():
            scene_name = str(
                value.get("scene") or state.player_locations.get(name, state.scene)
            )
            group = by_scene.setdefault(
                scene_name, {"actions": {}, "unable_to_act": {}}
            )
            group["actions"][name] = value["action"]
        for name, unable_reason in cycle["unable_to_act"].items():
            scene_name = state.player_locations.get(name, state.scene)
            group = by_scene.setdefault(
                scene_name, {"actions": {}, "unable_to_act": {}}
            )
            group["unable_to_act"][name] = unable_reason
        cycle["status"] = "resolving"
        cycle["last_resolved"] = {
            "number": cycle["number"],
            "by_scene": {
                scene_name: by_scene[scene_name]
                for scene_name in sorted(by_scene, key=str.casefold)
            },
        }
        cycle["resolution_committed"] = False
        cycle["completion_pending"] = {}

    @staticmethod
    def _stage_completion_in_state(
        state: ContextState, resolution_summary: str, completion_turn: int
    ) -> None:
        cycle = state.action_cycle
        summary = str(resolution_summary or "").strip()
        if not summary:
            raise ValueError(
                "完成周期必须提供将原样展示给玩家的 resolution_summary。"
            )
        if len(summary) > 6_000:
            raise ValueError("resolution_summary 不能超过 6000 个字符。")
        missing_names = [name for name in state.active_players if name not in summary]
        if missing_names:
            raise ValueError(
                "resolution_summary 必须逐一说明所有活动角色的本轮结果: "
                + ", ".join(missing_names)
            )
        cycle["completion_pending"] = {
            "resolution_summary": summary,
            "requested_turn": max(0, int(completion_turn)),
        }

    def update_action_cycle(
        self,
        operation: str,
        *,
        character: str | None = None,
        action: str | None = None,
        reason: str | None = None,
        resolution_summary: str | None = None,
        completion_turn: int = 0,
    ) -> dict[str, Any]:
        """Collect every PC action before opening a shared resolution window."""

        operation = str(operation or "").strip().lower()
        allowed = {
            "declare",
            "mark_unable",
            "withdraw",
            "begin_resolution",
            "complete",
        }
        if operation not in allowed:
            raise ValueError("未知行动周期操作: " + operation)
        with self._lock:
            state = self.require_active()
            if state.play_mode != "multiplayer":
                raise ValueError("行动周期门禁只在 multiplayer 模式启用。")
            cycle = state.action_cycle
            status = str(cycle.get("status", "collecting"))

            if operation in {"declare", "mark_unable", "withdraw"}:
                if status != "collecting":
                    raise ValueError("当前正在统一结算，不能再修改本周期动作。")
                name = _safe_component(character or "", "调查员名")
                if name not in state.active_players:
                    raise ValueError(f"调查员 {name!r} 不在当前活动队伍中。")
                if operation == "declare":
                    action_text = str(action or "").strip()
                    if not action_text:
                        raise ValueError("declare 操作必须提供非空 action。")
                    cycle["unable_to_act"].pop(name, None)
                    cycle["declared_actions"][name] = {
                        "action": action_text,
                        "scene": state.player_locations.get(name, state.scene),
                    }
                elif operation == "mark_unable":
                    reason_text = str(reason or "").strip()
                    if not reason_text:
                        raise ValueError("mark_unable 必须说明规则性原因。")
                    cycle["declared_actions"].pop(name, None)
                    cycle["unable_to_act"][name] = reason_text
                else:
                    cycle["declared_actions"].pop(name, None)
                    cycle["unable_to_act"].pop(name, None)

            elif operation == "begin_resolution":
                if status != "collecting":
                    raise ValueError("当前行动周期已经进入统一结算。")
                self._begin_resolution_in_state(state)

            elif operation == "complete":
                if status != "resolving":
                    raise ValueError("尚未进入统一结算，不能完成行动周期。")
                summary = str(resolution_summary or "").strip()
                pending = cycle.get("completion_pending", {})
                if pending:
                    if (
                        pending.get("resolution_summary") != summary
                        or int(pending.get("requested_turn", 0))
                        != max(0, int(completion_turn))
                    ):
                        raise ValueError(
                            "本周期已等待交付另一份结算摘要；不得重复完成或改写结果。"
                        )
                elif not cycle.get("resolution_committed", False):
                    raise ValueError(
                        "begin_resolution 后尚未调用 coc_context_commit 提交结算状态。"
                    )
                self._stage_completion_in_state(
                    state, resolution_summary or "", completion_turn
                )

            state = self.save(state.normalized())
            return {
                "operation": operation,
                "action_gate": state.action_gate(),
                "scene_groups": state.scene_groups(),
            }

    def submit_actions(
        self,
        actions: list[dict[str, Any]],
        *,
        auto_begin_resolution: bool = True,
    ) -> dict[str, Any]:
        """Register one message's PC actions atomically and begin when ready."""

        with self._lock:
            state = self.require_active()
            if state.play_mode != "multiplayer":
                raise ValueError("批量行动登记只在 multiplayer 模式启用。")
            if state.action_cycle.get("status") != "collecting":
                raise ValueError(
                    "当前周期已进入统一结算；不要重复登记当前玩家输入。"
                )
            self._apply_action_entries(state, actions)
            gate = state.action_gate()
            began = bool(auto_begin_resolution and not gate["missing_players"])
            if began:
                self._begin_resolution_in_state(state)
            state = self.save(state.normalized())
            gate = state.action_gate()
            return {
                "cycle": gate["number"],
                "status": gate["status"],
                "missing_players": gate["missing_players"],
                "began_resolution": began,
                "by_scene": gate["last_resolved"].get("by_scene", {})
                if began
                else {},
                "next_step": (
                    "CALL_COC_CONTEXT_RESOLVE_CYCLE"
                    if began
                    else "STOP_AND_ASK_MISSING_PLAYERS"
                ),
            }

    def finalize_action_cycle_delivery(
        self, delivered_text: str, *, delivered_turn: int = 0
    ) -> bool:
        """Advance only after the staged resolution was visible to players."""

        delivered = " ".join(str(delivered_text or "").split())
        if not delivered:
            return False
        with self._lock:
            state = self.load_active()
            if state is None or state.play_mode != "multiplayer":
                return False
            cycle = state.action_cycle
            if cycle.get("status") != "resolving":
                return False
            pending = cycle.get("completion_pending", {})
            if not isinstance(pending, dict) or not pending:
                return False
            requested_turn = max(0, int(pending.get("requested_turn", 0)))
            delivered_turn = max(0, int(delivered_turn))
            if requested_turn and delivered_turn != requested_turn:
                return False
            summary = " ".join(
                str(pending.get("resolution_summary", "")).split()
            )
            if not summary or summary not in delivered:
                return False

            batch = dict(cycle.get("last_resolved", {}))
            batch["resolution_summary"] = str(
                pending.get("resolution_summary", "")
            ).strip()
            batch["delivered_turn"] = delivered_turn
            cycle["number"] = int(cycle.get("number", 1)) + 1
            cycle["status"] = "collecting"
            cycle["declared_actions"] = {}
            cycle["unable_to_act"] = {}
            cycle["resolution_committed"] = False
            cycle["completion_pending"] = {}
            cycle["last_resolved"] = batch
            self.save(state.normalized())
            return True

    def _persist_active_state(
        self,
        state: ContextState,
        *,
        sync_routing: bool = False,
        sync_facts: bool = False,
    ) -> ContextState:
        state = state.normalized()
        if not self.live_path.exists():
            return self.save(state)
        live = self.live_path.read_text(encoding="utf-8")
        if sync_routing:
            live = _sync_live_routing(live, state)
        if sync_facts:
            live = _replace_live_section_value(
                live, "玩家已知线索（可展示）", state.known_clues
            )
            live = _replace_live_section_value(
                live, "守秘人未揭示（禁止进入玩家选项）", state.unrevealed
            )
        return self._write_active(state, live)

    def _move_players_in_state(
        self,
        state: ContextState,
        players: list[str],
        next_scene: str,
        *,
        expected_scene: str | None = None,
        scene_summaries: dict[str, str] | None = None,
        phase: str | None = None,
        dialogue_floor_turn: int | None = None,
    ) -> ContextState:
        if not isinstance(players, list):
            raise ValueError("players 必须是调查员名称数组。")
        moved = sorted(
            {_safe_component(name, "调查员名") for name in players},
            key=str.casefold,
        )
        if not moved:
            raise ValueError("至少需要指定一名要移动的调查员。")
        unknown = [name for name in moved if name not in state.active_players]
        if unknown:
            raise ValueError("调查员不在当前活动队伍中: " + ", ".join(unknown))
        destination = self.resolve_scene_reference(state.module, next_scene)
        expected = (
            self.resolve_scene_reference(state.module, expected_scene)
            if expected_scene is not None
            else None
        )
        if expected is not None:
            mismatched = [
                name
                for name in moved
                if state.player_locations.get(name, state.scene) != expected
            ]
            if mismatched:
                raise ValueError("角色场景指针已变化，未移动: " + ", ".join(mismatched))

        old_scenes = {state.player_locations.get(name, state.scene) for name in moved}
        for name in moved:
            state.player_locations[name] = destination

        destination_state = dict(state.scene_states.get(destination, {}))
        if phase is not None:
            destination_state["phase"] = normalize_phase(phase)
        else:
            destination_state.setdefault("phase", "exploration")
        destination_state.setdefault("active_npcs", [])
        destination_state.setdefault("scene_summary", "")
        state.scene_states[destination] = destination_state

        summaries = scene_summaries if isinstance(scene_summaries, dict) else {}
        for old_scene in old_scenes:
            if old_scene == destination:
                continue
            still_present = any(
                state.player_locations.get(name) == old_scene
                for name in state.active_players
            )
            if still_present:
                continue
            old_state = state.scene_states.get(old_scene, {})
            summary = str(
                summaries.get(old_scene)
                or (
                    old_state.get("scene_summary", "")
                    if isinstance(old_state, dict)
                    else ""
                )
            ).strip()
            if summary:
                state.scene_history[old_scene] = summary
            state.scene_states.pop(old_scene, None)

        if set(moved) == set(state.active_players):
            state.rule_bundles = []
            if dialogue_floor_turn is None:
                dialogue_floor_turn = state.last_committed_turn
            state.dialogue_floor_turn = max(0, int(dialogue_floor_turn))
            state.last_committed_turn = max(
                state.last_committed_turn, state.dialogue_floor_turn
            )
        return state.normalized()

    def move_players(
        self,
        players: list[str],
        next_scene: str,
        *,
        expected_scene: str | None = None,
        scene_summaries: dict[str, str] | None = None,
        phase: str | None = None,
        dialogue_floor_turn: int | None = None,
    ) -> ContextState:
        """Move any subset of investigators while retaining every active scene."""

        with self._lock:
            state = self.require_active()
            if (
                state.play_mode == "multiplayer"
                and state.action_cycle.get("completion_pending")
            ):
                raise ValueError(
                    "本轮结算摘要正在等待玩家可见交付；现在只能输出最终回复，不能再移动角色。"
                )
            if (
                state.play_mode == "multiplayer"
                and state.action_cycle.get("status") != "resolving"
            ):
                raise ValueError(
                    "多人局只有收齐全体动作并 begin_resolution 后才能移动角色或推进场景。"
                )
            state = self._move_players_in_state(
                state,
                players,
                next_scene,
                expected_scene=expected_scene,
                scene_summaries=scene_summaries,
                phase=phase,
                dialogue_floor_turn=dialogue_floor_turn,
            )
            if state.play_mode == "multiplayer":
                state.action_cycle["resolution_committed"] = False
            return self._persist_active_state(state, sync_routing=True)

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
        scene_summaries: dict[str, str] | None = None,
        character_states: dict[str, Any] | None = None,
        last_committed_turn: int | None = None,
    ) -> ContextState:
        with self._lock:
            state = self.require_active()
            if (
                state.play_mode == "multiplayer"
                and state.action_cycle.get("completion_pending")
            ):
                raise ValueError(
                    "本轮结算摘要正在等待玩家可见交付；现在只能输出最终回复，不能再次提交。"
                )
            fact_change_requested = any(
                value is not None and value != [] and value != {}
                for value in (
                    known_clues_add,
                    known_clues_remove,
                    unrevealed_add,
                    unrevealed_remove,
                    pending_add,
                    pending_remove,
                    scene_summary,
                    scene_summaries,
                    character_states,
                )
            )
            if (
                state.play_mode == "multiplayer"
                and state.action_cycle.get("status") != "resolving"
                and fact_change_requested
            ):
                raise ValueError(
                    "多人局尚未进入统一结算；collecting 阶段只能登记动作或提交对话游标，"
                    "不能提交会推进世界的事实变化。"
                )
            state = self._apply_commit_to_state(
                state,
                known_clues_add=known_clues_add,
                known_clues_remove=known_clues_remove,
                unrevealed_add=unrevealed_add,
                unrevealed_remove=unrevealed_remove,
                pending_add=pending_add,
                pending_remove=pending_remove,
                scene_summary=scene_summary,
                scene_summaries=scene_summaries,
                character_states=character_states,
                last_committed_turn=last_committed_turn,
            )
            return self._persist_active_state(state, sync_facts=True)

    def _apply_commit_to_state(
        self,
        state: ContextState,
        *,
        known_clues_add: list[str] | None = None,
        known_clues_remove: list[str] | None = None,
        unrevealed_add: list[str] | None = None,
        unrevealed_remove: list[str] | None = None,
        pending_add: list[str] | None = None,
        pending_remove: list[str] | None = None,
        scene_summary: str | None = None,
        scene_summaries: dict[str, str] | None = None,
        character_states: dict[str, Any] | None = None,
        last_committed_turn: int | None = None,
    ) -> ContextState:
        """Apply durable facts to an in-memory state without writing files."""

        state.known_clues = self._apply_list_delta(
            state.known_clues, known_clues_add, known_clues_remove
        )
        state.unrevealed = self._apply_list_delta(
            state.unrevealed, unrevealed_add, unrevealed_remove
        )
        state.pending = self._apply_list_delta(
            state.pending, pending_add, pending_remove
        )
        if scene_summary is not None:
            state.scene_summary = scene_summary
            primary_state = dict(state.scene_states.get(state.scene, {}))
            primary_state["scene_summary"] = str(scene_summary).strip()
            state.scene_states[state.scene] = primary_state
        if scene_summaries is not None:
            if not isinstance(scene_summaries, dict):
                raise ValueError("scene_summaries 必须是 JSON 对象")
            current_scenes = set(state.player_locations.values())
            unknown_scenes = sorted(set(scene_summaries).difference(current_scenes))
            if unknown_scenes:
                raise ValueError(
                    "不能提交无人所在场景的摘要: "
                    + ", ".join(unknown_scenes)
                )
            for scene_name, summary in scene_summaries.items():
                scene_state = dict(state.scene_states.get(scene_name, {}))
                scene_state["scene_summary"] = str(summary).strip()
                state.scene_states[scene_name] = scene_state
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
        if (
            state.play_mode == "multiplayer"
            and state.action_cycle.get("status") == "resolving"
        ):
            state.action_cycle["resolution_committed"] = True
        return state.normalized()

    def resolve_action_cycle(
        self,
        *,
        resolution_summary: str,
        actions: list[dict[str, Any]] | None = None,
        movements: list[dict[str, Any]] | None = None,
        route_updates: list[dict[str, Any]] | None = None,
        commit: dict[str, Any] | None = None,
        completion_turn: int = 0,
    ) -> dict[str, Any]:
        """Atomically collect (optionally), resolve, commit, move, and stage delivery."""

        with self._lock:
            state = self.require_active()
            if state.play_mode != "multiplayer":
                raise ValueError("原子行动周期结算只在 multiplayer 模式启用。")
            cycle = state.action_cycle
            if cycle.get("completion_pending"):
                raise ValueError(
                    "本轮已经等待玩家可见交付；停止调用工具并输出 required_delivery。"
                )
            status = str(cycle.get("status", "collecting"))
            if status == "collecting":
                if not actions:
                    raise ValueError(
                        "当前仍在 collecting；请提供能补齐全体角色的 actions，"
                        "或先调用 coc_context_submit_actions。"
                    )
                self._apply_action_entries(state, actions)
                self._begin_resolution_in_state(state)
            elif actions:
                raise ValueError("当前已经 resolving；不得重复提交 actions。")

            pre_movement_scenes = set(state.player_locations.values())
            if movements is not None and not isinstance(movements, list):
                raise ValueError("movements 必须是 JSON 数组。")
            seen_movers: set[str] = set()
            for movement in movements or []:
                if not isinstance(movement, dict):
                    raise ValueError("movements 的每一项必须是 JSON 对象。")
                players = movement.get("players", [])
                if not isinstance(players, list):
                    raise ValueError("movement.players 必须是调查员名称数组。")
                duplicates = seen_movers.intersection(str(name) for name in players)
                if duplicates:
                    raise ValueError(
                        "同一原子结算中角色不能移动两次: "
                        + ", ".join(sorted(duplicates, key=str.casefold))
                    )
                seen_movers.update(str(name) for name in players)
                state = self._move_players_in_state(
                    state,
                    players,
                    movement.get("next_scene", ""),
                    expected_scene=movement.get("expected_scene"),
                    scene_summaries=movement.get("scene_summaries"),
                    phase=movement.get("phase"),
                    dialogue_floor_turn=completion_turn,
                )

            if route_updates is not None and not isinstance(route_updates, list):
                raise ValueError("route_updates 必须是 JSON 数组。")
            for update in route_updates or []:
                if not isinstance(update, dict):
                    raise ValueError("route_updates 的每一项必须是 JSON 对象。")
                scene_ref = update.get("scene")
                if not scene_ref:
                    if len(state.scene_groups()) != 1:
                        raise ValueError("分头行动时 route_updates 必须指定 scene。")
                    scene_name = next(iter(state.scene_groups()))
                else:
                    scene_name = self.resolve_scene_reference(
                        state.module, str(scene_ref)
                    )
                if scene_name not in set(state.player_locations.values()):
                    raise ValueError(f"场景 {scene_name!r} 当前没有活动调查员。")
                scene_state = dict(state.scene_states.get(scene_name, {}))
                if "phase" in update:
                    scene_state["phase"] = normalize_phase(update["phase"])
                if "active_npcs" in update:
                    scene_state["active_npcs"] = [
                        _safe_component(name, "NPC 名")
                        for name in update.get("active_npcs", [])
                    ]
                state.scene_states[scene_name] = scene_state
                state = state.normalized()

            commit_args = dict(commit or {})
            allowed_commit = {
                "known_clues_add",
                "known_clues_remove",
                "unrevealed_add",
                "unrevealed_remove",
                "pending_add",
                "pending_remove",
                "scene_summary",
                "scene_summaries",
                "character_states",
            }
            unknown_commit = sorted(set(commit_args).difference(allowed_commit))
            if unknown_commit:
                raise ValueError(
                    "commit 包含未知字段: " + ", ".join(unknown_commit)
                )
            raw_summaries = commit_args.pop("scene_summaries", None)
            if raw_summaries is not None:
                if not isinstance(raw_summaries, dict):
                    raise ValueError("scene_summaries 必须是 JSON 对象")
                resolved_summaries: dict[str, Any] = {}
                for scene_ref, summary in raw_summaries.items():
                    scene_name = self.resolve_scene_reference(
                        state.module, str(scene_ref)
                    )
                    if scene_name in resolved_summaries:
                        raise ValueError(
                            f"scene_summaries 重复引用同一场景: {scene_name}"
                        )
                    resolved_summaries[scene_name] = summary

                current_scenes = set(state.player_locations.values())
                cycle_scenes = pre_movement_scenes | current_scenes
                unrelated = sorted(
                    set(resolved_summaries).difference(cycle_scenes),
                    key=str.casefold,
                )
                if unrelated:
                    raise ValueError(
                        "不能提交本次行动周期之外场景的摘要: "
                        + ", ".join(unrelated)
                    )
                for scene_name, summary in resolved_summaries.items():
                    summary_text = str(summary).strip()
                    if scene_name in current_scenes:
                        scene_state = dict(state.scene_states.get(scene_name, {}))
                        scene_state["scene_summary"] = summary_text
                        state.scene_states[scene_name] = scene_state
                    elif summary_text:
                        # The last investigator left during this same atomic
                        # transaction. Preserve the final summary as history
                        # instead of rejecting it as a non-live scene.
                        state.scene_history[scene_name] = summary_text
            commit_args["last_committed_turn"] = max(0, int(completion_turn))
            state = self._apply_commit_to_state(state, **commit_args)
            self._stage_completion_in_state(
                state, resolution_summary, completion_turn
            )
            state = self._persist_active_state(
                state, sync_routing=bool(movements), sync_facts=True
            )
            gate = state.action_gate()
            return {
                "cycle": gate["number"],
                "status": gate["status"],
                "completion_pending": gate["completion_pending"],
                "required_delivery": gate["required_delivery"],
                "player_locations": dict(state.player_locations),
                "next_step": "STOP_TOOLS_AND_OUTPUT_REQUIRED_DELIVERY_VERBATIM",
            }

    def transition_scene(
        self,
        next_scene: str,
        *,
        expected_scene: str | None = None,
        scene_summary: str | None = None,
        phase: str = "exploration",
        dialogue_floor_turn: int | None = None,
    ) -> ContextState:
        """Move the whole, currently co-located party to a new guide scene."""

        with self._lock:
            state = self.require_active()
            current_scenes = set(state.player_locations.values())
            if len(current_scenes) != 1:
                raise ValueError(
                    "调查员正在分头行动；请使用 coc_context_move_players 分组移动。"
                )
            previous_scene = next(iter(current_scenes))
            if expected_scene is not None and previous_scene != expected_scene:
                raise ValueError(
                    f"场景指针已变化；期望 {expected_scene!r}，实际 {previous_scene!r}"
                )
            summaries = (
                {previous_scene: str(scene_summary).strip()}
                if scene_summary is not None and str(scene_summary).strip()
                else None
            )
            return self.move_players(
                state.active_players,
                next_scene,
                expected_scene=previous_scene,
                scene_summaries=summaries,
                phase=phase,
                dialogue_floor_turn=dialogue_floor_turn,
            )

    @staticmethod
    def _public_save_metadata(value: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": value["id"],
            "label": value["label"],
            "module": value["module"],
            "module_title": value["module_title"],
            "active_players": list(value.get("active_players", [])),
            "play_mode": value.get("play_mode", "solo"),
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
        normalized["play_mode"] = _normalize_play_mode(
            normalized.get("play_mode", "solo")
        )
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
            if (
                state.play_mode == "multiplayer"
                and state.action_cycle.get("completion_pending")
            ):
                raise ValueError(
                    "本轮结算摘要尚未向玩家交付；先输出 required_delivery，确认换轮后再存档。"
                )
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
                "play_mode": state.play_mode,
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
        if str(metadata.get("play_mode", "solo")).strip() != state.play_mode:
            raise ValueError("存档 manifest.play_mode 与状态模式不一致")
        self.load_module_manifest(state.module)
        for scene_name in sorted(
            set(state.player_locations.values()) or {state.scene}, key=str.casefold
        ):
            self.resolve_scene(state.module, scene_name, must_exist=True)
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
                "play_mode": state.play_mode,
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
