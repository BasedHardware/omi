"""Server-owned backfill evidence. Never constructed from upload context."""

from dataclasses import dataclass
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
    generation: int | None = None
    pinned_hold: bool = False

    def enabled(self, uid):
        return (
            # Already pinned owners have always sent held WAVs to Go. Preserve
            # that route, including its period, even while enrollment is off.
            (backfill_route_enabled() or (self.pinned_hold and self.generation is None))
            and external_session_cohort_contains(uid)
            and not step0_session_cohort_contains(uid)
        )

    def metadata(self):
        if self.generation is not None:
            return {'journal_generation': self.generation}
        return {'hold_content': self.content_id, 'hold_period': self.period, 'hold_release': self.release}


def receipt(uid, content_id):
    """Look up only committed manifests. A transport failure is never evidence of absence."""
    if not re.fullmatch('[a-f0-9]{64}', content_id):
        raise ValueError('invalid backfill content')
    row = go_session._call('GET', '/internal/batch/session-backfill/' + content_id, uid)
    if not row or row.get('content_id') != content_id:
        raise GoAdmissionUnavailable('backfill receipt unavailable')
    if row.get('cancelled'):
        raise GoAdmissionUnavailable('backfill receipt cancelled')
    if row.get('found') is False:
        return row
    handle = row.get('job_id')
    if row.get('found') is not True or not isinstance(handle, str) or not go_session.is_handle(handle):
        raise GoAdmissionUnavailable('invalid backfill receipt')
    return row


def terminal_hold(uid, content_id, handle):
    row = receipt(uid, content_id)
    seconds = row.get('seconds')
    if (
        row.get('job_id') == handle
        and (row.get('projected') is True or (row.get('failed') is True and seconds == 0))
        and type(seconds) in (int, float)
        and math.isfinite(seconds)
        and 0 <= seconds <= 128 * 7200
    ):
        return row
    return None
