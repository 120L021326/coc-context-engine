from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import jsonschema

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "plugins" / "context_engine"))

from coc_frame.dialogue import current_turn_contract
from coc_frame.contracts import get_tool_schemas
from coc_frame.engine import CocFrameEngine
from coc_frame.model import ContextState
from coc_frame.routing import RULE_FILES, select_rule_bundles
from coc_frame.state_store import StateStore


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name) / "repo"
        self.coc = self.repo / "coc"
        (self.repo / "SOUL.md").parent.mkdir(parents=True, exist_ok=True)
        (self.repo / "SOUL.md").write_text("SOUL", encoding="utf-8")
        for relative, text in (("skills/coc-trpg/SKILL.md", "RUNTIME"), ("skills/coc7e-keeper/SKILL.md", "KEEPER")):
            path = self.repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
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
        (self.guide / "核对笔记.md").write_text("MUST_NOT_LOAD", encoding="utf-8")
        for name in ("ming", "hong", "arthur"):
            card = self.coc / "saves" / "characters" / name
            card.mkdir(parents=True)
            (card / "core.md").write_text(name, encoding="utf-8")
            (card / "state.json").write_text(json.dumps({"stats": {"hp": 10, "san": 50, "mp": 10, "luck": 40}}), encoding="utf-8")
        self.store = StateStore(self.coc)
        self.engine = CocFrameEngine(self.coc)
        self.engine.on_session_start("chat")

    def tearDown(self):
        self.temp.cleanup()

    def call(self, name, args):
        return json.loads(self.engine.handle_tool_call(name, args))

    def start(self, characters=("ming",)):
        result = self.call("coc_context_setup", {"operation": "start", "module": "demo", "characters": list(characters)})
        self.assertTrue(result["ok"], result)
        return self.store.load_active()

    def state(self, *, locations, phases=None, eligibility=None, positions=None):
        scenes = {scene: {"phase": (phases or {}).get(scene, "exploration"), "npcs": [], "summary": "", "rules": []} for scene in set(locations.values())}
        value = ContextState(module="demo", characters=list(locations), locations=locations, positions=positions or {}, scenes=scenes, eligibility=eligibility or {})
        self.store.save(value)
        return value


class ContextV4Tests(Fixture):
    def schemas(self):
        return {item["name"]: item["parameters"] for item in self.engine.get_tool_schemas()}

    def test_exactly_four_deepseek_compatible_schemas(self):
        schemas = self.engine.get_tool_schemas()
        self.assertEqual([item["name"] for item in schemas], ["coc_context_catalog", "coc_context_setup", "coc_context_play", "coc_context_session"])
        for tool in schemas:
            root = tool["parameters"]
            self.assertEqual(root.get("type"), "object")
            self.assertIs(root.get("additionalProperties"), False)
            jsonschema.Draft202012Validator.check_schema(root)
        play = self.schemas()["coc_context_play"]
        self.assertNotIn("beat", play["properties"])
        self.assertNotIn("participants", play["properties"])
        self.assertNotIn("moves", json.dumps(play))
        self.assertNotIn("travel_progress", json.dumps(play))

    def test_all_operations_validate_and_mixed_shapes_fail(self):
        schemas = self.schemas()
        valid = {
            "coc_context_catalog": [{"kinds": ["modules", "characters", "saves"]}],
            "coc_context_setup": [
                {"operation": "select", "module": "demo"}, {"operation": "begin_character"},
                {"operation": "update_character", "patch": {"name": "新角色"}},
                {"operation": "start"},
            ],
            "coc_context_play": [
                {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "观察"}], "resolution": {"outcomes": {"ming": "看见桌面"}}},
                {"operation": "continue", "target_beat_id": "beat-1", "actions": [{"character": "hong", "kind": "pass"}]},
                {"operation": "resolve", "target_beat_id": "beat-1", "resolution": {"outcomes": {}}},
                {"operation": "submit", "checks": [{"id": "damage-1", "kind": "effect", "dice": "1d6+1", "actors": ["ming"], "trigger": "automatic", "purpose": "计算伤害"}]},
            ],
            "coc_context_session": [{"operation": "save", "close": False}, {"operation": "resume", "save_id": "save-1"}, {"operation": "discard", "confirm": True}],
        }
        for tool, rows in valid.items():
            for row in rows:
                jsonschema.validate(row, schemas[tool])
        invalid = [
            ("coc_context_catalog", {}),
            ("coc_context_setup", {"operation": "begin_character", "module": "demo"}),
            ("coc_context_setup", {"operation": "select"}),
            ("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "travel", "intent": "去", "to": "b.md"}]}),
            ("coc_context_play", {"operation": "submit", "checks": [{"id": "spot", "kind": "ability", "ability": "侦查", "target": 45, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "找线索"}], "resolution": {"outcomes": {}}}),
            ("coc_context_play", {"operation": "resolve", "target_beat_id": "x", "actions": [], "resolution": {"outcomes": {}}}),
            ("coc_context_session", {"operation": "save", "save_id": "wrong"}),
        ]
        for tool, row in invalid:
            with self.subTest(tool=tool, row=row), self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(row, schemas[tool])

    def test_catalog_requires_kinds_and_setup_one_call_start(self):
        self.assertFalse(self.call("coc_context_catalog", {})["ok"])
        catalog = self.call("coc_context_catalog", {"kinds": ["modules", "characters", "saves"]})
        self.assertTrue(catalog["ok"])
        result = self.call("coc_context_setup", {"operation": "start", "module": "demo", "characters": ["ming", "hong"]})
        self.assertEqual(result["result"]["next_step"], "narrate_opening")
        self.assertEqual(self.store.load_active().characters, ["hong", "ming"])
        self.assertEqual(set(self.store.load_active().positions), {"hong", "ming"})

    def test_incremental_select_then_start_uses_prepared_values(self):
        selected = self.call("coc_context_setup", {"operation": "select", "module": "demo", "characters": ["ming"]})
        self.assertEqual(selected["result"]["missing"], [])
        started = self.call("coc_context_setup", {"operation": "start"})
        self.assertEqual(started["result"]["next_step"], "narrate_opening")

    def test_complete_character_flow_derives_values_and_refuses_overwrite(self):
        self.call("coc_context_setup", {"operation": "begin_character"})
        self.call("coc_context_setup", {"operation": "update_character", "patch": {"name": "Alice", "occupation": "记者"}})
        character = {
            "name": "Alice", "occupation": "记者", "age": 28,
            "attributes": {"STR": 50, "CON": 60, "SIZ": 50, "DEX": 70, "APP": 55, "INT": 75, "POW": 65, "EDU": 70},
            "luck": 55, "skills": {"侦查": 60, "图书馆使用": 70},
            "background": {"信念": "真相应被记录", "重要之人": "编辑"}, "equipment": ["相机"], "weapons": [],
        }
        result = self.call("coc_context_setup", {"operation": "finalize_character", "character": character, "add_to_session": True})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["result"]["derived"]["hp"], 11)
        self.assertTrue((self.coc / "saves/characters/Alice/core.md").is_file())
        self.call("coc_context_setup", {"operation": "begin_character"})
        duplicate = self.call("coc_context_setup", {"operation": "finalize_character", "character": character, "add_to_session": False})
        self.assertFalse(duplicate["ok"])

    def test_deterministic_free_action_resolves_once(self):
        self.start(("ming", "hong"))
        result = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "查看桌面"}], "resolution": {"outcomes": {"ming": "看见登记簿"}, "facts": {"known_clues": {"add": ["登记簿在桌上"]}}}})
        self.assertEqual(result["result"]["status"], "resolved")
        self.assertEqual(result["result"]["next_call"]["operation"], "narrate")
        self.assertIn("登记簿在桌上", self.store.load_active().facts["known_clues"])
        self.assertEqual(self.store.load_active().pending_beats, {})

    def test_ability_check_requires_purpose_stakes_and_never_rerolls(self):
        self.start()
        check = {"id": "ming-spot", "kind": "ability", "ability": "侦查", "target": 45, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "寻找隐藏刻痕", "stakes": {"success": "发现刻痕", "failure": "只看见明显布局"}}
        first = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "检查墙面"}], "checks": [check]})
        self.assertEqual(first["result"]["reason"], "checks")
        rolled = first["result"]["checks"]["ming-spot"]
        beat_id = first["result"]["beat_id"]
        invalid = self.call("coc_context_play", {"operation": "resolve", "target_beat_id": beat_id, "actions": [], "resolution": {"outcomes": {"ming": "无"}}})
        self.assertFalse(invalid["ok"])
        self.assertEqual(self.store.load_active().pending_beats[beat_id]["checks"]["ming-spot"], rolled)
        resolved = self.call("coc_context_play", {"operation": "resolve", "target_beat_id": beat_id, "resolution": {"outcomes": {"ming": "按既有骰点结算"}}})
        self.assertEqual(resolved["result"]["recent_beat"]["checks"]["ming-spot"], rolled)

    def test_hidden_check_is_not_in_narration_packet(self):
        self.start()
        check = {"id": "secret", "kind": "ability", "ability": "心理学", "target": 40, "dice": "1d100", "actors": ["ming"], "trigger": "automatic", "purpose": "判断 NPC 是否露出破绽", "stakes": {"success": "Keeper 可据此裁定", "failure": "Keeper 不获得额外把握"}, "hidden": True}
        first = self.call("coc_context_play", {"operation": "submit", "checks": [check]})
        resolved = self.call("coc_context_play", {"operation": "resolve", "target_beat_id": first["result"]["beat_id"], "resolution": {"outcomes": {}}})
        self.assertEqual(resolved["result"]["narration_packet"]["checks"], {})

    def test_unloaded_destination_requires_context_then_arrives_atomically(self):
        self.start()
        first = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "travel", "intent": "前往灯塔", "travel": {"to": "b.md"}}]})
        self.assertEqual(first["result"]["reason"], "context")
        self.assertEqual(first["result"]["destinations"], [{"scene": "b.md", "was_loaded": False}])
        self.assertEqual(self.store.load_active().locations["ming"], "a.md")
        result = self.call("coc_context_play", {"operation": "resolve", "target_beat_id": first["result"]["beat_id"], "resolution": {"outcomes": {"ming": "抵达入口"}, "travel_results": [{"character": "ming", "status": "arrived", "destination": "b.md", "position": "灯塔外入口"}]}})
        self.assertEqual(result["result"]["status"], "resolved")
        state = self.store.load_active()
        self.assertEqual(state.locations["ming"], "b.md")
        self.assertEqual(state.positions["ming"], "灯塔外入口")
        self.assertNotIn("ming", state.transits)

    def test_pending_travel_returns_executable_resolution_contract(self):
        self.start(("ming", "hong"))
        first = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "travel", "intent": "前往灯塔调查", "travel": {"to": "b.md"}}, {"character": "hong", "kind": "act", "intent": "调查办公室"}]})
        next_call = first["result"]["next_call"]
        self.assertEqual(next_call["arguments"], {"operation": "resolve", "target_beat_id": first["result"]["beat_id"]})
        contract = next_call["resolution_contract"]
        self.assertEqual(contract["outcomes_required_for"], ["hong", "ming"])
        self.assertEqual(contract["submitted_intents"], {"hong": "调查办公室", "ming": "前往灯塔调查"})
        self.assertEqual(contract["travel_results_required"], [{"character": "ming", "destination": "b.md", "allowed_statuses": ["arrived", "blocked"], "position_source": "travel_results.position"}])
        self.assertEqual(contract["position_updates"]["allowed_for"], ["hong"])
        self.assertEqual(contract["position_updates"]["forbidden_for"], ["ming"])

        bad = self.call("coc_context_play", {"operation": "resolve", "target_beat_id": first["result"]["beat_id"], "resolution": {"outcomes": {"ming": "抵达", "hong": "调查"}, "travel_results": [{"character": "ming", "status": "arrived", "destination": "b.md", "position": "门外"}], "position_updates": {"ming": "b.md"}}})
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["repair"], next_call)

    def test_split_discovery_is_character_knowledge_not_party_fact(self):
        self.start(("ming", "hong"))
        result = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "调查办公室"}], "resolution": {"outcomes": {"ming": "发现登记簿缺页"}, "knowledge": {"ming": {"add": ["登记簿缺页的断口很新"]}}}})
        self.assertTrue(result["ok"], result)
        state = self.store.load_active()
        self.assertEqual(state.knowledge["ming"], ["登记簿缺页的断口很新"])
        self.assertEqual(state.knowledge["hong"], [])
        self.assertEqual(state.facts["known_clues"], [])
        self.assertEqual(result["result"]["narration_packet"]["knowledge"], {"ming": {"add": ["登记簿缺页的断口很新"]}})

    def test_loaded_destination_travel_can_resolve_once_and_blocked_stays(self):
        self.state(locations={"ming": "a.md", "hong": "b.md"})
        arrived = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "travel", "intent": "前往 B", "travel": {"to": "b.md"}}], "resolution": {"outcomes": {"ming": "抵达"}, "travel_results": [{"character": "ming", "status": "arrived", "destination": "b.md", "position": "门外"}]}})
        self.assertEqual(arrived["result"]["status"], "resolved")
        self.call("coc_context_session", {"operation": "discard", "confirm": True})
        self.start()
        blocked = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "travel", "intent": "试图离开", "travel": {"to": "a.md"}}], "resolution": {"outcomes": {"ming": "未能离开"}, "travel_results": [{"character": "ming", "status": "blocked", "position": "房间内", "basis": "出口上锁且没有手段"}]}})
        self.assertEqual(blocked["result"]["status"], "resolved")
        self.assertEqual(self.store.load_active().locations["ming"], "a.md")
        self.assertEqual(self.store.load_active().positions["ming"], "房间内")

    def test_timed_travel_progress_is_mechanical_and_consistent(self):
        self.state(locations={"ming": "a.md", "hong": "b.md"}, phases={"b.md": "combat"})
        first = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "travel", "intent": "赶往 B", "travel": {"to": "b.md", "required_ticks": 2}}, {"character": "hong", "kind": "pass"}], "resolution": {"outcomes": {"ming": "赶路", "hong": "等待"}, "travel_results": [{"character": "ming", "status": "in_transit", "destination": "b.md", "position": "路上"}]}})
        self.assertEqual(first["result"]["status"], "resolved")
        self.assertEqual(self.store.load_active().transits["ming"]["progress"], 1)
        second = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "travel", "intent": "继续赶路", "travel": {"to": "b.md"}}, {"character": "hong", "kind": "pass"}], "resolution": {"outcomes": {"ming": "抵达", "hong": "等待"}, "travel_results": [{"character": "ming", "status": "arrived", "destination": "b.md", "position": "战场边缘"}]}})
        self.assertEqual(second["result"]["status"], "resolved")
        self.assertEqual(self.store.load_active().locations["ming"], "b.md")
        self.assertNotIn("ming", self.store.load_active().transits)

    def test_items_change_only_on_explicit_atomic_operations(self):
        self.start(("ming", "hong"))
        seen = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "发现钥匙"}], "resolution": {"outcomes": {"ming": "看见蓝蜡钥匙"}}})
        self.assertEqual(seen["result"]["status"], "resolved")
        self.assertEqual(self.store.load_active().items, {})
        acquire = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "拿起钥匙"}], "resolution": {"outcomes": {"ming": "取得钥匙"}, "item_changes": [{"operation": "acquire", "item_id": "blue-key", "label": "蓝蜡铜钥匙", "character": "ming", "from_scene": "a.md"}]}})
        self.assertTrue(acquire["ok"])
        transfer = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "把钥匙交给 hong"}], "resolution": {"outcomes": {"ming": "完成转交"}, "item_changes": [{"operation": "transfer", "item_id": "blue-key", "from_character": "ming", "to_character": "hong"}]}})
        self.assertTrue(transfer["ok"])
        self.assertEqual(self.store.load_active().items["blue-key"]["holder"]["id"], "hong")
        bad = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "再次使用钥匙"}], "resolution": {"outcomes": {"ming": "使用"}, "item_changes": [{"operation": "consume", "item_id": "blue-key", "character": "ming"}]}})
        self.assertFalse(bad["ok"])
        self.assertEqual(self.store.load_active().items["blue-key"]["holder"]["id"], "hong")
        dropped = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "hong", "kind": "act", "intent": "把钥匙放回桌上"}], "resolution": {"outcomes": {"hong": "放下钥匙"}, "item_changes": [{"operation": "drop", "item_id": "blue-key", "character": "hong", "to_scene": "a.md"}]}})
        self.assertTrue(dropped["ok"])
        self.assertEqual(self.store.load_active().items["blue-key"]["holder"], {"type": "scene", "id": "a.md"})
        self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "hong", "kind": "act", "intent": "重新拿起钥匙"}], "resolution": {"outcomes": {"hong": "拿起钥匙"}, "item_changes": [{"operation": "acquire", "item_id": "blue-key", "label": "蓝蜡铜钥匙", "character": "hong", "from_scene": "a.md"}]}})
        consumed = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "hong", "kind": "act", "intent": "使用一次性钥匙"}], "resolution": {"outcomes": {"hong": "钥匙已消耗"}, "item_changes": [{"operation": "consume", "item_id": "blue-key", "character": "hong"}]}})
        self.assertTrue(consumed["ok"])
        self.assertNotIn("blue-key", self.store.load_active().items)

    def test_position_updates_reject_travel_characters_and_roll_back(self):
        self.state(locations={"ming": "a.md", "hong": "b.md"})
        before = self.store.load_active().to_dict()
        result = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "travel", "intent": "去 B", "travel": {"to": "b.md"}}], "resolution": {"outcomes": {"ming": "抵达"}, "travel_results": [{"character": "ming", "status": "arrived", "destination": "b.md", "position": "门外"}], "position_updates": {"ming": "途中"}}})
        self.assertFalse(result["ok"])
        self.assertEqual(self.store.load_active().to_dict(), before)

    def test_combat_global_beat_waits_for_all_eligible_then_resolves(self):
        self.state(locations={"ming": "a.md", "hong": "b.md"}, phases={"b.md": "combat"})
        first = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "hong", "kind": "act", "intent": "躲避怪物"}]})
        self.assertEqual(first["result"]["waiting_for"], ["ming"])
        continued = self.call("coc_context_play", {"operation": "continue", "target_beat_id": first["result"]["beat_id"], "actions": [{"character": "ming", "kind": "pass"}]})
        self.assertEqual(continued["result"]["reason"], "resolution")
        resolved = self.call("coc_context_play", {"operation": "resolve", "target_beat_id": first["result"]["beat_id"], "resolution": {"outcomes": {"hong": "避开攻击", "ming": "明确放弃行动"}}})
        self.assertEqual(resolved["result"]["status"], "resolved")
        self.assertEqual(self.store.load_active().timeline["tick"], 1)

    def test_ineligible_character_is_excluded_from_global_wait(self):
        self.state(locations={"ming": "a.md", "hong": "b.md"}, phases={"b.md": "combat"}, eligibility={"ming": {"can_act": False, "reason": "昏迷"}})
        result = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "hong", "kind": "act", "intent": "后退"}], "resolution": {"outcomes": {"hong": "后退"}}})
        self.assertEqual(result["result"]["status"], "resolved")

    def test_save_resume_preserves_pending_check_and_v4(self):
        self.start()
        check = {"id": "spot", "kind": "ability", "ability": "侦查", "target": 45, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "找刻痕", "stakes": {"success": "发现", "failure": "只见布局"}}
        pending = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "检查"}], "checks": [check]})
        rolled = pending["result"]["checks"]["spot"]
        saved = self.call("coc_context_session", {"operation": "save", "label": "pending", "close": True})
        save_id = saved["result"]["id"]
        resumed = self.call("coc_context_session", {"operation": "resume", "save_id": save_id})
        self.assertEqual(resumed["result"]["next_step"], "narrate_resume")
        state = self.store.load_active()
        self.assertEqual(state.schema_version, 4)
        self.assertEqual(state.pending_beats[pending["result"]["beat_id"]]["checks"]["spot"], rolled)

    def test_route_never_loads_ad_hoc_verification_note(self):
        self.start()
        messages = [{"role": "user", "content": "调查"}]
        assembled = self.engine.select_context(messages, conversation_messages=messages)
        text = "\n".join(str(message.get("content", "")) for message in assembled)
        self.assertNotIn("MUST_NOT_LOAD", text)
        self.assertNotIn("核对笔记.md", self.engine.get_status()["sources"])

    def test_rules_are_explicit_not_keyword_matched(self):
        state = self.start()
        self.assertNotIn("sanity", select_rule_bundles(state))
        self.engine.select_context([{"role": "user", "content": "理智、治疗、战斗"}], conversation_messages=[])
        self.assertNotIn("05-理智与疯狂.md", self.engine.get_status()["sources"])

    def test_turn_contract_uses_next_call_and_stops_after_resolution(self):
        catalog_tool = {"role": "tool", "name": "coc_context_catalog", "content": json.dumps({"ok": True, "result": {"modules": []}})}
        catalog = current_turn_contract([{"role": "user", "content": "开始"}, catalog_tool], "开始", lifecycle="idle")
        self.assertEqual(catalog["mode"], "show_catalog")
        self.assertFalse(catalog["tool_calls_allowed"])
        resolved_tool = {"role": "tool", "name": "coc_context_play", "content": json.dumps({"ok": True, "result": {"status": "resolved", "narration_packet": {"outcomes": {"ming": "完成"}}}})}
        resolved = current_turn_contract([{"role": "user", "content": "行动"}, resolved_tool], "行动")
        self.assertEqual(resolved["mode"], "narrate_committed")
        self.assertFalse(resolved["tool_calls_allowed"])

        next_call = {"tool": "coc_context_play", "operation": "resolve", "arguments": {"operation": "resolve", "target_beat_id": "beat-1"}, "resolution_contract": {"position_updates": {"forbidden_for": ["ming"]}}}
        pending_tool = {"role": "tool", "name": "coc_context_play", "content": json.dumps({"ok": True, "result": {"status": "needs_resolution", "reason": "context", "beat_id": "beat-1", "next_call": next_call}})}
        pending = current_turn_contract([{"role": "user", "content": "前往灯塔"}, pending_tool], "前往灯塔")
        self.assertEqual(pending["next_call"], next_call)

        repair_tool = {"role": "tool", "name": "coc_context_play", "content": json.dumps({"ok": False, "error": "bad position", "repair": next_call})}
        repair = current_turn_contract([{"role": "user", "content": "前往灯塔"}, repair_tool], "前往灯塔")
        self.assertEqual(repair["repair"], next_call)

    def test_v3_state_is_rejected_without_migration(self):
        path = self.coc / "saves/context_state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema_version": 3}), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.store.load_active()

    def test_schema_snapshot_and_every_example_call_are_current(self):
        snapshot = json.loads((REPO_ROOT / "examples/context-tools.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot, {"schema_version": 1, "tools": get_tool_schemas()})
        schemas = self.schemas()
        examples = json.loads((REPO_ROOT / "examples/context-tool-calls.json").read_text(encoding="utf-8"))["calls"]
        self.assertEqual(len({row["id"] for row in examples}), len(examples))
        for row in examples:
            with self.subTest(row=row["id"]):
                jsonschema.validate(row["arguments"], schemas[row["tool"]])

    def test_every_example_call_can_reach_real_runtime(self):
        chinese_guide = self.coc / "build/guides/雾港来信"
        shutil.copytree(self.guide, chinese_guide)
        manifest = json.loads((chinese_guide / "manifest.json").read_text(encoding="utf-8"))
        manifest.update(id="雾港来信", title="雾港来信")
        (chinese_guide / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        shutil.copyfile(chinese_guide / "a.md", chinese_guide / "01-码头办公室.md")
        shutil.copyfile(chinese_guide / "b.md", chinese_guide / "02-旧灯塔.md")
        for name in ("小明", "小红"):
            shutil.copytree(self.coc / "saves/characters/ming", self.coc / "saves/characters" / name)
        calls = {row["id"]: row for row in json.loads((REPO_ROOT / "examples/context-tool-calls.json").read_text(encoding="utf-8"))["calls"]}

        def example(ident):
            row = calls[ident]
            result = self.call(row["tool"], row["arguments"])
            self.assertTrue(result["ok"], (ident, result))
            return result["result"]

        example("catalog-all")
        for ident in ("setup-select", "setup-begin-character", "setup-update-character", "setup-finalize-character", "setup-start"):
            example(ident)
        self.call("coc_context_session", {"operation": "discard", "confirm": True})

        self.call("coc_context_setup", {"operation": "start", "module": "雾港来信", "characters": ["小明", "小红"]})
        example("play-submit")
        check = example("play-submit-check")
        self.call("coc_context_session", {"operation": "discard", "confirm": True})

        state = ContextState(module="雾港来信", characters=["小明", "小红"], locations={"小明": "a.md", "小红": "a.md"}, scenes={"a.md": {"phase": "combat", "npcs": [], "summary": "", "rules": []}}, pending_beats={"global-1": {"id": "global-1", "mode": "global", "participants": ["小明", "小红"], "scenes": ["a.md"], "declarations": {"小红": {"character": "小红", "kind": "pass"}}, "checks": {}, "causes": [], "rules_needed": [], "context_ready": True}})
        self.store.save(state)
        example("play-continue")

        state.pending_beats = {"beat-example": {"id": "beat-example", "mode": "scoped", "participants": ["小红"], "scenes": ["a.md"], "declarations": {"小红": {"character": "小红", "kind": "act", "intent": "检查"}}, "checks": check["checks"], "causes": [], "rules_needed": [], "context_ready": True}}
        self.store.save(state)
        example("play-resolve")

        state = self.store.load_active()
        state.pending_beats = {"beat-travel": {"id": "beat-travel", "mode": "scoped", "participants": ["小明"], "scenes": ["a.md"], "declarations": {"小明": {"character": "小明", "kind": "travel", "intent": "前往灯塔", "travel": {"to": "02-旧灯塔.md"}}}, "checks": {}, "causes": [], "rules_needed": [], "context_ready": True}}
        self.store.save(state)
        example("play-travel-resolution")

        state = self.store.load_active()
        state.locations["小红"] = "01-码头办公室.md"
        state.scenes["01-码头办公室.md"] = {"phase": "exploration", "npcs": [], "summary": "", "rules": []}
        self.store.save(state)
        example("play-item-acquire")
        saved = example("session-save")
        source = self.store.sessions_dir / saved["id"]
        fixed = self.store.sessions_dir / "save-20260808-120000"
        shutil.copytree(source, fixed)
        manifest = json.loads((fixed / "manifest.json").read_text(encoding="utf-8"))
        manifest["id"] = "save-20260808-120000"
        (fixed / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        example("session-resume")
        example("session-discard")


if __name__ == "__main__":
    unittest.main()
