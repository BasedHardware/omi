"""Read upload receipts without polling jobs (polling can redrive them)."""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

from config.sync_owner_cancel import OWNER_CANCEL_REQUESTED_FIELD, owner_cancelled
from database.account_deletion_marker import account_deletion_firestore_client
from database.support_actions import ActionContext, ActionRecord
from utils.batch_pipeline.input_retention import artifact_missing
from utils.sync.stage import collection_name, current_stage

MAX_UPLOADS = 10000
MAX_PIECES = 20000
_STATES = ('finished', 'waiting_at_gate', 'held', 'failed', 'processing', 'unknown')
_RECEIPT_FIELDS = (
    'status',
    OWNER_CANCEL_REQUESTED_FIELD,
    'created_at',
    'batch_pipeline.namespace',
    'batch_pipeline.segment_ids',
)
_JOB_FIELDS = (
    'owner_id',
    'state',
    'fresh_capture',
    'stt_route.stt_route',
    'audio_erased_at',
    'dead_letter_reason',
    'artifact_disposition.state',
)


def _created(value: Any, fallback: datetime) -> datetime:
    if type(value) in (int, float) and 0 < value < 253402300799:
        return datetime.fromtimestamp(value, timezone.utc)
    if not isinstance(value, datetime):
        value = fallback
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _receipts(client: Any, uid: str) -> Iterator[dict[str, Any]]:
    query = (
        client.collection('users')
        .document(uid)
        .collection(collection_name('sync_content_ledger'))
        .select(list(_RECEIPT_FIELDS))
        .limit(MAX_UPLOADS + 1)
    )
    for doc in query.stream():
        # Legacy receipts have no created_at. Ordering by it would silently exclude them.
        row = doc.to_dict() or {}
        row['created_at'] = _created(row.get('created_at'), doc.create_time)
        yield row


def _segments(row: dict, namespace: str) -> list[str]:
    batch = row.get('batch_pipeline') or {}
    if row.get('status') != 'processing' or batch.get('namespace') != namespace:
        return []
    ids = batch.get('segment_ids')
    if not isinstance(ids, list) or len(ids) > 128:
        return []
    if not all(isinstance(key, str) and key and '/' not in key and key not in {'.', '..'} for key in ids):
        return []
    return ids


def _classify(row: dict, keys: list[str], jobs: dict[str, dict]) -> str:
    state = row.get('status')
    if state == 'completed':
        return 'finished'
    # A partial receipt means all unresolved pieces are held (database.sync_ledger).
    if state in ('held', 'partial'):
        return 'held'
    if state == 'failed':
        return 'failed'
    if state != 'processing' or (row.get('batch_pipeline') and not keys):
        return 'unknown'
    if any(key not in jobs for key in keys):
        return 'unknown'
    pieces = [jobs[key] for key in keys]
    if any(
        artifact_missing(job) or (job.get('state') == 'dead' and job.get('dead_letter_reason') != 'held_expired')
        for job in pieces
    ):
        return 'failed'
    if any(
        job.get('state')
        in ('allowance_held', 'vendor_held', 'quarantined', 'quarantine_parked', 'privacy_blocked', 'dead')
        for job in pieces
    ):
        return 'held'
    # As on the batch status path, all siblings must be transcribed. Gate membership
    # does not tell us whether workers currently have permission or capacity to release.
    waiting = [job for job in pieces if job.get('state') != 'committed']
    if all(job.get('state') == 'result_ready' for job in waiting) and any(
        (job.get('stt_route') or {}).get('stt_route') == 'provider' and job.get('fresh_capture') is not True
        for job in waiting
    ):
        return 'waiting_at_gate'
    return 'processing'


def status(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    uid = args.uid.strip()
    if not uid or '/' in uid or uid in {'.', '..'} or len(uid) > 128 or ctx.apply:
        raise ValueError('uploads status requires one account and does not accept --apply')
    namespace = f'batch_pipeline_{current_stage()}'
    client = account_deletion_firestore_client()
    rows = list(_receipts(client, uid))
    truncated = len(rows) > MAX_UPLOADS
    rows = [row for row in rows[:MAX_UPLOADS] if not owner_cancelled(row)]
    rows.sort(key=lambda row: row['created_at'], reverse=True)
    segments = [_segments(row, namespace) for row in rows]
    ids = list(dict.fromkeys(key for keys in segments for key in keys))
    jobs: dict[str, dict] = {}
    collection = client.collection(f'{namespace}_jobs')
    for start in range(0, min(MAX_PIECES, len(ids)), 100):
        refs = [collection.document(key) for key in ids[start : min(start + 100, MAX_PIECES)]]
        for doc in client.get_all(refs, field_paths=list(_JOB_FIELDS)):
            data = doc.to_dict() or {}
            if data.get('owner_id') == uid and data.get('audio_erased_at') is None:
                jobs[doc.id] = data
    dates: dict[str, list[str]] = {name: [] for name in _STATES}
    for row, keys in zip(rows, segments):
        dates[_classify(row, keys, jobs)].append(row['created_at'].isoformat())
    counts = {name: len(values) for name, values in dates.items()}
    record.summary.update(counts, truncated=truncated, pieces_capped=len(ids) > MAX_PIECES)
    return {
        'total': len(rows),
        'truncated': truncated,
        'pieces_capped': len(ids) > MAX_PIECES,
        'newest': rows[0]['created_at'].isoformat() if rows and not truncated else None,
        'uploads': {
            name: {
                'count': len(values),
                'oldest': values[-1] if values else None,
                'newest': values[0] if values else None,
            }
            for name, values in dates.items()
        },
    }


def register(groups: Any) -> None:
    group = groups.add_parser('uploads', help='inspect upload receipts for one account')
    parser = group.add_subparsers(dest='action', required=True).add_parser('status')
    parser.add_argument('uid')
    parser.set_defaults(handler=status)
