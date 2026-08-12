#!/usr/bin/env python3
"""Export and verify the schema-v6 compiler contract and tracked examples."""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from copy import deepcopy
from pathlib import Path

from jsonschema import Draft202012Validator


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_ROOT = REPOSITORY_ROOT / "plugins" / "context_engine"
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from coc_frame.character_store import CharacterStore, profile_from_character  # noqa: E402
from coc_frame.character_creation import default_character_creation_policy  # noqa: E402
from coc_frame.character_creation import character_concept_schema  # noqa: E402
from coc_frame.contracts import get_tool_schemas  # noqa: E402
from coc_frame.engine import CocFrameEngine  # noqa: E402
from coc_frame.model import ContextState  # noqa: E402
from coc_frame.state_contract import FIELD_DICTIONARY  # noqa: E402


SNAPSHOT = REPOSITORY_ROOT / "examples/context-tools.schema.json"
CALLS = REPOSITORY_ROOT / "examples/context-tool-calls.json"
PLUGIN_MANIFEST = REPOSITORY_ROOT / "plugins/context_engine/coc_frame/plugin.yaml"
EXPECTED_TOOLS = [
    "coc_context_catalog", "coc_context_setup", "coc_context_turn",
    "coc_context_resolve", "coc_context_rules", "coc_context_session",
]


def release_version() -> str:
    match = re.search(r'^version:\s*["\']?([^"\'\s]+)', PLUGIN_MANIFEST.read_text(encoding="utf-8"), re.MULTILINE)
    if not match:
        raise ValueError("plugin.yaml has no version")
    return match.group(1)


def rendered_snapshot() -> str:
    return json.dumps(
        {"schema_version": 2, "protocol": {"state": 6, "intent_ir": 1, "resolution_form": 11}, "tools": get_tool_schemas()},
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ) + "\n"


def validate_examples() -> list[str]:
    errors: list[str] = []
    schemas = {row["name"]: row["parameters"] for row in get_tool_schemas()}
    payload = json.loads(CALLS.read_text(encoding="utf-8"))
    for row in payload.get("calls", []):
        ident, name = str(row.get("id", "?")), str(row.get("tool", ""))
        if name not in schemas:
            errors.append(f"{ident}: unknown tool {name}")
            continue
        failure = next(iter(Draft202012Validator(schemas[name]).iter_errors(row.get("arguments"))), None)
        if failure:
            errors.append(f"{ident}: {failure.message}")
    expected_operations = {
        "coc_context_setup": {"select", "begin_character", "update_character", "finalize_character", "start"},
        "coc_context_turn": {"compile", "continue", "advance", "decide", "revise", "develop"},
        "coc_context_session": {"save", "resume", "discard"},
    }
    for tool, operations in expected_operations.items():
        present = {row.get("arguments", {}).get("operation") for row in payload.get("calls", []) if row.get("tool") == tool}
        missing = operations - present
        if missing:
            errors.append(f"examples lack {tool}: {', '.join(sorted(missing))}")
    return errors


def validate_runtime_smoke() -> list[str]:
    try:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "repo"
            coc = repo / "coc"
            guide = coc / "build/guides/smoke"
            guide.mkdir(parents=True)
            (guide / "manifest.json").write_text(json.dumps({
                "schema_version": 1, "id": "smoke", "title": "Smoke", "player_summary": "safe", "entry_scene": "entry.md",
                "character_creation_policy": default_character_creation_policy("Smoke 现实人类调查员设定"),
                "opening_hooks": [{"id": "default", "label": "Smoke", "premise": "调查员来到测试地点。", "fit": "自动测试", "default": True}],
            }, ensure_ascii=False), encoding="utf-8")
            (guide / "entry.md").write_text("# Entry\n\n## 场景描述（玩家可读）\n一间空房。\n", encoding="utf-8")
            CharacterStore(coc / "saves").create(profile_from_character({
                "name": "调查员甲", "occupation": "调查员",
                "attributes": {"STR": 50, "CON": 50, "SIZ": 50, "DEX": 50, "APP": 50, "INT": 60, "POW": 50, "EDU": 50},
                "luck": 50, "skills": {"侦查": 60},
                "background": {"理念": "求真", "重要之人": "家人"}, "equipment": [], "weapons": [],
            }))
            engine = CocFrameEngine(coc)
            engine.on_session_start("smoke")

            def call(name: str, arguments: dict) -> dict:
                return json.loads(engine.handle_tool_call(name, arguments))

            started = call("coc_context_setup", {"operation": "start", "module": "smoke", "characters": ["调查员甲"]})
            if not started.get("ok"):
                raise ValueError(started)
            compiled = call("coc_context_turn", {"operation": "compile", "programs": [{
                "character": "调查员甲", "entry_step_id": "look", "steps": [{
                    "step_id": "look", "kind": "act", "intent": "观察房间", "source_fragment": "观察房间",
                    "mechanics": {"kind": "deterministic"}, "transitions": {"completed": {"kind": "end"}},
                }],
            }]})
            if not compiled.get("ok"):
                raise ValueError(compiled)
            arguments = deepcopy(compiled["result"]["next_call"]["arguments"])
            arguments["answers"]["step_outcomes"]["look"] = "调查员甲看清空房的明显布局。"
            resolved = call("coc_context_resolve", arguments)
            if not resolved.get("ok") or resolved["result"]["delivery_text"].count("调查员甲看清空房的明显布局。") != 1:
                raise ValueError(resolved)
            saved = call("coc_context_session", {"operation": "save", "label": "smoke", "close": True})
            if not saved.get("ok"):
                raise ValueError(saved)
    except Exception as exc:
        return [f"runtime smoke failed: {exc}"]
    return []


def validate_example_state() -> list[str]:
    errors: list[str] = []
    path = REPOSITORY_ROOT / "examples/雾港来信/context_state.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("schema_version") != 6:
        return ["example state must use schema_version 6"]
    try:
        ContextState.from_dict(raw)
    except ValueError as exc:
        errors.append(f"example state: {exc}")
    return errors


def validate_hygiene() -> list[str]:
    errors: list[str] = []
    tools = [row["name"] for row in get_tool_schemas()]
    if tools != EXPECTED_TOOLS:
        errors.append(f"public tool allowlist mismatch: {tools}")
    paths = [row.get("field") for row in FIELD_DICTIONARY]
    if any(not path for path in paths) or len(paths) != len(set(paths)):
        errors.append("field dictionary contains empty or duplicate paths")
    required_row_keys = {"field", "meaning", "written_by", "model_writable", "missing", "boundary", "invariant", "example", "common_error"}
    for row in FIELD_DICTIONARY:
        missing = required_row_keys - set(row)
        if missing:
            errors.append(f"field dictionary {row.get('field')}: missing {sorted(missing)}")

    version = release_version()
    versioned_docs = ("README.md", "docs/上下文工程说明.md", "plugins/context_engine/coc_frame/README.md", "skills/coc-trpg/SKILL.md")
    for relative in versioned_docs:
        path = REPOSITORY_ROOT / relative
        if path.is_file():
            content = path.read_text(encoding="utf-8-sig")
            if version not in content:
                errors.append(f"{relative}: does not declare {version}")
            stale = {match for match in re.findall(r"coc_frame\s+(\d+\.\d+\.\d+)", content) if match != version}
            if stale:
                errors.append(f"{relative}: contains stale coc_frame versions {sorted(stale)}")

    setup_schema = next(row["parameters"] for row in get_tool_schemas() if row["name"] == "coc_context_setup")
    expected_concept = character_concept_schema()
    concept_ref = {"$ref": "#/$defs/character_concept_assessment"}
    if (setup_schema.get("$defs") or {}).get("character_concept_assessment") != expected_concept:
        errors.append("coc_context_setup: character concept definition is missing or drifted")
    setup_branches = {
        branch["properties"]["operation"]["enum"][0]: branch
        for branch in setup_schema.get("oneOf", [])
    }
    for operation in ("update_character", "finalize_character"):
        branch = setup_branches.get(operation, {})
        if (branch.get("properties") or {}).get("concept_assessment") != concept_ref or "concept_assessment" not in branch.get("required", []):
            errors.append(f"{operation}: concept_assessment schema is missing or drifted")
    begin = setup_branches.get("begin_character", {})
    if (begin.get("properties") or {}).get("concept_assessment") != concept_ref:
        errors.append("begin_character: concept_assessment schema is missing or drifted")

    for relative in ("skills/coc-trpg/SKILL.md", "skills/coc7e-keeper/SKILL.md", "skills/coc7e-keeper/references/02-角色创建.md", "skills/coc-module-import/SKILL.md"):
        content = (REPOSITORY_ROOT / relative).read_text(encoding="utf-8-sig")
        for marker in ("concept_assessment", "character_creation_policy"):
            if marker not in content:
                errors.append(f"{relative}: missing current character-creation marker {marker}")

    guide_root = REPOSITORY_ROOT / "coc" / "build" / "guides"
    for manifest_path in guide_root.glob("*/manifest.json") if guide_root.is_dir() else []:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if "character_creation_policy" not in manifest:
            errors.append(f"{manifest_path.relative_to(REPOSITORY_ROOT)}: missing character_creation_policy")

    audited_files = [REPOSITORY_ROOT / "README.md", REPOSITORY_ROOT / "SOUL.md"]
    for relative_root in ("docs", "plugins", "skills", "coc/scripts", "examples"):
        root = REPOSITORY_ROOT / relative_root
        audited_files.extend(
            path for path in root.rglob("*")
            if path.is_file() and path.suffix.casefold() in {".md", ".py", ".json", ".yaml", ".yml"}
        )
    allowed_tools = set(EXPECTED_TOOLS)
    for path in audited_files:
        content = path.read_text(encoding="utf-8-sig")
        unknown_tools = set(re.findall(r"\bcoc_context_[a-z_]+\b", content)) - allowed_tools
        if unknown_tools:
            errors.append(f"{path.relative_to(REPOSITORY_ROOT)}: stale/unknown context tools {sorted(unknown_tools)}")
        stale_versions = {
            match
            for match in re.findall(r"(?:coc_frame\s+|coc__frame-)(\d+\.\d+\.\d+)", content)
            if match != version
        }
        if stale_versions:
            errors.append(f"{path.relative_to(REPOSITORY_ROOT)}: stale coc_frame versions {sorted(stale_versions)}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    expected = rendered_snapshot()
    if args.write:
        SNAPSHOT.write_text(expected, encoding="utf-8", newline="\n")
    elif not SNAPSHOT.is_file() or SNAPSHOT.read_text(encoding="utf-8") != expected:
        print("context schema snapshot is stale", file=sys.stderr)
        return 1
    errors = [*validate_examples(), *validate_example_state(), *validate_runtime_smoke(), *validate_hygiene()]
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print(f"Context compiler contracts OK (coc_frame {release_version()})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
