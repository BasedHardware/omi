"""The mark, the reads and the one fence-free write behind ``utils.batch_pipeline.deletion_restart``.

The mark says that the units an account deletion had stopped are still to be restarted. It lives on the account's
deletion marker, and the transaction that takes the deletion back writes it, so no crash can lose it. Each stage has
its own: dev and prod share the markers but not the units.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, cast

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database.account_deletion_marker import account_deletion_collection, account_deletion_document
from database.batch_pipeline_privacy import BatchPrivacyReason
from database.batch_pipeline_shadow_hook import mirror_refresh

FIELD = 'stopped_units_restart'
STAGES = ('prod', 'dev')
READ_TIMEOUT_SECONDS = 5.0
STOPPED = BatchPrivacyReason.ACCOUNT_DELETED.value
NEIGHBOUR_FIELDS = [
    'segment_id',
    'state',
    'capture_at',
    'duration_seconds',
    'capture_time_trust',
    'capture_clock_reset',
    'projection_binding.source',
    'projection_binding.client_device_id',
    'projection_binding.content_id',
]


def requested(now: datetime) -> dict:
    """The mark as the restore writes it: due at once in every stage."""
    return {FIELD: {stage: {'due_at': now} for stage in STAGES}}


@dataclass(frozen=True)
class Mark:
    """One stage's restart of one account.

    ``after`` is where an earlier pass stopped: state, capture time, unit. ``again`` says that a unit before that needs
    another look. ``trying_since`` is when the whole list had been walked once.
    """

    uid: str
    cancelled: bool
    intent_at: float
    restored_at: float
    after: tuple[str, float, str] | None
    again: bool
    trying_since: float | None = None


def read(client: Any, uid: str, stage: str) -> Mark | None:
    marker = account_deletion_document(uid, firestore_client=client).get(timeout=READ_TIMEOUT_SECONDS).to_dict() or {}
    mark = (marker.get(FIELD) or {}).get(stage)
    if mark is None:
        return None
    after, since, restored_at = mark.get('after'), mark.get('trying_since'), marker['wipe_restored_at']
    return Mark(
        uid,
        marker.get('wipe_status') == 'cancelled',
        (marker.get('wipe_intent_at') or restored_at).timestamp(),
        restored_at.timestamp(),
        (after['state'], after['capture_at'], after['segment_id']) if after else None,
        mark.get('again') is True,
        since.timestamp() if since else None,
    )


def due_owners(client: Any, stage: str, now: datetime, limit: int) -> list[str]:
    due_at = f'{FIELD}.{stage}.due_at'
    query = (
        account_deletion_collection(firestore_client=client)
        .where(filter=FieldFilter(due_at, '<=', now))
        .order_by(due_at)
        .limit(limit)
    )
    return [doc.id for doc in query.stream(timeout=READ_TIMEOUT_SECONDS)]


def move(
    client: Any,
    mark: Mark,
    stage: str,
    due_at: float | None,
    *,
    after: tuple[str, float, str] | None = None,
    again: bool = False,
    since: float | None = None,
) -> bool:
    """Make the restart due at ``due_at``, or take the mark away. A mark of a later restore stays as it is."""
    reference = account_deletion_document(mark.uid, firestore_client=client)
    value: Any = firestore.DELETE_FIELD
    if due_at is not None:
        value = {'due_at': datetime.fromtimestamp(due_at, timezone.utc)}
        if after is not None:
            value['after'] = {'state': after[0], 'capture_at': after[1], 'segment_id': after[2]}
            value['again'] = again
        if since is not None:
            value['trying_since'] = datetime.fromtimestamp(since, timezone.utc)

    @firestore.transactional
    def write(transaction):
        marker = reference.get(transaction=transaction).to_dict() or {}
        restored_at = marker.get('wipe_restored_at')
        if stage not in (marker.get(FIELD) or {}) or restored_at is None or restored_at.timestamp() != mark.restored_at:
            return False
        transaction.update(reference, {f'{FIELD}.{stage}': value})
        return True

    return cast(bool, write(client.transaction()))


def units_in_state(
    client: Any, namespace: str, owner_key: str, state: str, limit: int, *, after: tuple[float, str] | None = None
) -> list[dict]:
    """One owner's units in one state, earliest first, strictly after the cursor."""
    query = (
        client.collection(f'{namespace}_jobs')
        .where(filter=FieldFilter('owner_key', '==', owner_key))
        .where(filter=FieldFilter('state', '==', state))
        .order_by('capture_at')
        .order_by('segment_id')
    )
    if after is not None:
        query = query.start_after({'capture_at': after[0], 'segment_id': after[1]})
    return [doc.to_dict() for doc in query.limit(limit).stream(timeout=READ_TIMEOUT_SECONDS)]


def units_captured_between(
    client: Any, namespace: str, owner_key: str, merge_pending: bool, start: float, end: float, limit: int
) -> list[dict]:
    """One owner's units whose sound began in ``[start, end]``: times, source and state only. A full page may miss some."""
    query = (
        client.collection(f'{namespace}_jobs')
        .where(filter=FieldFilter('owner_key', '==', owner_key))
        .where(filter=FieldFilter('merge_pending', '==', merge_pending))
        .where(filter=FieldFilter('capture_at', '>=', start))
        .where(filter=FieldFilter('capture_at', '<=', end))
        .order_by('capture_at')
        .order_by('segment_id')
        .select(NEIGHBOUR_FIELDS)
        .limit(limit)
    )
    return [doc.to_dict() for doc in query.stream(timeout=READ_TIMEOUT_SECONDS)]


def legal_hold(client: Any, uid: str, tx: Any = None) -> bool:
    """Anything but a plain "not active" is a hold. A unit's own write asks again in its transaction."""
    hold = client.collection('legal_holds').document(uid)
    hold = hold.get(transaction=tx.transaction if tx is not None else None, timeout=READ_TIMEOUT_SECONDS)
    return hold.exists and (hold.to_dict() or {}).get('active') is not False


def vendor_row(client: Any, namespace: str, segment_id: str, tx: Any = None) -> dict | None:
    """The row that wakes a vendor unit, read in the transaction of ``tx`` if there is one."""
    row = client.collection(f'{namespace}_provider_stt_outbox').document(segment_id)
    row = row.get(transaction=tx.transaction if tx is not None else None)
    return (row.to_dict() or {}) if row.exists else None


def state_refusal(client: Any, namespace: str, segment_id: str, reason: BatchPrivacyReason) -> bool:
    """Say why a stopped unit stays closed. The fence refuses every ordinary write of such a unit."""
    reference = client.collection(f'{namespace}_jobs').document(segment_id)

    @firestore.transactional
    def write(transaction):
        job = reference.get(transaction=transaction).to_dict() or {}
        if job.get('state') != 'privacy_blocked' or job.get('privacy_blocked_reason') not in (None, STOPPED):
            return False
        transaction.update(reference, {'privacy_blocked_reason': reason.value})
        return True

    stated = cast(bool, write(client.transaction()))
    if stated:
        mirror_refresh(namespace, [('jobs', segment_id)])
    return stated
