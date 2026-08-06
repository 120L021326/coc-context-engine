"""Persistent routing state and recoverable scene transitions."""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .model import ContextState
from .routing import normalize_phase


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


class StateStore:
    """Read and atomically update ``coc/saves/context_state.json``."""

    def __init__(self, coc_root: Path):
        self.coc_root = Path(coc_root).expanduser().resolve()
        self.saves_dir = self.coc_root / "saves"
        self.live_path = self.saves_dir / "live.md"
        self.state_path = self.saves_dir / "context_state.json"
        self.journal_path = self.saves_dir / ".context_transition.pending.json"
        self._lock = threading.RLock()

    def _recover_transition(self) -> None:
        if not self.journal_path.exists():
            return
        journal = json.loads(self.journal_path.read_text(encoding="utf-8"))
        _atomic_write_json(self.state_path, journal["state"])
        _atomic_write_text(self.live_path, journal["live"])
        self.journal_path.unlink(missing_ok=True)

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

    def start_session(
        self,
        module: str,
        *,
        active_players: list[str] | None = None,
        dialogue_floor_turn: int = 0,
    ) -> ContextState:
        """Atomically initialize a manifest-backed session without overwriting one."""

        with self._lock:
            self._recover_transition()
            if self.state_path.exists() or self.live_path.exists():
                current = self.load()
                if (
                    current.module
                    and current.scene
                    and not current.scene.startswith("（")
                ):
                    raise ValueError(
                        "已有活动跑团，拒绝覆盖："
                        f"module={current.module!r}, scene={current.scene!r}。"
                        "请先归档或结束当前跑团。"
                    )

            manifest = self.load_module_manifest(module)
            players = [
                _safe_component(name, "调查员名") for name in (active_players or [])
            ]
            floor = max(0, int(dialogue_floor_turn))
            state = ContextState(
                module=manifest["id"],
                scene=manifest["entry_scene"],
                phase="exploration",
                active_players=players,
                dialogue_floor_turn=floor,
                last_committed_turn=floor,
                commit_tracking_started=True,
            ).normalized()
            live = _initial_live_text(state.module, state.scene, state.active_players)
            journal = {"state": state.to_dict(), "live": live}
            _atomic_write_json(self.journal_path, journal)
            _atomic_write_json(self.state_path, journal["state"])
            _atomic_write_text(self.live_path, journal["live"])
            self.journal_path.unlink(missing_ok=True)
            return state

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
            state = self.load()
            if phase is not None:
                state.phase = normalize_phase(phase)
            if active_players is not None:
                state.active_players = list(active_players)
            if active_npcs is not None:
                state.active_npcs = list(active_npcs)
            if rule_bundles is not None:
                state.rule_bundles = list(rule_bundles)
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
            state = self.load()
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
                state.last_committed_turn = last_committed_turn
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
            state = self.load()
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
