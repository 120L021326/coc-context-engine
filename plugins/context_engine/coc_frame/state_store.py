"""Atomic persistence and the four v2 context-engine operations."""

from __future__ import annotations

import json
import os
import random
import re
import shutil
import tempfile
import threading
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

from .model import BEAT_KINDS, ContextState, PHASES, PreparationState, phase, unique


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _component(value: Any, label: str) -> str:
    name = str(value or "").strip()
    if not name or name in {".", ".."} or Path(name).name != name or "/" in name or "\\" in name:
        raise ValueError(f"{label} 必须是单一路径名称")
    return name


def _values(value: Any, label: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{label} 必须是数组")
    return unique([str(item) for item in value])


def _roll(expr: str, *, target: int | None, difficulty: str, bonus: int, penalty: int) -> dict[str, Any]:
    """Small self-contained dice evaluator; its result is persisted before narration."""
    compact = str(expr).lower().replace(" ", "")
    if not re.fullmatch(r"\d*d\d+(?:[+-]\d+)?", compact):
        raise ValueError("骰子表达式只支持 NdM 与可选整数修正")
    match = re.fullmatch(r"(\d*)d(\d+)([+-]\d+)?", compact)
    count, sides, modifier = int(match.group(1) or 1), int(match.group(2)), int(match.group(3) or 0)  # type: ignore[union-attr]
    if not 1 <= count <= 100 or not 1 <= sides <= 10000:
        raise ValueError("骰子数量或面数超出安全范围")
    if bonus < 0 or penalty < 0:
        raise ValueError("奖惩骰不能为负数")
    bonus, penalty = max(bonus - penalty, 0), max(penalty - bonus, 0)
    if bonus or penalty:
        if (count, sides, modifier) != (1, 100, 0):
            raise ValueError("奖惩骰仅适用于无修正的 1d100")
        ones = random.randint(0, 9)
        tens = [random.randint(0, 9) for _ in range(1 + bonus + penalty)]
        candidates = [ten * 10 + ones or 100 for ten in tens]
        total = min(candidates) if bonus else max(candidates)
        detail: dict[str, Any] = {"ones": ones, "tens": tens, "candidates": candidates}
    else:
        rolls = [random.randint(1, sides) for _ in range(count)]
        total = sum(rolls) + modifier
        detail = {"rolls": rolls, "modifier": modifier}
    result: dict[str, Any] = {"expression": compact, "total": total, "detail": detail}
    if target is not None:
        if (count, sides, modifier) != (1, 100, 0):
            raise ValueError("带目标值的 CoC 检定必须使用 1d100")
        if not 1 <= int(target) <= 100 or difficulty not in {"normal", "hard", "extreme"}:
            raise ValueError("目标值或难度无效")
        target = int(target)
        threshold = target // {"normal": 1, "hard": 2, "extreme": 5}[difficulty]
        level = "fumble" if total == 100 or (total >= 96 and target < 50) else "critical" if total == 1 else "extreme" if total <= target // 5 else "hard" if total <= target // 2 else "success" if total <= target else "fail"
        result.update({"target": target, "difficulty": difficulty, "level": level, "passed": level not in {"fumble", "fail"} and total <= threshold})
    return result


class StateStore:
    """v2 state store. It never reads or writes the retired live.md mirror."""

    def __init__(self, coc_root: Path):
        self.coc_root = Path(coc_root).resolve()
        self.saves_dir = self.coc_root / "saves"
        self.state_path = self.saves_dir / "context_state.json"
        self.preparation_path = self.saves_dir / "preparation_state.json"
        self.sessions_dir = self.saves_dir / "sessions"
        self._lock = threading.RLock()

    def guide_dir(self, module: str) -> Path:
        return self.coc_root / "build" / "guides" / _component(module, "模组")

    def load_manifest(self, module: str) -> dict[str, Any]:
        path = self.guide_dir(module) / "manifest.json"
        if not path.is_file():
            raise FileNotFoundError(f"模组缺少 manifest.json: {module}")
        value = json.loads(path.read_text(encoding="utf-8"))
        if value.get("schema_version") != 1 or not str(value.get("entry_scene", "")).strip():
            raise ValueError(f"模组 manifest 无效: {module}")
        self.resolve_scene(module, str(value["entry_scene"]), must_exist=True)
        return value

    def resolve_scene(self, module: str, scene: str, *, must_exist: bool = True) -> Path:
        guide = self.guide_dir(module).resolve()
        path = (guide / _component(scene, "场景")).resolve()
        try:
            path.relative_to(guide)
        except ValueError as exc:
            raise ValueError("场景超出 guide 目录") from exc
        if must_exist and not path.is_file():
            raise FileNotFoundError(f"找不到场景 guide: {scene}")
        return path

    def character_core_path(self, name: str) -> Path:
        name = _component(name, "角色")
        # v2 preserves the project's existing one-file character cards while
        # also accepting the newer directory/core.md layout.
        flat = self.saves_dir / "characters" / f"{name}.md"
        return flat if flat.is_file() else self.saves_dir / "characters" / name / "core.md"

    def character_state_path(self, name: str) -> Path:
        return self.saves_dir / "characters" / _component(name, "角色") / "state.json"

    def load_active(self) -> ContextState | None:
        if not self.state_path.is_file():
            return None
        return ContextState.from_dict(json.loads(self.state_path.read_text(encoding="utf-8")))

    def require_active(self) -> ContextState:
        state = self.load_active()
        if state is None:
            raise ValueError("当前没有活动跑团")
        return state

    def save(self, state: ContextState) -> ContextState:
        state = state.normalized()
        _write_json(self.state_path, state.to_dict())
        return state

    def load_preparation(self) -> PreparationState | None:
        if not self.preparation_path.is_file():
            return None
        return PreparationState.from_dict(json.loads(self.preparation_path.read_text(encoding="utf-8")))

    def _save_preparation(self, preparation: PreparationState) -> PreparationState:
        _write_json(self.preparation_path, preparation.to_dict())
        return preparation

    def bind_dialogue_session(self, session_id: str) -> None:
        with self._lock:
            active = self.load_active()
            if active:
                if active.dialogue["session_id"] != session_id:
                    active.dialogue = {"session_id": session_id, "floor_turn": 0, "committed_turn": 0}
                    self.save(active)
                return
            preparation = self.load_preparation()
            if preparation and preparation.dialogue["session_id"] != session_id:
                preparation.dialogue = {"session_id": session_id, "floor_turn": 0, "committed_turn": 0}
                self._save_preparation(preparation)

    def catalog(self, kinds: list[str]) -> dict[str, Any]:
        kinds = _values(kinds, "kinds") or ["modules", "characters", "saves"]
        unknown = set(kinds).difference({"modules", "characters", "saves"})
        if unknown:
            raise ValueError("未知目录类型: " + ", ".join(sorted(unknown)))
        result: dict[str, Any] = {}
        if "modules" in kinds:
            modules = []
            base = self.coc_root / "build" / "guides"
            for guide in sorted(base.iterdir() if base.is_dir() else [], key=lambda item: item.name.casefold()):
                if not guide.is_dir():
                    continue
                try:
                    manifest = self.load_manifest(guide.name)
                    modules.append({"id": guide.name, "title": manifest.get("title", guide.name), "player_summary": manifest.get("player_summary", "")})
                except (ValueError, FileNotFoundError, json.JSONDecodeError):
                    continue
            result["modules"] = modules
        if "characters" in kinds:
            base = self.saves_dir / "characters"
            characters: list[dict[str, Any]] = []
            for path in sorted(base.iterdir() if base.is_dir() else [], key=lambda item: item.name.casefold()):
                if path.is_file() and path.suffix.lower() == ".md":
                    characters.append({"name": path.stem, "has_core": True})
                elif path.is_dir():
                    characters.append({"name": path.name, "has_core": (path / "core.md").is_file()})
            result["characters"] = characters
        if "saves" in kinds:
            saves = []
            for path in sorted(self.sessions_dir.iterdir() if self.sessions_dir.is_dir() else [], key=lambda item: item.name, reverse=True):
                try:
                    metadata = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
                    state = ContextState.from_dict(json.loads((path / "context_state.json").read_text(encoding="utf-8")))
                    saves.append({"id": metadata["id"], "label": metadata["label"], "module": state.module, "characters": state.characters, "saved_at": metadata["saved_at"]})
                except (FileNotFoundError, KeyError, ValueError, json.JSONDecodeError):
                    continue
            result["saves"] = saves
        return result

    def setup(self, *, module: str | None = None, characters: list[str] | None = None, character_creation: bool | None = None, character_draft: dict[str, Any] | None = None, start: bool = False, dialogue_turn: int = 0, dialogue_session_id: str = "") -> dict[str, Any]:
        with self._lock:
            if self.load_active() is not None:
                raise ValueError("已有活动跑团；请先保存并 discard，或 resume 存档")
            prep = self.load_preparation() or PreparationState()
            if module is not None:
                self.load_manifest(_component(module, "模组"))
                prep.module = str(module).strip()
            if characters is not None:
                names = [_component(name, "角色") for name in _values(characters, "characters")]
                for name in names:
                    if not self.character_core_path(name).is_file():
                        raise FileNotFoundError(f"角色缺少 core.md: {name}")
                prep.characters = names
            if character_creation is not None:
                prep.character_creation = bool(character_creation)
            if character_draft is not None:
                prep.character_draft = dict(character_draft)
            prep.dialogue = {"session_id": dialogue_session_id, "floor_turn": dialogue_turn, "committed_turn": dialogue_turn}
            prep.normalized()
            if not start:
                self._save_preparation(prep)
                return {"lifecycle": "preparing", "missing": prep.missing, "preparation": prep.to_dict()}
            if prep.missing:
                raise ValueError("无法开局，仍缺少: " + ", ".join(prep.missing))
            manifest = self.load_manifest(prep.module)
            entry = str(manifest["entry_scene"])
            character_states: dict[str, Any] = {}
            for name in prep.characters:
                path = self.character_state_path(name)
                if path.is_file():
                    try: character_states[name] = json.loads(path.read_text(encoding="utf-8"))
                    except json.JSONDecodeError: character_states[name] = {}
            state = ContextState(module=prep.module, characters=prep.characters, locations={name: entry for name in prep.characters}, scenes={entry: {"phase": "exploration", "npcs": [], "summary": "", "rules": []}}, character_states=character_states, dialogue=prep.dialogue)
            self.save(state)
            self.preparation_path.unlink(missing_ok=True)
            return {"lifecycle": "active", "state": state.to_dict()}

    def _validate_actions(self, state: ContextState, actions: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
        declared: dict[str, dict[str, str]] = {}
        for raw in actions:
            if not isinstance(raw, dict): raise ValueError("actions 每项必须是对象")
            character = _component(raw.get("character"), "角色")
            if character not in state.characters: raise ValueError(f"不是活动角色: {character}")
            intent, unable = str(raw.get("intent", "")).strip(), str(raw.get("unable_reason", "")).strip()
            if bool(intent) == bool(unable): raise ValueError("每名角色必须提供 intent 或 unable_reason 之一")
            if character in declared: raise ValueError(f"动作重复: {character}")
            declared[character] = {"intent": intent, "unable_reason": unable, "spoken": str(raw.get("spoken", "")).strip()}
        return declared

    def _validate_checks(self, checks: list[dict[str, Any]], previous: dict[str, Any]) -> dict[str, Any]:
        merged = dict(previous)
        for raw in checks:
            if not isinstance(raw, dict): raise ValueError("checks 每项必须是对象")
            check_id = _component(raw.get("id"), "check ID")
            if check_id in merged: continue
            result = _roll(str(raw.get("dice", "")), target=raw.get("target"), difficulty=str(raw.get("difficulty", "normal")), bonus=int(raw.get("bonus", 0) or 0), penalty=int(raw.get("penalty", 0) or 0))
            result["hidden"] = bool(raw.get("hidden", False))
            merged[check_id] = result
        return merged

    def _apply_resolution(self, state: ContextState, resolution: dict[str, Any], *, affected: list[str], dialogue_turn: int) -> ContextState:
        if not isinstance(resolution, dict): raise ValueError("resolution 必须是对象")
        trial = deepcopy(state)
        outcomes = resolution.get("outcomes", {})
        if not isinstance(outcomes, dict): raise ValueError("resolution.outcomes 必须是对象")
        for character in outcomes:
            if character not in affected: raise ValueError(f"结果包含未参与角色: {character}")
        facts = resolution.get("facts", {})
        if facts:
            if not isinstance(facts, dict): raise ValueError("resolution.facts 必须是对象")
            for key in ("known_clues", "unrevealed", "pending"):
                change = facts.get(key, {})
                if not change: continue
                if not isinstance(change, dict): raise ValueError(f"facts.{key} 必须是对象")
                current = set(trial.facts[key]); current.update(_values(change.get("add", []), f"facts.{key}.add")); current.difference_update(_values(change.get("remove", []), f"facts.{key}.remove")); trial.facts[key] = sorted(current, key=str.casefold)
        changes = resolution.get("character_states", {})
        if changes:
            if not isinstance(changes, dict): raise ValueError("character_states 必须是对象")
            if not set(changes).issubset(set(trial.characters)): raise ValueError("character_states 包含未知角色")
            trial.character_states.update(changes)
        before_scenes = set(trial.locations.values())
        moves = resolution.get("moves", [])
        if moves:
            if not isinstance(moves, list): raise ValueError("moves 必须是数组")
            moved: set[str] = set()
            for move in moves:
                if not isinstance(move, dict): raise ValueError("moves 每项必须是对象")
                character, scene = _component(move.get("character"), "移动角色"), _component(move.get("scene"), "目标场景")
                if character not in affected or character in moved: raise ValueError("移动必须且只能涉及本次参与角色")
                self.resolve_scene(trial.module, scene, must_exist=True); moved.add(character); trial.locations[character] = scene
                trial.scenes.setdefault(scene, {"phase": "exploration", "npcs": [], "summary": "", "rules": []})
        scene_updates = resolution.get("scenes", {})
        if scene_updates:
            if not isinstance(scene_updates, dict): raise ValueError("scenes 必须是对象")
            eligible = before_scenes | set(trial.locations.values())
            for name, update in scene_updates.items():
                scene = _component(name, "场景")
                if scene not in eligible or not isinstance(update, dict): raise ValueError("场景更新无效")
                current = trial.scenes.setdefault(scene, {"phase": "exploration", "npcs": [], "summary": "", "rules": []})
                if "phase" in update: current["phase"] = phase(update["phase"])
                if "npcs" in update: current["npcs"] = _values(update["npcs"], "场景 NPC")
                if "rules" in update: current["rules"] = _values(update["rules"], "场景规则")
                if "summary" in update: current["summary"] = str(update["summary"]).strip()
        occupied = set(trial.locations.values())
        for scene in list(trial.scenes):
            if scene not in occupied:
                summary = trial.scenes[scene].get("summary", "")
                if summary: trial.scene_history[scene] = summary
                del trial.scenes[scene]
        trial.pending_beat = None
        trial.last_beat = {"kind": state.pending_beat.get("kind") if state.pending_beat else "free", "actions": state.pending_beat.get("declarations", {}) if state.pending_beat else {}, "checks": state.pending_beat.get("checks", {}) if state.pending_beat else {}, "outcomes": outcomes}
        trial.dialogue["committed_turn"] = max(trial.dialogue["committed_turn"], dialogue_turn)
        return trial.normalized()

    def play(self, *, beat: dict[str, Any] | None = None, actions: list[dict[str, Any]] | None = None, checks: list[dict[str, Any]] | None = None, resolution: dict[str, Any] | None = None, dialogue_turn: int = 0) -> dict[str, Any]:
        with self._lock:
            state = self.require_active()
            beat = beat or {}
            requested_kind = str(
                beat.get("kind", state.pending_beat.get("kind") if state.pending_beat else "free")
            ).strip().lower()
            if requested_kind not in BEAT_KINDS: raise ValueError("未知 beat.kind")
            declared = self._validate_actions(state, actions or [])
            if state.pending_beat:
                pending = deepcopy(state.pending_beat)
                if requested_kind != pending["kind"]: raise ValueError("已有待处理节点；请继续同一节点")
            else:
                participants = _values(beat.get("participants", []), "participants")
                if requested_kind == "free": participants = list(declared)
                elif not participants: raise ValueError("关键节点必须明确 participants")
                if not set(participants).issubset(set(state.characters)): raise ValueError("participants 包含未知角色")
                pending = {"id": f"beat-{datetime.now():%Y%m%d%H%M%S%f}", "kind": requested_kind, "participants": participants, "declarations": {}, "checks": {}}
            for character, action in declared.items():
                if character not in pending["participants"]: raise ValueError(f"角色不属于本节点: {character}")
                pending["declarations"][character] = action
            pending["checks"] = self._validate_checks(checks or [], pending.get("checks", {}))
            missing = [name for name in pending["participants"] if name not in pending["declarations"]]
            state.pending_beat = pending
            if missing:
                self.save(state)
                return {"status": "waiting_for", "beat": {"id": pending["id"], "kind": pending["kind"]}, "waiting_for": missing}
            if pending["checks"] and resolution is None:
                self.save(state)
                return {"status": "needs_resolution", "beat": {"id": pending["id"], "kind": pending["kind"]}, "checks": pending["checks"]}
            if requested_kind != "free" and resolution is None:
                self.save(state)
                return {"status": "ready_for_resolution", "beat": {"id": pending["id"], "kind": pending["kind"]}, "checks": pending["checks"]}
            resolved = self._apply_resolution(state, resolution or {"outcomes": {}}, affected=pending["participants"], dialogue_turn=dialogue_turn)
            self.save(resolved)
            return {"status": "resolved", "state": resolved.to_dict(), "last_beat": resolved.last_beat}

    def session(self, *, operation: str, label: str = "", close: bool = False, save_id: str = "", confirm: bool = False, dialogue_turn: int = 0, dialogue_session_id: str = "") -> dict[str, Any]:
        with self._lock:
            operation = str(operation).strip().lower()
            if operation == "save":
                state = self.require_active(); state.dialogue["committed_turn"] = max(state.dialogue["committed_turn"], dialogue_turn); state.dialogue["session_id"] = dialogue_session_id or state.dialogue["session_id"]
                now = datetime.now().astimezone(); base = f"save-{now:%Y%m%d-%H%M%S}"; save = base; serial = 2
                while (self.sessions_dir / save).exists(): save = f"{base}-{serial}"; serial += 1
                destination = self.sessions_dir / save; temporary = Path(tempfile.mkdtemp(prefix=".save.", dir=self.sessions_dir if self.sessions_dir.exists() else self.saves_dir))
                try:
                    _write_json(temporary / "manifest.json", {"schema_version": 2, "id": save, "label": str(label).strip() or f"{state.module} {now:%Y-%m-%d %H:%M}", "saved_at": now.isoformat(timespec="seconds")})
                    _write_json(temporary / "context_state.json", state.to_dict()); destination.parent.mkdir(parents=True, exist_ok=True); os.replace(temporary, destination)
                finally:
                    if temporary.exists(): shutil.rmtree(temporary)
                if close: self.state_path.unlink(missing_ok=True); self.preparation_path.unlink(missing_ok=True)
                return {"id": save, "closed": bool(close), "pending_beat": state.pending_beat is not None}
            if operation == "resume":
                if self.load_active() is not None: raise ValueError("已有活动跑团，拒绝覆盖")
                directory = self.sessions_dir / _component(save_id, "存档 ID")
                state = ContextState.from_dict(json.loads((directory / "context_state.json").read_text(encoding="utf-8")))
                state.dialogue = {"session_id": dialogue_session_id, "floor_turn": dialogue_turn, "committed_turn": dialogue_turn}; self.save(state)
                return {"lifecycle": "active", "state": state.to_dict()}
            if operation == "discard":
                if not confirm: raise ValueError("discard 需要 confirm=true")
                had_active, had_prep = self.state_path.exists(), self.preparation_path.exists(); self.state_path.unlink(missing_ok=True); self.preparation_path.unlink(missing_ok=True)
                return {"lifecycle": "idle", "discarded_active": had_active, "discarded_preparation": had_prep}
            raise ValueError("operation 必须是 save、resume 或 discard")
