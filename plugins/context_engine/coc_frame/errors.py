"""Player-safe context-engine errors.

Only these messages may cross the tool/context boundary.  Raw diagnostics are
logged locally by the adapter and are never returned to the model.
"""
from __future__ import annotations


class CocPublicError(ValueError):
    def __init__(self, code: str, message: str, *, path: str = "", next_step: str | None = None):
        super().__init__(message)
        self.error_code = str(code)
        self.public_message = str(message)
        self.error_path = str(path)
        self.next_step = next_step


class UnknownAbilityError(CocPublicError):
    def __init__(self, *, path: str = "ability_ref.id"):
        super().__init__(
            "unknown_ability_ref",
            "指定能力不在角色档案或标准技能目录中。",
            path=path,
            next_step="wait_for_player",
        )
