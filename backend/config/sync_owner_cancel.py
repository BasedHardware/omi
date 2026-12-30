"""Owner-requested cancellation of an uploaded, not-yet-processed sync recording. No IO at import."""

import os
from typing import Any, Mapping

SWITCH = 'SYNC_JOB_OWNER_CANCEL_ENABLED'
_OFF = frozenset({'false', '0', 'off', 'no'})


def enabled() -> bool:
    """Kill switch, on unless explicitly off. Read per request."""
    return os.getenv(SWITCH, 'true').strip().lower() not in _OFF


# Set on a batch receipt when the owner deleted the recording while some of its pieces were
# already in a conversation or still running. It stays as long as the receipt. Assignment refuses
# new text under it and admission treats the receipt as cancelled, whatever its status.
OWNER_CANCEL_REQUESTED_FIELD = 'owner_cancel_requested_at'


def owner_cancel_requested(row: Mapping[str, Any]) -> bool:
    return row.get(OWNER_CANCEL_REQUESTED_FIELD) is not None


def owner_cancelled(row: Mapping[str, Any]) -> bool:
    """The owner deleted this upload: under this receipt the same bytes are not admitted, acknowledged or redriven."""
    return row.get('status') == 'owner_cancelled' or owner_cancel_requested(row)


# An operator stopped a unit that the owner had asked to delete. The owner-cancel route erases it on their next
# request; what it has to leave alone, the operator ends.
OPERATOR_STOP_TOKEN = 'stopped-dec26'


def stopped_by_operator(job: Mapping[str, Any]) -> bool:
    return job.get('state') == 'privacy_blocked' and job.get('token') == OPERATOR_STOP_TOKEN
