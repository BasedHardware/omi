"""Server-owned backfill evidence. Never constructed from upload context."""

from dataclasses import dataclass, field
from typing import Any
from datetime import datetime, timezone
import math
import re

from config.go_batch import backfill_route_enabled, external_session_cohort_contains, step0_session_cohort_contains
from utils.batch_pipeline import go_session
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable


@dataclass(frozen=True)
class Backfill:
    content_id: str
    period: str = ''
    release: str = ''
    pinned_hold: bool = False
    accepted_at: float | None = None
    binding: Any = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        # Without a usable time in seconds the file is released all the same, and its card is an ordinary one.
        at = self.accepted_at
        # 1e11 is far ahead in seconds and 1973 in milliseconds.
        if at is None or type(at) not in (int, float) or not 0 < at < 1e11:
            object.__setattr__(self, 'accepted_at', None)

    def enabled(self, uid):
        return (
            # Already pinned owners have always sent held WAVs to Go. Preserve
            # that route, including its period, even while enrollment is off.
            (backfill_route_enabled() or self.pinned_hold)
            and external_session_cohort_contains(uid, established=self.pinned_hold)
            and not step0_session_cohort_contains(uid)
        )

    def metadata(self):
        return {'hold_content': self.content_id, 'hold_period': self.period, 'hold_release': self.release}

    def capture_facts(self):
        """Sent in the capture header, which a workerd that does not know a fact accepts and ignores."""
        if not self.accepted_at:
            return {}
        return {'hold_accepted_at': datetime.fromtimestamp(self.accepted_at, timezone.utc).isoformat()}


def supports_target(conversation_id, target):
    return not target.get('record_lane_owner') and not (conversation_id and (not target or target.get('deleted')))


def eligible(backfill, uid, content_id, lane, decode, previous, byok_enabled, repair_job_id, group, configured):
    return (
        backfill is not None
        and backfill.content_id == content_id
        and lane == 'backfill'
        and decode is not None
        and not previous
        and not byok_enabled
        and not repair_job_id
        and group is None
        and configured()
        and backfill.enabled(uid)
    )


def receipt(uid, content_id):
    """Look up only committed manifests. A transport failure is never evidence of absence."""
    if not re.fullmatch('[a-f0-9]{64}', content_id):
        raise ValueError('invalid backfill content')
    row = go_session.backfill_receipt(uid, content_id)
    if not row or row.get('content_id') != content_id:
        raise GoAdmissionUnavailable('backfill receipt unavailable')
    # A committed, purged manifest still owns the original handle. Never
    # resubmit it after a lost admission response, including during rollback.
    if row.get('found') is False and not row.get('cancelled'):
        return row
    handle = row.get('job_id')
    if row.get('found') is not True or not isinstance(handle, str) or not go_session.is_handle(handle):
        raise GoAdmissionUnavailable('invalid backfill receipt')
    return row


def terminal_hold(uid, content_id, handle):
    row = receipt(uid, content_id)
    seconds = row.get('seconds')
    if row.get('cancelled') is True:
        terminal = row.get('purge_terminal') is True and type(row.get('projected')) is bool
    else:
        terminal = (
            row.get('projected') is True
            or (row.get('failed') is True and seconds == 0)
            or (row.get('terminal') is True and row.get('projected') is False and row.get('failed') is False)
        )
    if (
        row.get('found') is True
        and row.get('job_id') == handle
        and terminal
        and (type(seconds) is int or type(seconds) is float)
        and math.isfinite(seconds)
        and 0 <= seconds <= 128 * 7200
    ):
        return row
    return None
