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

from config.refactor_modes import listen_merge_legacy_guard_enabled
from database._client import get_firestore_client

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


def settle(uid, cid, token, *, firestore_client=None):
    """Only the owning process can attest its own drained writer."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = _source(client, uid, cid)
    process = _process(os.getpid())

    @firestore.transactional
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        writers = row.get(WRITERS, {})
        if writers.get(token) == process:
            tx.update(ref, {WRITERS: {key: value for key, value in writers.items() if key != token}})

    commit(client.transaction())


def covered(row):
    # Until Release verifies all pre-registration Listen processes and their
    # uploads have drained, even an empty map can miss an older socket.
    external = row.get('external_data') or {}
    live = WRITERS in row or REVISION in row or (isinstance(external, dict) and external.get('recording_session_id'))
    return not live or not listen_merge_legacy_guard_enabled()


def unchanged(job, cid, row):
    revision = row.get(REVISION, 0)
    return (
        covered(row)
        and type(revision) is int
        and revision >= 0
        and (REVISION in row) == (WRITERS in row)
        and row.get(WRITERS, {}) == {}
        and job.get(REVISIONS, {}).get(cid) == revision
    )
