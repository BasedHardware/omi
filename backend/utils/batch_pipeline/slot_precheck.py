"""Margin 50 row #20: a provider-STT unit that waited for a vendor slot looks again before its fenced read.

A slot wait records ``SLOT_WAIT_CAUSE`` on the unit's outbox row and the claim carries it, so the next
delivery reads the job once without the privacy fence: while every vendor it may use is still full it
waits again without the privacy walk and funding reads (about 15 reads each). No vendor is called and
nothing is written on that path; a free slot, or any doubt, takes the full path as before.
Unfenced repeats are capped: after ``MAX_UNFENCED`` in a row the next delivery takes the fenced read,
so a deleted conversation's unit is discarded within about 90 s even while the vendors stay full.
Kill switch: ``BATCH_PROVIDER_STT_SLOT_PRECHECK=off``, read per delivery.
"""

# LIFECYCLE: permanent

from typing import Any

from config.refactor_modes import default_on

SLOT_WAIT_CAUSE = 'slot_wait'
UNFENCED_CAUSE_PREFIX = 'slot_wait_unfenced_'
MAX_UNFENCED = 11
SLOT_PRECHECK_ENV = 'BATCH_PROVIDER_STT_SLOT_PRECHECK'


def enabled() -> bool:
    return default_on(SLOT_PRECHECK_ENV)


def unfenced_streak(claim: Any) -> int | None:
    """How many unfenced slot waits ended the unit's last deliveries in a row, or None when its last
    delivery did not end in a slot wait (the outbox row's ``deferred_reason``)."""
    cause = (getattr(claim, 'payload', None) or {}).get('deferred_reason')
    if cause == SLOT_WAIT_CAUSE:
        return 0
    if isinstance(cause, str) and cause.startswith(UNFENCED_CAUSE_PREFIX):
        count = cause[len(UNFENCED_CAUSE_PREFIX) :]
        return int(count) if count.isdigit() else None
    return None


def may_skip_fence(streak: int | None) -> bool:
    return streak is not None and streak < MAX_UNFENCED and enabled()


def unfenced_cause(streak: int) -> str:
    return f'{UNFENCED_CAUSE_PREFIX}{streak + 1}'
