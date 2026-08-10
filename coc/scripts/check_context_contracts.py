#!/usr/bin/env python3
"""Export/check v5 tool schemas, field dictionary, and example calls."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from jsonschema import Draft202012Validator


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_ROOT = REPOSITORY_ROOT / "plugins" / "context_engine"
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from coc_frame.contracts import get_tool_schemas  # noqa: E402
from coc_frame.model import ContextState  # noqa: E402
from coc_frame.state_contract import FIELD_DICTIONARY  # noqa: E402


SNAPSHOT = REPOSITORY_ROOT / "examples" / "context-tools.schema.json"
CALLS = REPOSITORY_ROOT / "examples" / "context-tool-calls.json"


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
    return errors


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
    example_state = json.loads((REPOSITORY_ROOT / "examples/雾港来信/context_state.json").read_text(encoding="utf-8"))
    if example_state.get("schema_version") != 5:
        errors.append("examples/雾港来信/context_state.json: expected schema_version 5")
    else:
        try: ContextState.from_dict(example_state)
        except ValueError as exc: errors.append(f"examples/雾港来信/context_state.json: {exc}")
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
    errors = validate_examples() + validate_repository_hygiene()
    if errors:
        print("\n".join(errors))
        return 1
    print("context contracts and examples are current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
