"""Merge exclusion for Listen and Pusher originals. One independent token per socket and source.

The source document serializes attachment with manual merge admission. Tokens have
no expiry. The socket can finish after its recording session, including in another
socket's lifetime. No cleanup here creates a document or touches audio retention.
"""

import logging
import os
from functools import lru_cache
from threading import Lock
from uuid import uuid4

from google.cloud import firestore

from config import server_batch
from database import record_projection_rebuild
from utils.stt.pod_drain import is_draining
from database._client import get_firestore_client, run_transactional
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.legal_holds import DestructiveOperationInProgress, LegalHoldAuthorityUnavailable, external_write_fence

WRITERS = 'listen_audio_writers'
REVISION = 'listen_audio_revision'
REVISIONS = 'listen_audio_revisions'
logger = logging.getLogger(__name__)
_process_lock = Lock()


def _current_process() -> str:
    # Concurrent first registrations can both miss lru_cache and mint different identities.
    with _process_lock:
        return _process(os.getpid())


@lru_cache(maxsize=1)
def _process(pid: int) -> str:
    # Created after fork. The process log links this incarnation to its container
    # without putting pod names, owner identities or recording ids on the row.
    incarnation = uuid4().hex
    logger.warning('event=listen_audio_writer_started process=%s pid=%d', incarnation, pid)
    return incarnation


def initial(token: str) -> dict:
    """Part of the initial conversation create, before exposing the new binding."""
    return {WRITERS: {token: _current_process()}, REVISION: 1}


def _source(client, uid, cid):
    return client.collection('users').document(uid).collection('conversations').document(cid)


def register(uid, cid, token, *, pusher=False, firestore_client=None) -> bool:
    """Listen resumes only a live recording. Pusher can still be draining its relay after Finish."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = _source(client, uid, cid)
    process = _current_process()

    @firestore.transactional
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if (
            not row
            or (not pusher and row.get('status') != 'in_progress')
            or row.get('status') == 'merging'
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

    return run_transactional(client, commit)


def _restore_projection(client, tx, uid, cid, row):
    if row.get('private_cloud_sync_enabled') is not True or any(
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
    ):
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
    process = _current_process()

    @firestore.transactional
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        writers = row.get(WRITERS, {})
        if writers.get(token) != process:
            return False
        restored = retry_projection and _restore_projection(client, tx, uid, cid, row)
        remaining = {key: value for key, value in writers.items() if key != token}
        patch = {WRITERS: remaining}
        if not remaining and is_draining() and server_batch.owned(row) and row.get(REVISION):
            patch['live_archive_drained_revision'] = row[REVISION]
        tx.update(ref, patch)
        return restored

    return run_transactional(client, commit)


def unchanged(job, cid, row):
    # The admission transaction pins enforcement for all retries, even across a rollback.
    if REVISIONS not in job:
        return True
    return isinstance(job[REVISIONS], dict) and drained(row) and job[REVISIONS].get(cid) == row.get(REVISION, 0)


def drained(row):
    revision = row.get(REVISION, 0)
    return (
        type(revision) is int and revision >= 0 and (REVISION in row) == (WRITERS in row) and row.get(WRITERS, {}) == {}
    )
