from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator

try:
    from test_compiler_v6 import CompilerFixture, ability_mechanic, deterministic_step, ordinary_concept, program
except ModuleNotFoundError:
    from tests.test_compiler_v6 import CompilerFixture, ability_mechanic, deterministic_step, ordinary_concept, program

from coc_frame.assembler import FrameAssembler
from coc_frame.character_creation import default_character_creation_policy
from coc_frame.character_store import profile_from_character
from coc_frame.contracts import get_tool_schemas
from coc_frame.dialogue import current_turn_contract
from coc_frame.model import ContextState


def checked_step(step_id: str = "check", *, hidden: bool = False, skill: str = "spot_hidden") -> dict:
    mechanics = ability_mechanic(skill=skill)
    if hidden:
        mechanics["hidden"] = True
    return {
        "step_id": step_id,
        "kind": "act",
        "intent": "解决一个不确定问题",
        "source_fragment": "检查",
        "mechanics": mechanics,
        "transitions": {"success": {"kind": "end"}, "failure": {"kind": "end"}, "fumble": {"kind": "end"}},
    }


class LifecycleAndContractTests(CompilerFixture):
    def test_generic_idle_bootstrap_catalogs_all_three_resource_kinds(self) -> None:
        contract = current_turn_contract([], "我想进行一次跑团", lifecycle="idle")
        self.assertEqual(
            contract["default_catalog_call"],
            {
                "tool": "coc_context_catalog",
                "arguments": {"kinds": ["modules", "characters", "saves"]},
            },
        )

    def test_exact_idle_resources_issue_one_setup_call_without_recatalog(self) -> None:
        contract = current_turn_contract(
            [{"role": "user", "content": "死者的顿足舞，小红和小明"}],
            "死者的顿足舞，小红和小明",
            lifecycle="idle",
            idle_resources={
                "modules": [{"id": "顿足舞", "title": "死者的顿足舞"}, {"id": "雾港来信", "title": "雾港来信"}],
                "characters": [{"name": "小明"}, {"name": "小红"}, {"name": "棋子"}],
            },
        )
        self.assertEqual(contract["mode"], "select_exact_idle_resources")
        self.assertEqual(contract["allowed_tools"], ["coc_context_setup"])
        self.assertEqual(
            contract["next_call"],
            {
                "tool": "coc_context_setup",
                "arguments": {"operation": "select", "module": "顿足舞", "characters": ["小红", "小明"]},
            },
        )
        self.assertIn("Do not catalog again", contract["instruction"])

    def test_catalog_setup_and_session_lifecycle(self) -> None:
        catalog = self.store.catalog(["modules", "characters", "saves"])
        self.assertEqual(catalog["next_step"], "show_catalog")
        self.assertEqual(catalog["modules"][0]["id"], "demo")
        self.assertIn("可用角色", catalog["delivery_text"])
        self.assertIn("小明", catalog["delivery_text"])
        self.start(("小明", "小红"))
        saved = self.store.session("save", label="compiler", close=True, dialogue_turn=2)
        self.assertEqual(self.store.load_state().lifecycle_state, "idle")
        resumed = self.store.session("resume", save_id=saved["id"], dialogue_turn=3, dialogue_session_id="again")
        self.assertEqual(resumed["next_step"], "narrate_resume")

    def test_wrong_lifecycle_operations_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            self.store.session("save")
        self.start()
        with self.assertRaises(ValueError):
            self.store.setup("begin_character")
        with self.assertRaises(ValueError):
            self.store.session("resume", save_id="missing")

    def test_character_creation_is_canonical_and_never_overwrites(self) -> None:
        self.store.setup("begin_character", dialogue_turn=1)
        character = {
                "name": "新角色",
                "occupation": "记者",
                "attributes": {"STR": 40, "CON": 50, "SIZ": 50, "DEX": 60, "APP": 55, "INT": 70, "POW": 60, "EDU": 75},
                "luck": 45,
                "skills": {"侦查": 65},
                "background": {"description": "调查记者", "belief": "事实可被查明"},
                "equipment": [],
                "weapons": [],
            }
        result = self.store.setup(
            "finalize_character",
            character=character,
            concept_assessment=ordinary_concept(),
            add_to_session=True,
            dialogue_turn=2,
        )
        self.assertIn("新角色", result["setup"]["characters"])
        self.assertTrue((self.coc / "saves/characters/新角色/character.json").is_file())
        with self.assertRaises(FileExistsError):
            self.store._finalize_character(character, ordinary_concept(), default_character_creation_policy())

    def test_character_creation_contract_requires_semantic_assessment(self) -> None:
        schema = next(row["parameters"] for row in get_tool_schemas() if row["name"] == "coc_context_setup")
        validator = Draft202012Validator(schema)
        update_errors = list(validator.iter_errors({"operation": "update_character", "patch": {"occupation": "记者"}}))
        finalize_errors = list(
            validator.iter_errors(
                {
                    "operation": "finalize_character",
                    "character": {
                        "name": "甲",
                        "occupation": "记者",
                        "attributes": {"STR": 50, "CON": 50, "SIZ": 50, "DEX": 50, "APP": 50, "INT": 50, "POW": 50, "EDU": 50},
                        "luck": 50,
                        "skills": {},
                        "background": {"理念": "求真", "重要之人": "家人"},
                        "equipment": [],
                    },
                    "add_to_session": True,
                }
            )
        )
        self.assertTrue(update_errors)
        self.assertTrue(finalize_errors)

    def test_character_creation_mode_precedes_other_missing_setup_choices(self) -> None:
        contract = current_turn_contract(
            [],
            "她其实只是普通舞台演员",
            lifecycle="preparing",
            missing=["module", "characters"],
            character_creation_active=True,
        )
        self.assertEqual(contract["mode"], "build_character")
        self.assertIn("concept_assessment", contract["instruction"])
        self.assertIn("Do not match keywords", contract["instruction"])

    def test_manifest_character_policy_rejects_schema_drift(self) -> None:
        path = self.coc / "build/guides/demo/manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["character_creation_policy"]["keyword_blacklist"] = ["magic"]
        path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unknown or missing fields"):
            self.store.load_manifest("demo")

    def test_otherworldly_supernatural_concept_is_rejected_atomically(self) -> None:
        concept = ordinary_concept(summary="来自其他世界并实际拥有超自然力量")
        concept.update(
            origin_type="otherworldly",
            capability_tier="supernatural",
            supernatural_traits=["spellcasting", "supernatural_resistance"],
            background_mechanical_claims=["san_loss_reduction"],
        )
        response = json.loads(
            self.engine.handle_tool_call(
                "coc_context_setup",
                {
                    "operation": "begin_character",
                    "patch": {"name": "魔法小红", "occupation": "异世界来客"},
                    "concept_assessment": concept,
                },
            )
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error_code"], "character_concept_not_allowed")
        self.assertEqual(response["next_step"], "wait_for_player")
        self.assertIn("超自然", response["error"])
        self.assertEqual(self.store.load_state().lifecycle_state, "idle")
        self.assertFalse((self.coc / "saves/characters/魔法小红/character.json").exists())

    def test_non_supernatural_setting_conflict_is_also_rejected(self) -> None:
        concept = ordinary_concept(summary="能力普通但身份履历与模组社会设定冲突")
        concept.update(setting_fit="incompatible", setting_conflicts=["social_or_occupational", "biographical"])
        response = json.loads(
            self.engine.handle_tool_call(
                "coc_context_setup",
                {
                    "operation": "begin_character",
                    "patch": {"name": "冲突角色", "occupation": "不符合当前社会设定的身份"},
                    "concept_assessment": concept,
                },
            )
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error_code"], "character_concept_not_allowed")
        self.assertIn("社会或职业身份", response["error"])

    def test_character_policy_does_not_match_natural_language_keywords(self) -> None:
        response = json.loads(
            self.engine.handle_tool_call(
                "coc_context_setup",
                {
                    "operation": "begin_character",
                    "patch": {
                        "name": "舞台演员",
                        "occupation": "魔法少女扮演者",
                        "background": {
                            "description": "以异世界来客为舞台人设",
                            "belief": "所有魔法都是不具超自然效果的表演",
                        },
                    },
                    "concept_assessment": ordinary_concept(summary="使用幻想舞台人设、没有真实超自然能力的人类演员"),
                },
            )
        )
        self.assertTrue(response["ok"])
        self.assertEqual(response["result"]["next_step"], "continue_character")
        self.assertEqual(self.store.load_state().setup.character_draft["occupation"], "魔法少女扮演者")

    def test_unclassified_or_supernatural_custom_skill_is_rejected(self) -> None:
        self.store.setup("begin_character")
        character = {
            "name": "能力者",
            "occupation": "调查员",
            "attributes": {"STR": 40, "CON": 50, "SIZ": 50, "DEX": 60, "APP": 55, "INT": 70, "POW": 60, "EDU": 75},
            "luck": 45,
            "skills": {"魔力": 80},
            "background": {"description": "普通身份", "belief": "依赖真实力量"},
            "equipment": [],
            "weapons": [],
        }
        incomplete = ordinary_concept(summary="声称拥有额外能力但未分类")
        response = json.loads(
            self.engine.handle_tool_call(
                "coc_context_setup",
                {"operation": "finalize_character", "character": character, "concept_assessment": incomplete, "add_to_session": True},
            )
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error_code"], "character_concept_incomplete")

        supernatural = ordinary_concept(
            summary="把自定义技能作为真实超自然能力",
            nonstandard_skills=[{"label": "魔力", "category": "supernatural_capability"}],
        )
        supernatural.update(capability_tier="supernatural", supernatural_traits=["spellcasting"])
        response = json.loads(
            self.engine.handle_tool_call(
                "coc_context_setup",
                {"operation": "finalize_character", "character": character, "concept_assessment": supernatural, "add_to_session": True},
            )
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error_code"], "character_concept_not_allowed")
        self.assertFalse((self.coc / "saves/characters/能力者/character.json").exists())

    def test_mundane_custom_specialization_is_allowed_and_persisted(self) -> None:
        self.store.setup("begin_character")
        character = {
            "name": "魔术师",
            "occupation": "舞台魔术师",
            "attributes": {"STR": 40, "CON": 50, "SIZ": 50, "DEX": 60, "APP": 65, "INT": 70, "POW": 50, "EDU": 65},
            "luck": 45,
            "skills": {"艺术与手艺（舞台魔术）": 70},
            "background": {"description": "职业舞台表演者", "belief": "技巧胜过迷信"},
            "equipment": ["扑克牌"],
            "weapons": [],
        }
        concept = ordinary_concept(
            summary="依靠手法和道具表演的现实人类魔术师",
            nonstandard_skills=[{"label": "艺术与手艺（舞台魔术）", "category": "mundane_specialization"}],
        )
        result = self.store.setup(
            "finalize_character",
            character=character,
            concept_assessment=concept,
            add_to_session=True,
        )
        self.assertEqual(result["created_character"], "魔术师")
        profile = self.store.characters.load("魔术师")
        self.assertEqual(profile["concept_assessment"]["capability_tier"], "ordinary_human")
        self.assertIn("角色概念审查", self.store.characters.core_path("魔术师").read_text(encoding="utf-8"))

    def test_module_policy_can_explicitly_allow_supernatural_characters(self) -> None:
        path = self.coc / "build/guides/demo/manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["character_creation_policy"] = {
            "setting_label": "允许超自然玩家角色的测试设定",
            "allowed_origin_types": ["setting_native_human", "otherworldly"],
            "maximum_capability_tier": "supernatural",
            "supernatural_traits": "allowed",
            "background_mechanical_claims": "forbidden",
            "technology": "unrestricted",
            "setting_consistency": "unrestricted",
            "allowed_nonstandard_skill_categories": ["mundane_specialization", "setting_specific", "supernatural_capability"],
        }
        path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        self.store.setup("select", module="demo")
        self.store.setup("begin_character")
        character = {
            "name": "获准能力者",
            "occupation": "异界术士",
            "attributes": {"STR": 40, "CON": 50, "SIZ": 50, "DEX": 60, "APP": 55, "INT": 70, "POW": 80, "EDU": 65},
            "luck": 45,
            "skills": {"秘法": 80},
            "background": {"description": "来自异界", "belief": "术法真实存在"},
            "equipment": [],
            "weapons": [],
        }
        concept = ordinary_concept(
            summary="该测试模组明确允许的异界施法者",
            nonstandard_skills=[{"label": "秘法", "category": "supernatural_capability"}],
        )
        concept.update(
            origin_type="otherworldly",
            capability_tier="supernatural",
            supernatural_traits=["spellcasting"],
        )
        result = self.store.setup(
            "finalize_character",
            character=character,
            concept_assessment=concept,
            add_to_session=True,
        )
        self.assertEqual(result["created_character"], "获准能力者")

    def test_rules_lookup_is_bounded_and_idle_is_rejected(self) -> None:
        idle = json.loads(self.engine.handle_tool_call("coc_context_rules", {"source_id": "keeper-07-chase", "query": "行动点"}))
        self.assertFalse(idle["ok"])
        self.start()
        found = json.loads(self.engine.handle_tool_call("coc_context_rules", {"source_id": "keeper-07-chase", "query": "行动点"}))
        self.assertTrue(found["ok"])
        self.assertLessEqual(len(found["result"].get("excerpts", [])), 3)

    def test_public_errors_never_echo_keeper_sources(self) -> None:
        self.start()
        response = json.loads(self.engine.handle_tool_call("coc_context_turn", {"operation": "compile", "programs": []}))
        text = json.dumps(response, ensure_ascii=False)
        self.assertFalse(response["ok"])
        self.assertNotIn("SECRET", text)
        self.assertNotIn("KEEPER OVERVIEW", text)

    def test_stale_form_is_resigned_without_reroll(self) -> None:
        self.start(("小明", "小红"))
        state = self.store.require_active()
        state.world.character_whereabouts["小红"] = {"status": "at_scene", "scene_id": "b.md", "position_note": "B"}
        state.world.scene_records["b.md"] = {"status": "active", "phase": "exploration", "npc_ids": [], "summary": "", "rule_bundle_ids": []}
        self.store.save(state)
        with patch("coc_frame.state_store.random.randint", return_value=31):
            first = self.compile([program("小明", [checked_step("first")])])
        old = deepcopy(first["next_call"])
        frozen = self.store.require_active().world.pending_action_gates[first["gate_id"]]["checks_by_id"]["first"]["total"]
        self.compile([program("小红", [deterministic_step("second", "调查 B", "调查 B")])], turn=3)
        refreshed = self.store.pending_next_call(first["gate_id"])
        self.assertNotEqual(old["arguments"]["state_version"], refreshed["arguments"]["state_version"])
        self.assertEqual(self.store.require_active().world.pending_action_gates[first["gate_id"]]["checks_by_id"]["first"]["total"], frozen)

    def test_form_hash_and_version_are_atomic_guards(self) -> None:
        self.start()
        ready = self.compile([program("小明", [deterministic_step("a", "观察", "观察")])])
        args = deepcopy(ready["next_call"]["arguments"])
        before = self.store.state_path.read_bytes()
        args["form_hash"] = "wrong"
        with self.assertRaises(ValueError):
            self.store.resolve(**args, dialogue_turn=2)
        self.assertEqual(before, self.store.state_path.read_bytes())

    def test_turn_contract_short_circuits_after_resolve(self) -> None:
        payload = {"ok": True, "result": {"status": "resolved", "delivery_text": "committed"}}
        messages = [{"role": "user", "content": "调查"}, {"role": "tool", "name": "coc_context_resolve", "content": json.dumps(payload)}]
        contract = current_turn_contract(messages, "调查", lifecycle="active")
        self.assertFalse(contract["tool_calls_allowed"])
        self.assertEqual(contract["delivery_text"], "committed")

    def test_compile_contract_requires_action_preflight_before_tool_use(self) -> None:
        contract = current_turn_contract([], "小明拿着不存在的步枪开火", lifecycle="active")
        self.assertIn("PREFLIGHT_FIRST", contract["instruction"])
        self.assertIn("CHARACTER RESOURCE AUTHORITY", contract["instruction"])
        self.assertIn("required_resources", contract["instruction"])
        self.assertIn("zero tool calls", contract["reasoning_policy"])

    def test_prepared_confirmation_has_one_exact_default_start_call(self) -> None:
        contract = current_turn_contract([], "确认", lifecycle="preparing", missing=[])
        self.assertEqual(contract["mode"], "start_prepared_session")
        self.assertEqual(
            contract["next_call"],
            {"tool": "coc_context_setup", "arguments": {"operation": "start"}},
        )
        self.assertNotIn("rule_options", contract["next_call"]["arguments"])
        self.assertNotIn("opening", contract["next_call"]["arguments"])

    def test_default_opening_persists_public_motives_for_every_character(self) -> None:
        self.start(("小明", "小红"))
        state = self.store.require_active()
        for character in ("小明", "小红"):
            fact = state.world.world_facts[f"opening-motive:{character}"]
            self.assertIn(character, fact["statement"])
            self.assertEqual(fact["disclosure"]["scope"], "all_characters")

    def test_opening_contract_embeds_exact_public_motives(self) -> None:
        payload = {
            "ok": True,
            "result": {
                "next_step": "narrate_opening",
                "opening": {
                    "hook_id": "default",
                    "premise": "调查员来到测试地点。",
                    "character_motives": {"小明": "调查委托", "小红": "陪同调查"},
                },
            },
        }
        messages = [
            {"role": "user", "content": "确认"},
            {"role": "tool", "name": "coc_context_setup", "content": json.dumps(payload, ensure_ascii=False)},
        ]
        contract = current_turn_contract(messages, "确认", lifecycle="active")
        self.assertEqual(contract["mode"], "narrate_opening")
        self.assertEqual(contract["opening"], payload["result"]["opening"])
        self.assertIn("小明和小红接下来想怎么做？", contract["instruction"])
        self.assertIn("exact public premise", contract["instruction"])

    def test_compile_contract_allows_one_semantic_skill_inference(self) -> None:
        contract = current_turn_contract(
            [{"role": "user", "content": "小明询问陌生人"}],
            "小明询问陌生人",
            lifecycle="active",
        )
        self.assertIn("exactly one ability directly matches", contract["instruction"])
        self.assertIn("one closest ability_ref", contract["instruction"])
        self.assertIn("coercing a resistant person normally maps to intimidate", contract["instruction"])
        self.assertIn("never infers skills from keywords", contract["instruction"])
        self.assertIn("PROGRAM_ROOT_EXACT={character,entry_step_id,steps}", contract["instruction"])
        self.assertIn("never calculate or mention a base/target value", contract["reasoning_policy"])

    def test_delivery_guard_block_restores_last_successful_phase(self) -> None:
        catalog = {
            "ok": True,
            "result": {"next_step": "show_catalog", "delivery_text": "可用模组与角色"},
        }
        blocked = {"error": "当前玩家回合已经结算，只能交付 committed narration。"}
        messages = [
            {"role": "user", "content": "我要玩跑团"},
            {"role": "tool", "name": "coc_context_catalog", "content": json.dumps(catalog, ensure_ascii=False)},
            {"role": "tool", "name": "coc_context_setup", "content": json.dumps(blocked, ensure_ascii=False)},
            {"role": "tool", "name": "coc_context_catalog", "content": json.dumps(blocked, ensure_ascii=False)},
        ]
        contract = current_turn_contract(messages, "我要玩跑团", lifecycle="idle")
        self.assertEqual(contract["mode"], "show_catalog")
        self.assertFalse(contract["tool_calls_allowed"])
        self.assertEqual(contract["delivery_text"], "可用模组与角色")

    def test_delivery_guard_block_without_visible_success_stops_tools(self) -> None:
        blocked = {
            "error": "当前玩家回合的目录/准备步骤已经完成，或唯一修复机会已用尽；请交付当前结果并等待新玩家消息。"
        }
        messages = [
            {"role": "user", "content": "继续"},
            {"role": "tool", "name": "coc_context_turn", "content": json.dumps(blocked, ensure_ascii=False)},
        ]
        contract = current_turn_contract(messages, "继续", lifecycle="active")
        self.assertEqual(contract["mode"], "delivery_guard_terminal")
        self.assertFalse(contract["tool_calls_allowed"])
        self.assertEqual(contract["allowed_tools"], [])


class MechanicsRegressionTests(CompilerFixture):
    def test_hidden_check_has_no_player_visible_check_line(self) -> None:
        self.start()
        with patch("coc_frame.state_store.random.randint", return_value=20):
            ready = self.compile([program("小明", [checked_step(hidden=True)])])
        resolved = self.resolve(ready)
        self.assertNotIn("【检定】", resolved["delivery_text"])

    def test_visible_check_line_contains_character_skill_difficulty_and_roll(self) -> None:
        self.start()
        with patch("coc_frame.state_store.random.randint", return_value=20):
            ready = self.compile([program("小明", [checked_step()])])
        resolved = self.resolve(ready)
        self.assertIn("【检定】小明", resolved["delivery_text"])
        self.assertIn("侦查", resolved["delivery_text"])
        self.assertIn("1D100=20", resolved["delivery_text"])

    def test_fumble_activates_only_the_declared_fumble_branch(self) -> None:
        self.start()
        step = checked_step()
        step["transitions"]["fumble"] = {"kind": "step", "step_id": "mishap"}
        mishap = deterministic_step("mishap", "处理玩家声明的大失败后续", "大失败时处理后续")
        with patch("coc_frame.state_store.random.randint", return_value=100):
            ready = self.compile([program("小明", [step, mishap])])
        form = ready["next_call"]["resolution_form"]
        self.assertEqual(form["locked_step_results"]["check"], "fumble")
        self.assertEqual(form["required_results_for"], ["check", "mishap"])
        self.assertEqual(form["applicable_stake_by_check"]["check"]["source"], "default_failure")

    def test_failed_check_with_push_option_waits_for_real_decision(self) -> None:
        self.start()
        step = checked_step()
        step["mechanics"]["push_stakes"] = {"failure": "孤注一掷失败后局势恶化"}
        step["failure_policy"] = "ask_player"
        with patch("coc_frame.state_store.random.randint", return_value=90):
            waiting = self.compile([program("小明", [step])])
        self.assertEqual(waiting["status"], "awaiting_check_decision")
        self.assertEqual(waiting["next_call"]["operation"], "decide")

    def test_spend_luck_changes_frozen_result_but_not_roll_history(self) -> None:
        self.start()
        state = self.store.require_active()
        state.world.rule_options["luck_spending"] = True
        self.store.save(state)
        step = checked_step()
        step["mechanics"]["push_stakes"] = {"failure": "恶化"}
        step["failure_policy"] = "ask_player"
        with patch("coc_frame.state_store.random.randint", return_value=61):
            waiting = self.compile([program("小明", [step])])
        decided = self.store.turn("decide", gate_id=waiting["gate_id"], decisions=[{"check_id": "check", "choice": "spend_luck", "desired_level": "normal"}], dialogue_turn=3)
        frozen = self.store.require_active().world.pending_action_gates[waiting["gate_id"]]["checks_by_id"]["check"]
        self.assertEqual(decided["status"], "ready_to_resolve")
        self.assertEqual(frozen["adjusted_from"], 61)
        self.assertEqual(frozen["total"], 60)

    def test_push_uses_player_method_and_preserves_original_roll(self) -> None:
        self.start()
        step = checked_step()
        step["mechanics"]["push_stakes"] = {"failure": "孤注一掷失败后局势恶化"}
        step["failure_policy"] = "ask_player"
        with patch("coc_frame.state_store.random.randint", side_effect=[90, 20]):
            waiting = self.compile([program("小明", [step])])
            self.store.turn("decide", gate_id=waiting["gate_id"], decisions=[{"check_id": "check", "choice": "push", "approach": "小明换一个明确方法再次尝试"}], dialogue_turn=3)
        frozen = self.store.require_active().world.pending_action_gates[waiting["gate_id"]]["checks_by_id"]["check"]
        self.assertTrue(frozen["pushed"])
        self.assertEqual(frozen["pushed_from"]["total"], 90)

    def test_development_is_transactional_and_idempotent(self) -> None:
        self.start()
        with patch("coc_frame.state_store.random.randint", return_value=20):
            ready = self.compile([program("小明", [checked_step()])])
        self.resolve(ready)
        with patch("coc_frame.state_store.random.randint", side_effect=[99, 6]):
            developed = self.store.turn("develop", development_id="chapter-1", characters=["小明"], recover_luck=False, dialogue_turn=3)
        repeated = self.store.turn("develop", development_id="chapter-1", characters=["小明"], recover_luck=False, dialogue_turn=4)
        self.assertEqual(developed["status"], "resolved")
        self.assertTrue(repeated["idempotent"])

    def test_sequential_sanity_steps_stop_at_atomic_boundary(self) -> None:
        self.start()
        request = {"kind": "direct_loss", "source": {"id": "horror", "label": "恐怖"}, "loss": "1", "day_id": "day", "bout_mode": "summary", "reason": "目睹恐怖"}
        first = {"step_id": "san-1", "kind": "act", "intent": "面对恐怖", "source_fragment": "面对恐怖", "mechanics": {"kind": "sanity", "request": request}, "transitions": {"completed": {"kind": "step", "step_id": "san-2"}}}
        second = {**deepcopy(first), "step_id": "san-2", "source_fragment": "再次面对恐怖", "transitions": {"completed": {"kind": "end"}}}
        ready = self.compile([program("小明", [first, second])])
        self.assertEqual(ready["next_call"]["resolution_form"]["required_results_for"], ["san-1"])


class StateEffectTests(CompilerFixture):
    def _ready(self) -> dict:
        self.start(("小明", "小红"))
        return self.compile([program("小明", [deterministic_step("act", "执行动作", "执行动作")])])

    def test_world_fact_and_character_belief_remain_separate(self) -> None:
        ready = self._ready()
        effects = [
            {"kind": "world_fact_change", "operation": "upsert", "fact_id": "fact-1", "statement": "客观事实", "subject_refs": [{"type": "character", "id": "小明"}], "disclosure": {"scope": "characters", "character_ids": ["小明"]}},
            {"kind": "character_belief_change", "operation": "upsert", "character": "小明", "belief_id": "belief-1", "statement": "小明的怀疑", "stance": "suspects"},
        ]
        self.resolve(ready, effects=effects)
        world = self.store.require_active().world
        self.assertIn("fact-1", world.world_facts)
        self.assertIn("belief-1", world.character_beliefs["小明"])

    def test_unknown_structural_reference_rolls_back_everything(self) -> None:
        ready = self._ready()
        before = self.store.state_path.read_bytes()
        effect = {"kind": "world_fact_change", "operation": "upsert", "fact_id": "fact-1", "statement": "事实", "subject_refs": [{"type": "npc", "id": "unknown"}], "disclosure": {"scope": "all_characters"}}
        with self.assertRaises(ValueError):
            self.resolve(ready, effects=[effect])
        self.assertEqual(before, self.store.state_path.read_bytes())

    def test_explicit_item_placement_requires_acting_character(self) -> None:
        ready = self._ready()
        effect = {"kind": "item_placement_change", "operation": "place", "item_id": "key", "label": "钥匙", "holder": {"type": "character", "id": "小明"}}
        self.resolve(ready, effects=[effect])
        self.assertEqual(self.store.require_active().world.item_placements["key"]["holder"]["id"], "小明")

    def test_reposition_changes_only_position_note(self) -> None:
        ready = self._ready()
        effect = {"kind": "whereabouts_change", "character": "小明", "status": "repositioned", "scene_id": "a.md", "position_note": "舞台边"}
        self.resolve(ready, effects=[effect])
        where = self.store.require_active().world.character_whereabouts["小明"]
        self.assertEqual(where, {"status": "at_scene", "scene_id": "a.md", "position_note": "舞台边"})

    def test_blocked_travel_keeps_source_scene(self) -> None:
        self.start()
        travel = {"step_id": "go", "kind": "travel", "intent": "前往 B", "source_fragment": "前往 B", "travel": {"to": "b.md"}, "transitions": {"arrived": {"kind": "end"}, "blocked": {"kind": "end"}, "traveling": {"kind": "end"}}}
        ready = self.compile([program("小明", [travel])])
        args = deepcopy(ready["next_call"]["arguments"])
        args["answers"]["step_results"]["go"] = "blocked"
        args["answers"]["step_outcomes"]["go"] = "小明未能离开来源场景。"
        args["answers"]["effects"] = [{"kind": "whereabouts_change", "character": "小明", "status": "blocked", "position_note": "A 场景门边", "basis": "出口被封闭"}]
        block = args["answers"]["narration"]["blocks"][0]
        block["scope"] = {"kind": "scene", "scene_id": "a.md"}
        self.store.resolve(**args, dialogue_turn=2)
        self.assertEqual(self.store.require_active().world.character_whereabouts["小明"]["scene_id"], "a.md")

    def test_mechanical_scene_and_clock_effects_are_distinct(self) -> None:
        ready = self._ready()
        effects = [
            {"kind": "mechanical_change", "character": "小明", "stats": {"hp": 7}},
            {"kind": "scene_record_change", "scene_id": "a.md", "phase": "combat"},
            {"kind": "clock_change", "operation": "set", "countdown_id": "fuse", "remaining_ticks": 3, "scope": {"type": "scenes", "ids": ["a.md"]}},
        ]
        self.resolve(ready, effects=effects)
        world = self.store.require_active().world
        self.assertEqual(world.character_mechanics["小明"]["stats"]["hp"], 7)
        self.assertEqual(world.scene_records["a.md"]["phase"], "combat")
        self.assertIn("fuse", world.global_clock["countdowns"])

    def test_event_ledger_and_structural_index_survive_save_resume(self) -> None:
        ready = self._ready()
        resolved = self.resolve(ready)
        saved = self.store.session("save", label="event", close=True, dialogue_turn=2)
        self.store.session("resume", save_id=saved["id"], dialogue_turn=3, dialogue_session_id="restored")
        events = self.store.relevant_events({"小明"})
        self.assertEqual(events[-1]["event_id"], resolved["event_id"])
        self.assertTrue(self.store.event_index_path.is_file())


class ContextAndDeliveryTests(CompilerFixture):
    def test_route_loads_current_and_program_destination_without_notes(self) -> None:
        self.start()
        travel = {"step_id": "go", "kind": "travel", "intent": "前往 B", "source_fragment": "前往 B", "travel": {"to": "b.md"}, "transitions": {"arrived": {"kind": "end"}, "blocked": {"kind": "end"}, "traveling": {"kind": "end"}}}
        self.compile([program("小明", [travel])])
        frame = FrameAssembler(self.coc).assemble([{"role": "user", "content": "前往 B"}], conversation_messages=[{"role": "user", "content": "前往 B"}])
        text = "\n".join(str(row.get("content", "")) for row in frame.messages)
        self.assertIn("VISIBLE a.md", text)
        self.assertIn("VISIBLE b.md", text)
        self.assertNotIn("核对笔记", text)

    def test_player_known_opening_does_not_include_hidden_scene_prose(self) -> None:
        self.start()
        frame = FrameAssembler(self.coc).assemble([{"role": "user", "content": "为什么来这里？"}], conversation_messages=[{"role": "user", "content": "为什么来这里？"}])
        text = "\n".join(str(row.get("content", "")) for row in frame.messages)
        player_view = text.split("===== PLAYER-KNOWN VIEW", 1)[1].split("===== COMPLETE CURRENT STATE", 1)[0]
        self.assertIn("调查员来到测试地点", player_view)
        self.assertIn('"character_resources"', player_view)
        self.assertNotIn("SECRET a.md", player_view)

    def test_delivery_guard_replaces_output_once_and_blocks_extra_tools(self) -> None:
        module_path = self.repo / "plugins/coc_delivery_guard.py"
        source = Path(__file__).resolve().parents[1] / "plugins/coc_delivery_guard/__init__.py"
        spec = importlib.util.spec_from_file_location("guard_v6_test", source)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        payload = {"ok": True, "result": {"status": "resolved", "delivery_text": "已提交正文"}}
        module._after_tool(tool_name="coc_context_resolve", result=payload, session_id="s", turn_id="1")
        self.assertEqual(module._before_tool(tool_name="coc_context_turn", session_id="s", turn_id="1")["action"], "block")
        self.assertEqual(module._transform(response_text="模型自由输出", session_id="s"), "已提交正文")
        self.assertIsNone(module._transform(response_text="第二次", session_id="s"))

    def test_catalog_delivery_is_deterministic_and_guarded(self) -> None:
        source = Path(__file__).resolve().parents[1] / "plugins/coc_delivery_guard/__init__.py"
        spec = importlib.util.spec_from_file_location("guard_v6_catalog_test", source)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        payload = {"ok": True, "result": {"next_step": "show_catalog", "delivery_text": "可用模组与角色"}}
        module._after_tool(tool_name="coc_context_catalog", result=payload, session_id="catalog", turn_id="1")
        self.assertEqual(module._transform(response_text="漏掉角色的自由输出", session_id="catalog"), "可用模组与角色")

    def test_committed_delivery_frame_is_minimal(self) -> None:
        self.start()
        ready = self.compile([program("小明", [deterministic_step("look", "观察", "观察")])])
        resolved = self.resolve(ready)
        incoming = "观察"
        call_id = "resolve-1"
        messages = [
            {"role": "user", "content": incoming},
            {"role": "assistant", "tool_calls": [{"id": call_id, "function": {"name": "coc_context_resolve", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": call_id, "name": "coc_context_resolve", "content": json.dumps({"ok": True, "result": resolved}, ensure_ascii=False)},
        ]
        frame = FrameAssembler(self.coc).assemble(messages, conversation_messages=messages, incoming_message={"role": "user", "content": incoming})
        text = "\n".join(str(row.get("content", "")) for row in frame.messages)
        self.assertEqual(len(frame.messages), 1)
        self.assertIn('"mode": "deliver_committed"', text)
        self.assertNotIn("SECRET a.md", text)
        self.assertNotIn("STANDARD SKILL CATALOG", text)
        self.assertNotIn("COMPLETE CURRENT STATE", text)

    def test_canonical_contains_ir_dictionary_and_standard_skills(self) -> None:
        self.start()
        frame = FrameAssembler(self.coc).assemble([{"role": "user", "content": "观察"}], conversation_messages=[{"role": "user", "content": "观察"}])
        text = "\n".join(str(row.get("content", "")) for row in frame.messages)
        self.assertIn("V6 STATE AND INTENT IR FIELD DICTIONARY", text)
        self.assertIn("CHARACTER RESOURCE AUTHORITY", text)
        self.assertIn("fast_talk", text)
        self.assertNotIn("fast_talk: 话术 = 5", text)
        self.assertIn("Values are engine-private", text)
        self.assertIn("intent_programs", text)


class PublicSchemaNegativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schemas = {row["name"]: row["parameters"] for row in get_tool_schemas()}


def _base_program() -> dict:
    return {"character": "小明", "entry_step_id": "a", "steps": [{"step_id": "a", "kind": "act", "intent": "观察", "source_fragment": "观察", "mechanics": {"kind": "deterministic"}, "transitions": {"completed": {"kind": "end"}}}]}


def _base_resolve() -> dict:
    return {
        "form_id": "form-1", "state_version": 1, "form_hash": "hash",
        "answers": {
            "step_results": {"a": "completed"}, "step_outcomes": {"a": "完成"}, "sanity_responses": {}, "effects": [],
            "narration": {"blocks": [{"scope": {"kind": "scene", "scene_id": "a.md"}, "characters": ["小明"], "segments": [{"kind": "outcome_ref", "step_id": "a"}]}], "closing_mode": "none"},
        },
    }


SCHEMA_NEGATIVE_CASES: list[tuple[str, dict]] = [
    ("coc_context_catalog", {}),
    ("coc_context_catalog", {"kinds": []}),
    ("coc_context_catalog", {"kinds": ["modules", "modules"]}),
    ("coc_context_catalog", {"kinds": ["unknown"]}),
    ("coc_context_catalog", {"kinds": ["modules"], "extra": True}),
    ("coc_context_setup", {"operation": "select"}),
    ("coc_context_setup", {"operation": "begin_character", "module": "demo"}),
    ("coc_context_setup", {"operation": "update_character"}),
    ("coc_context_setup", {"operation": "update_character", "patch": {}}),
    ("coc_context_setup", {"operation": "finalize_character", "add_to_session": True}),
    ("coc_context_setup", {"operation": "finalize_character", "character": {}, "add_to_session": True}),
    ("coc_context_setup", {"operation": "start", "characters": []}),
    ("coc_context_setup", {"operation": "unknown"}),
    ("coc_context_setup", {"operation": "select", "characters": ["小明", "小明"]}),
    ("coc_context_setup", {"operation": "start", "extra": 1}),
    ("coc_context_turn", {}),
    ("coc_context_turn", {"operation": "compile"}),
    ("coc_context_turn", {"operation": "compile", "programs": []}),
    ("coc_context_turn", {"operation": "continue", "programs": [_base_program()]}),
    ("coc_context_turn", {"operation": "continue", "gate_id": "g", "programs": []}),
    ("coc_context_turn", {"operation": "advance"}),
    ("coc_context_turn", {"operation": "decide", "gate_id": "g", "decisions": []}),
    ("coc_context_turn", {"operation": "decide", "gate_id": "g", "decisions": [{"check_id": "c", "choice": "accept", "cost": 1}]}),
    ("coc_context_turn", {"operation": "revise", "program_id": "p", "command": "replace"}),
    ("coc_context_turn", {"operation": "revise", "program_id": "p", "command": "cancel", "replacement": _base_program()}),
    ("coc_context_turn", {"operation": "develop", "development_id": "d", "characters": [], "recover_luck": False}),
    ("coc_context_turn", {"operation": "develop", "development_id": "d", "characters": ["小明"]}),
    ("coc_context_turn", {"operation": "unknown"}),
    ("coc_context_turn", {"operation": "advance", "continuation_token": "t", "extra": 1}),
    ("coc_context_turn", {"operation": "compile", "programs": [{"character": "小明", "entry_step_id": "a", "steps": []}]}),
]


def _mutated_program(mutator) -> dict:
    value = _base_program()
    mutator(value)
    return {"operation": "compile", "programs": [value]}


PROGRAM_MUTATIONS = [
    lambda p: p.pop("character"),
    lambda p: p.pop("entry_step_id"),
    lambda p: p.pop("steps"),
    lambda p: p.__setitem__("extra", 1),
    lambda p: p.__setitem__("steps", "bad"),
    lambda p: p.__setitem__("steps", [*p["steps"], *[deepcopy(p["steps"][0]) for _ in range(16)]]),
    lambda p: p["steps"][0].pop("step_id"),
    lambda p: p["steps"][0].pop("kind"),
    lambda p: p["steps"][0].pop("intent"),
    lambda p: p["steps"][0].pop("source_fragment"),
    lambda p: p["steps"][0].pop("transitions"),
    lambda p: p["steps"][0].__setitem__("extra", True),
    lambda p: p["steps"][0].__setitem__("kind", "unknown"),
    lambda p: p["steps"][0].__setitem__("step_id", "bad id"),
    lambda p: p["steps"][0].__setitem__("source_fragment", ""),
    lambda p: p["steps"][0].__setitem__("transitions", {}),
    lambda p: p["steps"][0].__setitem__("transitions", {"completed": {"kind": "step"}}),
    lambda p: p["steps"][0].__setitem__("mechanics", {"kind": "unknown"}),
    lambda p: p["steps"][0].__setitem__("mechanics", {"kind": "keeper_ruling", "question": "?", "result_codes": ["one"]}),
    lambda p: p["steps"][0].__setitem__("mechanics", {"kind": "ability_check"}),
    lambda p: p["steps"][0].__setitem__("mechanics", {**ability_mechanic(), "target": 50}),
    lambda p: p["steps"][0].__setitem__("rules_needed", []),
    lambda p: p["steps"][0].__setitem__("effect_templates", []),
    lambda p: p["steps"][0].__setitem__("required_resources", []),
    lambda p: p["steps"][0].__setitem__("required_resources", [{"kind": "carried_item", "item_id": "wrong"}]),
    lambda p: p["steps"][0].__setitem__("event", {"type": "danger"}),
    lambda p: p["steps"][0].__setitem__("failure_policy", "unknown"),
]
SCHEMA_NEGATIVE_CASES.extend(("coc_context_turn", _mutated_program(mutator)) for mutator in PROGRAM_MUTATIONS)

resolve_cases = []
for key in ("form_id", "state_version", "form_hash", "answers"):
    value = _base_resolve(); value.pop(key); resolve_cases.append(value)
value = _base_resolve(); value["operation"] = "resolve"; resolve_cases.append(value)
value = _base_resolve(); value["answers"].pop("effects"); resolve_cases.append(value)
value = _base_resolve(); value["answers"]["effects"] = {}; resolve_cases.append(value)
value = _base_resolve(); value["answers"]["narration"]["closing_mode"] = "later"; resolve_cases.append(value)
value = _base_resolve(); value["answers"]["narration"]["blocks"][0]["segments"] = []; resolve_cases.append(value)
value = _base_resolve(); value["answers"]["extra"] = 1; resolve_cases.append(value)
SCHEMA_NEGATIVE_CASES.extend(("coc_context_resolve", value) for value in resolve_cases)
SCHEMA_NEGATIVE_CASES.extend([
    ("coc_context_rules", {}),
    ("coc_context_rules", {"source_id": "unknown", "query": "规则"}),
    ("coc_context_rules", {"source_id": "keeper-07-chase", "query": "x"}),
    ("coc_context_session", {"operation": "resume"}),
    ("coc_context_session", {"operation": "discard", "confirm": False}),
    ("coc_context_session", {"operation": "save", "save_id": "x"}),
])


def _make_schema_test(index: int, tool: str, arguments: dict):
    def test(self: PublicSchemaNegativeTests) -> None:
        errors = list(Draft202012Validator(self.schemas[tool]).iter_errors(arguments))
        self.assertTrue(errors, f"case {index} unexpectedly passed {tool}: {arguments}")
    return test


for _index, (_tool, _arguments) in enumerate(SCHEMA_NEGATIVE_CASES, 1):
    setattr(PublicSchemaNegativeTests, f"test_schema_rejects_{_index:02d}", _make_schema_test(_index, _tool, _arguments))


if __name__ == "__main__":
    unittest.main()
