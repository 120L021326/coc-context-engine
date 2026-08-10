#!/usr/bin/env python3
"""Export/check v5 tool schemas, field dictionary, and example calls."""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

from jsonschema import Draft202012Validator


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_ROOT = REPOSITORY_ROOT / "plugins" / "context_engine"
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from coc_frame.contracts import get_tool_schemas  # noqa: E402
from coc_frame.engine import CocFrameEngine  # noqa: E402
from coc_frame.model import ContextState  # noqa: E402
from coc_frame.state_contract import FIELD_DICTIONARY  # noqa: E402


SNAPSHOT = REPOSITORY_ROOT / "examples" / "context-tools.schema.json"
CALLS = REPOSITORY_ROOT / "examples" / "context-tool-calls.json"
PLUGIN_MANIFEST = REPOSITORY_ROOT / "plugins" / "context_engine" / "coc_frame" / "plugin.yaml"


def release_version() -> str:
    match = re.search(r'^version:\s*["\']?([^"\'\s]+)', PLUGIN_MANIFEST.read_text(encoding="utf-8"), re.MULTILINE)
    if not match:
        raise ValueError("plugins/context_engine/coc_frame/plugin.yaml has no version")
    return match.group(1)


def rendered_snapshot() -> str:
    return json.dumps({"schema_version": 1, "tools": get_tool_schemas()}, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def validate_examples() -> list[str]:
    errors: list[str] = []
    schemas = {tool["name"]: tool["parameters"] for tool in get_tool_schemas()}
    value = json.loads(CALLS.read_text(encoding="utf-8"))
    for row in value.get("calls", []):
        ident, name = str(row.get("id", "?")), row.get("tool")
        if name not in schemas:
            errors.append(f"{ident}: unknown tool {name}")
            continue
        failures = list(Draft202012Validator(schemas[name]).iter_errors(row.get("arguments")))
        if failures:
            errors.append(f"{ident}: {failures[0].message}")
    expected_operations = {
        "coc_context_setup": {"select", "begin_character", "update_character", "finalize_character", "start"},
        "coc_context_play": {"submit", "continue", "resolve"},
        "coc_context_session": {"save", "resume", "discard"},
    }
    for tool, operations in expected_operations.items():
        present = {row.get("arguments", {}).get("operation") for row in value.get("calls", []) if row.get("tool") == tool}
        if not operations <= present:
            errors.append(f"examples lack {tool} operations: {', '.join(sorted(operations - present))}")
    return errors


def validate_example_state_references(state: dict) -> list[str]:
    errors: list[str] = []
    world = state.get("world") or {}
    known = {
        "character": set(world.get("characters") or []),
        "scene": set((world.get("scene_records") or {}).keys()),
        "item": set((world.get("item_placements") or {}).keys()),
        "fact": set((world.get("world_facts") or {}).keys()),
        "thread": set((world.get("open_story_threads") or {}).keys()),
        "npc": {npc for row in (world.get("scene_records") or {}).values() for npc in row.get("npc_ids", [])},
    }

    def check(reference: object, owner: str) -> None:
        if not isinstance(reference, dict) or set(reference) != {"type", "id"}:
            errors.append(f"{owner}: malformed structural reference")
            return
        kind, ident = str(reference.get("type", "")), str(reference.get("id", ""))
        if kind not in known or ident not in known[kind]:
            errors.append(f"{owner}: dangling reference {kind}:{ident}")

    for fact_id, row in (world.get("world_facts") or {}).items():
        for reference in row.get("subject_refs") or []:
            check(reference, f"world_facts.{fact_id}")
    for thread_id, row in (world.get("open_story_threads") or {}).items():
        for reference in row.get("related_refs") or []:
            check(reference, f"open_story_threads.{thread_id}")
    for relationship_id, row in (world.get("entity_relationships") or {}).items():
        for key in ("from_ref", "to_ref"):
            if key in row:
                check(row[key], f"entity_relationships.{relationship_id}.{key}")
    return errors


def validate_runtime_smoke() -> list[str]:
    """Exercise a real setup → play → resolve → save → catalog flow in a temp repo."""
    try:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "repo"
            coc = repo / "coc"
            guide = coc / "build" / "guides" / "smoke"
            guide.mkdir(parents=True)
            (guide / "manifest.json").write_text(json.dumps({"schema_version": 1, "id": "smoke", "title": "Smoke", "player_summary": "safe", "entry_scene": "entry.md"}), encoding="utf-8")
            (guide / "entry.md").write_text("# Entry\n\n## 场景描述（玩家可读）\n一间空房。\n", encoding="utf-8")
            character = coc / "saves" / "characters" / "调查员甲"
            character.mkdir(parents=True)
            (character / "core.md").write_text("# 调查员甲\n", encoding="utf-8")
            (character / "state.json").write_text(json.dumps({"schema_version": 5, "stats": {"hp": 10, "san": 50, "mp": 10, "luck": 50}, "conditions": [], "notes": []}), encoding="utf-8")
            engine = CocFrameEngine(coc)

            def call(name: str, arguments: dict) -> dict:
                return json.loads(engine.handle_tool_call(name, arguments))

            initial_catalog = call("coc_context_catalog", {"kinds": ["modules", "characters", "saves"]})
            if not initial_catalog.get("ok"):
                raise ValueError(initial_catalog)
            started = call("coc_context_setup", {"operation": "start", "module": "smoke", "characters": ["调查员甲"]})
            if not started.get("ok"):
                raise ValueError(started)
            submitted = call("coc_context_play", {"operation": "submit", "actions": [{"character": "调查员甲", "kind": "act", "intent": "观察房间"}]})
            ready = submitted.get("result") or {}
            arguments = json.loads(json.dumps((ready.get("next_call") or {}).get("arguments") or {}, ensure_ascii=False))
            arguments["answers"]["action_outcomes"]["调查员甲"] = "调查员甲看清房间内的明显陈设。"
            resolved = call("coc_context_play", arguments)
            if not resolved.get("ok") or resolved.get("result", {}).get("delivery_text", "").count("调查员甲看清房间内的明显陈设。") != 1:
                raise ValueError(resolved)
            saved = call("coc_context_session", {"operation": "save", "label": "smoke", "close": True})
            catalog = call("coc_context_catalog", {"kinds": ["modules", "characters", "saves"]})
            if not saved.get("ok") or not catalog.get("ok"):
                raise ValueError({"saved": saved, "catalog": catalog})
    except Exception as exc:
        return [f"runtime example smoke failed: {exc}"]
    return []


def validate_repository_hygiene() -> list[str]:
    errors: list[str] = []
    obsolete_tools = (
        "coc_context_list_modules", "coc_context_prepare_session", "coc_context_start_session",
        "coc_context_action_cycle", "coc_context_resolve_cycle", "coc_context_commit", "coc_context_status",
    )
    roots = [REPOSITORY_ROOT / name for name in ("plugins", "skills", "examples", "coc/scripts")]
    for root in roots:
        for path in root.rglob("*") if root.exists() else []:
            if not path.is_file() or path.suffix.lower() not in {".py", ".md", ".json", ".yaml", ".yml"}:
                continue
            if path.resolve() == Path(__file__).resolve():
                continue
            text = path.read_text(encoding="utf-8-sig")
            for token in obsolete_tools:
                if token in text:
                    errors.append(f"{path.relative_to(REPOSITORY_ROOT)}: obsolete tool {token}")
            if "Context Engine v3" in text or "coc_frame 3." in text or '"schema_version": 3' in text:
                errors.append(f"{path.relative_to(REPOSITORY_ROOT)}: stale v3 operational content")
    for root in (REPOSITORY_ROOT / "examples", REPOSITORY_ROOT / "coc"):
        for path in root.rglob("live*.md") if root.exists() else []:
            errors.append(f"{path.relative_to(REPOSITORY_ROOT)}: retired live state file")
    example_root = REPOSITORY_ROOT / "examples/雾港来信"
    example_state = json.loads((example_root / "context_state.json").read_text(encoding="utf-8"))
    if example_state.get("schema_version") != 5:
        errors.append("examples/雾港来信/context_state.json: expected schema_version 5")
    else:
        try: ContextState.from_dict(example_state)
        except ValueError as exc: errors.append(f"examples/雾港来信/context_state.json: {exc}")
        errors.extend(validate_example_state_references(example_state))
        for scene_id in (example_state.get("world") or {}).get("scene_records", {}):
            if not (example_root / scene_id).is_file():
                errors.append(f"examples/雾港来信/context_state.json: missing scene guide {scene_id}")
        for character in (example_state.get("world") or {}).get("characters", []):
            character_root = example_root / "characters" / character
            if not (character_root / "core.md").is_file() or not (character_root / "state.json").is_file():
                errors.append(f"examples/雾港来信: missing example character files for {character}")
    manifest = json.loads((example_root / "manifest.json").read_text(encoding="utf-8"))
    entry_scene = str(manifest.get("entry_scene", ""))
    if not entry_scene or not (example_root / entry_scene).is_file():
        errors.append("examples/雾港来信/manifest.json: entry_scene does not exist")
    dictionary_paths = [row.get("field") for row in FIELD_DICTIONARY]
    if any(not value for value in dictionary_paths) or len(dictionary_paths) != len(set(dictionary_paths)):
        errors.append("state field dictionary contains an empty or duplicate path")
    for required in ("schema_version", "state_version", "lifecycle_state", "setup", "world", "event_cursor"):
        if required not in dictionary_paths:
            errors.append(f"state field dictionary lacks {required}")
    for row in FIELD_DICTIONARY:
        for required in ("field", "meaning", "data_type", "allowed_values", "written_by", "model_writable", "null_and_missing", "boundary", "invariant", "example", "common_error"):
            if required not in row:
                errors.append(f"state field dictionary row {row.get('field', '?')} lacks {required}")
    operational_paths = [REPOSITORY_ROOT / "README.md", REPOSITORY_ROOT / "docs", REPOSITORY_ROOT / "skills", REPOSITORY_ROOT / "plugins/context_engine/coc_frame/README.md", REPOSITORY_ROOT / "examples/context-tool-calls.json"]
    retired_terms = ("target_beat_id", "travel_results", "position_updates", "item_changes", "pending_beats", "recent_beats")
    for root in operational_paths:
        paths = [root] if root.is_file() else list(root.rglob("*")) if root.exists() else []
        for path in paths:
            if not path.is_file() or path.suffix.lower() not in {".md", ".json"}: continue
            text = path.read_text(encoding="utf-8-sig")
            for term in retired_terms:
                if term in text: errors.append(f"{path.relative_to(REPOSITORY_ROOT)}: retired v4 field {term}")
    for path in (REPOSITORY_ROOT / "examples").rglob("*.md"):
        if "你们" in path.read_text(encoding="utf-8-sig"):
            errors.append(f"{path.relative_to(REPOSITORY_ROOT)}: player-facing second-person PC pronoun")
    version = release_version()
    version_files = [
        REPOSITORY_ROOT / "README.md",
        REPOSITORY_ROOT / "docs/上下文工程说明.md",
        REPOSITORY_ROOT / "plugins/context_engine/coc_frame/README.md",
        REPOSITORY_ROOT / "skills/coc-trpg/SKILL.md",
    ]
    version_pattern = re.compile(r"(?:coc_frame|Context Runtime|上下文工程)\s+v?(5\.\d+\.\d+)", re.IGNORECASE)
    for path in version_files:
        found = set(version_pattern.findall(path.read_text(encoding="utf-8-sig")))
        stale = found.difference({version})
        if stale:
            errors.append(f"{path.relative_to(REPOSITORY_ROOT)}: release version drift {', '.join(sorted(stale))}; expected {version}")
        if path != REPOSITORY_ROOT / "README.md" and version not in found:
            errors.append(f"{path.relative_to(REPOSITORY_ROOT)}: does not declare release version {version}")
    for directory in (REPOSITORY_ROOT / "skills").iterdir():
        skill = directory / "SKILL.md"
        if not directory.is_dir() or not skill.is_file():
            continue
        text = skill.read_text(encoding="utf-8-sig")
        parts = text.split("---", 2)
        if len(parts) != 3 or parts[0].strip():
            errors.append(f"{skill.relative_to(REPOSITORY_ROOT)}: invalid YAML frontmatter boundary")
            continue
        keys = []
        values: dict[str, str] = {}
        for line in parts[1].splitlines():
            if not line.strip():
                continue
            if ":" not in line:
                errors.append(f"{skill.relative_to(REPOSITORY_ROOT)}: malformed frontmatter line {line!r}")
                continue
            key, value = line.split(":", 1)
            keys.append(key.strip()); values[key.strip()] = value.strip()
        if keys != ["name", "description"]:
            errors.append(f"{skill.relative_to(REPOSITORY_ROOT)}: frontmatter must contain exactly name then description")
        if values.get("name") != directory.name or not re.fullmatch(r"[a-z0-9-]{1,64}", values.get("name", "")):
            errors.append(f"{skill.relative_to(REPOSITORY_ROOT)}: skill name must match its kebab-case directory")
        if values.get("name", "").startswith("-") or values.get("name", "").endswith("-") or "--" in values.get("name", ""):
            errors.append(f"{skill.relative_to(REPOSITORY_ROOT)}: skill name has an invalid hyphen boundary")
        description = values.get("description", "")
        if not description:
            errors.append(f"{skill.relative_to(REPOSITORY_ROOT)}: description is required")
        elif len(description) > 1024 or "<" in description or ">" in description:
            errors.append(f"{skill.relative_to(REPOSITORY_ROOT)}: description fails quick-validation limits")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="rewrite the deterministic schema snapshot")
    args = parser.parse_args()
    expected = rendered_snapshot()
    if args.write:
        SNAPSHOT.write_text(expected, encoding="utf-8", newline="\n")
    elif not SNAPSHOT.is_file() or SNAPSHOT.read_text(encoding="utf-8") != expected:
        print("context tool schema snapshot is stale; run with --write")
        return 1
    errors = validate_examples() + validate_repository_hygiene() + validate_runtime_smoke()
    if errors:
        print("\n".join(errors))
        return 1
    print("context contracts and examples are current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
