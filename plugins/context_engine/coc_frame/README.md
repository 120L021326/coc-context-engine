# coc_frame Context Engine

`coc_frame` replaces append-only request history with three deterministic messages on every Hermes provider call:

1. canonical frame: Keeper protocol, module overview, core checks, module cast, stable character cores;
2. route frame: current scene, audit notes, active full rule bundles, active NPC files;
3. volatile frame: authoritative JSON state, `live.md`, dynamic character state, committed dialogue summary, uncommitted/recent dialogue, tool trace, current player input.

The full Hermes session transcript remains in its database. Only the request-local message list is replaced. In other words, this controls what the model sees, without destroying the audit history stored by Hermes.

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

Initialize a game normally:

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
- `scene_summary`: evolving summary of the current scene.
- `scene_history`: completed-scene summaries retained after their full scene files and verbatim dialogue are unloaded.
- `phase`, `rule_bundles`, `active_players`, `active_npcs`: deterministic route inputs for the next request.

## Engine tools

- `coc_context_status`: inspect the current route.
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
