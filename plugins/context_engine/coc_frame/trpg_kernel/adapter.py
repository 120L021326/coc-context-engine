"""Adapter boundary between the generic intent executor and a game system."""

from __future__ import annotations

from typing import Any, Protocol


class RuleSystemAdapter(Protocol):
    """Minimal contract implemented by a TRPG rule-system adapter.

    The kernel owns control flow and transactions.  The adapter owns mechanic
    schemas, dice freezing, result labels, and system-specific state effects.
    """

    system_id: str

    def result_domain(self, step: dict[str, Any]) -> set[str]: ...

    def to_check(self, character: str, step: dict[str, Any]) -> dict[str, Any] | None: ...

    def to_sanity(self, character: str, step: dict[str, Any]) -> dict[str, Any] | None: ...

    def frozen_result(self, step: dict[str, Any], frozen_check: dict[str, Any] | None) -> str | None: ...
