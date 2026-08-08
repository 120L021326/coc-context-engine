"""Atomic v4 state operations and engine-derived synchronization."""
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
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".state.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".text.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(value.rstrip() + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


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


def _delta(current: list[str], changes: Any, label: str) -> list[str]:
    if changes is None:
        return current
    if not isinstance(changes, dict):
        raise ValueError(f"{label} must be an add/remove object")
    values = set(current)
    values.update(_list(changes.get("add"), f"{label}.add"))
    values.difference_update(_list(changes.get("remove"), f"{label}.remove"))
    return sorted(values, key=str.casefold)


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
        total = min(choices) if bonus else max(choices)
        detail: dict[str, Any] = {"ones": ones, "tens": tens, "candidates": choices}
    else:
        rolls = [random.randint(1, sides) for _ in range(number)]
        total, detail = sum(rolls) + modifier, {"rolls": rolls, "modifier": modifier}
    result: dict[str, Any] = {"expression": str(expr), "total": total, "detail": detail}
    if target is not None:
        if (number, sides, modifier) != (1, 100, 0) or difficulty not in {"normal", "hard", "extreme"}:
            raise ValueError("invalid CoC ability check parameters")
        target = int(target)
        threshold = target // {"normal": 1, "hard": 2, "extreme": 5}[difficulty]
        level = "fumble" if total == 100 or (total >= 96 and target < 50) else "critical" if total == 1 else "extreme" if total <= target // 5 else "hard" if total <= target // 2 else "success" if total <= target else "fail"
        result.update(target=target, difficulty=difficulty, level=level, passed=level not in {"fumble", "fail"} and total <= threshold)
    return result


def _derived(character: dict[str, Any]) -> dict[str, Any]:
    attributes = {key: int(value) for key, value in character["attributes"].items()}
    strength_size = attributes["STR"] + attributes["SIZ"]
    if strength_size <= 64:
        db, build = "-2", -2
    elif strength_size <= 84:
        db, build = "-1", -1
    elif strength_size <= 124:
        db, build = "0", 0
    elif strength_size <= 164:
        db, build = "1d4", 1
    elif strength_size <= 204:
        db, build = "1d6", 2
    else:
        steps = 1 + (strength_size - 205) // 80
        db, build = f"{1 + steps}d6", 2 + steps
    mov = 7 if attributes["STR"] < attributes["SIZ"] and attributes["DEX"] < attributes["SIZ"] else 9 if attributes["STR"] > attributes["SIZ"] and attributes["DEX"] > attributes["SIZ"] else 8
    age = int(character.get("age", 0) or 0)
    if age >= 40:
        mov = max(1, mov - min(5, 1 + (age - 40) // 10))
    return {
        "half": {key: value // 2 for key, value in attributes.items()},
        "fifth": {key: value // 5 for key, value in attributes.items()},
        "skill_half": {key: int(value) // 2 for key, value in character["skills"].items()},
        "skill_fifth": {key: int(value) // 5 for key, value in character["skills"].items()},
        "hp": (attributes["CON"] + attributes["SIZ"]) // 10,
        "san": attributes["POW"],
        "mp": attributes["POW"] // 5,
        "mov": mov,
        "db": db,
        "build": build,
        "dodge": attributes["DEX"] // 2,
    }


def _render_character(character: dict[str, Any], derived: dict[str, Any]) -> str:
    attributes = "\n".join(f"- {key}: {value} / {value // 2} / {value // 5}" for key, value in character["attributes"].items())
    skills = "\n".join(f"- {key}: {value} / {value // 2} / {value // 5}" for key, value in sorted(character["skills"].items())) or "- （无）"
    background = "\n".join(f"- {key}: {value}" for key, value in character["background"].items())
    equipment = "\n".join(f"- {value}" for value in character["equipment"]) or "- （无）"
    weapons = "\n".join(f"- {json.dumps(value, ensure_ascii=False, sort_keys=True)}" for value in character.get("weapons", [])) or "- （无）"
    optional = "\n".join(f"- {key}: {character[key]}" for key in ("age", "gender", "creation_method") if key in character)
    return f"""# {character['name']}

## 基本资料

- 职业: {character['occupation']}
{optional}

## 属性（常规 / 困难 / 极难）

{attributes}

## 派生值

- HP: {derived['hp']}
- SAN: {derived['san']}
- MP: {derived['mp']}
- Luck: {character['luck']}
- MOV: {derived['mov']}
- DB: {derived['db']}
- Build: {derived['build']}
- 闪避: {derived['dodge']}

## 技能（常规 / 困难 / 极难）

{skills}

## 背景

{background}

## 装备

{equipment}

## 武器

{weapons}
"""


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
            raise ValueError("guide manifest is invalid")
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
        selected = _list(kinds, "kinds")
        if not selected or not set(selected) <= {"modules", "characters", "saves"}:
            raise ValueError("kinds must be a non-empty subset of modules, characters, saves")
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
            result["characters"] = [
                {"name": path.stem if path.is_file() else path.name, "has_core": path.is_file() or (path / "core.md").is_file()}
                for path in sorted(root.iterdir() if root.is_dir() else [], key=lambda item: item.name.casefold())
                if path.is_dir() or path.suffix.lower() == ".md"
            ]
        if "saves" in selected:
            result["saves"] = []
            for path in sorted(self.sessions_dir.iterdir() if self.sessions_dir.is_dir() else [], key=lambda item: item.name, reverse=True):
                try:
                    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
                    state = ContextState.from_dict(json.loads((path / "context_state.json").read_text(encoding="utf-8")))
                    result["saves"].append({"id": manifest["id"], "label": manifest["label"], "module": state.module, "characters": state.characters, "saved_at": manifest["saved_at"]})
                except Exception:
                    pass
        return {**result, "next_step": "show_catalog"}

    def _select(self, preparation: PreparationState, module: Any, characters: Any) -> None:
        if module is not None:
            preparation.module = _name(module, "module")
            self.load_manifest(preparation.module)
        if characters is not None:
            preparation.characters = [_name(name, "character") for name in _list(characters, "characters")]
            for name in preparation.characters:
                if not self.character_core_path(name).is_file():
                    raise FileNotFoundError(f"character card does not exist: {name}")

    def _finalize_character(self, value: Any) -> tuple[str, dict[str, Any]]:
        if not isinstance(value, dict):
            raise ValueError("character must be an object")
        character = deepcopy(value)
        name = _name(character.get("name"), "character")
        attributes = character.get("attributes")
        required_attributes = {"STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU"}
        if not isinstance(attributes, dict) or set(attributes) != required_attributes:
            raise ValueError("character.attributes must contain exactly STR, CON, SIZ, DEX, APP, INT, POW, EDU")
        if not str(character.get("occupation", "")).strip() or not isinstance(character.get("skills"), dict):
            raise ValueError("character requires occupation and skills")
        if not isinstance(character.get("background"), dict) or len([value for value in character["background"].values() if str(value).strip()]) < 2:
            raise ValueError("character requires at least two non-empty background entries")
        if not isinstance(character.get("equipment"), list):
            raise ValueError("character requires equipment array")
        root = self.saves_dir / "characters"
        target = root / name
        if target.exists() or (root / f"{name}.md").exists():
            raise FileExistsError(f"character already exists and will not be overwritten: {name}")
        character["name"] = name
        derived = _derived(character)
        root.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(dir=root, prefix=".character."))
        try:
            _write_text(temporary / "core.md", _render_character(character, derived))
            state = {"schema_version": 4, "name": name, "stats": {"hp": derived["hp"], "san": derived["san"], "mp": derived["mp"], "luck": int(character["luck"])}, "conditions": [], "notes": [], "derived": derived}
            _write(temporary / "state.json", state)
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
        return name, derived

    def setup(self, operation: str, module: Any = None, characters: Any = None, patch: Any = None, character: Any = None, add_to_session: Any = None, dialogue_turn: int = 0, dialogue_session_id: str = "") -> dict[str, Any]:
        with self._lock:
            if self.load_active():
                raise ValueError("an active session already exists")
            preparation = self.load_preparation() or PreparationState()
            preparation.dialogue = {"session_id": dialogue_session_id, "floor_turn": dialogue_turn, "committed_turn": dialogue_turn}
            if operation == "select":
                self._select(preparation, module, characters)
                self._save_preparation(preparation)
                return {"lifecycle": "preparing", "next_step": "complete_setup", "missing": preparation.missing, "preparation": preparation.to_dict()}
            if operation == "begin_character":
                preparation.character_creation_active = True
                preparation.character_draft = {}
                self._save_preparation(preparation)
                return {"lifecycle": "preparing", "next_step": "collect_character", "missing": ["character"], "preparation": preparation.to_dict()}
            if operation == "update_character":
                if not preparation.character_creation_active:
                    raise ValueError("begin_character must be called before update_character")
                if not isinstance(patch, dict) or not patch:
                    raise ValueError("update_character requires a non-empty patch")
                preparation.character_draft = _deep_merge(preparation.character_draft, patch)
                self._save_preparation(preparation)
                return {"lifecycle": "preparing", "next_step": "continue_character", "character_draft": preparation.character_draft}
            if operation == "finalize_character":
                if not preparation.character_creation_active:
                    raise ValueError("begin_character must be called before finalize_character")
                name, derived = self._finalize_character(character)
                if bool(add_to_session):
                    preparation.characters = unique(preparation.characters + [name])
                preparation.character_creation_active = False
                preparation.character_draft = {}
                self._save_preparation(preparation)
                return {"lifecycle": "preparing", "next_step": "complete_setup", "created_character": name, "derived": derived, "missing": preparation.missing, "preparation": preparation.to_dict()}
            if operation != "start":
                raise ValueError("unknown setup operation")
            self._select(preparation, module, characters)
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
            state = ContextState(
                module=preparation.module,
                characters=preparation.characters,
                locations={name: entry for name in preparation.characters},
                positions={name: "场景入口" for name in preparation.characters},
                scenes={entry: {"phase": "exploration", "npcs": [], "summary": "", "rules": []}},
                character_states=character_states,
                dialogue=preparation.dialogue,
            )
            self.save(state)
            self.preparation_path.unlink(missing_ok=True)
            return {"lifecycle": "active", "next_step": "narrate_opening", "state": state.to_dict()}

    def _actions(self, state: ContextState, rows: Any) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for row in rows or []:
            character, kind = _name(row.get("character"), "character"), str(row.get("kind", ""))
            if character not in state.characters or character in result or kind not in {"act", "pass", "travel"}:
                raise ValueError("action is invalid, duplicate, or has an unknown character")
            if character not in state.eligible():
                raise ValueError(f"{character} cannot act: {state.eligibility[character]['reason'] or 'state restriction'}")
            action = deepcopy(row)
            if kind == "travel":
                destination = _name(action["travel"]["to"], "travel destination")
                self.resolve_scene(state.module, destination)
                action["travel"]["to"] = destination
                previous = state.transits.get(character)
                if previous and previous["to"] != destination:
                    raise ValueError("a character already in transit must continue to the same destination")
            result[character] = action
        return result

    def _scope(self, state: ContextState, scope: Any) -> tuple[set[str], set[str]]:
        if not isinstance(scope, dict) or scope.get("type") not in {"characters", "scenes", "global"}:
            raise ValueError("event must declare a valid scope")
        if scope["type"] == "global":
            return set(state.eligible()), set(state.scenes)
        ids = _list(scope.get("ids"), "scope.ids")
        if not ids:
            raise ValueError("event scope requires ids")
        if scope["type"] == "characters":
            if not set(ids) <= set(state.characters):
                raise ValueError("event scope has an unknown character")
            return set(ids) & set(state.eligible()), {state.locations[name] for name in ids}
        if not set(ids) <= set(state.scenes):
            raise ValueError("event scope has an unloaded scene")
        return {name for name in state.eligible() if state.locations[name] in ids}, set(ids)

    def _make(self, state: ContextState, actions: dict[str, Any], checks: Any, events: Any, rules_needed: list[str]) -> dict[str, Any]:
        global_mode = state.timed()
        people, scenes = (set(state.eligible()), set(state.scenes)) if global_mode else (set(), set())
        causes: list[dict[str, Any]] = []
        for event in events or []:
            event_people, event_scenes = self._scope(state, event["scope"])
            causes.append(deepcopy(event))
            if event.get("response_required", True):
                people |= event_people
                scenes |= event_scenes
        for check in checks or []:
            actors = set(_list(check.get("actors"), "checks.actors"))
            if not actors <= set(state.characters):
                raise ValueError("check has an unknown actor")
            if check["trigger"] == "declared":
                if not actors <= set(actions):
                    raise ValueError("declared checks require actions from every actor")
                people |= actors & set(state.eligible())
            scenes |= {state.locations[name] for name in actors}
        for character, action in actions.items():
            if action["kind"] == "travel":
                people.add(character)
                scenes.add(state.locations[character])
        mode = "global" if global_mode else "scoped" if people else "free"
        if mode == "free":
            people = set(actions)
        suffix = str(state.timeline["tick"] + 1) if global_mode else datetime.now().strftime("%Y%m%d%H%M%S%f")
        return {"id": f"{'global' if global_mode else 'beat'}-{suffix}", "mode": mode, "participants": sorted(people), "scenes": sorted(scenes), "declarations": {}, "checks": {}, "causes": causes, "rules_needed": rules_needed, "context_ready": False}

    @staticmethod
    def _conflicts(state: ContextState, beat: dict[str, Any]) -> None:
        if beat["mode"] == "global":
            return
        people, scenes = set(beat["participants"]), set(beat["scenes"])
        for other in state.pending_beats.values():
            if other.get("mode") == "global" or people & set(other.get("participants", [])) or scenes & set(other.get("scenes", [])):
                raise ValueError("local synchronization overlaps a pending beat")

    def _checks(self, rows: Any, old: dict[str, Any]) -> dict[str, Any]:
        result = dict(old)
        for row in rows or []:
            ident = _name(row.get("id"), "check ID")
            if ident in result:
                raise ValueError("check ID already exists; reuse the saved result instead of rerolling")
            kind = row["kind"]
            roll = _roll(row["dice"], row.get("target") if kind == "ability" else None, row.get("difficulty", "normal"), row.get("bonus", 0), row.get("penalty", 0))
            roll.update({key: deepcopy(value) for key, value in row.items() if key != "id"})
            result[ident] = roll
        return result

    def _rulings(self, state: ContextState, value: Any, allowed: set[str]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for row in value or []:
            character = _name(row.get("character"), "ruling character")
            if character not in state.characters or character not in allowed:
                raise ValueError("ruling character does not belong to this resolution")
            result.append(deepcopy(row))
        return result

    def _apply_items(self, state: ContextState, changes: list[dict[str, Any]], declarations: dict[str, Any]) -> None:
        acting = {name for name, action in declarations.items() if action["kind"] != "pass"}
        for change in changes:
            operation, item_id = change["operation"], _name(change["item_id"], "item ID")
            current = state.items.get(item_id)
            if operation == "acquire":
                character, source = change["character"], change["from_scene"]
                if character not in acting or state.locations.get(character) != source:
                    raise ValueError("acquire requires an acting character currently in from_scene")
                if current and current.get("holder") != {"type": "scene", "id": source}:
                    raise ValueError("item is not available in from_scene")
                state.items[item_id] = {"label": change["label"], "holder": {"type": "character", "id": character}}
            elif operation == "transfer":
                source, target = change["from_character"], change["to_character"]
                if source not in acting or state.locations.get(source) != state.locations.get(target):
                    raise ValueError("transfer requires the holder to act while both characters share a scene")
                if not current or current.get("holder") != {"type": "character", "id": source}:
                    raise ValueError("from_character does not hold the item")
                current["holder"] = {"type": "character", "id": target}
            elif operation == "drop":
                character, target = change["character"], change["to_scene"]
                if character not in acting or state.locations.get(character) != target:
                    raise ValueError("drop requires the holder to act in to_scene")
                if not current or current.get("holder") != {"type": "character", "id": character}:
                    raise ValueError("character does not hold the item")
                current["holder"] = {"type": "scene", "id": target}
            else:
                character = change["character"]
                if character not in acting or not current or current.get("holder") != {"type": "character", "id": character}:
                    raise ValueError("consume requires an acting current holder")
                del state.items[item_id]

    def _apply_travel(self, state: ContextState, beat: dict[str, Any], results: Any) -> list[dict[str, Any]]:
        travel_actions = {name: action for name, action in beat["declarations"].items() if action["kind"] == "travel"}
        rows = results or []
        if len(rows) != len(travel_actions):
            raise ValueError("resolution needs exactly one travel_result for every travel action")
        by_character: dict[str, dict[str, Any]] = {}
        for row in rows:
            character = row["character"]
            if character not in travel_actions or character in by_character:
                raise ValueError("travel_result has an unknown or duplicate character")
            by_character[character] = row
        for character, action in travel_actions.items():
            row = by_character[character]
            destination = action["travel"]["to"]
            status = row["status"]
            if status in {"arrived", "in_transit"} and row["destination"] != destination:
                raise ValueError("travel_result.destination must equal action.travel.to")
            previous = state.transits.get(character)
            required = int(action["travel"].get("required_ticks") or (previous or {}).get("required") or 1)
            progress = int((previous or {}).get("progress", 0)) + (1 if beat["mode"] == "global" else required)
            if status == "arrived":
                if beat["mode"] == "global" and progress < required:
                    raise ValueError("timed travel cannot arrive before required_ticks")
                self.resolve_scene(state.module, destination)
                state.locations[character] = destination
                state.positions[character] = row["position"]
                state.transits.pop(character, None)
                state.scenes.setdefault(destination, {"phase": "exploration", "npcs": [], "summary": "", "rules": []})
            elif status == "blocked":
                state.positions[character] = row["position"]
                state.transits.pop(character, None)
            else:
                if "required_ticks" not in action["travel"] and not previous:
                    raise ValueError("in_transit requires action.travel.required_ticks")
                if progress >= required:
                    raise ValueError("travel has reached required_ticks; resolve it as arrived or blocked")
                state.positions[character] = row["position"]
                state.transits[character] = {"from": state.locations[character], "to": destination, "progress": progress, "required": required}
        return deepcopy(rows)

    def _resolve(self, state: ContextState, beat: dict[str, Any], resolution: Any, turn: int) -> ContextState:
        next_state = deepcopy(state)
        outcomes = resolution["outcomes"]
        check_actors = {name for check in beat.get("checks", {}).values() for name in check.get("actors", [])}
        allowed = set(beat["participants"]) | set(beat["declarations"]) | check_actors
        if not set(outcomes) <= allowed or not set(beat["declarations"]) <= set(outcomes):
            raise ValueError("outcomes must cover every submitted action and no unrelated character")
        rulings = self._rulings(next_state, resolution.get("rulings"), allowed)
        for key in ("known_clues", "unrevealed", "pending"):
            next_state.facts[key] = _delta(next_state.facts[key], (resolution.get("facts") or {}).get(key), f"facts.{key}")
        for character, changes in (resolution.get("knowledge") or {}).items():
            if character not in allowed:
                raise ValueError("knowledge contains an unrelated character")
            next_state.knowledge[character] = _delta(next_state.knowledge[character], changes, f"knowledge.{character}")

        travel_results = self._apply_travel(next_state, beat, resolution.get("travel_results"))
        travel_characters = {name for name, action in beat["declarations"].items() if action["kind"] == "travel"}
        for character, position in (resolution.get("position_updates") or {}).items():
            if character not in allowed or character in travel_characters:
                raise ValueError("position_updates only accepts a resolved non-travel character")
            next_state.positions[character] = str(position)

        character_updates = resolution.get("character_updates") or {}
        for character, update in character_updates.items():
            if character not in allowed:
                raise ValueError("character_updates contains an unrelated character")
            current = next_state.character_states[character]
            current["stats"].update({key: int(value) for key, value in (update.get("stats") or {}).items()})
            current["conditions"] = _delta(current["conditions"], update.get("conditions"), "conditions")
            current["notes"] = _delta(current["notes"], update.get("notes"), "notes")

        item_changes = deepcopy(resolution.get("item_changes") or [])
        self._apply_items(next_state, item_changes, beat["declarations"])

        travel_destinations = {action["travel"]["to"] for action in beat["declarations"].values() if action["kind"] == "travel"}
        for scene, update in (resolution.get("scenes") or {}).items():
            if scene not in set(next_state.scenes) | travel_destinations:
                raise ValueError("scene update targets an unrelated scene")
            self.resolve_scene(next_state.module, scene)
            current = next_state.scenes.setdefault(scene, {"phase": "exploration", "npcs": [], "summary": "", "rules": []})
            if "phase" in update:
                current["phase"] = phase(update["phase"])
            if "summary" in update:
                current["summary"] = str(update["summary"])
            current["npcs"] = _delta(current["npcs"], update.get("npcs"), "scenes.npcs")
            current["rules"] = _delta(current["rules"], update.get("rules"), "scenes.rules")
            unknown = set(current["rules"]).difference(REQUESTABLE_RULES)
            if unknown:
                raise ValueError("unknown scene rule bundle: " + ", ".join(sorted(unknown)))

        for character, value in (resolution.get("eligibility") or {}).items():
            if character not in next_state.characters:
                raise ValueError("eligibility contains an unknown character")
            next_state.eligibility[character] = {"can_act": bool(value["can_act"]), "reason": str(value.get("reason", "")), "until_tick": value.get("until_tick")}

        countdowns = resolution.get("countdowns") or {}
        for ident in _list(countdowns.get("remove"), "countdowns.remove"):
            next_state.timeline["countdowns"].pop(ident, None)
        for ident, value in (countdowns.get("set") or {}).items():
            self._scope(next_state, value["scope"])
            next_state.timeline["countdowns"][_name(ident, "countdown ID")] = {"remaining": int(value["remaining"]), "scope": deepcopy(value["scope"])}

        if beat["mode"] == "global":
            next_state.timeline["tick"] += 1
            for ident, value in list(next_state.timeline["countdowns"].items()):
                value["remaining"] = int(value["remaining"]) - 1
                if value["remaining"] <= 0:
                    del next_state.timeline["countdowns"][ident]

        next_state.pending_beats.pop(beat["id"], None)
        recent = {
            "id": beat["id"], "mode": beat["mode"], "actions": deepcopy(beat["declarations"]), "checks": deepcopy(beat["checks"]),
            "rulings": rulings, "outcomes": deepcopy(outcomes), "facts": deepcopy(resolution.get("facts") or {}),
            "knowledge": deepcopy(resolution.get("knowledge") or {}),
            "travel_results": travel_results, "item_changes": item_changes, "position_updates": deepcopy(resolution.get("position_updates") or {}),
            "character_updates": deepcopy(character_updates),
        }
        next_state.recent_beats = (next_state.recent_beats + [recent])[-8:]
        next_state.dialogue["committed_turn"] = max(next_state.dialogue["committed_turn"], turn)
        occupied = set(next_state.locations.values()) | {transit["to"] for transit in next_state.transits.values()}
        for scene in list(next_state.scenes):
            if scene not in occupied:
                if next_state.scenes[scene]["summary"]:
                    next_state.scene_history[scene] = next_state.scenes[scene]["summary"]
                del next_state.scenes[scene]
        return next_state.normalized()

    @staticmethod
    def _result(status: str, *, next_call: dict[str, Any] | None = None, **values: Any) -> dict[str, Any]:
        operation = "continue" if status == "waiting_for" else "resolve" if status == "needs_resolution" else "narrate"
        default = {"tool": "coc_context_play" if operation != "narrate" else None, "operation": operation}
        return {"status": status, "next_call": next_call or default, **values}

    @staticmethod
    def _continue_next_call(beat: dict[str, Any], missing: list[str]) -> dict[str, Any]:
        return {
            "tool": "coc_context_play",
            "operation": "continue",
            "arguments": {"operation": "continue", "target_beat_id": beat["id"]},
            "actions_required_for": list(missing),
            "rule": "Only append actions for actions_required_for; keep each player's stated intent at the same granularity.",
        }

    @staticmethod
    def _resolve_next_call(state: ContextState, beat: dict[str, Any]) -> dict[str, Any]:
        declarations = beat.get("declarations", {})
        travel_actions = {name: action for name, action in declarations.items() if action.get("kind") == "travel"}
        check_actors = {name for check in beat.get("checks", {}).values() for name in check.get("actors", [])}
        allowed = set(beat.get("participants", [])) | set(declarations) | check_actors
        travel_contracts = []
        for character, action in sorted(travel_actions.items()):
            statuses = ["arrived", "blocked"]
            if "required_ticks" in action.get("travel", {}) or character in state.transits:
                statuses.append("in_transit")
            travel_contracts.append(
                {
                    "character": character,
                    "destination": action["travel"]["to"],
                    "allowed_statuses": statuses,
                    "position_source": "travel_results.position",
                }
            )
        travel_characters = sorted(travel_actions)
        non_travel = sorted(allowed.difference(travel_actions))
        intents = {
            name: (action.get("intent") or "explicit pass")
            for name, action in sorted(declarations.items())
        }
        return {
            "tool": "coc_context_play",
            "operation": "resolve",
            "arguments": {"operation": "resolve", "target_beat_id": beat["id"]},
            "resolution_contract": {
                "outcomes_required_for": sorted(declarations),
                "submitted_intents": intents,
                "travel_results_required": travel_contracts,
                "position_updates": {
                    "allowed_for": non_travel,
                    "forbidden_for": travel_characters,
                    "rule": "Optional in-scene movement only. Omit unchanged characters. A travel character's location and position are fully committed by travel_results.",
                },
                "information_boundary": "Use knowledge[character] for discoveries known only by that character; use facts.known_clues only after all PCs share the information.",
            },
        }

    def resolution_next_call(self, target_beat_id: str) -> dict[str, Any] | None:
        """Return a repair-safe contract for an already-persisted beat."""
        with self._lock:
            state = self.require_active()
            beat = state.pending_beats.get(str(target_beat_id))
            return self._resolve_next_call(state, beat) if beat else None

    def pending_next_call(self, target_beat_id: str) -> dict[str, Any] | None:
        """Rebuild the authoritative next call after resume or trace compaction."""
        with self._lock:
            state = self.require_active()
            beat = state.pending_beats.get(str(target_beat_id))
            if not beat:
                return None
            missing = [name for name in beat.get("participants", []) if name not in beat.get("declarations", {})]
            return self._continue_next_call(beat, missing) if missing else self._resolve_next_call(state, beat)

    def play(self, operation: str, target_beat_id: str | None = None, actions: Any = None, checks: Any = None, events: Any = None, rules_needed: Any = None, resolution: Any = None, dialogue_turn: int = 0) -> dict[str, Any]:
        with self._lock:
            state = self.require_active()
            state.recover_eligibility()
            requested_rules = _list(rules_needed, "rules_needed")
            unknown_rules = set(requested_rules).difference(REQUESTABLE_RULES)
            if unknown_rules:
                raise ValueError("unknown rule bundle: " + ", ".join(sorted(unknown_rules)))
            if operation == "resolve":
                beat = deepcopy(state.pending_beats.get(str(target_beat_id)) or {})
                if not beat:
                    raise ValueError("target_beat_id does not exist")
                next_state = self._resolve(state, beat, resolution, dialogue_turn)
                self.save(next_state)
                recent = next_state.recent_beats[-1]
                return self._result("resolved", beat_id=beat["id"], recent_beat=recent, narration_packet=self._narration_packet(recent))

            actions_map = self._actions(state, actions)
            if operation == "continue":
                beat = deepcopy(state.pending_beats.get(str(target_beat_id)) or {})
                if not beat:
                    raise ValueError("target_beat_id does not exist")
                missing = set(beat["participants"]).difference(beat["declarations"])
                if not set(actions_map) <= missing:
                    raise ValueError("continue only accepts actions from waiting_for characters")
                check_actors = {name for check in checks or [] for name in check.get("actors", [])}
                if not check_actors <= set(actions_map):
                    raise ValueError("continue checks must belong to newly supplied actions")
            elif operation == "submit":
                global_beat = next((value for value in state.pending_beats.values() if value.get("mode") == "global"), None)
                if global_beat:
                    raise ValueError("a global beat is pending; use continue or resolve with its beat_id")
                beat = self._make(state, actions_map, checks, events, requested_rules)
                if beat["mode"] == "global" and state.pending_beats:
                    for pending in state.pending_beats.values():
                        beat["participants"] = sorted(set(beat["participants"]) | set(pending.get("participants", [])))
                        beat["scenes"] = sorted(set(beat["scenes"]) | set(pending.get("scenes", [])))
                        beat["declarations"].update(deepcopy(pending.get("declarations", {})))
                        beat["checks"].update(deepcopy(pending.get("checks", {})))
                        beat["causes"].extend(deepcopy(pending.get("causes", [])))
                        beat["rules_needed"] = unique(beat["rules_needed"] + pending.get("rules_needed", []))
                    state.pending_beats = {}
                else:
                    self._conflicts(state, beat)
            else:
                raise ValueError("unknown play operation")

            for character, action in actions_map.items():
                if beat["mode"] != "free" and character not in beat["participants"]:
                    if operation != "submit" or action["kind"] != "act":
                        raise ValueError("character does not belong to the current synchronization beat")
                beat["declarations"][character] = action
            beat["checks"] = self._checks(checks, beat["checks"])
            beat["rules_needed"] = unique(beat.get("rules_needed", []) + requested_rules)
            missing = [name for name in beat["participants"] if name not in beat["declarations"]]
            if missing:
                state.pending_beats[beat["id"]] = beat
                self.save(state)
                return self._result("waiting_for", next_call=self._continue_next_call(beat, missing), beat_id=beat["id"], waiting_for=missing)

            destinations = unique([action["travel"]["to"] for action in beat["declarations"].values() if action["kind"] == "travel" and action["travel"]["to"] not in state.scenes])
            context_rules = sorted(set(beat.get("rules_needed", [])).difference(select_rule_bundles(state)))
            if (destinations or context_rules) and not beat.get("context_ready"):
                beat["context_ready"] = True
                state.pending_beats[beat["id"]] = beat
                self.save(state)
                return self._result("needs_resolution", next_call=self._resolve_next_call(state, beat), reason="context", beat_id=beat["id"], destinations=[{"scene": name, "was_loaded": False} for name in destinations], rules_loaded=context_rules, checks=beat["checks"])
            if beat["checks"]:
                state.pending_beats[beat["id"]] = beat
                self.save(state)
                return self._result("needs_resolution", next_call=self._resolve_next_call(state, beat), reason="checks", beat_id=beat["id"], checks=beat["checks"])
            if resolution is None:
                state.pending_beats[beat["id"]] = beat
                self.save(state)
                return self._result("needs_resolution", next_call=self._resolve_next_call(state, beat), reason="resolution", beat_id=beat["id"])
            next_state = self._resolve(state, beat, resolution, dialogue_turn)
            self.save(next_state)
            recent = next_state.recent_beats[-1]
            return self._result("resolved", beat_id=beat["id"], recent_beat=recent, narration_packet=self._narration_packet(recent))

    @staticmethod
    def _narration_packet(beat: dict[str, Any]) -> dict[str, Any]:
        checks = {ident: value for ident, value in beat.get("checks", {}).items() if not value.get("hidden", False)}
        known_facts = (beat.get("facts") or {}).get("known_clues", {})
        return {
            "actions": beat.get("actions", {}), "checks": checks, "rulings": beat.get("rulings", []), "outcomes": beat.get("outcomes", {}),
            "facts": {"known_clues": known_facts} if known_facts else {}, "knowledge": beat.get("knowledge", {}),
            "travel_results": beat.get("travel_results", []), "item_changes": beat.get("item_changes", []),
            "instruction": "Narrate only this packet and loaded visible scene facts. Use exact character names, never second-person PC pronouns.",
        }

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
                    _write(temporary / "manifest.json", {"schema_version": 4, "id": save_name, "label": label or f"{state.module} {now:%Y-%m-%d %H:%M}", "saved_at": now.isoformat(timespec="seconds")})
                    _write(temporary / "context_state.json", state.to_dict())
                    os.replace(temporary, destination)
                finally:
                    if temporary.exists():
                        shutil.rmtree(temporary)
                if close:
                    self.state_path.unlink(missing_ok=True)
                    self.preparation_path.unlink(missing_ok=True)
                return {"id": save_name, "closed": bool(close), "pending_beats": list(state.pending_beats), "next_step": "session_complete"}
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
