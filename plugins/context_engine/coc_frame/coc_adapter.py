"""Call of Cthulhu 7e adapter for the generic TRPG intent kernel."""

from __future__ import annotations

from copy import deepcopy
from typing import Any


SYSTEM_ID = "coc7e"


def mechanic_result_domain(step: dict[str, Any]) -> set[str]:
    mechanic = step.get("mechanics") or {"kind": "deterministic"}
    kind = str(mechanic.get("kind", "deterministic"))
    if kind == "deterministic":
        return {"completed", "blocked"}
    if kind == "keeper_ruling":
        return {str(value) for value in mechanic.get("result_codes", [])}
    if kind in {"ability_check", "opposed_check"}:
        return {"success", "failure", "fumble"}
    if kind == "effect_roll":
        return {"completed"}
    if kind == "sanity":
        return {"completed"}
    raise ValueError("unknown CoC mechanic kind")


def mechanic_to_check(character: str, step: dict[str, Any]) -> dict[str, Any] | None:
    """Lower one activated IR mechanic to the existing CoC dice adapter."""

    mechanic = deepcopy(step.get("mechanics") or {})
    kind = str(mechanic.pop("kind", "deterministic"))
    step_id = str(step["step_id"])
    if kind in {"deterministic", "keeper_ruling", "sanity"}:
        return None
    if kind == "ability_check":
        check = {
            "id": step_id,
            "kind": "ability",
            "character": character,
            "trigger": "declared",
            **mechanic,
        }
        check.setdefault("dice", "1d100")
        check.setdefault("difficulty", "normal")
        check.setdefault("purpose", str(step.get("intent", "")).strip())
        check.setdefault("development_context", {"kind": "standard"})
        return check
    if kind == "opposed_check":
        return {
            "id": step_id,
            "kind": "opposed",
            "character": character,
            "trigger": "declared",
            **mechanic,
        }
    if kind == "effect_roll":
        return {
            "id": step_id,
            "kind": "effect",
            "actors": [character],
            "trigger": "automatic",
            **mechanic,
        }
    raise ValueError("mechanic cannot be lowered to a CoC check")


def mechanic_to_sanity(character: str, step: dict[str, Any]) -> dict[str, Any] | None:
    mechanic = deepcopy(step.get("mechanics") or {})
    if mechanic.pop("kind", "") != "sanity":
        return None
    request = mechanic.pop("request", None)
    if not isinstance(request, dict):
        raise ValueError("sanity mechanic requires request")
    return {"id": str(step["step_id"]), "character": character, **request}


def frozen_result_code(step: dict[str, Any], frozen_check: dict[str, Any] | None) -> str | None:
    mechanic = step.get("mechanics") or {"kind": "deterministic"}
    kind = str(mechanic.get("kind", "deterministic"))
    if kind in {"ability_check", "opposed_check"}:
        if not frozen_check:
            raise ValueError("activated check step is missing its frozen result")
        if frozen_check.get("passed"):
            return "success"
        return "fumble" if frozen_check.get("level") == "fumble" else "failure"
    if kind in {"effect_roll", "sanity"}:
        return "completed"
    return None


class Coc7eAdapter:
    """Concrete CoC rules adapter used through the generic kernel boundary."""

    system_id = SYSTEM_ID

    @staticmethod
    def result_domain(step: dict[str, Any]) -> set[str]:
        return mechanic_result_domain(step)

    @staticmethod
    def to_check(character: str, step: dict[str, Any]) -> dict[str, Any] | None:
        return mechanic_to_check(character, step)

    @staticmethod
    def to_sanity(character: str, step: dict[str, Any]) -> dict[str, Any] | None:
        return mechanic_to_sanity(character, step)

    @staticmethod
    def frozen_result(step: dict[str, Any], frozen_check: dict[str, Any] | None) -> str | None:
        return frozen_result_code(step, frozen_check)


COC7E_ADAPTER = Coc7eAdapter()
