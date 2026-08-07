from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_PARENT = REPO_ROOT / "plugins" / "context_engine"
sys.path.insert(0, str(PLUGIN_PARENT))

from coc_frame.assembler import ContextBudgetError, FrameAssembler  # noqa: E402
from coc_frame.engine import CocFrameEngine  # noqa: E402
from coc_frame.dialogue import UncommittedDialogueOverflow, build_dialogue_window  # noqa: E402
from coc_frame.state_store import StateStore  # noqa: E402
from coc_frame import register  # noqa: E402


class ContextFrameFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.repository = Path(self.temporary.name) / "repo"
        self.coc_root = self.repository / "coc"
        (self.coc_root / "scripts").mkdir(parents=True)
        (self.coc_root / "saves" / "characters" / "林雁").mkdir(parents=True)
        (self.repository / "skills" / "coc7e-keeper" / "references").mkdir(parents=True)
        guide = self.coc_root / "build" / "guides" / "测试模组"
        guide.mkdir(parents=True)

        (self.repository / "SOUL.md").write_text("SOUL-STABLE", encoding="utf-8")
        (self.repository / "skills" / "coc7e-keeper" / "SKILL.md").write_text(
            "KEEPER-STABLE", encoding="utf-8"
        )
        references = self.repository / "skills" / "coc7e-keeper" / "references"
        rule_contents = {
            "01-核心检定.md": "CORE-RULE-STABLE",
            "02-角色创建.md": "CREATION-RULE",
            "03-技能表.md": "SKILL-RULE",
            "04-战斗.md": "COMBAT-RULE-EXACT",
            "05-理智与疯狂.md": "SANITY-RULE-EXACT",
            "06-追逐.md": "CHASE-RULE-EXACT",
            "07-怪物速查.md": "MONSTER-RULE",
            "08-治疗与伤害.md": "HEALING-RULE",
            "09-主持要点.md": "KEEPER-RULE",
            "多人模式.md": "MULTIPLAYER-RULE",
        }
        for name, content in rule_contents.items():
            (references / name).write_text(content, encoding="utf-8")
        endgame = self.repository / "skills" / "coc7e-endgame"
        endgame.mkdir(parents=True)
        (endgame / "SKILL.md").write_text("ENDGAME-RULE", encoding="utf-8")

        (guide / "00-总览.md").write_text("MODULE-CANONICAL-TRUTH", encoding="utf-8")
        old_scene = guide / "01-旧场景.md"
        old_scene.write_text("OLD-SCENE-UNIQUE", encoding="utf-8")
        (guide / "02-新场景.md").write_text("NEW-SCENE-UNIQUE", encoding="utf-8")
        (guide / "核对笔记.md").write_text("AUDIT-NOTE", encoding="utf-8")
        (guide / "附录-角色与怪物.md").write_text("NPC-CANONICAL", encoding="utf-8")
        (guide / "manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "id": guide.name,
                    "title": "Test Module",
                    "player_summary": "A spoiler-free test premise.",
                    "entry_scene": old_scene.name,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        character = self.coc_root / "saves" / "characters" / "林雁"
        (character / "core.md").write_text("CHARACTER-CORE-STABLE", encoding="utf-8")
        (character / "state.json").write_text(
            json.dumps({"hp": 11, "san": 58}, ensure_ascii=False), encoding="utf-8"
        )
        second_character = self.coc_root / "saves" / "characters" / "阿瑟"
        second_character.mkdir(parents=True)
        (second_character / "core.md").write_text(
            "SECOND-CHARACTER-CORE", encoding="utf-8"
        )
        (second_character / "state.json").write_text(
            json.dumps({"hp": 10, "san": 50}, ensure_ascii=False), encoding="utf-8"
        )
        live = """# 实时状态（live）· 测试模组

> 最后同步：2026-08-05 20:10 ｜ 场景指针：01-旧场景.md

## 当前场景
- 正在发生：正在调查旧场景。
- 玩家已知线索（可展示）：旧钥匙
- 守秘人未揭示（禁止进入玩家选项）：幕后人

## 调查员
| 角色 | HP | SAN | MP | Luck | 状态 |
|---|---|---|---|---|---|
| 林雁 | 11/11 | 58 | 12 | 45 | 正常 |

## 待办 / 出口
- 找到新场景入口

## 本场简史
-
"""
        (self.coc_root / "saves" / "live.md").write_text(live, encoding="utf-8")
        self.store = StateStore(self.coc_root)
        self.store.load()
        self.engine = CocFrameEngine(self.coc_root)
        self.system = {"role": "system", "content": "SYSTEM-STABLE"}

    def tearDown(self):
        self.temporary.cleanup()

    def select(self, incoming: str, conversation=None, request_extra=None):
        incoming_message = {"role": "user", "content": incoming}
        request = [self.system]
        if request_extra:
            request.extend(request_extra)
        request.append(incoming_message)
        return self.engine.select_context(
            request,
            conversation_messages=conversation or [],
            incoming_message=incoming_message,
            budget_tokens=100_000,
        )

    def restart_multiplayer(self):
        self.store.close_session(confirm=True)
        return self.store.start_session(
            "测试模组",
            play_mode="multiplayer",
            active_players=["林雁", "阿瑟"],
        )


class ContextFrameTests(ContextFrameFixture):
    def test_keeper_prompts_delegate_loaded_sources_to_context_engine(self):
        skill = (REPO_ROOT / "skills" / "coc7e-keeper" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        import_skill = (
            REPO_ROOT / "skills" / "coc-module-import" / "SKILL.md"
        ).read_text(encoding="utf-8")
        soul = (REPO_ROOT / "SOUL.md").read_text(encoding="utf-8")
        self.assertIn("已启用 `coc_frame`（优先）", skill)
        self.assertIn("禁止再用 `skill_view`、`read_file`", skill)
        self.assertIn("调用 `coc_context_set_route`", skill)
        self.assertIn("未启用 `coc_frame`（fallback）", skill)
        self.assertIn("idle / bootstrap / 准备大厅", skill)
        self.assertIn("不得手工修改 `context_state.json` 或 `live.md`", skill)
        self.assertIn("`coc_context_list_modules`", skill)
        self.assertIn("coc_context_prepare_session", skill)
        self.assertIn("coc_context_begin_session", skill)
        self.assertIn("coc_context_save_session", skill)
        self.assertIn("coc_context_submit_actions", skill)
        self.assertIn("coc_context_resolve_cycle", skill)
        self.assertIn("## manifest.json 规范", import_skill)
        self.assertIn("禁止再用 `skill_view`、`read_file`", soul)
        self.assertIn("`coc_context_transition_scene`", soul)
        self.assertIn("`coc_context_save_session`", soul)
        self.assertIn("`coc_context_submit_actions`", soul)
        self.assertIn("`coc_context_resolve_cycle`", soul)

    def test_example_manifest_points_to_existing_entry_scene(self):
        example = REPO_ROOT / "examples" / "雾港来信"
        manifest = json.loads(
            (example / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["schema_version"], 1)
        self.assertEqual(manifest["id"], example.name)
        self.assertTrue((example / "00-总览.md").is_file())
        self.assertTrue((example / manifest["entry_scene"]).is_file())

    def test_uninitialized_route_fails_closed_and_preserves_current_input(self):
        (self.coc_root / "saves" / "context_state.json").unlink()
        (self.coc_root / "saves" / "live.md").unlink()
        selected = self.select("我要开始一局新游戏")
        joined = "\n".join(str(message.get("content", "")) for message in selected)
        self.assertIn("coc-context-error", joined)
        self.assertIn("bootstrap", joined)
        self.assertIn("我要开始一局新游戏", joined)
        self.assertNotIn("MODULE-CANONICAL-TRUTH", joined)

    def test_bootstrap_failure_preserves_current_turn_tool_result(self):
        (self.coc_root / "saves" / "context_state.json").unlink()
        (self.coc_root / "saves" / "live.md").unlink()
        incoming = {"role": "user", "content": "请列出可用模组"}
        request = [
            self.system,
            incoming,
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "catalog-1",
                        "type": "function",
                        "function": {
                            "name": "coc_context_list_modules",
                            "arguments": "{}",
                        },
                    }
                ],
            },
            {
                "role": "tool",
                "name": "coc_context_list_modules",
                "tool_call_id": "catalog-1",
                "content": "CATALOG-RESULT-UNIQUE",
            },
        ]
        selected = self.engine.select_context(
            request,
            conversation_messages=[],
            incoming_message=incoming,
            budget_tokens=100_000,
        )
        joined = "\n".join(str(message.get("content", "")) for message in selected)
        self.assertIn("coc-context-error", joined)
        self.assertIn("CATALOG-RESULT-UNIQUE", joined)
        self.assertIn("不得重复调用已成功的工具", joined)
        self.assertNotIn("MODULE-CANONICAL-TRUTH", joined)

    def test_three_frames_keep_stable_prefix(self):
        first = self.select("我查看窗户")
        second = self.select("我检查门锁")
        self.assertEqual(len(first), 4)  # system + canonical + route + volatile
        self.assertEqual(first[0], second[0])
        self.assertEqual(first[1], second[1])
        self.assertEqual(first[2], second[2])
        self.assertNotEqual(first[3], second[3])
        self.assertIn("MODULE-CANONICAL-TRUTH", first[1]["content"])
        self.assertIn("OLD-SCENE-UNIQUE", first[2]["content"])

    def test_dynamic_state_change_only_invalidates_volatile_frame(self):
        first = self.select("我查看窗户")
        self.store.commit(character_states={"林雁": {"hp": 7}})
        second = self.select("我查看窗户")
        self.assertEqual(first[1], second[1])
        self.assertEqual(first[2], second[2])
        self.assertNotEqual(first[3], second[3])
        self.assertIn('"hp": 7', second[3]["content"])

    def test_combat_rule_is_present_once_and_route_is_cached(self):
        self.store.set_route(phase="combat")
        first = self.select("我攻击它")
        second = self.select("我进行闪避")
        self.assertEqual(first[2], second[2])
        self.assertEqual(first[2]["content"].count("COMBAT-RULE-EXACT"), 1)
        self.assertEqual(second[2]["content"].count("COMBAT-RULE-EXACT"), 1)

    def test_play_mode_must_be_explicit_and_multiplayer_rule_loads_automatically(self):
        self.store.close_session(confirm=True)
        prepared = json.loads(
            self.engine.handle_tool_call(
                "coc_context_prepare_session",
                {"module": "测试模组", "active_players": ["林雁", "阿瑟"]},
            )
        )
        self.assertEqual(prepared["result"]["missing"], ["play_mode"])
        lobby = self.select("开始吧")
        lobby_text = "\n".join(str(message.get("content", "")) for message in lobby)
        self.assertIn("主动询问", lobby_text)
        self.assertNotIn("MULTIPLAYER-RULE", lobby_text)

        ready = json.loads(
            self.engine.handle_tool_call(
                "coc_context_prepare_session", {"play_mode": "multiplayer"}
            )
        )
        self.assertEqual(ready["result"]["status"], "ready")
        begun = json.loads(
            self.engine.handle_tool_call("coc_context_begin_session", {})
        )
        self.assertTrue(begun["ok"])
        self.assertEqual(begun["state"]["play_mode"], "multiplayer")
        self.assertEqual(begun["state"]["rule_bundles"], [])

        first = self.select("【林雁】我观察门口")
        second = self.select("【阿瑟】我检查桌面")
        self.assertEqual(first[2], second[2])
        self.assertEqual(first[2]["content"].count("MULTIPLAYER-RULE"), 1)
        self.assertIn("MULTIPLAYER ADVANCE GUARD", first[3]["content"])

    def test_two_characters_in_solo_mode_do_not_enable_multiplayer_rules(self):
        self.store.close_session(confirm=True)
        self.store.start_session(
            "测试模组",
            play_mode="solo",
            active_players=["林雁", "阿瑟"],
        )
        selected = self.select("我控制两名调查员")
        self.assertNotIn("MULTIPLAYER-RULE", selected[2]["content"])

    def test_multiplayer_action_gate_blocks_progress_until_every_pc_declares(self):
        state = self.restart_multiplayer()
        self.assertEqual(state.phase, "exploration")
        with self.assertRaises(ValueError) as blocked_move:
            self.store.transition_scene("02-新场景.md")
        self.assertIn("收齐全体动作", str(blocked_move.exception))
        with self.assertRaises(ValueError) as blocked_phase:
            self.store.set_route(phase="combat")
        self.assertIn("begin_resolution", str(blocked_phase.exception))
        with self.assertRaises(ValueError) as blocked_fact:
            self.store.commit(known_clues_add=["过早推进的线索"])
        self.assertIn("collecting", str(blocked_fact.exception))

        first = self.store.update_action_cycle(
            "declare", character="林雁", action="检查旧门"
        )
        self.assertEqual(first["action_gate"]["missing_players"], ["阿瑟"])
        with self.assertRaises(ValueError) as incomplete:
            self.store.update_action_cycle("begin_resolution")
        self.assertIn("阿瑟", str(incomplete.exception))

        self.store.update_action_cycle(
            "declare", character="阿瑟", action="守住走廊"
        )
        begun = self.store.update_action_cycle("begin_resolution")
        self.assertEqual(begun["action_gate"]["status"], "resolving")
        batch = begun["action_gate"]["last_resolved"]
        self.assertEqual(
            batch["by_scene"]["01-旧场景.md"]["actions"],
            {"林雁": "检查旧门", "阿瑟": "守住走廊"},
        )
        self.store.commit(known_clues_add=["结算后线索"])

        pending = self.store.update_action_cycle(
            "complete",
            resolution_summary="林雁发现门锁划痕；阿瑟守住走廊，没有遭遇袭击。",
        )
        self.assertEqual(pending["action_gate"]["number"], 1)
        self.assertEqual(pending["action_gate"]["status"], "resolving")
        self.assertTrue(pending["action_gate"]["completion_pending"])
        with self.assertRaises(ValueError) as duplicate_next_cycle:
            self.store.update_action_cycle(
                "declare", character="阿瑟", action="再次守住走廊"
            )
        self.assertIn("统一结算", str(duplicate_next_cycle.exception))
        self.assertTrue(
            self.store.finalize_action_cycle_delivery(
                "林雁发现门锁划痕；阿瑟守住走廊，没有遭遇袭击。"
            )
        )
        completed = self.store.load().context_view()
        self.assertEqual(completed["action_gate"]["number"], 2)
        self.assertEqual(
            completed["action_gate"]["missing_players"], ["林雁", "阿瑟"]
        )

    def test_split_party_loads_every_live_scene_and_keeps_routes_separate(self):
        self.restart_multiplayer()
        self.store.update_action_cycle("declare", character="林雁", action="下楼")
        self.store.update_action_cycle("declare", character="阿瑟", action="留守")
        self.store.update_action_cycle("begin_resolution")
        moved = self.store.move_players(
            ["林雁"],
            "02-新场景.md",
            expected_scene="01-旧场景.md",
        )
        self.assertEqual(moved.player_locations["林雁"], "02-新场景.md")
        self.assertEqual(moved.player_locations["阿瑟"], "01-旧场景.md")
        self.assertEqual(set(moved.scene_groups()), {"01-旧场景.md", "02-新场景.md"})

        with self.assertRaises(ValueError) as ambiguous:
            self.store.set_route(phase="combat")
        self.assertIn("必须显式指定 scene", str(ambiguous.exception))
        self.store.set_route(scene="01-旧场景.md", phase="combat")
        self.store.commit(
            scene_summaries={
                "01-旧场景.md": "阿瑟在走廊遭遇威胁",
                "02-新场景.md": "林雁进入地下区域",
            }
        )

        selected = self.select("继续统一结算")
        route = selected[2]["content"]
        self.assertEqual(route.count("OLD-SCENE-UNIQUE"), 1)
        self.assertEqual(route.count("NEW-SCENE-UNIQUE"), 1)
        self.assertEqual(route.count("MULTIPLAYER-RULE"), 1)
        self.assertEqual(route.count("COMBAT-RULE-EXACT"), 1)
        volatile = selected[3]["content"]
        self.assertIn('"林雁": "02-新场景.md"', volatile)
        self.assertIn('"阿瑟": "01-旧场景.md"', volatile)
        self.assertIn("阿瑟在走廊遭遇威胁", volatile)
        live = (self.coc_root / "saves" / "live.md").read_text(encoding="utf-8")
        self.assertIn("| 林雁 | 02-新场景.md |", live)
        self.assertIn("| 阿瑟 | 01-旧场景.md |", live)

        with self.assertRaises(ValueError) as split_transition:
            self.store.transition_scene("02-新场景.md")
        self.assertIn("分头行动", str(split_transition.exception))

    def test_action_cycle_complete_requires_committed_dialogue(self):
        self.restart_multiplayer()
        self.store.update_action_cycle("declare", character="林雁", action="调查")
        self.store.update_action_cycle("declare", character="阿瑟", action="警戒")
        self.store.update_action_cycle("begin_resolution")
        messages = [{"role": "user", "content": "两人的动作都已结算"}]
        rejected = json.loads(
            self.engine.handle_tool_call(
                "coc_context_action_cycle",
                {"operation": "complete"},
                messages=messages,
            )
        )
        self.assertFalse(rejected["ok"])
        self.assertIn("coc_context_commit", rejected["error"])
        committed = json.loads(
            self.engine.handle_tool_call("coc_context_commit", {}, messages=messages)
        )
        self.assertTrue(committed["ok"])
        completed = json.loads(
            self.engine.handle_tool_call(
                "coc_context_action_cycle",
                {
                    "operation": "complete",
                    "resolution_summary": "林雁完成调查；阿瑟保持警戒。",
                },
                messages=messages,
            )
        )
        self.assertTrue(completed["ok"])
        self.assertEqual(completed["result"]["action_gate"]["number"], 1)
        self.assertTrue(
            completed["result"]["action_gate"]["completion_pending"]
        )
        self.engine.on_turn_complete(
            messages
            + [
                {
                    "role": "assistant",
                    "content": "林雁完成调查；阿瑟保持警戒。",
                }
            ],
            failed=False,
            interrupted=False,
        )
        self.assertEqual(self.store.load().action_gate()["number"], 2)

    def test_submit_actions_batches_current_message_and_auto_begins(self):
        self.restart_multiplayer()
        first = self.store.submit_actions(
            [{"character": "林雁", "action": "观察海芋"}]
        )
        self.assertEqual(first["status"], "collecting")
        self.assertEqual(first["missing_players"], ["阿瑟"])
        self.assertEqual(first["next_step"], "STOP_AND_ASK_MISSING_PLAYERS")

        second = self.store.submit_actions(
            [{"character": "阿瑟", "action": "检查抽屉"}]
        )
        self.assertEqual(second["status"], "resolving")
        self.assertTrue(second["began_resolution"])
        self.assertEqual(second["missing_players"], [])
        self.assertEqual(
            set(second["by_scene"]["01-旧场景.md"]["actions"]),
            {"林雁", "阿瑟"},
        )
        self.assertNotIn("known_clues", second)

    def test_resolve_cycle_fast_path_splits_party_in_one_atomic_call(self):
        self.restart_multiplayer()
        messages = [
            {
                "role": "user",
                "content": "【林雁】去新场景；【阿瑟】留在旧场景继续调查",
            }
        ]
        result = json.loads(
            self.engine.handle_tool_call(
                "coc_context_resolve_cycle",
                {
                    "actions": [
                        {"character": "林雁", "action": "前往新场景"},
                        {"character": "阿瑟", "action": "留守调查"},
                    ],
                    "movements": [
                        {
                            "players": ["林雁"],
                            "next_scene": "新场景",
                            "expected_scene": "旧场景",
                        }
                    ],
                    "route_updates": [
                        {"scene": "新场景", "phase": "exploration"}
                    ],
                    "commit": {
                        "known_clues_add": ["林雁已抵达新场景"],
                        "scene_summaries": {
                            "旧场景": "阿瑟留在旧场景调查",
                            "新场景": "林雁抵达新场景",
                        },
                    },
                    "resolution_summary": (
                        "林雁已抵达新场景并开始观察；"
                        "阿瑟留在旧场景继续调查。"
                    ),
                },
                messages=messages,
            )
        )
        self.assertTrue(result["ok"])
        compact = result["result"]
        self.assertEqual(compact["status"], "resolving")
        self.assertTrue(compact["completion_pending"])
        self.assertEqual(compact["player_locations"]["林雁"], "02-新场景.md")
        self.assertEqual(compact["player_locations"]["阿瑟"], "01-旧场景.md")
        self.assertEqual(
            compact["next_step"],
            "STOP_TOOLS_AND_OUTPUT_REQUIRED_DELIVERY_VERBATIM",
        )
        self.assertNotIn("known_clues", compact)
        state = self.store.load()
        self.assertIn("林雁已抵达新场景", state.known_clues)
        self.assertEqual(state.action_gate()["number"], 1)

        self.engine.on_turn_complete(
            messages
            + [
                {
                    "role": "assistant",
                    "content": compact["required_delivery"],
                }
            ],
            failed=False,
            interrupted=False,
        )
        self.assertEqual(self.store.load().action_gate()["number"], 2)

    def test_resolve_cycle_rolls_back_everything_when_validation_fails(self):
        self.restart_multiplayer()
        before = self.store.load().to_dict()
        with self.assertRaises(FileNotFoundError):
            self.store.resolve_action_cycle(
                actions=[
                    {"character": "林雁", "action": "前往新场景"},
                    {"character": "阿瑟", "action": "留守调查"},
                ],
                movements=[
                    {"players": ["林雁"], "next_scene": "新场景"}
                ],
                commit={"scene_summaries": {"不存在": "不能写入"}},
                resolution_summary="林雁前往新场景；阿瑟留守调查。",
            )
        after = self.store.load().to_dict()
        self.assertEqual(after, before)

    def test_resolve_cycle_archives_summary_when_every_pc_leaves_scene(self):
        self.restart_multiplayer()
        result = self.store.resolve_action_cycle(
            actions=[
                {"character": "林雁", "action": "前往新场景"},
                {"character": "阿瑟", "action": "与林雁汇合后前往新场景"},
            ],
            movements=[
                {
                    "players": ["林雁", "阿瑟"],
                    "next_scene": "新场景",
                    "expected_scene": "旧场景",
                }
            ],
            commit={
                "scene_summaries": {
                    "旧场景": "两人完成旧场景调查后离开。",
                    "新场景": "两人已经在新场景汇合。",
                }
            },
            resolution_summary="林雁和阿瑟离开旧场景，并在新场景汇合。",
            completion_turn=3,
        )
        self.assertTrue(result["completion_pending"])
        state = self.store.load()
        self.assertEqual(
            state.scene_history["01-旧场景.md"],
            "两人完成旧场景调查后离开。",
        )
        self.assertEqual(
            state.scene_states["02-新场景.md"]["scene_summary"],
            "两人已经在新场景汇合。",
        )
        self.assertNotIn("01-旧场景.md", state.scene_states)

    def test_action_cycle_requires_a_commit_after_resolution_begins(self):
        self.restart_multiplayer()
        self.store.commit(last_committed_turn=1)
        self.store.update_action_cycle("declare", character="林雁", action="调查")
        self.store.update_action_cycle("declare", character="阿瑟", action="警戒")
        self.store.update_action_cycle("begin_resolution")
        with self.assertRaises(ValueError) as stale_commit:
            self.store.update_action_cycle(
                "complete", resolution_summary="林雁完成调查；阿瑟保持警戒。"
            )
        self.assertIn("begin_resolution 后", str(stale_commit.exception))

    def test_next_context_reconciles_a_missed_turn_complete_hook(self):
        self.restart_multiplayer()
        self.store.update_action_cycle("declare", character="林雁", action="调查")
        self.store.update_action_cycle("declare", character="阿瑟", action="警戒")
        self.store.update_action_cycle("begin_resolution")
        messages = [{"role": "user", "content": "【阿瑟】警戒"}]
        self.engine.handle_tool_call("coc_context_commit", {}, messages=messages)
        self.engine.handle_tool_call(
            "coc_context_action_cycle",
            {
                "operation": "complete",
                "resolution_summary": "林雁完成调查；阿瑟保持警戒。",
            },
            messages=messages,
        )

        conversation = messages + [
            {"role": "assistant", "content": "林雁完成调查；阿瑟保持警戒。"}
        ]
        selected = self.select("进入下一轮", conversation=conversation)
        self.assertEqual(self.store.load().action_gate()["number"], 2)
        self.assertIn('"number": 2', selected[-1]["content"])

    def test_tool_loop_prose_cannot_confirm_delivery_early(self):
        self.restart_multiplayer()
        self.store.update_action_cycle("declare", character="林雁", action="调查")
        self.store.update_action_cycle("declare", character="阿瑟", action="警戒")
        self.store.update_action_cycle("begin_resolution")
        current_user = {"role": "user", "content": "【阿瑟】警戒"}
        self.engine.handle_tool_call(
            "coc_context_commit", {}, messages=[current_user]
        )
        summary = "林雁完成调查；阿瑟保持警戒。"
        self.engine.handle_tool_call(
            "coc_context_action_cycle",
            {"operation": "complete", "resolution_summary": summary},
            messages=[current_user],
        )
        conversation = [
            current_user,
            {
                "role": "assistant",
                "content": summary,
                "tool_calls": [
                    {
                        "id": "complete-1",
                        "type": "function",
                        "function": {
                            "name": "coc_context_action_cycle",
                            "arguments": "{}",
                        },
                    }
                ],
            },
            {
                "role": "tool",
                "name": "coc_context_action_cycle",
                "tool_call_id": "complete-1",
                "content": '{"ok": true}',
            },
        ]
        self.engine.select_context(
            [self.system, *conversation],
            conversation_messages=conversation,
            incoming_message=current_user,
            budget_tokens=100_000,
        )
        gate = self.store.load().action_gate()
        self.assertEqual(gate["number"], 1)
        self.assertTrue(gate["completion_pending"])

    def test_action_cycle_does_not_advance_without_visible_resolution(self):
        self.restart_multiplayer()
        self.store.update_action_cycle("declare", character="林雁", action="观察海芋")
        self.store.update_action_cycle("declare", character="阿瑟", action="检查抽屉")
        self.store.update_action_cycle("begin_resolution")
        messages = [{"role": "user", "content": "【阿瑟】检查抽屉"}]
        self.engine.handle_tool_call("coc_context_commit", {}, messages=messages)
        staged = json.loads(
            self.engine.handle_tool_call(
                "coc_context_action_cycle",
                {
                    "operation": "complete",
                    "resolution_summary": (
                        "林雁检查海芋，没有发现额外线索；"
                        "阿瑟从抽屉里找到了沾蓝蜡的铜钥匙。"
                    ),
                },
                messages=messages,
            )
        )
        self.assertTrue(staged["ok"])
        self.engine.on_turn_complete(
            messages
            + [
                {
                    "role": "assistant",
                    "content": "阿瑟的动作已登记。林雁这轮还没声明。",
                }
            ],
            failed=False,
            interrupted=False,
        )
        gate = self.store.load().action_gate()
        self.assertEqual(gate["number"], 1)
        self.assertEqual(gate["status"], "resolving")
        self.assertTrue(gate["completion_pending"])
        self.assertEqual(gate["missing_players"], [])

        with self.assertRaises(ValueError):
            self.store.update_action_cycle(
                "declare", character="阿瑟", action="重复登记到下一轮"
            )
        selected = self.select("刚才林雁不是已经登记动作了吗")
        self.assertIn(
            "林雁检查海芋，没有发现额外线索",
            selected[-1]["content"],
        )

    def test_split_locations_and_action_gate_survive_save_resume(self):
        self.restart_multiplayer()
        self.store.update_action_cycle("declare", character="林雁", action="下楼")
        self.store.update_action_cycle("declare", character="阿瑟", action="留守")
        self.store.update_action_cycle("begin_resolution")
        self.store.move_players(["林雁"], "02-新场景.md")
        self.store.commit(
            scene_summaries={
                "01-旧场景.md": "阿瑟留守旧场景",
                "02-新场景.md": "林雁进入新场景",
            }
        )
        self.store.update_action_cycle(
            "complete", resolution_summary="林雁进入新场景；阿瑟继续留守旧场景。"
        )
        self.store.finalize_action_cycle_delivery(
            "林雁进入新场景；阿瑟继续留守旧场景。"
        )
        saved = self.store.save_session(label="分头存档", close=True)
        restored = self.store.resume_session(saved["id"])
        self.assertEqual(restored.play_mode, "multiplayer")
        self.assertEqual(restored.player_locations["林雁"], "02-新场景.md")
        self.assertEqual(restored.player_locations["阿瑟"], "01-旧场景.md")
        self.assertEqual(restored.action_gate()["number"], 2)
        self.assertEqual(
            restored.action_gate()["missing_players"], ["林雁", "阿瑟"]
        )

    def test_scene_transition_physically_removes_old_scene(self):
        before = self.select("我继续调查")
        canonical_before = before[1]
        self.store.transition_scene(
            "02-新场景.md", expected_scene="01-旧场景.md", scene_summary="旧场景已完成"
        )
        self.assertEqual(self.store.load().scene_history["01-旧场景.md"], "旧场景已完成")
        self.assertEqual(self.store.load().scene_summary, "")
        after = self.select("我进入新场景")
        joined = "\n".join(str(message.get("content", "")) for message in after)
        self.assertNotIn("OLD-SCENE-UNIQUE", joined)
        self.assertIn("NEW-SCENE-UNIQUE", joined)
        self.assertEqual(canonical_before, after[1])
        self.assertIn("场景指针：02-新场景.md", (self.coc_root / "saves" / "live.md").read_text(encoding="utf-8"))

    def test_scene_transition_sets_a_hard_dialogue_boundary(self):
        old_conversation = [
            {"role": "user", "content": "OLD-DIALOGUE-UNIQUE 我调查旧场景"},
            {"role": "assistant", "content": "旧场景的逐字回应"},
        ]
        result = json.loads(
            self.engine.handle_tool_call(
                "coc_context_transition_scene",
                {
                    "next_scene": "02-新场景.md",
                    "expected_scene": "01-旧场景.md",
                    "scene_summary": "旧场景摘要仍然保留",
                },
                messages=old_conversation,
            )
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"]["dialogue_floor_turn"], 1)
        selected = self.select("进入新场景", conversation=old_conversation)
        joined = "\n".join(str(message.get("content", "")) for message in selected)
        self.assertNotIn("OLD-DIALOGUE-UNIQUE", joined)
        self.assertIn("旧场景摘要仍然保留", joined)

    def test_old_file_tool_output_is_not_forwarded(self):
        self.store.transition_scene("02-新场景.md", expected_scene="01-旧场景.md")
        old_tool = {
            "role": "tool",
            "name": "read_file",
            "content": "OLD-SCENE-UNIQUE FROM HISTORICAL TOOL OUTPUT",
        }
        selected = self.select("继续", request_extra=[old_tool])
        joined = "\n".join(str(message.get("content", "")) for message in selected)
        self.assertNotIn("HISTORICAL TOOL OUTPUT", joined)

    def test_current_turn_tool_output_is_in_volatile_frame_only(self):
        incoming = {"role": "user", "content": "我掷侦查"}
        request = [
            self.system,
            incoming,
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "roll-1", "name": "dice", "arguments": {}}],
            },
            {"role": "tool", "name": "dice", "content": "CURRENT-ROLL-23"},
        ]
        selected = self.engine.select_context(
            request,
            conversation_messages=[],
            incoming_message=incoming,
            budget_tokens=100_000,
        )
        self.assertNotIn("CURRENT-ROLL-23", selected[1]["content"])
        self.assertNotIn("CURRENT-ROLL-23", selected[2]["content"])
        self.assertIn("CURRENT-ROLL-23", selected[3]["content"])

    def test_commit_updates_json_and_live_information_boundary(self):
        state = self.store.commit(
            known_clues_add=["货箱 B-17"],
            unrevealed_remove=["幕后人"],
            character_states={"林雁": {"hp": 8}},
            last_committed_turn=9,
        )
        self.assertIn("货箱 B-17", state.known_clues)
        self.assertEqual(state.character_states["林雁"]["hp"], 8)
        saved = json.loads((self.coc_root / "saves" / "context_state.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["last_committed_turn"], 9)
        live = (self.coc_root / "saves" / "live.md").read_text(encoding="utf-8")
        self.assertIn("玩家已知线索（可展示）：旧钥匙；货箱 B-17", live)
        self.assertNotIn("守秘人未揭示（禁止进入玩家选项）：幕后人", live)

    def test_tool_api_changes_route(self):
        result = json.loads(
            self.engine.handle_tool_call("coc_context_set_route", {"phase": "combat"})
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"]["phase"], "combat")
        selected = self.select("守秘人让敌人行动")
        self.assertIn("COMBAT-RULE-EXACT", selected[2]["content"])

    def test_module_catalog_is_non_spoiler_and_reports_unprepared_sources(self):
        raw_module = self.coc_root / "mod" / "Raw Module"
        raw_module.mkdir(parents=True)
        result = json.loads(
            self.engine.handle_tool_call("coc_context_list_modules", {})
        )
        self.assertTrue(result["ok"])
        catalog = result["result"]
        self.assertEqual(catalog["ready"][0]["title"], "Test Module")
        self.assertEqual(
            catalog["ready"][0]["player_summary"],
            "A spoiler-free test premise.",
        )
        self.assertNotIn("entry_scene", catalog["ready"][0])
        self.assertNotIn("MODULE-CANONICAL-TRUTH", json.dumps(result))
        self.assertEqual(catalog["needs_import"][0]["id"], "Raw Module")

    def test_start_session_uses_manifest_boundary_and_refuses_overwrite(self):
        (self.coc_root / "saves" / "context_state.json").unlink()
        (self.coc_root / "saves" / "live.md").unlink()
        bootstrap_messages = [
            {"role": "user", "content": "start"},
            {"role": "assistant", "content": "choose"},
            {"role": "user", "content": "Test Module"},
        ]
        result = json.loads(
            self.engine.handle_tool_call(
                "coc_context_start_session",
                {
                    "play_mode": "solo",
                    "module": "测试模组",
                    "active_players": ["林雁"],
                },
                messages=bootstrap_messages,
            )
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"]["scene"], "01-旧场景.md")
        self.assertEqual(result["state"]["active_players"], ["林雁"])
        self.assertEqual(result["state"]["dialogue_floor_turn"], 2)
        self.assertEqual(result["state"]["last_committed_turn"], 2)
        self.assertTrue((self.coc_root / "saves" / "live.md").is_file())

        second = json.loads(
            self.engine.handle_tool_call(
                "coc_context_start_session",
                {"play_mode": "solo", "module": "测试模组"},
            )
        )
        self.assertFalse(second["ok"])
        self.assertIn("拒绝覆盖", second["error"])

    def test_one_step_start_requires_at_least_one_character(self):
        (self.coc_root / "saves" / "context_state.json").unlink()
        (self.coc_root / "saves" / "live.md").unlink()
        result = json.loads(
            self.engine.handle_tool_call(
                "coc_context_start_session",
                {
                    "play_mode": "solo",
                    "module": "测试模组",
                    "active_players": [],
                },
            )
        )
        self.assertFalse(result["ok"])
        self.assertIn("至少需要一个调查员", result["error"])
        self.assertFalse((self.coc_root / "saves" / "context_state.json").exists())

    def test_invalid_manifest_is_not_startable(self):
        invalid = self.coc_root / "build" / "guides" / "Invalid"
        invalid.mkdir()
        (invalid / "00-总览.md").write_text("SECRET", encoding="utf-8")
        (invalid / "manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "id": "Invalid",
                    "title": "Invalid",
                    "player_summary": "Safe premise",
                    "entry_scene": "../outside.md",
                }
            ),
            encoding="utf-8",
        )
        result = json.loads(
            self.engine.handle_tool_call("coc_context_list_modules", {})
        )
        unavailable = {
            item["id"]: item["reason"]
            for item in result["result"]["unavailable"]
        }
        self.assertIn("Invalid", unavailable)
        self.assertIn("entry_scene", unavailable["Invalid"])

    def test_bootstrap_tools_are_registered(self):
        names = {schema["name"] for schema in self.engine.get_tool_schemas()}
        expected = {
            "coc_context_list_modules",
            "coc_context_list_characters",
            "coc_context_list_saves",
            "coc_context_prepare_session",
            "coc_context_begin_session",
            "coc_context_start_session",
            "coc_context_action_cycle",
            "coc_context_submit_actions",
            "coc_context_resolve_cycle",
            "coc_context_move_players",
            "coc_context_save_session",
            "coc_context_resume_session",
            "coc_context_close_session",
        }
        self.assertTrue(expected.issubset(names))

    def test_character_catalog_returns_metadata_without_sheet_content(self):
        legacy = self.coc_root / "saves" / "characters" / "旧角色.md"
        legacy.write_text("CHARACTER-SECRET-CONTENT", encoding="utf-8")
        result = json.loads(
            self.engine.handle_tool_call("coc_context_list_characters", {})
        )
        self.assertTrue(result["ok"])
        characters = {
            item["id"]: item for item in result["result"]["characters"]
        }
        self.assertEqual(characters["林雁"]["format"], "split")
        self.assertEqual(characters["旧角色"]["format"], "legacy_markdown")
        self.assertNotIn("CHARACTER-SECRET-CONTENT", json.dumps(result))

    def test_incomplete_split_character_is_reported_but_not_selectable(self):
        incomplete = self.coc_root / "saves" / "characters" / "残缺角色"
        incomplete.mkdir()
        (incomplete / "state.json").write_text("{}", encoding="utf-8")
        catalog = self.store.list_characters()
        self.assertEqual(catalog["unavailable"][0]["id"], "残缺角色")
        self.store.close_session(confirm=True)
        result = json.loads(
            self.engine.handle_tool_call(
                "coc_context_prepare_session",
                {"active_players": ["残缺角色"]},
            )
        )
        self.assertFalse(result["ok"])
        self.assertIn("角色卡不存在", result["error"])

    def test_prepare_module_first_does_not_load_story(self):
        (self.coc_root / "saves" / "context_state.json").unlink()
        (self.coc_root / "saves" / "live.md").unlink()
        result = json.loads(
            self.engine.handle_tool_call(
                "coc_context_prepare_session", {"module": "测试模组"}
            )
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["result"]["status"], "preparing")
        self.assertEqual(result["result"]["missing"], ["play_mode", "characters"])

        selected = self.select("我先选择角色")
        joined = "\n".join(str(message.get("content", "")) for message in selected)
        self.assertIn("lifecycle=\"preparing\"", joined)
        self.assertNotIn("MODULE-CANONICAL-TRUTH", joined)
        self.assertNotIn("OLD-SCENE-UNIQUE", joined)

    def test_prepare_character_creation_before_module_loads_only_creation_rules(self):
        (self.coc_root / "saves" / "context_state.json").unlink()
        (self.coc_root / "saves" / "live.md").unlink()
        result = json.loads(
            self.engine.handle_tool_call(
                "coc_context_prepare_session",
                {
                    "character_creation": True,
                    "character_draft": {"name": "草稿调查员"},
                },
                messages=[{"role": "user", "content": "我要先创建角色"}],
            )
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["result"]["status"], "character_creation")
        selected = self.select("职业选什么？")
        joined = "\n".join(str(message.get("content", "")) for message in selected)
        self.assertIn("CREATION-RULE", joined)
        self.assertIn("SKILL-RULE", joined)
        self.assertIn("草稿调查员", joined)
        self.assertNotIn("MODULE-CANONICAL-TRUTH", joined)

    def test_prepare_then_begin_supports_either_selection_order(self):
        (self.coc_root / "saves" / "context_state.json").unlink()
        (self.coc_root / "saves" / "live.md").unlink()
        self.engine.on_session_start("chat-preparation")
        first = json.loads(
            self.engine.handle_tool_call(
                "coc_context_prepare_session",
                {"active_players": ["林雁"]},
                messages=[{"role": "user", "content": "使用林雁"}],
            )
        )
        self.assertEqual(first["result"]["missing"], ["play_mode", "module"])
        second = json.loads(
            self.engine.handle_tool_call(
                "coc_context_prepare_session",
                {
                    "play_mode": "solo",
                    "module": "测试模组",
                    "character_creation": False,
                },
                messages=[
                    {"role": "user", "content": "使用林雁"},
                    {"role": "assistant", "content": "已选择"},
                    {"role": "user", "content": "选择测试模组"},
                ],
            )
        )
        self.assertEqual(second["result"]["status"], "ready")
        begun = json.loads(
            self.engine.handle_tool_call(
                "coc_context_begin_session",
                {},
                messages=[
                    {"role": "user", "content": "使用林雁"},
                    {"role": "assistant", "content": "已选择"},
                    {"role": "user", "content": "开始游戏"},
                ],
            )
        )
        self.assertTrue(begun["ok"])
        self.assertEqual(begun["state"]["module"], "测试模组")
        self.assertEqual(begun["state"]["active_players"], ["林雁"])
        self.assertEqual(begun["state"]["dialogue_floor_turn"], 2)
        self.assertEqual(begun["state"]["dialogue_session_id"], "chat-preparation")
        self.assertFalse((self.coc_root / "saves" / "preparation_state.json").exists())

    def test_named_save_close_list_and_resume_round_trip(self):
        self.engine.on_session_start("chat-active")
        conversation = [{"role": "user", "content": "先在这里暂停"}]
        self.store.commit(
            known_clues_add=["持久线索"],
            scene_summary="暂停前已提交",
            last_committed_turn=1,
        )
        saved = json.loads(
            self.engine.handle_tool_call(
                "coc_context_save_session",
                {"label": "第一夜", "close": True},
                messages=conversation,
            )
        )
        self.assertTrue(saved["ok"])
        self.assertTrue(saved["result"]["closed"])
        save_id = saved["result"]["id"]
        self.assertFalse((self.coc_root / "saves" / "context_state.json").exists())
        self.assertFalse((self.coc_root / "saves" / "live.md").exists())

        catalog = json.loads(
            self.engine.handle_tool_call("coc_context_list_saves", {})
        )
        self.assertEqual(catalog["result"]["ready"][0]["id"], save_id)
        serialized = json.dumps(catalog, ensure_ascii=False)
        self.assertNotIn("OLD-SCENE-UNIQUE", serialized)
        self.assertNotIn("持久线索", serialized)
        self.assertNotIn("scene", catalog["result"]["ready"][0])

        resumed = json.loads(
            self.engine.handle_tool_call(
                "coc_context_resume_session",
                {"save_id": save_id},
                messages=[{"role": "user", "content": "从第一夜继续"}],
            )
        )
        self.assertTrue(resumed["ok"])
        self.assertIn("持久线索", resumed["state"]["known_clues"])
        self.assertEqual(resumed["state"]["dialogue_floor_turn"], 1)
        self.assertEqual(resumed["state"]["last_committed_turn"], 1)
        self.assertEqual(resumed["state"]["dialogue_session_id"], "chat-active")

    def test_repeated_structured_saves_never_overwrite(self):
        first = self.store.save_session(label="检查点", close=False)
        second = self.store.save_session(label="检查点", close=False)
        self.assertNotEqual(first["id"], second["id"])
        self.assertTrue((self.coc_root / "saves" / "sessions" / first["id"]).is_dir())
        self.assertTrue((self.coc_root / "saves" / "sessions" / second["id"]).is_dir())

    def test_legacy_archive_is_listed_and_restored(self):
        legacy_base = self.coc_root / "saves" / "测试模组-2026-08-06"
        (legacy_base.with_suffix(".context.json")).write_text(
            (self.coc_root / "saves" / "context_state.json").read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )
        legacy_base.with_suffix(".md").write_text(
            (self.coc_root / "saves" / "live.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        catalog = self.store.list_saves()
        legacy = next(
            item for item in catalog["ready"] if item["format"] == "legacy_archive"
        )
        self.store.close_session(confirm=True)
        restored = self.store.resume_session(legacy["id"])
        self.assertEqual(restored.module, "测试模组")
        self.assertEqual(restored.scene, "01-旧场景.md")

    def test_save_rejects_uncommitted_dialogue(self):
        self.select("发生了尚未提交的新事实")
        result = json.loads(
            self.engine.handle_tool_call(
                "coc_context_save_session", {"label": "不应成功"}
            )
        )
        self.assertFalse(result["ok"])
        self.assertIn("coc_context_commit", result["error"])

    def test_resume_refuses_to_overwrite_active_session(self):
        self.store.commit(last_committed_turn=0)
        metadata = self.store.save_session(label="检查点", close=False)
        result = json.loads(
            self.engine.handle_tool_call(
                "coc_context_resume_session", {"save_id": metadata["id"]}
            )
        )
        self.assertFalse(result["ok"])
        self.assertIn("拒绝覆盖", result["error"])

    def test_close_requires_explicit_confirmation(self):
        rejected = json.loads(
            self.engine.handle_tool_call(
                "coc_context_close_session", {"confirm": False}
            )
        )
        self.assertFalse(rejected["ok"])
        closed = json.loads(
            self.engine.handle_tool_call(
                "coc_context_close_session", {"confirm": True}
            )
        )
        self.assertTrue(closed["ok"])
        self.assertEqual(closed["result"]["lifecycle"], "idle")

    def test_active_only_tools_fail_closed_after_session_is_closed(self):
        self.store.close_session(confirm=True)
        for tool_name, arguments in (
            ("coc_context_commit", {"known_clues_add": ["不应写入"]}),
            ("coc_context_set_route", {"phase": "combat"}),
        ):
            result = json.loads(self.engine.handle_tool_call(tool_name, arguments))
            self.assertFalse(result["ok"])
            self.assertIn("active", result["error"])
        self.assertFalse((self.coc_root / "saves" / "context_state.json").exists())
        self.assertFalse((self.coc_root / "saves" / "live.md").exists())

    def test_new_hermes_chat_resets_only_dialogue_cursors(self):
        state = self.store.load()
        state.dialogue_session_id = "old-chat"
        state.dialogue_floor_turn = 4
        state.last_committed_turn = 7
        state.commit_tracking_started = True
        self.store.save(state)
        self.engine.on_session_start("new-chat")
        rebound = self.store.load()
        self.assertEqual(rebound.dialogue_session_id, "new-chat")
        self.assertEqual(rebound.dialogue_floor_turn, 0)
        self.assertEqual(rebound.last_committed_turn, 0)
        self.assertIn("旧钥匙", rebound.known_clues)

        self.select("新对话第一轮")
        committed = json.loads(
            self.engine.handle_tool_call(
                "coc_context_commit", {"known_clues_add": ["新对话线索"]}
            )
        )
        self.assertEqual(committed["state"]["last_committed_turn"], 1)

    def test_hermes_register_entrypoint_registers_engine(self):
        class Collector:
            engine = None

            def register_context_engine(self, engine):
                self.engine = engine

        collector = Collector()
        register(collector)
        self.assertIsInstance(collector.engine, CocFrameEngine)
        self.assertEqual(collector.engine.name, "coc_frame")

    def test_first_activation_baselines_existing_dialogue(self):
        conversation = [
            {"role": "user", "content": "旧问题一"},
            {"role": "assistant", "content": "旧回答一"},
            {"role": "user", "content": "旧问题二"},
            {"role": "assistant", "content": "旧回答二"},
        ]
        self.select("当前问题", conversation=conversation)
        state = self.store.load()
        self.assertTrue(state.commit_tracking_started)
        self.assertEqual(state.last_committed_turn, 2)

    def test_uncommitted_dialogue_is_never_silently_trimmed(self):
        messages = [
            {"role": "user", "content": "未提交事实" * 20},
            {"role": "assistant", "content": "未提交回应" * 20},
        ]
        with self.assertRaises(UncommittedDialogueOverflow):
            build_dialogue_window(
                messages,
                last_committed_turn=0,
                recent_messages=0,
                summary_chars=0,
                recent_chars=10,
            )

    def test_commit_tool_defaults_to_current_conversation_turn(self):
        messages = [
            {"role": "user", "content": "第一轮"},
            {"role": "assistant", "content": "回答"},
            {"role": "user", "content": "第二轮"},
        ]
        result = json.loads(
            self.engine.handle_tool_call(
                "coc_context_commit",
                {"known_clues_add": ["已提交"]},
                messages=messages,
            )
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"]["last_committed_turn"], 2)

    def test_commit_tool_uses_last_selected_turn_without_host_messages_kwarg(self):
        conversation = [
            {"role": "user", "content": "第一轮"},
            {"role": "assistant", "content": "回答"},
        ]
        self.select("第二轮", conversation=conversation)
        result = json.loads(
            self.engine.handle_tool_call(
                "coc_context_commit", {"known_clues_add": ["本轮事实"]}
            )
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"]["last_committed_turn"], 2)

    def test_budget_failure_never_falls_back_to_full_history(self):
        incoming = {"role": "user", "content": "继续"}
        request = [
            self.system,
            {"role": "assistant", "content": "SECRET-HISTORICAL-DIALOGUE"},
            incoming,
        ]
        selected = self.engine.select_context(
            request,
            conversation_messages=request[1:],
            incoming_message=incoming,
            budget_tokens=20,
        )
        joined = "\n".join(str(message.get("content", "")) for message in selected)
        self.assertIn("coc-context-error", joined)
        self.assertNotIn("SECRET-HISTORICAL-DIALOGUE", joined)

    def test_assembler_raises_instead_of_truncating_canonical_sources(self):
        assembler = FrameAssembler(self.coc_root)
        incoming = {"role": "user", "content": "继续"}
        with self.assertRaises(ContextBudgetError):
            assembler.assemble(
                [self.system, incoming],
                conversation_messages=[],
                incoming_message=incoming,
                budget_tokens=20,
            )

    def test_character_route_rejects_path_traversal(self):
        with self.assertRaises(ValueError) as caught:
            self.store.set_route(active_players=["../outside"])
        self.assertIn("调查员名", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
