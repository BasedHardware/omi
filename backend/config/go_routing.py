"""The one rule for whether Go may take, keep or finish an owner's work (SCA-10339).

Every caller asks ``decide`` with the owner's durable pin, the intake state, bucket membership and whether Go
already owns the recording. Nothing else decides this: not the percent, not the pause, not a Python pin.
"""

from enum import StrEnum


class Intake(StrEnum):
    OPEN = 'open'
    PAUSED = 'paused'
    UNREADABLE = 'unreadable'  # Read error beyond the last-good grace: answers like a pause.


class Decision(StrEnum):
    NEW_TO_GO = 'new_to_go'  # First move to Go: needs open intake and bucket membership.
    CONTINUE_IN_GO = 'continue_in_go'  # Already in Go custody: only an open intake matters, never the percent.
    FINISH_HANDBACK = 'finish_handback'  # Parked to_python: move on, back to Go only if it would take a first move.
    WAIT_AND_RETRY = 'wait_and_retry'  # Go custody (or a Go-owned recording) while paused: 503, never Python.
    PYTHON = 'python'


GO_CUSTODY = ('to_go', 'go')


def decide(engine: str | None, intake: Intake, in_bucket: bool, go_owns_recording: bool = False) -> Decision:
    """``engine`` is the owner's durable pin: python, to_go, go, to_python, or None when there is none."""
    if engine == 'to_python':
        return Decision.FINISH_HANDBACK
    if engine in GO_CUSTODY:
        return Decision.CONTINUE_IN_GO if intake is Intake.OPEN else Decision.WAIT_AND_RETRY
    # No pin or a python pin. A recording Go already owns never splits onto Python.
    if go_owns_recording:
        return Decision.WAIT_AND_RETRY
    return Decision.NEW_TO_GO if intake is Intake.OPEN and in_bucket else Decision.PYTHON


def admits(decision: Decision) -> bool:
    """True when Go may take this work now."""
    return decision in (Decision.NEW_TO_GO, Decision.CONTINUE_IN_GO)
