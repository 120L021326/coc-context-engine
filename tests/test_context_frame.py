from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import jsonschema

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "plugins" / "context_engine"))

from coc_frame import register
from coc_frame.engine import CocFrameEngine
from coc_frame.model import ContextState
from coc_frame.state_store import StateStore
from coc_frame.dialogue import current_turn_contract
from coc_frame.routing import select_rule_bundles


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name) / "repo"
        self.coc = self.repo / "coc"
        refs = self.repo / "skills" / "coc7e-keeper" / "references"
        refs.mkdir(parents=True)
        (self.repo / "SOUL.md").write_text("SOUL", encoding="utf-8")
        runtime_skill = self.repo / "skills" / "coc-trpg" / "SKILL.md"
        runtime_skill.parent.mkdir(parents=True)
        runtime_skill.write_text("RUNTIME", encoding="utf-8")
        (self.repo / "skills" / "coc7e-keeper" / "SKILL.md").write_text("KEEPER", encoding="utf-8")
        # The routing module owns the source names; use its actual paths.
        from coc_frame.routing import RULE_FILES
        for relative in RULE_FILES.values():
            path = self.repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("RULE", encoding="utf-8")
        self.guide = self.coc / "build" / "guides" / "demo"
        self.guide.mkdir(parents=True)
        (self.guide / "manifest.json").write_text(json.dumps({"schema_version": 1, "id": "demo", "title": "Demo", "player_summary": "safe", "entry_scene": "a.md"}), encoding="utf-8")
        (self.guide / "00-总览.md").write_text("OVERVIEW", encoding="utf-8")
        for name in ("a.md", "b.md", "c.md"):
            (self.guide / name).write_text(name, encoding="utf-8")
        for name in ("ming", "hong", "arthur"):
            card = self.coc / "saves" / "characters" / name
            card.mkdir(parents=True)
            (card / "core.md").write_text(name, encoding="utf-8")
        self.store = StateStore(self.coc)
        self.engine = CocFrameEngine(self.coc)
        self.engine.on_session_start("chat")

    def tearDown(self):
        self.temp.cleanup()

    def call(self, name, args):
        return json.loads(self.engine.handle_tool_call(name, args))

    def start(self, characters=("ming",)):
        result = self.call("coc_context_setup", {"module": "demo", "characters": list(characters), "start": True})
        self.assertTrue(result["ok"], result)
        return self.store.load_active()

    def state(self, *, locations, phases=None, eligibility=None):
        scenes = {scene: {"phase": (phases or {}).get(scene, "exploration"), "npcs": [], "summary": "", "rules": []} for scene in set(locations.values())}
        value = ContextState(module="demo", characters=list(locations), locations=locations, scenes=scenes, eligibility=eligibility or {})
        self.store.save(value)
        return value


class ContextV3Tests(Fixture):
    def test_exactly_four_tools_and_model_cannot_supply_node_or_participants(self):
        schemas = self.engine.get_tool_schemas()
        self.assertEqual([item["name"] for item in schemas], ["coc_context_catalog", "coc_context_setup", "coc_context_play", "coc_context_session"])
        play = next(x for x in schemas if x["name"] == "coc_context_play")
        self.assertNotIn("beat", play["parameters"]["properties"])
        self.assertNotIn("participants", play["parameters"]["properties"])
        self.assertIn("rules_needed", play["parameters"]["properties"])
        self.assertIn("rulings", play["parameters"]["properties"]["resolution"]["properties"])
        self.start()
        rejected = self.call("coc_context_play", {"beat": {"kind": "combat"}})
        self.assertFalse(rejected["ok"])

    def test_public_schemas_encode_runtime_required_fields(self):
        schemas = {item["name"]: item["parameters"] for item in self.engine.get_tool_schemas()}
        for parameters in schemas.values():
            self.assertEqual(parameters.get("type"), "object", "DeepSeek requires every function schema root to declare type=object")
            jsonschema.Draft202012Validator.check_schema(parameters)

        play = schemas["coc_context_play"]
        valid = {
            "actions": [
                {"character": "hong", "kind": "travel", "intent": "go to b", "travel": {"to": "b.md"}},
                {"character": "ming", "kind": "act", "intent": "search the office"},
            ],
            "checks": [{"id": "ming-spot", "ability": "Spot Hidden", "dice": "1d100", "actors": ["ming"], "trigger": "declared", "target": 45}],
        }
        jsonschema.validate(valid, play)

        invalid_calls = [
            {"actions": [{"character": "hong", "kind": "travel", "intent": "go", "to": "b.md"}]},
            {"actions": [{"character": "hong", "kind": "travel", "travel": {"to": "b.md"}}]},
            {"actions": [{"character": "ming", "kind": "act"}]},
            {"checks": [{"id": "ming-spot", "dice": "1d100", "actors": ["ming"], "trigger": "declared", "target": 45}]},
            {"events": [{"type": "danger", "scope": {"type": "characters"}}]},
            {"participants": ["ming"]},
        ]
        for value in invalid_calls:
            with self.subTest(value=value), self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(value, play)

        session = schemas["coc_context_session"]
        jsonschema.validate({"operation": "save", "close": True}, session)
        jsonschema.validate({"operation": "resume", "save_id": "save-1"}, session)
        jsonschema.validate({"operation": "discard", "confirm": True}, session)
        for value in ({"operation": "resume"}, {"operation": "discard", "confirm": False}, {"operation": "save", "save_id": "wrong-field"}):
            with self.subTest(value=value), self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(value, session)

    def test_split_travel_and_check_example_needs_no_structural_repair(self):
        self.start(("ming", "hong"))
        arguments = {
            "actions": [
                {"character": "hong", "kind": "travel", "intent": "go to b", "travel": {"to": "b.md"}},
                {"character": "ming", "kind": "act", "intent": "search the office"},
            ],
            "checks": [{"id": "ming-spot", "ability": "Spot Hidden", "dice": "1d100", "actors": ["ming"], "trigger": "declared", "target": 45}],
        }
        play = next(item for item in self.engine.get_tool_schemas() if item["name"] == "coc_context_play")
        jsonschema.validate(arguments, play["parameters"])
        result = self.call("coc_context_play", arguments)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["result"]["status"], "needs_resolution")
        self.assertEqual(result["result"]["reason"], "context")
        self.assertEqual(result["result"]["destinations"], ["b.md"])

    def test_runtime_rejects_bad_public_shape_before_state_mutation(self):
        self.start(("ming", "hong"))
        before = self.engine._assembler().store.load_active().to_dict()
        bad = self.call("coc_context_play", {
            "actions": [{"character": "hong", "kind": "travel", "intent": "go to b", "to": "b.md"}],
        })
        self.assertFalse(bad["ok"])
        self.assertIn("actions[0].travel.to", bad["error"])
        after = self.engine._assembler().store.load_active().to_dict()
        self.assertEqual(after, before)

    def test_one_and_many_characters_share_setup_path(self):
        started = self.call("coc_context_setup", {"module": "demo", "characters": ["ming"], "start": True})
        self.assertEqual(started["result"]["next_step"], "narrate_opening")
        self.assertEqual(self.store.load_active().characters, ["ming"])
        self.call("coc_context_session", {"operation": "discard", "confirm": True})
        self.start(("ming", "hong"))
        self.assertEqual(self.store.load_active().characters, ["hong", "ming"])

    def test_free_action_resolves_once_without_waiting(self):
        self.start(("ming", "hong"))
        result = self.call("coc_context_play", {"actions": [{"character": "ming", "kind": "act", "intent": "search"}], "resolution": {"outcomes": {"ming": "finds salt"}, "facts": {"known_clues": {"add": ["salt"]}}}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["result"]["status"], "resolved")
        self.assertEqual(self.store.load_active().pending_beats, {})

    def test_runtime_skill_is_in_the_canonical_frame_after_skill_view_is_deduplicated(self):
        self.start()
        incoming = {"role": "user", "content": "begin"}
        frame = self.engine.select_context([incoming], conversation_messages=[], incoming_message=incoming, budget_tokens=100000)
        self.assertIn("RUNTIME", frame[0]["content"])
        self.assertIn("TURN CONTRACT", frame[-1]["content"])
        self.assertNotIn("CURRENT TURN TOOL TRACE", frame[-1]["content"])

    def test_idle_and_setup_contracts_have_one_clear_next_step(self):
        incoming = {"role": "user", "content": "start demo with ming"}
        idle = self.engine.select_context([incoming], conversation_messages=[], incoming_message=incoming, budget_tokens=100000)
        self.assertIn('"mode": "bootstrap"', idle[-1]["content"])
        result = {"ok": True, "result": {"lifecycle": "active", "next_step": "narrate_opening"}}
        contract = current_turn_contract([incoming, {"role": "tool", "name": "coc_context_setup", "content": json.dumps(result)}], incoming["content"])
        self.assertEqual(contract["mode"], "narrate_opening")
        self.assertIn("Do not call setup or play", contract["instruction"])

    def test_catalog_result_survives_selected_request_replacement(self):
        incoming = {"role": "user", "content": "我要玩跑团"}
        catalog = self.call("coc_context_catalog", {"kinds": ["modules", "characters", "saves"]})
        call_id = "call-catalog-1"
        conversation = [
            incoming,
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": call_id, "function": {"name": "coc_context_catalog", "arguments": "{}"}}],
            },
            {
                "role": "tool",
                "tool_name": "coc_context_catalog",
                "tool_call_id": call_id,
                "content": json.dumps(catalog, ensure_ascii=False),
            },
        ]
        # Hermes' request-local list may already have been replaced by a prior
        # context frame. The complete same-turn trajectory is the separate
        # conversation_messages input.
        frame = self.engine.select_context(
            [{"role": "system", "content": "system"}],
            conversation_messages=conversation,
            incoming_message=incoming,
            budget_tokens=100000,
        )
        volatile = frame[-1]["content"]
        self.assertIn('"mode": "use_catalog_result"', volatile)
        self.assertIn('"title": "Demo"', volatile)
        self.assertIn("Never call catalog again", volatile)

    def test_contract_recovers_tool_name_from_assistant_call_id(self):
        incoming = "我要玩跑团"
        result = {"ok": True, "result": {"modules": [{"title": "Demo"}], "characters": [], "saves": []}}
        call_id = "call-catalog-2"
        messages = [
            {"role": "user", "content": incoming},
            {"role": "assistant", "tool_calls": [{"call_id": call_id, "function": {"name": "coc_context_catalog"}}]},
            {"role": "tool", "tool_call_id": call_id, "content": json.dumps(result)},
        ]
        contract = current_turn_contract(messages, incoming)
        self.assertEqual(contract["mode"], "use_catalog_result")
        self.assertEqual(contract["catalog"]["modules"][0]["title"], "Demo")

    def test_resume_contract_does_not_route_back_to_setup(self):
        incoming = "resume save-1"
        result = {"ok": True, "result": {"lifecycle": "active", "next_step": "narrate_resume"}}
        contract = current_turn_contract([{"role": "user", "content": incoming}, {"role": "tool", "name": "coc_context_session", "content": json.dumps(result)}], incoming)
        self.assertEqual(contract["mode"], "narrate_resume")
        self.assertIn("Do not call setup", contract["instruction"])

    def test_resolved_tool_result_becomes_a_narrate_only_turn_contract(self):
        incoming = "ming travels"
        result = {"ok": True, "result": {"status": "resolved", "recent_beat": {"actions": {"ming": {"kind": "travel", "travel": {"to": "b.md"}}}, "checks": {}, "rulings": [], "outcomes": {"ming": "arrives"}, "moves": {"ming": "b.md"}}}}
        messages = [
            {"role": "user", "content": incoming},
            {"role": "tool", "name": "coc_context_play", "content": json.dumps(result)},
        ]
        contract = current_turn_contract(messages, incoming)
        self.assertEqual(contract["mode"], "narrate_committed")
        self.assertEqual(contract["moves"], {"ming": "b.md"})
        self.assertIn("ming", contract["consumed_actions"])

    def test_action_only_is_not_silently_resolved_without_structured_result(self):
        self.start()
        result = self.call("coc_context_play", {"actions": [{"character": "ming", "kind": "act", "intent": "search"}]})
        self.assertEqual(result["result"]["status"], "needs_resolution")
        self.assertEqual(result["result"]["reason"], "missing_resolution")
        self.assertIn("ming", result["result"]["resolution_hint"]["outcomes"])

    def test_independent_action_can_share_the_first_check_call(self):
        self.start(("ming", "hong"))
        first = self.call("coc_context_play", {"actions": [{"character": "hong", "kind": "act", "intent": "read schedule"}, {"character": "ming", "kind": "act", "intent": "read register"}], "checks": [{"id": "register", "ability": "Library Use", "dice": "1d100", "actors": ["ming"], "trigger": "declared", "target": 60}]})
        self.assertEqual(first["result"]["status"], "needs_resolution")
        self.assertEqual(first["result"]["reason"], "checks")
        self.assertEqual(set(first["result"]["resolution_hint"]["outcomes"]), {"ming", "hong"})
        done = self.call("coc_context_play", {"target_beat_id": first["result"]["beat_id"], "resolution": {"outcomes": {"ming": "finds a name", "hong": "finds an old shift"}}})
        self.assertEqual(done["result"]["status"], "resolved")

    def test_scene_scoped_event_derives_only_affected_characters(self):
        self.state(locations={"ming": "a.md", "hong": "b.md", "arthur": "b.md"})
        result = self.call("coc_context_play", {"events": [{"type": "collapsing-floor", "scope": {"type": "scenes", "ids": ["b.md"]}, "response_required": True}], "actions": [{"character": "hong", "kind": "act", "intent": "dodge"}]})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["result"]["waiting_for"], ["arthur"])

    def test_combat_automatically_creates_global_tick_for_all_eligible_characters(self):
        self.state(locations={"ming": "a.md", "hong": "b.md"}, phases={"b.md": "combat"})
        result = self.call("coc_context_play", {"actions": [{"character": "hong", "kind": "act", "intent": "shoot"}]})
        self.assertEqual(result["result"]["waiting_for"], ["ming"])
        beat = self.store.load_active().pending_beats[result["result"]["beat_id"]]
        self.assertEqual(beat["mode"], "global")
        self.assertEqual(beat["participants"], ["hong", "ming"])

    def test_ineligible_character_is_excluded_and_returns_at_recovery_tick(self):
        self.state(locations={"ming": "a.md", "hong": "b.md"}, phases={"b.md": "combat"}, eligibility={"ming": {"can_act": False, "reason": "unconscious", "until_tick": 1}})
        first = self.call("coc_context_play", {"actions": [{"character": "hong", "kind": "pass"}], "resolution": {"outcomes": {"hong": "wait"}}})
        self.assertEqual(first["result"]["status"], "resolved")
        second = self.call("coc_context_play", {"actions": [{"character": "hong", "kind": "pass"}]})
        self.assertEqual(second["result"]["waiting_for"], ["ming"])

    def test_local_nodes_can_run_in_parallel_but_overlap_is_rejected(self):
        self.state(locations={"ming": "a.md", "hong": "b.md", "arthur": "b.md"})
        one = self.call("coc_context_play", {"events": [{"type": "noise", "scope": {"type": "characters", "ids": ["ming"]}, "response_required": True}], "actions": [{"character": "ming", "kind": "pass"}]})
        self.assertEqual(one["result"]["status"], "needs_resolution")
        two = self.call("coc_context_play", {"events": [{"type": "gas", "scope": {"type": "scenes", "ids": ["b.md"]}, "response_required": True}], "actions": [{"character": "hong", "kind": "act", "intent": "hold breath"}]})
        self.assertEqual(two["result"]["waiting_for"], ["arthur"])
        overlap = self.call("coc_context_play", {"events": [{"type": "second-noise", "scope": {"type": "characters", "ids": ["ming"]}, "response_required": True}]})
        self.assertFalse(overlap["ok"])

    def test_global_clock_merges_pending_local_nodes_without_reroll(self):
        self.state(locations={"ming": "a.md", "hong": "b.md"})
        local = self.call("coc_context_play", {"events": [{"type": "door", "scope": {"type": "characters", "ids": ["ming"]}, "response_required": True}], "checks": [{"id": "lock", "ability": "Locksmith", "dice": "1d100", "actors": ["ming"], "trigger": "declared", "target": 60}], "actions": [{"character": "ming", "kind": "act", "intent": "pick lock"}]})
        roll = local["result"]["checks"]["lock"]
        state = self.store.load_active(); state.scenes["b.md"]["phase"] = "combat"; self.store.save(state)
        global_ = self.call("coc_context_play", {"actions": [{"character": "hong", "kind": "pass"}]})
        self.assertEqual(global_["result"]["status"], "needs_resolution")
        beat = self.store.load_active().pending_beats[global_["result"]["beat_id"]]
        self.assertEqual(beat["checks"]["lock"], roll)

    def test_check_is_not_rerolled_and_bad_resolution_rolls_back(self):
        self.start()
        first = self.call("coc_context_play", {"checks": [{"id": "lock", "ability": "Locksmith", "dice": "1d100", "actors": ["ming"], "trigger": "declared", "target": 60}], "actions": [{"character": "ming", "kind": "act", "intent": "pick"}]})
        roll = first["result"]["checks"]["lock"]
        again = self.call("coc_context_play", {"target_beat_id": first["result"]["beat_id"], "checks": [{"id": "lock", "ability": "Locksmith", "dice": "1d100", "actors": ["ming"], "trigger": "declared", "target": 60}]})
        self.assertEqual(again["result"]["checks"]["lock"], roll)
        before = self.store.load_active().to_dict()
        bad = self.call("coc_context_play", {"target_beat_id": first["result"]["beat_id"], "resolution": {"outcomes": {"hong": "impossible"}}})
        self.assertFalse(bad["ok"])
        self.assertEqual(self.store.load_active().to_dict(), before)

    def test_global_travel_advances_one_step_per_tick_and_arrives_atomically(self):
        self.state(locations={"ming": "a.md", "hong": "b.md"}, phases={"b.md": "combat"})
        first = self.call("coc_context_play", {"actions": [{"character": "ming", "kind": "travel", "intent": "run to b", "travel": {"to": "b.md", "required_progress": 2}}, {"character": "hong", "kind": "pass"}], "resolution": {"outcomes": {"ming": "runs", "hong": "waits"}}})
        self.assertEqual(first["result"]["state"]["transits"]["ming"]["progress"], 1)
        second = self.call("coc_context_play", {"actions": [{"character": "ming", "kind": "travel", "intent": "keep running", "travel": {"to": "b.md"}}, {"character": "hong", "kind": "pass"}], "resolution": {"outcomes": {"ming": "arrives", "hong": "waits"}, "moves": {"ming": "b.md"}, "character_states": {"ming": {"position": "entrance"}}}})
        self.assertEqual(second["result"]["state"]["locations"]["ming"], "b.md")
        self.assertNotIn("ming", second["result"]["state"]["transits"])

    def test_locked_current_scene_is_model_ruling_without_move_or_pass(self):
        state = self.start()
        state.character_states["ming"] = {"hp": 10, "inventory": [], "position": "locked room"}; self.store.save(state)
        result = self.call("coc_context_play", {"actions": [{"character": "ming", "kind": "act", "intent": "try to leave"}], "resolution": {"outcomes": {"ming": "the locked door stops him"}, "rulings": [{"character": "ming", "basis": "door locked; no key", "result": "remains in the room"}], "character_states": {"ming": {"position": "inside the locked room"}}}})
        self.assertEqual(result["result"]["status"], "resolved")
        state = self.store.load_active()
        self.assertEqual(state.locations["ming"], "a.md")
        self.assertEqual(state.character_states["ming"]["hp"], 10)
        self.assertEqual(state.character_states["ming"]["position"], "inside the locked room")
        beat = state.recent_beats[-1]
        self.assertEqual(beat["actions"]["ming"]["kind"], "act")
        self.assertEqual(beat["rulings"][0]["result"], "remains in the room")

    def test_unloaded_destination_uses_two_stage_model_adjudication(self):
        self.start()
        first = self.call("coc_context_play", {"actions": [{"character": "ming", "kind": "travel", "intent": "go to b", "travel": {"to": "b.md"}}], "resolution": {"outcomes": {"ming": "premature"}, "moves": {"ming": "b.md"}}})
        self.assertEqual(first["result"]["status"], "needs_resolution")
        self.assertEqual(first["result"]["reason"], "context")
        self.assertEqual(self.store.load_active().locations["ming"], "a.md")
        incoming = {"role": "user", "content": "ming goes to b"}
        frame = self.engine.select_context([incoming], conversation_messages=[], incoming_message=incoming, budget_tokens=100000)
        self.assertIn("b.md", frame[1]["content"])
        done = self.call("coc_context_play", {"target_beat_id": first["result"]["beat_id"], "resolution": {"outcomes": {"ming": "reaches the locked entrance"}, "moves": {"ming": "b.md"}, "character_states": {"ming": {"position": "outside the locked entrance"}}, "rulings": [{"character": "ming", "basis": "entrance locked; no key", "result": "cannot enter"}]}})
        state = self.store.load_active()
        self.assertEqual(done["result"]["status"], "resolved")
        self.assertEqual(state.locations["ming"], "b.md")
        self.assertEqual(state.character_states["ming"]["position"], "outside the locked entrance")

    def test_loaded_destination_can_resolve_travel_in_one_call(self):
        self.state(locations={"ming": "a.md", "hong": "b.md"})
        result = self.call("coc_context_play", {"actions": [{"character": "ming", "kind": "travel", "intent": "join hong", "travel": {"to": "b.md"}}], "resolution": {"outcomes": {"ming": "joins hong"}, "moves": {"ming": "b.md"}, "character_states": {"ming": {"position": "beside hong"}}}})
        self.assertEqual(result["result"]["status"], "resolved")
        self.assertEqual(self.store.load_active().locations["ming"], "b.md")

    def test_rules_are_model_requested_not_keyword_matched(self):
        state = self.start()
        self.assertEqual(select_rule_bundles(state, []), [])
        incoming = {"role": "user", "content": "理智 治疗 战斗"}
        frame = self.engine.select_context([incoming], conversation_messages=[], incoming_message=incoming, budget_tokens=100000)
        self.assertNotIn("05-理智与疯狂.md", frame[1]["content"])
        first = self.call("coc_context_play", {"actions": [{"character": "ming", "kind": "act", "intent": "face horror"}], "rules_needed": ["sanity"]})
        self.assertEqual(first["result"]["reason"], "context")
        frame = self.engine.select_context([incoming], conversation_messages=[], incoming_message=incoming, budget_tokens=100000)
        self.assertIn("05-理智与疯狂.md", frame[1]["content"])

    def test_targeted_check_requires_and_preserves_ability(self):
        self.start()
        missing = self.call("coc_context_play", {"actions": [{"character": "ming", "kind": "act", "intent": "look"}], "checks": [{"id": "spot", "dice": "1d100", "actors": ["ming"], "trigger": "declared", "target": 45}]})
        self.assertFalse(missing["ok"])
        result = self.call("coc_context_play", {"actions": [{"character": "ming", "kind": "act", "intent": "look"}], "checks": [{"id": "spot", "ability": "Spot Hidden", "dice": "1d100", "actors": ["ming"], "trigger": "declared", "target": 45}]})
        self.assertEqual(result["result"]["checks"]["spot"]["ability"], "Spot Hidden")

    def test_save_resume_keeps_multiple_pending_beats_and_schema_is_v3(self):
        self.state(locations={"ming": "a.md", "hong": "b.md"})
        self.call("coc_context_play", {"events": [{"type": "noise", "scope": {"type": "characters", "ids": ["ming"]}, "response_required": True}]})
        self.call("coc_context_play", {"events": [{"type": "noise", "scope": {"type": "characters", "ids": ["hong"]}, "response_required": True}]})
        saved = self.call("coc_context_session", {"operation": "save", "label": "two", "close": True})["result"]
        resumed = self.call("coc_context_session", {"operation": "resume", "save_id": saved["id"]})["result"]["state"]
        self.assertEqual(resumed["schema_version"], 3)
        self.assertEqual(len(resumed["pending_beats"]), 2)

    def test_save_resume_keeps_pending_destination_and_requested_rules(self):
        self.start()
        first = self.call("coc_context_play", {"actions": [{"character": "ming", "kind": "travel", "intent": "go", "travel": {"to": "b.md"}}], "rules_needed": ["sanity"]})
        saved = self.call("coc_context_session", {"operation": "save", "label": "pending travel", "close": True})["result"]
        resumed = self.call("coc_context_session", {"operation": "resume", "save_id": saved["id"]})["result"]["state"]
        beat = resumed["pending_beats"][first["result"]["beat_id"]]
        self.assertEqual(beat["declarations"]["ming"]["travel"]["to"], "b.md")
        self.assertEqual(beat["rules_needed"], ["sanity"])

    def test_v2_is_rejected_without_migration_and_registers(self):
        self.store.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.store.state_path.write_text('{"schema_version": 2}', encoding="utf-8")
        with self.assertRaises(ValueError):
            self.store.load_active()
        class Collector:
            def register_context_engine(self, engine): self.engine = engine
        collector = Collector(); register(collector)
        self.assertEqual(collector.engine.name, "coc_frame")


if __name__ == "__main__":
    unittest.main()
