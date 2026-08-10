"""v5 lifecycle, action-gate, resolution-form, migration, and event storage."""
from __future__ import annotations

import hashlib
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

from .model import ContextState, SetupState, WorldState, phase, unique
from .routing import REQUESTABLE_RULES, select_rule_bundles
from .state_contract import EFFECT_KINDS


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


def _deep_merge(current: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(current)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def _stable_id(prefix: str, text: str) -> str:
    return f"{prefix}-{hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]}"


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
    if strength_size <= 64: db, build = "-2", -2
    elif strength_size <= 84: db, build = "-1", -1
    elif strength_size <= 124: db, build = "0", 0
    elif strength_size <= 164: db, build = "1d4", 1
    elif strength_size <= 204: db, build = "1d6", 2
    else:
        steps = 1 + (strength_size - 205) // 80
        db, build = f"{1 + steps}d6", 2 + steps
    mov = 7 if attributes["STR"] < attributes["SIZ"] and attributes["DEX"] < attributes["SIZ"] else 9 if attributes["STR"] > attributes["SIZ"] and attributes["DEX"] > attributes["SIZ"] else 8
    age = int(character.get("age", 0) or 0)
    if age >= 40: mov = max(1, mov - min(5, 1 + (age - 40) // 10))
    return {
        "half": {key: value // 2 for key, value in attributes.items()},
        "fifth": {key: value // 5 for key, value in attributes.items()},
        "skill_half": {key: int(value) // 2 for key, value in character["skills"].items()},
        "skill_fifth": {key: int(value) // 5 for key, value in character["skills"].items()},
        "hp": (attributes["CON"] + attributes["SIZ"]) // 10,
        "san": attributes["POW"], "mp": attributes["POW"] // 5, "mov": mov,
        "db": db, "build": build, "dodge": attributes["DEX"] // 2,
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
        self.legacy_preparation_path = self.saves_dir / "preparation_state.json"
        self.events_path = self.saves_dir / "events.jsonl"
        self.event_index_path = self.saves_dir / "event_index.json"
        self.sessions_dir = self.saves_dir / "sessions"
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
        if value.get("schema_version") != 1 or not value.get("entry_scene"): raise ValueError("guide manifest is invalid")
        self.resolve_scene(module, value["entry_scene"])
        return value

    def character_core_path(self, name: str) -> Path:
        name = _name(name, "character")
        flat = self.saves_dir / "characters" / f"{name}.md"
        return flat if flat.is_file() else self.saves_dir / "characters" / name / "core.md"

    def character_state_path(self, name: str) -> Path:
        return self.saves_dir / "characters" / _name(name, "character") / "state.json"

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
        characters.update(str(value) for value in (gate.get("required_characters") or []))
        characters.update(str(value) for value in (gate.get("actions_by_character") or {}))
        scenes.update(str(value) for value in (gate.get("scene_ids") or []))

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

    def _replace_events(self, events: list[dict[str, Any]], ledger_path: Path | None = None, index_path: Path | None = None) -> None:
        ledger = ledger_path or self.events_path; index_file = index_path or self.event_index_path
        text = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in events)
        _write_text(ledger, text)
        self._rebuild_event_index(ledger, index_file)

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

    def _backup_v4(self, path: Path) -> None:
        backup = path.with_name(path.stem + ".v4-backup" + path.suffix)
        if not backup.exists(): shutil.copy2(path, backup)

    def _migrate_v4(self, raw: dict[str, Any], *, source_path: Path | None = None) -> tuple[ContextState, list[dict[str, Any]]]:
        if source_path and source_path.is_file(): self._backup_v4(source_path)
        module = str(raw.get("module", ""))
        characters = unique(raw.get("characters", []))
        whereabouts: dict[str, dict[str, Any]] = {}
        for name in characters:
            transit = (raw.get("transits") or {}).get(name)
            if isinstance(transit, dict):
                whereabouts[name] = {
                    "status": "traveling", "origin_scene_id": str(transit.get("from") or (raw.get("locations") or {}).get(name, "")),
                    "destination_scene_id": str(transit.get("to", "")), "progress_ticks": int(transit.get("progress", 0)),
                    "required_ticks": int(transit.get("required", 1)), "position_note": str((raw.get("positions") or {}).get(name, "途中")),
                }
            else:
                whereabouts[name] = {"status": "at_scene", "scene_id": str((raw.get("locations") or {}).get(name, "")), "position_note": str((raw.get("positions") or {}).get(name, "场景内（未细分）"))}
        scenes = {
            scene: {"status": "active", "phase": row.get("phase", "exploration"), "npc_ids": row.get("npcs", []), "summary": row.get("summary", ""), "rule_bundle_ids": row.get("rules", [])}
            for scene, row in (raw.get("scenes") or {}).items() if isinstance(row, dict)
        }
        for scene, summary in (raw.get("scene_history") or {}).items():
            scenes.setdefault(scene, {"status": "inactive", "phase": "exploration", "npc_ids": [], "summary": str(summary), "rule_bundle_ids": []})
        world_facts: dict[str, dict[str, Any]] = {}
        beliefs: dict[str, dict[str, Any]] = {name: {} for name in characters}
        facts = raw.get("facts") or {}
        for text in facts.get("known_clues", []):
            ident = _stable_id("legacy-fact", str(text))
            world_facts[ident] = {"statement": str(text), "subject_refs": [], "disclosure": {"scope": "all_characters"}, "source_event_id": "migration-v4"}
            for name in characters:
                beliefs[name][ident] = {"statement": str(text), "stance": "believes", "source_event_id": "migration-v4"}
        for text in facts.get("unrevealed", []):
            ident = _stable_id("legacy-fact", str(text))
            world_facts[ident] = {"statement": str(text), "subject_refs": [], "disclosure": {"scope": "keeper_only"}, "source_event_id": "migration-v4"}
        for name, rows in (raw.get("knowledge") or {}).items():
            if name not in beliefs: continue
            for text in rows or []:
                ident = _stable_id(f"legacy-belief-{name}", str(text))
                beliefs[name][ident] = {"statement": str(text), "stance": "believes", "source_event_id": "migration-v4"}
        threads = {
            _stable_id("legacy-thread", str(text)): {"summary": str(text), "related_refs": [], "source_event_id": "migration-v4"}
            for text in facts.get("pending", [])
        }
        gates: dict[str, dict[str, Any]] = {}
        for gate_id, old in (raw.get("pending_beats") or {}).items():
            required = unique(old.get("participants", []))
            actions = deepcopy(old.get("declarations") or {})
            checks: dict[str, dict[str, Any]] = {}
            for check_id, check in (old.get("checks") or {}).items():
                if not isinstance(check, dict): continue
                allowed = {"kind", "actors", "trigger", "purpose", "hidden", "ability", "adjudication_basis", "bonus", "penalty", "stakes", "expression", "total", "detail", "target", "difficulty", "level", "passed"}
                frozen = {key: deepcopy(value) for key, value in check.items() if key in allowed}
                if "expression" not in frozen and check.get("dice"): frozen["expression"] = str(check["dice"])
                checks[str(check_id)] = frozen
            status = "collecting_actions" if set(required).difference(actions) else "ready_to_resolve"
            gates[str(gate_id)] = {
                "status": status, "clock_scope": "global" if old.get("mode") == "global" else "local",
                "required_characters": required, "actions_by_character": actions, "checks_by_id": checks,
                "events": deepcopy(old.get("causes") or []), "scene_ids": unique(old.get("scenes", [])),
                "rule_bundle_ids": unique(old.get("rules_needed", [])), "resolution_form": None,
            }
        mechanics = raw.get("character_states") or {}
        eligibility = {
            name: {"can_act": bool(row.get("can_act", True)), "reason": str(row.get("reason", "")), "restore_at_tick": row.get("until_tick")}
            for name, row in (raw.get("eligibility") or {}).items()
        }
        countdowns = {
            str(ident): {"remaining_ticks": int(row.get("remaining_ticks", row.get("remaining", 0))), "scope": deepcopy(row.get("scope") or {"type": "global"})}
            for ident, row in ((raw.get("timeline") or {}).get("countdowns") or {}).items() if isinstance(row, dict) and int(row.get("remaining_ticks", row.get("remaining", 0)) or 0) > 0
        }
        world = WorldState(
            module_id=module, characters=characters, character_whereabouts=whereabouts, scene_records=scenes,
            world_facts=world_facts, character_beliefs=beliefs, open_story_threads=threads,
            item_placements=deepcopy(raw.get("items") or {}), character_mechanics=mechanics,
            action_eligibility=eligibility, global_clock={"tick": int((raw.get("timeline") or {}).get("tick", 0)), "countdowns": countdowns},
            pending_action_gates=gates, dialogue_cursor=deepcopy(raw.get("dialogue") or {}),
        ).normalized()
        imported: list[dict[str, Any]] = []
        for seq, beat in enumerate(raw.get("recent_beats") or [], 1):
            imported.append({"schema_version": 1, "sequence": seq, "event_id": str(beat.get("id", f"legacy-{seq}")), "kind": "imported_v4_event", "legacy_payload": deepcopy(beat), "effects": [], "created_at": datetime.now().astimezone().isoformat(timespec="seconds")})
        state = ContextState(state_version=1, lifecycle_state="active", world=world, event_cursor=len(imported))
        for gate_id, gate in state.world.pending_action_gates.items():
            if gate["status"] == "ready_to_resolve":
                gate["resolution_form"] = self._form(state, gate_id, gate, form_state_version=state.state_version)
        return state, imported

    def _migrate_legacy_preparation(self) -> ContextState | None:
        if not self.legacy_preparation_path.is_file(): return None
        raw = json.loads(self.legacy_preparation_path.read_text(encoding="utf-8"))
        self._backup_v4(self.legacy_preparation_path)
        setup = SetupState(
            module_id=str(raw.get("module", "")), characters=raw.get("characters", []),
            character_creation_active=bool(raw.get("character_creation_active", False)), character_draft=deepcopy(raw.get("character_draft") or {}),
            dialogue_cursor=deepcopy(raw.get("dialogue") or {}),
        )
        state = ContextState(state_version=1, lifecycle_state="preparing", setup=setup)
        self.save(state)
        self.legacy_preparation_path.unlink(missing_ok=True)
        return state

    def load_state(self) -> ContextState:
        with self._lock:
            if not self.state_path.is_file():
                migrated = self._migrate_legacy_preparation()
                return migrated or ContextState()
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if raw.get("schema_version") == 4:
                state, events = self._migrate_v4(raw, source_path=self.state_path)
                self._replace_events(events)
                self.save(state)
                self.legacy_preparation_path.unlink(missing_ok=True)
                return state
            state = ContextState.from_dict(raw)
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
            result["modules"] = []
            root = self.coc_root / "build" / "guides"
            for path in sorted(root.iterdir() if root.is_dir() else [], key=lambda item: item.name.casefold()):
                try:
                    if path.is_dir():
                        manifest = self.load_manifest(path.name)
                        result["modules"].append({"id": path.name, "title": manifest.get("title", path.name), "player_summary": manifest.get("player_summary", "")})
                except (ValueError, FileNotFoundError, json.JSONDecodeError): pass
        if "characters" in selected:
            root = self.saves_dir / "characters"
            result["characters"] = [{"name": path.stem if path.is_file() else path.name, "has_core": path.is_file() or (path / "core.md").is_file()} for path in sorted(root.iterdir() if root.is_dir() else [], key=lambda item: item.name.casefold()) if path.is_dir() or path.suffix.lower() == ".md"]
        if "saves" in selected:
            result["saves"] = []
            for path in sorted(self.sessions_dir.iterdir() if self.sessions_dir.is_dir() else [], key=lambda item: item.name, reverse=True):
                try:
                    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
                    raw = json.loads((path / "context_state.json").read_text(encoding="utf-8"))
                    if raw.get("schema_version") == 4:
                        module, characters = raw.get("module", ""), raw.get("characters", [])
                    else:
                        parsed = ContextState.from_dict(raw); module, characters = parsed.world.module_id, parsed.world.characters
                    result["saves"].append({"id": manifest["id"], "label": manifest["label"], "module": module, "characters": characters, "saved_at": manifest["saved_at"]})
                except Exception: pass
        return {**result, "next_step": "show_catalog"}

    def _select(self, setup: SetupState, module: Any, characters: Any) -> None:
        if module is not None:
            setup.module_id = _name(module, "module"); self.load_manifest(setup.module_id)
        if characters is not None:
            setup.characters = [_name(name, "character") for name in _list(characters, "characters")]
            for name in setup.characters:
                if not self.character_core_path(name).is_file(): raise FileNotFoundError(f"character card does not exist: {name}")

    def _finalize_character(self, value: Any) -> tuple[str, dict[str, Any]]:
        if not isinstance(value, dict): raise ValueError("character must be an object")
        character = deepcopy(value); name = _name(character.get("name"), "character")
        required = {"STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU"}
        if not isinstance(character.get("attributes"), dict) or set(character["attributes"]) != required: raise ValueError("character.attributes must contain exactly STR, CON, SIZ, DEX, APP, INT, POW, EDU")
        if not str(character.get("occupation", "")).strip() or not isinstance(character.get("skills"), dict): raise ValueError("character requires occupation and skills")
        if not isinstance(character.get("background"), dict) or len([v for v in character["background"].values() if str(v).strip()]) < 2: raise ValueError("character requires at least two non-empty background entries")
        if not isinstance(character.get("equipment"), list): raise ValueError("character requires equipment array")
        root, target = self.saves_dir / "characters", self.saves_dir / "characters" / name
        if target.exists() or (root / f"{name}.md").exists(): raise FileExistsError(f"character already exists and will not be overwritten: {name}")
        character["name"] = name; derived = _derived(character); root.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(dir=root, prefix=".character."))
        try:
            _write_text(temporary / "core.md", _render_character(character, derived))
            _write(temporary / "state.json", {"schema_version": 5, "name": name, "stats": {"hp": derived["hp"], "san": derived["san"], "mp": derived["mp"], "luck": int(character["luck"])}, "conditions": [], "notes": [], "derived": derived})
            os.replace(temporary, target)
        finally:
            if temporary.exists(): shutil.rmtree(temporary)
        return name, derived

    def setup(self, operation: str, module: Any = None, characters: Any = None, patch: Any = None, character: Any = None, add_to_session: Any = None, dialogue_turn: int = 0, dialogue_session_id: str = "") -> dict[str, Any]:
        with self._lock:
            state = self.load_state()
            if state.lifecycle_state == "active": raise ValueError("setup is unavailable while lifecycle_state=active")
            if state.lifecycle_state == "idle": state = ContextState(state_version=state.state_version, lifecycle_state="preparing", setup=SetupState())
            setup = state.setup
            setup.dialogue_cursor = {"session_id": dialogue_session_id, "floor_turn": dialogue_turn, "committed_turn": dialogue_turn}
            if operation == "select": self._select(setup, module, characters); next_step = "complete_setup"
            elif operation == "begin_character": setup.character_creation_active = True; setup.character_draft = {}; next_step = "collect_character"
            elif operation == "update_character":
                if not setup.character_creation_active: raise ValueError("begin_character must be called before update_character")
                if not isinstance(patch, dict) or not patch: raise ValueError("update_character requires a non-empty patch")
                setup.character_draft = _deep_merge(setup.character_draft, patch); next_step = "continue_character"
            elif operation == "finalize_character":
                if not setup.character_creation_active: raise ValueError("begin_character must be called before finalize_character")
                name, derived = self._finalize_character(character)
                if bool(add_to_session): setup.characters = unique(setup.characters + [name])
                setup.character_creation_active = False; setup.character_draft = {}; self._commit_state(state)
                return {"lifecycle_state": "preparing", "next_step": "complete_setup", "created_character": name, "derived": derived, "missing": setup.missing, "setup": setup.to_dict()}
            elif operation == "start":
                self._select(setup, module, characters)
                if setup.character_creation_active: raise ValueError("cannot start while character creation is unfinished")
                if setup.missing: raise ValueError("cannot start; missing " + ", ".join(setup.missing))
                entry = self.load_manifest(setup.module_id)["entry_scene"]
                mechanics: dict[str, Any] = {}
                for name in setup.characters:
                    path = self.character_state_path(name)
                    try: mechanics[name] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
                    except json.JSONDecodeError: mechanics[name] = {}
                world = WorldState(
                    module_id=setup.module_id, characters=setup.characters,
                    character_whereabouts={name: {"status": "at_scene", "scene_id": entry, "position_note": "场景入口"} for name in setup.characters},
                    scene_records={entry: {"status": "active", "phase": "exploration", "npc_ids": [], "summary": "", "rule_bundle_ids": []}},
                    character_mechanics=mechanics, dialogue_cursor=setup.dialogue_cursor,
                )
                state.lifecycle_state = "active"; state.setup = None; state.world = world; state.event_cursor = 0
                self.events_path.unlink(missing_ok=True); self.event_index_path.unlink(missing_ok=True); self.legacy_preparation_path.unlink(missing_ok=True); self._commit_state(state)
                return {"lifecycle_state": "active", "next_step": "narrate_opening", "state": state.to_dict()}
            else: raise ValueError("unknown setup operation")
            self._commit_state(state)
            return {"lifecycle_state": "preparing", "next_step": next_step, "missing": setup.missing, "setup": setup.to_dict()}

    def _actions(self, world: WorldState, rows: Any) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for row in rows or []:
            character, kind = _name(row.get("character"), "character"), str(row.get("kind", ""))
            if character not in world.characters or character in result or kind not in {"act", "pass", "travel"}: raise ValueError("action is invalid, duplicate, or has an unknown character")
            if not world.action_eligibility[character]["can_act"]: raise ValueError(f"{character} cannot act: {world.action_eligibility[character]['reason'] or 'state restriction'}")
            action = deepcopy(row)
            if kind == "travel":
                destination = _name(action["travel"]["to"], "travel destination"); self.resolve_scene(world.module_id, destination); action["travel"]["to"] = destination
                current = world.character_whereabouts[character]
                if current["status"] == "traveling" and current["destination_scene_id"] != destination: raise ValueError("a traveling character must continue toward the same destination")
            result[character] = action
        return result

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

    def _checks(self, rows: Any, existing: dict[str, Any]) -> dict[str, Any]:
        result = dict(existing)
        for row in rows or []:
            ident = _name(row.get("id"), "check ID")
            if ident in result: raise ValueError("check ID already exists; reuse the saved result instead of rerolling")
            kind = row["kind"]
            roll = _roll(row["dice"], row.get("target") if kind == "ability" else None, row.get("difficulty", "normal"), row.get("bonus", 0), row.get("penalty", 0))
            roll.update({key: deepcopy(row[key]) for key in ("kind", "actors", "trigger", "purpose", "hidden", "ability", "adjudication_basis", "bonus", "penalty", "stakes") if key in row}); result[ident] = roll
        return result

    @staticmethod
    def _effect_commitments(actions: dict[str, Any], checks: dict[str, Any], rows: Any) -> list[dict[str, Any]]:
        """Validate model-declared semantic links without interpreting prose."""
        result: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows or []:
            if not isinstance(row, dict) or set(row) != {"trigger", "effect"}:
                raise ValueError("effect_commitments entries require exactly trigger and effect")
            trigger, effect = row.get("trigger"), row.get("effect")
            if not isinstance(trigger, dict) or not isinstance(effect, dict):
                raise ValueError("effect commitment trigger and effect must be objects")
            if trigger.get("kind") == "action":
                character = str(trigger.get("character", ""))
                if set(trigger) != {"kind", "character"} or character not in actions or actions[character].get("kind") == "pass":
                    raise ValueError("action effect commitment must target a non-pass action in the same call")
            elif trigger.get("kind") == "check_stake":
                check_id, stake = str(trigger.get("check_id", "")), str(trigger.get("stake", ""))
                check = checks.get(check_id)
                if set(trigger) != {"kind", "check_id", "stake"} or not check or check.get("kind") != "ability":
                    raise ValueError("check_stake effect commitment must target an ability check in the same call")
                if stake not in (check.get("stakes") or {}):
                    raise ValueError("check_stake effect commitment must target a stake declared by that check")
            else:
                raise ValueError("effect commitment trigger kind must be action or check_stake")
            effect_character = str(effect.get("character", ""))
            if effect.get("kind") == "whereabouts_change" and (actions.get(effect_character) or {}).get("kind") == "travel":
                raise ValueError("travel whereabouts cannot be an effect_commitment; omit it and choose arrived/blocked/traveling from required_effect_slots after destination context loads")
            ident = json.dumps(row, ensure_ascii=False, sort_keys=True)
            if ident in seen:
                raise ValueError("effect_commitments must not contain duplicates")
            seen.add(ident); result.append(deepcopy(row))
        return result

    def _new_gate(self, state: ContextState, actions: dict[str, Any], checks: Any, events: Any, rules_needed: list[str], effect_commitments: Any = None) -> tuple[str, dict[str, Any]]:
        world = state.world; global_scope = world.timed(); required = set(world.eligible_characters()) if global_scope else set(actions); scenes = {world.character_scene(name) for name in actions}
        causes = []
        for event in events or []:
            people, event_scenes = self._scope(world, event["scope"]); causes.append(deepcopy(event)); scenes |= event_scenes
            if event.get("response_required", True): required |= people
        for check in checks or []:
            actors = set(_list(check.get("actors"), "checks.actors"))
            if not actors <= set(world.characters): raise ValueError("check has an unknown actor")
            if check["trigger"] == "declared" and not actors <= set(actions): raise ValueError("declared checks require actions from every actor")
            if check["trigger"] == "declared": required |= actors & set(world.eligible_characters())
            scenes |= {world.character_scene(name) for name in actors}
        gate_id = f"gate-{state.state_version + 1}-{datetime.now():%H%M%S%f}"
        declared_checks: dict[str, Any] = {}
        for row in checks or []:
            ident = _name(row.get("id"), "check ID")
            if ident in declared_checks: raise ValueError("check ID already exists; use a unique ID")
            declared_checks[ident] = row
        commitments = self._effect_commitments(actions, declared_checks, effect_commitments)
        frozen_checks = self._checks(checks, {})
        gate = {
            "status": "collecting_actions", "clock_scope": "global" if global_scope else "local",
            "required_characters": sorted(required), "actions_by_character": deepcopy(actions), "checks_by_id": frozen_checks,
            "events": causes, "scene_ids": sorted(scenes), "rule_bundle_ids": rules_needed, "resolution_form": None,
            "effect_commitments": commitments,
        }
        return gate_id, gate

    @staticmethod
    def _applicable_stake_by_check(gate: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Select the predeclared stake that constrains each frozen ability check."""
        result: dict[str, dict[str, Any]] = {}
        for check_id, check in gate.get("checks_by_id", {}).items():
            if check.get("kind") != "ability":
                continue
            stakes = check.get("stakes") if isinstance(check.get("stakes"), dict) else {}
            level, passed = str(check.get("level", "fail")), bool(check.get("passed", False))
            if passed:
                source = "success"
            elif level == "fumble" and str(stakes.get("fumble", "")).strip():
                source = "fumble"
            else:
                source = "failure"
            result[str(check_id)] = {
                "result_level": level,
                "passed_declared_difficulty": passed,
                "source": source,
                "text": str(stakes.get(source, "")),
            }
        return result

    def _form(self, state: ContextState, gate_id: str, gate: dict[str, Any], *, form_state_version: int | None = None) -> dict[str, Any]:
        actions = gate["actions_by_character"]
        allowed_scenes = set(gate.get("scene_ids", []))
        for action in actions.values():
            if action["kind"] == "travel": allowed_scenes.add(action["travel"]["to"])
        next_version = state.state_version + 1 if form_state_version is None else form_state_version
        base = {
            "form_id": f"form-{gate_id.removeprefix('gate-')}", "form_contract_version": 8, "state_version": next_version,
            "required_outcomes_for": sorted(actions),
            "required_whereabouts_for": sorted(name for name, action in actions.items() if action["kind"] == "travel"),
            "allowed_characters": sorted(set(actions) | {name for check in gate["checks_by_id"].values() for name in check.get("actors", [])}),
            "allowed_scene_ids": sorted(allowed_scenes), "allowed_effect_kinds": list(EFFECT_KINDS[1:]),
            "allowed_reference_ids": {
                "character": sorted(state.world.characters),
                "scene": sorted(set(state.world.scene_records) | allowed_scenes),
                "npc": sorted({npc for record in state.world.scene_records.values() for npc in record.get("npc_ids", [])}),
                "item": sorted(state.world.item_placements),
                "fact": sorted(state.world.world_facts),
                "thread": sorted(state.world.open_story_threads),
            },
            "creatable_reference_types": ["npc", "item", "fact", "thread"],
            "applicable_stake_by_check": self._applicable_stake_by_check(gate),
        }
        locked_check_results: dict[str, list[dict[str, str]]] = {}
        for character in sorted(actions):
            rows = []
            for check_id, check in sorted(gate["checks_by_id"].items()):
                if check.get("kind") != "ability" or character not in check.get("actors", []):
                    continue
                applicable = base["applicable_stake_by_check"].get(check_id) or {}
                text = str(applicable.get("text", "")).strip()
                if text:
                    rows.append({"check_id": str(check_id), "text": text})
            if rows:
                locked_check_results[character] = rows
        base["locked_check_results"] = locked_check_results
        locked_effects: list[dict[str, Any]] = []
        for commitment in gate.get("effect_commitments", []):
            trigger = commitment.get("trigger") or {}
            committed_effect = commitment.get("effect") or {}
            committed_character = str(committed_effect.get("character", ""))
            if committed_effect.get("kind") == "whereabouts_change" and (actions.get(committed_character) or {}).get("kind") == "travel":
                # v6 could lock a travel result before the destination guide was
                # loaded, colliding with required_effect_slots. v8 deterministically
                # drops that premature lock while preserving the action and dice.
                continue
            applies = trigger.get("kind") == "action"
            if trigger.get("kind") == "check_stake":
                applicable = base["applicable_stake_by_check"].get(str(trigger.get("check_id"))) or {}
                applies = applicable.get("source") == trigger.get("stake")
            if applies:
                effect = deepcopy(committed_effect)
                if effect not in locked_effects:
                    locked_effects.append(effect)
        base["locked_effects"] = locked_effects
        required_effect_slots = []
        for character in base["required_whereabouts_for"]:
            destination = actions[character]["travel"]["to"]
            variants = [
                {"meaning": "模型裁定角色已经抵达目标剧情地点（不等于进入建筑内部）；position_note 只填纯空间锚点，不填门锁等环境状态", "template": {"kind": "whereabouts_change", "character": character, "status": "arrived", "scene_id": destination, "position_note": "<填写抵达后的纯空间锚点>"}},
                {"meaning": "模型裁定角色未能开始或完成移动，实际地点保持不变；position_note 只填纯空间锚点", "template": {"kind": "whereabouts_change", "character": character, "status": "blocked", "position_note": "<填写角色仍在的纯空间锚点>", "basis": "<填写受阻依据>"}},
            ]
            if int(actions[character]["travel"].get("required_ticks", 0) or 0) > 1:
                variants.append({"meaning": "计时旅行尚未达到 required_ticks", "template": {"kind": "whereabouts_change", "character": character, "status": "traveling", "destination_scene_id": destination, "position_note": "<填写途中的纯空间锚点>"}})
            required_effect_slots.append({"slot_id": f"whereabouts:{character}", "kind": "whereabouts_change", "character": character, "choose_exactly_one": variants})
        base["answer_template"] = {
            "action_outcomes": {name: "；".join(row["text"] for row in locked_check_results[name]) if name in locked_check_results else "<只写 submit 前已经确定、且不超出 action.intent 的直接结果；不重读 guide 或追加下一步动作。若没有进一步受支持内容，写该角色没有获得更多可确认信息>" for name in sorted(actions)},
            "effects": deepcopy(locked_effects),
            "narration": {"blocks": [], "closing_mode": "ask_actions"},
        }
        narration_groups: dict[str, dict[str, Any]] = {}
        for character, action in sorted(actions.items()):
            where = state.world.character_whereabouts[character]
            if action["kind"] == "travel":
                destination = action["travel"]["to"]
                if int(action["travel"].get("required_ticks", 0) or 0) > 1:
                    origin = where.get("origin_scene_id") if where["status"] == "traveling" else where.get("scene_id")
                    scope = {"kind": "transit", "origin_scene_id": origin, "destination_scene_id": destination}
                else:
                    scope = {"kind": "scene", "scene_id": destination}
            elif where["status"] == "traveling":
                scope = {"kind": "transit", "origin_scene_id": where["origin_scene_id"], "destination_scene_id": where["destination_scene_id"]}
            else:
                scope = {"kind": "scene", "scene_id": where["scene_id"]}
            key = json.dumps(scope, ensure_ascii=False, sort_keys=True)
            group = narration_groups.setdefault(key, {"scope": scope, "characters": []})
            group["characters"].append(character)
        for group in narration_groups.values():
            base["answer_template"]["narration"]["blocks"].append(group)
        base["required_effect_slots"] = required_effect_slots
        base["effect_policy"] = {
            "required": "required_effect_slots 中每个槽必须且只能复制一个分支模板。",
            "locked": "locked_effects 由首次 submit 的 effect_commitments 推导并已写入模板，必须原样保留且只出现一次。",
            "optional": "首次提交时尚不能确定、但结算时才成立的其他持久变化才增加额外 effect。",
            "do_not_compare": "不要枚举或比较全部 effect 类型；每种状态只用其唯一对应 effect。",
        }
        base["outcome_policy"] = {
            "locked_checks": "action_outcome 模板已预填 locked_check_results，必须保留。引擎会把每个 action_outcome 在最终交付中追加一次；不要在 lead_in 复述。",
            "deterministic_parts": "角色同一行动中的确定性结果另行写入 action_outcome；冻结检定结果不得覆盖拿取、交付等已成立部分。",
            "narration_boundary": "lead_in 可省略且只能增加不改变未来状态的瞬时感官或动作衔接；永久损坏、取得、位置和世界变化必须同时存在于 outcome 与 effect。",
        }
        base["instruction"] = "把 next_call.arguments 作为唯一合法调用，完整复制 operation/form_id/state_version/form_hash/answers，只替换显式占位符并一次 resolve。保留预填 outcome 与 locked_effects，填写必需效果槽。narration block 只校对 scope/characters；仅确有瞬时感官或动作衔接时增加 lead_in，禁止在 lead_in 复述 outcome 或新增持久事实。不要重建 Schema、枚举方案、重新计算检定或回顾 submit。"
        base["form_hash"] = self._form_digest(base)
        return base

    def _current_form(self, state: ContextState, gate_id: str, gate: dict[str, Any]) -> dict[str, Any] | None:
        """Return the deterministic current form without mutating or rerolling an older gate."""
        form = gate.get("resolution_form")
        if not form:
            return None
        if int(form.get("form_contract_version", 1)) >= 8:
            return form
        return self._form(state, gate_id, gate, form_state_version=state.state_version)

    @staticmethod
    def _form_digest(form: dict[str, Any]) -> str:
        payload = {key: deepcopy(value) for key, value in form.items() if key != "form_hash"}
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]

    def _next_for_gate(self, gate_id: str, gate: dict[str, Any]) -> dict[str, Any]:
        missing = sorted(set(gate["required_characters"]).difference(gate["actions_by_character"]))
        if missing:
            return {"tool": "coc_context_play", "operation": "continue", "arguments": {"operation": "continue", "gate_id": gate_id, "actions": []}, "actions_required_for": missing}
        form = gate["resolution_form"]
        return {"tool": "coc_context_play", "operation": "resolve", "arguments": {"operation": "resolve", "form_id": form["form_id"], "state_version": form["state_version"], "form_hash": form["form_hash"], "answers": deepcopy(form["answer_template"])}, "resolution_form": form}

    def pending_next_call(self, gate_id: str) -> dict[str, Any] | None:
        state = self.require_active(); gate = state.world.pending_action_gates.get(str(gate_id))
        if not gate:
            return None
        current = deepcopy(gate); current_form = self._current_form(state, str(gate_id), current)
        if current_form is not None:
            current["resolution_form"] = current_form
        return self._next_for_gate(str(gate_id), current)

    def resolution_next_call(self, form_id: str) -> dict[str, Any] | None:
        state = self.require_active()
        for gate_id, gate in state.world.pending_action_gates.items():
            if (gate.get("resolution_form") or {}).get("form_id") == form_id:
                current = deepcopy(gate); current["resolution_form"] = self._current_form(state, gate_id, current)
                return self._next_for_gate(gate_id, current)
        return None

    def resolution_repair_call(self, form_id: str, submitted_answers: Any = None) -> dict[str, Any] | None:
        """Return a repair that retains submitted semantic work and restores engine locks."""
        call = self.resolution_next_call(form_id)
        if not call or not isinstance(submitted_answers, dict):
            return call
        form = call.get("resolution_form") or {}
        repaired = self._inject_locked_results(form, submitted_answers)
        if isinstance(repaired, dict) and set(repaired) == {"action_outcomes", "effects", "narration"}:
            call["arguments"]["answers"] = repaired
        return call

    @staticmethod
    def _result(status: str, **values: Any) -> dict[str, Any]:
        return {"status": status, **values}

    @staticmethod
    def _inject_locked_results(form: dict[str, Any], answers: Any) -> Any:
        """Restore frozen effects without modifying model-authored narration."""
        if not isinstance(answers, dict):
            return answers
        normalized = deepcopy(answers)
        effects = normalized.get("effects")
        if isinstance(effects, list):
            for locked in form.get("locked_effects", []):
                if locked not in effects:
                    effects.append(deepcopy(locked))
        return normalized

    @staticmethod
    def _effect_target(effect: dict[str, Any]) -> tuple[Any, ...]:
        """Identify the unique state cell an effect mutates for lock-conflict checks."""
        kind = effect.get("kind")
        fields = {
            "keeper_ruling": ("character",),
            "whereabouts_change": ("character",),
            "world_fact_change": ("fact_id",),
            "character_belief_change": ("character", "belief_id"),
            "relationship_change": ("relationship_id",),
            "story_thread_change": ("thread_id",),
            "item_placement_change": ("item_id",),
            "mechanical_change": ("character",),
            "scene_record_change": ("scene_id",),
            "eligibility_change": ("character",),
            "clock_change": ("countdown_id",),
        }.get(str(kind), ())
        return (kind, *(effect.get(field) for field in fields))

    def _validate_form_answers(self, world: WorldState, gate: dict[str, Any], form: dict[str, Any], answers: Any) -> tuple[dict[str, str], list[dict[str, Any]], dict[str, Any]]:
        answers = self._inject_locked_results(form, answers)
        if not isinstance(answers, dict) or set(answers) != {"action_outcomes", "effects", "narration"}: raise ValueError("answers requires exactly action_outcomes, effects, and narration")
        outcomes = answers.get("action_outcomes")
        if not isinstance(outcomes, dict) or set(outcomes) != set(form["required_outcomes_for"]): raise ValueError("action_outcomes must cover exactly required_outcomes_for")
        if any(not str(value).strip() for value in outcomes.values()): raise ValueError("every action outcome must be non-empty")
        for character, rows in form.get("locked_check_results", {}).items():
            outcome = str(outcomes.get(character, ""))
            for row in rows:
                locked = str(row.get("text", ""))
                if locked and locked not in outcome: raise ValueError(f"action_outcomes.{character} must contain every locked check result verbatim")
        effects = answers.get("effects", [])
        if not isinstance(effects, list): raise ValueError("answers.effects must be an array")
        for locked in form.get("locked_effects", []):
            if effects.count(locked) != 1: raise ValueError("answers.effects must contain every locked_effect exactly once")
            target = self._effect_target(locked)
            if any(effect != locked and self._effect_target(effect) == target for effect in effects if isinstance(effect, dict)):
                raise ValueError("answers.effects cannot modify or duplicate a locked_effect target")
        narration = answers.get("narration")
        if not isinstance(narration, dict) or set(narration) != {"blocks", "closing_mode"}: raise ValueError("answers.narration requires exactly blocks and closing_mode")
        if narration.get("closing_mode") not in {"ask_actions", "none"}: raise ValueError("narration.closing_mode must be ask_actions or none")
        if not isinstance(narration.get("blocks"), list) or not narration["blocks"]: raise ValueError("narration.blocks must be a non-empty array")
        allowed_characters, allowed_scenes = set(form["allowed_characters"]), set(form["allowed_scene_ids"])
        travel_effects: list[str] = []; reposition_effects: list[str] = []
        allowed_refs = {kind: set(values) for kind, values in form.get("allowed_reference_ids", {}).items()}
        for effect in effects:
            if effect.get("operation", "upsert") != "remove":
                if effect.get("kind") == "world_fact_change" and effect.get("fact_id"): allowed_refs.setdefault("fact", set()).add(str(effect["fact_id"]))
                if effect.get("kind") == "story_thread_change" and effect.get("thread_id"): allowed_refs.setdefault("thread", set()).add(str(effect["thread_id"]))
                if effect.get("kind") == "item_placement_change" and effect.get("operation") == "place" and effect.get("item_id"): allowed_refs.setdefault("item", set()).add(str(effect["item_id"]))
                if effect.get("kind") == "scene_record_change": allowed_refs.setdefault("npc", set()).update(str(value) for value in (effect.get("npc_ids") or {}).get("add", []))

        def validate_reference(reference: Any) -> None:
            if not isinstance(reference, dict) or set(reference) != {"type", "id"}: raise ValueError("structural reference must contain exactly type and id")
            kind, ident = str(reference.get("type", "")), str(reference.get("id", ""))
            if kind not in allowed_refs or ident not in allowed_refs[kind]: raise ValueError(f"reference {kind}:{ident} is outside this form and was not created by its effects")

        for effect in effects:
            if not isinstance(effect, dict) or effect.get("kind") not in form["allowed_effect_kinds"]: raise ValueError("effect kind is not allowed by this resolution form")
            character = effect.get("character")
            if character is not None and character not in allowed_characters: raise ValueError("effect targets a character outside this form")
            scene_id = effect.get("scene_id") or effect.get("destination_scene_id")
            if scene_id is not None and scene_id not in allowed_scenes: raise ValueError("effect targets a scene outside this form")
            for key in ("subject_refs", "related_refs"):
                for reference in effect.get(key) or []: validate_reference(reference)
            for key in ("from_ref", "to_ref"):
                if key in effect: validate_reference(effect[key])
            if effect["kind"] == "world_fact_change" and effect.get("operation", "upsert") == "upsert":
                disclosure = effect.get("disclosure")
                if not isinstance(disclosure, dict): raise ValueError("world_fact_change.disclosure must be an object")
                if disclosure.get("scope") == "characters":
                    ids = disclosure.get("character_ids")
                    if not isinstance(ids, list) or not ids or not set(ids).issubset(allowed_characters): raise ValueError("world fact character disclosure is outside this form")
            if effect["kind"] == "whereabouts_change":
                if effect.get("status") == "repositioned": reposition_effects.append(str(character))
                else: travel_effects.append(str(character))
        required_travel = set(form["required_whereabouts_for"])
        if set(travel_effects) != required_travel or len(travel_effects) != len(required_travel): raise ValueError("every travel action requires exactly one arrived/blocked/traveling whereabouts_change")
        if len(reposition_effects) != len(set(reposition_effects)): raise ValueError("a character may have at most one repositioned whereabouts_change")
        if set(reposition_effects).intersection(required_travel): raise ValueError("a travel action cannot also use repositioned")
        return {str(key): str(value) for key, value in outcomes.items()}, deepcopy(effects), deepcopy(narration)

    @staticmethod
    def _validate_narration(world: WorldState, form: dict[str, Any], outcomes: dict[str, str], narration: dict[str, Any]) -> None:
        seen: list[str] = []
        allowed_scenes = set(form["allowed_scene_ids"])
        for block in narration["blocks"]:
            if not isinstance(block, dict) or not {"scope", "characters"} <= set(block) <= {"scope", "characters", "lead_in"}: raise ValueError("each narration block requires scope and characters, with optional lead_in")
            characters = block.get("characters")
            if not isinstance(characters, list) or not characters or len(characters) != len(set(characters)): raise ValueError("narration block characters must be a non-empty unique array")
            lead_in = str(block.get("lead_in", "")).strip()
            if "lead_in" in block and not lead_in: raise ValueError("omit narration block lead_in when it is empty")
            scope = block.get("scope")
            if not isinstance(scope, dict): raise ValueError("narration block scope must be an object")
            kind = scope.get("kind")
            if kind == "scene":
                if set(scope) != {"kind", "scene_id"} or scope.get("scene_id") not in allowed_scenes: raise ValueError("scene narration scope is invalid or outside this form")
            elif kind == "transit":
                if set(scope) != {"kind", "origin_scene_id", "destination_scene_id"}: raise ValueError("transit narration scope requires origin_scene_id and destination_scene_id")
                if scope.get("origin_scene_id") not in allowed_scenes or scope.get("destination_scene_id") not in allowed_scenes: raise ValueError("transit narration scope is outside this form")
            else: raise ValueError("narration scope kind must be scene or transit")
            for character in characters:
                if character not in outcomes: raise ValueError("narration block contains a character outside required outcomes")
                where = world.character_whereabouts[character]
                expected = ({"kind": "scene", "scene_id": where["scene_id"]} if where["status"] == "at_scene" else {"kind": "transit", "origin_scene_id": where["origin_scene_id"], "destination_scene_id": where["destination_scene_id"]})
                if scope != expected: raise ValueError(f"narration scope does not match post-resolution whereabouts for {character}")
                if lead_in and str(outcomes[character]).strip() in lead_in: raise ValueError(f"narration lead_in for {character} must not repeat action_outcomes")
                seen.append(character)
        if sorted(seen) != sorted(outcomes) or len(seen) != len(set(seen)): raise ValueError("every action character must appear in exactly one narration block")

    @staticmethod
    def _delivery_text(world: WorldState, packet: dict[str, Any], narration: dict[str, Any]) -> str:
        parts = list(packet.get("required_display_lines", []))
        blocks = narration["blocks"]
        for block in blocks:
            body = "\n".join(part for part in (
                str(block.get("lead_in", "")).strip(),
                *(str(packet["action_outcomes"][name]).strip() for name in block["characters"]),
            ) if part)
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
                parts.append(f"{subject}接下来{'分别' if len(names) > 1 else ''}怎么行动？")
        return "\n\n".join(part for part in parts if str(part).strip())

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
                if disclosure is None:  # replay of immutable pre-5.1.2 ledger events
                    disclosure = {"scope": "all_characters" if effect.get("visibility") == "shared" else "keeper_only"}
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
                    current["stats"][key] = int(value)
                for field in ("conditions", "notes"):
                    change = effect.get(field) or {}; values = set(current[field]); values.update(_list(change.get("add"), f"{field}.add")); values.difference_update(_list(change.get("remove"), f"{field}.remove")); current[field] = sorted(values)
            elif kind == "scene_record_change":
                scene_id = effect["scene_id"]; self.resolve_scene(world.module_id, scene_id); current = world.scene_records.setdefault(scene_id, {"status": "inactive", "phase": "exploration", "npc_ids": [], "summary": "", "rule_bundle_ids": []})
                if "phase" in effect: current["phase"] = phase(effect["phase"])
                if "summary" in effect: current["summary"] = str(effect["summary"])
                for field in ("npc_ids", "rule_bundle_ids"):
                    change = effect.get(field) or {}; values = set(current[field]); values.update(_list(change.get("add"), f"{field}.add")); values.difference_update(_list(change.get("remove"), f"{field}.remove")); current[field] = sorted(values)
                unknown = set(current["rule_bundle_ids"]).difference(REQUESTABLE_RULES)
                if unknown: raise ValueError("unknown scene rule bundle: " + ", ".join(sorted(unknown)))
            elif kind == "eligibility_change":
                world.action_eligibility[effect["character"]] = {"can_act": bool(effect["can_act"]), "reason": str(effect.get("reason", "")), "restore_at_tick": effect.get("restore_at_tick")}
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

    def _narration_packet(self, gate: dict[str, Any], outcomes: dict[str, str], effects: list[dict[str, Any]], narration: dict[str, Any]) -> dict[str, Any]:
        visible_checks = {ident: row for ident, row in gate["checks_by_id"].items() if not row.get("hidden", False)}
        rulings = [effect for effect in effects if effect["kind"] == "keeper_ruling"]
        required_lines = []
        level_labels = {"critical": "大成功", "extreme": "极限成功", "hard": "困难成功", "success": "普通成功", "fail": "失败", "fumble": "大失败"}
        difficulty_labels = {"normal": "普通", "hard": "困难", "extreme": "极难"}
        for ident, row in visible_checks.items():
            actors = "、".join(row.get("actors", [])); ability = row.get("ability", row.get("purpose", "效果骰")); target = f" {row['target']}" if "target" in row else ""
            difficulty = f"｜难度 {difficulty_labels.get(row['difficulty'], row['difficulty'])}" if row.get("kind") == "ability" else ""
            declared_bonus, declared_penalty = int(row.get("bonus", 0)), int(row.get("penalty", 0))
            net_bonus, net_penalty = max(declared_bonus - declared_penalty, 0), max(declared_penalty - declared_bonus, 0)
            modifier = ""
            candidates = row.get("detail", {}).get("candidates", [])
            candidate_text = f"（候选 {'/'.join(str(value) for value in candidates)}，取 {row['total']}）" if len(candidates) > 1 else ""
            if net_bonus:
                modifier = f"｜奖励骰 {net_bonus}{candidate_text}"
            elif net_penalty:
                modifier = f"｜惩罚骰 {net_penalty}{candidate_text}"
            elif declared_bonus and declared_penalty:
                modifier = "｜奖励骰与惩罚骰抵消"
            level = str(row.get("level", "结果"))
            intrinsic = level_labels.get(level, level)
            if row.get("kind") == "ability":
                declared = difficulty_labels.get(row.get("difficulty"), row.get("difficulty", "普通"))
                verdict = f"通过{declared}检定（骰点等级：{intrinsic}）" if row.get("passed") else f"未通过{declared}检定（骰点等级：{intrinsic}）"
            else:
                verdict = intrinsic
            required_lines.append(f"【检定】{actors}｜{ability}{target}{difficulty}{modifier}｜{row['expression']}={row['total']}｜{verdict}" )
        for row in rulings: required_lines.append(f"【裁定】{row['character']}｜{row['basis']}｜{row['result']}")
        return {
            "actions": deepcopy(gate["actions_by_character"]), "checks": visible_checks, "action_outcomes": outcomes,
            "applicable_stake_by_check": self._applicable_stake_by_check(gate),
            "keeper_rulings": rulings, "committed_effects": deepcopy(effects), "required_display_lines": required_lines,
            "narration": deepcopy(narration),
            "instruction": "这是已经原子提交的唯一叙事交付数据；不得重新创作或再次调用 CoC 工具。",
        }

    def play(self, operation: str, gate_id: str | None = None, form_id: str | None = None, state_version: int | None = None, form_hash: str | None = None, actions: Any = None, checks: Any = None, events: Any = None, rules_needed: Any = None, effect_commitments: Any = None, answers: Any = None, dialogue_turn: int = 0) -> dict[str, Any]:
        with self._lock:
            state = self.require_active(); world = state.world; world.recover_eligibility()
            requested_rules = _list(rules_needed, "rules_needed"); unknown = set(requested_rules).difference(REQUESTABLE_RULES)
            if unknown: raise ValueError("unknown rule bundle: " + ", ".join(sorted(unknown)))
            if operation == "resolve":
                matched = next(((ident, gate) for ident, gate in world.pending_action_gates.items() if (gate.get("resolution_form") or {}).get("form_id") == form_id), None)
                if not matched: raise ValueError("form_id does not exist")
                gate_id, stored_gate = matched; gate = deepcopy(stored_gate); form = self._current_form(state, gate_id, gate)
                if form is None: raise ValueError("resolution form is not ready")
                gate["resolution_form"] = form
                if int(state_version or -1) != state.state_version or int(state_version or -1) != int(form["state_version"]): raise ValueError("resolution form is stale; use the returned repair template")
                if str(form_hash or "") != str(form["form_hash"]): raise ValueError("resolution form hash does not match; copy form_hash from next_call.arguments")
                outcomes, effects, narration = self._validate_form_answers(world, gate, form, answers)
                next_state = deepcopy(state); next_world = next_state.world
                sequence = next_state.event_cursor + 1; event_id = f"event-{sequence:06d}"
                for effect in effects:
                    if effect["kind"] in {"world_fact_change", "character_belief_change", "relationship_change", "story_thread_change"}:
                        effect["source_event_id"] = event_id
                self._apply_effects(next_world, gate, effects)
                if gate["clock_scope"] == "global": self._advance_clock(next_world)
                self._validate_narration(next_world, form, outcomes, narration)
                next_world.pending_action_gates.pop(gate_id, None); next_world.dialogue_cursor["committed_turn"] = max(next_world.dialogue_cursor["committed_turn"], dialogue_turn)
                packet = self._narration_packet(gate, outcomes, effects, narration)
                delivery_text = self._delivery_text(next_world, packet, narration)
                packet["delivery_text"] = delivery_text
                event = {"schema_version": 1, "sequence": sequence, "event_id": event_id, "kind": "resolved_action_gate", "gate_id": gate_id, "gate": deepcopy(gate), "action_outcomes": outcomes, "effects": deepcopy(effects), "narration": deepcopy(narration), "delivery_text": delivery_text, "created_at": datetime.now().astimezone().isoformat(timespec="seconds"), "state_version_after": state.state_version + 1}
                self._append_event(event); next_state.event_cursor = sequence; self._commit_state(next_state)
                return self._result("resolved", gate_id=gate_id, event_id=event_id, next_call={"tool": None, "operation": "narrate"}, narration_packet=packet, delivery_text=delivery_text)

            if dialogue_turn > 0 and dialogue_turn <= int(world.dialogue_cursor.get("committed_turn", 0)):
                raise PlayerTurnAlreadyStructuredError("当前玩家消息已经结构化提交；等待新的玩家输入")

            action_map = self._actions(world, actions)
            if operation == "submit":
                if any(gate.get("clock_scope") == "global" for gate in world.pending_action_gates.values()): raise ValueError("a global action gate is pending; use continue with its gate_id")
                gate_id, gate = self._new_gate(state, action_map, checks, events, requested_rules, effect_commitments)
                if gate["clock_scope"] == "global" and world.pending_action_gates:
                    for old in world.pending_action_gates.values():
                        if set(gate["actions_by_character"]).intersection(old.get("actions_by_character", {})): raise ValueError("a character already has a preserved declaration in a local action gate")
                        if set(gate["checks_by_id"]).intersection(old.get("checks_by_id", {})): raise ValueError("a frozen check ID already exists in a local action gate")
                        gate["required_characters"] = unique(gate["required_characters"] + old.get("required_characters", []))
                        gate["actions_by_character"].update(deepcopy(old.get("actions_by_character", {})))
                        gate["checks_by_id"].update(deepcopy(old.get("checks_by_id", {})))
                        gate["events"].extend(deepcopy(old.get("events", [])))
                        gate["effect_commitments"].extend(deepcopy(old.get("effect_commitments", [])))
                        gate["scene_ids"] = unique(gate.get("scene_ids", []) + old.get("scene_ids", []))
                        gate["rule_bundle_ids"] = unique(gate.get("rule_bundle_ids", []) + old.get("rule_bundle_ids", []))
                    world.pending_action_gates = {}
                elif gate["clock_scope"] == "local":
                    participants = set(gate["required_characters"]) | set(gate["actions_by_character"])
                    scenes = set(gate.get("scene_ids", []))
                    for old in world.pending_action_gates.values():
                        old_participants = set(old.get("required_characters", [])) | set(old.get("actions_by_character", {}))
                        if participants.intersection(old_participants) or scenes.intersection(old.get("scene_ids", [])):
                            raise ValueError("local action gates overlap in character or scene; resolve the existing gate first")
            elif operation == "continue":
                gate = world.pending_action_gates.get(str(gate_id))
                if not gate: raise ValueError("gate_id does not exist")
                gate = deepcopy(gate); missing = set(gate["required_characters"]).difference(gate["actions_by_character"])
                if not set(action_map) <= missing: raise ValueError("continue only accepts actions from waiting_for characters")
                check_actors = {name for row in checks or [] for name in row.get("actors", [])}
                if not check_actors <= set(action_map): raise ValueError("continue checks must belong to newly supplied actions")
                declared_new_checks: dict[str, Any] = {}
                for row in checks or []:
                    ident = _name(row.get("id"), "check ID")
                    if ident in gate["checks_by_id"] or ident in declared_new_checks: raise ValueError("check ID already exists; reuse the saved result instead of rerolling")
                    declared_new_checks[ident] = row
                new_commitments = self._effect_commitments(action_map, declared_new_checks, effect_commitments)
                new_checks = self._checks(checks, gate["checks_by_id"])
                gate["actions_by_character"].update(action_map); gate["checks_by_id"] = new_checks; gate["rule_bundle_ids"] = unique(gate.get("rule_bundle_ids", []) + requested_rules)
                gate["effect_commitments"] = gate.get("effect_commitments", []) + new_commitments
                gate["scene_ids"] = unique(gate.get("scene_ids", []) + [world.character_scene(name) for name in action_map])
            else: raise ValueError("operation must be submit, continue, or resolve")

            missing = sorted(set(gate["required_characters"]).difference(gate["actions_by_character"]))
            world.dialogue_cursor["committed_turn"] = max(int(world.dialogue_cursor.get("committed_turn", 0)), dialogue_turn)
            if missing:
                gate["status"] = "collecting_actions"; gate["resolution_form"] = None; world.pending_action_gates[gate_id] = gate; self._commit_state(state)
                return self._result("waiting_for", gate_id=gate_id, waiting_for=missing, next_call=self._next_for_gate(gate_id, gate))
            gate["status"] = "ready_to_resolve"; gate["resolution_form"] = self._form(state, gate_id, gate); world.pending_action_gates[gate_id] = gate; self._commit_state(state)
            # _form predicts the version produced by this commit.
            form = gate["resolution_form"]
            destinations = unique([action["travel"]["to"] for action in gate["actions_by_character"].values() if action["kind"] == "travel"])
            rules = sorted(set(gate.get("rule_bundle_ids", [])).difference(select_rule_bundles(state)))
            return self._result("ready_to_resolve", gate_id=gate_id, checks=gate["checks_by_id"], destinations=destinations, rules_loaded=rules, next_call=self._next_for_gate(gate_id, gate))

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
                    _write(temporary / "manifest.json", {"schema_version": 5, "id": save_name, "label": label or f"{state.world.module_id} {now:%Y-%m-%d %H:%M}", "saved_at": now.isoformat(timespec="seconds")})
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
                if raw.get("schema_version") == 4:
                    resumed, events = self._migrate_v4(raw, source_path=path)
                    self._replace_events(events, root / "events.jsonl", root / "event_index.json")
                    _write(path, resumed.to_dict())
                else: resumed = ContextState.from_dict(raw)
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
                discarded = state.lifecycle_state; idle = ContextState(state_version=state.state_version + 1, lifecycle_state="idle"); self.save(idle); self.events_path.unlink(missing_ok=True); self.event_index_path.unlink(missing_ok=True); self.legacy_preparation_path.unlink(missing_ok=True)
                return {"lifecycle_state": "idle", "next_step": "idle", "discarded_lifecycle": discarded}
            raise ValueError("operation must be save, resume, or discard")
