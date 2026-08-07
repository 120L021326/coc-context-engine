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

`coc_context_prepare_session` records `play_mode`, module, and character selections in any order. A new lobby remains incomplete until the agent explicitly asks for and stores `play_mode=solo|multiplayer`; character count never infers the mode. Character creation sets `character_creation=true` and incrementally commits confirmed fields to `character_draft`. Preparation frames can load character-creation rules and selected character files, but never module overviews, entry scenes, or scenario secrets. `coc_context_begin_session` promotes a complete lobby only after the player explicitly starts.

When `play_mode=multiplayer`, the multiplayer rule bundle is selected automatically on every request. It is not necessary to add `multiplayer` to `rule_bundles`, and the agent must not re-read the reference file.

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
group_sessions_per_user: false  # one group = one shared real-player session

agent:
  max_turns: 16
  reasoning_effort: low

streaming:
  enabled: true

context:
  engine: coc_frame

compression:
  enabled: false
```

`compression.enabled: false` disables Hermes' separate gateway transcript hygiene. `coc_frame` still runs `select_context()` on every provider request and performs its own dialogue-only request compaction; the persisted transcript remains an audit log and cannot be rewritten behind `last_committed_turn`. `max_turns` is only a safety ceiling: the normal multiplayer path below usually needs one context tool for a deterministic group command, or `submit → dice → resolve` when a roll is required. `reasoning_effort: low` prevents a reasoning-capable provider from spending thousands of hidden tokens deciding which deterministic state tool to call. Streaming makes any remaining provider delay visible.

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
- `play_mode`: explicit `solo` or `multiplayer` choice. Old states without this field migrate to `solo`.
- `player_locations`: authoritative character-to-guide-scene mapping.
- `scene_states`: per-live-scene phase, active NPCs, and volatile summary.
- `action_cycle`: multiplayer collecting/resolving state, declarations, rule-based inability to act, post-`begin_resolution` commit checkpoint, staged player-visible delivery, and the last grouped resolution batch.

The volatile frame adds computed `scene_groups` and `action_gate` views. In a split party, the route frame loads every guide scene that still has an active investigator, in deterministic scene order. A scene is unloaded only after its last investigator leaves. Scene summaries remain volatile and therefore do not invalidate the route prefix.

## Engine tools

- `coc_context_list_modules`: bootstrap-only module catalog; never use it to discover scenes in an active run.
- `coc_context_list_characters`: return character identifiers and storage formats without returning full sheets.
- `coc_context_list_saves`: return structured/legacy save metadata without story state.
- `coc_context_prepare_session`: incrementally store explicit play mode, module, party, and character draft state without loading story.
- `coc_context_begin_session`: promote a ready lobby to the manifest entry scene.
- `coc_context_start_session`: compatibility one-step start when module, characters, and start intent are already explicit.
- `coc_context_status`: inspect lifecycle state for recovery or genuine ambiguity; do not call it routinely after a successful tool result.
- `coc_context_save_session`: create an immutable snapshot, optionally close the active run.
- `coc_context_resume_session`: atomically restore a validated snapshot; refuse active overwrite.
- `coc_context_close_session`: explicitly discard active/preparation state only with `confirm=true`.
- `coc_context_set_route`: switch exploration/combat/sanity/chase/healing/etc.
- `coc_context_submit_actions`: atomically register every PC action present in the current message; automatically enter resolution when no PC is missing.
- `coc_context_resolve_cycle`: preferred atomic multiplayer transaction. It can finish collecting a complete action batch, split/move PCs, update per-scene routes, commit facts, and stage the visible resolution in one call. Scene destinations accept exact guide filenames or unambiguous aliases. `commit.scene_summaries` may cover scenes live either before or after movement; a scene vacated by its last PC is written to `scene_history` instead of being rejected.
- `coc_context_action_cycle`: low-level compatibility/recovery operations such as withdraw; normal turns use the two high-level tools above.
- `coc_context_move_players`: low-level recovery movement; normal multiplayer movement belongs in `resolve_cycle.movements`.
- `coc_context_commit`: persist facts directly in solo mode or recovery flows; normal multiplayer resolution places them in `resolve_cycle.commit`.
- `coc_context_transition_scene`: atomically move a co-located whole party to a validated scene file. A split party must use `coc_context_move_players` instead.

## Multiplayer advance gate

The multiplayer gate applies in exploration and social scenes as well as combat. The preferred flow is:

1. Batch every action found in one message into one `coc_context_submit_actions` call. Wait/pass/defend is still explicit; only a rules-based incapacity uses `unable_reason`.
2. If `missing_players` is non-empty, stop tools and ask only those PCs. Movement, NPC/world progress, and fact changes remain blocked.
3. When a complete input can be resolved without dice, call `coc_context_resolve_cycle` directly with `actions`, optional `movements` / `route_updates`, `commit`, and the complete `resolution_summary`. This is one transaction and one tool result.
4. If dice are required, use `submit_actions`, run only the required dice, then call `resolve_cycle` once without repeating `actions`.
5. After `resolve_cycle` succeeds, stop all tools and include `required_delivery` verbatim. `on_turn_complete()` advances the cycle only after the finalized transcript contains it.

The volatile `ROUTING STATE` and the already loaded scene `SOURCE` are authoritative. The agent must not call `status`, `list_modules`, file search, or a terminal merely to rediscover the current scene or a guide exit. Low-level action/move/route/commit tools remain available for explicit correction and recovery, preserving backward compatibility.

QQ sender-to-character authorization is deliberately out of scope for this version. Players continue to prefix actions with `【角色名】`; the engine validates that the named character is active but does not prove which real group member sent it.

## Cache invariants

- Files are normalized to LF and rendered in deterministic source order.
- No timestamp or machine-specific absolute path enters canonical or route frames.
- Canonical frame changes only with module/character canonical data.
- Route frame changes only with live scene set, per-scene phase/cast, active rule bundle, or active character assignment. Per-scene summaries and action declarations stay volatile.
- Volatile state and dialogue are always last.
- Missing or oversized canonical context fails closed; it is never summarized or replaced with raw historical context.
- Only dialogue at or before `last_committed_turn` can be compacted. Uncommitted dialogue overflow is an explicit error.
- A repeated phase (for example, entering combat twice) re-reads the same rule source for separate provider requests, but each request contains one copy only. It does not append a second copy to the session history.

## Preview without Hermes

From the repository root:

```bash
python coc/scripts/context_frame_preview.py --incoming "我检查房门" --summary
```
