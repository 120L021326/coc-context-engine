"""Canonical CoC 7e standard-skill IDs and untrained base values.

Character profiles store trained/customized values.  A missing standard skill is
still usable through this registry; it is materialized in the profile only when
an atomic game effect (for example a development mark) needs to persist it.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any


def _fixed(label: str, value: int, *aliases: str, improvable: bool = True) -> dict[str, Any]:
    return {"label": label, "aliases": tuple(dict.fromkeys((label, *aliases))), "base": {"kind": "fixed", "value": value}, "improvable": improvable}


def _attribute(label: str, attribute: str, divisor: int, *aliases: str, improvable: bool = True) -> dict[str, Any]:
    return {"label": label, "aliases": tuple(dict.fromkeys((label, *aliases))), "base": {"kind": "attribute", "attribute": attribute, "divisor": divisor}, "improvable": improvable}


STANDARD_SKILLS: dict[str, dict[str, Any]] = {
    "accounting": _fixed("会计", 5, "Accounting"),
    "animal_handling": _fixed("动物驯养", 5, "Animal Handling"),
    "anthropology": _fixed("人类学", 1, "Anthropology"),
    "appraise": _fixed("估价", 5, "Appraise"),
    "archaeology": _fixed("考古学", 1, "Archaeology"),
    "art_craft_photography": _fixed("艺术与手艺（摄影）", 5, "摄影", "Art/Craft (Photography)"),
    "art_craft_writing": _fixed("艺术与手艺（写作）", 5, "写作", "Art/Craft (Writing)"),
    "art_craft_painting": _fixed("艺术与手艺（绘画）", 5, "绘画", "Art/Craft (Painting)"),
    "artillery": _fixed("炮术", 1, "Artillery"),
    "charm": _fixed("魅惑", 15, "取悦", "Charm"),
    "climb": _fixed("攀爬", 20, "Climb"),
    "computer_use": _fixed("计算机使用", 5, "Computer Use"),
    "credit_rating": _fixed("信用评级", 0, "信用", "Credit Rating", improvable=False),
    "cryptography": _fixed("密码学", 1, "Cryptography"),
    "cthulhu_mythos": _fixed("克苏鲁神话", 0, "Cthulhu Mythos", improvable=False),
    "demolitions": _fixed("爆破", 1, "Demolitions"),
    "disguise": _fixed("乔装", 5, "Disguise"),
    "diving": _fixed("潜水", 1, "Diving"),
    "dodge": _attribute("闪避", "DEX", 2, "Dodge"),
    "drive_auto": _fixed("汽车驾驶", 20, "Drive Auto"),
    "electrical_repair": _fixed("电气维修", 10, "Electrical Repair"),
    "electronics": _fixed("电子学", 1, "Electronics"),
    "engineering": _fixed("工程学", 1, "Engineering"),
    "fast_talk": _fixed("话术", 5, "Fast Talk"),
    "fighting_brawl": _fixed("格斗（斗殴）", 25, "斗殴", "Fighting (Brawl)"),
    "fighting_sword": _fixed("格斗（剑）", 20, "剑术", "Fighting (Sword)"),
    "fighting_axe": _fixed("格斗（斧）", 20, "斧", "Fighting (Axe)"),
    "firearms_handgun": _fixed("射击（手枪）", 20, "手枪", "Firearms (Handgun)"),
    "firearms_rifle_shotgun": _fixed("射击（步枪/霰弹枪）", 25, "步枪/霰弹枪", "Firearms (Rifle/Shotgun)"),
    "firearms_smg": _fixed("射击（冲锋枪）", 15, "冲锋枪", "Firearms (Submachine Gun)"),
    "firearms_bow": _fixed("射击（弓/弩）", 15, "弓/弩", "Firearms (Bow)"),
    "first_aid": _fixed("急救", 30, "First Aid"),
    "forensic_science": _fixed("司法科学", 1, "法医学", "Forensic Science"),
    "forgery": _fixed("伪造", 5, "Forgery"),
    "history": _fixed("历史", 5, "History"),
    "hypnosis": _fixed("催眠", 1, "Hypnosis"),
    "intimidate": _fixed("恐吓", 15, "Intimidate"),
    "jump": _fixed("跳跃", 20, "Jump"),
    "language_own": _attribute("母语", "EDU", 1, "Own Language", "Language (Own)"),
    "law": _fixed("法律", 5, "Law"),
    "library_use": _fixed("图书馆使用", 20, "Library Use"),
    "listen": _fixed("聆听", 20, "Listen"),
    "locksmith": _fixed("锁匠", 1, "Locksmith"),
    "mechanical_repair": _fixed("机械维修", 10, "Mechanical Repair"),
    "medicine": _fixed("医学", 1, "Medicine"),
    "natural_world": _fixed("博物学", 10, "Natural World"),
    "navigate": _fixed("导航", 10, "Navigate"),
    "occult": _fixed("神秘学", 5, "Occult"),
    "operate_heavy_machinery": _fixed("操作重型机械", 1, "Operate Heavy Machinery"),
    "persuade": _fixed("说服", 10, "Persuade"),
    "pharmacy": _fixed("药学", 1, "Pharmacy"),
    "pilot_boat": _fixed("驾驶（船）", 1, "驾驶（船舶）", "Pilot (Boat)"),
    "pilot_aircraft": _fixed("驾驶（飞行器）", 1, "Pilot (Aircraft)"),
    "psychoanalysis": _fixed("精神分析", 1, "Psychoanalysis"),
    "psychology": _fixed("心理学", 10, "Psychology"),
    "read_lips": _fixed("读唇", 1, "Read Lips"),
    "ride": _fixed("骑术", 5, "Ride"),
    "science_biology": _fixed("科学（生物学）", 1, "生物学", "Science (Biology)"),
    "science_chemistry": _fixed("科学（化学）", 1, "化学", "Science (Chemistry)"),
    "science_geology": _fixed("科学（地质学）", 1, "地质学", "Science (Geology)"),
    "science_physics": _fixed("科学（物理学）", 1, "物理学", "Science (Physics)"),
    "sleight_of_hand": _fixed("妙手", 10, "Sleight of Hand"),
    "spot_hidden": _fixed("侦查", 25, "Spot Hidden"),
    "stealth": _fixed("潜行", 20, "Stealth"),
    "survival_woodland": _fixed("生存（林地）", 10, "Survival (Woodland)"),
    "survival_desert": _fixed("生存（沙漠）", 10, "Survival (Desert)"),
    "survival_sea": _fixed("生存（海洋）", 10, "Survival (Sea)"),
    "survival_polar": _fixed("生存（极地）", 10, "Survival (Polar)"),
    "swim": _fixed("游泳", 20, "Swim"),
    "throw": _fixed("投掷", 20, "Throw"),
    "track": _fixed("追踪", 10, "Track"),
    "weather_lore": _fixed("气象学", 1, "Meteorology", "Weather Lore"),
}


SKILL_ALIASES: dict[str, str] = {
    alias.casefold(): ident
    for ident, row in STANDARD_SKILLS.items()
    for alias in (ident, *row["aliases"])
}
NON_IMPROVABLE_SKILLS = frozenset(ident for ident, row in STANDARD_SKILLS.items() if not row["improvable"])


def standard_skill(ident: str) -> dict[str, Any] | None:
    row = STANDARD_SKILLS.get(str(ident))
    return deepcopy(row) if row else None


def standard_skill_id(label: str) -> str | None:
    return SKILL_ALIASES.get(str(label).strip().casefold())


def standard_skill_value(ident: str, attributes: dict[str, Any]) -> tuple[str, int] | None:
    row = STANDARD_SKILLS.get(str(ident))
    if not row:
        return None
    base = row["base"]
    if base["kind"] == "fixed":
        value = int(base["value"])
    else:
        attribute = str(base["attribute"])
        if attribute not in attributes:
            return None
        value = int(attributes[attribute]) // int(base["divisor"])
    return str(row["label"]), value


def standard_skill_record(ident: str, attributes: dict[str, Any], *, marked: bool = False) -> dict[str, Any] | None:
    resolved = standard_skill_value(ident, attributes)
    if not resolved:
        return None
    label, value = resolved
    return {"id": str(ident), "label": label, "value": value, "development_mark": bool(marked)}


def canonical_skill_table() -> str:
    """Model-facing IDs generated from the runtime registry.

    Numeric bases remain engine-private: the compiler only needs the stable ID,
    and showing targets encourages needless character-sheet arithmetic in model
    reasoning.  The same registry still resolves every value mechanically.
    """
    lines = [
        "# STANDARD SKILL CATALOG",
        "Use the exact ID only. Values are engine-private: never inspect, infer, calculate, or mention trained/base targets before compile.",
        "",
    ]
    for ident, row in STANDARD_SKILLS.items():
        lines.append(f"- {ident}: {row['label']}{'' if row['improvable'] else ' (not improvable)'}")
    return "\n".join(lines)
