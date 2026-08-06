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
        self.assertIn("## manifest.json 规范", import_skill)
        self.assertIn("禁止再用 `skill_view`、`read_file`", soul)
        self.assertIn("`coc_context_transition_scene`", soul)
        self.assertIn("`coc_context_save_session`", soul)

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
                {"module": "测试模组", "active_players": ["林雁"]},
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
                "coc_context_start_session", {"module": "测试模组"}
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
                {"module": "测试模组", "active_players": []},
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
        self.assertEqual(result["result"]["missing"], ["characters"])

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
        self.assertEqual(first["result"]["missing"], ["module"])
        second = json.loads(
            self.engine.handle_tool_call(
                "coc_context_prepare_session",
                {"module": "测试模组", "character_creation": False},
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
