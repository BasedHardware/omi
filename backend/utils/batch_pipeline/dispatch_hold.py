"""Whether a provider-STT unit may be sent, how long a refused one waits and the cause its outbox row records.

A refused unit keeps its audio and spends no attempt, so nothing else ends its loop. The count of refusals
in a row travels in the outbox row's ``deferred_reason``, as in ``slot_precheck``: each one doubles the
pause, up to 15 minutes, and jitter keeps units blocked together from returning together.
"""

# LIFECYCLE: permanent

import random
import re
from collections.abc import Callable
from typing import Any

from database import batch_provider_dispatch
from database.batch_provider_dispatch import DispatchBlocked
from utils.observability.reasons import DispatchRefusalReason

FIRST_WAIT_SECONDS = 60.0
MAX_WAIT_SECONDS = 900.0
_CAUSE = re.compile(r'dispatch_[a-z_]+_(\d{1,4})')


def refusal(store: Any, item: Any, job: dict, *, seconds: float = 0.0) -> DispatchBlocked | None:
    """Why no byte of this unit may be sent now, or None. Any failure to decide refuses."""
    try:
        # The recording belongs to Firestore whichever store holds the queue (PostgresStore.customer_client).
        client = getattr(store, 'customer_client', None) or store.client
        batch_provider_dispatch.check_dispatch(client, item, job, seconds=seconds)
    except DispatchBlocked as error:
        return error
    except Exception:
        return DispatchBlocked(DispatchRefusalReason.UNAVAILABLE)
    return None


class SendGate:
    """The check inside every request of one attempt.

    ``refusals`` are the requests it stopped. ``spent``: a request that may cost money left. ``AudioDispatch``
    takes back one that never connected or was turned away unbilled. Requests go one at a time. ``leaves`` records
    that such a request leaves now; if that fails, it does not leave.
    """

    def __init__(self, store: Any, item: Any, job: dict, *, seconds: float, leaves: Callable[[], None] | None = None):
        self._about, self._leaves = (store, item, job, seconds), leaves
        self.refusals: list[DispatchBlocked] = []
        self.spent = self._spent_before = False

    def for_next(self, leaves: Callable[[], None]) -> 'SendGate':
        """The same check for the next recognizer of this attempt, which has sent nothing yet."""
        store, item, job, seconds = self._about
        return SendGate(store, item, job, seconds=seconds, leaves=leaves)

    def refusal(self) -> DispatchBlocked | None:
        store, item, job, seconds = self._about
        return refusal(store, item, job, seconds=seconds)

    def __call__(self, billable: bool) -> None:
        refused = self.refusal()
        if refused is None and billable and self._leaves is not None:
            try:
                self._leaves()
            except Exception:
                refused = DispatchBlocked(DispatchRefusalReason.UNAVAILABLE)
        if refused is not None:
            self.refusals.append(refused)
            raise refused
        self._spent_before = self.spent
        self.spent = self.spent or billable

    def unbilled(self) -> None:
        self.spent = self._spent_before


def previous(claim: Any) -> int:
    """How many refused sends ended the unit's last deliveries in a row."""
    cause = (getattr(claim, 'payload', None) or {}).get('deferred_reason')
    match = _CAUSE.fullmatch(cause) if isinstance(cause, str) else None
    return int(match.group(1)) if match else 0


def cause(outcome: DispatchRefusalReason, streak: int) -> str:
    return f'dispatch_{outcome.value}_{min(streak + 1, 9999)}'


def wait_seconds(streak: int) -> float:
    longest = min(MAX_WAIT_SECONDS, FIRST_WAIT_SECONDS * 2 ** min(streak, 4))
    return longest * random.uniform(0.75, 1.0)
