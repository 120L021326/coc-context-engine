# coc_frame 6.2.0

Hermes request-level context engine implementing schema v6, Intent IR v1 and Resolution Form v11.

Public tools:

- `coc_context_catalog`
- `coc_context_setup`
- `coc_context_turn`
- `coc_context_resolve`
- `coc_context_rules`
- `coc_context_session`

`trpg_kernel` validates finite per-character DAGs and owns execution boundaries, gates, transactions and delivery. `coc_adapter` lowers active mechanics to CoC 7e checks, SAN and development behavior. Inactive branches are never rolled.

During character creation, the model must submit a complete semantic `concept_assessment`. The store compares finite categories against the selected module's `character_creation_policy`, requires exact coverage of every non-standard skill, and refuses incompatible origins, real supernatural traits, background-granted mechanics, or unverified technology before writing a draft or profile. Natural-language character text is never keyword-scanned.

Before compilation, the Keeper contract rejects impossible or ungrounded action premises and pauses severe unexplained character discontinuities for player confirmation. Concrete item, tool, and weapon use carries `required_resources`; the store validates exact character loadout labels and currently accessible tracked items before an intent program can enter world state.

The engine loads stable canonical contracts first, routed scene/character/rule sources second, and the volatile state, intent cursor, gate/Form and bounded dialogue last. It rejects budget overflow instead of silently truncating authoritative sources.

Only current formats are accepted:

- `context_state.schema_version = 6`
- `intent_ir_version = 1`
- `resolution_form_version = 11`
- canonical character `character.json`
- guide manifest schema 1 with one default `opening_hook`

Run from the repository root:

```bash
python coc/scripts/check_context_contracts.py
python coc/scripts/doctor.py
python -m unittest discover -s tests -v
```

See the root README and `docs/上下文工程说明.md` for installation and protocol details.
