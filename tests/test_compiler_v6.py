from __future__ import annotations

import json
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import jsonschema

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "plugins/context_engine"))

from coc_frame.assembler import FrameAssembler
from coc_frame.character_creation import default_character_creation_policy
from coc_frame.character_store import CharacterStore, profile_from_character
from coc_frame.contracts import get_tool_schemas
from coc_frame.engine import CocFrameEngine
from coc_frame.model import ContextState, WorldState
from coc_frame.routing import RULE_FILES
from coc_frame.state_store import StateStore
from coc_frame.trpg_kernel.intent_ir import IntentProgramError


def deterministic_step(step_id: str, intent: str, fragment: str, target: str | None = None) -> dict:
    return {
        "step_id": step_id,
        "kind": "act",
        "intent": intent,
        "source_fragment": fragment,
        "mechanics": {"kind": "deterministic"},
        "transitions": {"completed": {"kind": "step", "step_id": target} if target else {"kind": "end"}},
    }


def ability_mechanic(*, skill: str = "spot_hidden", difficulty: str = "normal") -> dict:
    value = {
        "kind": "ability_check",
        "ability_ref": {"kind": "skill", "id": skill},
    }
    if difficulty != "normal":
        value["difficulty"] = difficulty
    return value


def ability_step(step_id: str, intent: str, fragment: str, *, skill: str, target: str | None = None) -> dict:
    return {
        "step_id": step_id,
        "kind": "act",
        "intent": intent,
        "source_fragment": fragment,
        "mechanics": ability_mechanic(skill=skill),
        "transitions": {
            "success": {"kind": "step", "step_id": target} if target else {"kind": "end"},
            "failure": {"kind": "end"},
        },
    }


def program(character: str, steps: list[dict], entry: str | None = None) -> dict:
    return {"character": character, "entry_step_id": entry or steps[0]["step_id"], "steps": steps}


def ordinary_concept(*, summary: str = "现实世界中的普通人类调查员", nonstandard_skills: list[dict] | None = None) -> dict:
    return {
        "summary": summary,
        "origin_type": "setting_native_human",
        "capability_tier": "ordinary_human",
        "technology_fit": "not_applicable",
        "setting_fit": "compatible",
        "setting_conflicts": [],
        "supernatural_traits": [],
        "background_mechanical_claims": [],
        "nonstandard_skills": nonstandard_skills or [],
    }


class CompilerFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name) / "repo"
        self.coc = self.repo / "coc"
        (self.repo / "SOUL.md").parent.mkdir(parents=True)
        (self.repo / "SOUL.md").write_text("SOUL", encoding="utf-8")
        for relative, content in (
            ("skills/coc-trpg/SKILL.md", "RUNTIME"),
            ("skills/coc7e-keeper/SKILL.md", "KEEPER"),
        ):
            path = self.repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        for relative in RULE_FILES.values():
            path = self.repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("RULE", encoding="utf-8")
        guide = self.coc / "build/guides/demo"
        guide.mkdir(parents=True)
        (guide / "manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "id": "demo",
                    "title": "Demo",
                    "player_summary": "safe",
                    "entry_scene": "a.md",
                    "character_creation_policy": default_character_creation_policy("Demo 现实人类调查员设定"),
                    "opening_hooks": [
                        {"id": "default", "label": "Test", "premise": "调查员来到测试地点。", "fit": "默认", "default": True}
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (guide / "00-总览.md").write_text("KEEPER OVERVIEW", encoding="utf-8")
        for scene in ("a.md", "b.md", "combat.md"):
            (guide / scene).write_text(
                f"# {scene}\n\n## 场景描述（玩家可读）\nVISIBLE {scene}\n\n## 守秘人隐藏信息\nSECRET {scene}\n",
                encoding="utf-8",
            )
        for name in ("小明", "小红", "小刚"):
            CharacterStore(self.coc / "saves").create(
                profile_from_character(
                    {
                        "name": name,
                        "occupation": "调查员",
                        "attributes": {"STR": 50, "CON": 50, "SIZ": 50, "DEX": 60, "APP": 50, "INT": 65, "POW": 70, "EDU": 60},
                        "luck": 40,
                        "skills": {"侦查": 60, "锁匠": 55},
                        "background": {"description": "测试角色", "belief": "追查真相"},
                        "equipment": [],
                        "weapons": [],
                    }
                )
            )
        rules = self.coc / "build/rules/coc7e"
        (rules / "keeper").mkdir(parents=True)
        (rules / "keeper/07-追逐.txt").write_text("@@pdf_p112@@\n追逐行动点。", encoding="utf-8")
        (rules / "manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "library_id": "coc7e",
                    "sources": {"keeper-07-chase": {"book_title": "守秘人规则书", "chapter_title": "追逐", "path": "keeper/07-追逐.txt"}},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.store = StateStore(self.coc)
        self.engine = CocFrameEngine(self.coc)
        self.engine.on_session_start("test-session")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def start(self, characters: tuple[str, ...] = ("小明",)) -> ContextState:
        result = self.store.setup(operation="start", module="demo", characters=list(characters), dialogue_turn=1, dialogue_session_id="test-session")
        self.assertEqual(result["next_step"], "narrate_opening")
        return self.store.require_active()

    def compile(self, programs: list[dict], *, turn: int = 2) -> dict:
        return self.store.turn("compile", programs=programs, dialogue_turn=turn)

    def resolve(self, ready: dict, *, results: dict[str, str] | None = None, effects: list[dict] | None = None, turn: int = 2) -> dict:
        args = deepcopy(ready["next_call"]["arguments"])
        form = ready["next_call"]["resolution_form"]
        answers = args["answers"]
        if results:
            answers["step_results"].update(results)
        for step_id in form["required_outcomes_for"]:
            locked = [row["text"] for row in form.get("locked_check_results", {}).get(step_id, [])]
            locked += form.get("locked_sanity_results", {}).get(step_id, [])
            answers["step_outcomes"][step_id] = "；".join(locked + [f"{step_id} 完成即时结算"])
        answers["sanity_responses"] = {
            character: {key: f"{character} 的 {key}" for key in keys}
            for character, keys in form.get("sanity_response_requirements", {}).items()
        }
        if effects is not None:
            answers["effects"] = deepcopy(effects)
        return self.store.resolve(
            form_id=args["form_id"],
            state_version=args["state_version"],
            form_hash=args["form_hash"],
            answers=answers,
            dialogue_turn=turn,
        )


class PublicContractTests(CompilerFixture):
    def test_exactly_six_deepseek_schemas(self) -> None:
        schemas = get_tool_schemas()
        self.assertEqual(
            [row["name"] for row in schemas],
            ["coc_context_catalog", "coc_context_setup", "coc_context_turn", "coc_context_resolve", "coc_context_rules", "coc_context_session"],
        )
        for row in schemas:
            self.assertEqual(row["parameters"]["type"], "object")
            self.assertIs(row["parameters"]["additionalProperties"], False)
            jsonschema.Draft202012Validator.check_schema(row["parameters"])

    def test_old_public_tool_is_absent(self) -> None:
        old_name = "coc_context_" + "play"
        response = json.loads(self.engine.handle_tool_call(old_name, {"operation": "submit"}))
        self.assertFalse(response["ok"])
        self.assertEqual(response["error_code"], "unknown_tool")

    def test_schema_versions_are_current_only(self) -> None:
        self.start()
        raw = self.store.state_path.read_text(encoding="utf-8")
        self.assertIn('"schema_version": 6', raw)
        broken = json.loads(raw)
        broken["schema_version"] = 5
        with self.assertRaises(ValueError):
            ContextState.from_dict(broken)

    def test_public_turn_schema_accepts_only_minimal_ability_mechanic(self) -> None:
        schema = next(row["parameters"] for row in get_tool_schemas() if row["name"] == "coc_context_turn")
        step = {
            "step_id": "talk",
            "kind": "act",
            "intent": "使用话术套取信息",
            "source_fragment": "使用话术套话",
            "mechanics": ability_mechanic(skill="fast_talk"),
            "transitions": {"success": {"kind": "end"}, "failure": {"kind": "end"}},
        }
        value = {"operation": "compile", "programs": [program("小明", [step])]}
        validator = jsonschema.Draft202012Validator(schema)
        self.assertFalse(list(validator.iter_errors(value)))
        for retired in ("purpose", "stakes", "adjudication_basis", "dice", "development_context", "target"):
            invalid = deepcopy(value)
            invalid["programs"][0]["steps"][0]["mechanics"][retired] = "retired"
            self.assertTrue(list(validator.iter_errors(invalid)), retired)


class IntentCompilerTests(CompilerFixture):
    def test_missing_carried_item_is_rejected_before_world_mutation(self) -> None:
        self.start()
        step = deterministic_step("fire", "使用 AK47 开火", "拿着AK47扫射")
        step["required_resources"] = [{"kind": "carried_item", "label": "AK47"}]
        before = self.store.state_path.read_bytes()
        response = json.loads(
            self.engine.handle_tool_call(
                "coc_context_turn",
                {"operation": "compile", "programs": [program("小明", [step])]},
            )
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error_code"], "ungrounded_action_resource")
        self.assertEqual(response["next_step"], "wait_for_player")
        self.assertIn("并未持有", response["error"])
        self.assertEqual(before, self.store.state_path.read_bytes())
        self.assertFalse(self.store.require_active().world.intent_programs)
        self.assertFalse(self.store.require_active().world.pending_action_gates)

    def test_firearms_check_without_weapon_reference_is_rejected(self) -> None:
        self.start()
        step = ability_step(
            "fire",
            "使用 AK47 开火",
            "拿着AK47扫射",
            skill="firearms_rifle_shotgun",
        )
        before = self.store.state_path.read_bytes()
        response = json.loads(
            self.engine.handle_tool_call(
                "coc_context_turn",
                {"operation": "compile", "programs": [program("小明", [step])]},
            )
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error_code"], "action_resource_declaration_required")
        self.assertEqual(response["next_step"], "wait_for_player")
        self.assertIn("没有引用", response["error"])
        self.assertEqual(before, self.store.state_path.read_bytes())

    def test_exact_carried_item_grounding_compiles(self) -> None:
        profile = self.store.characters.load("小明")
        profile["equipment"] = ["手电筒"]
        self.store.characters.save(profile, expected_revision=profile["revision"])
        self.start()
        step = deterministic_step("shine", "用手电筒照亮角落", "用手电筒照角落")
        step["required_resources"] = [{"kind": "carried_item", "label": "手电筒"}]
        ready = self.compile([program("小明", [step])])
        self.assertEqual(ready["status"], "ready_to_resolve")

    def test_tracked_item_must_be_held_or_in_the_same_scene(self) -> None:
        self.start()
        state = self.store.require_active()
        state.world.scene_records["b.md"] = {
            "status": "active",
            "phase": "exploration",
            "npc_ids": [],
            "summary": "",
            "rule_bundle_ids": [],
        }
        state.world.item_placements["remote-key"] = {
            "label": "远处钥匙",
            "holder": {"type": "scene", "id": "b.md"},
        }
        self.store.save(state)
        step = deterministic_step("unlock", "用远处钥匙开锁", "用远处钥匙开锁")
        step["required_resources"] = [{"kind": "tracked_item", "item_id": "remote-key"}]
        response = json.loads(
            self.engine.handle_tool_call(
                "coc_context_turn",
                {"operation": "compile", "programs": [program("小明", [step])]},
            )
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error_code"], "ungrounded_action_resource")
        self.assertIn("无法接触", response["error"])

    def test_extra_program_root_field_has_precise_safe_repair_path(self) -> None:
        self.start()
        invalid = program("小明", [deterministic_step("look", "观察", "观察")])
        invalid["kind"] = "act"
        response = json.loads(
            self.engine.handle_tool_call(
                "coc_context_turn",
                {"operation": "compile", "programs": [invalid]},
            )
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error_code"], "invalid_tool_arguments")
        self.assertEqual(response["error_path"], "programs.0.kind")
        self.assertNotIn("观察", json.dumps(response, ensure_ascii=False))

    def test_invalid_transition_reports_exact_safe_repair_path(self) -> None:
        self.start()
        bad = deterministic_step("look", "观察舞厅", "观察舞厅")
        bad["transitions"] = {"success": {"kind": "end"}}
        messages = [
            {"role": "user", "content": "开始"},
            {"role": "assistant", "content": "开场"},
            {"role": "user", "content": "小明观察舞厅"},
        ]
        response = json.loads(
            self.engine.handle_tool_call(
                "coc_context_turn",
                {"operation": "compile", "programs": [program("小明", [bad])]},
                messages=messages,
            )
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error_code"], "invalid_intent_program")
        self.assertEqual(response["error_path"], "programs[0].steps[0].transitions.success")
        self.assertIn("completed/blocked", response["error"])
        self.assertNotIn("观察舞厅", json.dumps(response, ensure_ascii=False))

    def test_three_steps_execute_in_declared_order(self) -> None:
        self.start()
        steps = [
            deterministic_step("talk", "搭话并取得第一轮回应", "先搭话", "look"),
            deterministic_step("look", "观察舞厅", "再观察舞厅", "ask"),
            deterministic_step("ask", "去吧台询问", "最后去吧台询问"),
        ]
        ready = self.compile([program("小明", steps)])
        form = ready["next_call"]["resolution_form"]
        self.assertEqual(form["required_results_for"], ["talk", "look", "ask"])
        resolved = self.resolve(ready)
        self.assertEqual(resolved["status"], "resolved")
        event = self.store.relevant_events({"小明"})[-1]
        self.assertEqual(set(event["step_results"]), {"talk", "look", "ask"})

    def test_success_branch_never_executes_failure_step(self) -> None:
        self.start()
        first = {
            "step_id": "talk",
            "kind": "act",
            "intent": "使用话术套取信息",
            "source_fragment": "使用话术套话",
            "mechanics": ability_mechanic(skill="fast_talk"),
            "transitions": {"success": {"kind": "end"}, "failure": {"kind": "step", "step_id": "threaten"}},
            "failure_policy": "accept_and_branch",
        }
        second = ability_step("threaten", "威胁该男子", "如果失败威胁男人", skill="intimidate")
        with patch("coc_frame.state_store.random.randint", side_effect=[1]) as roller:
            ready = self.compile([program("小明", [first, second])])
        self.assertEqual(ready["next_call"]["resolution_form"]["required_results_for"], ["talk"])
        self.assertNotIn("threaten", ready["next_call"]["resolution_form"]["locked_step_results"])
        self.assertEqual(roller.call_count, 1)

    def test_failure_branch_activates_without_player_decision(self) -> None:
        self.start()
        first = {
            "step_id": "talk",
            "kind": "act",
            "intent": "使用话术套取信息",
            "source_fragment": "使用话术套话",
            "mechanics": ability_mechanic(skill="fast_talk"),
            "transitions": {"success": {"kind": "end"}, "failure": {"kind": "step", "step_id": "threaten"}},
            "failure_policy": "accept_and_branch",
        }
        second = ability_step("threaten", "威胁该男子", "如果失败威胁男人", skill="intimidate")
        with patch("coc_frame.state_store.random.randint", side_effect=[99, 1]) as roller:
            ready = self.compile([program("小明", [first, second])])
        self.assertEqual(ready["status"], "ready_to_resolve")
        self.assertEqual(ready["next_call"]["resolution_form"]["required_results_for"], ["talk", "threaten"])
        gates = self.store.require_active().world.pending_action_gates.values()
        frozen_checks = [row for gate in gates for row in gate["checks_by_id"].values()]
        self.assertIn("intimidate", {row.get("ability_ref", {}).get("id") for row in frozen_checks})
        self.assertEqual(roller.call_count, 2)

    def test_fumble_without_explicit_transition_uses_failure_branch(self) -> None:
        self.start()
        first = {
            "step_id": "talk",
            "kind": "act",
            "intent": "使用话术套取信息",
            "source_fragment": "使用话术套话",
            "mechanics": ability_mechanic(skill="fast_talk"),
            "transitions": {"success": {"kind": "end"}, "failure": {"kind": "step", "step_id": "threaten"}},
            "failure_policy": "accept_and_branch",
        }
        second = ability_step("threaten", "威胁该男子", "如果失败威胁男人", skill="intimidate")
        with patch("coc_frame.state_store.random.randint", side_effect=[100, 1]):
            ready = self.compile([program("小明", [first, second])])
        form = ready["next_call"]["resolution_form"]
        self.assertEqual(form["locked_step_results"]["talk"], "fumble")
        self.assertEqual(form["required_results_for"], ["talk", "threaten"])

    def test_cycle_missing_reference_and_unreachable_steps_fail_closed(self) -> None:
        self.start()
        cycle = deterministic_step("a", "A", "A", "b")
        back = deterministic_step("b", "B", "B", "a")
        with self.assertRaises(IntentProgramError):
            self.compile([program("小明", [cycle, back])])
        missing = deterministic_step("a", "A", "A", "missing")
        with self.assertRaises(IntentProgramError):
            self.compile([program("小明", [missing])])
        with self.assertRaises(IntentProgramError):
            self.compile([program("小明", [deterministic_step("a", "A", "A"), deterministic_step("b", "B", "B")])])

    def test_source_fragment_and_program_limits_are_enforced(self) -> None:
        self.start()
        bad = deterministic_step("a", "A", "")
        with self.assertRaises(IntentProgramError):
            self.compile([program("小明", [bad])])
        many = [deterministic_step(f"s{i}", "A", "A", f"s{i+1}" if i < 16 else None) for i in range(17)]
        with self.assertRaises(IntentProgramError):
            self.compile([program("小明", many)])

    def test_same_character_cannot_have_two_active_programs(self) -> None:
        self.start()
        ready = self.compile([program("小明", [deterministic_step("a", "A", "A")])])
        self.assertEqual(ready["status"], "ready_to_resolve")
        with self.assertRaises(ValueError):
            self.store.turn("compile", programs=[program("小明", [deterministic_step("b", "B", "B")])], dialogue_turn=3)


class GateAndExecutionTests(CompilerFixture):
    def test_non_overlapping_local_gates_can_run_in_parallel(self) -> None:
        self.start(("小明", "小红"))
        state = self.store.require_active()
        state.world.character_whereabouts["小红"] = {"status": "at_scene", "scene_id": "b.md", "position_note": "B 场景"}
        state.world.scene_records["b.md"] = {"status": "active", "phase": "exploration", "npc_ids": [], "summary": "", "rule_bundle_ids": []}
        self.store.save(state)
        first = self.compile([program("小明", [deterministic_step("ming-local", "调查 A", "小明调查 A")])])
        second = self.compile([program("小红", [deterministic_step("hong-local", "调查 B", "小红调查 B")])], turn=3)
        self.assertNotEqual(first["gate_id"], second["gate_id"])
        self.assertEqual(len(self.store.require_active().world.pending_action_gates), 2)

    def test_overlapping_local_scenes_fail_closed(self) -> None:
        self.start(("小明", "小红"))
        self.compile([program("小明", [deterministic_step("ming-local", "调查", "小明调查")])])
        before = self.store.state_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "scenes do not overlap"):
            self.compile([program("小红", [deterministic_step("hong-local", "调查", "小红调查")])], turn=3)
        self.assertEqual(before, self.store.state_path.read_bytes())

    def test_global_timing_merges_local_gates_without_reroll(self) -> None:
        self.start(("小明", "小红", "小刚"))
        state = self.store.require_active()
        state.world.character_whereabouts["小红"] = {"status": "at_scene", "scene_id": "b.md", "position_note": "B 场景"}
        state.world.scene_records["b.md"] = {"status": "active", "phase": "exploration", "npc_ids": [], "summary": "", "rule_bundle_ids": []}
        self.store.save(state)
        checked = {
            "step_id": "ming-check",
            "kind": "act",
            "intent": "检查 A",
            "source_fragment": "小明检查 A",
            "mechanics": ability_mechanic(),
            "transitions": {"success": {"kind": "end"}, "failure": {"kind": "end"}},
        }
        with patch("coc_frame.state_store.random.randint", return_value=37):
            first = self.compile([program("小明", [checked])])
        frozen = self.store.require_active().world.pending_action_gates[first["gate_id"]]["checks_by_id"]["ming-check"]["total"]
        self.compile([program("小红", [deterministic_step("hong-local", "调查 B", "小红调查 B")])], turn=3)
        state = self.store.require_active()
        state.world.scene_records["a.md"]["phase"] = "combat"
        self.store.save(state)
        merged = self.compile([program("小刚", [deterministic_step("gang-act", "应对战斗", "小刚应对战斗")])], turn=4)
        state = self.store.require_active()
        self.assertEqual(len(state.world.pending_action_gates), 1)
        gate = state.world.pending_action_gates[merged["gate_id"]]
        self.assertEqual(gate["clock_scope"], "global")
        self.assertEqual(set(gate["step_refs_by_character"]), {"小明", "小红", "小刚"})
        self.assertEqual(gate["checks_by_id"]["ming-check"]["total"], frozen)

    def test_combat_gate_waits_for_all_player_controlled_eligible_pcs(self) -> None:
        self.start(("小明", "小红"))
        state = self.store.require_active()
        state.world.scene_records["a.md"]["phase"] = "combat"
        self.store.save(state)
        waiting = self.compile([program("小明", [deterministic_step("ming-act", "行动", "小明行动")])])
        self.assertEqual(waiting["status"], "collecting_actions")
        self.assertEqual(waiting["next_call"]["programs_required_for"], ["小红"])
        ready = self.store.turn(
            "continue",
            gate_id=waiting["gate_id"],
            programs=[program("小红", [deterministic_step("hong-act", "行动", "小红行动")])],
            dialogue_turn=3,
        )
        self.assertEqual(ready["status"], "ready_to_resolve")

    def test_ineligible_and_keeper_controlled_pcs_do_not_block(self) -> None:
        self.start(("小明", "小红", "小刚"))
        state = self.store.require_active()
        state.world.scene_records["a.md"]["phase"] = "combat"
        state.world.action_eligibility["小红"].update(can_act=False, controller="none", reason="昏迷")
        state.world.action_eligibility["小刚"].update(can_act=True, controller="keeper", reason="疯狂发作")
        self.store.save(state)
        ready = self.compile([program("小明", [deterministic_step("act", "行动", "小明行动")])])
        self.assertEqual(ready["status"], "ready_to_resolve")

    def test_global_tick_consumes_only_one_step_per_program(self) -> None:
        self.start(("小明",))
        state = self.store.require_active()
        state.world.scene_records["a.md"]["phase"] = "combat"
        self.store.save(state)
        ready = self.compile([program("小明", [deterministic_step("fire", "射击", "先射击", "run"), deterministic_step("run", "逃离", "再逃离")])])
        self.assertEqual(ready["next_call"]["resolution_form"]["required_results_for"], ["fire"])
        self.resolve(ready)
        state = self.store.require_active()
        active = next(iter(state.world.intent_programs.values()))
        self.assertEqual(active["current_step_id"], "run")
        self.assertEqual(state.world.global_clock["tick"], 1)

    def test_unmapped_keeper_block_pauses_until_player_revision(self) -> None:
        self.start()
        ruling = {
            "step_id": "try-door",
            "kind": "act",
            "intent": "尝试通过当前出口",
            "source_fragment": "尝试出去",
            "mechanics": {
                "kind": "keeper_ruling",
                "question": "当前场景事实是否允许角色通过？",
                "result_codes": ["completed", "blocked"],
            },
            "transitions": {"completed": {"kind": "step", "step_id": "continue-plan"}},
        }
        follow_up = deterministic_step("continue-plan", "继续原计划", "然后继续原计划")
        ready = self.compile([program("小明", [ruling, follow_up])])
        program_id = next(iter(self.store.require_active().world.intent_programs))
        resolved = self.resolve(ready, results={"try-door": "blocked"})
        self.assertEqual(resolved["status"], "resolved")
        paused = self.store.require_active().world.intent_programs[program_id]
        self.assertEqual(paused["status"], "paused")
        self.assertEqual(paused["current_step_id"], "try-door")
        revised = self.store.turn("revise", program_id=program_id, command="skip", dialogue_turn=3)
        self.assertEqual(revised["status"], "program_revised")
        resumed = self.store.require_active().world.intent_programs[program_id]
        self.assertEqual(resumed["status"], "ready")
        self.assertEqual(resumed["current_step_id"], "continue-plan")

    def test_local_travel_creates_context_boundary_and_buffers_delivery(self) -> None:
        self.start()
        steps = [
            deterministic_step("look", "观察", "先观察", "go"),
            {
                "step_id": "go",
                "kind": "travel",
                "intent": "前往 B",
                "source_fragment": "再前往 B",
                "travel": {"to": "b.md"},
                "transitions": {"arrived": {"kind": "end"}, "blocked": {"kind": "end"}, "traveling": {"kind": "end"}},
            },
        ]
        first = self.compile([program("小明", steps)])
        self.assertEqual(first["next_call"]["resolution_form"]["required_results_for"], ["look"])
        continued = self.resolve(first)
        self.assertEqual(continued["status"], "continuation_ready")
        self.assertNotIn("delivery_text", continued)
        state = self.store.require_active()
        gate_id = next(iter(state.world.pending_action_gates))
        self.assertEqual(self.store.pending_next_call(gate_id)["operation"], "advance")
        second = self.store.turn("advance", continuation_token=continued["next_call"]["arguments"]["continuation_token"], dialogue_turn=2)
        form = second["next_call"]["resolution_form"]
        self.assertEqual(form["required_results_for"], ["go"])
        effects = [{"kind": "whereabouts_change", "character": "小明", "status": "arrived", "scene_id": "b.md", "position_note": "入口"}]
        resolved = self.resolve(second, results={"go": "arrived"}, effects=effects)
        self.assertEqual(resolved["delivery_text"].count("接下来想怎么做"), 1)
        self.assertEqual(self.store.require_active().world.character_whereabouts["小明"]["scene_id"], "b.md")

    def test_form_rejects_opposite_frozen_result_atomically(self) -> None:
        self.start()
        step = {
            "step_id": "check",
            "kind": "act",
            "intent": "检查",
            "source_fragment": "检查",
            "mechanics": ability_mechanic(),
            "transitions": {"success": {"kind": "end"}, "failure": {"kind": "end"}},
        }
        with patch("coc_frame.state_store.random.randint", return_value=1):
            ready = self.compile([program("小明", [step])])
        before = self.store.state_path.read_bytes()
        args = deepcopy(ready["next_call"]["arguments"])
        args["answers"]["step_results"]["check"] = "failure"
        args["answers"]["step_outcomes"]["check"] = "错误结果"
        with self.assertRaises(ValueError):
            self.store.resolve(**args, dialogue_turn=2)
        self.assertEqual(before, self.store.state_path.read_bytes())

    def test_narration_requires_each_step_exactly_once(self) -> None:
        self.start()
        ready = self.compile([program("小明", [deterministic_step("a", "A", "A", "b"), deterministic_step("b", "B", "B")])])
        args = deepcopy(ready["next_call"]["arguments"])
        for step_id in ("a", "b"):
            args["answers"]["step_outcomes"][step_id] = step_id
        block = args["answers"]["narration"]["blocks"][0]
        block["segments"] = [{"kind": "outcome_ref", "step_id": "a"}, {"kind": "outcome_ref", "step_id": "a"}]
        with self.assertRaises(ValueError):
            self.store.resolve(**args, dialogue_turn=2)

    def test_form_marks_all_outcomes_as_player_visible(self) -> None:
        self.start()
        ready = self.compile([program("小明", [deterministic_step("a", "观察", "观察")])])
        form = ready["next_call"]["resolution_form"]
        self.assertIn("全部直接对玩家可见", form["visible_information_policy"])
        self.assertIn("隐藏因果", form["outcome_policy"])
        self.assertTrue(all(
            segment["kind"] == "outcome_ref"
            for block in form["answer_template"]["narration"]["blocks"]
            for segment in block["segments"]
        ))

    def test_public_resolve_schema_rejects_free_narration_prose(self) -> None:
        schema = next(row["parameters"] for row in get_tool_schemas() if row["name"] == "coc_context_resolve")
        value = {
            "form_id": "f",
            "state_version": 1,
            "form_hash": "h",
            "answers": {
                "step_results": {"a": "completed"},
                "step_outcomes": {"a": "完成"},
                "sanity_responses": {},
                "effects": [],
                "narration": {
                    "blocks": [{
                        "scope": {"kind": "scene", "scene_id": "a.md"},
                        "characters": ["小明"],
                        "segments": [{"kind": "prose", "text": "重复结果"}, {"kind": "outcome_ref", "step_id": "a"}],
                    }],
                    "closing_mode": "none",
                },
            },
        }
        self.assertTrue(list(jsonschema.Draft202012Validator(schema).iter_errors(value)))

    def test_delivery_inserts_sentence_boundaries_between_step_outcomes(self) -> None:
        world = self.start().world
        packet = {"required_display_lines": [], "step_outcomes": {"a": "动作结果没有句号", "b": "随后环境继续变化。"}}
        narration = {
            "blocks": [{
                "scope": {"kind": "scene", "scene_id": "a.md"},
                "characters": ["小明"],
                "segments": [
                    {"kind": "outcome_ref", "step_id": "a"},
                    {"kind": "outcome_ref", "step_id": "b"},
                ],
            }],
            "closing_mode": "none",
        }
        delivery = self.store._delivery_text_v11(world, packet, narration)
        self.assertIn("动作结果没有句号。随后环境继续变化。", delivery)


class MechanicsAndPersistenceTests(CompilerFixture):
    def test_untrained_standard_skill_uses_base_value(self) -> None:
        self.start()
        step = {
            "step_id": "talk",
            "kind": "act",
            "intent": "使用话术",
            "source_fragment": "使用话术",
            "mechanics": ability_mechanic(skill="fast_talk"),
            "transitions": {"success": {"kind": "end"}, "failure": {"kind": "end"}},
        }
        with patch("coc_frame.state_store.random.randint", return_value=1):
            ready = self.compile([program("小明", [step])])
        form = ready["next_call"]["resolution_form"]
        self.assertNotIn("talk", form["locked_check_results"])
        self.assertEqual(form["applicable_stake_by_check"]["talk"]["source"], "default_success")
        self.assertFalse(form["applicable_stake_by_check"]["talk"]["verbatim_lock"])
        frozen = self.store.require_active().world.pending_action_gates[ready["gate_id"]]["checks_by_id"]["talk"]
        self.assertEqual(frozen["target"], 5)
        self.assertEqual(frozen["ability_source"], "standard_base")
        self.assertEqual(frozen["difficulty"], "normal")
        self.assertEqual(frozen["purpose"], "使用话术")

    def test_form_exposes_only_existing_structural_reference_ids(self) -> None:
        self.start()
        ready = self.compile([program("小明", [deterministic_step("ask", "询问身份", "询问身份")])])
        form = ready["next_call"]["resolution_form"]
        self.assertNotIn("creatable_reference_types", form)
        self.assertIn("allowed_reference_ids", form)
        self.assertIn("禁止凭空创建引用", form["effect_policy"])

    def test_unknown_custom_skill_is_spoiler_safe(self) -> None:
        self.start()
        step = {
            "step_id": "x",
            "kind": "act",
            "intent": "使用自定义技能",
            "source_fragment": "使用自定义技能",
            "mechanics": ability_mechanic(skill="not_a_skill"),
            "transitions": {"success": {"kind": "end"}, "failure": {"kind": "end"}},
        }
        response = json.loads(self.engine.handle_tool_call("coc_context_turn", {"operation": "compile", "programs": [program("小明", [step])]}))
        self.assertFalse(response["ok"])
        self.assertNotIn("SECRET", json.dumps(response, ensure_ascii=False))

    def test_sanity_result_is_locked_per_character(self) -> None:
        self.start(("小明", "小红"))
        san = {
            "kind": "sanity",
            "request": {
                "kind": "check",
                "source": {"id": "creature", "label": "怪物"},
                "loss": {"success": "0", "failure": "1d6"},
                "day_id": "day-1",
                "bout_mode": "summary",
                "reason": "角色看清怪物",
            },
        }
        rows = []
        for name, step_id in (("小明", "san-ming"), ("小红", "san-hong")):
            rows.append(program(name, [{"step_id": step_id, "kind": "act", "intent": "直视怪物", "source_fragment": "直视怪物", "mechanics": san, "transitions": {"completed": {"kind": "end"}}}]))
        with patch("coc_frame.state_store.random.randint", side_effect=[80, 3, 20]):
            ready = self.compile(rows)
        gate = self.store.require_active().world.pending_action_gates[ready["gate_id"]]
        self.assertEqual(set(gate["sanity_by_id"]), {"san-ming", "san-hong"})
        self.assertNotEqual(gate["sanity_by_id"]["san-ming"]["check_roll"]["total"], gate["sanity_by_id"]["san-hong"]["check_roll"]["total"])

    def test_save_resume_preserves_program_gate_and_frozen_roll(self) -> None:
        self.start()
        step = {"step_id": "check", "kind": "act", "intent": "检查", "source_fragment": "检查", "mechanics": ability_mechanic(), "transitions": {"success": {"kind": "end"}, "failure": {"kind": "end"}}}
        with patch("coc_frame.state_store.random.randint", return_value=20):
            ready = self.compile([program("小明", [step])])
        frozen = self.store.require_active().world.pending_action_gates[ready["gate_id"]]["checks_by_id"]["check"]["total"]
        saved = self.store.session("save", label="v6", close=True, dialogue_turn=2)
        self.store.session("resume", save_id=saved["id"], dialogue_turn=3, dialogue_session_id="new")
        state = self.store.require_active()
        self.assertEqual(state.schema_version, 6)
        self.assertEqual(state.world.pending_action_gates[ready["gate_id"]]["checks_by_id"]["check"]["total"], frozen)

    def test_rule_lookup_is_read_only(self) -> None:
        self.start()
        before = self.store.state_path.read_bytes()
        response = json.loads(self.engine.handle_tool_call("coc_context_rules", {"source_id": "keeper-07-chase", "query": "行动点"}))
        self.assertTrue(response["ok"], response)
        self.assertEqual(before, self.store.state_path.read_bytes())

    def test_assembler_routes_active_program_destination(self) -> None:
        self.start()
        travel = {"step_id": "go", "kind": "travel", "intent": "前往 B", "source_fragment": "前往 B", "travel": {"to": "b.md"}, "transitions": {"arrived": {"kind": "end"}, "blocked": {"kind": "end"}, "traveling": {"kind": "end"}}}
        self.compile([program("小明", [travel])])
        assembled = FrameAssembler(self.coc).assemble([{"role": "user", "content": "小明前往 B"}], conversation_messages=[{"role": "user", "content": "小明前往 B"}])
        text = "\n".join(str(row.get("content", "")) for row in assembled.messages)
        self.assertIn("VISIBLE b.md", text)
        self.assertIn("intent_programs", text)


if __name__ == "__main__":
    unittest.main()
