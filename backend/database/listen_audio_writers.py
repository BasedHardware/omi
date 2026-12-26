"""Merge exclusion for Listen originals. One independent token per socket and source.

The source document serializes attachment with manual merge admission. Tokens have
no expiry. The socket can finish after its recording session, including in another
socket's lifetime. No cleanup here creates a document or touches audio retention.
"""

import logging
import os
from functools import lru_cache
from uuid import uuid4

from google.cloud import firestore

from database import record_projection_rebuild
from database._client import get_firestore_client
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.legal_holds import DestructiveOperationInProgress, LegalHoldAuthorityUnavailable, external_write_fence

WRITERS = 'listen_audio_writers'
REVISION = 'listen_audio_revision'
REVISIONS = 'listen_audio_revisions'
logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _process(pid: int) -> str:
    # Created after fork. The process log links this incarnation to its container
    # without putting pod names, owner identities or recording ids on the row.
    incarnation = uuid4().hex
    logger.info('event=listen_audio_writer_started process=%s pid=%d', incarnation, pid)
    return incarnation


def initial(token: str) -> dict:
    """Part of the initial conversation create, before exposing the new binding."""
    return {WRITERS: {token: _process(os.getpid())}, REVISION: 1}


def _source(client, uid, cid):
    return client.collection('users').document(uid).collection('conversations').document(cid)


def register(uid, cid, token, *, firestore_client=None) -> bool:
    """Register a reconnect. A lost race selects a fresh recording generation."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = _source(client, uid, cid)
    process = _process(os.getpid())

    @firestore.transactional
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if (
            row.get('status') != 'in_progress'
            or row.get('merge_job_id')
            or row.get('deleted')
            or row.get('record_audio_removal_pending')
            or row.get('transcript_corrections_moved_to')
        ):
            return False
        writers = row.get(WRITERS, {})
        if token in writers:
            return writers[token] == process
        tx.update(ref, {WRITERS: {**writers, token: process}, REVISION: row.get(REVISION, 0) + 1})
        return True

    return commit(client.transaction())


def _projection_blocked(row):
    return row.get('private_cloud_sync_enabled') is not True or any(
        row.get(field)
        for field in (
            'deleted',
            'discarded',
            'deleted_spans',
            'send_blocked_spans',
            'v3_audio_purge_pending',
            'v3_audio_erased',
            'record_audio_removal_pending',
            'merge_job_id',
            'sync_merged_into',
            'transcript_corrections_moved_to',
            'uses_custom_stt',
        )
    )


def retry_link_allowed(uid: str, cid: str, token: str | None) -> bool:
    """Recheck the original source without following a merge or minting a privacy token."""
    client = get_firestore_client()
    snapshots = {}
    try:
        with external_write_fence(uid, firestore_client=client):
            assert_batch_write_allowed(
                client, None, uid, conversation_ids=(cid,), snapshots=snapshots, live=True, allow_token_mint=False
            )
    except BatchPrivacyBlocked:
        return False
    row = snapshots.get('conversations', {}).get(cid) or {}
    return (
        snapshots.get('user', {}).get('private_cloud_sync_enabled') is True
        and not _projection_blocked(row)
        and not row.get('is_locked')
        and not row.get('pre_pairing_quarantined')
        and not row.get('pre_pairing_quarantine_hold')
        and (token is None or row.get(WRITERS, {}).get(token) == _process(os.getpid()))
    )


def _restore_projection(client, tx, uid, cid, row):
    if _projection_blocked(row):
        return False
    snapshots = {}
    try:
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            assert_batch_write_allowed(
                client, tx, uid, conversation_ids=(cid,), snapshots=snapshots, live=True, allow_token_mint=False
            )
            if snapshots.get('user', {}).get('private_cloud_sync_enabled') is not True:
                return False
            record_projection_rebuild.mark_due(uid, cid, firestore_client=client, transaction=tx)
    except (BatchPrivacyBlocked, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable):
        return False
    return True


def settle(uid, cid, token, *, retry_projection=False, firestore_client=None) -> bool:
    """Only the owning process can attest its own drained writer."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = _source(client, uid, cid)
    process = _process(os.getpid())

    @firestore.transactional
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        writers = row.get(WRITERS, {})
        if writers.get(token) != process:
            return False
        restored = retry_projection and _restore_projection(client, tx, uid, cid, row)
        tx.update(ref, {WRITERS: {key: value for key, value in writers.items() if key != token}})
        return restored

    return commit(client.transaction())


def unchanged(job, cid, row):
    # The admission transaction pins enforcement for all retries, even across a rollback.
    if REVISIONS not in job:
        return True
    revision = row.get(REVISION, 0)
    return (
        isinstance(job[REVISIONS], dict)
        and type(revision) is int
        and revision >= 0
        and (REVISION in row) == (WRITERS in row)
        and row.get(WRITERS, {}) == {}
        and job.get(REVISIONS, {}).get(cid) == revision
    )
