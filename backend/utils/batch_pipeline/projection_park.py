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
from database.batch_pipeline_source_projection import project_alias, racer_canonical
from config.batch_pipeline_source_reuse import racer_unsettled_ledger_enabled
from database.batch_pipeline_source_reuse import TABLE, CanonicalSourceUnavailable, receipt_id
from database.batch_pipeline_store import FirestoreTransaction
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.projection_disposition import mirror_assignment
from utils.batch_pipeline.recovery_disposition import RecoveryFailure, result_outcome
from utils.observability.fallback import record_fallback
from utils.observability.queue_flow_transaction import track_queue_transaction

logger = logging.getLogger(__name__)

# Same bound as the generic failing-head rule (``projection.PROJECTION_HEAD_RETRY_SECONDS``). Measured
# from the immutable commit time, so a run of refusing rows drains in one walk instead of one bound each.
PARK_AGE_SECONDS = 24 * 3600.0
PARK_REASONS = ('canonical_source_unavailable', 'deleted_target')
# Canonical projection states (and receipt states) that may still settle into an aliasable canonical.
IN_FLIGHT = frozenset({None, 'pending', 'persisted'})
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


def empty_evidence(load_payload, item, entry: dict) -> bool | None:
    """A ``no_recoverable_speech`` racer carries the terminal-empty evidence its own projection requires.

    Only then may it alias an empty canonical (#28140). None: the read failed transiently, so this turn
    decides nothing and the head is never parked on it.
    """
    if entry.get('recovery_version') != 1:
        return False
    try:
        payload = load_payload()
    except Exception as error:  # noqa: BLE001 - classified here; never escapes the alias path
        from utils.batch_pipeline.projection import projection_exception_transient

        transient = projection_exception_transient(error)
        logger.warning(
            'event=batch_projection action=empty_evidence outcome=%s exception_type=%s',
            'retry' if transient else 'unreadable',
            type(error).__name__,
        )
        # A result that cannot be read or parsed is no evidence; a storage hiccup keeps the wait.
        return None if transient else False
    seconds = payload.get('audio_seconds') if isinstance(payload, dict) else None
    if (
        not isinstance(seconds, (int, float))
        or isinstance(seconds, bool)
        or not math.isfinite(seconds)
        or abs(seconds - item.duration_seconds) > 0.1
    ):
        return False
    try:
        return result_outcome(payload) == 'no_recoverable_speech'
    except RecoveryFailure:
        return False


def project_racer_alias(store, item, binding, now, *, policy, job: dict, entry: dict, load_payload) -> bool:
    """``project_alias``, reading a ``no_recoverable_speech`` racer's own payload only when its alias needs it.

    The first pass never reads storage, so a replay or an alias onto a canonical with text behaves as before.
    Only when that pass waits does a still-unprojected empty racer read its evidence and try once more. The
    first pass of such a racer records no wait; the second pass records it once, only if it still waits.
    """
    if (
        job.get('source_alias')
        or entry.get('projection')
        or (entry.get('result') or {}).get('outcome') != 'no_recoverable_speech'
        or not projection_gone_target_head_enabled()
    ):
        return project_alias(store, item, binding, now, policy=policy, empty_evidence=False)
    try:
        return project_alias(store, item, binding, now, policy=policy, empty_evidence=False, record_wait=False)
    except CanonicalSourceUnavailable:
        pass
    evidence = empty_evidence(load_payload, item, entry)
    return project_alias(store, item, binding, now, policy=policy, empty_evidence=evidence)


def _canonical_settled(view, row: dict) -> bool:
    """The canonical will not change on its own: its upload is complete and its projection is not in flight.

    A canonical still computing, pending or persisted may become aliasable, so its racer keeps waiting.
    """
    if not row.get('complete'):
        return False
    job = view.get('jobs', row.get('segment_id'))
    entry = view.get('results', row.get('segment_id'))
    if job.get('state') != 'committed' or entry.get('projection_privacy_refusal'):
        return False  # Still computing, or a privacy hold that can resume.
    content = (job.get('projection_binding') or {}).get('content_id')
    if not racer_unsettled_ledger_enabled() and content:
        # current() then waits for the canonical upload's settled ledger.
        if view.get('content', f"{row.get('owner_id')}/{content}").get('status') != 'completed':
            return False
    receipts = [entry.get('projection') or {}, *(entry.get('projection_parts') or {}).values()]
    return entry.get('projection_state') not in IN_FLIGHT and not any(
        receipt.get('state') in IN_FLIGHT for receipt in receipts
    )


def _canonical_unavailable(store, transaction, session, evidence: bool) -> bool:
    """The racer branch of ``project_alias`` still waits on a settled canonical: no alias, no fallback, no own range."""
    job = session.job
    if not job.get('source_reuse_key') or job.get('source_alias') or job.get('source_alias_fallback'):
        return False
    view = FirestoreTransaction(store.client, store.store.namespace, transaction)
    row = view.get(TABLE, receipt_id(job['source_reuse_key']))
    if not row or row.get('segment_id') == session.segment_id or not _canonical_settled(view, row):
        return False
    try:
        return racer_canonical(view, WorkItem.from_dict(job), job, session.now, empty_evidence=evidence) is None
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
    # A multipart result's other parts plan their own outputs; one part's deleted target never holds them.
    if reason == 'deleted_target' and getattr(error, 'part_count', 1) != 1:
        return False
    evidence = getattr(error, 'empty_evidence', True)
    if evidence is None:
        return False  # The evidence read failed transiently; the next turn reads it again.
    evidence = evidence is not False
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
        # After the ordinary owner fence: a quarantined hold never claims the source range, or later
        # racers of the same audio would wait on an incomplete canonical forever.
        session.allow_source_alias = True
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
            refused = _canonical_unavailable(store, transaction, session, evidence)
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
