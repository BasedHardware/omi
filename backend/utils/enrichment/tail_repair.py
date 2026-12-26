"""Recover late-speech refreshes whose outbox transaction could not be staged."""

import logging

from google.cloud import firestore
from prometheus_client import Counter

from database._client import get_firestore_client, run_transactional
from database.account_deletion_policy import account_deletion_restorable
from database.conversation_effect_fence import (
    AccountUnavailable,
    ConversationEffectFenced,
    require_active_account,
    require_conversation_not_tombstoned,
)
from database.guarded_scan import GuardedScan
from database.outbox_firestore import FirestoreEnrichmentOutbox
from models.finalization_owner import EPOCH_FIELD
from utils.enrichment import outbox, tail_refresh
from utils.observability.fallback import record_fallback
from utils.observability.queue_flow_transaction import track_queue_transaction

logger = logging.getLogger(__name__)
RETRY_AT = 'live_tail_retry_at'
LATEST_AT = 'live_tail_latest_at'
SCAN = GuardedScan('live_tail_refresh', page_size=20, max_pages=2, deadline_seconds=5)
REPAIRS = Counter(
    'omi_enrichment_tail_repair_total', 'Committed late-speech pending markers and their settlement', ['outcome']
)


def marker(client, uid, cid):
    # The account wipe already purges this collection by uid. An invalid task key
    # and no due_at keep these markers out of both generations of normal workers.
    return client.collection(outbox.COLLECTION).document('tail-' + outbox.key(uid, cid))


def remember(client, tx, uid, cid, current, updates, now):
    first = current.get(tail_refresh.PENDING) or now
    updates[tail_refresh.PENDING] = first
    tx.set(
        marker(client, uid, cid),
        {
            'uid': uid,
            'conversation_id': cid,
            EPOCH_FIELD: current.get(EPOCH_FIELD),
            tail_refresh.PENDING: first,
            RETRY_AT: now,
            LATEST_AT: now,
        },
    )

    def committed():
        REPAIRS.labels(outcome='pending').inc()
        record_fallback(
            component='sync_dispatch',
            from_mode='end_tail',
            to_mode='pending_refresh',
            reason='enqueue_failed',
            outcome='degraded',
            log=logger,
        )

    return committed


def enqueue(worker, tx, uid, cid, current, now):
    metadata = tail_refresh.metadata(current)
    # A delayed repair must not restart the first-summary clock.
    if not metadata['tail_summary_seen']:
        now = current.get(tail_refresh.PENDING) or now
    result = worker.enqueue(
        outbox.key(uid, cid),
        uid,
        {
            'conversation_id': cid,
            'language': current.get('language') or 'en',
            **metadata,
            'first_week_summary': outbox.first_week_for_obligation(uid, metadata=current, now=now),
        },
        now + tail_refresh.INITIAL_QUIET_SECONDS,
        now=now,
        coalesce='end_tail',
        tx=tx,
    )
    token = result.wake_token
    if not token:
        return None

    def wake():
        try:
            worker.wake(result.row_id, token)
        except Exception as error:
            # The ordinary outbox sweep repairs a lost wake after commit.
            logger.warning('event=end_tail_schedule outcome=failed exception_type=%s', type(error).__name__)

    return wake


def repair(client, ref, now):
    @track_queue_transaction(firestore.transactional)
    def restore(tx):
        pending = ref.get(transaction=tx).to_dict()
        if not pending or RETRY_AT not in pending:
            return 'gone', None
        if pending[RETRY_AT] > now:
            return 'busy', None
        uid, cid = pending['uid'], pending['conversation_id']
        if not uid or not cid or ref.id != marker(client, uid, cid).id:
            raise ValueError('invalid tail marker binding')
        source = client.collection('users').document(uid).collection('conversations').document(cid)
        try:
            require_active_account(tx, client, uid)
            require_conversation_not_tombstoned(tx, client, uid, cid)
        except ConversationEffectFenced as error:
            if isinstance(error, AccountUnavailable) and account_deletion_restorable(error.status):
                return 'busy', None
            tx.delete(ref)
            return 'discarded', None
        current = source.get(transaction=tx).to_dict() or {}
        if (
            not current.get(tail_refresh.PENDING)
            or current[tail_refresh.PENDING] != pending[tail_refresh.PENDING]
            or current.get(EPOCH_FIELD) != pending.get(EPOCH_FIELD)
            or not tail_refresh.eligible(current)
        ):
            tx.delete(ref)
            return 'discarded', None
        if current.get('status') == 'processing':
            return 'busy', None
        # A running summary may already cover this speech. Its fenced save
        # clears the source marker before a later sweep can reopen the row.
        debt = client.collection(outbox.COLLECTION).document(outbox.key(uid, cid)).get(transaction=tx).to_dict() or {}
        if (debt.get('lease_until') or 0) > now:
            return 'busy', None
        wake = enqueue(FirestoreEnrichmentOutbox(client), tx, uid, cid, current, pending[LATEST_AT])
        tx.delete(ref)
        tx.update(source, {tail_refresh.PENDING: None})
        return 'recovered', wake

    outcome, wake = run_transactional(client, restore)
    if outcome == 'recovered':
        REPAIRS.labels(outcome='recovered').inc()
    elif outcome == 'discarded':
        REPAIRS.labels(outcome='discarded').inc()
    if wake:
        wake()
    return outcome != 'busy'


def due_markers(client, now, after, limit):
    rows = client.collection(outbox.COLLECTION)
    query = rows.where(RETRY_AT, '<=', now).order_by(RETRY_AT).order_by('__name__').limit(limit)
    if after:
        query = query.start_after({RETRY_AT: after[0], '__name__': rows.document(after[1])})
    return query.stream()


def sweep(*, now):
    if not outbox.owns_runtime():
        return
    client = get_firestore_client()

    def handle(snapshot):
        try:
            return repair(client, snapshot.reference, now)
        except Exception:
            # Rotate failed rows even after a process restart. A concurrent
            # append or repair invalidates this conditional write.
            if snapshot.id.startswith('tail-'):
                snapshot.reference.update(
                    {RETRY_AT: now + 120}, option=firestore.LastUpdateOption(snapshot.update_time)
                )
            raise

    SCAN.run(
        lambda after, limit: due_markers(client, now, after, limit),
        handle,
        lambda snapshot: (snapshot.get(RETRY_AT), snapshot.id),
    )
