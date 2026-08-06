#!/usr/bin/env python3
"""CoC 7e dice roller with percentile bonus/penalty dice and checks.

Examples:
  python dice.py --roll "1d100" --target 55
  python dice.py --roll "1d100" --target 55 --difficulty hard
  python dice.py --roll "1d100" --bonus 1
  python dice.py --roll "2d6*5+30"
  python dice.py --roll "1d6+1d4-1"
"""

from __future__ import annotations

import argparse
import random
import re

from console_io import safe_print


DIFFICULTY_DIVISORS = {"normal": 1, "hard": 2, "extreme": 5}
DIFFICULTY_LABELS = {"normal": "常规", "hard": "困难", "extreme": "极限"}


def parse_dice(expr: str) -> tuple[list[tuple[int, int, int, int]], int]:
    """Parse a + / - expression into dice terms and a numeric modifier.

    Each dice term is ``(count, sides, multiplier, sign)``. Multiplication is
    attached to its own dice term, so ``1d6+1d4*2`` is evaluated correctly.
    """

    compact = expr.strip().lower().replace(" ", "")
    if not compact:
        raise ValueError("骰子表达式不能为空")
    parts = re.findall(r"[+-]?[^+-]+", compact)
    if "".join(parts) != compact:
        raise ValueError(f"无法解析骰子表达式: {expr}")

    rolls: list[tuple[int, int, int, int]] = []
    modifier = 0
    for part in parts:
        sign = -1 if part.startswith("-") else 1
        body = part[1:] if part[:1] in "+-" else part
        dice_match = re.fullmatch(r"(\d*)d(\d+)(?:\*(\d+))?", body)
        if dice_match:
            count = int(dice_match.group(1) or 1)
            sides = int(dice_match.group(2))
            multiplier = int(dice_match.group(3) or 1)
            if count < 1 or sides < 1 or multiplier < 1:
                raise ValueError(f"骰子数量、面数和乘数必须为正数: {part}")
            rolls.append((count, sides, multiplier, sign))
            continue
        if re.fullmatch(r"\d+", body):
            modifier += sign * int(body)
            continue
        raise ValueError(f"无法解析骰子表达式: {part}")

    if not rolls:
        raise ValueError("表达式至少需要一组骰子")
    return rolls, modifier


def normalize_bonus_penalty(bonus: int, penalty: int) -> tuple[int, int]:
    """Cancel bonus and penalty dice one-for-one."""

    if bonus < 0 or penalty < 0:
        raise ValueError("奖励骰和惩罚骰数量不能为负数")
    return max(bonus - penalty, 0), max(penalty - bonus, 0)


def _is_plain_percentile(
    rolls: list[tuple[int, int, int, int]], modifier: int
) -> bool:
    return rolls == [(1, 100, 1, 1)] and modifier == 0


def roll_dice(
    rolls: list[tuple[int, int, int, int]],
    modifier: int = 0,
    bonus: int = 0,
    penalty: int = 0,
) -> tuple[list[dict[str, object]], int]:
    """Roll parsed dice terms and return detailed results plus total."""

    bonus, penalty = normalize_bonus_penalty(bonus, penalty)
    if (bonus or penalty) and not _is_plain_percentile(rolls, modifier):
        raise ValueError("奖励骰/惩罚骰只能用于不带修正的 1d100")

    results: list[dict[str, object]] = []
    if bonus or penalty:
        ones = random.randint(0, 9)
        tens = [random.randint(0, 9) for _ in range(1 + bonus + penalty)]
        candidates = [tens_value * 10 + ones or 100 for tens_value in tens]
        value = min(candidates) if bonus else max(candidates)
        results.append(
            {
                "count": 1,
                "sides": 100,
                "multiplier": 1,
                "sign": 1,
                "value": value,
                "term_total": value,
                "ones": ones,
                "tens": tens,
                "candidates": candidates,
                "bonus": bonus,
                "penalty": penalty,
            }
        )
        return results, value

    total = modifier
    for count, sides, multiplier, sign in rolls:
        individual = [random.randint(1, sides) for _ in range(count)]
        value = sum(individual)
        term_total = sign * value * multiplier
        results.append(
            {
                "count": count,
                "sides": sides,
                "multiplier": multiplier,
                "sign": sign,
                "rolls": individual,
                "value": value,
                "term_total": term_total,
            }
        )
        total += term_total
    return results, total


def success_level(value: int, target: int) -> tuple[str, str]:
    """Return the intrinsic CoC 7e success level for a percentile result."""

    if target < 1:
        raise ValueError("目标值必须大于 0")
    if value < 1 or value > 100:
        raise ValueError("百分骰结果必须在 1 到 100 之间")
    if value == 100 or (value >= 96 and target < 50):
        return "fumble", "大失败"
    if value == 1:
        return "critical", "大成功"
    if value <= target // 5:
        return "extreme", "极限成功"
    if value <= target // 2:
        return "hard", "困难成功"
    if value <= target:
        return "success", "成功"
    return "fail", "失败"


def required_threshold(target: int, difficulty: str) -> int:
    if target < 1:
        raise ValueError("目标值必须大于 0")
    try:
        return target // DIFFICULTY_DIVISORS[difficulty]
    except KeyError as exc:
        raise ValueError(f"未知难度: {difficulty}") from exc


def meets_difficulty(value: int, target: int, difficulty: str) -> bool:
    """Return whether a roll passes the requested difficulty."""

    level, _ = success_level(value, target)
    if level == "fumble":
        return False
    return value <= required_threshold(target, difficulty)


def format_results(
    results: list[dict[str, object]], modifier: int, total: int
) -> list[str]:
    lines: list[str] = []
    for index, result in enumerate(results):
        if "ones" in result:
            lines.append(
                "d100 -> "
                f"{result['value']}（个位={result['ones']}，十位={result['tens']}，"
                f"候选={result['candidates']}）"
            )
            continue
        sign = "-" if result["sign"] == -1 else ("" if index == 0 else "+")
        multiplier = (
            f"*{result['multiplier']}" if result["multiplier"] != 1 else ""
        )
        lines.append(
            f"{sign}{result['count']}d{result['sides']}{multiplier} "
            f"-> {result['rolls']} => {result['term_total']}"
        )
    if modifier:
        lines.append(f"数值修正: {modifier:+d}")
    lines.append(f"合计: {total}")
    return lines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CoC 7e 骰子")
    parser.add_argument("--roll", required=True, help="骰子表达式，如 1d100 或 2d6*5+30")
    parser.add_argument("--bonus", type=int, default=0, help="奖励骰数量（最多 2）")
    parser.add_argument("--penalty", type=int, default=0, help="惩罚骰数量（最多 2）")
    parser.add_argument("--target", type=int, help="检定目标值（技能/属性）")
    parser.add_argument(
        "--difficulty",
        default="normal",
        choices=sorted(DIFFICULTY_DIVISORS),
        help="检定难度",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.bonus > 2 or args.penalty > 2:
        parser.error("CoC 7e 奖励骰和惩罚骰各自最多 2 个")
    try:
        rolls, modifier = parse_dice(args.roll)
        results, total = roll_dice(
            rolls, modifier=modifier, bonus=args.bonus, penalty=args.penalty
        )
    except ValueError as exc:
        parser.error(str(exc))

    safe_print("\n".join(format_results(results, modifier, total)))
    if args.target is not None:
        if not _is_plain_percentile(rolls, modifier):
            parser.error("--target 只能用于不带修正的 1d100")
        try:
            _, level_label = success_level(total, args.target)
            threshold = required_threshold(args.target, args.difficulty)
            passed = meets_difficulty(total, args.target, args.difficulty)
        except ValueError as exc:
            parser.error(str(exc))
        verdict = "通过" if passed else "失败"
        safe_print(f"成功等级: {level_label}")
        safe_print(
            f"检定: 目标={args.target}，难度={DIFFICULTY_LABELS[args.difficulty]}"
            f"（需≤{threshold}） -> {verdict}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
