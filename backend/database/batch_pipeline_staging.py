"""Reap abandoned pre-admission staging without expiring accepted audio."""

from datetime import datetime, timedelta
import hashlib
from typing import Any

from database.batch_engine_pin import InvalidEnginePin, read_pin
from database.batch_pipeline_store import Store

# Cloud Run requests have a one-hour maximum; allow an additional hour for
# detached bounded storage/transaction leaves after an interrupted upload.
ORPHAN_GRACE = timedelta(hours=2)


def artifact_id(segment_id: str, uri: str) -> str:
    reserved = uri.split('#', 1)[0]
    return hashlib.sha256(f'{segment_id}\0{reserved}'.encode()).hexdigest()


def retire_upload_reservation(receipt: dict[str, Any]) -> None:
    """End active upload custody while preserving its exact late-erasure window."""
    deadline = receipt.pop('write_pending_until', None)
    if isinstance(deadline, datetime):
        receipt['late_erasure_pending_until'] = deadline


def unsettled(client: Any, namespace: str, before: datetime, limit: int = 100) -> list[str]:
    docs = (
        client.collection(f'{namespace}_artifacts')
        .where('write_pending_until', '<=', before)
        .order_by('write_pending_until')
        .limit(max(1, min(limit, 100)))
        .stream()
    )
    return [doc.id for doc in docs]


def reap(store: Any, now: datetime, *, limit: int = 100) -> int:
    keys = unsettled(store.client, store.namespace, now - ORPHAN_GRACE, limit)
    return sum(reap_one(store, key, now) for key in keys)


def reap_one(store: Store, key: str, now: datetime) -> bool:
    def commit(tx):
        row = tx.get('artifacts', key)
        deadline = row.get('write_pending_until')
        if not isinstance(deadline, datetime) or deadline + ORPHAN_GRACE > now or row.get('erasure_requested'):
            return False
        job = tx.get('jobs', row['segment_id'])
        uri = row['uri'].split('#', 1)[0]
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
