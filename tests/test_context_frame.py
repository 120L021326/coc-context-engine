from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "plugins" / "context_engine"))

from coc_frame import register
from coc_frame.assembler import ContextBudgetError, FrameAssembler
from coc_frame.engine import CocFrameEngine
from coc_frame.model import ContextState
from coc_frame.state_store import StateStore


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.repo = Path(self.temp.name) / "repo"; self.coc = self.repo / "coc"
        refs = self.repo / "skills" / "coc7e-keeper" / "references"; refs.mkdir(parents=True)
        (self.repo / "SOUL.md").write_text("SOUL", encoding="utf-8"); (self.repo / "skills" / "coc7e-keeper" / "SKILL.md").write_text("KEEPER", encoding="utf-8")
        for name, text in {"01-核心检定.md": "CORE", "02-角色创建.md": "CREATE", "03-技能表.md": "SKILLS", "04-战斗.md": "COMBAT", "05-理智与疯狂.md": "SANITY", "06-追逐.md": "CHASE", "07-怪物速查.md": "MONSTERS", "08-治疗与伤害.md": "HEAL", "09-主持要点.md": "POINTS"}.items(): (refs / name).write_text(text, encoding="utf-8")
        guide = self.coc / "build" / "guides" / "测试模组"; guide.mkdir(parents=True)
        (guide / "manifest.json").write_text(json.dumps({"schema_version": 1, "id": "测试模组", "title": "测试", "player_summary": "无剧透", "entry_scene": "01-办公室.md"}, ensure_ascii=False), encoding="utf-8")
        (guide / "00-总览.md").write_text("OVERVIEW", encoding="utf-8"); (guide / "01-办公室.md").write_text("OFFICE", encoding="utf-8"); (guide / "02-灯塔.md").write_text("LIGHTHOUSE", encoding="utf-8")
        for name in ("小明", "小红", "阿瑟"):
            path = self.coc / "saves" / "characters" / name; path.mkdir(parents=True); (path / "core.md").write_text(f"CORE-{name}", encoding="utf-8"); (path / "state.json").write_text('{"hp": 10}', encoding="utf-8")
        self.store = StateStore(self.coc); self.engine = CocFrameEngine(self.coc); self.engine.on_session_start("test-chat")

    def tearDown(self): self.temp.cleanup()
    def call(self, name, args): return json.loads(self.engine.handle_tool_call(name, args))
    def start(self, names=("小明",)):
        result = self.call("coc_context_setup", {"module": "测试模组", "characters": list(names), "start": True})
        self.assertTrue(result["ok"], result); return result["result"]["state"]
    def select(self, text):
        incoming = {"role": "user", "content": text}
        return self.engine.select_context([{"role": "system", "content": "SYSTEM"}, incoming], conversation_messages=[], incoming_message=incoming, budget_tokens=100000)


class ContextV2Tests(Fixture):
    def test_exactly_four_tools_and_no_mode(self):
        names = [item["name"] for item in self.engine.get_tool_schemas()]
        self.assertEqual(names, ["coc_context_catalog", "coc_context_setup", "coc_context_play", "coc_context_session"])
        self.assertNotIn("play_mode", json.dumps(self.engine.get_tool_schemas()))

    def test_catalog_is_non_spoiler(self):
        result = self.call("coc_context_catalog", {"kinds": ["modules", "characters", "saves"]})["result"]
        self.assertEqual(result["modules"][0]["id"], "测试模组"); self.assertIn("小明", [x["name"] for x in result["characters"]]); self.assertNotIn("OFFICE", json.dumps(result, ensure_ascii=False))

    def test_existing_flat_character_card_is_accepted(self):
        flat = self.coc / "saves" / "characters" / "旧卡.md"
        flat.write_text("旧式角色卡", encoding="utf-8")
        catalog = self.call("coc_context_catalog", {"kinds": ["characters"]})["result"]
        self.assertIn("旧卡", [item["name"] for item in catalog["characters"]])
        self.call("coc_context_setup", {"module": "测试模组", "characters": ["旧卡"], "start": True})
        self.assertEqual(self.store.load_active().characters, ["旧卡"])

    def test_one_and_many_characters_share_setup_path(self):
        one = self.start(); self.assertEqual(one["characters"], ["小明"]); self.call("coc_context_session", {"operation": "discard", "confirm": True})
        many = self.start(("小明", "小红")); self.assertEqual(many["characters"], ["小明", "小红"]); self.assertNotIn("play_mode", json.dumps(many))

    def test_preparation_never_loads_story(self):
        result = self.call("coc_context_setup", {"characters": ["小明"]}); self.assertEqual(result["result"]["missing"], ["module"])
        joined = "\n".join(x["content"] for x in self.select("我先建卡")); self.assertNotIn("OVERVIEW", joined); self.assertNotIn("OFFICE", joined)

    def test_three_frames_are_cache_stable(self):
        self.start(); first, second = self.select("观察桌子"), self.select("检查抽屉")
        self.assertEqual(first[1], second[1]); self.assertEqual(first[2], second[2]); self.assertNotEqual(first[3], second[3]); self.assertIn("OVERVIEW", first[1]["content"]); self.assertIn("OFFICE", first[2]["content"]); self.assertNotIn("live.md", "\n".join(x["content"] for x in first))

    def test_free_action_resolves_in_one_call_without_waiting(self):
        self.start(("小明", "小红")); result = self.call("coc_context_play", {"actions": [{"character": "小明", "intent": "观察海芋"}], "resolution": {"outcomes": {"小明": "发现花盆里的盐霜"}, "facts": {"known_clues": {"add": ["盐霜"]}}}})
        self.assertEqual(result["result"]["status"], "resolved"); self.assertIsNone(self.store.load_active().pending_beat); self.assertIn("盐霜", self.store.load_active().facts["known_clues"])

    def test_key_node_waits_only_explicit_participants(self):
        self.start(("小明", "小红", "阿瑟")); first = self.call("coc_context_play", {"beat": {"kind": "shared_check", "participants": ["小明", "小红"]}, "actions": [{"character": "小明", "intent": "合力推门"}]})
        self.assertEqual(first["result"]["waiting_for"], ["小红"])
        resolved = self.call("coc_context_play", {"beat": {"kind": "shared_check"}, "actions": [{"character": "小红", "intent": "帮忙"}], "resolution": {"outcomes": {"小明": "门松动", "小红": "门打开"}}})
        self.assertEqual(resolved["result"]["status"], "resolved")

    def test_checks_are_persisted_and_not_rerolled(self):
        self.start(); first = self.call("coc_context_play", {"beat": {"kind": "shared_check", "participants": ["小明"]}, "actions": [{"character": "小明", "intent": "撬锁"}], "checks": [{"id": "lock", "dice": "1d100", "target": 60}]})
        rolled = first["result"]["checks"]["lock"]
        second = self.call("coc_context_play", {"beat": {"kind": "shared_check"}, "checks": [{"id": "lock", "dice": "1d100", "target": 60}]})
        self.assertEqual(second["result"]["checks"]["lock"], rolled)
        done = self.call("coc_context_play", {"beat": {"kind": "shared_check"}, "resolution": {"outcomes": {"小明": "锁被打开"}}})
        self.assertEqual(done["result"]["status"], "resolved")

    def test_invalid_resolution_rolls_back_everything(self):
        self.start(); first = self.call("coc_context_play", {"beat": {"kind": "shared_check", "participants": ["小明"]}, "actions": [{"character": "小明", "intent": "撬锁"}], "checks": [{"id": "lock", "dice": "1d100", "target": 60}]}); before = deepcopy_json(self.store.load_active().to_dict())
        bad = self.call("coc_context_play", {"beat": {"kind": "shared_check"}, "resolution": {"outcomes": {"小红": "不该出现"}}})
        self.assertFalse(bad["ok"]); self.assertEqual(self.store.load_active().to_dict(), before); self.assertIn("lock", first["result"]["checks"])

    def test_split_merge_and_vacated_scene_archive_are_atomic(self):
        self.start(("小明", "小红")); move = self.call("coc_context_play", {"beat": {"kind": "scene_transition", "participants": ["小红"]}, "actions": [{"character": "小红", "intent": "去灯塔"}], "resolution": {"outcomes": {"小红": "抵达灯塔"}, "moves": [{"character": "小红", "scene": "02-灯塔.md"}], "scenes": {"01-办公室.md": {"summary": "小明仍在办公室"}}}})
        self.assertEqual(move["result"]["status"], "resolved"); state = self.store.load_active(); self.assertEqual(state.locations["小红"], "02-灯塔.md"); self.assertIn("01-办公室.md", state.scenes)
        merge = self.call("coc_context_play", {"beat": {"kind": "scene_transition", "participants": ["小明"]}, "actions": [{"character": "小明", "intent": "去灯塔汇合"}], "resolution": {"outcomes": {"小明": "汇合"}, "moves": [{"character": "小明", "scene": "02-灯塔.md"}], "scenes": {"01-办公室.md": {"summary": "办公室调查结束"}}}})
        self.assertTrue(merge["ok"]); state = self.store.load_active(); self.assertNotIn("01-办公室.md", state.scenes); self.assertEqual(state.scene_history["01-办公室.md"], "办公室调查结束")

    def test_save_resume_keeps_pending_beat(self):
        self.start(("小明", "小红")); self.call("coc_context_play", {"beat": {"kind": "combat", "participants": ["小明", "小红"]}, "actions": [{"character": "小明", "intent": "举枪"}]})
        saved = self.call("coc_context_session", {"operation": "save", "label": "战斗前", "close": True})["result"]; resumed = self.call("coc_context_session", {"operation": "resume", "save_id": saved["id"]})
        self.assertIn("pending_beat", resumed["result"]["state"]); self.assertEqual(resumed["result"]["state"]["pending_beat"]["kind"], "combat")

    def test_v1_is_rejected_without_migration(self):
        self.coc.joinpath("saves").mkdir(parents=True, exist_ok=True); self.store.state_path.write_text('{"schema_version": 1}', encoding="utf-8")
        with self.assertRaises(ValueError): self.store.load_active()

    def test_budget_fails_closed(self):
        self.start(); incoming = {"role": "user", "content": "继续"}; selected = self.engine.select_context([incoming], incoming_message=incoming, budget_tokens=10)
        self.assertIn("coc-context-error", selected[-1]["content"])

    def test_registers_engine(self):
        class Collector:
            def register_context_engine(self, engine): self.engine = engine
        c = Collector(); register(c); self.assertEqual(c.engine.name, "coc_frame")


def deepcopy_json(value): return json.loads(json.dumps(value, ensure_ascii=False))

if __name__ == "__main__": unittest.main()
