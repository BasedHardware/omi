"""Server-owned backfill evidence. Never constructed from upload context."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import math
import re
import time

from config.go_batch import backfill_route_enabled, external_session_cohort_contains, step0_session_cohort_contains
from database import batch_pipeline_backfill_usage as backfill_usage, llm_usage, monthly_usage_totals
from database.batch_pipeline_projection_usage import charge_chain, commit_usage
from utils.batch_pipeline import go_session, speech_steps
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable


@dataclass(frozen=True)
class Backfill:
    content_id: str
    period: str = ''
    release: str = ''
    generation: int | None = None
    pinned_hold: bool = False
    accepted_at: float | None = None
    # Asked in the thread that sends, right before the request. False: do not send, ask everything again later.
    still_allowed: Callable[[], bool] | None = None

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
            (backfill_route_enabled() or (self.pinned_hold and self.generation is None))
            and external_session_cohort_contains(uid, established=self.pinned_hold)
            and not step0_session_cohort_contains(uid)
        )

    def metadata(self):
        if self.generation is not None:
            return {'journal_generation': self.generation}
        return {'hold_content': self.content_id, 'hold_period': self.period, 'hold_release': self.release}

    def capture_facts(self):
        """Sent in the capture header, which a workerd that does not know a fact accepts and ignores."""
        if self.generation is not None or not self.accepted_at:
            return {}
        return {'hold_accepted_at': datetime.fromtimestamp(self.accepted_at, timezone.utc).isoformat()}


def supports_target(conversation_id, target):
    return not target.get('record_lane_owner') and not (conversation_id and (not target or target.get('deleted')))


def eligible(
    backfill, uid, content_id, lane, decode, admission_store, previous, byok_enabled, repair_job_id, group, configured
):
    return (
        backfill is not None
        and backfill.content_id == content_id
        and lane == 'backfill'
        and decode is not None
        and backfill.generation == getattr(admission_store, 'generation', None)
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
        and type(seconds) in (int, float)
        and math.isfinite(seconds)
        and 0 <= seconds <= 128 * 7200
    ):
        return row
    return None


def settle_journal(repo, uid, key, dispatch, handle):
    """Poll without re-admitting audio. Retry fair-use delivery from the durable work ledger."""
    row = receipt(uid, dispatch.id)
    seconds = row.get('journal_seconds')
    if (
        row.get('found') is not True
        or row.get('job_id') != handle
        or type(seconds) not in (float, int)
        or not math.isfinite(seconds)
        or not 0 <= seconds <= 128 * 7200
    ):
        return
    work = repo.owner_ref(key).collection('pendant_journal_work').document(dispatch.id)
    binding = ProjectionBinding(uid, handle, dispatch.id, (dispatch.id,))
    stamp = datetime.now(timezone.utc)
    plan = llm_usage.resolve_usage_plan_id(uid, firestore_client=repo.client) if int(seconds) else None
    accounting = {
        'hour': stamp.strftime('%Y-%m-%d-%H'),
        'updates': backfill_usage.usage_updates(stamp, int(seconds), plan) if int(seconds) else {},
    }

    def debit(tx):
        repo.check_settlement(tx, uid, key)
        ledger = work.get(transaction=tx).to_dict() or {}
        if ledger.get('state') != 'admitted' or ledger.get('batch_job') != handle or ledger.get('key') != key.payload:
            raise RuntimeError('journal work changed')
        if ledger.get('usage_committed_at') is not None:
            return charge_chain(ledger)
        commit_usage(
            repo.client,
            tx,
            work,
            ledger,
            binding,
            accounting,
            seconds,
            stamp.timestamp(),
            monthly_usage_totals.queue_increment,
        )
        return [0.0, seconds], [stamp.timestamp()]

    steps, times = backfill_usage.publish(repo.client, uid, debit)
    speech_steps.record_speech_steps(binding, 'sync_backfill', steps, times, time.time())
    dispatch.delete()
