from __future__ import annotations

import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import jsonschema

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "plugins/context_engine"))

from coc_frame.contracts import get_tool_schemas
from coc_frame.dialogue import current_turn_contract
from coc_frame.engine import CocFrameEngine
from coc_frame.model import ContextState, WorldState
from coc_frame.routing import RULE_FILES, select_rule_bundles
from coc_frame.state_contract import EFFECT_CONTRACTS, EFFECT_KINDS, FIELD_DICTIONARY
from coc_frame.state_store import StateStore


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.repo = Path(self.temp.name) / "repo"; self.coc = self.repo / "coc"
        (self.repo / "SOUL.md").parent.mkdir(parents=True); (self.repo / "SOUL.md").write_text("SOUL", encoding="utf-8")
        for relative, text in (("skills/coc-trpg/SKILL.md", "RUNTIME"), ("skills/coc7e-keeper/SKILL.md", "KEEPER")):
            path = self.repo / relative; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(text, encoding="utf-8")
        for relative in RULE_FILES.values():
            path = self.repo / relative; path.parent.mkdir(parents=True, exist_ok=True); path.write_text("RULE", encoding="utf-8")
        self.guide = self.coc / "build/guides/demo"; self.guide.mkdir(parents=True)
        (self.guide / "manifest.json").write_text(json.dumps({"schema_version": 1, "id": "demo", "title": "Demo", "player_summary": "safe", "entry_scene": "a.md"}), encoding="utf-8")
        (self.guide / "00-总览.md").write_text("OVERVIEW_SECRET", encoding="utf-8")
        for name in ("a.md", "b.md", "c.md"):
            (self.guide / name).write_text(f"# {name}\n\n## 场景描述（玩家可读）\nVISIBLE_{name}\n\n## 关键线索\nSECRET_{name}\n\n## 守秘人隐藏信息\nHIDDEN_{name}\n", encoding="utf-8")
        (self.guide / "核对笔记.md").write_text("MUST_NOT_LOAD", encoding="utf-8")
        for name in ("ming", "hong", "arthur"):
            card = self.coc / "saves/characters" / name; card.mkdir(parents=True)
            (card / "core.md").write_text(name, encoding="utf-8")
            (card / "state.json").write_text(json.dumps({"schema_version": 5, "stats": {"hp": 10, "san": 50, "mp": 10, "luck": 40}, "conditions": [], "notes": []}), encoding="utf-8")
        self.store = StateStore(self.coc); self.engine = CocFrameEngine(self.coc); self.engine.on_session_start("chat")

    def tearDown(self): self.temp.cleanup()
    def call(self, name, args): return json.loads(self.engine.handle_tool_call(name, args))
    def call_with_messages(self, name, args, messages): return json.loads(self.engine.handle_tool_call(name, args, messages=messages))

    def start(self, characters=("ming",)):
        result = self.call("coc_context_setup", {"operation": "start", "module": "demo", "characters": list(characters)})
        self.assertTrue(result["ok"], result); return self.store.load_active()

    def active_state(self, *, scenes: dict[str, str], eligibility: dict | None = None):
        characters = list(scenes)
        world = WorldState(
            module_id="demo", characters=characters,
            character_whereabouts={name: {"status": "at_scene", "scene_id": scene, "position_note": "入口"} for name, scene in scenes.items()},
            scene_records={scene: {"status": "active", "phase": "combat" if scene == "combat.md" else "exploration", "npc_ids": [], "summary": "", "rule_bundle_ids": []} for scene in set(scenes.values())},
            action_eligibility=eligibility or {},
        )
        for scene in set(scenes.values()):
            if not (self.guide / scene).exists(): (self.guide / scene).write_text(scene, encoding="utf-8")
        state = ContextState(state_version=1, lifecycle_state="active", world=world); self.store.save(state); return state

    def submit(self, actions, **extra):
        if "checks" in extra:
            normalized = []
            for check in extra["checks"]:
                check = deepcopy_json(check)
                if check.get("kind") == "ability":
                    check.setdefault("difficulty", "normal")
                    basis = check.get("adjudication_basis")
                    if not isinstance(basis, dict):
                        basis = {
                            "ability_reason": str(basis or "该测试能力直接回答单一测试问题"),
                            "difficulty_reason": str(basis or "测试场景给出了支持该难度的具体阻力"),
                        }
                    if (check.get("bonus") or check.get("penalty")) and "modifier_reason" not in basis:
                        basis["modifier_reason"] = "测试工具或环境提供本次临时修正"
                    check["adjudication_basis"] = basis
                normalized.append(check)
            extra["checks"] = normalized
        result = self.call("coc_context_play", {"operation": "submit", "actions": actions, **extra})
        self.assertTrue(result["ok"], result); return result["result"]

    def resolution_answers(self, ready, outcomes, effects=None):
        args = deepcopy_json(ready["next_call"]["arguments"])
        form = ready["next_call"]["resolution_form"]
        final_outcomes = {**outcomes}
        for character, rows in form.get("locked_check_results", {}).items():
            locked = "；".join(row["text"] for row in rows)
            current = str(final_outcomes.get(character, "")).strip()
            if any(row["text"] not in current for row in rows):
                final_outcomes[character] = f"{current}；{locked}" if current else locked
        final_effects = deepcopy_json(form.get("answer_template", {}).get("effects", []))
        for effect in effects or []:
            if effect not in final_effects: final_effects.append(deepcopy_json(effect))
        state = self.store.load_active(); gate = state.world.pending_action_gates[ready["gate_id"]]
        groups = {}
        for character in form["required_outcomes_for"]:
            where = deepcopy_json(state.world.character_whereabouts[character])
            change = next((row for row in final_effects if row.get("kind") == "whereabouts_change" and row.get("character") == character), None)
            if change:
                if change["status"] in {"arrived", "repositioned"}:
                    where = {"status": "at_scene", "scene_id": change["scene_id"]}
                elif change["status"] == "blocked":
                    if where["status"] == "traveling": where = {"status": "at_scene", "scene_id": where["origin_scene_id"]}
                elif change["status"] == "traveling":
                    origin = where["origin_scene_id"] if where["status"] == "traveling" else where["scene_id"]
                    where = {"status": "traveling", "origin_scene_id": origin, "destination_scene_id": change["destination_scene_id"]}
            scope = ({"kind": "scene", "scene_id": where["scene_id"]} if where["status"] == "at_scene" else {"kind": "transit", "origin_scene_id": where["origin_scene_id"], "destination_scene_id": where["destination_scene_id"]})
            key = json.dumps(scope, ensure_ascii=False, sort_keys=True)
            block = groups.setdefault(key, {"scope": scope, "characters": []})
            block["characters"].append(character)
        args["answers"] = {"action_outcomes": final_outcomes, "effects": final_effects, "narration": {"blocks": list(groups.values()), "closing_mode": "ask_actions"}}
        return args

    def resolve(self, ready, outcomes, effects=None):
        args = self.resolution_answers(ready, outcomes, effects)
        result = self.call("coc_context_play", args); self.assertTrue(result["ok"], result); return result["result"]


def deepcopy_json(value): return json.loads(json.dumps(value, ensure_ascii=False))


class ContextV5Tests(Fixture):
    def schemas(self): return {item["name"]: item["parameters"] for item in get_tool_schemas()}

    def test_exactly_four_deepseek_compatible_schemas(self):
        tools = get_tool_schemas(); self.assertEqual([row["name"] for row in tools], ["coc_context_catalog", "coc_context_setup", "coc_context_play", "coc_context_session"])
        for tool in tools:
            self.assertEqual(tool["parameters"]["type"], "object"); self.assertIs(tool["parameters"]["additionalProperties"], False); jsonschema.Draft202012Validator.check_schema(tool["parameters"])
        def property_names(value):
            if isinstance(value, dict):
                return set(value.get("properties", {})) | set().union(*(property_names(item) for item in value.values()), set())
            if isinstance(value, list): return set().union(*(property_names(item) for item in value), set())
            return set()
        names = property_names(self.schemas()["coc_context_play"])
        for obsolete in ("target_beat_id", "resolution", "participants", "moves", "travel_results"): self.assertNotIn(obsolete, names)

    def test_public_play_operations_are_mutually_exclusive(self):
        schema = self.schemas()["coc_context_play"]
        valid = [
            {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "观察"}]},
            {"operation": "continue", "gate_id": "gate-1", "actions": [{"character": "hong", "kind": "pass"}]},
            {"operation": "resolve", "form_id": "form-1", "state_version": 2, "form_hash": "hash-1", "answers": {"action_outcomes": {"ming": "完成"}, "effects": [], "narration": {"blocks": [{"scope": {"kind": "scene", "scene_id": "a.md"}, "characters": ["ming"]}], "closing_mode": "ask_actions"}}},
        ]
        for row in valid: jsonschema.validate(row, schema)
        with self.assertRaises(jsonschema.ValidationError): jsonschema.validate({**valid[0], "answers": {}}, schema)

    def test_optional_play_arrays_are_omitted_and_receive_exact_repair_when_empty(self):
        self.start(); before = self.store.load_state().to_dict()
        bad = {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "观察"}], "checks": [], "events": [], "rules_needed": [], "effect_commitments": []}
        rejected = self.call("coc_context_play", bad)
        self.assertFalse(rejected["ok"]); self.assertIn("可选字段为空时必须省略", rejected["error"])
        self.assertEqual(rejected["repair"]["arguments"], {"operation": "submit", "actions": bad["actions"]})
        self.assertEqual(self.store.load_state().to_dict(), before)
        repaired = self.call(rejected["repair"]["tool"], rejected["repair"]["arguments"])
        self.assertTrue(repaired["ok"], repaired)

    def test_complete_call_nested_inside_operation_is_normalized_and_executed_once(self):
        self.start()
        valid = {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "观察"}]}
        result = self.call("coc_context_play", {"operation": valid})
        self.assertTrue(result["ok"], result); self.assertEqual(result["result"]["status"], "ready_to_resolve")
        gates = self.store.load_active().world.pending_action_gates
        self.assertEqual(len(gates), 1); self.assertEqual(next(iter(gates.values()))["actions_by_character"]["ming"]["intent"], "观察")

    def test_invalid_nested_operation_remains_rejected_without_state_change(self):
        self.start(); before = self.store.load_state().to_dict()
        result = self.call("coc_context_play", {"operation": {"operation": "submit"}})
        self.assertFalse(result["ok"]); self.assertEqual(self.store.load_state().to_dict(), before)
        self.assertNotIn("repair", result)

    def test_valid_nested_setup_and_session_are_also_normalized(self):
        started = self.call("coc_context_setup", {"operation": {"operation": "start", "module": "demo", "characters": ["ming"]}})
        self.assertTrue(started["ok"], started); self.assertEqual(self.store.load_state().lifecycle_state, "active")
        saved = self.call("coc_context_session", {"operation": {"operation": "save", "label": "nested-shape", "close": False}})
        self.assertTrue(saved["ok"], saved); self.assertEqual(saved["result"]["next_step"], "session_complete")

    def test_ability_check_requires_explicit_difficulty_and_basis(self):
        schema = self.schemas()["coc_context_play"]
        check = {"id": "spot", "kind": "ability", "ability": "侦查", "target": 45, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "寻找划痕", "stakes": {"success": "发现划痕", "failure": "没有发现划痕"}}
        call = {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "检查墙面"}], "checks": [check]}
        with self.assertRaises(jsonschema.ValidationError): jsonschema.validate(call, schema)
        check.update(difficulty="normal", adjudication_basis={"ability_reason": "侦查直接回答能否发现划痕", "difficulty_reason": "墙面光线充足且划痕没有被遮挡"})
        jsonschema.validate(call, schema)

    def test_check_basis_requires_modifier_reason_exactly_when_modified(self):
        schema = self.schemas()["coc_context_play"]
        base = {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "检查墙面"}], "checks": [{"id": "spot", "kind": "ability", "ability": "侦查", "target": 45, "difficulty": "normal", "adjudication_basis": {"ability_reason": "侦查直接回答能否发现划痕", "difficulty_reason": "划痕位于照明充足的裸露墙面"}, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "寻找划痕", "stakes": {"success": "发现划痕", "failure": "没有发现划痕"}}]}
        jsonschema.validate(base, schema)
        modified = deepcopy_json(base); modified["checks"][0]["bonus"] = 1
        with self.assertRaises(jsonschema.ValidationError): jsonschema.validate(modified, schema)
        modified["checks"][0]["adjudication_basis"]["modifier_reason"] = "放大镜提供一次临时奖励骰"
        jsonschema.validate(modified, schema)
        unmodified = deepcopy_json(base); unmodified["checks"][0]["adjudication_basis"]["modifier_reason"] = "没有实际修正"
        with self.assertRaises(jsonschema.ValidationError): jsonschema.validate(unmodified, schema)

    def test_continue_empty_checks_gets_repair_without_changing_the_gate(self):
        self.active_state(scenes={"ming": "combat.md", "hong": "combat.md"})
        waiting = self.submit([{"character": "hong", "kind": "pass"}]); before = self.store.load_state().to_dict()
        bad = {"operation": "continue", "gate_id": waiting["gate_id"], "actions": [{"character": "ming", "kind": "pass"}], "checks": []}
        rejected = self.call("coc_context_play", bad)
        self.assertFalse(rejected["ok"]); self.assertEqual(self.store.load_state().to_dict(), before)
        self.assertEqual(rejected["repair"]["arguments"], {"operation": "continue", "gate_id": waiting["gate_id"], "actions": bad["actions"]})
        repaired = self.call(rejected["repair"]["tool"], rejected["repair"]["arguments"])
        self.assertTrue(repaired["ok"], repaired); self.assertEqual(repaired["result"]["status"], "ready_to_resolve")

    def test_optional_array_descriptions_explain_omission_and_resolve_effects_exception(self):
        play = self.schemas()["coc_context_play"]
        submit = next(row for row in play["oneOf"] if row["properties"]["operation"].get("enum") == ["submit"])
        for name in ("checks", "events", "rules_needed", "effect_commitments"):
            self.assertIn("完全省略", submit["properties"][name]["description"])
            self.assertIn("不得发送空数组", submit["properties"][name]["description"])
        self.assertIn("required_effect_slots", submit["properties"]["effect_commitments"]["description"])
        self.assertIn("不得", submit["properties"]["effect_commitments"]["description"])
        resolve = next(row for row in play["oneOf"] if row["properties"]["operation"].get("enum") == ["resolve"])
        self.assertIn("只有模板本身为空且没有其他状态变化时发送 []", resolve["properties"]["answers"]["properties"]["effects"]["description"])

    def test_every_effect_field_has_shared_semantic_help(self):
        play = self.schemas()["coc_context_play"]
        resolve_branch = next(row for row in play["oneOf"] if row["properties"]["operation"].get("enum") == ["resolve"])
        branches = resolve_branch["properties"]["answers"]["properties"]["effects"]["items"]["oneOf"]
        for branch in branches:
            kind = branch["properties"]["kind"]["enum"][0]; self.assertIn(kind, EFFECT_CONTRACTS)
            for name, schema in branch["properties"].items():
                self.assertIn(name, EFFECT_CONTRACTS[kind]["fields"]); self.assertTrue(schema.get("description"))

    def test_lifecycle_is_single_state_document(self):
        self.assertEqual(self.store.load_state().lifecycle_state, "idle")
        selected = self.call("coc_context_setup", {"operation": "select", "module": "demo", "characters": ["ming"]})
        self.assertEqual(selected["result"]["lifecycle_state"], "preparing"); self.assertFalse((self.coc / "saves/preparation_state.json").exists())
        started = self.call("coc_context_setup", {"operation": "start"}); self.assertEqual(started["result"]["lifecycle_state"], "active")
        discarded = self.call("coc_context_session", {"operation": "discard", "confirm": True}); self.assertEqual(discarded["result"]["lifecycle_state"], "idle")

    def test_character_creation_lifecycle_and_no_overwrite(self):
        self.assertTrue(self.call("coc_context_setup", {"operation": "select", "module": "demo"})["ok"])
        self.assertTrue(self.call("coc_context_setup", {"operation": "begin_character"})["ok"])
        self.assertTrue(self.call("coc_context_setup", {"operation": "update_character", "patch": {"name": "newpc", "occupation": "记者"}})["ok"])
        incomplete_start = self.call("coc_context_setup", {"operation": "start"}); self.assertFalse(incomplete_start["ok"])
        character = {"name": "newpc", "occupation": "记者", "attributes": {"STR": 50, "CON": 50, "SIZ": 50, "DEX": 60, "APP": 50, "INT": 70, "POW": 60, "EDU": 70}, "luck": 55, "skills": {"侦查": 60}, "background": {"理念": "记录真相", "重要之人": "编辑"}, "equipment": ["笔记本"]}
        created = self.call("coc_context_setup", {"operation": "finalize_character", "character": character, "add_to_session": True}); self.assertTrue(created["ok"], created)
        started = self.call("coc_context_setup", {"operation": "start"}); self.assertTrue(started["ok"], started); self.assertEqual(started["result"]["next_step"], "narrate_opening")
        self.call("coc_context_session", {"operation": "discard", "confirm": True})
        self.call("coc_context_setup", {"operation": "begin_character"})
        duplicate = self.call("coc_context_setup", {"operation": "finalize_character", "character": character, "add_to_session": True}); self.assertFalse(duplicate["ok"]); self.assertIn("already exists", duplicate["error"])

    def test_lifecycle_rejects_tools_from_wrong_phase(self):
        self.start()
        self.assertFalse(self.call("coc_context_catalog", {"kinds": ["modules"]})["ok"])
        self.assertFalse(self.call("coc_context_setup", {"operation": "select", "module": "demo"})["ok"])
        self.call("coc_context_session", {"operation": "discard", "confirm": True})
        self.assertFalse(self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "观察"}]})["ok"])

    def test_field_names_are_unique_and_dictionary_is_complete_for_top_level(self):
        documented = {row["field"] for row in FIELD_DICTIONARY}
        expected = {"schema_version", "state_version", "lifecycle_state", "setup", "world", "event_cursor"}
        self.assertTrue(expected <= documented)
        for name in ("locations", "positions", "transits", "pending_beats", "recent_beats", "knowledge", "character_states", "timeline"):
            self.assertNotIn(name, {field.split(".")[-1] for field in documented})
        self.assertEqual(len(documented), len(FIELD_DICTIONARY))
        required_metadata = {"meaning", "data_type", "allowed_values", "written_by", "model_writable", "null_and_missing", "boundary", "invariant", "example", "common_error"}
        for row in FIELD_DICTIONARY: self.assertTrue(required_metadata <= set(row), row["field"])

    def test_every_game_action_uses_submit_then_form_then_resolve(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "查看桌面"}])
        self.assertEqual(ready["status"], "ready_to_resolve"); self.assertEqual(ready["next_call"]["operation"], "resolve")
        result = self.resolve(ready, {"ming": "看见登记簿"})
        self.assertEqual(result["status"], "resolved"); state = self.store.load_active(); self.assertEqual(state.event_cursor, 1); self.assertEqual(state.world.pending_action_gates, {})
        self.assertTrue((self.coc / "saves/events.jsonl").is_file())

    def test_stale_form_is_rejected_without_state_change(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "查看"}]); before = self.store.load_state().to_dict()
        args = self.resolution_answers(ready, {"ming": "完成"}); args["state_version"] -= 1
        result = self.call("coc_context_play", args); self.assertFalse(result["ok"]); self.assertIn("repair", result); self.assertEqual(self.store.load_state().to_dict(), before)

    def test_form_hash_is_required_and_checked_without_state_change(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "查看"}]); before = self.store.load_state().to_dict()
        args = self.resolution_answers(ready, {"ming": "完成"}); args["form_hash"] = "wrong-hash"
        result = self.call("coc_context_play", args); self.assertFalse(result["ok"]); self.assertIn("hash", result["error"]); self.assertEqual(self.store.load_state().to_dict(), before)

    def test_check_is_rolled_once_and_visible_line_is_committed(self):
        self.start(); check = {"id": "spot", "kind": "ability", "ability": "侦查", "target": 45, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "寻找刻痕", "stakes": {"success": "发现刻痕", "failure": "只看到明显布局"}}
        ready = self.submit([{"character": "ming", "kind": "act", "intent": "检查墙壁"}], checks=[check]); rolled = ready["checks"]["spot"]
        result = self.resolve(ready, {"ming": "按冻结骰点完成检查"}); self.assertEqual(result["narration_packet"]["checks"]["spot"], rolled); self.assertTrue(result["narration_packet"]["required_display_lines"])
        ledger = self.store._read_events(); self.assertEqual(ledger[0]["gate"]["checks_by_id"]["spot"], rolled)

    def test_frozen_check_outcome_is_locked_and_opposite_result_is_rejected_atomically(self):
        self.start(); check = {"id": "lock", "kind": "ability", "ability": "机械维修", "target": 70, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "判断 ming 能否打开门锁", "stakes": {"success": "ming 打开门锁", "failure": "门锁没有打开"}}
        with patch("coc_frame.state_store.random.randint", return_value=69):
            ready = self.submit([{"character": "ming", "kind": "act", "intent": "尝试撬开门锁"}], checks=[check])
        form = ready["next_call"]["resolution_form"]
        self.assertEqual(form["form_contract_version"], 8); self.assertEqual(form["locked_check_results"], {"ming": [{"check_id": "lock", "text": "ming 打开门锁"}]})
        self.assertEqual(ready["next_call"]["arguments"]["answers"]["action_outcomes"]["ming"], "ming 打开门锁")
        before = self.store.load_state().to_dict(); bad = deepcopy_json(ready["next_call"]["arguments"]); bad["answers"]["action_outcomes"]["ming"] = "门锁没有打开"
        rejected = self.call("coc_context_play", bad); self.assertFalse(rejected["ok"]); self.assertIn("locked", rejected["error"]); self.assertEqual(self.store.load_state().to_dict(), before)
        resolved = self.call("coc_context_play", ready["next_call"]["arguments"]); self.assertTrue(resolved["ok"], resolved)
        self.assertEqual(resolved["result"]["narration_packet"]["action_outcomes"]["ming"], "ming 打开门锁")

    def test_composite_action_outcome_keeps_deterministic_part_and_locked_check_result(self):
        self.start(); check = {"id": "identify", "kind": "ability", "ability": "机械维修", "target": 40, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "辨认钥匙用途", "stakes": {"success": "ming 辨认出钥匙属于旧式门锁", "failure": "ming 无法判断钥匙对应何种锁具"}}
        with patch("coc_frame.state_store.random.randint", return_value=80):
            ready = self.submit([{"character": "ming", "kind": "act", "intent": "拿起钥匙并辨认用途"}], checks=[check])
        complete = "ming 拿起钥匙；ming 无法判断钥匙对应何种锁具"
        resolved = self.resolve(ready, {"ming": complete})
        self.assertEqual(resolved["narration_packet"]["action_outcomes"]["ming"], complete)
        before = self.store.load_state().to_dict()
        self.assertIn("ming 拿起钥匙", resolved["delivery_text"])

    def test_effect_commitments_lock_pickup_and_selected_stake_effects(self):
        self.start(("ming", "hong"))
        state = self.store.load_active(); state.world.character_whereabouts["hong"]["position_note"] = "塔外入口"; self.store.save(state)
        check = {"id": "hong-pry", "kind": "ability", "ability": "STR", "target": 75, "dice": "1d100", "actors": ["hong"], "trigger": "declared", "purpose": "判断 hong 能否用撬棍强行撬开厚门", "stakes": {"success": "hong 撬开厚门，锁具损坏且无法正常闭合", "failure": "厚门没有打开"}}
        pickup = {"kind": "item_placement_change", "operation": "place", "item_id": "blue-wax-key", "label": "蓝蜡铜钥匙", "holder": {"type": "character", "id": "ming"}}
        door_fact = {"kind": "world_fact_change", "operation": "upsert", "fact_id": "tower-door-state", "statement": "旧灯塔入口厚门已经打开，锁具损坏且无法正常闭合", "disclosure": {"scope": "characters", "character_ids": ["hong"]}, "subject_refs": []}
        commitments = [
            {"trigger": {"kind": "action", "character": "ming"}, "effect": pickup},
            {"trigger": {"kind": "check_stake", "check_id": "hong-pry", "stake": "success"}, "effect": door_fact},
        ]
        with patch("coc_frame.state_store.random.randint", return_value=23):
            ready = self.submit([{"character": "ming", "kind": "act", "intent": "拿起钥匙"}, {"character": "hong", "kind": "act", "intent": "用撬棍撬门"}], checks=[check], effect_commitments=commitments)
        form = ready["next_call"]["resolution_form"]
        self.assertEqual(form["locked_effects"], [pickup, door_fact])
        self.assertEqual(ready["next_call"]["arguments"]["answers"]["effects"], [pickup, door_fact])
        args = self.resolution_answers(ready, {"ming": "ming 拿起蓝蜡铜钥匙", "hong": "hong 撬开厚门，锁具损坏且无法正常闭合"})
        args["answers"]["effects"] = []  # engine restores every locked effect deterministically
        args["answers"]["narration"]["blocks"][0]["lead_in"] = "潮湿的风从门缝涌入。"
        resolved = self.call("coc_context_play", args); self.assertTrue(resolved["ok"], resolved)
        world = self.store.load_active().world
        self.assertEqual(world.item_placements["blue-wax-key"]["holder"], {"type": "character", "id": "ming"})
        self.assertIn("tower-door-state", world.world_facts)
        self.assertEqual(world.character_whereabouts["hong"]["position_note"], "塔外入口")
        self.assertIn("hong 撬开厚门，锁具损坏且无法正常闭合", resolved["result"]["delivery_text"])
        self.assertEqual(resolved["result"]["delivery_text"].count("hong 撬开厚门，锁具损坏且无法正常闭合"), 1)

    def test_unselected_stake_effect_is_not_locked_or_applied(self):
        self.start(); check = {"id": "pry", "kind": "ability", "ability": "STR", "target": 40, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "撬门", "stakes": {"success": "门打开", "failure": "门没有打开"}}
        effect = {"kind": "world_fact_change", "operation": "upsert", "fact_id": "door-open", "statement": "门已经打开", "disclosure": {"scope": "characters", "character_ids": ["ming"]}, "subject_refs": []}
        with patch("coc_frame.state_store.random.randint", return_value=80):
            ready = self.submit([{"character": "ming", "kind": "act", "intent": "撬门"}], checks=[check], effect_commitments=[{"trigger": {"kind": "check_stake", "check_id": "pry", "stake": "success"}, "effect": effect}])
        self.assertEqual(ready["next_call"]["resolution_form"]["locked_effects"], [])
        self.resolve(ready, {"ming": "门没有打开"}); self.assertNotIn("door-open", self.store.load_active().world.world_facts)

    def test_resolution_repair_preserves_submitted_effects_and_engine_locks(self):
        self.start(); pickup = {"kind": "item_placement_change", "operation": "place", "item_id": "key", "label": "钥匙", "holder": {"type": "character", "id": "ming"}}
        ready = self.submit([{"character": "ming", "kind": "act", "intent": "拿起钥匙"}], effect_commitments=[{"trigger": {"kind": "action", "character": "ming"}, "effect": pickup}])
        extra = {"kind": "character_belief_change", "operation": "upsert", "character": "ming", "belief_id": "old-key", "statement": "钥匙很旧", "stance": "believes"}
        bad = self.resolution_answers(ready, {"ming": "ming 拿起钥匙"}, [extra])
        bad["answers"]["narration"]["blocks"][0]["scope"]["scene_id"] = "b.md"
        rejected = self.call("coc_context_play", bad); self.assertFalse(rejected["ok"]); self.assertIn("repair", rejected)
        repaired_effects = rejected["repair"]["arguments"]["answers"]["effects"]
        self.assertIn(pickup, repaired_effects); self.assertIn(extra, repaired_effects)

    def test_effect_commitment_cannot_reference_missing_action_or_check(self):
        self.start(); before = self.store.load_state().to_dict()
        effect = {"kind": "world_fact_change", "operation": "upsert", "fact_id": "x", "statement": "x", "disclosure": {"scope": "keeper_only"}}
        bad = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "观察"}], "effect_commitments": [{"trigger": {"kind": "check_stake", "check_id": "missing", "stake": "success"}, "effect": effect}]})
        self.assertFalse(bad["ok"]); self.assertEqual(self.store.load_state().to_dict(), before)

    def test_invalid_commitment_is_rejected_before_dice_and_locked_target_cannot_be_rewritten(self):
        self.start(("ming", "hong")); check = {"id": "spot", "kind": "ability", "ability": "侦查", "target": 60, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "寻找痕迹", "stakes": {"success": "发现痕迹", "failure": "没有发现痕迹"}}
        effect = {"kind": "world_fact_change", "operation": "upsert", "fact_id": "trace", "statement": "发现痕迹", "disclosure": {"scope": "characters", "character_ids": ["ming"]}}
        with patch("coc_frame.state_store.random.randint") as roller:
            bad = self.call("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "调查"}], "checks": [{**check, "difficulty": "normal", "adjudication_basis": {"ability_reason": "侦查直接回答能否发现痕迹", "difficulty_reason": "痕迹处于裸露表面"}}], "effect_commitments": [{"trigger": {"kind": "check_stake", "check_id": "spot", "stake": "fumble"}, "effect": effect}]})
        self.assertFalse(bad["ok"]); roller.assert_not_called()

        pickup = {"kind": "item_placement_change", "operation": "place", "item_id": "key", "label": "钥匙", "holder": {"type": "character", "id": "ming"}}
        ready = self.submit([{"character": "ming", "kind": "act", "intent": "拿起钥匙"}], effect_commitments=[{"trigger": {"kind": "action", "character": "ming"}, "effect": pickup}])
        rewrite = {"kind": "item_placement_change", "operation": "transfer", "item_id": "key", "holder": {"type": "character", "id": "hong"}}
        args = self.resolution_answers(ready, {"ming": "ming 拿起钥匙"}, [rewrite]); before = self.store.load_state().to_dict()
        rejected = self.call("coc_context_play", args); self.assertFalse(rejected["ok"]); self.assertIn("locked_effect", rejected["error"]); self.assertEqual(self.store.load_state().to_dict(), before)

    def test_visible_check_line_localizes_declared_difficulty(self):
        self.start(); check = {"id": "hard", "kind": "ability", "ability": "侦查", "target": 60, "difficulty": "hard", "adjudication_basis": "细微痕迹需要困难难度侦查", "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "寻找细微痕迹", "stakes": {"success": "ming 发现痕迹", "failure": "ming 未发现痕迹"}}
        ready = self.submit([{"character": "ming", "kind": "act", "intent": "检查墙面"}], checks=[check]); resolved = self.resolve(ready, {"ming": "完成检查"})
        line = resolved["narration_packet"]["required_display_lines"][0]
        self.assertIn("难度 困难", line); self.assertNotIn("难度 hard", line)
        self.assertNotIn("细微痕迹需要困难难度侦查", line)

    def test_visible_check_line_preserves_and_explains_bonus_die(self):
        self.start(); check = {"id": "pry", "kind": "ability", "ability": "STR", "target": 75, "difficulty": "hard", "adjudication_basis": "厚重锈锁属于困难 STR；撬棍提供杠杆，因此获得 1 个奖励骰", "bonus": 1, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "撬开厚门", "stakes": {"success": "ming 撬开厚门", "failure": "厚门没有打开"}}
        with patch("coc_frame.state_store.random.randint", side_effect=[8, 4, 1]):
            ready = self.submit([{"character": "ming", "kind": "act", "intent": "用撬棍撬门"}], checks=[check])
        frozen = ready["checks"]["pry"]
        self.assertEqual(frozen["bonus"], 1); self.assertEqual(frozen["detail"]["candidates"], [48, 18])
        resolved = self.resolve(ready, {"ming": "ming 撬开厚门"})
        line = resolved["narration_packet"]["required_display_lines"][0]
        self.assertIn("奖励骰 1", line); self.assertIn("候选 48/18，取 18", line)

    def test_visible_check_line_distinguishes_intrinsic_success_from_declared_failure(self):
        self.start(); check = {"id": "pry", "kind": "ability", "ability": "STR", "target": 75, "difficulty": "hard", "adjudication_basis": "厚重锈锁属于困难 STR；撬棍提供杠杆，因此获得 1 个奖励骰", "bonus": 1, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "撬开厚门", "stakes": {"success": "ming 撬开厚门", "failure": "厚门没有打开"}}
        with patch("coc_frame.state_store.random.randint", side_effect=[5, 6, 5]):
            ready = self.submit([{"character": "ming", "kind": "act", "intent": "用撬棍撬门"}], checks=[check])
        self.assertEqual(ready["checks"]["pry"]["level"], "success"); self.assertFalse(ready["checks"]["pry"]["passed"])
        resolved = self.resolve(ready, {"ming": "厚门没有打开"})
        line = resolved["narration_packet"]["required_display_lines"][0]
        self.assertIn("未通过困难检定（骰点等级：普通成功）", line)
        self.assertNotRegex(line, r"｜成功$")

    def test_fumble_stake_is_optional_and_unknown_stake_fields_are_rejected(self):
        schema = self.schemas()["coc_context_play"]
        base = {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "撬锁"}]}
        check = {"id": "lock", "kind": "ability", "ability": "机械维修", "target": 70, "difficulty": "normal", "adjudication_basis": {"ability_reason": "机械维修可直接处理锁具机构", "difficulty_reason": "该锁具结构完整且没有额外防护"}, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "撬开门锁", "stakes": {"success": "打开", "failure": "未打开", "fumble": "工具卡死"}}
        jsonschema.validate({**base, "checks": [check]}, schema)
        invalid = deepcopy_json(check); invalid["stakes"]["critical"] = "额外好处"
        with self.assertRaises(jsonschema.ValidationError): jsonschema.validate({**base, "checks": [invalid]}, schema)

    def test_fumble_uses_predeclared_fumble_stake_in_form_and_packet(self):
        self.start(); check = {"id": "lock", "kind": "ability", "ability": "机械维修", "target": 70, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "撬开门锁", "stakes": {"success": "打开", "failure": "未打开", "fumble": "工具卡死"}}
        with patch("coc_frame.state_store.random.randint", return_value=100):
            ready = self.submit([{"character": "ming", "kind": "act", "intent": "撬锁"}], checks=[check])
        applicable = ready["next_call"]["resolution_form"]["applicable_stake_by_check"]["lock"]
        self.assertEqual(applicable, {"result_level": "fumble", "passed_declared_difficulty": False, "source": "fumble", "text": "工具卡死"})
        self.assertEqual(ready["next_call"]["resolution_form"]["locked_check_results"], {"ming": [{"check_id": "lock", "text": "工具卡死"}]})
        resolved = self.resolve(ready, {"ming": "工具卡死在锁芯中"})
        self.assertEqual(resolved["narration_packet"]["applicable_stake_by_check"]["lock"], applicable)
        self.assertIn("大失败", resolved["narration_packet"]["required_display_lines"][0])

    def test_fumble_without_specific_stake_falls_back_to_failure(self):
        self.start(); check = {"id": "lock", "kind": "ability", "ability": "机械维修", "target": 70, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "撬开门锁", "stakes": {"success": "打开", "failure": "未打开"}}
        with patch("coc_frame.state_store.random.randint", return_value=100):
            ready = self.submit([{"character": "ming", "kind": "act", "intent": "撬锁"}], checks=[check])
        applicable = ready["next_call"]["resolution_form"]["applicable_stake_by_check"]["lock"]
        self.assertEqual(applicable["source"], "failure"); self.assertEqual(applicable["text"], "未打开")

    def test_declared_difficulty_not_met_uses_failure_even_on_success_level_roll(self):
        self.start(); check = {"id": "hard", "kind": "ability", "ability": "侦查", "target": 60, "difficulty": "hard", "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "发现极细微痕迹", "stakes": {"success": "发现", "failure": "未发现"}}
        with patch("coc_frame.state_store.random.randint", return_value=40):
            ready = self.submit([{"character": "ming", "kind": "act", "intent": "仔细检查"}], checks=[check])
        frozen = ready["checks"]["hard"]; self.assertEqual(frozen["level"], "success"); self.assertFalse(frozen["passed"])
        self.assertEqual(ready["next_call"]["resolution_form"]["applicable_stake_by_check"]["hard"]["source"], "failure")

    def test_multiple_independent_actions_share_submit_without_fabricated_event(self):
        self.start(("ming", "hong")); ready = self.submit([{"character": "ming", "kind": "act", "intent": "检查钥匙"}, {"character": "hong", "kind": "act", "intent": "检查门锁"}])
        gate = self.store.load_active().world.pending_action_gates[ready["gate_id"]]
        self.assertEqual(set(gate["actions_by_character"]), {"ming", "hong"}); self.assertEqual(gate["events"], [])

    def test_hidden_check_has_no_required_display_line(self):
        self.start(); check = {"id": "hidden", "kind": "effect", "dice": "1d6", "actors": ["ming"], "trigger": "automatic", "purpose": "暗中决定声响", "hidden": True}
        ready = self.submit([{"character": "ming", "kind": "act", "intent": "倾听"}], checks=[check]); result = self.resolve(ready, {"ming": "没有察觉额外信息"})
        self.assertEqual(result["narration_packet"]["checks"], {}); self.assertEqual(result["narration_packet"]["required_display_lines"], [])

    def test_travel_uses_only_character_whereabouts(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "travel", "intent": "前往 B", "travel": {"to": "b.md"}}])
        self.assertEqual(ready["destinations"], ["b.md"]); form = ready["next_call"]["resolution_form"]; self.assertEqual(form["required_whereabouts_for"], ["ming"])
        self.assertEqual(form["answer_template"]["effects"], []); self.assertEqual(len(form["required_effect_slots"][0]["choose_exactly_one"]), 2)
        effect = {"kind": "whereabouts_change", "character": "ming", "status": "arrived", "scene_id": "b.md", "position_note": "B 场景入口外"}
        self.resolve(ready, {"ming": "抵达 B 场景入口"}, [effect]); where = self.store.load_active().world.character_whereabouts["ming"]
        self.assertEqual(where, {"status": "at_scene", "scene_id": "b.md", "position_note": "B 场景入口外"})

    def test_travel_whereabouts_cannot_be_precommitted(self):
        self.start(); before = self.store.load_state().to_dict()
        action = {"character": "ming", "kind": "travel", "intent": "前往 B", "travel": {"to": "b.md"}}
        arrived = {"kind": "whereabouts_change", "character": "ming", "status": "arrived", "scene_id": "b.md", "position_note": "B 场景入口"}
        rejected = self.call("coc_context_play", {"operation": "submit", "actions": [action], "effect_commitments": [{"trigger": {"kind": "action", "character": "ming"}, "effect": arrived}]})
        self.assertFalse(rejected["ok"]); self.assertIn("travel whereabouts cannot be an effect_commitment", rejected["error"])
        self.assertEqual(self.store.load_state().to_dict(), before)
        ready = self.submit([action]); form = ready["next_call"]["resolution_form"]
        self.assertEqual(form["locked_effects"], []); self.assertEqual(len(form["required_effect_slots"]), 1)

    def test_act_can_reposition_within_scene_but_cannot_cross_scene(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "推门进入室内"}])
        effect = {"kind": "whereabouts_change", "character": "ming", "status": "repositioned", "scene_id": "a.md", "position_note": "建筑内部入口"}
        self.resolve(ready, {"ming": "ming 推门进入室内"}, [effect])
        self.assertEqual(self.store.load_active().world.character_whereabouts["ming"], {"status": "at_scene", "scene_id": "a.md", "position_note": "建筑内部入口"})
        ready = self.submit([{"character": "ming", "kind": "act", "intent": "在室内移动"}]); before = self.store.load_state().to_dict()
        bad = deepcopy_json(ready["next_call"]["arguments"]); bad["answers"] = {"action_outcomes": {"ming": "跨场景"}, "effects": [{**effect, "scene_id": "b.md"}]}
        rejected = self.call("coc_context_play", bad); self.assertFalse(rejected["ok"]); self.assertEqual(self.store.load_state().to_dict(), before)

    def test_reposition_rejects_travel_and_pass_actions(self):
        self.start(); travel = self.submit([{"character": "ming", "kind": "travel", "intent": "前往 B", "travel": {"to": "b.md"}}]); before = self.store.load_state().to_dict()
        bad = deepcopy_json(travel["next_call"]["arguments"]); bad["answers"] = {"action_outcomes": {"ming": "移动"}, "effects": [{"kind": "whereabouts_change", "character": "ming", "status": "repositioned", "scene_id": "a.md", "position_note": "门边"}]}
        self.assertFalse(self.call("coc_context_play", bad)["ok"]); self.assertEqual(self.store.load_state().to_dict(), before)

    def test_timed_travel_cannot_arrive_early(self):
        self.active_state(scenes={"ming": "a.md", "hong": "combat.md"})
        first = self.submit([{"character": "ming", "kind": "travel", "intent": "赶往战场", "travel": {"to": "combat.md", "required_ticks": 2}}, {"character": "hong", "kind": "pass"}])
        bad = deepcopy_json(first["next_call"]["arguments"]); bad["answers"] = {"action_outcomes": {"ming": "立即抵达", "hong": "等待"}, "effects": [{"kind": "whereabouts_change", "character": "ming", "status": "arrived", "scene_id": "combat.md", "position_note": "战场"}]}
        self.assertFalse(self.call("coc_context_play", bad)["ok"])
        good = self.resolve(first, {"ming": "继续赶路", "hong": "等待"}, [{"kind": "whereabouts_change", "character": "ming", "status": "traveling", "destination_scene_id": "combat.md", "position_note": "途中"}])
        self.assertEqual(good["status"], "resolved"); self.assertEqual(self.store.load_active().world.global_clock["tick"], 1)

    def test_combat_gate_waits_for_every_eligible_pc(self):
        self.active_state(scenes={"ming": "a.md", "hong": "combat.md"})
        first = self.submit([{"character": "hong", "kind": "act", "intent": "闪避"}]); self.assertEqual(first["status"], "waiting_for"); self.assertEqual(first["waiting_for"], ["ming"])
        continued = self.call("coc_context_play", {"operation": "continue", "gate_id": first["gate_id"], "actions": [{"character": "ming", "kind": "pass"}]})
        self.assertTrue(continued["ok"]); ready = continued["result"]; self.assertEqual(ready["status"], "ready_to_resolve")
        self.resolve(ready, {"hong": "完成闪避", "ming": "明确放弃行动"}); self.assertEqual(self.store.load_active().world.global_clock["tick"], 1)

    def test_one_player_message_owns_only_one_submit_but_may_resolve(self):
        self.start(); messages = [{"role": "user", "content": "ming 检查桌面"}]
        first = self.call_with_messages("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "检查桌面"}]}, messages)
        self.assertTrue(first["ok"], first); self.assertEqual(self.store.load_active().world.dialogue_cursor["committed_turn"], 1)
        before = self.store.load_state().to_dict()
        duplicate = self.call_with_messages("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "又检查墙面"}]}, messages)
        self.assertFalse(duplicate["ok"]); self.assertEqual(duplicate["next_step"], "wait_for_player"); self.assertNotIn("repair", duplicate); self.assertEqual(self.store.load_state().to_dict(), before)
        ready = first["result"]; resolve_args = self.resolution_answers(ready, {"ming": "ming 检查了桌面"})
        resolved = self.call_with_messages("coc_context_play", resolve_args, messages); self.assertTrue(resolved["ok"], resolved)
        later = messages + [{"role": "assistant", "content": resolved["result"]["delivery_text"]}, {"role": "user", "content": "ming 检查墙面"}]
        next_submit = self.call_with_messages("coc_context_play", {"operation": "submit", "actions": [{"character": "ming", "kind": "act", "intent": "检查墙面"}]}, later)
        self.assertTrue(next_submit["ok"], next_submit)

    def test_continue_requires_a_later_real_player_message(self):
        self.active_state(scenes={"ming": "combat.md", "hong": "combat.md"})
        first_messages = [{"role": "user", "content": "hong 闪避"}]
        waiting = self.call_with_messages("coc_context_play", {"operation": "submit", "actions": [{"character": "hong", "kind": "act", "intent": "闪避"}]}, first_messages)["result"]
        same_turn = self.call_with_messages("coc_context_play", {"operation": "continue", "gate_id": waiting["gate_id"], "actions": [{"character": "ming", "kind": "pass"}]}, first_messages)
        self.assertFalse(same_turn["ok"]); self.assertEqual(same_turn["next_step"], "wait_for_player")
        later = first_messages + [{"role": "assistant", "content": "ming 尚未声明"}, {"role": "user", "content": "ming 放弃行动"}]
        continued = self.call_with_messages("coc_context_play", {"operation": "continue", "gate_id": waiting["gate_id"], "actions": [{"character": "ming", "kind": "pass"}]}, later)
        self.assertTrue(continued["ok"], continued); self.assertEqual(continued["result"]["status"], "ready_to_resolve")

    def test_ineligible_pc_is_excluded_and_recovers_at_tick(self):
        self.active_state(scenes={"ming": "a.md", "hong": "combat.md"}, eligibility={"ming": {"can_act": False, "reason": "昏迷", "restore_at_tick": 1}})
        ready = self.submit([{"character": "hong", "kind": "pass"}]); self.assertEqual(ready["status"], "ready_to_resolve")
        self.resolve(ready, {"hong": "等待"}); self.assertTrue(self.store.load_active().world.action_eligibility["ming"]["can_act"])

    def test_world_fact_and_character_belief_are_separate(self):
        self.start(("ming", "hong")); ready = self.submit([{"character": "ming", "kind": "act", "intent": "检查证词"}])
        effects = [
            {"kind": "world_fact_change", "operation": "upsert", "fact_id": "fact-1", "statement": "登记簿缺页", "disclosure": {"scope": "characters", "character_ids": ["ming"]}, "subject_refs": []},
            {"kind": "character_belief_change", "operation": "upsert", "character": "ming", "belief_id": "belief-1", "statement": "管理员撕走了缺页", "stance": "suspects"},
        ]
        self.resolve(ready, {"ming": "发现缺页并形成怀疑"}, effects); world = self.store.load_active().world
        self.assertEqual(world.world_facts["fact-1"]["disclosure"], {"scope": "characters", "character_ids": ["ming"]})
        self.assertIn("belief-1", world.character_beliefs["ming"]); self.assertEqual(world.character_beliefs["hong"], {})

    def test_world_fact_disclosure_is_exact_and_rejects_out_of_form_character(self):
        self.start(("ming", "hong")); ready = self.submit([{"character": "ming", "kind": "act", "intent": "观察门锁"}]); before = self.store.load_state().to_dict()
        bad = {"kind": "world_fact_change", "operation": "upsert", "fact_id": "door-open", "statement": "门已打开", "disclosure": {"scope": "characters", "character_ids": ["hong"]}}
        rejected = self.call("coc_context_play", self.resolution_answers(ready, {"ming": "ming 看见门打开"}, [bad]))
        self.assertFalse(rejected["ok"]); self.assertEqual(self.store.load_state().to_dict(), before)
        good = {**bad, "disclosure": {"scope": "characters", "character_ids": ["ming"]}}
        self.assertTrue(self.call("coc_context_play", self.resolution_answers(ready, {"ming": "ming 看见门打开"}, [good]))["ok"])

    def test_legacy_world_fact_visibility_normalizes_without_changing_schema_version(self):
        state = self.active_state(scenes={"ming": "a.md", "hong": "b.md"})
        state.world.world_facts = {"legacy": {"statement": "旧事实", "subject_refs": [], "visibility": "shared", "source_event_id": "old"}}
        self.store.save(state); loaded = self.store.load_active()
        self.assertEqual(loaded.schema_version, 5)
        self.assertEqual(loaded.world.world_facts["legacy"]["disclosure"], {"scope": "all_characters"})
        self.assertNotIn("visibility", loaded.world.world_facts["legacy"])

    def test_resolution_rejects_unknown_structural_reference_atomically(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "调查"}]); before = self.store.load_state().to_dict()
        effect = {"kind": "world_fact_change", "operation": "upsert", "fact_id": "fact-1", "statement": "发现痕迹", "disclosure": {"scope": "all_characters"}, "subject_refs": [{"type": "item", "id": "never-created"}]}
        args = self.resolution_answers(ready, {"ming": "发现痕迹"}, [effect])
        result = self.call("coc_context_play", args); self.assertFalse(result["ok"]); self.assertEqual(self.store.load_state().to_dict(), before)

    def test_item_placement_is_explicit_and_mechanically_consistent(self):
        self.start(("ming", "hong")); ready = self.submit([{"character": "ming", "kind": "act", "intent": "明确拿起钥匙"}])
        place = {"kind": "item_placement_change", "operation": "place", "item_id": "key-1", "label": "钥匙", "holder": {"type": "character", "id": "ming"}}
        self.resolve(ready, {"ming": "拿起钥匙"}, [place]); self.assertEqual(self.store.load_active().world.item_placements["key-1"]["holder"]["id"], "ming")
        ready = self.submit([{"character": "ming", "kind": "act", "intent": "把钥匙交给 hong"}])
        transfer = {"kind": "item_placement_change", "operation": "transfer", "item_id": "key-1", "holder": {"type": "character", "id": "hong"}}
        self.resolve(ready, {"ming": "把钥匙交给 hong"}, [transfer]); self.assertEqual(self.store.load_active().world.item_placements["key-1"]["holder"]["id"], "hong")
        ready = self.submit([{"character": "hong", "kind": "act", "intent": "使用钥匙"}])
        consume = {"kind": "item_placement_change", "operation": "consume", "item_id": "key-1", "character": "hong"}
        self.resolve(ready, {"hong": "使用钥匙"}, [consume]); self.assertNotIn("key-1", self.store.load_active().world.item_placements)

    def test_save_resume_preserves_action_gate_form_and_ledger(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "检查"}])
        saved = self.call("coc_context_session", {"operation": "save", "label": "pending", "close": True})["result"]
        self.assertEqual(self.store.load_state().lifecycle_state, "idle")
        resumed = self.call("coc_context_session", {"operation": "resume", "save_id": saved["id"]}); self.assertEqual(resumed["result"]["next_step"], "narrate_resume")
        gate_id, gate = next(iter(self.store.load_active().world.pending_action_gates.items())); self.assertEqual(gate["resolution_form"]["form_id"], ready["next_call"]["resolution_form"]["form_id"])
        resumed_call = self.store.pending_next_call(gate_id)
        resumed_ready = {"gate_id": gate_id, "next_call": resumed_call}; resumed_call["arguments"] = self.resolution_answers(resumed_ready, {"ming": "恢复后完成检查"})
        result = self.call("coc_context_play", resumed_call["arguments"]); self.assertTrue(result["ok"], result)

    def test_older_pending_form_is_rebuilt_without_reroll_or_state_mutation(self):
        self.start(); check = {"id": "spot", "kind": "ability", "ability": "侦查", "target": 60, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "寻找一处刻痕", "stakes": {"success": "发现刻痕", "failure": "没有发现刻痕"}}
        with patch("coc_frame.state_store.random.randint", return_value=31):
            ready = self.submit([{"character": "ming", "kind": "act", "intent": "检查墙面"}], checks=[check])
        state = self.store.load_active(); gate_id, gate = next(iter(state.world.pending_action_gates.items())); old_form = deepcopy_json(gate["resolution_form"])
        old_form["form_contract_version"] = 2; old_form.pop("locked_check_results"); old_form.pop("outcome_policy"); old_form["answer_template"].pop("narration", None); old_form["answer_template"]["action_outcomes"]["ming"] = "<填写该角色本次行动的确定结果>"; old_form["form_hash"] = self.store._form_digest(old_form)
        gate["resolution_form"] = old_form; self.store.save(state); before = self.store.load_state().to_dict()
        upgraded = self.store.pending_next_call(gate_id); self.assertEqual(upgraded["resolution_form"]["form_contract_version"], 8); self.assertEqual(upgraded["resolution_form"]["locked_check_results"], {"ming": [{"check_id": "spot", "text": "发现刻痕"}]})
        self.assertEqual(self.store.load_state().to_dict(), before); self.assertEqual(upgraded["resolution_form"]["state_version"], before["state_version"])
        self.assertEqual(self.store.load_active().world.pending_action_gates[gate_id]["checks_by_id"]["spot"]["total"], 31)

    def test_v4_form_is_upgraded_without_reroll_or_snapshot_mutation(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "检查抽屉"}])
        state = self.store.load_active(); gate_id, gate = next(iter(state.world.pending_action_gates.items()))
        old_form = deepcopy_json(gate["resolution_form"]); old_form["form_contract_version"] = 4
        old_form["locked_action_outcomes"] = {}; old_form.pop("locked_check_results"); old_form.pop("outcome_policy")
        old_form["field_help"] = {"world_fact_change": {"statement": "旧版重复字段说明"}}
        old_form["form_hash"] = self.store._form_digest(old_form); gate["resolution_form"] = old_form; self.store.save(state)
        before = self.store.load_state().to_dict(); upgraded = self.store.pending_next_call(gate_id)["resolution_form"]
        self.assertEqual(upgraded["form_contract_version"], 8); self.assertNotIn("field_help", upgraded); self.assertNotIn("locked_action_outcomes", upgraded); self.assertIn("outcome_policy", upgraded)
        self.assertEqual(self.store.load_state().to_dict(), before)

    def test_v6_travel_lock_is_removed_when_form_upgrades_without_state_mutation(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "travel", "intent": "前往 B", "travel": {"to": "b.md"}}])
        state = self.store.load_active(); gate_id, gate = next(iter(state.world.pending_action_gates.items()))
        premature = {"kind": "whereabouts_change", "character": "ming", "status": "arrived", "scene_id": "b.md", "position_note": "B 场景入口"}
        gate["effect_commitments"] = [{"trigger": {"kind": "action", "character": "ming"}, "effect": premature}]
        old_form = deepcopy_json(gate["resolution_form"]); old_form["form_contract_version"] = 6
        old_form["locked_effects"] = [premature]; old_form["answer_template"]["effects"] = [premature]
        old_form["form_hash"] = self.store._form_digest(old_form); gate["resolution_form"] = old_form; self.store.save(state)
        before = self.store.load_state().to_dict(); upgraded = self.store.pending_next_call(gate_id)["resolution_form"]
        self.assertEqual(upgraded["form_contract_version"], 8); self.assertEqual(upgraded["locked_effects"], [])
        self.assertEqual(upgraded["answer_template"]["effects"], []); self.assertEqual(len(upgraded["required_effect_slots"]), 1)
        self.assertEqual(self.store.load_state().to_dict(), before)

    def test_v7_pending_form_upgrades_to_engine_composed_narration_without_reroll(self):
        self.start(); check = {"id": "spot", "kind": "ability", "ability": "侦查", "target": 60, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "寻找刻痕", "stakes": {"success": "ming 发现刻痕", "failure": "ming 没有发现刻痕"}}
        with patch("coc_frame.state_store.random.randint", return_value=31):
            self.submit([{"character": "ming", "kind": "act", "intent": "检查墙面"}], checks=[check])
        state = self.store.load_active(); gate_id, gate = next(iter(state.world.pending_action_gates.items()))
        old_form = deepcopy_json(gate["resolution_form"]); old_form["form_contract_version"] = 7
        old_form["answer_template"]["narration"]["blocks"][0]["text"] = old_form["answer_template"]["action_outcomes"]["ming"]
        old_form["form_hash"] = self.store._form_digest(old_form); gate["resolution_form"] = old_form; self.store.save(state)
        before = self.store.load_state().to_dict(); upgraded = self.store.pending_next_call(gate_id)["resolution_form"]
        self.assertEqual(upgraded["form_contract_version"], 8)
        self.assertEqual(upgraded["locked_check_results"], {"ming": [{"check_id": "spot", "text": "ming 发现刻痕"}]})
        self.assertNotIn("text", upgraded["answer_template"]["narration"]["blocks"][0])
        self.assertEqual(self.store.load_state().to_dict(), before)
        self.assertEqual(self.store.load_active().world.pending_action_gates[gate_id]["checks_by_id"]["spot"]["total"], 31)

    def test_v4_active_state_is_backed_up_and_migrated(self):
        path = self.coc / "saves/context_state.json"; path.parent.mkdir(parents=True, exist_ok=True)
        pending = {"beat-1": {"mode": "free", "participants": ["ming"], "scenes": ["a.md"], "declarations": {"ming": {"character": "ming", "kind": "act", "intent": "观察"}}, "checks": {"old-roll": {"kind": "ability", "dice": "1d100", "expression": "1d100", "total": 31, "actors": ["ming"], "trigger": "declared", "purpose": "观察", "ability": "侦查", "target": 45, "bonus": 1, "level": "success", "passed": True, "stakes": {"success": "发现", "failure": "未发现"}}}, "causes": [], "rules_needed": []}}
        path.write_text(json.dumps({"schema_version": 4, "module": "demo", "characters": ["ming"], "locations": {"ming": "a.md"}, "positions": {"ming": "桌边"}, "scenes": {"a.md": {"phase": "exploration", "npcs": [], "summary": "", "rules": []}}, "facts": {"known_clues": ["线索"], "unrevealed": [], "pending": []}, "knowledge": {"ming": []}, "character_states": {}, "eligibility": {}, "timeline": {"tick": 0, "countdowns": {"legacy": {"remaining": 2, "scope": {"type": "global"}}}}, "transits": {}, "pending_beats": pending, "recent_beats": [], "scene_history": {}, "dialogue": {}}), encoding="utf-8")
        state = self.store.load_state(); self.assertEqual(state.schema_version, 5); self.assertTrue(path.with_name("context_state.v4-backup.json").is_file()); self.assertTrue(state.world.world_facts)
        gate = state.world.pending_action_gates["beat-1"]; self.assertEqual(gate["checks_by_id"]["old-roll"]["total"], 31); self.assertEqual(gate["checks_by_id"]["old-roll"]["bonus"], 1); self.assertIsNotNone(gate["resolution_form"]); self.assertEqual(state.world.global_clock["countdowns"]["legacy"]["remaining_ticks"], 2)

    def test_event_tail_replays_after_snapshot_write_interruption(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "调查"}]); self.resolve(ready, {"ming": "发现事实"}, [{"kind": "world_fact_change", "operation": "upsert", "fact_id": "fact-1", "statement": "事实", "disclosure": {"scope": "all_characters"}, "subject_refs": []}])
        state = self.store.load_active(); state.event_cursor = 0; state.world.world_facts = {}; self.store.save(state)
        recovered = self.store.load_active(); self.assertIn("fact-1", recovered.world.world_facts); self.assertEqual(recovered.event_cursor, 1)

    def test_event_ledger_has_structural_index_and_bounded_lookup(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "调查"}]); self.resolve(ready, {"ming": "完成调查"})
        index = json.loads((self.coc / "saves/event_index.json").read_text(encoding="utf-8")); self.assertEqual(index["entries"][0]["characters"], ["ming"])
        self.assertEqual([row["event_id"] for row in self.store.relevant_events({"ming"}, recent=0)], ["event-000001"])

    def test_resolution_atomically_commits_narration_and_delivery_text(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "调查"}]); resolved = self.resolve(ready, {"ming": "ming 完成调查"})
        event = self.store.relevant_events({"ming"}, recent=0)[0]
        self.assertEqual(event["narration"]["blocks"][0]["characters"], ["ming"])
        self.assertEqual(event["delivery_text"], resolved["delivery_text"]); self.assertIn("ming 完成调查", resolved["delivery_text"])

    def test_narration_scope_coverage_and_engine_composed_outcome_are_atomic(self):
        self.start(); check = {"id": "spot", "kind": "ability", "ability": "侦查", "target": 60, "dice": "1d100", "actors": ["ming"], "trigger": "declared", "purpose": "寻找刻痕", "stakes": {"success": "ming 发现刻痕", "failure": "ming 没有发现刻痕"}}
        with patch("coc_frame.state_store.random.randint", return_value=31): ready = self.submit([{"character": "ming", "kind": "act", "intent": "检查墙面"}], checks=[check])
        before = self.store.load_state().to_dict(); base = self.resolution_answers(ready, {"ming": "会被锁定值覆盖"})
        with_lead = deepcopy_json(base); with_lead["answers"]["narration"]["blocks"][0]["lead_in"] = "墙面上的灰尘被拨开。"
        resolved = self.call("coc_context_play", with_lead); self.assertTrue(resolved["ok"], resolved)
        self.assertIn("墙面上的灰尘被拨开。", resolved["result"]["delivery_text"])
        self.assertEqual(resolved["result"]["delivery_text"].count("ming 发现刻痕"), 1)

        with patch("coc_frame.state_store.random.randint", return_value=31): ready = self.submit([{"character": "ming", "kind": "act", "intent": "检查墙面"}], checks=[check])
        before = self.store.load_state().to_dict(); base = self.resolution_answers(ready, {"ming": "ming 发现刻痕"}); bad_cases = []
        wrong_scene = deepcopy_json(base); wrong_scene["answers"]["narration"]["blocks"][0]["scope"]["scene_id"] = "b.md"; bad_cases.append(wrong_scene)
        duplicate = deepcopy_json(base); duplicate["answers"]["narration"]["blocks"].append(deepcopy_json(duplicate["answers"]["narration"]["blocks"][0])); bad_cases.append(duplicate)
        repeated = deepcopy_json(base); repeated["answers"]["narration"]["blocks"][0]["lead_in"] = "ming 发现刻痕"; bad_cases.append(repeated)
        for args in bad_cases:
            rejected = self.call("coc_context_play", args); self.assertFalse(rejected["ok"]); self.assertEqual(self.store.load_state().to_dict(), before)

    def test_active_canonical_always_contains_core_check_and_skills(self):
        self.start(); self.engine.select_context([{"role": "user", "content": "ming 调查"}], conversation_messages=[])
        sources = self.engine.get_status()["sources"]
        self.assertTrue(any(source.endswith("01-核心检定.md") for source in sources)); self.assertTrue(any(source.endswith("03-技能表.md") for source in sources))

    def test_resume_frame_does_not_replay_player_entry_prose(self):
        self.start(); saved = self.call("coc_context_session", {"operation": "save", "close": True})["result"]
        incoming = "恢复"; resume = self.call("coc_context_session", {"operation": "resume", "save_id": saved["id"]})
        tool = {"role": "tool", "name": "coc_context_session", "content": json.dumps(resume, ensure_ascii=False)}; messages = [{"role": "user", "content": incoming}, tool]
        assembled = self.engine.select_context(messages, conversation_messages=messages); text = "\n".join(str(row.get("content", "")) for row in assembled)
        self.assertIn("Resume-safe route", text); self.assertNotIn("VISIBLE_a.md", text); self.assertNotIn("SECRET_a.md", text)

    def test_route_loads_active_and_destination_guides_not_notes(self):
        self.start(); self.submit([{"character": "ming", "kind": "travel", "intent": "去 B", "travel": {"to": "b.md"}}])
        assembled = self.engine.select_context([{"role": "user", "content": "继续"}], conversation_messages=[]); text = "\n".join(str(row.get("content", "")) for row in assembled)
        self.assertIn("V5 STATE FIELD DICTIONARY", text); self.assertIn('"schema_version": 5', text); self.assertTrue(any(source.endswith("/b.md") for source in self.engine.get_status()["sources"])); self.assertFalse(any(source.endswith("核对笔记.md") for source in self.engine.get_status()["sources"]))

    def test_committed_delivery_mode_loads_only_the_atomic_delivery_contract(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "调查墙面"}]); resolved = self.resolve(ready, {"ming": "ming 发现已提交刻痕"})
        incoming = "ming 调查墙面"; tool = {"role": "tool", "name": "coc_context_play", "content": json.dumps({"ok": True, "result": resolved}, ensure_ascii=False)}; messages = [{"role": "user", "content": incoming}, tool]
        assembled = self.engine.select_context(messages, conversation_messages=messages); text = "\n".join(str(row.get("content", "")) for row in assembled)
        self.assertNotIn("<<COC_DELIVERY_READY>>", text); self.assertIn("Copy delivery_text verbatim", text); self.assertIn("ming 发现已提交刻痕", text)
        for forbidden in ("VISIBLE_a.md", "SECRET_a.md", "HIDDEN_a.md", "OVERVIEW_SECRET", "V5 STATE FIELD DICTIONARY", "COMPLETE CURRENT STATE"):
            self.assertNotIn(forbidden, text)
        self.assertEqual(len(assembled), 1)

    def test_resolution_form_is_compact_and_does_not_repeat_effect_dictionary(self):
        self.start(); ready = self.submit([{"character": "ming", "kind": "act", "intent": "调查抽屉"}])
        form = ready["next_call"]["resolution_form"]
        self.assertEqual(form["form_contract_version"], 8)
        self.assertNotIn("field_help", form)
        self.assertEqual(set(form["effect_policy"]), {"required", "locked", "optional", "do_not_compare"})
        self.assertEqual(set(form["outcome_policy"]), {"locked_checks", "deterministic_parts", "narration_boundary"})
        self.assertLess(len(json.dumps(form, ensure_ascii=False)), 6000)

    def test_example_guide_keeps_spatial_anchors_and_stable_item_id(self):
        guide = (REPO_ROOT / "examples/雾港来信/01-码头办公室.md").read_text(encoding="utf-8")
        self.assertIn("### 办公桌抽屉", guide); self.assertIn("[item_id: blue-wax-key]", guide)
        self.assertIn("### 办公桌底部", guide); self.assertIn("标签贴在桌底，不在钥匙", guide)

    def test_committed_delivery_does_not_read_a_scene_without_player_prose(self):
        self.active_state(scenes={"ming": "bad.md"}); (self.guide / "bad.md").write_text("# bad\n\n## 守秘人隐藏信息\nSECRET_ONLY", encoding="utf-8")
        incoming = "继续"; tool = {"role": "tool", "name": "coc_context_play", "content": json.dumps({"ok": True, "result": {"status": "resolved", "delivery_text": "已提交文本"}}, ensure_ascii=False)}; messages = [{"role": "user", "content": incoming}, tool]
        assembled = self.engine.select_context(messages, conversation_messages=messages); text = "\n".join(str(row.get("content", "")) for row in assembled)
        self.assertIn("已提交文本", text); self.assertNotIn("SECRET_ONLY", text)

    def test_assembly_failure_is_a_system_level_no_fallback_contract(self):
        self.start(); (self.guide / "00-总览.md").unlink()
        assembled = self.engine.select_context([{"role": "user", "content": "继续调查"}], conversation_messages=[])
        failure = next(row for row in assembled if "<coc-context-error>" in str(row.get("content", "")))
        self.assertEqual(failure["role"], "system")
        self.assertIn("Call no tool of any kind", failure["content"])
        self.assertIn("do not search files", failure["content"])
        self.assertEqual(assembled[-1], {"role": "user", "content": "继续调查"})

    def test_rules_are_structural_not_keyword_matched(self):
        state = self.start(); self.assertNotIn("sanity", select_rule_bundles(state)); self.engine.select_context([{"role": "user", "content": "理智治疗战斗"}], conversation_messages=[]); self.assertNotIn("05-理智与疯狂.md", self.engine.get_status()["sources"])

    def test_turn_contract_only_allows_form_next_call(self):
        next_call = {"tool": "coc_context_play", "operation": "resolve", "arguments": {"operation": "resolve", "form_id": "form-1", "state_version": 2, "form_hash": "hash-1", "answers": {"action_outcomes": {"ming": "<fill>"}, "effects": []}}}
        tool = {"role": "tool", "name": "coc_context_play", "content": json.dumps({"ok": True, "result": {"status": "ready_to_resolve", "gate_id": "gate-1", "next_call": next_call}})}
        contract = current_turn_contract([{"role": "user", "content": "行动"}, tool], "行动"); self.assertEqual(contract["required_operation"], "resolve"); self.assertEqual(contract["next_call"], next_call)
        self.assertIn("without assistant prose", contract["instruction"]); self.assertIn("Do not revisit", contract["instruction"]); self.assertIn("do not reread the guide", contract["instruction"])
        self.assertIn("lead_in", contract["instruction"])

    def test_turn_contract_requires_one_pass_submit_and_omits_empty_optional_fields(self):
        contract = current_turn_contract([{"role": "user", "content": "小明检查钥匙"}], "小明检查钥匙", lifecycle="active")
        self.assertEqual(contract["minimal_call"]["arguments"]["operation"], "submit")
        self.assertEqual(contract["optional_nonempty_fields"], ["checks", "events", "rules_needed", "effect_commitments"])
        self.assertIn("one submit", contract["instruction"]); self.assertIn("Omit unused checks/events/rules_needed/effect_commitments instead of sending []", contract["instruction"])
        self.assertIn("Never roll for tension", contract["instruction"]); self.assertIn("without a prose preface", contract["instruction"]); self.assertIn("precommit travel results", contract["instruction"]); self.assertIn("Do not explain this card", contract["instruction"]); self.assertEqual(len(contract["decision_card"]), 3)
        self.assertIn("difficulty_reason", contract["instruction"]); self.assertIn("NO VISIBLE DELIBERATION", contract["decision_budget"]); self.assertIn("Wait/Actually/reconsider", contract["instruction"])
        self.assertIn("guide/state/rules-supported uncertainty", contract["decision_card"][1])
        self.assertIn("never invent a clue or fact", contract["instruction"])
        self.assertIn("opening something never means the PC crosses it", contract["instruction"])

    def test_stable_contract_sources_do_not_embed_demo_scenario_adjudication(self):
        sources = [
            REPO_ROOT / "skills/coc-trpg/SKILL.md",
            REPO_ROOT / "skills/coc7e-keeper/SKILL.md",
            REPO_ROOT / "plugins/context_engine/coc_frame/state_contract.py",
        ]
        text = "\n".join(path.read_text(encoding="utf-8") for path in sources)
        for contaminated in ("旧灯塔", "蓝蜡铜钥匙", "撬棍", "锈死"):
            self.assertNotIn(contaminated, text)
        runtime = sources[0].read_text(encoding="utf-8")
        self.assertIn("任何示例只说明结构", text); self.assertIn("不在 reasoning 中列候选技能或难度", runtime)
        self.assertIn("裁定阶梯", text); self.assertIn("不得为使行动“值得检定”而创造", text)

    def test_check_and_ruling_contracts_are_narrow_and_nonduplicative(self):
        play = self.schemas()["coc_context_play"]
        submit = next(row for row in play["oneOf"] if row["properties"]["operation"].get("enum") == ["submit"])
        ability = submit["properties"]["checks"]["items"]["oneOf"][0]
        self.assertIn("真正不确定", ability["properties"]["purpose"]["description"]); self.assertIn("明显感官事实", ability["properties"]["purpose"]["description"]); self.assertIn("不得为了使行动值得掷骰而创造", ability["properties"]["purpose"]["description"])
        self.assertIn("不得因为数值更高", ability["properties"]["ability"]["description"])
        self.assertIn("任务本身内在阻力", ability["properties"]["difficulty"]["description"])
        self.assertIn("不得新造日期、身份、关系、物品或线索", ability["properties"]["stakes"]["properties"]["success"]["description"])
        self.assertIn("不得只写‘典型/常规挑战’", ability["properties"]["adjudication_basis"]["properties"]["difficulty_reason"]["description"])
        self.assertIn("开锁/开门不自动使角色跨过入口", ability["properties"]["stakes"]["properties"]["success"]["description"])
        self.assertIn("工具、方法、协助", ability["properties"]["bonus"]["description"])
        resolve = next(row for row in play["oneOf"] if row["properties"]["operation"].get("enum") == ["resolve"])
        ruling = next(row for row in resolve["properties"]["answers"]["properties"]["effects"]["items"]["oneOf"] if row["properties"]["kind"]["enum"] == ["keeper_ruling"])
        self.assertIn("普通确定性行动", ruling["description"]); self.assertIn("重复检定结果", ruling["description"])

    def test_position_note_contract_forbids_mutable_scene_state_duplication(self):
        position = next(row for row in FIELD_DICTIONARY if row["field"] == "world.character_whereabouts.*.position_note")
        self.assertIn("纯空间锚点", position["meaning"]); self.assertIn("world_facts", position["invariant"])
        contract = EFFECT_CONTRACTS["whereabouts_change"]["fields"]["position_note"]
        self.assertIn("不得写门锁", contract); self.assertIn("world_fact_change", contract)
        runtime = (REPO_ROOT / "skills/coc-trpg/SKILL.md").read_text(encoding="utf-8")
        keeper = (REPO_ROOT / "skills/coc7e-keeper/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("position_note` 只写角色的纯空间锚点", runtime)
        self.assertIn("门锁、照明、损坏", keeper)

    def test_delivery_guard_blocks_tools_then_replaces_output_once(self):
        path = REPO_ROOT / "plugins/coc_delivery_guard/__init__.py"; spec = importlib.util.spec_from_file_location("guard_test", path); module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        payload = json.dumps({"ok": True, "result": {"status": "resolved", "delivery_text": "【检定】小明｜侦查\n\n小明看向墙面。"}}, ensure_ascii=False)
        module._after_tool(tool_name="coc_context_play", result=payload, session_id="s")
        self.assertEqual(module._before_tool(tool_name="coc_context_play", session_id="s"), {"action": "block", "message": "当前玩家回合已经结算，只能交付 committed narration。"})
        self.assertEqual(module._before_tool(tool_name="coc_context_session", session_id="s")["action"], "block")
        self.assertEqual(module._transform(response_text="模型额外创作的文本", session_id="s"), "【检定】小明｜侦查\n\n小明看向墙面。")
        self.assertIsNone(module._transform(response_text="小明继续。", session_id="s"))

    def test_schema_snapshot_and_examples_are_current(self):
        snapshot = json.loads((REPO_ROOT / "examples/context-tools.schema.json").read_text(encoding="utf-8")); self.assertEqual(snapshot, {"schema_version": 1, "tools": get_tool_schemas()})
        schemas = self.schemas(); calls = json.loads((REPO_ROOT / "examples/context-tool-calls.json").read_text(encoding="utf-8"))["calls"]
        for row in calls: jsonschema.validate(row["arguments"], schemas[row["tool"]])


if __name__ == "__main__": unittest.main()
