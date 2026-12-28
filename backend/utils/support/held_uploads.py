"""Support-approved cancellation of an account's legacy held uploads (cap-hold audio).

Before batch, an over-allowance sync upload stored its audio as ``stt_cap_holds``
rows under a ``sync_content_ledger`` row (``dispatch_protocol='stt_cap_hold_v1'``,
``status='held'``). The owner can delete such an upload in the app
(``DELETE /v2/sync-local-files/{job_id}``); this module lets support do the same
on the owner's request, through the same code path
(``owner_cancel.cancel_owner_upload`` with the legacy store and the production
eraser) under the same account destructive-operation gate.

Narrow, approver-gated exception (David Zhang, 2026-12-09): dry run by default;
an applied cancel needs an ``approval_id`` and is refused outright while the
account has an active legal hold. ``all_legacy`` must name the exact number of
uploads it expects, so a listing that changed between review and apply refuses.

Served only by the internal support API (``routers/support_ops.py``): the erasure
chain imports ``utils.encryption``, which needs ``ENCRYPTION_SECRET``, so it is not
registered on the operator CLI, whose other commands must not need the secret.
"""

from __future__ import annotations

import argparse
import time
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

from config import sync_owner_cancel
from database import legal_holds
from database.support_actions import ActionContext, ActionRecord, digest
from database.sync_cap_holds import PROTOCOL as HOLD_PROTOCOL
from database.sync_ledger import sync_content_reference
from utils.batch_pipeline import owner_cancel
from utils.batch_pipeline.owner_cancel_erase import FirestoreEraser
from utils.sync import cap_hold
from utils.sync.owner_cancel_legacy import (
    FirestoreLegacyStore,
    LEDGER_STATUS as OWNER_CANCELLED_STATUS,
    is_legacy_handle,
)
from utils.sync.stage import collection_name, current_stage

# One account's legacy held uploads; a capped listing never authorizes ``all_legacy``.
LEDGER_SCAN_LIMIT = 200
MAX_JOBS_PER_CANCEL = 50
# Same bounded wait as the owner's own cancel behind a running gate of this kind.
GATE_WAIT_SECONDS = 5.0
_LEDGER_FIELDS = ('job_id', 'dispatch_protocol', 'status', 'cap_hold_ids', 'created_at', 'updated_at')


class HeldUploadError(RuntimeError):
    """The cancel request is refused; nothing was changed."""


# --- seams (tests patch these with patch.object) -----------------------------


def _legacy_store() -> Any:
    return FirestoreLegacyStore()


def _eraser() -> Any:
    return FirestoreEraser(f'batch_pipeline_{current_stage()}')


def _now() -> float:
    return time.time()


# --- reads ---------------------------------------------------------------------


def _held_ledger_rows(client: Any, uid: str, limit: int) -> list[Any]:
    """The account's held ledger rows: one equality filter on a single field, bounded."""

    return list(
        client.collection('users')
        .document(uid)
        .collection(collection_name('sync_content_ledger'))
        .where(filter=FieldFilter('status', '==', 'held'))
        .select(list(_LEDGER_FIELDS))
        .limit(limit)
        .stream()
    )


def _hold_rows(client: Any, uid: str, hold_ids: list[str]) -> list[dict[str, Any]]:
    holds = client.collection('users').document(uid).collection(cap_hold.COLLECTION)
    rows = []
    for hold_id in hold_ids:
        snapshot = holds.document(hold_id).get()
        rows.append((snapshot.to_dict() or {}) if snapshot.exists else {})
    return rows


def held_uploads(uid: str) -> dict[str, Any]:
    """Legacy held uploads with their hold counts and remaining held seconds."""

    client = _legacy_store().client
    snapshots = _held_ledger_rows(client, uid, LEDGER_SCAN_LIMIT + 1)
    truncated = len(snapshots) > LEDGER_SCAN_LIMIT
    uploads = []
    for snapshot in snapshots[:LEDGER_SCAN_LIMIT]:
        row = snapshot.to_dict() or {}
        job_id = row.get('job_id')
        if row.get('dispatch_protocol') != HOLD_PROTOCOL or not isinstance(job_id, str) or not is_legacy_handle(job_id):
            continue
        hold_ids = sorted({hold for hold in row.get('cap_hold_ids') or () if isinstance(hold, str) and hold})
        holds = _hold_rows(client, uid, hold_ids)
        uploads.append(
            {
                'job_id': job_id,
                'holds': len(hold_ids),
                'holds_present': sum(1 for hold in holds if hold),
                'held_seconds': int(sum(cap_hold.remaining_seconds(hold) for hold in holds if hold)),
                'created_at': row.get('created_at'),
            }
        )
    uploads.sort(key=lambda upload: upload['job_id'])
    return {
        'uploads': uploads,
        'count': len(uploads),
        'held_seconds': sum(upload['held_seconds'] for upload in uploads),
        'truncated': truncated,
    }


def _assert_no_legal_hold(uid: str) -> None:
    hold = legal_holds.read_legal_hold(uid)
    if hold and hold.get('active') is True:
        raise HeldUploadError('the account has an active legal hold; held uploads cannot be cancelled')


# --- handlers ------------------------------------------------------------------


def status(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    listing = held_uploads(args.uid)
    record.summary = {
        'uploads': listing['count'],
        'held_seconds': listing['held_seconds'],
        'truncated': listing['truncated'],
    }
    return {'uid': args.uid, **listing}


def _resumable_ledger_row(store: Any, uid: str, job_id: str) -> dict[str, Any] | None:
    """Point-read one legacy ledger row by job_id to detect a fenced cancel whose erasure is pending."""

    if not is_legacy_handle(job_id):
        return None
    find_content = getattr(store, 'find_content', None)
    if not callable(find_content):
        return None
    content_id = find_content(uid, job_id)
    if not isinstance(content_id, str) or not content_id:
        return None
    snapshot = sync_content_reference(store.client, uid, content_id).get()
    return (snapshot.to_dict() or {}) if snapshot.exists else None


def _resumable_upload(store: Any, uid: str, job_id: str) -> dict[str, Any] | None:
    """An ``owner_cancelled`` legacy upload whose erasure failed partway through and can be resumed."""

    row = _resumable_ledger_row(store, uid, job_id)
    if not row:
        return None
    if (
        row.get('dispatch_protocol') != HOLD_PROTOCOL
        or row.get('job_id') != job_id
        or row.get('status') != OWNER_CANCELLED_STATUS
        or row.get('owner_cancel_erased_at') is not None
    ):
        return None
    hold_ids = sorted({hold for hold in row.get('cap_hold_ids') or () if isinstance(hold, str) and hold})
    holds = _hold_rows(store.client, uid, hold_ids)
    return {
        'job_id': job_id,
        'holds': len(hold_ids),
        'holds_present': sum(1 for hold in holds if hold),
        'held_seconds': int(sum(cap_hold.remaining_seconds(hold) for hold in holds if hold)),
        'created_at': row.get('created_at'),
        'erasure_pending': True,
    }


def _selected(args: argparse.Namespace, listing: dict[str, Any], *, store: Any) -> list[dict[str, Any]]:
    by_job = {upload['job_id']: upload for upload in listing['uploads']}
    if args.all_legacy:
        if args.job_ids:
            raise HeldUploadError('pass job_ids or all_legacy, not both')
        if listing['truncated']:
            raise HeldUploadError('the held-upload listing is truncated; cancel by job_ids instead')
        selected = list(by_job.values())
    else:
        job_ids = sorted(set(args.job_ids or ()))
        if not job_ids:
            raise HeldUploadError('job_ids or all_legacy is required')
        for job_id in job_ids:
            if job_id not in by_job:
                resumable = _resumable_upload(store, args.uid, job_id)
                if resumable is not None:
                    by_job[job_id] = resumable
        unknown = [job_id for job_id in job_ids if job_id not in by_job]
        if unknown:
            raise HeldUploadError(f'{len(unknown)} job id(s) are not legacy held uploads of this account')
        selected = [by_job[job_id] for job_id in job_ids]
    if args.expected_count is not None and args.expected_count != len(selected):
        raise HeldUploadError(f'expected {args.expected_count} upload(s) but {len(selected)} match; review again')
    if args.all_legacy and args.expected_count is None:
        raise HeldUploadError('all_legacy needs expected_count from the reviewed listing')
    if len(selected) > MAX_JOBS_PER_CANCEL:
        raise HeldUploadError(f'at most {MAX_JOBS_PER_CANCEL} uploads per cancel')
    return selected


def cancel(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    if ctx.apply and not (getattr(args, 'approval_id', None) or '').strip():
        raise HeldUploadError('approval_id is required to cancel held uploads')
    _assert_no_legal_hold(args.uid)
    store = _legacy_store()
    listing = held_uploads(args.uid)
    selected = _selected(args, listing, store=store)
    plan = [
        {'job_id': upload['job_id'], 'holds': upload['holds'], 'held_seconds': upload['held_seconds']}
        for upload in selected
    ]
    record.before_digest = digest(plan)
    record.summary = {
        'uploads': len(plan),
        'holds': sum(item['holds'] for item in plan),
        'held_seconds': sum(item['held_seconds'] for item in plan),
        'switch_enabled': sync_owner_cancel.enabled(),
    }
    if not ctx.apply:
        return {'uid': args.uid, 'dry_run': True, 'would_cancel': plan, **record.summary}
    if not sync_owner_cancel.enabled():
        raise HeldUploadError('owner cancellation is switched off (SYNC_JOB_OWNER_CANCEL_ENABLED); nothing was changed')
    eraser, now = _eraser(), _now()
    results = []
    # The owner's own cancel path: the account gate refuses while a legal hold or another wipe is running.
    with legal_holds.destructive_operation_gate(
        args.uid, kind='audio_conversation_deletion', wait_seconds=GATE_WAIT_SECONDS
    ):
        for item in plan:
            result = owner_cancel.cancel_owner_upload(
                args.uid, item['job_id'], store=None, eraser=eraser, legacy=store, now=now
            )
            results.append(
                {
                    'job_id': item['job_id'],
                    'outcome': result.outcome.value,
                    'erasure': result.erasure,
                    'conversation_ids': list(result.conversation_ids),
                }
            )
    outcomes = [row['outcome'] for row in results]
    record.after_digest = digest(results)
    record.summary.update(
        cancelled=outcomes.count(owner_cancel.Outcome.CANCELLED.value),
        erasure_pending=sum(1 for row in results if row['erasure'] == 'pending'),
        # A stopped upload whose erasure is unfinished answers ``in_progress`` with ``pending``.
        not_cancelled=sum(
            1
            for row in results
            if row['outcome'] != owner_cancel.Outcome.CANCELLED.value and row['erasure'] != 'pending'
        ),
    )
    return {'uid': args.uid, **record.summary, 'results': results}
