"""System-agnostic intent-program primitives for TRPG context engines."""

from .intent_ir import (
    INTENT_IR_VERSION,
    MAX_STEPS_PER_PROGRAM,
    MAX_STEPS_PER_TURN,
    IntentProgramError,
    compile_intent_programs,
    intent_program_schema,
    program_step,
    step_result_domain,
)

__all__ = [
    "INTENT_IR_VERSION",
    "MAX_STEPS_PER_PROGRAM",
    "MAX_STEPS_PER_TURN",
    "IntentProgramError",
    "compile_intent_programs",
    "intent_program_schema",
    "program_step",
    "step_result_domain",
]
