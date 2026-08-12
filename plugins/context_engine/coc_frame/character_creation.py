"""Structured character-concept policy shared by schemas and runtime checks.

The model classifies player-authored prose into this finite vocabulary.  The
runtime deliberately does not scan names, occupations, backgrounds, skills, or
equipment for natural-language keywords.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from .standard_skills import standard_skill_id


ORIGIN_TYPES = (
    "setting_native_human",
    "setting_native_nonhuman",
    "otherworldly",
    "unknown",
)
CAPABILITY_TIERS = ("ordinary_human", "exceptional_human", "supernatural")
TECHNOLOGY_FITS = ("setting_appropriate", "anachronistic", "not_applicable", "unknown")
SETTING_FITS = ("compatible", "incompatible", "unknown")
SETTING_CONFLICTS = (
    "historical",
    "social_or_occupational",
    "biographical",
    "rules_framework",
    "other",
)
SUPERNATURAL_TRAITS = (
    "spellcasting",
    "supernatural_resistance",
    "supernatural_attack",
    "supernatural_mobility",
    "supernatural_perception",
    "nonhuman_physiology",
    "other",
)
BACKGROUND_MECHANICAL_CLAIMS = (
    "san_loss_reduction",
    "san_immunity",
    "damage_reduction",
    "attribute_or_skill_bonus",
    "spell_or_power_access",
    "other",
)
NONSTANDARD_SKILL_CATEGORIES = (
    "mundane_specialization",
    "setting_specific",
    "supernatural_capability",
)
POLICY_KEYS = {
    "setting_label",
    "allowed_origin_types",
    "maximum_capability_tier",
    "supernatural_traits",
    "background_mechanical_claims",
    "technology",
    "setting_consistency",
    "allowed_nonstandard_skill_categories",
}
CONCEPT_FIELDS = (
    "summary",
    "origin_type",
    "capability_tier",
    "technology_fit",
    "setting_fit",
    "setting_conflicts",
    "supernatural_traits",
    "background_mechanical_claims",
    "nonstandard_skills",
)
CONCEPT_KEYS = set(CONCEPT_FIELDS)


class CharacterConceptViolation(ValueError):
    """A complete semantic classification conflicts with the selected policy."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _strict_object(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": required,
    }


def character_concept_schema() -> dict[str, Any]:
    """Return the provider-visible semantic classification contract."""
    text = {"type": "string", "minLength": 1}
    return _strict_object(
        {
            "summary": {
                **text,
                "maxLength": 240,
                "description": "忠实概括玩家声明的角色概念；不得弱化、删除或自行合理化超自然与机械效果。",
            },
            "origin_type": {
                "type": "string",
                "enum": list(ORIGIN_TYPES),
                "description": "按角色在虚构世界中的真实来源分类；异世界/跨维度真实来客属于 otherworldly，扮演、艺名、信念或妄想不因此改变来源。",
            },
            "capability_tier": {
                "type": "string",
                "enum": list(CAPABILITY_TIERS),
                "description": "按玩家声称角色实际拥有的最高能力分类，不按题材词汇分类。真实法术、超人能力或超自然抗性属于 supernatural。",
            },
            "technology_fit": {
                "type": "string",
                "enum": list(TECHNOLOGY_FITS),
                "description": "装备和技术相对当前模组时代的适配性；没有具体技术声明时用 not_applicable，无法判断时用 unknown。",
            },
            "setting_fit": {
                "type": "string",
                "enum": list(SETTING_FITS),
                "description": "综合判断概念是否与当前模组公开的时代、社会、职业、人物履历及规则框架相容；不要根据单个词判断。",
            },
            "setting_conflicts": {
                "type": "array",
                "uniqueItems": True,
                "items": {"type": "string", "enum": list(SETTING_CONFLICTS)},
                "description": "完整列出实际存在的设定冲突类别；setting_fit=compatible 时必须为空，incompatible 时至少一项。",
            },
            "supernatural_traits": {
                "type": "array",
                "uniqueItems": True,
                "items": {"type": "string", "enum": list(SUPERNATURAL_TRAITS)},
                "description": "列出玩家作为世界事实声称的全部超自然特质；纯表演、误解、信念或无机械效果的风格描述不列入。",
            },
            "background_mechanical_claims": {
                "type": "array",
                "uniqueItems": True,
                "items": {"type": "string", "enum": list(BACKGROUND_MECHANICAL_CLAIMS)},
                "description": "列出试图由职业、背景或身份文字直接获得的全部规则效果，例如 SAN 减免、免疫或法术能力。",
            },
            "nonstandard_skills": {
                "type": "array",
                "items": _strict_object(
                    {
                        "label": {
                            **text,
                            "description": "逐字复制 character.skills 中不在 STANDARD SKILL CATALOG 的技能标签。",
                        },
                        "category": {
                            "type": "string",
                            "enum": list(NONSTANDARD_SKILL_CATEGORIES),
                            "description": "根据该技能代表的真实能力分类，不根据名称关键词分类。",
                        },
                    },
                    ["label", "category"],
                ),
                "description": "必须完整覆盖角色当前全部非标准技能；没有时发送空数组。",
            },
        },
        list(CONCEPT_FIELDS),
    )


def default_character_creation_policy(setting_label: str = "默认 CoC 7e 现实人类调查员框架") -> dict[str, Any]:
    return {
        "setting_label": setting_label,
        "allowed_origin_types": ["setting_native_human"],
        "maximum_capability_tier": "exceptional_human",
        "supernatural_traits": "forbidden",
        "background_mechanical_claims": "forbidden",
        "technology": "setting_appropriate_only",
        "setting_consistency": "compatible_only",
        "allowed_nonstandard_skill_categories": ["mundane_specialization"],
    }


def normalize_character_creation_policy(value: Any, *, fallback_label: str = "") -> dict[str, Any]:
    """Validate manifest policy or return the conservative CoC default."""
    if value is None:
        return default_character_creation_policy(fallback_label or "默认 CoC 7e 现实人类调查员框架")
    if not isinstance(value, dict) or set(value) != POLICY_KEYS:
        raise ValueError("manifest.character_creation_policy has unknown or missing fields")
    policy = deepcopy(value)
    label = str(policy.get("setting_label", "")).strip()
    origins = policy.get("allowed_origin_types")
    categories = policy.get("allowed_nonstandard_skill_categories")
    if not label:
        raise ValueError("manifest.character_creation_policy.setting_label must be non-empty")
    if not isinstance(origins, list) or not origins or not all(isinstance(item, str) for item in origins) or len(origins) != len(set(origins)) or not set(origins) <= set(ORIGIN_TYPES):
        raise ValueError("manifest.character_creation_policy.allowed_origin_types is invalid")
    if policy.get("maximum_capability_tier") not in CAPABILITY_TIERS:
        raise ValueError("manifest.character_creation_policy.maximum_capability_tier is invalid")
    if policy.get("supernatural_traits") not in {"forbidden", "allowed"}:
        raise ValueError("manifest.character_creation_policy.supernatural_traits is invalid")
    if policy.get("background_mechanical_claims") != "forbidden":
        raise ValueError("manifest.character_creation_policy.background_mechanical_claims is invalid")
    if policy.get("technology") not in {"setting_appropriate_only", "unrestricted"}:
        raise ValueError("manifest.character_creation_policy.technology is invalid")
    if policy.get("setting_consistency") not in {"compatible_only", "unrestricted"}:
        raise ValueError("manifest.character_creation_policy.setting_consistency is invalid")
    if not isinstance(categories, list) or not all(isinstance(item, str) for item in categories) or len(categories) != len(set(categories)) or not set(categories) <= set(NONSTANDARD_SKILL_CATEGORIES):
        raise ValueError("manifest.character_creation_policy.allowed_nonstandard_skill_categories is invalid")
    policy["setting_label"] = label
    return policy


def character_creation_policy(manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    manifest = manifest or {}
    label = str(manifest.get("title") or manifest.get("id") or "").strip()
    return normalize_character_creation_policy(
        manifest.get("character_creation_policy"),
        fallback_label=f"{label}的现实人类调查员框架" if label else "",
    )


def normalize_character_concept(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != CONCEPT_KEYS:
        raise ValueError("concept_assessment has unknown or missing fields")
    concept = deepcopy(value)
    concept["summary"] = str(concept.get("summary", "")).strip()
    if not concept["summary"] or len(concept["summary"]) > 240:
        raise ValueError("concept_assessment.summary must contain 1-240 characters")
    for field, choices in (
        ("origin_type", ORIGIN_TYPES),
        ("capability_tier", CAPABILITY_TIERS),
        ("technology_fit", TECHNOLOGY_FITS),
        ("setting_fit", SETTING_FITS),
    ):
        if concept.get(field) not in choices:
            raise ValueError(f"concept_assessment.{field} is invalid")
    for field, choices in (
        ("supernatural_traits", SUPERNATURAL_TRAITS),
        ("background_mechanical_claims", BACKGROUND_MECHANICAL_CLAIMS),
        ("setting_conflicts", SETTING_CONFLICTS),
    ):
        values = concept.get(field)
        if not isinstance(values, list) or not all(isinstance(item, str) for item in values) or len(values) != len(set(values)) or not set(values) <= set(choices):
            raise ValueError(f"concept_assessment.{field} is invalid")
    conflicts = concept["setting_conflicts"]
    if (concept["setting_fit"] == "compatible" and conflicts) or (concept["setting_fit"] == "incompatible" and not conflicts):
        raise CharacterConceptViolation(
            "character_concept_incomplete",
            "角色概念的 setting_fit 与 setting_conflicts 不一致。本次建卡未写入；请忠实分类后重试。",
        )
    rows = concept.get("nonstandard_skills")
    if not isinstance(rows, list):
        raise ValueError("concept_assessment.nonstandard_skills must be an array")
    labels: set[str] = set()
    normalized_rows: list[dict[str, str]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) != {"label", "category"}:
            raise ValueError(f"concept_assessment.nonstandard_skills[{index}] is invalid")
        label = str(row.get("label", "")).strip()
        category = str(row.get("category", ""))
        if not label or label in labels or category not in NONSTANDARD_SKILL_CATEGORIES:
            raise ValueError(f"concept_assessment.nonstandard_skills[{index}] is invalid")
        labels.add(label)
        normalized_rows.append({"label": label, "category": category})
    concept["nonstandard_skills"] = normalized_rows
    return concept


def validate_character_concept(candidate: dict[str, Any], value: Any, policy: dict[str, Any]) -> dict[str, Any]:
    """Validate semantic categories and their exact coverage of custom skills."""
    concept = normalize_character_concept(value)
    skills = candidate.get("skills") if isinstance(candidate.get("skills"), dict) else {}
    actual_custom = {str(label).strip() for label in skills if str(label).strip() and standard_skill_id(str(label)) is None}
    classified = {row["label"] for row in concept["nonstandard_skills"]}
    if actual_custom != classified:
        missing = sorted(actual_custom - classified)
        extra = sorted(classified - actual_custom)
        detail = []
        if missing:
            detail.append("未分类：" + "、".join(missing))
        if extra:
            detail.append("并非当前自定义技能：" + "、".join(extra))
        raise CharacterConceptViolation(
            "character_concept_incomplete",
            "角色概念分类没有完整对应当前非标准技能（" + "；".join(detail) + "）。本次建卡未写入；请忠实分类后重试。",
        )

    reasons: list[str] = []
    if concept["origin_type"] not in policy["allowed_origin_types"]:
        reasons.append("角色来源不属于当前设定允许的调查员来源")
    tier_rank = {name: index for index, name in enumerate(CAPABILITY_TIERS)}
    if tier_rank[concept["capability_tier"]] > tier_rank[policy["maximum_capability_tier"]]:
        reasons.append("角色实际能力超过当前设定允许的人类能力上限")
    if concept["supernatural_traits"] and policy["supernatural_traits"] == "forbidden":
        reasons.append("当前设定不允许玩家角色自带真实超自然特质")
    if concept["background_mechanical_claims"]:
        reasons.append("职业、背景或身份文字不能直接赋予 SAN 抗性、免疫、加值或法术等机械效果")
    if policy["technology"] == "setting_appropriate_only" and concept["technology_fit"] not in {"setting_appropriate", "not_applicable"}:
        reasons.append("装备或技术尚未确认符合当前模组时代")
    if policy["setting_consistency"] == "compatible_only" and concept["setting_fit"] != "compatible":
        labels = {
            "historical": "历史时代",
            "social_or_occupational": "社会或职业身份",
            "biographical": "人物履历",
            "rules_framework": "规则框架",
            "other": "其他设定",
        }
        detail = "、".join(labels[item] for item in concept["setting_conflicts"]) or "未确认的设定适配"
        reasons.append("角色概念与当前模组存在设定冲突：" + detail)
    disallowed_categories = sorted(
        {row["category"] for row in concept["nonstandard_skills"]}
        - set(policy["allowed_nonstandard_skill_categories"])
    )
    if disallowed_categories:
        reasons.append("存在当前设定不允许的非标准技能类别")
    if reasons:
        raise CharacterConceptViolation(
            "character_concept_not_allowed",
            f"无法接受当前角色概念（{policy['setting_label']}）：" + "；".join(reasons) + "。本次建卡未写入或更新；请修改概念后重新提交。",
        )
    return concept
