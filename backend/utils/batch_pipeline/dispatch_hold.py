"""Whether a provider-STT unit may be sent, how long a refused one waits and the cause its outbox row records.

A refused unit keeps its audio and spends no attempt, so nothing else ends its loop. The count of refusals
in a row travels in the outbox row's ``deferred_reason``, as in ``slot_precheck``: each one doubles the
pause, up to 15 minutes, and jitter keeps units blocked together from returning together.

The same cause names an attempt that was refused before its first byte but could not be given back yet (a
privacy fence, a store outage), so a later delivery returns it instead of settling it as sent and billed.
"""

# LIFECYCLE: permanent

import random
import re
from typing import Any

from database import batch_provider_dispatch
from database.batch_provider_dispatch import DispatchBlocked
from utils.observability.reasons import DispatchRefusalReason

FIRST_WAIT_SECONDS = 60.0
MAX_WAIT_SECONDS = 900.0
_CAUSE = re.compile(r'dispatch_[a-z_]+_(\d{1,4})(?::([0-9a-f]{32}))?')


def refusal(store: Any, item: Any, job: dict, *, seconds: float = 0.0) -> DispatchBlocked | None:
    """Why no byte of this unit may be sent now, or None. Any failure to decide refuses."""
    try:
        client = getattr(store, 'dispatch_client', None) or store.client
        batch_provider_dispatch.check_dispatch(client, item, job, seconds=seconds)
    except DispatchBlocked as error:
        return error
    except Exception:
        return DispatchBlocked(DispatchRefusalReason.UNAVAILABLE)
    return None


def previous(claim: Any) -> tuple[int, str | None]:
    """How many refused sends ended the unit's last deliveries in a row, and the attempt still to give back."""
    cause = (getattr(claim, 'payload', None) or {}).get('deferred_reason')
    match = _CAUSE.fullmatch(cause) if isinstance(cause, str) else None
    return (int(match.group(1)), match.group(2)) if match else (0, None)


def cause(outcome: DispatchRefusalReason, streak: int, unsent: str | None = None) -> str:
    return f'dispatch_{outcome.value}_{min(streak + 1, 9999)}' + (f':{unsent}' if unsent else '')


def wait_seconds(streak: int) -> float:
    longest = min(MAX_WAIT_SECONDS, FIRST_WAIT_SECONDS * 2 ** min(streak, 4))
    return longest * random.uniform(0.75, 1.0)
