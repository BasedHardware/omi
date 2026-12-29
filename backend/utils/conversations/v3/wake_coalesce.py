"""SCA-6050 Phase 1: the builder's own wakes, coalesced (default off; ``CONVERSATIONS_V3_WAKE_COALESCE=on|passes``).

C2 (``OrdinaryWakes``): a committed pass creates only the earliest of its ordinary wakes (race retry, unfinished
groups, a held End). Every settlement deadline keeps its own task, as before (#26771): a held row off the page of
the pass an earlier wake starts must still be planned at its deadline, and those tasks are retried while the owner
is busy. The pass the earliest wake starts plans every group it loads again and owes its own next wake; a pending
recording it does not load keeps ``has_pending``'s chain going, and windows a paged pass leaves out have their own
continuation. When a settlement deadline is due no later than the earliest ordinary wake, that settlement pass
carries the work and no ordinary wake is created, unless a settlement wake could not be created. Each ordinary
wake left out is counted ``omi_conversations_v3_wakes_total{result="skipped"}`` under its source.

C3 (``continuation_name``): a paged pass's continuation is named by owner and its due time instead of by the
pass's lease token (``-<minute>-unvisited``, ``-backoff-<second>``; ``triggers.enqueue``). The C1 and C4
trigger-side changes live in ``triggers``.
"""

from typing import Any

from config.conversations_v3 import pass_wakes_coalesced
from utils.conversations.v3 import wake_attribution
from utils.executors import db_executor, run_blocking


def continuation_name(kind: str, token: str) -> dict[str, Any]:
    """Off: by the pass's lease token, one task per pass. On (C3): by owner and due time, a name no plain-minute
    wake holds, shared by every pass of the owner that asks for the same wake."""
    return {'continuation': kind} if pass_wakes_coalesced() else {'wake_key': token}


class OrdinaryWakes:
    """The ordinary wakes one committed pass owes. ``create`` is ``partial(enqueue, uid, source=..., at=at)``."""

    def __init__(self, derive):
        # Off, or for a derive pass, each wake is created where it is found, as before.
        self.coalesce = not derive and pass_wakes_coalesced()
        self.owed = []

    async def add(self, at, create):
        if self.coalesce:
            self.owed.append((at, create))
        else:
            await run_blocking(db_executor, create)

    async def create_earliest(self, first_due, settlement_failed):
        """``first_due``: the earliest settlement deadline this pass gave its own task, or None."""
        first = min(self.owed, key=lambda wake: wake[0], default=None)
        if first is not None and (first_due is None or first[0] < first_due or settlement_failed):
            await run_blocking(db_executor, first[1])
        else:
            first = None
        for wake in self.owed:
            if wake is not first:
                wake_attribution.wake(wake[1].keywords['source'], 'skipped')
