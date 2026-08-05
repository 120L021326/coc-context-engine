from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "coc" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import dice  # noqa: E402


class DiceTests(unittest.TestCase):
    def test_term_multiplier_has_local_precedence(self):
        rolls, modifier = dice.parse_dice("1d6+1d4*2-1")
        with mock.patch.object(dice.random, "randint", side_effect=[3, 2]):
            _, total = dice.roll_dice(rolls, modifier)
        self.assertEqual(total, 6)

    def test_bonus_treats_double_zero_as_100(self):
        rolls, modifier = dice.parse_dice("1d100")
        with mock.patch.object(dice.random, "randint", side_effect=[0, 0, 5]):
            results, total = dice.roll_dice(rolls, modifier, bonus=1)
        self.assertEqual(results[0]["candidates"], [100, 50])
        self.assertEqual(total, 50)

    def test_penalty_treats_double_zero_as_100(self):
        rolls, modifier = dice.parse_dice("1d100")
        with mock.patch.object(dice.random, "randint", side_effect=[0, 0, 5]):
            _, total = dice.roll_dice(rolls, modifier, penalty=1)
        self.assertEqual(total, 100)

    def test_bonus_and_penalty_cancel(self):
        rolls, modifier = dice.parse_dice("1d100")
        with mock.patch.object(dice.random, "randint", return_value=42):
            _, total = dice.roll_dice(rolls, modifier, bonus=1, penalty=1)
        self.assertEqual(total, 42)

    def test_intrinsic_level_and_requested_difficulty_are_separate(self):
        self.assertEqual(dice.success_level(40, 55), ("success", "成功"))
        self.assertFalse(dice.meets_difficulty(40, 55, "hard"))
        self.assertTrue(dice.meets_difficulty(27, 55, "hard"))
        self.assertFalse(dice.meets_difficulty(12, 55, "extreme"))
        self.assertTrue(dice.meets_difficulty(11, 55, "extreme"))

    def test_fumble_threshold(self):
        self.assertEqual(dice.success_level(96, 40)[1], "大失败")
        self.assertEqual(dice.success_level(96, 55)[1], "失败")
        self.assertEqual(dice.success_level(100, 80)[1], "大失败")

    def test_bonus_rejected_for_damage_expression(self):
        rolls, modifier = dice.parse_dice("1d6")
        with self.assertRaisesRegex(ValueError, "只能用于"):
            dice.roll_dice(rolls, modifier, bonus=1)

    def test_skill_entrypoint_uses_canonical_dice(self):
        wrapper = REPO_ROOT / "skills" / "coc7e-keeper" / "scripts" / "dice.py"
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            [sys.executable, str(wrapper), "--roll", "1d1"],
            cwd=REPO_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("合计: 1", completed.stdout)


if __name__ == "__main__":
    unittest.main()
