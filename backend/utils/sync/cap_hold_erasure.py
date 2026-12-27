"""Erase held content, retaining only allowlisted v4 publication/audit evidence."""

import hashlib
from typing import Any

from google.api_core.exceptions import NotFound

from database import audio_purge, legal_holds
from database.account_deletion_operational_holds import OperationalStorageHoldBlocked, assert_no_protected_object_hold
from utils.observability.held_content import record_erasure
from utils.other import storage
from utils.sync import cap_hold


def _destinations(record: dict) -> set[str]:
    result = {record['conversation_id']} if record.get('conversation_id') else set()
    response = record.get('response') or {}
    for key in ('new_memories', 'updated_memories', '_fenced_conversation_ids', '_merged'):
        result.update(response.get(key) or [])
    return result


def terminal_receipts(row: dict) -> dict:
    """No paths, provider results, transcripts, or encrypted metadata survive.

    Piece names can be file paths, so retain only their opaque digest. Source
    seconds (rather than charged seconds) also describe settled empty pieces.
    This map shares the existing v4 tombstone's lifetime and owner erasure.
    """
    if row.get('state') == 'purged':
        return row.get('terminal_receipts') or {'version': 1, 'pieces': [], 'conversation_ids': []}
    plan = row.get('piece_plan') or {}
    receipts = row.get('piece_receipts') or {}
    ingests = row.get('piece_ingests') or {}
    pieces, destinations = [], set()
    for name in sorted(set(plan) | set(receipts) | set(ingests)):
        receipt = receipts.get(name) or {}
        ingest = ingests.get(name) or {}
        ids = _destinations(receipt) | _destinations(ingest)
        destinations.update(ids)
        outcome = (
            'failed'
            if receipt.get('state') == 'failed_reconciliation'
            else (
                'transcribed'
                if ingest or receipt.get('has_content')
                else 'settled_empty' if receipt.get('state') == 'transcribed' else 'failed'
            )
        )
        pieces.append(
            {
                'piece_id': hashlib.sha256(name.encode()).hexdigest(),
                'outcome': outcome,
                'seconds': (plan.get(name) or {}).get('seconds', receipt.get('seconds', ingest.get('seconds', 0))),
                'attempt': receipt.get('attempt', ingest.get('attempt', 0)),
                'provider': receipt.get('provider')
                or ingest.get('provider')
                or (receipt.get('usage_metadata') or {}).get('provider')
                or (ingest.get('usage_metadata') or {}).get('provider'),
                'conversation_ids': sorted(ids),
            }
        )
    if not pieces:
        pieces.append(
            {
                'piece_id': 'source',
                'outcome': 'empty_plan' if row.get('piece_plan') == {} else 'failed',
                'seconds': row.get('seconds', 0),
                'attempt': 0,
                'provider': None,
                'conversation_ids': [],
            }
        )
    return {'version': 1, 'pieces': pieces, 'conversation_ids': sorted(destinations)}


def cleanup_due(row: dict) -> bool:
    return (
        row.get('state') == 'completed'
        and row.get('cleanup_pending') is True
        and row.get('settled') is True
        and not row.get('retain_audio')
        and not row.get('failed_reconciliation')
    )


def erase(uid: str, snapshot: Any, row: dict[str, Any]) -> None:
    try:
        if legal_holds.destructive_gate_active(uid, kind=legal_holds.AUDIO_GATE_KIND):
            _erase_objects(uid, snapshot, row)  # Owner cancellation already holds the account gate.
        else:
            # The account gate would refuse the owner's live audio while recovery cleans up.
            with legal_holds.background_erase_gate(uid):
                _erase_objects(uid, snapshot, row)
    except Exception:
        record_erasure('failure')
        raise


def _erase_objects(uid: str, snapshot: Any, row: dict[str, Any]) -> None:
    if row.get('state') == 'awaiting_audio':
        # Settlement or the receipt lookup may have raced a user purge. Only erase this handoff.
        handle = row['batch_job_id']
        prior = row
        if row.get('_requires_opt_out'):
            from utils.sync.cap_hold_reservations import private_cloud_sync_explicitly_disabled

            if not private_cloud_sync_explicitly_disabled(uid):
                raise RuntimeError('owner policy changed')
        row = snapshot.reference.get(timeout=2, retry=None).to_dict() or {}
        if (
            row.get('state') != 'awaiting_audio'
            or row.get('batch_job_id') != handle
            or row.get('go_usage_job') != handle
            or row.get('go_retain_audio')
            or row.get('audio_path') != prior.get('audio_path')
            or row.get('audio_generation') != prior.get('audio_generation')
            or (row.get('partial_audio_blocked') and not prior.get('_requires_opt_out'))
        ):
            raise RuntimeError('audio handoff changed')
    elif row.get('state') in {'retained', 'awaiting_python'} and (
        row.get('python_projected') is True or row.get('text_coverage') is True
    ):
        from utils.sync.cap_hold_reservations import python_release_allowed

        prior = row
        row = snapshot.reference.get(timeout=2, retry=None).to_dict() or {}
        if (
            row.get('state') != prior.get('state')
            or row.get('python_projected') != prior.get('python_projected')
            or row.get('text_coverage') != prior.get('text_coverage')
            or row.get('failed_reconciliation')
            or row.get('settled') is not True
            or row.get('batch_job_id') != prior.get('batch_job_id')
            or row.get('audio_path') != prior.get('audio_path')
            or row.get('audio_generation') != prior.get('audio_generation')
            or (row.get('python_conversation_ids') or []) != (prior.get('python_conversation_ids') or [])
            or (row.get('python_projected') and not python_release_allowed(uid, row))
        ):
            raise RuntimeError('retained handoff or owner policy changed')
    elif row.get('cleanup_pending'):
        # A rotating sweep can hold a stale snapshot. Never act on a replaced or retained manifest.
        row = snapshot.reference.get().to_dict() or {}
        if not cleanup_due(row):
            raise RuntimeError('cleanup manifest changed')
    elif row.get('live_custody_version') == 4:
        # Ingest proofs are written in a separate conversation transaction and
        # may be newer than the coordinator's in-memory completion checkpoint.
        row = {**row, **(snapshot.reference.get().to_dict() or {})}
    if row.get('text_coverage') and legal_holds.background_erase_active(uid) and cap_hold.keep_covered_audio(uid):
        raise RuntimeError('covered audio requires owner opt-out')
    # Account deletion already purges this existing owner-scoped chunk prefix.
    objects = [
        row,
        *({'audio_path': part} for part in row.get('audio_parts') or []),
        *(row.get('stage_parts') or []),
        *(row.get('piece_plan') or {}).values(),
    ]
    for path in {item[key] for item in objects for key in ('audio_path', 'metadata_path') if item.get(key)}:
        if not path.startswith(f'chunks/{uid}/cap-held/'):
            raise ValueError('hold audio owner mismatch')
        _delete_every_generation(uid, cap_hold.get_private_cloud_sync_bucket(), path)
    _check_authority(uid)
    limits = (
        {'timeout': legal_holds.ERASE_RPC_SECONDS, 'retry': None} if legal_holds.background_erase_active(uid) else {}
    )
    with legal_holds.background_erase_request(uid):
        if row.get('live_custody_version') == 4:
            # Keep the publication idempotency barrier after source deletion. A lost
            # writer reply must not recreate/retranscribe a capture already recovered.
            snapshot.reference.set(
                {
                    'state': 'purged',
                    'live_custody_version': 4,
                    'terminal_receipts': terminal_receipts(row),
                    'stage_fragment_ids': row.get('stage_fragment_ids')
                    or [part['id'] for part in row.get('stage_parts') or []],
                    'next_attempt_at': cap_hold.RETAINED_NEXT_ATTEMPT_AT,
                },
                **limits,
            )
        else:
            snapshot.reference.delete(**limits)


def _check_authority(uid: str) -> None:
    if legal_holds.background_erase_active(uid):
        legal_holds.assert_background_erase_permitted(uid)
        return
    legal_holds.assert_destructive_gate_still_ours(uid, legal_holds.AUDIO_GATE_KIND)
    legal_holds.assert_account_deletion_permitted(uid)


def _delete_every_generation(uid: str, bucket: Any, path: str) -> None:
    """The sync bucket keeps object versions, so a delete without a generation only hides the audio."""
    if not storage.uses_real_gcs_bucket(bucket):
        _check_authority(uid)
        try:
            with legal_holds.background_erase_request(uid):
                bucket.blob(path).delete()
        except NotFound:
            pass
        return
    # A prefix listing also returns longer names; erase only this exact object.
    versions = [blob for blob in bucket.list_blobs(prefix=path, versions=True) if blob.name == path]
    if not versions and legal_holds.background_erase_active(uid):
        _check_authority(uid)  # A retry may list many erased paths. Each listing must keep the gate alive.
    for blob in versions:
        assert_no_protected_object_hold(blob)
        if blob.temporary_hold:
            raise OperationalStorageHoldBlocked('held audio is protected')
        # Recoverable purges recheck the hold and token transactionally in delete_generation.
        if legal_holds.audio_purge_authority() is None:
            _check_authority(uid)
        try:
            if legal_holds.background_erase_active(uid):
                with legal_holds.background_erase_request(uid):
                    blob.delete(
                        if_generation_match=blob.generation,
                        if_metageneration_match=blob.metageneration,
                        timeout=legal_holds.ERASE_RPC_SECONDS,
                        retry=None,
                    )
            else:
                audio_purge.delete_generation(blob)
        except NotFound:
            # Firestore authority checks can also raise NotFound. Confirm the version is gone.
            if any(
                b.name == path and b.generation == blob.generation
                for b in bucket.list_blobs(prefix=path, versions=True)
            ):
                raise
