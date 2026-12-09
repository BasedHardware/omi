"""Reap abandoned pre-admission staging without expiring accepted audio."""

from datetime import datetime, timedelta
import hashlib
from typing import Any

from database.batch_engine_pin import InvalidEnginePin, read_pin
from database.batch_pipeline_store import Store
from database.guarded_scan import GuardedScan

# Cloud Run requests have a one-hour maximum; allow an additional hour for
# detached bounded storage/transaction leaves after an interrupted upload.
ORPHAN_GRACE = timedelta(hours=2)
# Rows a receipt-level skip leaves due (erasure requested, accepted pre-unit custody) stay in the scan
# for good; the scan reads past them and rotates across passes instead of stopping at the head. Each
# stayed row costs a transaction (up to five reads), so the leader reaps at most once a minute, not on
# every 20 s serving tick: a reservation is only due two hours after its deadline anyway.
REAP_SCAN = GuardedScan('staging_reaper', page_size=100, max_pages=3, deadline_seconds=60, min_interval_seconds=60)


def artifact_id(segment_id: str, uri: str) -> str:
    reserved = uri.split('#', 1)[0]
    return hashlib.sha256(f'{segment_id}\0{reserved}'.encode()).hexdigest()


def retire_upload_reservation(receipt: dict[str, Any]) -> None:
    """End active upload custody while preserving its exact late-erasure window."""
    deadline = receipt.pop('write_pending_until', None)
    if isinstance(deadline, datetime):
        receipt['late_erasure_pending_until'] = deadline


def unsettled(
    client: Any, namespace: str, before: datetime, limit: int = 100, after: Any = None
) -> list[tuple[str, Any]]:
    """Due reservations oldest first as ``(id, write_pending_until)``; ``after`` is the last pair's reverse."""
    query = (
        client.collection(f'{namespace}_artifacts')
        .where('write_pending_until', '<=', before)
        .order_by('write_pending_until')
    )
    if after is not None:
        # The implicit order of a single inequality, made explicit for the cursor: no new index.
        query = query.order_by('__name__').start_after({'write_pending_until': after[0], '__name__': after[1]})
    docs = query.limit(max(1, min(limit, 100))).stream()
    return [(doc.id, (doc.to_dict() or {}).get('write_pending_until')) for doc in docs]


def reap(store: Any, now: datetime, *, limit: int = 100) -> int:
    """One guarded pass; returns rows reaped. A raising or skipped row never stops the rows behind it."""
    before = now - ORPHAN_GRACE
    reaped = REAP_SCAN.run(
        lambda after, size: unsettled(store.client, store.namespace, before, min(size, limit), after),
        lambda row: reap_one(store, row[0], now),
        key=lambda row: (row[1], row[0]),
    )
    return reaped.progressed


def reap_one(store: Store, key: str, now: datetime) -> bool:
    def commit(tx):
        row = tx.get('artifacts', key)
        deadline = row.get('write_pending_until')
        if not isinstance(deadline, datetime) or deadline + ORPHAN_GRACE > now or row.get('erasure_requested'):
            return False
        reserved = row.get('uri')
        if not isinstance(reserved, str) or not reserved:
            # No URI names no object: cleanup already erased it (and, before SCA-7909, left the
            # reservation behind) or none was ever written. Retire the reservation so the row leaves the
            # scan; its late-erasure window is kept, and no object or job is touched.
            retire_upload_reservation(row)
            tx.put('artifacts', key, row)
            return True
        job = tx.get('jobs', row['segment_id'])
        uri = reserved.split('#', 1)[0]
        source = tx.get('coalesce_sources', row['segment_id'])
        if source.get('uri', '').split('#', 1)[0] == uri:
            return False  # Accepted pre-unit custody has no TTL, including OFF/outage.
        attached = job.get('audio_uri') if row['kind'] == 'audio' else (job.get('result') or {}).get('result_uri')
        if not attached or attached.split('#', 1)[0] != uri:
            if job.get('state') == 'leased' and row['kind'] != 'audio' and job.get('lease_until', 0) > now.timestamp():
                return False  # A current model batch may not have submitted results yet.
            if row['kind'] == 'audio' and _go_has_custody(tx, row, job):
                return False
            row['cleanup_after'] = now
        retire_upload_reservation(row)
        tx.put('artifacts', key, row)
        return True

    return store.run(commit)


def _go_has_custody(tx, row: dict, job: dict) -> bool:
    uid = row.get('owner_id')
    if not uid:
        return False
    owner_key = row.get('owner_key') or hashlib.sha256(uid.encode()).hexdigest()
    try:
        if read_pin(tx.get('owners', owner_key)).engine != 'python':
            return True
    except InvalidEnginePin:
        return True  # A malformed fence cannot authorize cleanup.
    # An accepted Go upload can outlive a hand-back. Only candidates with a
    # content identity need the ledger read, including pre-job reservations
    # stamped immediately before dispatch.
    content_id = (
        row.get('go_content_id') or row.get('content_id') or (job.get('projection_binding') or {}).get('content_id')
    )
    if not content_id:
        return False
    ledger = tx.get('content', f'{uid}/{content_id}')
    return ledger.get('engine') == 'go' or 'batch_go' in ledger
