---
name: coc-trpg
description: Run this user's CoC 7e games through the installed coc_frame Context Engine v3.
---

# CoC TRPG runtime

The project runtime is `coc_frame` Context Engine v3. When its `<coc-context-frame>` is present, this complete runtime Skill is already in the canonical frame: do not call `skill_view` again because a deduplicated result cannot add authority. Use only `coc_context_catalog`, `coc_context_setup`, `coc_context_play`, and `coc_context_session` for setup and play.

Never use disk reads, `live.md`, `session_state.py`, manual dice, or a fallback workflow to start, resume, or advance a game. If the four context tools are not available in the current session, stop before narration and tell the user the Hermes context-engine session must be restarted. Do not create state or save files directly.

`coc_context_play` receives actions, checks, scoped events, and resolution. It does not accept beat selection or participant lists; v3 derives synchronization from state.
