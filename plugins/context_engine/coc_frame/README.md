# coc_frame Context Engine

`coc_frame` replaces append-only request history with three deterministic messages on every Hermes provider call:

1. canonical frame: Keeper protocol, module overview, core checks, module cast, stable character cores;
2. route frame: current scene, audit notes, active full rule bundles, active NPC files;
3. volatile frame: authoritative JSON state, `live.md`, dynamic character state, committed dialogue summary, uncommitted/recent dialogue, tool trace, current player input.

The full Hermes session transcript remains in its database. Only the request-local message list is replaced. In other words, this controls what the model sees, without destroying the audit history stored by Hermes.

## Session lifecycle and module manifests

An idle runtime fails closed and keeps the current player input/current tool trace. The agent can independently inspect:

1. `coc_context_list_modules` for non-spoiler modules;
2. `coc_context_list_characters` for character identifiers only;
3. `coc_context_list_saves` for safe save metadata.

`coc_context_prepare_session` records module/character selections in either order. Character creation sets `character_creation=true` and incrementally commits confirmed fields to `character_draft`. Preparation frames can load character-creation rules and selected character files, but never module overviews, entry scenes, or scenario secrets. `coc_context_begin_session` promotes a complete lobby only after the player explicitly starts.

Every runnable guide requires:

```text
coc/build/guides/<module>/
├── manifest.json
├── 00-总览.md
└── <entry_scene>.md
```

```json
{
  "schema_version": 1,
  "id": "雾港来信",
  "title": "雾港来信",
  "player_summary": "A spoiler-free premise shown to players.",
  "entry_scene": "01-码头办公室.md"
}
```

The module catalog exposes only `id`, `title`, and `player_summary`; character/save catalogs likewise return metadata only. Starting validates the manifest and selected character files, takes the entry scene only from the manifest, atomically writes both runtime state files, sets a dialogue floor after preparation, and refuses to overwrite an active session.

`coc_context_save_session` writes an immutable `saves/sessions/<save-id>/` snapshot. With `close=true` it returns to idle. `coc_context_resume_session` validates and atomically restores either a structured snapshot or a compatible legacy `.context.json + .md` archive. A new Hermes chat resets only request-local dialogue cursors through `dialogue_session_id`; durable story facts remain intact.

## Install

Copy this whole directory next to the target Hermes installation's context-engine loader:

```text
<hermes-agent>/plugins/context_engine/
├── __init__.py
└── coc_frame/                 # this directory
```

Point Hermes at the CoC runtime root before starting it:

```powershell
$env:COC_ROOT = 'E:\path\to\coc-trpg-hermes-skill\coc'
```

Select the engine in the active Hermes profile's `config.yaml`:

```yaml
context:
  engine: coc_frame

compression:
  enabled: false
```

`compression.enabled: false` disables Hermes' separate gateway transcript hygiene. `coc_frame` still runs `select_context()` on every provider request and performs its own dialogue-only request compaction; the persisted transcript remains an audit log and cannot be rewritten behind `last_committed_turn`.

Restart Hermes and verify the selected Context Engine in `hermes plugins`.

The plugin requires a Hermes version whose `ContextEngine` exposes `select_context()` and `on_turn_complete()`.

## Runtime state

The preferred initialization path is the lifecycle tools. Manual initialization remains available for fallback administration and compatibility:

```bash
python coc/scripts/session_state.py init "模组名" --scene "01-开场.md"
```

This creates both:

```text
coc/saves/live.md
coc/saves/context_state.json
```

`context_state.json` is authoritative for routing and dynamic facts. `live.md` remains the human-readable mirror and compatibility file.

Important boundaries in the JSON state:

- `last_committed_turn`: dialogue at or before this turn has had its durable facts committed and may be compacted.
- `dialogue_floor_turn`: dialogue at or before this turn belongs to an earlier scene and is excluded entirely.
- `dialogue_session_id`: binds those relative turn numbers to one Hermes chat; a different chat resets the cursors without resetting game facts.
- `scene_summary`: evolving summary of the current scene.
- `scene_history`: completed-scene summaries retained after their full scene files and verbatim dialogue are unloaded.
- `phase`, `rule_bundles`, `active_players`, `active_npcs`: deterministic route inputs for the next request.

## Engine tools

- `coc_context_list_modules`: return ready, needs-import, and invalid module entries without exposing overview secrets or entry scenes.
- `coc_context_list_characters`: return character identifiers and storage formats without returning full sheets.
- `coc_context_list_saves`: return structured/legacy save metadata without story state.
- `coc_context_prepare_session`: incrementally store module, party, and character draft state without loading story.
- `coc_context_begin_session`: promote a ready lobby to the manifest entry scene.
- `coc_context_start_session`: compatibility one-step start when module, characters, and start intent are already explicit.
- `coc_context_status`: inspect idle/preparing/active lifecycle state.
- `coc_context_save_session`: create an immutable snapshot, optionally close the active run.
- `coc_context_resume_session`: atomically restore a validated snapshot; refuse active overwrite.
- `coc_context_close_session`: explicitly discard active/preparation state only with `confirm=true`.
- `coc_context_set_route`: switch exploration/combat/sanity/chase/healing/etc.
- `coc_context_commit`: persist clues, hidden terms, pending items, summaries, and character state before dialogue can be compacted.
- `coc_context_transition_scene`: atomically move to a validated scene file, save the completed scene summary in `scene_history`, advance `dialogue_floor_turn`, and remove both the old scene source and its verbatim dialogue from the next request.

## Cache invariants

- Files are normalized to LF and rendered in deterministic source order.
- No timestamp or machine-specific absolute path enters canonical or route frames.
- Canonical frame changes only with module/character canonical data.
- Route frame changes only with scene, phase, active rule bundle, or active cast.
- Volatile state and dialogue are always last.
- Missing or oversized canonical context fails closed; it is never summarized or replaced with raw historical context.
- Only dialogue at or before `last_committed_turn` can be compacted. Uncommitted dialogue overflow is an explicit error.
- A repeated phase (for example, entering combat twice) re-reads the same rule source for separate provider requests, but each request contains one copy only. It does not append a second copy to the session history.

## Preview without Hermes

From the repository root:

```bash
python coc/scripts/context_frame_preview.py --incoming "我检查房门" --summary
```
