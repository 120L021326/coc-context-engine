"""Atomic v3 state, semantic play requests, and engine-derived synchronization."""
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

from .model import ContextState, PreparationState, phase, unique
from .routing import REQUESTABLE_RULES, select_rule_bundles


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".state.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _name(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if not text or text in {".", ".."} or Path(text).name != text or "/" in text or "\\" in text:
        raise ValueError(f"{label} must be one path component")
    return text


def _list(value: Any, label: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{label} must be an array")
    return unique([str(item) for item in value])


def _deep_merge(current: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(current)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def _roll(expr: Any, target: Any = None, difficulty: str = "normal", bonus: Any = 0, penalty: Any = 0) -> dict[str, Any]:
    match = re.fullmatch(r"(\d*)d(\d+)([+-]\d+)?", str(expr).lower().replace(" ", ""))
    if not match:
        raise ValueError("dice expression supports NdM with an optional integer modifier")
    number, sides, modifier = int(match.group(1) or 1), int(match.group(2)), int(match.group(3) or 0)
    if not 1 <= number <= 100 or not 1 <= sides <= 10000:
        raise ValueError("dice range is invalid")
    bonus, penalty = max(int(bonus) - int(penalty), 0), max(int(penalty) - int(bonus), 0)
    if bonus or penalty:
        if (number, sides, modifier) != (1, 100, 0):
            raise ValueError("bonus/penalty dice only apply to 1d100")
        ones = random.randint(0, 9)
        tens = [random.randint(0, 9) for _ in range(1 + bonus + penalty)]
        choices = [ten * 10 + ones or 100 for ten in tens]
        total, detail = (min(choices) if bonus else max(choices)), {"ones": ones, "tens": tens, "candidates": choices}
    else:
        rolls = [random.randint(1, sides) for _ in range(number)]
        total, detail = sum(rolls) + modifier, {"rolls": rolls, "modifier": modifier}
    result: dict[str, Any] = {"expression": str(expr), "total": total, "detail": detail}
    if target is not None:
        if (number, sides, modifier) != (1, 100, 0) or difficulty not in {"normal", "hard", "extreme"}:
            raise ValueError("invalid CoC check parameters")
        target = int(target)
        threshold = target // {"normal": 1, "hard": 2, "extreme": 5}[difficulty]
        level = "fumble" if total == 100 or (total >= 96 and target < 50) else "critical" if total == 1 else "extreme" if total <= target // 5 else "hard" if total <= target // 2 else "success" if total <= target else "fail"
        result.update(target=target, difficulty=difficulty, level=level, passed=level not in {"fumble", "fail"} and total <= threshold)
    return result


class StateStore:
    def __init__(self, coc_root: str | Path):
        self.coc_root = Path(coc_root).resolve()
        self.saves_dir = self.coc_root / "saves"
        self.state_path = self.saves_dir / "context_state.json"
        self.preparation_path = self.saves_dir / "preparation_state.json"
        self.sessions_dir = self.saves_dir / "sessions"
        self._lock = threading.RLock()

    def guide_dir(self, module: str) -> Path:
        return self.coc_root / "build" / "guides" / _name(module, "module")

    def resolve_scene(self, module: str, scene: str, must_exist: bool = True) -> Path:
        root = self.guide_dir(module).resolve()
        path = (root / _name(scene, "scene")).resolve()
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise ValueError("scene escapes guide directory") from exc
        if must_exist and not path.is_file():
            raise FileNotFoundError(f"guide scene does not exist: {scene}")
        return path

    def load_manifest(self, module: str) -> dict[str, Any]:
        path = self.guide_dir(module) / "manifest.json"
        if not path.is_file():
            raise FileNotFoundError(f"module lacks manifest.json: {module}")
        value = json.loads(path.read_text(encoding="utf-8"))
        if value.get("schema_version") != 1 or not value.get("entry_scene"):
            raise ValueError("manifest is invalid")
        self.resolve_scene(module, value["entry_scene"])
        return value

    def character_core_path(self, name: str) -> Path:
        name = _name(name, "character")
        flat = self.saves_dir / "characters" / f"{name}.md"
        return flat if flat.is_file() else self.saves_dir / "characters" / name / "core.md"

    def character_state_path(self, name: str) -> Path:
        return self.saves_dir / "characters" / _name(name, "character") / "state.json"

    def load_active(self) -> ContextState | None:
        return ContextState.from_dict(json.loads(self.state_path.read_text(encoding="utf-8"))) if self.state_path.is_file() else None

    def require_active(self) -> ContextState:
        state = self.load_active()
        if state is None:
            raise ValueError("there is no active session")
        return state

    def save(self, state: ContextState) -> ContextState:
        _write(self.state_path, state.to_dict())
        return state

    def load_preparation(self) -> PreparationState | None:
        return PreparationState.from_dict(json.loads(self.preparation_path.read_text(encoding="utf-8"))) if self.preparation_path.is_file() else None

    def _save_preparation(self, preparation: PreparationState) -> None:
        _write(self.preparation_path, preparation.to_dict())

    def bind_dialogue_session(self, session_id: str) -> None:
        state = self.load_active()
        if state and state.dialogue["session_id"] != session_id:
            state.dialogue = {"session_id": session_id, "floor_turn": 0, "committed_turn": 0}
            self.save(state)

    def catalog(self, kinds: Any) -> dict[str, Any]:
        selected = _list(kinds, "kinds") or ["modules", "characters", "saves"]
        if not set(selected) <= {"modules", "characters", "saves"}:
            raise ValueError("unknown catalog kind")
        result: dict[str, Any] = {}
        if "modules" in selected:
            result["modules"] = []
            root = self.coc_root / "build" / "guides"
            for path in sorted(root.iterdir() if root.is_dir() else [], key=lambda item: item.name.casefold()):
                try:
                    if path.is_dir():
                        manifest = self.load_manifest(path.name)
                        result["modules"].append({"id": path.name, "title": manifest.get("title", path.name), "player_summary": manifest.get("player_summary", "")})
                except (ValueError, FileNotFoundError, json.JSONDecodeError):
                    pass
        if "characters" in selected:
            root = self.saves_dir / "characters"
            result["characters"] = [{"name": path.stem if path.is_file() else path.name, "has_core": path.is_file() or (path / "core.md").is_file()} for path in sorted(root.iterdir() if root.is_dir() else [], key=lambda item: item.name.casefold()) if path.is_dir() or path.suffix.lower() == ".md"]
        if "saves" in selected:
            result["saves"] = []
            for path in sorted(self.sessions_dir.iterdir() if self.sessions_dir.is_dir() else [], key=lambda item: item.name, reverse=True):
                try:
                    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
                    state = ContextState.from_dict(json.loads((path / "context_state.json").read_text(encoding="utf-8")))
                    result["saves"].append({"id": manifest["id"], "label": manifest["label"], "module": state.module, "characters": state.characters, "saved_at": manifest["saved_at"]})
                except Exception:
                    pass
        result["next_step"] = "use_setup_for_a_new_game_or_session_resume_for_a_save"
        return result

    def setup(self, **values: Any) -> dict[str, Any]:
        if self.load_active():
            raise ValueError("an active session already exists")
        preparation = self.load_preparation() or PreparationState()
        if values.get("module") is not None:
            preparation.module = _name(values["module"], "module")
            self.load_manifest(preparation.module)
        if values.get("characters") is not None:
            preparation.characters = [_name(name, "character") for name in _list(values["characters"], "characters")]
            for name in preparation.characters:
                if not self.character_core_path(name).is_file():
                    raise FileNotFoundError(f"character card does not exist: {name}")
        preparation.character_creation = bool(values.get("character_creation", preparation.character_creation))
        preparation.character_draft = dict(values.get("character_draft") or preparation.character_draft)
        preparation.dialogue = {"session_id": values.get("dialogue_session_id", ""), "floor_turn": values.get("dialogue_turn", 0), "committed_turn": values.get("dialogue_turn", 0)}
        if not values.get("start"):
            self._save_preparation(preparation)
            return {"lifecycle": "preparing", "next_step": "complete_setup", "missing": preparation.missing, "preparation": preparation.to_dict()}
        if preparation.missing:
            raise ValueError("cannot start; missing " + ", ".join(preparation.missing))
        entry = self.load_manifest(preparation.module)["entry_scene"]
        character_states: dict[str, Any] = {}
        for name in preparation.characters:
            path = self.character_state_path(name)
            if path.is_file():
                try:
                    character_states[name] = json.loads(path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    character_states[name] = {}
        state = ContextState(module=preparation.module, characters=preparation.characters, locations={name: entry for name in preparation.characters}, scenes={entry: {"phase": "exploration", "npcs": [], "summary": "", "rules": []}}, character_states=character_states, dialogue=preparation.dialogue)
        self.save(state)
        self.preparation_path.unlink(missing_ok=True)
        return {"lifecycle": "active", "next_step": "narrate_opening", "state": state.to_dict()}

    def _actions(self, state: ContextState, rows: Any) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        if rows is not None and not isinstance(rows, list):
            raise ValueError("actions must be an array")
        for row in rows or []:
            if not isinstance(row, dict):
                raise ValueError("action must be an object")
            character, kind = _name(row.get("character"), "character"), str(row.get("kind", "act"))
            if character not in state.characters or character in result or kind not in {"act", "pass", "travel"}:
                raise ValueError("action is invalid, duplicate, or unknown")
            if character not in state.eligible():
                raise ValueError(f"{character} cannot act: {state.eligibility[character]['reason'] or 'state restriction'}")
            intent = str(row.get("intent", "pass" if kind == "pass" else "")).strip()
            if kind != "pass" and not intent:
                raise ValueError("actions[].intent is required for act and travel")
            travel = row.get("travel") or {}
            if kind == "travel":
                if not isinstance(travel, dict) or not travel.get("to"):
                    raise ValueError("travel requires actions[].travel.to; do not put to at the action top level")
                destination = _name(travel["to"], "travel destination")
                self.resolve_scene(state.module, destination)
                travel = deepcopy(travel)
                travel["to"] = destination
            result[character] = {"kind": kind, "intent": intent, "spoken": str(row.get("spoken", "")).strip(), "travel": travel}
        return result

    def _scope(self, state: ContextState, scope: Any) -> tuple[set[str], set[str]]:
        if not isinstance(scope, dict) or scope.get("type") not in {"characters", "scenes", "global"}:
            raise ValueError("event must declare scope")
        if scope["type"] == "global":
            return set(state.eligible()), set(state.scenes)
        ids = _list(scope.get("ids"), "scope.ids")
        if not ids:
            raise ValueError("event scope requires ids")
        if scope["type"] == "characters":
            if not set(ids) <= set(state.characters):
                raise ValueError("event scope has unknown character")
            return set(ids) & set(state.eligible()), {state.locations[name] for name in ids}
        if not set(ids) <= set(state.scenes):
            raise ValueError("event scope has unloaded scene")
        return {name for name in state.eligible() if state.locations[name] in ids}, set(ids)

    def _make(self, state: ContextState, actions: dict[str, Any], checks: Any, events: Any, rules_needed: list[str]) -> dict[str, Any] | None:
        global_mode = state.timed()
        people, scenes = (set(state.eligible()), set(state.scenes)) if global_mode else (set(), set())
        causes: list[dict[str, Any]] = []
        if events is not None and not isinstance(events, list):
            raise ValueError("events must be an array")
        for event in events or []:
            if not isinstance(event, dict) or not str(event.get("type", "")).strip():
                raise ValueError("event requires type")
            event_people, event_scenes = self._scope(state, event.get("scope"))
            causes.append(deepcopy(event))
            if event.get("response_required", True):
                people |= event_people
                scenes |= event_scenes
        if checks is not None and not isinstance(checks, list):
            raise ValueError("checks must be an array")
        for check in checks or []:
            if not isinstance(check, dict):
                raise ValueError("check must be an object")
            actors = _list(check.get("actors"), "checks.actors")
            if not set(actors) <= set(state.characters):
                raise ValueError("check has unknown actor")
            trigger = str(check.get("trigger", "declared"))
            if trigger not in {"declared", "automatic"}:
                raise ValueError("check trigger is invalid")
            if trigger == "declared":
                people |= set(actors) & set(state.eligible())
        for character, action in actions.items():
            if action["kind"] == "travel":
                people.add(character)
                scenes.add(state.locations[character])
        if not people:
            return None
        prefix = "global" if global_mode else "beat"
        suffix = str(state.timeline["tick"] + 1) if global_mode else datetime.now().strftime("%Y%m%d%H%M%S%f")
        return {"id": f"{prefix}-{suffix}", "mode": "global" if global_mode else "scoped", "participants": sorted(people), "scenes": sorted(scenes), "declarations": {}, "checks": {}, "causes": causes, "rules_needed": rules_needed}

    @staticmethod
    def _conflicts(state: ContextState, beat: dict[str, Any]) -> None:
        if beat["mode"] == "global":
            return
        people, scenes = set(beat["participants"]), set(beat["scenes"])
        for other in state.pending_beats.values():
            if other.get("mode") == "global" or people & set(other.get("participants", [])) or scenes & set(other.get("scenes", [])):
                raise ValueError("local synchronization overlaps a pending node; continue it or wait for a merge")

    def _checks(self, rows: Any, old: dict[str, Any]) -> dict[str, Any]:
        result = dict(old)
        for row in rows or []:
            if not isinstance(row, dict):
                raise ValueError("check must be an object")
            ident = _name(row.get("id"), "check ID")
            if ident not in result:
                ability = str(row.get("ability", "")).strip()
                if row.get("target") is not None and not ability:
                    raise ValueError("a targeted check requires ability")
                roll = _roll(row.get("dice", ""), row.get("target"), row.get("difficulty", "normal"), row.get("bonus", 0), row.get("penalty", 0))
                roll.update(ability=ability, hidden=bool(row.get("hidden", False)), actors=_list(row.get("actors"), "checks.actors"), trigger=str(row.get("trigger", "declared")))
                result[ident] = roll
        return result

    def _rulings(self, state: ContextState, value: Any, allowed: set[str]) -> list[dict[str, Any]]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("resolution.rulings must be an array")
        result: list[dict[str, Any]] = []
        for row in value:
            if not isinstance(row, dict):
                raise ValueError("ruling must be an object")
            character = _name(row.get("character"), "ruling character")
            if character not in state.characters or character not in allowed:
                raise ValueError("ruling character does not belong to this resolution")
            basis, outcome = str(row.get("basis", "")).strip(), str(row.get("result", "")).strip()
            if not basis or not outcome:
                raise ValueError("ruling requires basis and result")
            ability = row.get("ability")
            if ability is not None and (not isinstance(ability, dict) or not str(ability.get("name", "")).strip()):
                raise ValueError("ruling ability must contain a name")
            result.append({"character": character, "basis": basis, "ability": deepcopy(ability), "result": outcome})
        return result

    def _resolve(self, state: ContextState, beat: dict[str, Any], resolution: Any, turn: int) -> ContextState:
        if not isinstance(resolution, dict):
            raise ValueError("resolution must be an object")
        next_state = deepcopy(state)
        outcomes = resolution.get("outcomes", {})
        allowed_outcomes = set(beat["participants"]) | set(beat["declarations"])
        if not isinstance(outcomes, dict) or not set(outcomes) <= allowed_outcomes:
            raise ValueError("outcomes do not belong to this node or its submitted independent actions")
        if not set(beat["declarations"]) <= set(outcomes):
            raise ValueError("resolution needs an outcome for every submitted action")
        rulings = self._rulings(next_state, resolution.get("rulings"), allowed_outcomes)
        for key in ("known_clues", "unrevealed", "pending"):
            changes = (resolution.get("facts") or {}).get(key, {})
            if changes:
                current = set(next_state.facts[key])
                current.update(_list(changes.get("add"), key))
                current.difference_update(_list(changes.get("remove"), key))
                next_state.facts[key] = sorted(current)
        character_states = resolution.get("character_states") or {}
        if not isinstance(character_states, dict):
            raise ValueError("character_states must be an object")
        for character, update in character_states.items():
            if character not in next_state.characters or character not in allowed_outcomes or not isinstance(update, dict):
                raise ValueError("character state update is invalid")
            current = next_state.character_states.get(character, {})
            if not isinstance(current, dict):
                current = {}
            next_state.character_states[character] = _deep_merge(current, update)
        for character, value in (resolution.get("eligibility") or {}).items():
            if character not in next_state.characters or not isinstance(value, dict):
                raise ValueError("eligibility update is invalid")
            next_state.eligibility[character] = {"can_act": bool(value.get("can_act", True)), "reason": str(value.get("reason", "")), "until_tick": value.get("until_tick")}
        travel_destinations = {str(action.get("travel", {}).get("to", "")) for action in beat["declarations"].values() if action.get("kind") == "travel"}
        for scene, update in (resolution.get("scenes") or {}).items():
            if scene not in set(next_state.scenes) | travel_destinations or not isinstance(update, dict):
                raise ValueError("scene update is invalid")
            self.resolve_scene(next_state.module, scene)
            next_state.scenes.setdefault(scene, {"phase": "exploration", "npcs": [], "summary": "", "rules": []})
            if "phase" in update:
                next_state.scenes[scene]["phase"] = phase(update["phase"])
            for key in ("summary", "npcs", "rules"):
                if key in update:
                    value = str(update[key]) if key == "summary" else _list(update[key], key)
                    if key == "rules":
                        unknown = set(value).difference(REQUESTABLE_RULES)
                        if unknown:
                            raise ValueError("unknown scene rule bundle: " + ", ".join(sorted(unknown)))
                    next_state.scenes[scene][key] = value
        countdowns = resolution.get("countdowns") or {}
        if not isinstance(countdowns, dict):
            raise ValueError("countdowns must be an object")
        for ident in _list(countdowns.get("remove"), "countdowns.remove"):
            next_state.timeline["countdowns"].pop(ident, None)
        for ident, value in (countdowns.get("set") or {}).items():
            if not isinstance(value, dict) or int(value.get("remaining", 0)) < 1:
                raise ValueError("countdown needs positive remaining")
            self._scope(next_state, value.get("scope"))
            next_state.timeline["countdowns"][_name(ident, "countdown ID")] = {"remaining": int(value["remaining"]), "scope": deepcopy(value["scope"])}
        moves = resolution.get("moves") or {}
        if not isinstance(moves, dict):
            raise ValueError("moves must be a character-to-scene object")
        for character, destination in moves.items():
            if character not in next_state.characters or character not in allowed_outcomes:
                raise ValueError("move has unknown character")
            self.resolve_scene(next_state.module, destination)
        for character, action in beat["declarations"].items():
            if action["kind"] != "travel":
                continue
            previous = next_state.transits.get(character, {})
            destination = str(action["travel"].get("to") or previous.get("to") or "")
            required = int(action["travel"].get("required_progress") or previous.get("required") or 1)
            advance = 1 if beat["mode"] == "global" else int((resolution.get("travel_progress") or {}).get(character, 0))
            progress = min(required, int(previous.get("progress", 0)) + max(0, advance))
            if not destination or required < 1:
                raise ValueError("travel is invalid")
            if moves.get(character) == destination:
                next_state.transits.pop(character, None)
            elif progress > 0 or previous:
                next_state.transits[character] = {"from": next_state.locations[character], "to": destination, "progress": progress, "required": required}
        for character, destination in moves.items():
            next_state.locations[character] = destination
            next_state.transits.pop(character, None)
            next_state.scenes.setdefault(destination, {"phase": "exploration", "npcs": [], "summary": "", "rules": []})
        if beat["mode"] == "global":
            next_state.timeline["tick"] += 1
            for ident, value in list(next_state.timeline["countdowns"].items()):
                value["remaining"] = int(value.get("remaining", 1)) - 1
                if value["remaining"] <= 0:
                    del next_state.timeline["countdowns"][ident]
        next_state.pending_beats.pop(beat["id"], None)
        next_state.recent_beats = (next_state.recent_beats + [{"id": beat["id"], "mode": beat["mode"], "actions": beat["declarations"], "checks": beat["checks"], "rulings": rulings, "outcomes": outcomes, "moves": deepcopy(moves), "character_states": deepcopy(character_states)}])[-8:]
        next_state.dialogue["committed_turn"] = max(next_state.dialogue["committed_turn"], turn)
        occupied = set(next_state.locations.values()) | {transit["to"] for transit in next_state.transits.values()}
        for scene in list(next_state.scenes):
            if scene not in occupied:
                if next_state.scenes[scene]["summary"]:
                    next_state.scene_history[scene] = next_state.scenes[scene]["summary"]
                del next_state.scenes[scene]
        return next_state.normalized()

    def play(self, target_beat_id: str | None = None, actions: Any = None, checks: Any = None, events: Any = None, rules_needed: Any = None, resolution: Any = None, dialogue_turn: int = 0) -> dict[str, Any]:
        with self._lock:
            state = self.require_active()
            state.recover_eligibility()
            actions_map = self._actions(state, actions)
            requested_rules = _list(rules_needed, "rules_needed")
            unknown_rules = set(requested_rules).difference(REQUESTABLE_RULES)
            if unknown_rules:
                raise ValueError("unknown rule bundle: " + ", ".join(sorted(unknown_rules)))
            requested_rules = [rule for rule in requested_rules if rule != "core-check"]
            global_beat = next((beat for beat in state.pending_beats.values() if beat.get("mode") == "global"), None)
            created = False
            if global_beat:
                beat = deepcopy(global_beat)
            elif target_beat_id:
                beat = deepcopy(state.pending_beats.get(target_beat_id) or {})
                if not beat:
                    raise ValueError("target_beat_id does not exist")
            else:
                beat = self._make(state, actions_map, checks, events, requested_rules)
                created = beat is not None
                if beat and beat["mode"] == "global":
                    for pending in state.pending_beats.values():
                        beat["participants"] = sorted(set(beat["participants"]) | set(pending["participants"]))
                        beat["declarations"].update(pending["declarations"])
                        beat["checks"].update(pending["checks"])
                        beat["rules_needed"] = unique(beat.get("rules_needed", []) + pending.get("rules_needed", []))
                    state.pending_beats = {}
                elif beat:
                    self._conflicts(state, beat)
            if not beat:
                beat = {"id": f"free-{datetime.now():%f}", "mode": "free", "participants": list(actions_map), "scenes": [], "declarations": {}, "checks": {}, "causes": [], "rules_needed": requested_rules}
            else:
                beat["rules_needed"] = unique(beat.get("rules_needed", []) + requested_rules)
            for character, action in actions_map.items():
                if beat["mode"] != "free" and character not in beat["participants"]:
                    # A first request may atomically include a separate, ordinary
                    # action beside a check/event node. It never changes whom the
                    # node waits for; it is merely resolved in the same response.
                    if not created or action["kind"] != "act":
                        raise ValueError("character does not belong to current synchronization node")
                beat["declarations"][character] = action
            beat["checks"] = self._checks(checks, beat["checks"])
            missing = [character for character in beat["participants"] if character not in beat["declarations"]]
            if missing:
                state.pending_beats[beat["id"]] = beat
                self.save(state)
                return {"status": "waiting_for", "beat_id": beat["id"], "waiting_for": missing}
            destinations = unique([action["travel"]["to"] for action in beat["declarations"].values() if action["kind"] == "travel" and action["travel"]["to"] not in state.scenes])
            loaded_rules = set(select_rule_bundles(state))
            context_rules = sorted(set(beat.get("rules_needed", [])).difference(loaded_rules))
            if (destinations or context_rules) and not beat.get("context_ready"):
                beat["context_ready"] = True
                state.pending_beats[beat["id"]] = beat
                self.save(state)
                return {"status": "needs_resolution", "reason": "context", "beat_id": beat["id"], "destinations": destinations, "rules_loaded": context_rules, "checks": beat["checks"], "resolution_hint": {"outcomes": {character: "result of the declared action" for character in beat["declarations"]}, "moves": {"character": "destination only when the model judges location actually changed"}, "character_states": {"character": {"position": "precise free-text position"}}, "rulings": [{"character": "name", "basis": "scene/state/ability basis", "result": "model adjudication"}]}}
            if beat["checks"] and resolution is None:
                state.pending_beats[beat["id"]] = beat
                self.save(state)
                return {"status": "needs_resolution", "reason": "checks", "beat_id": beat["id"], "checks": beat["checks"], "resolution_hint": {"outcomes": {character: "result of the declared action" for character in beat["declarations"]}}}
            if resolution is None:
                state.pending_beats[beat["id"]] = beat
                self.save(state)
                return {"status": "needs_resolution", "reason": "missing_resolution", "beat_id": beat["id"], "resolution_hint": {"outcomes": {character: "result of the declared action" for character in beat["declarations"]}, "facts": {"known_clues": {"add": ["only facts actually revealed to players"]}}}}
            state = self._resolve(state, beat, resolution or {"outcomes": {}}, dialogue_turn)
            self.save(state)
            return {"status": "resolved", "state": state.to_dict(), "recent_beat": state.recent_beats[-1]}

    def session(self, operation: str, label: str = "", close: bool = False, save_id: str = "", confirm: bool = False, dialogue_turn: int = 0, dialogue_session_id: str = "") -> dict[str, Any]:
        with self._lock:
            if operation == "save":
                state = self.require_active()
                state.dialogue["committed_turn"] = max(state.dialogue["committed_turn"], dialogue_turn)
                now = datetime.now().astimezone()
                base, save_name, suffix = f"save-{now:%Y%m%d-%H%M%S}", "", 2
                save_name = base
                while (self.sessions_dir / save_name).exists():
                    save_name, suffix = f"{base}-{suffix}", suffix + 1
                self.sessions_dir.mkdir(parents=True, exist_ok=True)
                temporary = Path(tempfile.mkdtemp(dir=self.sessions_dir, prefix=".save."))
                destination = self.sessions_dir / save_name
                try:
                    _write(temporary / "manifest.json", {"schema_version": 3, "id": save_name, "label": label or f"{state.module} {now:%Y-%m-%d %H:%M}", "saved_at": now.isoformat(timespec="seconds")})
                    _write(temporary / "context_state.json", state.to_dict())
                    os.replace(temporary, destination)
                finally:
                    if temporary.exists():
                        shutil.rmtree(temporary)
                if close:
                    self.state_path.unlink(missing_ok=True)
                    self.preparation_path.unlink(missing_ok=True)
                return {"id": save_name, "closed": bool(close), "pending_beats": list(state.pending_beats)}
            if operation == "resume":
                if self.load_active():
                    raise ValueError("an active session already exists")
                path = self.sessions_dir / _name(save_id, "save ID") / "context_state.json"
                state = ContextState.from_dict(json.loads(path.read_text(encoding="utf-8")))
                state.dialogue = {"session_id": dialogue_session_id, "floor_turn": dialogue_turn, "committed_turn": dialogue_turn}
                self.save(state)
                return {"lifecycle": "active", "next_step": "narrate_resume", "state": state.to_dict()}
            if operation == "discard":
                if not confirm:
                    raise ValueError("discard requires confirm=true")
                active, preparation = self.state_path.exists(), self.preparation_path.exists()
                self.state_path.unlink(missing_ok=True)
                self.preparation_path.unlink(missing_ok=True)
                return {"lifecycle": "idle", "next_step": "idle", "discarded_active": active, "discarded_preparation": preparation}
            raise ValueError("operation must be save, resume, or discard")
