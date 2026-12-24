"""Bind validated phone WAL identities without minting a sync acknowledgement."""

import os
from datetime import datetime, timedelta, timezone

from config import mobile_late_upload
from database import record_retry_partial as fence
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_store import Transaction
from database.sync_content_documents import LEDGER_RETENTION_DAYS
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.sync.content_id import compute_sync_content_ids

_KIND = 'mobile_late_wal_v1'


def _keys(content_id: str, files: object) -> list[str]:
    from utils.batch_pipeline.record_wal_handoff import MAX_FILES

    if not (
        fence.valid_digest(content_id)
        and isinstance(files, (list, tuple))
        and 0 < len(files) <= MAX_FILES
        and all(fence.valid_digest(key) for key in files)
        and len(set(files)) == len(files)
        and ((files[0] == content_id) if len(files) == 1 else content_id not in files)
    ):
        return []
    return sorted({content_id, *files})


def _check(
    tx: Transaction, uid: str, cid: str | None, sid: str | None, content_id: str, files: object, *, claim: bool
) -> bool:
    keys = _keys(content_id, files)
    if not keys or not fence.valid_id(uid) or len(uid.encode()) > 256:
        return False
    identified = fence.valid_id(cid) and fence.valid_id(sid)
    if claim and not identified:
        return False
    row = dict(kind=_KIND, owner_key=privacy_owner_key(uid), conversation_id=cid, recording_session_id=sid)
    pending = []
    for key in keys:
        address = _KIND + '_' + key
        prior = tx.get_existing('intakes', address)
        if prior is None:
            pending.append(address)
        elif (
            not identified or not fence.aware(prior.get('expires_at')) or any(prior.get(k) != v for k, v in row.items())
        ):
            return False
        if claim and (
            tx.get_existing('content', f'{uid}/{key}') is not None
            or tx.get_existing('intakes', 'bp_' + key) is not None
        ):
            return False
    if claim:
        expires = datetime.now(timezone.utc) + timedelta(days=LEDGER_RETENTION_DAYS)
        for address in pending:
            tx.put('intakes', address, {**row, 'expires_at': expires})
    return True


def available(
    tx: Transaction, uid: str, content_id: str, files: object, *, cid: str | None = None, sid: str | None = None
) -> bool:
    """Check ordinary admission in its writing transaction, after replay handling."""
    return not mobile_late_upload.guard_active() or _check(tx, uid, cid, sid, content_id, files, claim=False)


def reserve(tx: Transaction, uid: str, cid: str, sid: str, content_id: str, files: object) -> bool:
    """Caller supplies server-computed IDs, fences privacy and flushes atomically with its claim."""
    return mobile_late_upload.enabled() and _check(tx, uid, cid, sid, content_id, files, claim=True)


class MobileWalConflict(RuntimeError):
    """A second admission cannot claim an exact file owned by another transaction."""


def standard_files(uid: str, content_id: str, paths: list[str]) -> tuple[str, ...]:
    """Single-file sync already computed the exact ID. Recheck the bundle before using its parts."""
    selected = [i for i, path in enumerate(paths) if os.path.basename(path).startswith('audio_omimobilebatch')]
    if not selected:
        return ()
    if len(paths) == 1:
        return (content_id,)
    bundle, files = compute_sync_content_ids(uid, paths)
    if bundle != content_id or not _keys(bundle, files):
        raise MobileWalConflict()
    return tuple(files[i] for i in selected)


def require_unclaimed(tx: Transaction, uid: str, content_id: str, files: tuple[str, ...]) -> None:
    """Read each exact WAL in the transaction that chooses the engine or commits the job."""
    for key in files:
        if not _check(tx, uid, None, None, key, [key], claim=False):
            # Allow the original normal bundle to reach its own idempotent
            # response after a lost ACK. A subset or a different bundle cannot.
            prior = tx.get('intakes', _KIND + '_' + key)
            if not (
                prior.get('kind') == 'mobile_sync_wal_v1'
                and prior.get('owner_key') == privacy_owner_key(uid)
                and prior.get('bundle') == content_id
                and prior.get('job_id')
                and tx.get('content', f'{uid}/{content_id}').get('job_id') == prior['job_id']
            ):
                raise MobileWalConflict()
        if key != content_id and tx.get_existing('content', f'{uid}/{key}') is not None:
            raise MobileWalConflict()


def reserve_standard(tx: Transaction, binding: ProjectionBinding, files: tuple[str, ...]) -> None:
    """The normal content ledger already fences single-file uploads. Index only bundled members."""
    if not mobile_late_upload.guard_active():
        return
    uid = binding.owner_id
    require_unclaimed(tx, uid, binding.content_id, files)
    for key in files:
        if key != binding.content_id:
            tx.put(
                'intakes',
                _KIND + '_' + key,
                dict(
                    kind='mobile_sync_wal_v1',
                    bundle=binding.content_id,
                    job_id=binding.job_id,
                    owner_key=privacy_owner_key(uid),
                    conversation_id=binding.target_conversation_id,
                    segment_ids=list(binding.segment_ids),
                    expires_at=datetime.now(timezone.utc) + timedelta(days=LEDGER_RETENTION_DAYS),
                ),
            )
