"""Park an owner-chain head whose output target is gone (#28140).

Two refusals raise ``ProjectionBlocked`` at the head, so the generic 24 h head bound never sees
them and every later result of the owner waits behind them:

- ``canonical_source_unavailable``: a racer (a job that computed its own result) waits on a
  canonical source result that ``current()`` never accepts again;
- ``deleted_target``: the conversation the assignment would write into (or one of its donors)
  is deleted, while every input of the row is live, so the no-text deletion disposition refuses.

Once the row was committed ``PARK_AGE_SECONDS`` ago, the head takes the existing recoverable
``quarantine_held`` disposition. The hold transaction reruns every ordinary fence (binding,
content-ledger owner, input privacy, predecessor) and rechecks the refusal itself. It writes no
conversation and keeps the committed result, its audio and the held job for reviewed recovery.
"""

import logging
import math

from google.cloud import firestore
from prometheus_client import Counter

from config.batch_pipeline import projection_gone_target_head_enabled
from config.policy import ProjectionPolicy
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason
from database.batch_pipeline_projection_protocol import ProjectionReplay
from database.batch_pipeline_source_projection import racer_canonical
from database.batch_pipeline_source_reuse import TABLE, receipt_id
from database.batch_pipeline_store import FirestoreTransaction
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.projection_disposition import mirror_assignment
from utils.observability.fallback import record_fallback
from utils.observability.queue_flow_transaction import track_queue_transaction

logger = logging.getLogger(__name__)

# Same bound as the generic failing-head rule (``projection.PROJECTION_HEAD_RETRY_SECONDS``). Measured
# from the immutable commit time, so a run of refusing rows drains in one walk instead of one bound each.
PARK_AGE_SECONDS = 24 * 3600.0
PARK_REASONS = ('canonical_source_unavailable', 'deleted_target')
# Bounded token on the held result row; never an identifier.
PARK_REASON_FIELD = 'projection_park_reason'
PARKED = Counter(
    'omi_batch_pipeline_projection_head_parked_total',
    'Owner-chain heads held after a gone-target refusal (#28140), result and audio retained',
    ['reason'],
)


def park_reason(error: BaseException) -> str | None:
    reason = getattr(type(error), 'park_reason', None)
    return reason if reason in PARK_REASONS else None


def _old_enough(entry: dict, now: float) -> bool:
    committed = entry.get('committed_at')
    return (
        isinstance(committed, (int, float))
        and not isinstance(committed, bool)
        and math.isfinite(committed)
        and now - committed >= PARK_AGE_SECONDS
    )


def _target_deleted(session, transaction, conversation_id: str) -> bool:
    """The same fence that refused the plan still refuses this conversation as deleted.

    A tombstone, or a deleted row without a redirect. A restored, live or missing conversation passes the
    fence, so the row keeps waiting on its ordinary path instead of parking.
    """
    try:
        session.guard(transaction, [conversation_id])
    except BatchPrivacyBlocked as error:
        return error.reason == BatchPrivacyReason.CONVERSATION_DELETED
    return False


def _canonical_unavailable(store, transaction, session) -> bool:
    """The racer branch of ``project_alias`` still waits: no alias, no fallback, no own source range."""
    job = session.job
    if not job.get('source_reuse_key') or job.get('source_alias') or job.get('source_alias_fallback'):
        return False
    view = FirestoreTransaction(store.client, store.store.namespace, transaction)
    row = view.get(TABLE, receipt_id(job['source_reuse_key']))
    if not row or row.get('segment_id') == session.segment_id:
        return False
    try:
        return racer_canonical(view, WorkItem.from_dict(job), job, session.now) is None
    except BatchPrivacyBlocked:
        return False  # A privacy refusal keeps its own disposition.


def park_head(
    store, segment_id: str, job: dict | None, entry: dict | None, binding, error: BaseException, now: float
) -> bool:
    """True only when this call committed the hold; the watermark then names ``segment_id``.

    Idempotent: a receipt written by anyone (this hold included) replays as a no-op.
    """
    reason = park_reason(error)
    if (
        reason is None
        or job is None
        or entry is None
        or not projection_gone_target_head_enabled()
        or job.get('shadow')
        or entry.get('projection_redriven_at')
        or not _old_enough(entry, now)
    ):
        return False
    raw_deleted = getattr(error, 'conversation_id', None)
    deleted = raw_deleted if isinstance(raw_deleted, str) else ''
    if reason == 'deleted_target' and not (deleted and '/' not in deleted):
        return False
    policy = ProjectionPolicy.from_dict(job['policy_parts']['projection'])
    sessions = []

    @track_queue_transaction(firestore.transactional)
    def commit(transaction):
        session = store.session(segment_id, binding, now, policy=policy)
        sessions[:] = [session]
        # A racer never owns its canonical's source range; neither does its hold.
        session.allow_source_alias = reason == 'canonical_source_unavailable'
        try:
            session.prepare(transaction)
        except ProjectionReplay:
            return None
        current = session.entry
        if (
            session.job.get('shadow')
            or current.get('projection_state') != 'pending'
            or current.get('projection_parts')
            or current.get('projection_redriven_at')
            or not _old_enough(current, now)
        ):
            return None
        if reason == 'deleted_target':
            # Inputs just passed the privacy fence in prepare(); the refusal was an output.
            refused = _target_deleted(session, transaction, deleted)
        else:
            refused = _canonical_unavailable(store, transaction, session)
        if not refused:
            return None
        session.persist(transaction, quarantined=True)
        transaction.update(session.result_ref, {PARK_REASON_FIELD: reason})
        return now - current['committed_at']

    try:
        age = store.run(commit, policy=policy)
    finally:
        if sessions:
            mirror_assignment(store, sessions[0])
    if age is None:
        return False
    PARKED.labels(reason).inc()
    logger.warning(
        'event=batch_projection action=head_park outcome=quarantine_held reason=%s age_hours=%d',
        reason,
        int(age // 3600),
    )
    record_fallback(
        component='sync_dispatch', from_mode='batch', to_mode='held', reason='unavailable', outcome='degraded'
    )
    return True
