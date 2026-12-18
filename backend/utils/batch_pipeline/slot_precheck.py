"""Margin 50 row #20: a provider-STT unit that waited for a vendor slot looks again before its fenced read.

A slot wait records ``SLOT_WAIT_CAUSE`` on the unit's outbox row and the claim carries it, so the next
delivery reads the job once without the privacy fence: while every vendor it may use is still full it
waits again without the privacy walk and funding reads (about 15 reads each). No vendor is called and
nothing is written on that path; a free slot, or any doubt, takes the full path as before.
Kill switch: ``BATCH_PROVIDER_STT_SLOT_PRECHECK=off``, read per delivery.
"""

# LIFECYCLE: permanent

from typing import Any

from config.refactor_modes import default_on

SLOT_WAIT_CAUSE = 'slot_wait'
SLOT_PRECHECK_ENV = 'BATCH_PROVIDER_STT_SLOT_PRECHECK'


def enabled() -> bool:
    return default_on(SLOT_PRECHECK_ENV)


def waited(claim: Any) -> bool:
    """Whether the unit's previous delivery ended in a slot wait (the outbox row's ``deferred_reason``)."""
    return (getattr(claim, 'payload', None) or {}).get('deferred_reason') == SLOT_WAIT_CAUSE
