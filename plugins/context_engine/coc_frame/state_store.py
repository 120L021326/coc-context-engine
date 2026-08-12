"""Schema v6 lifecycle, intent-program, action-gate, Form v11, and event storage."""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import tempfile
import threading
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

from .character_creation import CharacterConceptViolation, character_creation_policy, validate_character_concept
from .character_store import CharacterStore, carried_item_labels, mechanics_from_profile, profile_from_character
from .coc_adapter import COC7E_ADAPTER
from .errors import CocPublicError, UnknownAbilityError
from .model import ContextState, SetupState, WorldState, phase, unique
from .routing import REQUESTABLE_RULES, select_rule_bundles
from .standard_skills import NON_IMPROVABLE_SKILLS, standard_skill_record, standard_skill_value
from .state_contract import EFFECT_KINDS
from .trpg_kernel import IntentProgramError, compile_intent_programs, program_step


class PlayerTurnAlreadyStructuredError(ValueError):
    """A player message may create or extend action gates only once."""

    next_step = "wait_for_player"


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


def _dice_max(expr: Any) -> int:
    text = str(expr).strip().lower().replace(" ", "")
    if re.fullmatch(r"\d+", text): return int(text)
    match = re.fullmatch(r"(\d*)d(\d+)([+-]\d+)?", text)
    if not match: raise ValueError("SAN loss supports a non-negative integer or NdM with optional modifier")
    number, sides, modifier = int(match.group(1) or 1), int(match.group(2)), int(match.group(3) or 0)
    return max(0, number * sides + modifier)


def _loss_roll(expr: Any, *, maximum: bool = False) -> tuple[int, dict[str, Any]]:
    text = str(expr).strip().lower().replace(" ", "")
    if re.fullmatch(r"\d+", text): return int(text), {"expression": text, "total": int(text), "detail": {"fixed": True}}
    if maximum:
        total = _dice_max(text); return total, {"expression": text, "total": total, "detail": {"maximum": True}}
    rolled = _roll(text); return max(0, int(rolled["total"])), rolled


class StateStore:
    def __init__(self, coc_root: str | Path):
        self.coc_root = Path(coc_root).resolve()
        self.saves_dir = self.coc_root / "saves"
        self.state_path = self.saves_dir / "context_state.json"
        self.events_path = self.saves_dir / "events.jsonl"
        self.event_index_path = self.saves_dir / "event_index.json"
        self.sessions_dir = self.saves_dir / "sessions"
        self.characters = CharacterStore(self.saves_dir)
        self._lock = threading.RLock()

    def guide_dir(self, module: str) -> Path:
        return self.coc_root / "build" / "guides" / _name(module, "module")

    def resolve_scene(self, module: str, scene: str, must_exist: bool = True) -> Path:
        root = self.guide_dir(module).resolve()
        path = (root / _name(scene, "scene")).resolve()
        try: path.relative_to(root)
        except ValueError as exc: raise ValueError("scene escapes guide directory") from exc
        if must_exist and not path.is_file(): raise FileNotFoundError(f"guide scene does not exist: {scene}")
        return path

    def load_manifest(self, module: str) -> dict[str, Any]:
        path = self.guide_dir(module) / "manifest.json"
        if not path.is_file(): raise FileNotFoundError(f"module lacks manifest.json: {module}")
        value = json.loads(path.read_text(encoding="utf-8"))
        if value.get("schema_version") != 1 or not value.get("entry_scene") or value.get("id") != module: raise ValueError("guide manifest is invalid or its id does not match the guide directory")
        self.resolve_scene(module, value["entry_scene"])
        self._opening_hooks(value)
        character_creation_policy(value)
        return value

    @staticmethod
    def _opening_hooks(manifest: dict[str, Any]) -> list[dict[str, Any]]:
        """Return validated player-safe opening hooks from a current manifest."""
        source = manifest.get("opening_hooks")
        if not isinstance(source, list) or not source:
            raise ValueError("manifest.opening_hooks must be a non-empty array")
        result: list[dict[str, Any]] = []; identifiers: set[str] = set(); defaults = 0
        for index, row in enumerate(source):
            if not isinstance(row, dict) or set(row) != {"id", "label", "premise", "fit", "default"}:
                raise ValueError(f"manifest.opening_hooks[{index}] requires exactly id, label, premise, fit, and default")
            ident = _name(row.get("id"), "opening hook id")
            if ident in identifiers: raise ValueError("manifest opening hook IDs must be unique")
            identifiers.add(ident); is_default = bool(row.get("default")); defaults += int(is_default)
            result.append({"id": ident, "label": _name(row.get("label"), "opening hook label"), "premise": _name(row.get("premise"), "opening hook premise"), "fit": _name(row.get("fit"), "opening hook fit"), "default": is_default})
        if defaults != 1: raise ValueError("manifest.opening_hooks requires exactly one default=true")
        return result

    def module_catalog(self) -> list[dict[str, Any]]:
        """Return validated spoiler-free module rows with copyable setup calls."""
        result: list[dict[str, Any]] = []
        root = self.coc_root / "build" / "guides"
        for path in sorted(root.iterdir() if root.is_dir() else [], key=lambda item: item.name.casefold()):
            if not path.is_dir():
                continue
            try:
                manifest = self.load_manifest(path.name)
            except (ValueError, FileNotFoundError, json.JSONDecodeError):
                continue
            result.append({
                "id": path.name,
                "title": str(manifest.get("title", path.name)),
                "player_summary": str(manifest.get("player_summary", "")),
                "setup_call": {"operation": "select", "module": path.name},
            })
        return result

    def resolve_module_reference(self, value: Any) -> str:
        """Resolve an exact catalog id or exact display title to one canonical id."""
        reference = _name(value, "module")
        rows = self.module_catalog()
        direct = [row["id"] for row in rows if row["id"] == reference]
        if direct:
            return direct[0]
        matches = [row["id"] for row in rows if row["title"] == reference]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"module title is ambiguous: {reference}; matching ids: {', '.join(matches)}")
        available = ", ".join(row["id"] for row in rows) or "(none)"
        raise FileNotFoundError(f"unknown module id or exact title: {reference}; available module ids: {available}")

    def character_catalog(self) -> list[dict[str, Any]]:
        return [
            {"name": name, "has_core": self.characters.core_path(name).is_file(), "canonical": self.characters.profile_path(name).is_file()}
            for name in self.characters.list_names()
        ]

    def setup_choices(self, setup: SetupState) -> dict[str, Any]:
        manifest = self.load_manifest(setup.module_id) if setup.module_id else None
        policy = character_creation_policy(manifest)
        result: dict[str, Any] = {
            "rule_options": deepcopy(setup.rule_options),
            "rule_options_source": "player_explicit" if setup.rule_options_explicit else "engine_defaults",
            "character_creation_policy": policy,
        }
        if setup.module_id:
            assert manifest is not None
            result["selected_module"] = {
                "id": setup.module_id,
                "title": str(manifest.get("title", setup.module_id)),
                "player_summary": str(manifest.get("player_summary", "")),
                "opening_hooks": self._opening_hooks(manifest),
                "character_creation_policy": policy,
            }
        if "characters" in setup.missing:
            result["available_characters"] = self.character_catalog()
            result["character_selection_template"] = {"operation": "select", "characters": ["<copy one or more available character names>"]}
        return result

    def character_core_path(self, name: str) -> Path:
        return self.characters.core_path(_name(name, "character"))

    def character_state_path(self, name: str) -> Path:
        return self.characters.profile_path(_name(name, "character"))

    def _read_events(self, path: Path | None = None) -> list[dict[str, Any]]:
        source = path or self.events_path
        if not source.is_file(): return []
        result = []
        for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip(): continue
            try: result.append(json.loads(line))
            except json.JSONDecodeError as exc: raise ValueError(f"event ledger is corrupt at line {number}") from exc
        return result

    @staticmethod
    def _event_references(event: dict[str, Any]) -> dict[str, list[str]]:
        """Build structural references only; narrative strings are never indexed."""
        characters: set[str] = set()
        scenes: set[str] = set()
        entities: set[str] = set()
        gate = event.get("gate") or {}
        characters.update(str(value) for value in (event.get("characters") or []))
        if isinstance(event.get("scene_id"), str):
            scenes.add(str(event["scene_id"]))
        characters.update(str(value) for value in (gate.get("required_characters") or []))
        characters.update(str(value) for value in (gate.get("step_refs_by_character") or {}))
        scenes.update(str(value) for value in (gate.get("scene_ids") or []))
        for action in (event.get("executed_actions") or {}).values():
            if not isinstance(action, dict):
                continue
            if action.get("character"):
                characters.add(str(action["character"]))
            travel = action.get("travel") or {}
            if travel.get("to"):
                scenes.add(str(travel["to"]))
        for program in (event.get("intent_programs_after") or {}).values():
            if isinstance(program, dict) and program.get("character"):
                characters.add(str(program["character"]))

        def visit(value: Any, parent: str = "") -> None:
            if isinstance(value, dict):
                if value.get("type") in {"character", "npc", "scene", "item", "fact", "thread"} and value.get("id"):
                    ident = str(value["id"]); entities.add(ident)
                    if value["type"] == "character": characters.add(ident)
                    if value["type"] == "scene": scenes.add(ident)
                for key, child in value.items():
                    if key == "character" and isinstance(child, str): characters.add(child)
                    elif key in {"scene_id", "origin_scene_id", "destination_scene_id"} and isinstance(child, str): scenes.add(child)
                    elif key.endswith("_id") and isinstance(child, str): entities.add(child)
                    visit(child, key)
            elif isinstance(value, list):
                for child in value: visit(child, parent)

        visit(event.get("effects") or [])
        return {"characters": sorted(characters), "scenes": sorted(scenes), "entities": sorted(entities)}

    def _rebuild_event_index(self, ledger_path: Path | None = None, index_path: Path | None = None) -> dict[str, Any]:
        ledger = ledger_path or self.events_path; index_file = index_path or self.event_index_path
        entries: list[dict[str, Any]] = []
        if ledger.is_file():
            with ledger.open("rb") as handle:
                while True:
                    offset = handle.tell(); line = handle.readline()
                    if not line: break
                    if not line.strip(): continue
                    try: event = json.loads(line.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc: raise ValueError(f"event ledger is corrupt at byte {offset}") from exc
                    entries.append({"sequence": int(event.get("sequence", len(entries) + 1)), "event_id": str(event.get("event_id", "")), "offset": offset, "length": len(line), **self._event_references(event)})
        index = {"schema_version": 1, "ledger_size": ledger.stat().st_size if ledger.is_file() else 0, "entries": entries}
        _write(index_file, index); return index

    def _event_index(self, ledger_path: Path | None = None, index_path: Path | None = None) -> dict[str, Any]:
        ledger = ledger_path or self.events_path; index_file = index_path or self.event_index_path
        size = ledger.stat().st_size if ledger.is_file() else 0
        if index_file.is_file():
            try:
                index = json.loads(index_file.read_text(encoding="utf-8"))
                if index.get("schema_version") == 1 and int(index.get("ledger_size", -1)) == size: return index
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        return self._rebuild_event_index(ledger, index_file)

    def _append_event(self, event: dict[str, Any]) -> None:
        self.events_path.parent.mkdir(parents=True, exist_ok=True)
        encoded = (json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        with self.events_path.open("ab") as handle:
            offset = handle.tell(); handle.write(encoded); handle.flush(); os.fsync(handle.fileno())
        try:
            index = self._event_index()
            # _event_index may already include the just-appended line after rebuilding.
            if not index["entries"] or int(index["entries"][-1]["offset"]) != offset:
                index["entries"].append({"sequence": int(event.get("sequence", len(index["entries"]) + 1)), "event_id": str(event.get("event_id", "")), "offset": offset, "length": len(encoded), **self._event_references(event)})
            index["ledger_size"] = self.events_path.stat().st_size; _write(self.event_index_path, index)
        except OSError:
            # The ledger is authoritative; a missing/stale derived index is rebuilt on demand.
            self.event_index_path.unlink(missing_ok=True)

    def relevant_events(self, reference_ids: set[str], *, recent: int = 12) -> list[dict[str, Any]]:
        index = self._event_index(); entries = index.get("entries", [])
        selected: list[dict[str, Any]] = []
        for entry in entries:
            refs = set(entry.get("characters", [])) | set(entry.get("scenes", [])) | set(entry.get("entities", []))
            if refs.intersection(reference_ids): selected.append(entry)
        selected_ids = {int(row["sequence"]) for row in selected}
        if recent > 0:
            selected.extend(row for row in entries[-recent:] if int(row["sequence"]) not in selected_ids)
        selected.sort(key=lambda row: int(row["sequence"]))
        if not self.events_path.is_file(): return []
        result: list[dict[str, Any]] = []
        with self.events_path.open("rb") as handle:
            for entry in selected:
                handle.seek(int(entry["offset"])); line = handle.read(int(entry["length"]))
                result.append(json.loads(line.decode("utf-8")))
        return result

    def load_state(self) -> ContextState:
        with self._lock:
            if not self.state_path.is_file():
                return ContextState()
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            state = ContextState.from_dict(raw)
            if state.is_active and state.world:
                for name in state.world.characters:
                    self.characters.load(name)
            events = self._read_events()
            tail = [event for event in events if int(event.get("sequence", 0)) > state.event_cursor]
            for event in tail:
                if not state.is_active or not state.world: raise ValueError("event ledger tail exists without an active world")
                self._apply_event_replay(state.world, event)
                state.event_cursor = int(event["sequence"])
                state.state_version = max(state.state_version, int(event.get("state_version_after", state.state_version)))
            if tail: self.save(state)
            return state

    def load_active(self) -> ContextState | None:
        state = self.load_state()
        return state if state.is_active else None

    def load_preparation(self) -> SetupState | None:
        state = self.load_state()
        return state.setup if state.lifecycle_state == "preparing" else None

    def require_active(self) -> ContextState:
        state = self.load_state()
        if not state.is_active: raise ValueError("lifecycle_state must be active")
        return state

    def save(self, state: ContextState) -> ContextState:
        _write(self.state_path, state.to_dict())
        return state

    def _commit_state(self, state: ContextState) -> ContextState:
        state.next_version()
        if state.is_active and state.world:
            for gate in state.world.pending_action_gates.values():
                form = gate.get("resolution_form")
                if isinstance(form, dict):
                    form["state_version"] = state.state_version
                    form["form_hash"] = self._form_digest(form)
        return self.save(state)

    def bind_dialogue_session(self, session_id: str) -> None:
        state = self.load_state()
        cursor = state.world.dialogue_cursor if state.is_active and state.world else state.setup.dialogue_cursor if state.setup else None
        if cursor is not None and cursor["session_id"] != session_id:
            cursor.update(session_id=session_id, floor_turn=0, committed_turn=0)
            self._commit_state(state)

    def catalog(self, kinds: Any) -> dict[str, Any]:
        if self.load_state().lifecycle_state != "idle": raise ValueError("catalog requires lifecycle_state=idle")
        selected = _list(kinds, "kinds")
        if not selected or not set(selected) <= {"modules", "characters", "saves"}: raise ValueError("kinds must be a non-empty subset of modules, characters, saves")
        result: dict[str, Any] = {}
        if "modules" in selected:
            result["modules"] = self.module_catalog()
        if "characters" in selected:
            result["characters"] = self.character_catalog()
        if "saves" in selected:
            result["saves"] = []
            for path in sorted(self.sessions_dir.iterdir() if self.sessions_dir.is_dir() else [], key=lambda item: item.name, reverse=True):
                try:
                    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
                    if manifest.get("schema_version") != 6:
                        raise ValueError("save manifest is not schema v6")
                    raw = json.loads((path / "context_state.json").read_text(encoding="utf-8"))
                    parsed = ContextState.from_dict(raw)
                    if not parsed.is_active or not parsed.world:
                        raise ValueError("save does not contain an active world")
                    module, characters = parsed.world.module_id, parsed.world.characters
                    result["saves"].append({"id": manifest["id"], "label": manifest["label"], "module": module, "characters": characters, "saved_at": manifest["saved_at"]})
                except Exception: pass
        sections: list[str] = []
        if "modules" in result:
            rows = []
            for module in result["modules"]:
                title, module_id = str(module["title"]), str(module["id"])
                label = title if title == module_id else f"{title}（模组 ID：{module_id}）"
                rows.append(f"- {label}：{module['player_summary']}")
            sections.append("可用模组：\n" + ("\n".join(rows) if rows else "（暂无）"))
        if "characters" in result:
            rows = [f"- {row['name']}" for row in result["characters"]]
            sections.append("可用角色：\n" + ("\n".join(rows) if rows else "（暂无，可先建卡）"))
        if "saves" in result:
            rows = [f"- {row['label']}（存档 ID：{row['id']}）" for row in result["saves"]]
            sections.append("可用存档：\n" + ("\n".join(rows) if rows else "（暂无）"))
        delivery = "\n\n".join(sections) + "\n\n请选择模组和一名或多名现有角色；也可以明确要求建卡或恢复某个存档。"
        return {**result, "next_step": "show_catalog", "delivery_text": delivery}

    def _select(self, setup: SetupState, module: Any, characters: Any) -> None:
        if module is not None:
            setup.module_id = self.resolve_module_reference(module)
        if characters is not None:
            setup.characters = [_name(name, "character") for name in _list(characters, "characters")]
            for name in setup.characters:
                if not self.character_core_path(name).is_file(): raise FileNotFoundError(f"character card does not exist: {name}")

    @staticmethod
    def _validate_character_candidate(candidate: dict[str, Any], concept_assessment: Any, policy: dict[str, Any]) -> dict[str, Any]:
        try:
            return validate_character_concept(candidate, concept_assessment, policy)
        except CharacterConceptViolation as exc:
            raise CocPublicError(
                exc.code,
                exc.message,
                path="concept_assessment",
                next_step="wait_for_player",
            ) from exc

    def _finalize_character(self, value: Any, concept_assessment: Any, policy: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if not isinstance(value, dict): raise ValueError("character must be an object")
        character = deepcopy(value); name = _name(character.get("name"), "character")
        required = {"STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU"}
        if not isinstance(character.get("attributes"), dict) or set(character["attributes"]) != required: raise ValueError("character.attributes must contain exactly STR, CON, SIZ, DEX, APP, INT, POW, EDU")
        if not str(character.get("occupation", "")).strip() or not isinstance(character.get("skills"), dict): raise ValueError("character requires occupation and skills")
        if not isinstance(character.get("background"), dict) or len([v for v in character["background"].values() if str(v).strip()]) < 2: raise ValueError("character requires at least two non-empty background entries")
        if not isinstance(character.get("equipment"), list): raise ValueError("character requires equipment array")
        concept = self._validate_character_candidate(character, concept_assessment, policy)
        root, target = self.saves_dir / "characters", self.saves_dir / "characters" / name
        if target.exists() or (root / f"{name}.md").exists(): raise FileExistsError(f"character already exists and will not be overwritten: {name}")
        character["name"] = name; profile = self.characters.create(profile_from_character(character, concept))
        return name, profile["derived"]

    def setup(self, operation: str, module: Any = None, characters: Any = None, patch: Any = None, character: Any = None, concept_assessment: Any = None, add_to_session: Any = None, rule_options: Any = None, opening: Any = None, dialogue_turn: int = 0, dialogue_session_id: str = "") -> dict[str, Any]:
        with self._lock:
            state = self.load_state()
            if state.lifecycle_state == "active": raise ValueError("setup is unavailable while lifecycle_state=active")
            if state.lifecycle_state == "idle": state = ContextState(state_version=state.state_version, lifecycle_state="preparing", setup=SetupState())
            setup = state.setup
            cursor = setup.dialogue_cursor
            if dialogue_turn > 0 and cursor.get("session_id") == dialogue_session_id and int(cursor.get("committed_turn", 0)) >= dialogue_turn:
                raise PlayerTurnAlreadyStructuredError("this player message already completed one setup operation; wait for new player input")
            setup.dialogue_cursor = {"session_id": dialogue_session_id, "floor_turn": dialogue_turn, "committed_turn": dialogue_turn}
            if operation == "select":
                self._select(setup, module, characters)
                if rule_options is not None:
                    setup.rule_options = deepcopy(rule_options); setup.rule_options_explicit = True
                next_step = "complete_setup"
            elif operation == "begin_character":
                if patch is not None and (not isinstance(patch, dict) or not patch): raise ValueError("begin_character.patch must be a non-empty object")
                if patch is not None and concept_assessment is None: raise ValueError("begin_character.patch requires concept_assessment")
                candidate = deepcopy(patch or {})
                policy = character_creation_policy(self.load_manifest(setup.module_id) if setup.module_id else None)
                concept = self._validate_character_candidate(candidate, concept_assessment, policy) if concept_assessment is not None else {}
                setup.character_creation_active = True; setup.character_draft = candidate; setup.character_concept_assessment = concept
                next_step = "continue_character" if candidate else "collect_character"
            elif operation == "update_character":
                if not setup.character_creation_active: raise ValueError("begin_character must be called before update_character")
                if not isinstance(patch, dict) or not patch: raise ValueError("update_character requires a non-empty patch")
                candidate = _deep_merge(setup.character_draft, patch)
                policy = character_creation_policy(self.load_manifest(setup.module_id) if setup.module_id else None)
                concept = self._validate_character_candidate(candidate, concept_assessment, policy)
                setup.character_draft = candidate; setup.character_concept_assessment = concept; next_step = "continue_character"
            elif operation == "finalize_character":
                if not setup.character_creation_active: raise ValueError("begin_character must be called before finalize_character")
                policy = character_creation_policy(self.load_manifest(setup.module_id) if setup.module_id else None)
                name, derived = self._finalize_character(character, concept_assessment, policy)
                if bool(add_to_session): setup.characters = unique(setup.characters + [name])
                setup.character_creation_active = False; setup.character_draft = {}; setup.character_concept_assessment = {}; self._commit_state(state)
                return {"lifecycle_state": "preparing", "next_step": "complete_setup", "created_character": name, "derived": derived, "missing": setup.missing, "setup": setup.to_dict(), **self.setup_choices(setup)}
            elif operation == "start":
                self._select(setup, module, characters)
                if rule_options is not None:
                    setup.rule_options = deepcopy(rule_options); setup.rule_options_explicit = True
                if setup.character_creation_active: raise ValueError("cannot start while character creation is unfinished")
                if setup.missing: raise ValueError("cannot start; missing " + ", ".join(setup.missing))
                manifest = self.load_manifest(setup.module_id); entry = manifest["entry_scene"]
                hooks = self._opening_hooks(manifest)
                if opening is None:
                    selected_hook = next(row for row in hooks if row["default"])
                    motives = {
                        name: f"参与开场‘{selected_hook['label']}’：{selected_hook['premise']}"
                        for name in setup.characters
                    }
                else:
                    if not isinstance(opening, dict) or set(opening) != {"hook_id", "character_motives"}: raise ValueError("opening requires exactly hook_id and character_motives")
                    hook_id = _name(opening.get("hook_id"), "opening hook ID")
                    selected_hook = next((row for row in hooks if row["id"] == hook_id), None)
                    if selected_hook is None: raise ValueError("opening.hook_id is not present in the selected module manifest")
                    raw_motives = opening.get("character_motives")
                    if not isinstance(raw_motives, dict) or set(raw_motives) != set(setup.characters): raise ValueError("opening.character_motives must cover exactly the selected characters")
                    motives = {name: _name(raw_motives[name], f"opening motive for {name}") for name in setup.characters}
                mechanics: dict[str, Any] = {}
                for name in setup.characters:
                    mechanics[name] = mechanics_from_profile(self.characters.load(name))
                opening_event_id = "session-start"
                opening_facts = {
                    "opening-premise": {"statement": selected_hook["premise"], "subject_refs": [{"type": "scene", "id": entry}], "disclosure": {"scope": "all_characters"}, "source_event_id": opening_event_id},
                    **{
                        f"opening-motive:{name}": {"statement": f"{name}{motive}", "subject_refs": [{"type": "character", "id": name}, {"type": "scene", "id": entry}], "disclosure": {"scope": "all_characters"}, "source_event_id": opening_event_id}
                        for name, motive in motives.items()
                    },
                }
                world = WorldState(
                    module_id=setup.module_id, characters=setup.characters,
                    character_whereabouts={name: {"status": "at_scene", "scene_id": entry, "position_note": "场景入口"} for name in setup.characters},
                    scene_records={entry: {"status": "active", "phase": "exploration", "npc_ids": [], "summary": "", "rule_bundle_ids": []}},
                    world_facts=opening_facts, character_mechanics=mechanics, rule_options=setup.rule_options, dialogue_cursor=setup.dialogue_cursor,
                )
                state.lifecycle_state = "active"; state.setup = None; state.world = world; state.event_cursor = 1
                opening_event = {"schema_version": 1, "sequence": 1, "event_id": opening_event_id, "kind": "session_started", "module_id": world.module_id, "characters": list(world.characters), "scene_id": entry, "opening": {"hook_id": selected_hook["id"], "premise": selected_hook["premise"], "character_motives": motives}, "created_at": datetime.now().astimezone().isoformat(timespec="seconds"), "state_version_after": state.state_version + 1}
                self.events_path.unlink(missing_ok=True); self.event_index_path.unlink(missing_ok=True)
                try:
                    self._append_event(opening_event); self._commit_state(state)
                except Exception:
                    self.events_path.unlink(missing_ok=True); self.event_index_path.unlink(missing_ok=True); raise
                return {"lifecycle_state": "active", "next_step": "narrate_opening", "opening": deepcopy(opening_event["opening"]), "state": state.to_dict()}
            else: raise ValueError("unknown setup operation")
            self._commit_state(state)
            return {"lifecycle_state": "preparing", "next_step": next_step, "missing": setup.missing, "setup": setup.to_dict(), **self.setup_choices(setup)}

    def _scope(self, world: WorldState, scope: Any) -> tuple[set[str], set[str]]:
        if not isinstance(scope, dict) or scope.get("type") not in {"characters", "scenes", "global"}: raise ValueError("event must declare a valid scope")
        if scope["type"] == "global": return set(world.eligible_characters()), set(world.referenced_scene_ids())
        ids = _list(scope.get("ids"), "scope.ids")
        if not ids: raise ValueError("event scope requires ids")
        if scope["type"] == "characters":
            if not set(ids) <= set(world.characters): raise ValueError("event scope has an unknown character")
            return set(ids) & set(world.eligible_characters()), {world.character_scene(name) for name in ids}
        if not set(ids) <= set(world.scene_records): raise ValueError("event scope has an unknown scene")
        return {name for name in world.eligible_characters() if world.character_scene(name) in ids}, set(ids)

    @staticmethod
    def _ability_value(world: WorldState, character: str, reference: Any) -> tuple[str, int, str, str]:
        if character not in world.characters or not isinstance(reference, dict): raise ValueError("ability check has an unknown character or ability_ref")
        mechanics = world.character_mechanics[character]; kind, ident = str(reference.get("kind", "")), str(reference.get("id", ""))
        if kind == "attribute":
            if ident not in mechanics.get("attributes", {}): raise ValueError(f"{character} has no attribute {ident} in character.json")
            return ident, int(mechanics["attributes"][ident]), "attribute", "profile"
        if kind == "skill":
            skill = mechanics.get("skills", {}).get(ident)
            if isinstance(skill, dict):
                return str(skill.get("label", ident)), int(skill.get("value", 0)), "skill", "profile"
            standard = standard_skill_value(ident, mechanics.get("attributes", {}))
            if standard:
                return standard[0], standard[1], "skill", "standard_base"
            raise UnknownAbilityError()
        raise ValueError("ability_ref.kind must be skill or attribute")

    @staticmethod
    def _check_characters(check: dict[str, Any]) -> set[str]:
        result = set(str(name) for name in check.get("actors", []) if str(name))
        if check.get("character"): result.add(str(check["character"]))
        opponent = check.get("opponent") or {}
        if opponent.get("kind") == "character" and opponent.get("character"): result.add(str(opponent["character"]))
        return result

    def _checks(self, world: WorldState, rows: Any, existing: dict[str, Any]) -> dict[str, Any]:
        result = dict(existing)
        for check_index, row in enumerate(rows or []):
            ident = _name(row.get("id"), "check ID")
            if ident in result: raise ValueError("check ID already exists; reuse the saved result instead of rerolling")
            kind = row["kind"]
            if kind in {"ability", "opposed"}:
                character = str(row["character"])
                try:
                    label, target, ability_kind, ability_source = self._ability_value(world, character, row["ability_ref"])
                except UnknownAbilityError as exc:
                    raise UnknownAbilityError(path=f"checks[{check_index}].ability_ref.id") from exc
                roll = _roll(row["dice"], target, row.get("difficulty", "normal"), row.get("bonus", 0), row.get("penalty", 0))
                roll.update({key: deepcopy(row[key]) for key in ("kind", "character", "ability_ref", "trigger", "purpose", "hidden", "adjudication_basis", "development_context", "bonus", "penalty", "stakes", "push_stakes") if key in row})
                roll.update(ability=label, ability_kind=ability_kind, ability_source=ability_source)
                if kind == "opposed":
                    opponent = row["opponent"]
                    if opponent["kind"] == "character":
                        try:
                            opponent_label, opponent_target, opponent_ability_kind, opponent_ability_source = self._ability_value(world, str(opponent["character"]), opponent["ability_ref"])
                        except UnknownAbilityError as exc:
                            raise UnknownAbilityError(path=f"checks[{check_index}].opponent.ability_ref.id") from exc
                        opponent_name = str(opponent["character"])
                    else:
                        opponent_label, opponent_target, opponent_name, opponent_ability_kind, opponent_ability_source = str(opponent["ability"]), int(opponent["target"]), str(opponent["label"]), "npc", "keeper_submitted"
                    opponent_roll = _roll("1d100", opponent_target)
                    ranks = {"fumble": 0, "fail": 1, "success": 2, "hard": 3, "extreme": 4, "critical": 5}
                    # CoC opposed ties compare success level, then the higher
                    # ability value, and only then the lower die result.
                    actor_key = (ranks.get(str(roll.get("level")), 0), int(target), -int(roll["total"]))
                    opponent_key = (ranks.get(str(opponent_roll.get("level")), 0), int(opponent_target), -int(opponent_roll["total"]))
                    actor_won = actor_key > opponent_key
                    draw = actor_key == opponent_key
                    winner_character = character if actor_won else (opponent_name if opponent["kind"] == "character" and not draw else "")
                    winner_ref = deepcopy(row["ability_ref"] if actor_won else opponent.get("ability_ref")) if winner_character else None
                    winner_kind = ability_kind if actor_won else opponent_ability_kind
                    roll.update(opponent=deepcopy(opponent), opponent_name=opponent_name, opponent_ability=opponent_label, opponent_ability_source=opponent_ability_source, opponent_roll=opponent_roll, actor_won=actor_won, draw=draw, passed=actor_won, winner_character=winner_character, winner_ability_ref=winner_ref, winner_ability_kind=winner_kind)
            else:
                roll = _roll(row["dice"]); roll.update({key: deepcopy(row[key]) for key in ("kind", "actors", "trigger", "purpose", "hidden") if key in row})
            result[ident] = roll
        return result

    def _sanity_requests(self, world: WorldState, rows: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        results: dict[str, Any] = {}; locked: list[dict[str, Any]] = []
        provisional = {name: deepcopy(world.character_mechanics[name]) for name in world.characters}
        for request in rows or []:
            ident = _name(request.get("id"), "sanity request ID")
            if ident in results: raise ValueError("sanity request IDs must be unique")
            character = _name(request.get("character"), "character")
            if character not in world.characters: raise ValueError("sanity request has an unknown character")
            mechanics = provisional[character]; stats, sanity = mechanics["stats"], mechanics["sanity"]
            if "san" not in stats or "INT" not in mechanics.get("attributes", {}): raise ValueError(f"{character} requires SAN and INT in character.json")
            before = int(stats["san"]); day_id = str(request["day_id"])
            if sanity.get("day_id") != day_id:
                sanity.update(day_id=day_id, day_start_san=before, day_loss=0)
            component_rows = request.get("components")
            check_roll = None; branch = "direct"; maximum = False
            if request["kind"] == "check" and component_rows is None:
                check_roll = _roll("1d100", before)
                branch = "success" if check_roll["passed"] else "failure"
                maximum = check_roll.get("level") == "fumble"
            hardening_applied = bool(world.rule_options["sanity"]["mental_hardening"] and sanity.get("mental_hardening"))
            if component_rows is not None:
                if request["kind"] != "check" or not world.rule_options["sanity"]["multiple_checks"]:
                    raise ValueError("multiple SAN components require rule_options.sanity.multiple_checks=true")
                source_ids = [str(row.get("source", {}).get("id", "")) for row in component_rows]
                if len(source_ids) != len(set(source_ids)): raise ValueError("multiple SAN components require unique source IDs")
                candidates = []
                for component in component_rows:
                    component_source = component["source"]
                    component_id = _name(component_source.get("id"), "SAN source ID")
                    component_label = str(component_source.get("label", "")).strip()
                    if not component_label: raise ValueError("SAN source requires label")
                    component_check = _roll("1d100", before)
                    component_branch = "success" if component_check["passed"] else "failure"
                    component_maximum = component_check.get("level") == "fumble"
                    expression = component["loss"][component_branch]
                    component_raw, component_roll = _loss_roll(expression, maximum=component_maximum)
                    component_hardened = component_raw // 2 if hardening_applied else component_raw
                    component_max = _dice_max(component["loss"]["failure"])
                    existing = sanity["habituation"].get(component_id, {})
                    accumulated = int(existing.get("accumulated_loss", 0))
                    cap = max(int(existing.get("maximum_loss", 0)), component_max)
                    remaining = max(0, cap - accumulated)
                    candidates.append({
                        "source": deepcopy(component_source), "source_id": component_id, "source_label": component_label,
                        "check_roll": component_check, "branch": component_branch,
                        "raw_loss": component_raw, "loss_roll": component_roll, "maximum_loss": component_max,
                        "remaining": remaining, "actual_loss": min(component_hardened, remaining),
                    })
                selected = max(enumerate(candidates), key=lambda pair: (pair[1]["actual_loss"], -pair[0]))[1]
                source, source_id, source_label = selected["source"], selected["source_id"], selected["source_label"]
                check_roll, branch = selected["check_roll"], selected["branch"]
                raw_loss, loss_roll, maximum_loss, remaining, actual_loss = selected["raw_loss"], selected["loss_roll"], selected["maximum_loss"], selected["remaining"], selected["actual_loss"]
                component_results = [{key: deepcopy(value) for key, value in candidate.items() if key not in {"source_id", "source_label"}} for candidate in candidates]
            else:
                source = request["source"]; source_id, source_label = _name(source.get("id"), "SAN source ID"), str(source.get("label", "")).strip()
                if not source_label: raise ValueError("SAN source requires label")
                expression = request["loss"][branch] if request["kind"] == "check" else request["loss"]
                raw_loss, loss_roll = _loss_roll(expression, maximum=maximum)
                after_hardening = raw_loss // 2 if hardening_applied else raw_loss
                maximum_loss = _dice_max(request["loss"]["failure"] if request["kind"] == "check" else expression)
                existing = sanity["habituation"].get(source_id, {})
                remaining = max(0, max(int(existing.get("maximum_loss", 0)), maximum_loss) - int(existing.get("accumulated_loss", 0)))
                actual_loss = min(after_hardening, remaining); component_results = None
            habit = sanity["habituation"].setdefault(source_id, {"label": source_label, "accumulated_loss": 0, "maximum_loss": maximum_loss})
            habit["label"] = source_label; habit["maximum_loss"] = max(int(habit.get("maximum_loss", 0)), maximum_loss)
            habit["accumulated_loss"] = int(habit["accumulated_loss"]) + actual_loss
            after = max(0, before - actual_loss); stats["san"] = after; sanity["day_loss"] = int(sanity.get("day_loss", 0)) + actual_loss
            int_roll = None; insanity_kind = None; duration_hours = None; bout_rounds = None
            threshold = max(1, (int(sanity.get("day_start_san", before)) + 4) // 5)
            if actual_loss >= 5:
                int_roll = _roll("1d100", int(mechanics["attributes"]["INT"]))
            if after <= 0:
                insanity_kind = "permanent"
            elif int(sanity["day_loss"]) >= threshold:
                insanity_kind = "indefinite"
            elif int_roll and int_roll["passed"]:
                insanity_kind = "temporary"
            if insanity_kind:
                duration_hours = _roll("1d10")["total"] if insanity_kind == "temporary" else None
                bout_rounds = _roll("1d10")["total"] if request["bout_mode"] == "real_time" and insanity_kind != "permanent" else None
                sanity["insanity"] = {"kind": insanity_kind, "phase": "bout", "bout_mode": request["bout_mode"], "source_id": source_id, "duration_hours": duration_hours, "remaining_rounds": bout_rounds}
            conditions_add = [f"{insanity_kind}_insanity"] if insanity_kind else []
            conditions_remove = [f"{kind}_insanity" for kind in ("temporary", "indefinite", "permanent") if insanity_kind and kind != insanity_kind]
            result = {
                "id": ident, "kind": request["kind"], "character": character, "source": deepcopy(source), "reason": str(request["reason"]),
                "day_id": day_id, "bout_mode": request["bout_mode"], "san_before": before, "san_after": after,
                "raw_loss": raw_loss, "actual_loss": actual_loss, "loss_roll": loss_roll, "branch": branch,
                "hardening_applied": hardening_applied, "habituation_remaining_before": remaining,
                "check_roll": check_roll, "int_roll": int_roll, "insanity_kind": insanity_kind,
            }
            if component_results is not None: result["component_results"] = component_results
            results[ident] = result
            locked.append({"kind": "sanity_state_change", "character": character, "stats": {"san": after}, "sanity": deepcopy(sanity), **({"conditions": {"add": conditions_add, "remove": conditions_remove}} if conditions_add else {})})
            if request["bout_mode"] == "real_time" and insanity_kind:
                if insanity_kind == "permanent":
                    locked.append({"kind": "eligibility_change", "character": character, "can_act": False, "controller": "none", "reason": "永久疯狂，角色退出玩家行动门", "restore_at_tick": None})
                else:
                    restore_at = int(world.global_clock["tick"]) + int(bout_rounds)
                    locked.append({"kind": "eligibility_change", "character": character, "can_act": True, "controller": "keeper", "reason": "疯狂发作期间由 Keeper 控制行动", "restore_at_tick": restore_at})
                    locked.append({"kind": "clock_change", "operation": "set", "countdown_id": f"sanity-bout-{ident}", "remaining_ticks": int(bout_rounds), "scope": {"type": "characters", "ids": [character]}})
        # One final state effect per character avoids two locked effects targeting
        # the same cell when several SAN sources occur in one atomic submission.
        final: list[dict[str, Any]] = []
        for effect in locked:
            if effect["kind"] == "eligibility_change":
                final = [row for row in final if not (row.get("kind") == "eligibility_change" and row.get("character") == effect["character"])]
                final.append(effect); continue
            if effect["kind"] == "clock_change" and str(effect.get("countdown_id", "")).startswith("sanity-bout-"):
                affected = set((effect.get("scope") or {}).get("ids", []))
                final = [row for row in final if not (row.get("kind") == "clock_change" and str(row.get("countdown_id", "")).startswith("sanity-bout-") and affected.intersection((row.get("scope") or {}).get("ids", [])))]
                final.append(effect); continue
            if effect["kind"] != "sanity_state_change": final.append(effect); continue
            final = [row for row in final if not (row.get("kind") == "sanity_state_change" and row.get("character") == effect["character"])]
            final.append(effect)
        return results, final

    @staticmethod
    def _check_decision_options(world: WorldState, check_id: str, check: dict[str, Any]) -> list[dict[str, Any]]:
        if check.get("kind") not in {"ability", "opposed"} or check.get("hidden") or check.get("passed") or check.get("pushed"):
            return []
        options: list[dict[str, Any]] = [{"check_id": check_id, "choice": "accept"}]
        character = str(check.get("character", "")); current_luck = int(world.character_mechanics.get(character, {}).get("stats", {}).get("luck", 0))
        if world.rule_options.get("luck_spending") and check.get("level") != "fumble":
            if check.get("kind") == "opposed":
                target, original = int(check.get("target", 0)), int(check.get("total", 0))
                opponent = check.get("opponent_roll") or {}; opponent_target = int(opponent.get("target", 0))
                ranks = {"fumble": 0, "fail": 1, "success": 2, "hard": 3, "extreme": 4, "critical": 5}
                opponent_key = (ranks.get(str(opponent.get("level")), 0), opponent_target, -int(opponent.get("total", 100)))
                cheapest: dict[str, dict[str, Any]] = {}
                for candidate in range(original - 1, max(1, original - current_luck) - 1, -1):
                    level = "critical" if candidate == 1 else "extreme" if candidate <= target // 5 else "hard" if candidate <= target // 2 else "success" if candidate <= target else "fail"
                    if level in {"critical", "fail"}: continue
                    if (ranks[level], target, -candidate) <= opponent_key: continue
                    desired = {"success": "normal", "hard": "hard", "extreme": "extreme"}[level]
                    cost = original - candidate
                    row = {"check_id": check_id, "choice": "spend_luck", "desired_level": desired, "cost": cost, "result_total": candidate}
                    if desired not in cheapest or cost < int(cheapest[desired]["cost"]): cheapest[desired] = row
                options.extend(sorted(cheapest.values(), key=lambda row: int(row["cost"])))
            else:
                divisors = {"normal": 1, "hard": 2, "extreme": 5}
                ranks = {"normal": 1, "hard": 2, "extreme": 3}
                required_rank = ranks[str(check.get("difficulty", "normal"))]
                for level, divisor in divisors.items():
                    if ranks[level] < required_rank: continue
                    threshold = int(check.get("target", 0)) // divisor; cost = int(check.get("total", 0)) - threshold
                    if 0 < cost <= current_luck: options.append({"check_id": check_id, "choice": "spend_luck", "desired_level": level, "cost": cost, "result_total": threshold})
        if check.get("kind") == "ability" and isinstance(check.get("push_stakes"), dict):
            options.append({"check_id": check_id, "choice": "push", "approach": "<填写玩家明确提出的新方法>"})
        return options

    def _refresh_check_decisions(self, world: WorldState, gate: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
        options: dict[str, list[dict[str, Any]]] = {}
        decided = gate.setdefault("check_decisions", {})
        for check_id, check in gate.get("checks_by_id", {}).items():
            if check_id in decided: continue
            rows = self._check_decision_options(world, check_id, check)
            if len(rows) > 1: options[check_id] = rows
        gate["decision_options"] = options
        return options

    def _apply_check_decisions(self, world: WorldState, gate: dict[str, Any], decisions: Any) -> None:
        if not isinstance(decisions, list) or not decisions: raise ValueError("decide_checks requires a non-empty decisions array")
        pending = self._refresh_check_decisions(world, gate); seen: set[str] = set()
        for decision in decisions:
            check_id = str(decision.get("check_id", "")); choice = str(decision.get("choice", ""))
            if check_id in seen or check_id not in pending: raise ValueError("decision must target one pending check exactly once")
            seen.add(check_id); check = gate["checks_by_id"][check_id]; legal = pending[check_id]
            if choice == "accept":
                if set(decision) != {"check_id", "choice"}: raise ValueError("accept decision only accepts check_id and choice")
            elif choice == "spend_luck":
                desired = str(decision.get("desired_level", "")); option = next((row for row in legal if row.get("choice") == choice and row.get("desired_level") == desired), None)
                if not option: raise ValueError("requested Luck adjustment is not one of the engine-provided legal options")
                character, cost = str(check["character"]), int(option["cost"]); current = world.character_mechanics[character]["stats"]
                prior_effect = next((row for row in reversed(gate.get("engine_locked_effects", [])) if row.get("kind") == "mechanical_change" and row.get("character") == character and "luck" in row.get("stats", {})), None)
                available_luck = int(prior_effect["stats"]["luck"]) if prior_effect else int(current["luck"])
                if cost > available_luck: raise ValueError("character does not have enough remaining Luck for this decision")
                new_luck = available_luck - cost
                adjusted = int(option["result_total"])
                check.update(adjusted_from=int(check["total"]), total=adjusted, level={"normal": "success", "hard": "hard", "extreme": "extreme"}[desired], passed=True, luck_spent=cost)
                if check.get("kind") == "opposed":
                    check.update(actor_won=True, draw=False, winner_character=character, winner_ability_ref=deepcopy(check.get("ability_ref")), winner_ability_kind=check.get("ability_kind"))
                effect = {"kind": "mechanical_change", "character": character, "stats": {"luck": new_luck}}
                if prior_effect: prior_effect["stats"]["luck"] = new_luck
                else: gate.setdefault("engine_locked_effects", []).append(effect)
            elif choice == "push":
                option = next((row for row in legal if row.get("choice") == "push"), None); approach = str(decision.get("approach", "")).strip()
                if not option or not approach: raise ValueError("push requires a legal option and the player's explicit new approach")
                reroll = _roll("1d100", int(check["target"]), str(check.get("difficulty", "normal")), check.get("bonus", 0), check.get("penalty", 0))
                original = {key: deepcopy(check[key]) for key in ("expression", "total", "detail", "level", "passed") if key in check}
                pushed_stakes = check.get("push_stakes") or {}; success_text = str((check.get("stakes") or {}).get("success", ""))
                check.update(reroll, pushed=True, pushed_from=original, push_approach=approach, development_context={"kind": "pushed"}, stakes={"success": success_text, "failure": str(pushed_stakes["failure"]), **({"fumble": str(pushed_stakes["fumble"])} if pushed_stakes.get("fumble") else {})})
            else: raise ValueError("check decision choice must be accept, spend_luck, or push")
            gate["check_decisions"][check_id] = deepcopy(decision)
        self._refresh_check_decisions(world, gate)

    # ------------------------------------------------------------------
    # v6 compiler-style intent programs

    @staticmethod
    def _program_id(character: str, index: int) -> str:
        safe = re.sub(r"[^A-Za-z0-9]+", "-", character).strip("-") or f"pc-{index + 1}"
        return f"program-{safe}-{uuid.uuid4().hex}"

    @staticmethod
    def _step_index(world: WorldState) -> dict[str, tuple[str, dict[str, Any], dict[str, Any]]]:
        result: dict[str, tuple[str, dict[str, Any], dict[str, Any]]] = {}
        for program_id, program in world.intent_programs.items():
            for step_id, step in (program.get("steps") or {}).items():
                result[str(step_id)] = (program_id, program, step)
        return result

    @staticmethod
    def _action_from_step(character: str, step: dict[str, Any]) -> dict[str, Any]:
        action = {"character": character, "kind": str(step["kind"])}
        if step.get("intent"):
            action["intent"] = str(step["intent"])
        if "spoken" in step:
            action["spoken"] = str(step["spoken"])
        if step.get("kind") == "travel":
            action["travel"] = deepcopy(step["travel"])
        return action

    def _compile_programs_v6(self, world: WorldState, rows: Any, dialogue_turn: int) -> list[str]:
        active_characters = {
            str(program.get("character"))
            for program in world.intent_programs.values()
            if program.get("status") in {"ready", "running", "paused"}
        }
        requested_characters = {
            str(row.get("character", "")) for row in rows or [] if isinstance(row, dict)
        }
        overlap = active_characters.intersection(requested_characters)
        if overlap:
            raise IntentProgramError("a character already has an active intent program; revise it instead")
        existing_steps = {
            str(step_id)
            for program in world.intent_programs.values()
            if program.get("status") in {"ready", "running", "paused"}
            for step_id in (program.get("steps") or {})
        }
        compiled = compile_intent_programs(
            rows,
            known_characters=set(world.characters),
            existing_step_ids=existing_steps,
            source_turn=dialogue_turn,
            id_factory=self._program_id,
            adapter_domain=COC7E_ADAPTER.result_domain,
        )
        self._validate_program_resources(world, compiled)
        for program in compiled:
            world.intent_programs[program["program_id"]] = program
        return [str(program["program_id"]) for program in compiled]

    def _validate_program_resources(self, world: WorldState, programs: list[dict[str, Any]]) -> None:
        """Reject declared item use before an intent can mutate the world."""
        for program_index, program in enumerate(programs):
            character = str(program["character"])
            profile = self.characters.load(character)
            carried = set(carried_item_labels(profile))
            scene_id = world.character_scene(character)
            for step_index, step in enumerate((program.get("steps") or {}).values()):
                resources = step.get("required_resources") or []
                mechanics = step.get("mechanics") if isinstance(step.get("mechanics"), dict) else {}
                ability_ref = mechanics.get("ability_ref") if isinstance(mechanics.get("ability_ref"), dict) else {}
                ability_id = str(ability_ref.get("id", ""))
                if ability_id.startswith("firearms_") and not resources:
                    raise CocPublicError(
                        "action_resource_declaration_required",
                        f"无法执行：{character}的射击行动没有引用当前可用的具体武器。"
                        "本回合已停止且未修改世界状态；请使用角色已持有或当前可接触的武器。",
                        path=f"programs.{program_index}.steps.{step_index}.required_resources",
                        next_step="wait_for_player",
                    )
                for resource_index, resource in enumerate(resources):
                    path = (
                        f"programs.{program_index}.steps.{step_index}."
                        f"required_resources.{resource_index}"
                    )
                    if resource.get("kind") == "carried_item":
                        label = str(resource.get("label", "")).strip()
                        if label not in carried:
                            raise CocPublicError(
                                "ungrounded_action_resource",
                                f"无法执行：{character}当前并未持有装备或武器“{label}”。"
                                "本回合已停止且未修改世界状态；请改用已持有物品，或先通过剧情取得该物品。",
                                path=path + ".label",
                                next_step="wait_for_player",
                            )
                        continue
                    item_id = str(resource.get("item_id", "")).strip()
                    item = world.item_placements.get(item_id)
                    holder = item.get("holder") if isinstance(item, dict) else None
                    accessible = holder == {"type": "character", "id": character} or holder == {
                        "type": "scene",
                        "id": scene_id,
                    }
                    if not accessible:
                        raise CocPublicError(
                            "ungrounded_action_resource",
                            f"无法执行：{character}当前无法接触物品“{item_id}”。"
                            "本回合已停止且未修改世界状态；请先找到、接近或取得该物品。",
                            path=path + ".item_id",
                            next_step="wait_for_player",
                        )

    @staticmethod
    def _transition(step: dict[str, Any], result_code: str) -> dict[str, Any]:
        transitions = step.get("transitions") or {}
        endpoint = transitions.get(result_code)
        if endpoint is None and result_code == "fumble":
            endpoint = transitions.get("failure")
        return deepcopy(endpoint or {"kind": "end"})

    def _append_program_path(
        self,
        world: WorldState,
        gate: dict[str, Any],
        program_id: str,
        *,
        start_step_id: str | None = None,
    ) -> None:
        program = world.intent_programs[program_id]
        character = str(program["character"])
        step_id = str(start_step_id or program["current_step_id"])
        refs = gate.setdefault("step_refs_by_character", {}).setdefault(character, [])
        timed = gate.get("clock_scope") == "global"
        added = 0
        while step_id:
            step = program_step(program, step_id)
            if step_id in refs:
                break
            # A destination must be loaded on the provider call following the
            # previously committed batch.  Never hide a travel boundary inside
            # an earlier same-scene batch.
            if step.get("kind") == "travel" and refs:
                break
            refs.append(step_id)
            added += 1
            gate.setdefault("scene_ids", []).append(world.character_scene(character))
            gate.setdefault("rule_bundle_ids", []).extend(step.get("rules_needed") or [])
            if step.get("event"):
                gate.setdefault("events", []).append(deepcopy(step["event"]))
            if step.get("kind") == "travel":
                destination = str((step.get("travel") or {}).get("to", ""))
                self.resolve_scene(world.module_id, destination)
                gate["scene_ids"].append(destination)

            check_row = COC7E_ADAPTER.to_check(character, step)
            sanity_row = COC7E_ADAPTER.to_sanity(character, step)
            frozen_check = None
            if check_row is not None:
                gate["checks_by_id"] = self._checks(world, [check_row], gate.get("checks_by_id", {}))
                frozen_check = gate["checks_by_id"][step_id]
            if sanity_row is not None:
                sanity, effects = self._sanity_requests(world, [sanity_row])
                gate.setdefault("sanity_by_id", {}).update(sanity)
                for effect in effects:
                    if effect not in gate.setdefault("engine_locked_effects", []):
                        gate["engine_locked_effects"].append(effect)

            result = COC7E_ADAPTER.frozen_result(step, frozen_check)
            mechanics = step.get("mechanics") or {"kind": "deterministic"}
            kind = str(mechanics.get("kind", "deterministic"))
            if result is None and kind == "deterministic" and step.get("kind") != "travel":
                result = "completed"
            if result is not None:
                gate.setdefault("locked_step_results", {})[step_id] = result

            if frozen_check is not None and not frozen_check.get("passed"):
                if step.get("failure_policy") == "accept_and_branch":
                    gate.setdefault("check_decisions", {})[step_id] = {
                        "check_id": step_id,
                        "choice": "accept",
                        "automatic": True,
                    }
                else:
                    rows = self._check_decision_options(world, step_id, frozen_check)
                    if len(rows) > 1:
                        gate.setdefault("decision_options", {})[step_id] = rows
                        break

            # SAN changes the value used by any later SAN request.  Commit it at
            # an atomic boundary before lowering another step for this character.
            if sanity_row is not None or timed or result is None:
                break
            endpoint = self._transition(step, result)
            if endpoint.get("kind") != "step":
                break
            next_step = str(endpoint.get("step_id", ""))
            if not next_step:
                break
            step_id = next_step
        if added:
            program["status"] = "running"

    def _new_program_gate(self, state: ContextState, program_ids: list[str]) -> tuple[str, dict[str, Any]]:
        world = state.world
        global_scope = world.timed()
        gate_id = f"gate-{state.state_version + 1}-{datetime.now():%H%M%S%f}"
        gate: dict[str, Any] = {
            "status": "collecting_actions",
            "clock_scope": "global" if global_scope else "local",
            "required_characters": sorted(world.eligible_characters()) if global_scope else [],
            "step_refs_by_character": {},
            "checks_by_id": {},
            "sanity_by_id": {},
            "check_decisions": {},
            "decision_options": {},
            "engine_locked_effects": [],
            "locked_step_results": {},
            "events": [],
            "scene_ids": [],
            "rule_bundle_ids": [],
            "resolution_form": None,
            "continuation_token": "",
            "delivery_buffer": [],
        }
        for program_id in program_ids:
            self._append_program_path(world, gate, program_id)
        if any(
            row.get("insanity_kind") and row.get("bout_mode") == "real_time"
            for row in gate.get("sanity_by_id", {}).values()
        ):
            gate["clock_scope"] = "global"
            global_scope = True
            gate["required_characters"] = sorted(world.eligible_characters())
        if not global_scope:
            gate["required_characters"] = sorted(gate["step_refs_by_character"])
        for row in gate.get("events", []):
            people, scenes = self._scope(world, row["scope"])
            gate["scene_ids"].extend(scenes)
            if row.get("response_required", True):
                gate["required_characters"] = sorted(set(gate["required_characters"]) | people)
        gate["scene_ids"] = unique(gate["scene_ids"])
        gate["rule_bundle_ids"] = unique(gate["rule_bundle_ids"])
        self._refresh_check_decisions(world, gate)
        # Explicit failure branches have already recorded automatic accepts.
        for check_id in list(gate.get("check_decisions", {})):
            gate.get("decision_options", {}).pop(check_id, None)
        token_payload = f"{gate_id}:{state.state_version}:{','.join(program_ids)}"
        gate["continuation_token"] = hashlib.sha256(token_payload.encode("utf-8")).hexdigest()[:24]
        return gate_id, gate

    @staticmethod
    def _merge_gate_payload(target: dict[str, Any], source: dict[str, Any]) -> None:
        """Merge two mechanically compatible gates without rerolling anything."""
        target_refs = target.setdefault("step_refs_by_character", {})
        for character, step_ids in (source.get("step_refs_by_character") or {}).items():
            if character in target_refs:
                raise ValueError("overlapping action gates cannot be merged for the same character")
            target_refs[character] = deepcopy(step_ids)
        for field in ("checks_by_id", "sanity_by_id", "check_decisions", "decision_options", "locked_step_results"):
            destination = target.setdefault(field, {})
            overlap = set(destination).intersection(source.get(field) or {})
            if overlap:
                raise ValueError(f"action gates contain duplicate frozen IDs in {field}")
            destination.update(deepcopy(source.get(field) or {}))
        for field in ("engine_locked_effects", "events", "delivery_buffer"):
            destination = target.setdefault(field, [])
            for row in source.get(field) or []:
                if row not in destination:
                    destination.append(deepcopy(row))
        target["scene_ids"] = unique([*target.get("scene_ids", []), *source.get("scene_ids", [])])
        target["rule_bundle_ids"] = unique([*target.get("rule_bundle_ids", []), *source.get("rule_bundle_ids", [])])
        target["required_characters"] = sorted(
            set(target.get("required_characters", [])) | set(source.get("required_characters", []))
        )
        target["resolution_form"] = None

    def _coalesce_global_gates(self, state: ContextState) -> str | None:
        """Promote all local work into one global time slice without recomputation."""
        world = state.world
        if not world.timed() or not world.pending_action_gates:
            return None
        rows = list(world.pending_action_gates.items())
        global_rows = [(gate_id, gate) for gate_id, gate in rows if gate.get("clock_scope") == "global"]
        if len(global_rows) > 1:
            raise ValueError("only one global action gate may exist")
        target_id, target = global_rows[0] if global_rows else rows[0]
        target["clock_scope"] = "global"
        target["required_characters"] = sorted(world.eligible_characters())
        for gate_id, source in rows:
            if gate_id == target_id:
                continue
            self._merge_gate_payload(target, source)
            world.pending_action_gates.pop(gate_id, None)
        # A local continuation can have no current step refs.  Resume its saved
        # cursor into the new world tick without touching already committed dice.
        paused_tokens = {
            str(row.get("continuation_token", ""))
            for _, row in rows
            if str(row.get("continuation_token", ""))
        }
        for program_id, program in world.intent_programs.items():
            pause = program.get("pause") or {}
            if program.get("status") == "ready" and pause.get("kind") == "continuation" and pause.get("token") in paused_tokens:
                program["pause"] = None
                character = str(program["character"])
                if character not in target.get("step_refs_by_character", {}):
                    self._append_program_path(world, target, program_id)
        target["scene_ids"] = unique(target.get("scene_ids", []))
        target["rule_bundle_ids"] = unique(target.get("rule_bundle_ids", []))
        target["continuation_token"] = ""
        target["resolution_form"] = None
        self._refresh_check_decisions(world, target)
        next_call = self._next_for_gate_v6(state, target_id, target)
        target["status"] = (
            "collecting_actions" if next_call.get("operation") == "continue"
            else "awaiting_check_decision" if next_call.get("operation") == "decide"
            else "ready_to_resolve"
        )
        return target_id

    @staticmethod
    def _assert_local_gate_independent(world: WorldState, candidate: dict[str, Any]) -> None:
        candidate_characters = set(candidate.get("step_refs_by_character", {}))
        candidate_scenes = set(candidate.get("scene_ids", []))
        for existing in world.pending_action_gates.values():
            if existing.get("clock_scope") == "global":
                raise ValueError("a global action gate already owns the world time slice")
            if candidate_characters.intersection(existing.get("step_refs_by_character", {})):
                raise ValueError("local action gates may not share a character")
            if candidate_scenes.intersection(existing.get("scene_ids", [])):
                raise ValueError("local action gates may run in parallel only when their scenes do not overlap")

    def _merge_programs_into_gate(self, state: ContextState, gate: dict[str, Any], program_ids: list[str]) -> None:
        for program_id in program_ids:
            character = str(state.world.intent_programs[program_id]["character"])
            if character not in set(gate["required_characters"]):
                raise ValueError("continue programs must belong to waiting_for")
            if character in gate["step_refs_by_character"]:
                raise ValueError("this character already has a program in the gate")
            self._append_program_path(state.world, gate, program_id)
        self._refresh_check_decisions(state.world, gate)

    def _actions_for_gate(self, world: WorldState, gate: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        index = self._step_index(world)
        by_character: dict[str, Any] = {}
        by_step: dict[str, Any] = {}
        for character, refs in (gate.get("step_refs_by_character") or {}).items():
            for step_id in refs:
                step = index[str(step_id)][2]
                action = self._action_from_step(character, step)
                by_step[str(step_id)] = action
                by_character[character] = action
        return by_character, by_step


    @staticmethod
    def _applicable_stake_by_check(gate: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Select the predeclared stake that constrains each frozen ability check."""
        result: dict[str, dict[str, Any]] = {}
        for check_id, check in gate.get("checks_by_id", {}).items():
            if check.get("kind") not in {"ability", "opposed"}:
                continue
            stakes = check.get("stakes") if isinstance(check.get("stakes"), dict) else {}
            level, passed = str(check.get("level", "fail")), bool(check.get("passed", False))
            if passed:
                source = "success"
            elif level == "fumble" and str(stakes.get("fumble", "")).strip():
                source = "fumble"
            else:
                source = "failure"
            explicit = str(stakes.get(source, "")).strip()
            default_boundary = (
                "只达成当前 step.intent 的即时目标，不追加独立行动或未声明持久变化。"
                if passed
                else "当前 step.intent 未达成；无条件可见事实仍成立，且不得增加未预声明的伤害、状态或持久代价。"
            )
            result[str(check_id)] = {
                "result_level": level,
                "passed_declared_difficulty": passed,
                "source": source if explicit else f"default_{'success' if passed else 'failure'}",
                "text": explicit,
                "boundary": explicit or default_boundary,
                "verbatim_lock": bool(explicit),
            }
        return result


    def _form_v11(self, state: ContextState, gate_id: str, gate: dict[str, Any]) -> dict[str, Any]:
        world = state.world
        index = self._step_index(world)
        step_ids = [str(step_id) for refs in gate.get("step_refs_by_character", {}).values() for step_id in refs]
        step_refs: dict[str, dict[str, Any]] = {}
        for character, refs in gate.get("step_refs_by_character", {}).items():
            for step_id in refs:
                program_id, _, step = index[str(step_id)]
                step_refs[str(step_id)] = {
                    "program_id": program_id,
                    "character": character,
                    "kind": step["kind"],
                }
        allowed_scenes = set(gate.get("scene_ids", []))
        allowed_characters = set(gate.get("step_refs_by_character", {}))
        for check in gate.get("checks_by_id", {}).values():
            allowed_characters.update(self._check_characters(check))

        base: dict[str, Any] = {
            "form_id": f"form-{gate_id.removeprefix('gate-')}",
            "form_contract_version": 11,
            "state_version": state.state_version + 1,
            "step_refs": step_refs,
            "required_results_for": step_ids,
            "required_outcomes_for": step_ids,
            "required_whereabouts_for": [
                step_id for step_id in step_ids if index[step_id][2].get("kind") == "travel"
            ],
            "allowed_characters": sorted(allowed_characters),
            "allowed_scene_ids": sorted(allowed_scenes),
            "allowed_effect_kinds": list(EFFECT_KINDS[1:]),
            "allowed_reference_ids": {
                "character": sorted(world.characters),
                "scene": sorted(set(world.scene_records) | allowed_scenes),
                "npc": sorted({npc for record in world.scene_records.values() for npc in record.get("npc_ids", [])}),
                "item": sorted(world.item_placements),
                "fact": sorted(world.world_facts),
                "thread": sorted(world.open_story_threads),
            },
            "applicable_stake_by_check": self._applicable_stake_by_check(gate),
            "locked_step_results": deepcopy(gate.get("locked_step_results", {})),
        }
        locked_checks: dict[str, list[dict[str, str]]] = {}
        for step_id, check in sorted(gate.get("checks_by_id", {}).items()):
            if check.get("kind") not in {"ability", "opposed"}:
                continue
            applicable = base["applicable_stake_by_check"].get(step_id) or {}
            text = str(applicable.get("text", "")).strip()
            if text and applicable.get("verbatim_lock"):
                locked_checks[step_id] = [{"check_id": step_id, "text": text}]
        base["locked_check_results"] = locked_checks

        locked_effects = deepcopy(gate.get("engine_locked_effects", []))
        for step_id in step_ids:
            step = index[step_id][2]
            result = base["locked_step_results"].get(step_id)
            for template in step.get("effect_templates") or []:
                if result is not None and template.get("when") == result:
                    effect = deepcopy(template["effect"])
                    if effect not in locked_effects:
                        locked_effects.append(effect)
        for check in gate.get("checks_by_id", {}).values():
            opposed = check.get("kind") == "opposed"
            mark_character = str(check.get("winner_character" if opposed else "character", ""))
            reference = check.get("winner_ability_ref" if opposed else "ability_ref") or {}
            skill_id = str(reference.get("id", ""))
            eligible = (
                check.get("kind") in {"ability", "opposed"}
                and bool(mark_character)
                and check.get("winner_ability_kind" if opposed else "ability_kind") == "skill"
                and skill_id not in NON_IMPROVABLE_SKILLS
                and int(check.get("bonus", 0) or 0) == 0
                and not check.get("luck_spent")
                and (opposed or check.get("passed"))
            )
            if eligible:
                mark = {"kind": "skill_mark_change", "character": mark_character, "skill_id": skill_id, "marked": True}
                if mark not in locked_effects:
                    locked_effects.append(mark)
        base["locked_effects"] = locked_effects

        sanity_requirements: dict[str, list[str]] = {}
        sanity_locked: dict[str, list[str]] = {}
        for step_id, row in gate.get("sanity_by_id", {}).items():
            character = str(row["character"])
            sanity_locked.setdefault(step_id, []).append(
                f"{character}的理智值由{row['san_before']}降至{row['san_after']}，实际损失{row['actual_loss']}点。"
            )
            requirements = sanity_requirements.setdefault(character, [])
            if row.get("kind") == "check" and row.get("branch") == "failure":
                requirements.append("involuntary_action")
            if row.get("insanity_kind"):
                requirements.append("bout_manifestation")
        base["locked_sanity_results"] = sanity_locked
        base["sanity_response_requirements"] = {
            name: sorted(set(values)) for name, values in sanity_requirements.items() if values
        }

        required_slots: list[dict[str, Any]] = []
        for step_id in base["required_whereabouts_for"]:
            character = step_refs[step_id]["character"]
            step = index[step_id][2]
            destination = step["travel"]["to"]
            variants = [
                {
                    "result_code": "arrived",
                    "template": {"kind": "whereabouts_change", "character": character, "status": "arrived", "scene_id": destination, "position_note": "<填写纯空间锚点>"},
                },
                {
                    "result_code": "blocked",
                    "template": {"kind": "whereabouts_change", "character": character, "status": "blocked", "position_note": "<填写仍在来源处的纯空间锚点>", "basis": "<填写受阻依据>"},
                },
            ]
            if int(step["travel"].get("required_ticks", 0) or 0) > 1:
                variants.append(
                    {
                        "result_code": "traveling",
                        "template": {"kind": "whereabouts_change", "character": character, "status": "traveling", "destination_scene_id": destination, "position_note": "<填写途中纯空间锚点>"},
                    }
                )
            required_slots.append({"slot_id": f"whereabouts:{step_id}", "step_id": step_id, "choose_exactly_one": variants})
        base["required_effect_slots"] = required_slots

        step_results = {
            step_id: base["locked_step_results"].get(step_id, "<填写该步骤的一个合法结果码>")
            for step_id in step_ids
        }
        step_outcomes: dict[str, str] = {}
        for step_id in step_ids:
            locked = [row["text"] for row in locked_checks.get(step_id, [])] + sanity_locked.get(step_id, [])
            step_outcomes[step_id] = "；".join(locked) or "<填写该步骤的完整即时结果>"
        answer_template = {
            "step_results": step_results,
            "step_outcomes": step_outcomes,
            "sanity_responses": {
                name: {key: f"<填写{name}的{('不由自主动作' if key == 'involuntary_action' else '疯狂发作表现')}>" for key in keys}
                for name, keys in base["sanity_response_requirements"].items()
            },
            "effects": deepcopy(locked_effects),
            "narration": {"blocks": [], "closing_mode": "ask_actions"},
        }
        groups: dict[str, dict[str, Any]] = {}
        for step_id in step_ids:
            character = step_refs[step_id]["character"]
            step = index[step_id][2]
            where = world.character_whereabouts[character]
            if step.get("kind") == "travel":
                destination = step["travel"]["to"]
                if int(step["travel"].get("required_ticks", 0) or 0) > 1:
                    origin = where.get("origin_scene_id") if where["status"] == "traveling" else where.get("scene_id")
                    scope = {"kind": "transit", "origin_scene_id": origin, "destination_scene_id": destination}
                else:
                    scope = {"kind": "scene", "scene_id": destination}
            elif where["status"] == "traveling":
                scope = {"kind": "transit", "origin_scene_id": where["origin_scene_id"], "destination_scene_id": where["destination_scene_id"]}
            else:
                scope = {"kind": "scene", "scene_id": where["scene_id"]}
            key = json.dumps(scope, ensure_ascii=False, sort_keys=True)
            group = groups.setdefault(key, {"scope": scope, "characters": [], "step_ids": []})
            if character not in group["characters"]:
                group["characters"].append(character)
            group["step_ids"].append(step_id)
        for group in groups.values():
            step_group = group.pop("step_ids")
            group["segments"] = [
                {"kind": "outcome_ref", "step_id": step_id} for step_id in step_group
            ]
            answer_template["narration"]["blocks"].append(group)
        base["answer_template"] = answer_template
        base["effect_policy"] = "复制 locked_effects；旅行槽精确选择一个；其他持久变化只使用唯一对应 effect。所有结构引用只能逐字取自 allowed_reference_ids；新事实可省略 subject_refs 或只引用已允许的角色/场景，禁止凭空创建引用。"
        base["outcome_policy"] = "每个步骤填写一个结果码和一个完整、可直接串联的即时结果；首个相关 outcome 可包含共享环境引入，后续 outcome 自然承接。冻结文本必须原样保留；同一结果不得在多个 outcome 中重复。失败或 blocked 只描写玩家可观察的失败边界，不解释隐藏因果。"
        base["visible_information_policy"] = "step_outcomes 全部直接对玩家可见；只能写本步骤正当揭示的信息和可观察反应，不得写未公开身份、关系、计划、秘密原因或 Keeper-only 事实。narration 只排列 outcome_ref，不接受额外 prose。"
        base["instruction"] = "WRITE_FORM_NOW：只填当前 Form v11 占位符并调用 coc_context_resolve。结构引用只复制 allowed_reference_ids；不得发明 NPC/物品/事实/剧情线引用。不要复述 schema、列候选、重算骰点、预演正文或搜索文件。"
        base["form_hash"] = self._form_digest(base)
        return base

    def _current_form_v11(self, state: ContextState, gate_id: str, gate: dict[str, Any]) -> dict[str, Any] | None:
        form = gate.get("resolution_form")
        if form is None:
            return None
        if form.get("form_contract_version") != 11:
            raise CocPublicError(
                "unsupported_form_version",
                "结算表单版本不受支持；当前运行时只接受 Form v11。",
                path=f"pending_action_gates.{gate_id}.resolution_form.form_contract_version",
                next_step="wait_for_player",
            )
        if int(form.get("state_version", -1)) != state.state_version:
            # Another independent local transaction advanced the snapshot.
            # Re-sign this form against the new version while retaining every
            # frozen check/SAN result already stored in the gate.
            form = self._form_v11(state, gate_id, gate)
            form["state_version"] = state.state_version
            form["form_hash"] = self._form_digest(form)
            gate["resolution_form"] = form
        return form

    def _next_for_gate_v6(self, state: ContextState, gate_id: str, gate: dict[str, Any]) -> dict[str, Any]:
        continuation_token = str(gate.get("continuation_token", ""))
        if continuation_token and not gate.get("step_refs_by_character"):
            return {
                "tool": "coc_context_turn",
                "operation": "advance",
                "arguments": {"operation": "advance", "continuation_token": continuation_token},
            }
        missing = sorted(set(gate["required_characters"]).difference(gate.get("step_refs_by_character", {})))
        if missing:
            return {
                "tool": "coc_context_turn",
                "operation": "continue",
                "arguments": {"operation": "continue", "gate_id": gate_id, "programs": []},
                "programs_required_for": missing,
            }
        if gate.get("decision_options"):
            return {
                "tool": "coc_context_turn",
                "operation": "decide",
                "arguments": {"operation": "decide", "gate_id": gate_id, "decisions": []},
                "decision_options": deepcopy(gate["decision_options"]),
            }
        if gate.get("resolution_form") is None:
            gate["status"] = "ready_to_resolve"
            gate["resolution_form"] = self._form_v11(state, gate_id, gate)
        form = gate["resolution_form"]
        return {
            "tool": "coc_context_resolve",
            "arguments": {
                "form_id": form["form_id"],
                "state_version": form["state_version"],
                "form_hash": form["form_hash"],
                "answers": deepcopy(form["answer_template"]),
            },
            "resolution_form": form,
        }

    def pending_next_call(self, gate_id: str) -> dict[str, Any] | None:
        """Return the single persisted v6 continuation without rerolling."""
        with self._lock:
            state = self.require_active()
            gate = state.world.pending_action_gates.get(str(gate_id))
            if gate is None:
                return None
            return deepcopy(self._next_for_gate_v6(state, str(gate_id), gate))


    @staticmethod
    def _form_digest(form: dict[str, Any]) -> str:
        payload = {key: deepcopy(value) for key, value in form.items() if key != "form_hash"}
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


    @staticmethod
    def _decision_delivery(gate: dict[str, Any]) -> str:
        """Build the only player-visible check-decision prompt.

        The prompt intentionally contains mechanics and legal choices only.  It
        never copies purpose, stakes, adjudication basis, guide prose, or an
        opposed NPC's private identity, so a failed/repair path cannot disclose
        Keeper-only material or prematurely narrate an outcome.
        """
        difficulty_labels = {"normal": "普通", "hard": "困难", "extreme": "极难"}
        level_labels = {
            "critical": "大成功",
            "extreme": "极限成功",
            "hard": "困难成功",
            "success": "普通成功",
            "fail": "失败",
            "fumble": "大失败",
        }
        lines: list[str] = []
        for check_id, options in sorted((gate.get("decision_options") or {}).items()):
            check = (gate.get("checks_by_id") or {}).get(check_id) or {}
            if check.get("hidden"):
                continue
            character = str(check.get("character") or "相关角色")
            ability = str(check.get("ability") or "检定")
            target = f" {int(check['target'])}" if "target" in check else ""
            difficulty = difficulty_labels.get(str(check.get("difficulty", "normal")), str(check.get("difficulty", "普通")))
            level = level_labels.get(str(check.get("level", "fail")), str(check.get("level", "失败")))
            expression = str(check.get("expression") or "1d100").upper()
            lines.append(
                f"【检定】{character}｜{ability}{target}｜难度 {difficulty}｜{expression}={check.get('total')}｜未通过（骰点等级：{level}）"
            )
            lines.append(f"{character}需要选择：")
            for option in options:
                choice = option.get("choice")
                if choice == "accept":
                    lines.append("- 接受当前冻结结果")
                elif choice == "spend_luck":
                    desired = difficulty_labels.get(str(option.get("desired_level", "")), str(option.get("desired_level", "")))
                    lines.append(f"- 花费 {int(option['cost'])} 点 Luck，将结果调整为{desired}成功")
                elif choice == "push":
                    lines.append("- 孤注一掷：由玩家明确一种不同于首次尝试的新方法")
        lines.append("作出选择的同一条玩家消息还可以明确声明该角色随后执行的一项场景内行动；没有后续行动时只提交选择。")
        return "\n".join(lines)


    @staticmethod
    def _result(status: str, **values: Any) -> dict[str, Any]:
        return {"status": status, **values}

    @staticmethod
    def _effect_cell(effect: dict[str, Any]) -> tuple[Any, ...]:
        kind = str(effect.get("kind", ""))
        fields = {
            "keeper_ruling": ("character",),
            "whereabouts_change": ("character",),
            "world_fact_change": ("fact_id",),
            "character_belief_change": ("character", "belief_id"),
            "relationship_change": ("relationship_id",),
            "story_thread_change": ("thread_id",),
            "item_placement_change": ("item_id",),
            "mechanical_change": ("character",),
            "skill_mark_change": ("character", "skill_id"),
            "sanity_state_change": ("character",),
            "sanity_option_change": ("character",),
            "scene_record_change": ("scene_id",),
            "eligibility_change": ("character",),
            "clock_change": ("countdown_id",),
        }.get(kind, ())
        return (kind, *(effect.get(field) for field in fields))






    @staticmethod
    def _upsert_or_remove(container: dict[str, Any], effect: dict[str, Any], id_field: str, record: dict[str, Any]) -> None:
        ident = _name(effect.get(id_field), id_field)
        operation = effect.get("operation", "upsert")
        if operation == "remove": container.pop(ident, None)
        elif operation == "upsert": container[ident] = record
        else: raise ValueError(f"{effect['kind']}.operation must be upsert or remove")

    def _apply_effects(self, world: WorldState, gate: dict[str, Any], effects: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for effect in effects:
            kind = effect["kind"]
            if kind == "keeper_ruling":
                for key in ("character", "basis", "result"):
                    if not str(effect.get(key, "")).strip(): raise ValueError(f"keeper_ruling requires {key}")
            elif kind == "whereabouts_change":
                character = effect["character"]; action = gate["actions_by_character"].get(character)
                status = effect.get("status"); before = world.character_whereabouts[character]
                if status == "repositioned":
                    if not action or action["kind"] != "act": raise ValueError("repositioned whereabouts_change requires that character's act action")
                    if before.get("status") != "at_scene": raise ValueError("repositioned requires a character currently anchored at a scene")
                    if effect.get("scene_id") != before.get("scene_id"): raise ValueError("repositioned scene_id must equal the character's current scene_id")
                    world.character_whereabouts[character] = {**before, "position_note": str(effect.get("position_note", "")).strip()}
                    continue
                if not action or action["kind"] != "travel": raise ValueError("arrived/blocked/traveling whereabouts_change requires that character's travel action")
                target = action["travel"]["to"]
                if status == "arrived":
                    if effect.get("scene_id") != target: raise ValueError("arrived scene_id must equal travel.to")
                    required = int(action["travel"].get("required_ticks") or before.get("required_ticks") or 1)
                    progress = int(before.get("progress_ticks", 0)) + (1 if gate["clock_scope"] == "global" else required)
                    if gate["clock_scope"] == "global" and progress < required: raise ValueError("timed travel cannot arrive before required_ticks")
                    self.resolve_scene(world.module_id, target)
                    world.character_whereabouts[character] = {"status": "at_scene", "scene_id": target, "position_note": str(effect.get("position_note", "")).strip()}
                elif status == "blocked":
                    current = world.character_whereabouts[character]
                    if current["status"] == "traveling": current = {"status": "at_scene", "scene_id": current["origin_scene_id"], "position_note": str(effect.get("position_note", "")).strip()}
                    else: current = {**current, "position_note": str(effect.get("position_note", "")).strip()}
                    if not str(effect.get("basis", "")).strip(): raise ValueError("blocked whereabouts_change requires basis")
                    world.character_whereabouts[character] = current
                elif status == "traveling":
                    if effect.get("destination_scene_id") != target: raise ValueError("traveling destination_scene_id must equal travel.to")
                    current = world.character_whereabouts[character]
                    required = int(action["travel"].get("required_ticks") or current.get("required_ticks") or 0)
                    if required <= 1: raise ValueError("traveling result requires action.travel.required_ticks greater than 1")
                    origin = current["origin_scene_id"] if current["status"] == "traveling" else current["scene_id"]
                    progress = int(current.get("progress_ticks", 0)) + (1 if gate["clock_scope"] == "global" else required - int(current.get("progress_ticks", 0)) - 1)
                    if progress >= required: raise ValueError("travel has reached required_ticks and must resolve as arrived or blocked")
                    world.character_whereabouts[character] = {"status": "traveling", "origin_scene_id": origin, "destination_scene_id": target, "progress_ticks": progress, "required_ticks": required, "position_note": str(effect.get("position_note", "")).strip()}
                else: raise ValueError("whereabouts_change.status must be arrived, blocked, traveling, or repositioned")
            elif kind == "world_fact_change":
                disclosure = deepcopy(effect.get("disclosure"))
                record = {"statement": str(effect.get("statement", "")), "subject_refs": deepcopy(effect.get("subject_refs") or []), "disclosure": disclosure, "source_event_id": effect.get("source_event_id", "pending")}
                scope = disclosure.get("scope") if isinstance(disclosure, dict) else None
                valid_disclosure = scope in {"keeper_only", "all_characters"} and set(disclosure) == {"scope"}
                if scope == "characters":
                    ids = disclosure.get("character_ids")
                    valid_disclosure = set(disclosure) == {"scope", "character_ids"} and isinstance(ids, list) and bool(ids) and set(ids).issubset(world.characters)
                if effect.get("operation", "upsert") == "upsert" and (not record["statement"] or not valid_disclosure): raise ValueError("world_fact_change requires statement and valid disclosure")
                self._upsert_or_remove(world.world_facts, effect, "fact_id", record)
            elif kind == "character_belief_change":
                character = effect["character"]; record = {"statement": str(effect.get("statement", "")), "stance": effect.get("stance"), "source_event_id": effect.get("source_event_id", "pending")}
                if effect.get("operation", "upsert") == "upsert" and (not record["statement"] or record["stance"] not in {"believes", "suspects", "rejects"}): raise ValueError("character_belief_change requires statement and valid stance")
                self._upsert_or_remove(world.character_beliefs[character], effect, "belief_id", record)
            elif kind == "relationship_change":
                record = {"from_ref": deepcopy(effect.get("from_ref")), "to_ref": deepcopy(effect.get("to_ref")), "kind": effect.get("relationship_kind"), "description": effect.get("description"), "source_event_id": effect.get("source_event_id", "pending")}
                if effect.get("operation", "upsert") == "upsert" and any(not record.get(key) for key in ("from_ref", "to_ref", "kind", "description")): raise ValueError("relationship_change is incomplete")
                self._upsert_or_remove(world.entity_relationships, effect, "relationship_id", record)
            elif kind == "story_thread_change":
                record = {"summary": str(effect.get("summary", "")), "related_refs": deepcopy(effect.get("related_refs") or []), "source_event_id": effect.get("source_event_id", "pending")}
                if effect.get("operation", "upsert") == "upsert" and not record["summary"]: raise ValueError("story_thread_change requires summary")
                self._upsert_or_remove(world.open_story_threads, effect, "thread_id", record)
            elif kind == "item_placement_change":
                item_id = _name(effect.get("item_id"), "item_id"); operation = effect.get("operation")
                current_item = world.item_placements.get(item_id)
                acting = {name for name, action in gate["actions_by_character"].items() if action.get("kind") != "pass"}
                if operation == "consume":
                    character = effect.get("character")
                    if character not in acting or not current_item or current_item.get("holder") != {"type": "character", "id": character}: raise ValueError("consume requires the acting current holder")
                    world.item_placements.pop(item_id, None)
                elif operation in {"place", "transfer"}:
                    holder = effect.get("holder")
                    if not isinstance(holder, dict) or holder.get("type") not in {"character", "scene"} or not str(holder.get("id", "")).strip(): raise ValueError("item placement requires a valid holder")
                    if holder["type"] == "character" and holder["id"] not in world.characters: raise ValueError("unknown character item holder")
                    if holder["type"] == "scene" and holder["id"] not in world.scene_records: raise ValueError("unknown scene item holder")
                    if operation == "place" and current_item: raise ValueError("place cannot overwrite an existing item; use transfer")
                    if operation == "place" and holder["type"] == "character" and holder["id"] not in acting: raise ValueError("placing a new item with a character requires that character's explicit non-pass action")
                    if operation == "transfer":
                        if not current_item: raise ValueError("transfer requires an existing item")
                        source = current_item.get("holder") or {}
                        if source.get("type") == "character":
                            source_id = source.get("id")
                            if source_id not in acting: raise ValueError("transfer requires the current character holder's explicit non-pass action")
                            if holder["type"] == "character" and world.character_scene(source_id) != world.character_scene(holder["id"]): raise ValueError("character-to-character transfer requires both characters in the same scene")
                            if holder["type"] == "scene" and world.character_scene(source_id) != holder["id"]: raise ValueError("dropping an item requires the holder to be in the target scene")
                        elif source.get("type") == "scene":
                            if holder["type"] != "character" or holder["id"] not in acting or world.character_scene(holder["id"]) != source.get("id"): raise ValueError("acquiring a scene item requires an acting character in that scene")
                        else: raise ValueError("existing item holder is invalid")
                    world.item_placements[item_id] = {"label": str(effect.get("label") or world.item_placements.get(item_id, {}).get("label") or item_id), "holder": deepcopy(holder)}
                else: raise ValueError("item_placement_change.operation must be place, transfer, or consume")
            elif kind == "mechanical_change":
                current = world.character_mechanics[effect["character"]]
                for key, value in (effect.get("stats") or {}).items():
                    if key not in {"hp", "san", "mp", "luck"}: raise ValueError("mechanical_change has an unknown stat")
                    number = int(value)
                    if key == "san": number = min(number, int(current.get("derived", {}).get("san_max", 99)))
                    if key == "luck": number = min(99, number)
                    current["stats"][key] = max(0, number)
                for field in ("conditions", "notes"):
                    change = effect.get(field) or {}; values = set(current[field]); values.update(_list(change.get("add"), f"{field}.add")); values.difference_update(_list(change.get("remove"), f"{field}.remove")); current[field] = sorted(values)
            elif kind == "skill_mark_change":
                current = world.character_mechanics[effect["character"]]; ident = str(effect.get("skill_id", ""))
                if ident in NON_IMPROVABLE_SKILLS and effect.get("marked"): raise ValueError("this skill cannot receive a development mark")
                if ident not in current.get("skills", {}):
                    if not effect.get("marked"):
                        continue
                    record = standard_skill_record(ident, current.get("attributes", {}), marked=False)
                    if not record: raise UnknownAbilityError(path="effects.skill_id")
                    current.setdefault("skills", {})[ident] = record
                current["skills"][ident]["development_mark"] = bool(effect.get("marked"))
            elif kind == "sanity_state_change":
                current = world.character_mechanics[effect["character"]]
                current["stats"]["san"] = max(0, min(int(effect["stats"]["san"]), int(current.get("derived", {}).get("san_max", 99))))
                current["sanity"] = deepcopy(effect["sanity"])
                change = effect.get("conditions") or {}; values = set(current["conditions"]); values.update(_list(change.get("add"), "conditions.add")); values.difference_update(_list(change.get("remove"), "conditions.remove")); current["conditions"] = sorted(values)
            elif kind == "sanity_option_change":
                current = world.character_mechanics[effect["character"]]
                if not world.rule_options["sanity"]["mental_hardening"]: raise ValueError("mental hardening optional rule is disabled")
                mythos = int((current.get("skills", {}).get("cthulhu_mythos") or {}).get("value", 0))
                if mythos <= int(current.get("stats", {}).get("san", 0)): raise ValueError("mental hardening requires Cthulhu Mythos greater than current SAN")
                current["sanity"]["mental_hardening"] = True
            elif kind == "development_change":
                character = str(effect.get("character", ""))
                if character not in world.characters or not isinstance(effect.get("mechanics"), dict): raise ValueError("development_change is invalid")
                world.character_mechanics[character] = deepcopy(effect["mechanics"])
            elif kind == "scene_record_change":
                scene_id = effect["scene_id"]; self.resolve_scene(world.module_id, scene_id); current = world.scene_records.setdefault(scene_id, {"status": "inactive", "phase": "exploration", "npc_ids": [], "summary": "", "rule_bundle_ids": []})
                if "phase" in effect: current["phase"] = phase(effect["phase"])
                if "summary" in effect: current["summary"] = str(effect["summary"])
                for field in ("npc_ids", "rule_bundle_ids"):
                    change = effect.get(field) or {}; values = set(current[field]); values.update(_list(change.get("add"), f"{field}.add")); values.difference_update(_list(change.get("remove"), f"{field}.remove")); current[field] = sorted(values)
                unknown = set(current["rule_bundle_ids"]).difference(REQUESTABLE_RULES)
                if unknown: raise ValueError("unknown scene rule bundle: " + ", ".join(sorted(unknown)))
            elif kind == "eligibility_change":
                controller = str(effect.get("controller", "player"))
                if controller not in {"player", "keeper", "none"}: raise ValueError("eligibility_change.controller is invalid")
                world.action_eligibility[effect["character"]] = {"can_act": bool(effect["can_act"]), "controller": controller, "reason": str(effect.get("reason", "")), "restore_at_tick": effect.get("restore_at_tick")}
            elif kind == "clock_change":
                ident = _name(effect.get("countdown_id"), "countdown_id"); operation = effect.get("operation")
                if operation == "remove": world.global_clock["countdowns"].pop(ident, None)
                elif operation == "set":
                    remaining = int(effect.get("remaining_ticks", 0)); scope = effect.get("scope")
                    if remaining < 1: raise ValueError("clock_change remaining_ticks must be positive")
                    self._scope(world, scope); world.global_clock["countdowns"][ident] = {"remaining_ticks": remaining, "scope": deepcopy(scope)}
                else: raise ValueError("clock_change.operation must be set or remove")
            else: raise ValueError(f"unknown effect kind: {kind}")
        active_scenes = world.referenced_scene_ids()
        for scene_id, record in world.scene_records.items(): record["status"] = "active" if scene_id in active_scenes else "inactive"
        return effects

    def _apply_event_replay(self, world: WorldState, event: dict[str, Any]) -> None:
        if event.get("kind") == "session_started":
            opening = event.get("opening") or {}
            premise = str(opening.get("premise", "")).strip()
            scene_id = str(event.get("scene_id", "")).strip()
            event_id = str(event.get("event_id", "session-start"))
            if premise and scene_id:
                world.world_facts["opening-premise"] = {
                    "statement": premise,
                    "subject_refs": [{"type": "scene", "id": scene_id}],
                    "disclosure": {"scope": "all_characters"},
                    "source_event_id": event_id,
                }
            motives = opening.get("character_motives") or {}
            if isinstance(motives, dict):
                for character, motive in motives.items():
                    if character not in world.characters or not str(motive).strip():
                        continue
                    world.world_facts[f"opening-motive:{character}"] = {
                        "statement": f"{character}{str(motive).strip()}",
                        "subject_refs": [
                            {"type": "character", "id": character},
                            {"type": "scene", "id": scene_id},
                        ],
                        "disclosure": {"scope": "all_characters"},
                        "source_event_id": event_id,
                    }
            world.normalized()
            return
        if event.get("kind") == "intent_batch_resolved":
            executed = deepcopy(event.get("executed_actions") or {})
            actions_by_character = {
                str(action.get("character")): action
                for action in executed.values()
                if isinstance(action, dict) and action.get("character")
            }
            gate = {
                "actions_by_character": actions_by_character,
                "clock_scope": event.get("clock_scope", "local"),
            }
            self._apply_effects(world, gate, deepcopy(event.get("effects") or []))
            if gate["clock_scope"] == "global":
                self._advance_clock(world)
            world.intent_programs = deepcopy(event.get("intent_programs_after") or {})
            world.pending_action_gates = deepcopy(event.get("pending_action_gates_after") or {})
            if isinstance(event.get("dialogue_cursor_after"), dict):
                world.dialogue_cursor = deepcopy(event["dialogue_cursor_after"])
            world.normalized()
            return
        gate = deepcopy(event.get("gate") or {})
        self._apply_effects(world, gate, deepcopy(event.get("effects") or []))
        if gate.get("clock_scope") == "global": self._advance_clock(world)
        world.pending_action_gates.pop(str(event.get("gate_id", "")), None)
        world.normalized()

    @staticmethod
    def _advance_clock(world: WorldState) -> None:
        world.global_clock["tick"] += 1
        for ident, row in list(world.global_clock["countdowns"].items()):
            row["remaining_ticks"] = int(row["remaining_ticks"]) - 1
            if row["remaining_ticks"] <= 0: del world.global_clock["countdowns"][ident]
        world.recover_eligibility()

    def _prepare_profile_updates(self, before: WorldState, after: WorldState) -> dict[str, dict[str, Any]]:
        """Prepare permanent character writes without mutating the filesystem."""
        keys = ("attributes", "derived", "skills", "stats", "conditions", "notes", "sanity", "processed_development_ids")
        updates: dict[str, dict[str, Any]] = {}
        for name in after.characters:
            old_mechanics, new_mechanics = before.character_mechanics[name], after.character_mechanics[name]
            if all(old_mechanics.get(key) == new_mechanics.get(key) for key in keys):
                continue
            profile = self.characters.load(name)
            expected = int(old_mechanics.get("character_revision", profile["revision"]))
            if int(profile["revision"]) != expected:
                raise ValueError(f"character revision conflict for {name}")
            for key in keys:
                profile[key] = deepcopy(new_mechanics[key])
            new_mechanics["character_revision"] = expected + 1
            updates[name] = {
                "profile": profile,
                "expected_revision": expected,
                "profile_bytes": self.characters.profile_path(name).read_bytes(),
                "core_bytes": self.characters.core_path(name).read_bytes(),
            }
        return updates

    def _commit_resolution_transaction(self, state: ContextState, event: dict[str, Any], profile_updates: dict[str, dict[str, Any]]) -> None:
        ledger_size = self.events_path.stat().st_size if self.events_path.is_file() else 0
        try:
            for name, update in profile_updates.items():
                saved = self.characters.save(update["profile"], expected_revision=update["expected_revision"])
                if int(saved["revision"]) != int(state.world.character_mechanics[name]["character_revision"]):
                    raise ValueError(f"character revision write mismatch for {name}")
            self._append_event(event)
            self._commit_state(state)
        except Exception:
            for name, update in profile_updates.items():
                self.characters.profile_path(name).write_bytes(update["profile_bytes"])
                self.characters.core_path(name).write_bytes(update["core_bytes"])
            if self.events_path.is_file():
                with self.events_path.open("r+b") as handle:
                    handle.truncate(ledger_size)
                self._rebuild_event_index()
            raise


    def _develop(self, state: ContextState, development_id: str, character_names: Any, recover_luck: bool, dialogue_turn: int) -> dict[str, Any]:
        world = state.world; ident = _name(development_id, "development_id"); names = [_name(name, "character") for name in _list(character_names, "characters")]
        if not names or not set(names) <= set(world.characters): raise ValueError("develop requires one or more current characters")
        if world.pending_action_gates or world.timed(): raise ValueError("develop requires a safe point with no pending action gate, combat, chase, or countdown")
        if all(ident in world.character_mechanics[name].get("processed_development_ids", []) for name in names):
            prior = next((event for event in reversed(self._read_events()) if event.get("kind") == "character_development" and event.get("development_id") == ident), None)
            return self._result("resolved", event_id=(prior or {}).get("event_id"), idempotent=True, next_call={"tool": None, "operation": "narrate"}, delivery_text=(prior or {}).get("delivery_text", "该成长阶段已经结算。"))
        next_state = deepcopy(state); results: dict[str, Any] = {}; new_profiles: dict[str, dict[str, Any]] = {}; expected_revisions: dict[str, int] = {}
        for name in names:
            mechanics = next_state.world.character_mechanics[name]
            if ident in mechanics.get("processed_development_ids", []): raise ValueError(f"{name} has already processed this development_id")
            profile = self.characters.load(name); expected = int(mechanics.get("character_revision", 0))
            if expected != int(profile["revision"]): raise ValueError(f"character revision conflict for {name}")
            rows: list[dict[str, Any]] = []; san_bonus = 0
            for skill_id, skill in sorted(mechanics.get("skills", {}).items()):
                if not skill.get("development_mark"): continue
                current = int(skill["value"]); roll = _roll("1d100"); improved = int(roll["total"]) > current or int(roll["total"]) >= 96; increase = int(_roll("1d10")["total"]) if improved else 0
                new_value = current + increase; skill["value"] = new_value; skill["development_mark"] = False
                if current < 90 <= new_value: san_bonus += int(_roll("2d6")["total"])
                rows.append({"skill_id": skill_id, "label": skill["label"], "before": current, "roll": int(roll["total"]), "increase": increase, "after": new_value})
            for habit in mechanics["sanity"]["habituation"].values(): habit["accumulated_loss"] = max(0, int(habit.get("accumulated_loss", 0)) - 1)
            san_before = int(mechanics["stats"].get("san", 0)); san_max = int(mechanics.get("derived", {}).get("san_max", 99)); mechanics["stats"]["san"] = min(san_max, san_before + san_bonus)
            luck_result = None
            if recover_luck:
                luck_before = int(mechanics["stats"].get("luck", 0)); luck_roll = int(_roll("1d100")["total"]); luck_gain = int(_roll("1d10")["total"]) if luck_roll > luck_before else 0; luck_after = min(99, luck_before + luck_gain); mechanics["stats"]["luck"] = luck_after
                luck_result = {"before": luck_before, "roll": luck_roll, "increase": luck_gain, "after": luck_after}
            mechanics["processed_development_ids"] = unique(mechanics.get("processed_development_ids", []) + [ident])
            mechanics["character_revision"] = expected + 1
            profile.update({key: deepcopy(mechanics[key]) for key in ("attributes", "derived", "skills", "stats", "conditions", "notes", "sanity", "processed_development_ids")})
            new_profiles[name] = profile; expected_revisions[name] = expected
            results[name] = {"skills": rows, "san_bonus": mechanics["stats"]["san"] - san_before, "san_after": mechanics["stats"]["san"], "luck": luck_result}
        sequence = next_state.event_cursor + 1; event_id = f"event-{sequence:06d}"
        lines = [f"【成长】{name}｜" + ("；".join(f"{row['label']} {row['before']}→{row['after']}（成长骰 {row['roll']}，+{row['increase']}）" for row in result["skills"]) or "没有待结算的技能标记") for name, result in results.items()]
        for name, result in results.items():
            if result["san_bonus"]: lines.append(f"【成长奖励】{name}｜SAN +{result['san_bonus']}（当前 {result['san_after']}）")
            if result["luck"]: lines.append(f"【幸运恢复】{name}｜1D100={result['luck']['roll']}｜Luck {result['luck']['before']}→{result['luck']['after']}")
        delivery = "\n".join(lines); effects = [{"kind": "development_change", "character": name, "mechanics": deepcopy(next_state.world.character_mechanics[name])} for name in names]
        event = {"schema_version": 1, "sequence": sequence, "event_id": event_id, "kind": "character_development", "development_id": ident, "characters": names, "results": results, "effects": effects, "delivery_text": delivery, "created_at": datetime.now().astimezone().isoformat(timespec="seconds"), "state_version_after": state.state_version + 1}
        backups = {name: (self.characters.profile_path(name).read_bytes(), (self.characters.directory(name) / "core.md").read_bytes()) for name in names}; ledger_size = self.events_path.stat().st_size if self.events_path.is_file() else 0
        try:
            for name in names: self.characters.save(new_profiles[name], expected_revision=expected_revisions[name])
            self._append_event(event); next_state.event_cursor = sequence; next_state.world.dialogue_cursor["committed_turn"] = max(next_state.world.dialogue_cursor["committed_turn"], dialogue_turn); self._commit_state(next_state)
        except Exception:
            for name, (raw_profile, raw_core) in backups.items(): self.characters.profile_path(name).write_bytes(raw_profile); (self.characters.directory(name) / "core.md").write_bytes(raw_core)
            if self.events_path.is_file():
                with self.events_path.open("r+b") as handle: handle.truncate(ledger_size)
                self._rebuild_event_index()
            raise
        return self._result(
            "resolved",
            event_id=event_id,
            next_call={"tool": None, "operation": "deliver"},
            development_results=results,
            delivery_text=delivery,
        )

    def _validate_form_v11(
        self,
        world: WorldState,
        gate: dict[str, Any],
        form: dict[str, Any],
        answers: Any,
    ) -> tuple[dict[str, str], dict[str, str], list[dict[str, Any]], dict[str, Any]]:
        if not isinstance(answers, dict) or set(answers) != {"step_results", "step_outcomes", "sanity_responses", "effects", "narration"}:
            raise ValueError("Form v11 answers require exactly step_results, step_outcomes, sanity_responses, effects, and narration")
        required = set(form["required_results_for"])
        results = answers.get("step_results")
        outcomes = answers.get("step_outcomes")
        if not isinstance(results, dict) or set(results) != required:
            raise ValueError("step_results must cover exactly required_results_for")
        if not isinstance(outcomes, dict) or set(outcomes) != set(form["required_outcomes_for"]):
            raise ValueError("step_outcomes must cover exactly required_outcomes_for")
        if any(not str(value).strip() or str(value).strip().startswith("<填写") for value in outcomes.values()):
            raise ValueError("replace every step_outcome placeholder")
        index = self._step_index(world)
        normalized_results: dict[str, str] = {}
        for step_id, value in results.items():
            result = str(value).strip()
            if not result or result.startswith("<填写"):
                raise ValueError("replace every step_result placeholder")
            locked = form.get("locked_step_results", {}).get(step_id)
            if locked is not None and result != locked:
                raise ValueError("a locked step result cannot be rewritten")
            domain = COC7E_ADAPTER.result_domain(index[step_id][2]) if index[step_id][2].get("kind") == "act" else ({"arrived", "blocked", "traveling"} if index[step_id][2].get("kind") == "travel" else {"completed"})
            if result not in domain:
                raise ValueError("step_result is outside the adapter result domain")
            normalized_results[step_id] = result
        for step_id, rows in form.get("locked_check_results", {}).items():
            for row in rows:
                if str(row.get("text", "")) not in str(outcomes.get(step_id, "")):
                    raise ValueError("step_outcome must preserve every locked check result verbatim")
        for step_id, rows in form.get("locked_sanity_results", {}).items():
            for text in rows:
                if str(text) not in str(outcomes.get(step_id, "")):
                    raise ValueError("step_outcome must preserve every locked SAN result verbatim")

        responses = answers.get("sanity_responses")
        requirements = form.get("sanity_response_requirements", {})
        if not isinstance(responses, dict) or set(responses) != set(requirements):
            raise ValueError("sanity_responses must cover exactly sanity_response_requirements")
        for character, keys in requirements.items():
            row = responses.get(character)
            if not isinstance(row, dict) or set(row) != set(keys) or any(not str(row[key]).strip() for key in keys):
                raise ValueError("sanity response fields do not match the form")

        effects = answers.get("effects")
        if not isinstance(effects, list):
            raise ValueError("answers.effects must be an array")
        effects = deepcopy(effects)
        for locked in form.get("locked_effects", []):
            if effects.count(locked) != 1:
                raise ValueError("answers.effects must preserve each locked_effect exactly once")
            cell = self._effect_cell(locked)
            if any(effect != locked and self._effect_cell(effect) == cell for effect in effects if isinstance(effect, dict)):
                raise ValueError("an extra effect cannot rewrite a locked state cell")
        for step_id, result in normalized_results.items():
            for template in index[step_id][2].get("effect_templates") or []:
                if template.get("when") == result and template.get("effect") not in effects:
                    effects.append(deepcopy(template["effect"]))
        for effect in effects:
            if not isinstance(effect, dict) or effect.get("kind") not in form["allowed_effect_kinds"]:
                raise ValueError("effect kind is outside this Form v11")
            if effect.get("kind") in {"skill_mark_change", "sanity_state_change"} and effect not in form.get("locked_effects", []):
                raise ValueError("engine-generated effects may only be copied from locked_effects")
            character = effect.get("character")
            if character is not None and character not in form["allowed_characters"]:
                raise ValueError("effect character is outside this Form v11")
            scene_id = effect.get("scene_id") or effect.get("destination_scene_id")
            if scene_id is not None and scene_id not in form["allowed_scene_ids"]:
                raise ValueError("effect scene is outside this Form v11")

        allowed_refs = {kind: set(values) for kind, values in form.get("allowed_reference_ids", {}).items()}
        for effect in effects:
            if effect.get("operation", "upsert") == "remove":
                continue
            if effect.get("kind") == "world_fact_change" and effect.get("fact_id"):
                allowed_refs.setdefault("fact", set()).add(str(effect["fact_id"]))
            if effect.get("kind") == "story_thread_change" and effect.get("thread_id"):
                allowed_refs.setdefault("thread", set()).add(str(effect["thread_id"]))
            if effect.get("kind") == "item_placement_change" and effect.get("operation") == "place" and effect.get("item_id"):
                allowed_refs.setdefault("item", set()).add(str(effect["item_id"]))
            if effect.get("kind") == "scene_record_change":
                allowed_refs.setdefault("npc", set()).update(str(value) for value in (effect.get("npc_ids") or {}).get("add", []))

        def validate_reference(reference: Any) -> None:
            if not isinstance(reference, dict) or set(reference) != {"type", "id"}:
                raise ValueError("structural references require exactly type and id")
            kind, ident = str(reference.get("type", "")), str(reference.get("id", ""))
            if kind not in allowed_refs or ident not in allowed_refs[kind]:
                raise ValueError("structural reference is outside this Form v11")

        for effect in effects:
            for key in ("subject_refs", "related_refs"):
                for reference in effect.get(key) or []:
                    validate_reference(reference)
            for key in ("from_ref", "to_ref"):
                if key in effect:
                    validate_reference(effect[key])
            if effect.get("kind") == "world_fact_change" and effect.get("operation", "upsert") == "upsert":
                disclosure = effect.get("disclosure")
                if isinstance(disclosure, dict) and disclosure.get("scope") == "characters":
                    ids = disclosure.get("character_ids")
                    if not isinstance(ids, list) or not ids or not set(ids).issubset(form["allowed_characters"]):
                        raise ValueError("world fact disclosure exceeds this Form v11")

        for slot in form.get("required_effect_slots", []):
            step_id = str(slot["step_id"])
            expected = normalized_results[step_id]
            variants = [row for row in slot["choose_exactly_one"] if row["result_code"] == expected]
            if len(variants) != 1:
                raise ValueError("travel result has no matching effect slot")
            template = variants[0]["template"]
            matches = [effect for effect in effects if effect.get("kind") == "whereabouts_change" and effect.get("character") == template.get("character") and effect.get("status") == template.get("status")]
            if len(matches) != 1:
                raise ValueError("each travel step requires exactly one whereabouts effect matching step_results")

        narration = answers.get("narration")
        if not isinstance(narration, dict) or set(narration) != {"blocks", "closing_mode"}:
            raise ValueError("narration requires exactly blocks and closing_mode")
        if narration.get("closing_mode") not in {"ask_actions", "none"}:
            raise ValueError("narration.closing_mode is invalid")
        if not isinstance(narration.get("blocks"), list) or not narration["blocks"]:
            raise ValueError("narration.blocks must be non-empty")
        seen: list[str] = []
        for block in narration["blocks"]:
            if not isinstance(block, dict) or set(block) != {"scope", "characters", "segments"}:
                raise ValueError("narration block shape is invalid")
            if not isinstance(block.get("characters"), list) or not block["characters"]:
                raise ValueError("narration block requires characters")
            for segment in block.get("segments") or []:
                if segment.get("kind") == "outcome_ref" and set(segment) == {"kind", "step_id"}:
                    step_id = str(segment["step_id"])
                    if step_id not in required:
                        raise ValueError("outcome_ref references a step outside this form")
                    if form["step_refs"][step_id]["character"] not in block["characters"]:
                        raise ValueError("outcome_ref character is outside its narration block")
                    seen.append(step_id)
                else:
                    raise ValueError("narration segment is invalid")
        if set(seen) != required or len(seen) != len(required):
            raise ValueError("every executed step requires exactly one outcome_ref")
        return normalized_results, {str(key): str(value) for key, value in outcomes.items()}, effects, deepcopy(narration)

    @staticmethod
    def _validate_narration_v11(world: WorldState, form: dict[str, Any], narration: dict[str, Any]) -> None:
        for block in narration["blocks"]:
            scope = block["scope"]
            for character in block["characters"]:
                where = world.character_whereabouts[character]
                expected = (
                    {"kind": "scene", "scene_id": where["scene_id"]}
                    if where["status"] == "at_scene"
                    else {"kind": "transit", "origin_scene_id": where["origin_scene_id"], "destination_scene_id": where["destination_scene_id"]}
                )
                if scope != expected:
                    raise ValueError("narration scope does not match post-resolution whereabouts")

    @staticmethod
    def _delivery_text_v11(world: WorldState, packet: dict[str, Any], narration: dict[str, Any]) -> str:
        parts = list(packet.get("required_display_lines", []))
        blocks = narration["blocks"]
        for block in blocks:
            rendered: list[str] = []
            for segment in block["segments"]:
                rendered.append(str(packet["step_outcomes"][segment["step_id"]]).strip())
            body_parts: list[str] = []
            terminal = set("。！？!?；;：:\n")
            for value in rendered:
                value = value.strip()
                if not value:
                    continue
                if body_parts and body_parts[-1][-1] not in terminal and value[0] not in terminal:
                    body_parts[-1] += "。"
                body_parts.append(value)
            body = "".join(body_parts).strip()
            if len(blocks) > 1:
                scope = block["scope"]
                place = Path(scope["scene_id"]).stem if scope["kind"] == "scene" else f"途中：{Path(scope['origin_scene_id']).stem} → {Path(scope['destination_scene_id']).stem}"
                parts.append(f"【{place}｜{'、'.join(block['characters'])}】\n{body}")
            else:
                parts.append(body)
        if narration["closing_mode"] == "ask_actions":
            names = world.eligible_characters()
            if names:
                subject = names[0] if len(names) == 1 else "、".join(names[:-1]) + "和" + names[-1]
                parts.append(f"{subject}接下来想怎么做？")
        return "\n\n".join(part for part in parts if str(part).strip())

    def _packet_v11(self, gate: dict[str, Any], outcomes: dict[str, str], effects: list[dict[str, Any]], narration: dict[str, Any]) -> dict[str, Any]:
        visible = {ident: row for ident, row in gate.get("checks_by_id", {}).items() if not row.get("hidden")}
        lines: list[str] = []
        levels = {"critical": "大成功", "extreme": "极限成功", "hard": "困难成功", "success": "普通成功", "fail": "失败", "fumble": "大失败"}
        difficulties = {"normal": "普通", "hard": "困难", "extreme": "极难"}
        for step_id, row in visible.items():
            character = str(row.get("character") or "、".join(row.get("actors", [])))
            ability = str(row.get("ability") or row.get("purpose") or "效果骰")
            target = f" {row['target']}" if "target" in row else ""
            difficulty = f"｜难度 {difficulties.get(str(row.get('difficulty')), row.get('difficulty'))}" if row.get("kind") in {"ability", "opposed"} else ""
            verdict = levels.get(str(row.get("level", "")), str(row.get("level", "结果")))
            if row.get("kind") in {"ability", "opposed"}:
                verdict = ("通过" if row.get("passed") else "未通过") + f"（骰点等级：{verdict}）"
            expression = str(row["expression"]).upper()
            lines.append(f"【检定】{character}｜{ability}{target}{difficulty}｜{expression}={row['total']}｜{verdict}")
        for row in gate.get("sanity_by_id", {}).values():
            check = row.get("check_roll")
            verdict = "直接损失" if not check else ("成功" if row.get("branch") == "success" else ("大失败" if check.get("level") == "fumble" else "失败"))
            roll = f"1D100={check['total']}｜" if check else ""
            lines.append(f"【理智】{row['character']}｜SAN {row['san_before']}｜{roll}{verdict}｜损失 {row['actual_loss']}（{row['san_before']}→{row['san_after']}）")
        for effect in effects:
            if effect.get("kind") == "keeper_ruling":
                lines.append(f"【裁定】{effect['character']}｜{effect['basis']}｜{effect['result']}")
        return {
            "step_refs": deepcopy(gate.get("step_refs_by_character", {})),
            "checks": visible,
            "sanity": deepcopy(gate.get("sanity_by_id", {})),
            "step_outcomes": deepcopy(outcomes),
            "committed_effects": deepcopy(effects),
            "required_display_lines": lines,
            "narration": deepcopy(narration),
            "instruction": "已经原子提交；只交付 delivery_text。",
        }

    def _advance_program_cursors(
        self,
        world: WorldState,
        gate: dict[str, Any],
        results: dict[str, str],
    ) -> tuple[list[str], list[str]]:
        index = self._step_index(world)
        completed: list[str] = []
        ready: list[str] = []
        for character, refs in gate.get("step_refs_by_character", {}).items():
            program_id = index[str(refs[0])][0]
            program = world.intent_programs[program_id]
            for before, after in zip(refs, refs[1:]):
                endpoint = self._transition(index[str(before)][2], results[str(before)])
                if endpoint.get("kind") != "step" or endpoint.get("step_id") != after:
                    raise ValueError("executed step order does not match the selected branch")
            last = str(refs[-1])
            step = index[last][2]
            result = results[last]
            endpoint = self._transition(step, result)
            if result == "traveling":
                program.update(status="ready", current_step_id=last, pause=None)
                ready.append(program_id)
            elif result == "blocked" and result not in (step.get("transitions") or {}):
                program.update(status="paused", current_step_id=last, pause={"kind": "blocked", "reason": "当前世界状态使步骤无法继续"})
            elif endpoint.get("kind") == "step":
                program.update(status="ready", current_step_id=str(endpoint["step_id"]), pause=None)
                ready.append(program_id)
            else:
                program.update(status="completed", current_step_id="", pause=None)
                completed.append(program_id)
        return completed, ready

    def resolve(self, form_id: str, state_version: int, form_hash: str, answers: Any, dialogue_turn: int) -> dict[str, Any]:
        with self._lock:
            state = self.require_active()
            match = next(((gate_id, gate) for gate_id, gate in state.world.pending_action_gates.items() if (gate.get("resolution_form") or {}).get("form_id") == form_id), None)
            if not match:
                raise ValueError("form_id does not identify a pending Form v11")
            gate_id, gate = match
            form = self._current_form_v11(state, gate_id, gate)
            if form is None or int(state_version) != int(form["state_version"]) or str(form_hash) != str(form["form_hash"]):
                raise ValueError("Form v11 version or hash is stale")
            results, outcomes, effects, narration = self._validate_form_v11(state.world, gate, form, answers)
            next_state = state.next_version()
            event_id = f"event-{next_state.event_cursor + 1}"
            for effect in effects:
                if effect.get("kind") in {"world_fact_change", "character_belief_change", "relationship_change", "story_thread_change"}:
                    effect["source_event_id"] = event_id
            next_gate = next_state.world.pending_action_gates[gate_id]
            actions, actions_by_step = self._actions_for_gate(next_state.world, next_gate)
            execution_gate = deepcopy(next_gate)
            execution_gate["actions_by_character"] = actions
            execution_gate["actions_by_step"] = actions_by_step
            self._apply_effects(next_state.world, execution_gate, effects)
            self._validate_narration_v11(next_state.world, form, narration)
            completed, ready = self._advance_program_cursors(next_state.world, next_gate, results)
            if next_gate.get("clock_scope") == "global":
                self._advance_clock(next_state.world)
            delivered_narration = deepcopy(narration)
            if ready and next_gate.get("clock_scope") != "global" and not next_state.world.timed():
                delivered_narration["closing_mode"] = "none"
            packet = self._packet_v11(next_gate, outcomes, effects, delivered_narration)
            batch_delivery = self._delivery_text_v11(next_state.world, packet, delivered_narration)
            buffered_delivery = [*next_gate.get("delivery_buffer", []), batch_delivery]
            event = {
                "schema_version": 2,
                "sequence": next_state.event_cursor + 1,
                "event_id": event_id,
                "kind": "intent_batch_resolved",
                "module_id": next_state.world.module_id,
                "gate_id": gate_id,
                "clock_scope": next_gate.get("clock_scope", "local"),
                "step_results": deepcopy(results),
                "programs": {program_id: deepcopy(next_state.world.intent_programs[program_id]) for program_id in set(completed + ready)},
                "executed_actions": actions_by_step,
                "checks": deepcopy(next_gate.get("checks_by_id", {})),
                "sanity": deepcopy(next_gate.get("sanity_by_id", {})),
                "effects": deepcopy(effects),
                "narration_packet": packet,
                "delivery_text": batch_delivery,
                "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "state_version_after": next_state.state_version,
            }
            next_state.event_cursor = int(event["sequence"])
            for program_id in completed:
                next_state.world.intent_programs.pop(program_id, None)
            next_state.world.dialogue_cursor["committed_turn"] = max(int(next_state.world.dialogue_cursor.get("committed_turn", 0)), dialogue_turn)
            if ready and next_gate.get("clock_scope") != "global":
                token = hashlib.sha256(f"{next_state.state_version}:{','.join(sorted(ready))}".encode("utf-8")).hexdigest()[:24]
                for program_id in ready:
                    if program_id in next_state.world.intent_programs:
                        next_state.world.intent_programs[program_id]["pause"] = {"kind": "continuation", "token": token}
                next_gate["delivery_buffer"] = buffered_delivery
                next_gate["step_refs_by_character"] = {}
                next_gate["checks_by_id"] = {}
                next_gate["sanity_by_id"] = {}
                next_gate["check_decisions"] = {}
                next_gate["decision_options"] = {}
                next_gate["engine_locked_effects"] = []
                next_gate["locked_step_results"] = {}
                next_gate["events"] = []
                next_gate["scene_ids"] = []
                next_gate["rule_bundle_ids"] = []
                next_gate["resolution_form"] = None
                next_gate["continuation_token"] = token
                next_gate["status"] = "ready_to_resolve"
                event["intent_programs_after"] = deepcopy(next_state.world.intent_programs)
                event["pending_action_gates_after"] = deepcopy(next_state.world.pending_action_gates)
                event["dialogue_cursor_after"] = deepcopy(next_state.world.dialogue_cursor)
                profile_updates = self._prepare_profile_updates(state.world, next_state.world)
                self._commit_resolution_transaction(next_state, event, profile_updates)
                return self._result(
                    "continuation_ready",
                    event_id=event_id,
                    next_call={"tool": "coc_context_turn", "arguments": {"operation": "advance", "continuation_token": token}},
                )
            next_state.world.pending_action_gates.pop(gate_id, None)
            if ready and next_state.world.timed():
                queued_gate_id, queued_gate = self._new_program_gate(next_state, ready)
                next_state.world.pending_action_gates[queued_gate_id] = queued_gate
            self._coalesce_global_gates(next_state)
            delivery = "\n\n".join(value for value in buffered_delivery if value.strip())
            event["delivery_text"] = delivery
            event["intent_programs_after"] = deepcopy(next_state.world.intent_programs)
            event["pending_action_gates_after"] = deepcopy(next_state.world.pending_action_gates)
            event["dialogue_cursor_after"] = deepcopy(next_state.world.dialogue_cursor)
            profile_updates = self._prepare_profile_updates(state.world, next_state.world)
            self._commit_resolution_transaction(next_state, event, profile_updates)
            return self._result("resolved", event_id=event_id, next_call={"tool": None, "operation": "deliver"}, delivery_text=delivery)

    def turn(
        self,
        operation: str,
        *,
        programs: Any = None,
        gate_id: str | None = None,
        continuation_token: str | None = None,
        decisions: Any = None,
        program_id: str | None = None,
        command: str | None = None,
        replacement: Any = None,
        development_id: str = "",
        characters: Any = None,
        recover_luck: bool = False,
        dialogue_turn: int = 0,
    ) -> dict[str, Any]:
        with self._lock:
            state = self.require_active()
            world = state.world
            if operation == "develop":
                if dialogue_turn > 0 and dialogue_turn <= int(world.dialogue_cursor.get("committed_turn", 0)):
                    raise PlayerTurnAlreadyStructuredError("当前玩家消息已经结构化提交；等待新的玩家输入")
                return self._develop(state, development_id, characters, recover_luck, dialogue_turn)
            if operation != "advance" and dialogue_turn > 0 and dialogue_turn <= int(world.dialogue_cursor.get("committed_turn", 0)):
                raise PlayerTurnAlreadyStructuredError("当前玩家消息已经结构化提交；等待新的玩家输入")

            if operation == "compile":
                existing_ready = [
                    ident for ident, program in world.intent_programs.items()
                    if program.get("status") == "ready" and not program.get("pause")
                    and not any(
                        str(program.get("character")) in (row.get("step_refs_by_character") or {})
                        for row in world.pending_action_gates.values()
                    )
                ]
                new_ids = self._compile_programs_v6(world, programs, dialogue_turn)
                gate_id, gate = self._new_program_gate(state, unique(existing_ready + new_ids))
                if gate.get("clock_scope") == "local" and world.pending_action_gates:
                    self._assert_local_gate_independent(world, gate)
                world.pending_action_gates[gate_id] = gate
                if gate.get("clock_scope") == "global":
                    gate_id = self._coalesce_global_gates(state) or gate_id
                    gate = world.pending_action_gates[gate_id]
                world.dialogue_cursor["committed_turn"] = max(int(world.dialogue_cursor.get("committed_turn", 0)), dialogue_turn)
                next_call = self._next_for_gate_v6(state, gate_id, gate)
                if next_call.get("operation") == "continue":
                    gate["status"] = "collecting_actions"
                elif next_call.get("operation") == "decide":
                    gate["status"] = "awaiting_check_decision"
                else:
                    gate["status"] = "ready_to_resolve"
                self._commit_state(state)
                extra = {"delivery_text": self._decision_delivery(gate)} if gate["status"] == "awaiting_check_decision" else {}
                return self._result(gate["status"], gate_id=gate_id, next_call=next_call, **extra)

            if operation == "continue":
                gate = world.pending_action_gates.get(str(gate_id))
                if not gate or gate.get("status") != "collecting_actions":
                    raise ValueError("gate_id is not collecting programs")
                missing = set(gate["required_characters"]).difference(gate.get("step_refs_by_character", {}))
                rows = programs if isinstance(programs, list) else []
                if {str(row.get("character", "")) for row in rows if isinstance(row, dict)} - missing:
                    raise ValueError("continue accepts only programs for waiting characters")
                new_ids = self._compile_programs_v6(world, rows, dialogue_turn)
                self._merge_programs_into_gate(state, gate, new_ids)
                world.dialogue_cursor["committed_turn"] = max(int(world.dialogue_cursor.get("committed_turn", 0)), dialogue_turn)
                next_call = self._next_for_gate_v6(state, str(gate_id), gate)
                gate["status"] = "collecting_actions" if next_call.get("operation") == "continue" else ("awaiting_check_decision" if next_call.get("operation") == "decide" else "ready_to_resolve")
                self._commit_state(state)
                extra = {"delivery_text": self._decision_delivery(gate)} if gate["status"] == "awaiting_check_decision" else {}
                return self._result(gate["status"], gate_id=gate_id, next_call=next_call, **extra)

            if operation == "advance":
                token = str(continuation_token or "")
                ready_ids = [
                    ident for ident, program in world.intent_programs.items()
                    if program.get("status") == "ready" and (program.get("pause") or {}).get("kind") == "continuation" and (program.get("pause") or {}).get("token") == token
                ]
                if not token or not ready_ids:
                    raise ValueError("continuation_token is stale or unknown")
                continuation_gate = next(
                    (
                        (ident, row)
                        for ident, row in world.pending_action_gates.items()
                        if row.get("continuation_token") == token
                    ),
                    None,
                )
                if not continuation_gate:
                    raise ValueError("continuation_token has no persisted delivery buffer")
                for ident in ready_ids:
                    world.intent_programs[ident]["pause"] = None
                gate_id, saved_gate = continuation_gate
                new_gate_id, gate = self._new_program_gate(state, ready_ids)
                gate["delivery_buffer"] = deepcopy(saved_gate.get("delivery_buffer", []))
                gate["continuation_token"] = ""
                world.pending_action_gates.pop(gate_id, None)
                gate_id = new_gate_id
                if gate.get("clock_scope") == "local" and world.pending_action_gates:
                    self._assert_local_gate_independent(world, gate)
                world.pending_action_gates[gate_id] = gate
                if gate.get("clock_scope") == "global":
                    gate_id = self._coalesce_global_gates(state) or gate_id
                    gate = world.pending_action_gates[gate_id]
                next_call = self._next_for_gate_v6(state, gate_id, gate)
                gate["status"] = "collecting_actions" if next_call.get("operation") == "continue" else ("awaiting_check_decision" if next_call.get("operation") == "decide" else "ready_to_resolve")
                self._commit_state(state)
                extra = {"delivery_text": self._decision_delivery(gate)} if gate["status"] == "awaiting_check_decision" else {}
                return self._result(gate["status"], gate_id=gate_id, next_call=next_call, **extra)

            if operation == "decide":
                gate = world.pending_action_gates.get(str(gate_id))
                if not gate or gate.get("status") != "awaiting_check_decision":
                    raise ValueError("gate_id is not awaiting a check decision")
                self._apply_check_decisions(world, gate, decisions)
                index = self._step_index(world)
                for decision in decisions or []:
                    step_id = str(decision.get("check_id", ""))
                    if step_id not in index:
                        raise ValueError("decision check does not belong to an active intent step")
                    _, program, step = index[step_id]
                    check = gate["checks_by_id"][step_id]
                    result = COC7E_ADAPTER.frozen_result(step, check)
                    if result is None:
                        raise ValueError("decision did not produce a branch result")
                    gate["locked_step_results"][step_id] = result
                    endpoint = self._transition(step, result)
                    if endpoint.get("kind") == "step" and gate.get("clock_scope") != "global":
                        self._append_program_path(world, gate, str(program["program_id"]), start_step_id=str(endpoint["step_id"]))
                self._refresh_check_decisions(world, gate)
                gate["resolution_form"] = None
                world.dialogue_cursor["committed_turn"] = max(int(world.dialogue_cursor.get("committed_turn", 0)), dialogue_turn)
                next_call = self._next_for_gate_v6(state, str(gate_id), gate)
                gate["status"] = "awaiting_check_decision" if next_call.get("operation") == "decide" else "ready_to_resolve"
                self._commit_state(state)
                extra = {"delivery_text": self._decision_delivery(gate)} if gate["status"] == "awaiting_check_decision" else {}
                return self._result(gate["status"], gate_id=gate_id, next_call=next_call, **extra)

            if operation == "revise":
                ident = str(program_id or "")
                program = world.intent_programs.get(ident)
                if not program or program.get("status") != "paused":
                    raise ValueError("revise requires a paused program")
                character = str(program["character"])
                if command == "cancel":
                    world.intent_programs.pop(ident, None)
                    result = self._result("program_cancelled", program_id=ident, next_call={"tool": None, "operation": "wait_for_player"})
                elif command == "skip":
                    step = program_step(program)
                    endpoint = self._transition(step, "completed")
                    if endpoint.get("kind") == "step":
                        program.update(status="ready", current_step_id=str(endpoint["step_id"]), pause=None)
                    else:
                        world.intent_programs.pop(ident, None)
                    result = self._result("program_revised", program_id=ident, next_call={"tool": None, "operation": "wait_for_player"})
                elif command == "replace":
                    world.intent_programs.pop(ident, None)
                    if not isinstance(replacement, dict) or str(replacement.get("character", "")) != character:
                        raise ValueError("replacement must belong to the same character")
                    new_ids = self._compile_programs_v6(world, [replacement], dialogue_turn)
                    result = self._result("program_replaced", program_id=new_ids[0], next_call={"tool": None, "operation": "wait_for_player"})
                else:
                    raise ValueError("revise command must be skip, cancel, or replace")
                world.dialogue_cursor["committed_turn"] = max(int(world.dialogue_cursor.get("committed_turn", 0)), dialogue_turn)
                self._commit_state(state)
                return result

            raise ValueError("unknown coc_context_turn operation")

    def session(self, operation: str, label: str = "", close: bool = False, save_id: str = "", confirm: bool = False, dialogue_turn: int = 0, dialogue_session_id: str = "") -> dict[str, Any]:
        with self._lock:
            state = self.load_state()
            if operation == "save":
                if not state.is_active: raise ValueError("save requires lifecycle_state=active")
                state.world.dialogue_cursor["committed_turn"] = max(state.world.dialogue_cursor["committed_turn"], dialogue_turn); self._commit_state(state)
                now = datetime.now().astimezone(); base = f"save-{now:%Y%m%d-%H%M%S}"; save_name, suffix = base, 2
                while (self.sessions_dir / save_name).exists(): save_name, suffix = f"{base}-{suffix}", suffix + 1
                self.sessions_dir.mkdir(parents=True, exist_ok=True); temporary = Path(tempfile.mkdtemp(dir=self.sessions_dir, prefix=".save.")); destination = self.sessions_dir / save_name
                try:
                    _write(temporary / "manifest.json", {"schema_version": 6, "id": save_name, "label": label or f"{state.world.module_id} {now:%Y-%m-%d %H:%M}", "saved_at": now.isoformat(timespec="seconds")})
                    _write(temporary / "context_state.json", state.to_dict())
                    if self.events_path.is_file(): shutil.copy2(self.events_path, temporary / "events.jsonl")
                    if self.event_index_path.is_file(): shutil.copy2(self.event_index_path, temporary / "event_index.json")
                    os.replace(temporary, destination)
                finally:
                    if temporary.exists(): shutil.rmtree(temporary)
                if close:
                    idle = ContextState(state_version=state.state_version + 1, lifecycle_state="idle"); self.save(idle); self.events_path.unlink(missing_ok=True); self.event_index_path.unlink(missing_ok=True)
                return {"id": save_name, "closed": bool(close), "pending_action_gates": list(state.world.pending_action_gates), "next_step": "session_complete"}
            if operation == "resume":
                if state.lifecycle_state != "idle": raise ValueError("resume requires lifecycle_state=idle")
                root = self.sessions_dir / _name(save_id, "save ID"); path = root / "context_state.json"
                raw = json.loads(path.read_text(encoding="utf-8"))
                resumed = ContextState.from_dict(raw)
                if not resumed.is_active: raise ValueError("save does not contain an active world")
                resumed.world.dialogue_cursor = {"session_id": dialogue_session_id, "floor_turn": dialogue_turn, "committed_turn": dialogue_turn}; self._commit_state(resumed)
                source_events = root / "events.jsonl"
                if source_events.is_file(): shutil.copy2(source_events, self.events_path)
                else: self.events_path.unlink(missing_ok=True)
                source_index = root / "event_index.json"
                if source_index.is_file(): shutil.copy2(source_index, self.event_index_path)
                elif self.events_path.is_file(): self._rebuild_event_index()
                else: self.event_index_path.unlink(missing_ok=True)
                return {"lifecycle_state": "active", "next_step": "narrate_resume", "state": resumed.to_dict(), "pending_action_gates": list(resumed.world.pending_action_gates)}
            if operation == "discard":
                if not confirm: raise ValueError("discard requires confirm=true")
                discarded = state.lifecycle_state; idle = ContextState(state_version=state.state_version + 1, lifecycle_state="idle"); self.save(idle); self.events_path.unlink(missing_ok=True); self.event_index_path.unlink(missing_ok=True)
                return {"lifecycle_state": "idle", "next_step": "idle", "discarded_lifecycle": discarded}
            raise ValueError("operation must be save, resume, or discard")
