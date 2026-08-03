#!/usr/bin/env python3
"""CoC 7e 骰子脚本 - 真实掷骰，供 AI 守秘人调用。

用法:
  python dice.py --roll "1d100"                 # 普通百分骰
  python dice.py --roll "1d100" --bonus 1       # 1个奖励骰 (多掷十位骰取低)
  python dice.py --roll "1d100" --penalty 1     # 1个惩罚骰 (多掷十位骰取高)
  python dice.py --roll "1d6+1d4"               # 伤害骰
  python dice.py --roll "3d6*5"                 # 属性生成 (3D6×5)
  python dice.py --roll "1d100" --target 55     # 检定: 显示成功等级
  python dice.py --roll "1d100" --target 55 --difficulty hard

难度: normal (默认) / hard (半值) / extreme (五分之一)
"""
import argparse
import random
import re
import sys


def parse_dice(expr: str):
    """解析 'NdM' / 'NdM+NdK' / 'NdM*X' / 纯数字 表达式。返回 (rolls, mods, mult)。"""
    expr = expr.strip().lower().replace(" ", "")
    rolls = []  # (count, sides)
    parts = re.split(r"\+", expr)
    mods = 0
    mult = 1
    for part in parts:
        m = re.fullmatch(r"(\d*)d(\d+)", part)
        if m:
            count = int(m.group(1)) if m.group(1) else 1
            sides = int(m.group(2))
            rolls.append((count, sides))
        elif re.fullmatch(r"\d+", part):
            mods += int(part)
        elif re.fullmatch(r"(\d+)d(\d+)\*(\d+)", part) or re.fullmatch(r"(\d*)d(\d+)\*(\d+)", part):
            m = re.fullmatch(r"(\d*)d(\d+)\*(\d+)", part)
            count = int(m.group(1)) if m.group(1) else 1
            sides = int(m.group(2))
            mult = int(m.group(3))
            rolls.append((count, sides))
        else:
            raise ValueError(f"无法解析骰子表达式: {part}")
    return rolls, mods, mult


def roll_dice(rolls, bonus=0, penalty=0):
    """掷骰。奖励/惩罚骰只作用于第一组 d100 检定的十位骰。"""
    results = []
    for count, sides in rolls:
        if sides == 100 and (bonus > 0 or penalty > 0) and count == 1:
            # 百分骰: 个位骰 + (1 + bonus + penalty) 个十位骰
            ones = random.randint(0, 9)
            tens = [random.randint(0, 9) for _ in range(1 + bonus + penalty)]
            if bonus > 0:
                tens.sort()  # 奖励: 取最小
            if penalty > 0:
                tens.sort(reverse=True)  # 惩罚: 取最大
            chosen = tens[0]
            val = chosen * 10 + ones
            if val == 0:
                val = 100  # 00 = 100
            results.append({
                "sides": 100, "value": val, "ones": ones,
                "tens": tens, "bonus": bonus, "penalty": penalty,
            })
        else:
            val = sum(random.randint(1, sides) for _ in range(count))
            results.append({"sides": sides, "count": count, "value": val})
    return results


def success_level(value, target, hard=None, extreme=None):
    """返回 (等级, 描述)。"""
    if hard is None:
        hard = target // 2
    if extreme is None:
        extreme = target // 5
    # 大失败
    if value == 100 or (value >= 96 and target < 50):
        return "fumble", "大失败"
    if value <= 1:
        return "critical", "大成功"
    if value <= extreme:
        return "extreme", "极难成功"
    if value <= hard:
        return "hard", "困难成功"
    if value <= target:
        return "success", "常规成功"
    return "fail", "失败"


def main():
    ap = argparse.ArgumentParser(description="CoC 7e 骰子")
    ap.add_argument("--roll", required=True, help="骰子表达式, 如 1d100 或 1d6+1d4")
    ap.add_argument("--bonus", type=int, default=0, help="奖励骰数量")
    ap.add_argument("--penalty", type=int, default=0, help="惩罚骰数量")
    ap.add_argument("--target", type=int, help="检定目标值(技能/属性)")
    ap.add_argument("--difficulty", default="normal", choices=["normal", "hard", "extreme"])
    args = ap.parse_args()

    rolls, mods, mult = parse_dice(args.roll)
    results = roll_dice(rolls, args.bonus, args.penalty)

    # 运算顺序：乘法先于加法。NdM*X+Y = (NdM×X)+Y，例如 2d6*5+30 = (2D6×5)+30 = 40-90
    total = sum(r["value"] for r in results) * mult + mods

    out = []
    for r in results:
        if "ones" in r:  # 百分骰详情
            detail = f"个位={r['ones']} 十位={r['tens']}"
            out.append(f"d100 -> {r['value']} ({detail})")
        else:
            out.append(f"{r['count']}d{r['sides']} -> {r['value']}")
    out.append(f"合计: {total}")

    print("\n".join(out))

    if args.target is not None:
        t = args.target
        if args.difficulty == "hard":
            t = args.target // 2
        elif args.difficulty == "extreme":
            t = args.target // 5
        lvl, desc = success_level(total, args.target)
        print(f"检定: 目标={args.target} (难度={args.difficulty} 需≤{t}) -> {desc}")
        sys.exit(0)


if __name__ == "__main__":
    main()
