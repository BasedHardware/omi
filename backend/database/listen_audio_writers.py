"""Merge exclusion for Listen originals. One independent token per socket and source.

The source document serializes attachment with manual merge admission. Tokens have
no expiry. The socket can finish after its recording session, including in another
socket's lifetime. No cleanup here creates a document or touches audio retention.
"""

import logging
import math
import os
from datetime import datetime
from functools import lru_cache
from uuid import uuid4

from google.cloud import firestore

from config.account_cloud_sync import account_cloud_sync_setting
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


def _source_blocked(row):
    return row.get('private_cloud_sync_enabled') is not True or any(
        row.get(field)
        for field in (
            'deleted',
            'discarded',
            'v3_audio_purge_pending',
            'v3_audio_erased',
            'record_audio_removal_pending',
            'merge_job_id',
            'sync_merged_into',
            'transcript_corrections_moved_to',
        )
    )


def _outside_restricted_spans(row, start: float, end: float) -> bool:
    """Only retry a whole pack whose half-open window is clear of every cut and pending block."""
    if not (math.isfinite(start) and math.isfinite(end) and start < end):
        return False
    for field in ('deleted_spans', 'send_blocked_spans'):
        spans = row.get(field, [])
        if not isinstance(spans, list):
            return False
        for span in spans:
            if not isinstance(span, dict):
                return False
            left, right = span.get('start'), span.get('end')
            if not isinstance(left, datetime) or not isinstance(right, datetime):
                return False
            if left.utcoffset() is None or right.utcoffset() is None or left >= right:
                return False
            if left.timestamp() < end and right.timestamp() > start:
                return False
    return True


def retry_link_allowed(uid: str, cid: str, token: str | None, *, start: float, end: float, server_batch: bool) -> bool:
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
        'user' in snapshots
        and account_cloud_sync_setting(snapshots['user']) is True
        and not _source_blocked(row)
        and not (server_batch and row.get('uses_custom_stt'))
        and _outside_restricted_spans(row, start, end)
        and not row.get('is_locked')
        and not row.get('pre_pairing_quarantined')
        and not row.get('pre_pairing_quarantine_hold')
        and (token is None or row.get(WRITERS, {}).get(token) == _process(os.getpid()))
    )


def _restore_projection(client, tx, uid, cid, row):
    # Settlement has no individual pack bounds. Keep its whole-recording policy.
    if _source_blocked(row) or any(row.get(k) for k in ('deleted_spans', 'send_blocked_spans', 'uses_custom_stt')):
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
