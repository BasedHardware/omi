"""Recover abandoned conversation prefix sweeps without timing out a GCS mutation."""

import json
import logging
import os
import time
from contextlib import suppress
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from google.api_core.exceptions import GoogleAPICallError, NotFound, PreconditionFailed, RetryError
from google.cloud import firestore
from google.cloud.storage.retry import DEFAULT_RETRY
from prometheus_client import Counter

from database import legal_holds as holds

logger = logging.getLogger(__name__)
GCS_DELETES = Counter(
    'omi_audio_purge_gcs_delete_attempts_total',
    'Exact-generation GCS delete attempts under a recoverable audio gate, including retries.',
    ['reason', 'outcome'],
)
_DELETE_TIMEOUT = 10
# Shared by every delete under one token. Each mark renews the 90-second recovery
# time, so one delete's retries always end before recovery may claim it.
_RETRY_SECONDS = 30
_PREFIXES = frozenset(
    ('chunks', 'audio', 'merged', 'playback', 'raw-live', 'audio-outbox', 'record-wal', 'raw-sync', 'raw-mobile-batch')
)


def recoverable() -> bool:
    # Pack rewrites include uploads. Only GCS prefix deletes support exact version replay.
    return not (os.getenv('BUCKET_CANONICAL_AUDIO') or os.getenv('OMI_LOCAL_STORAGE_ROOT'))


def _originals(bucket, uid, conversation_id):
    """Each stored original of a conversation, with its other conversations or None if its links cannot be read."""
    for prefix in ('raw-sync', 'raw-mobile-batch'):
        for blob in list(bucket.list_blobs(prefix=f'{prefix}/{uid}/', versions=True)):
            metadata = blob.metadata or {}
            label = metadata.get('conversation_id')
            try:
                links = json.loads(metadata.get('conversation_ids', '[]'))
            except (TypeError, ValueError):
                links = None
            if not isinstance(links, list):
                if label in (conversation_id, 'multiple'):
                    yield blob, None
            elif conversation_id in (label, *links):
                yield blob, {label, *links} - {conversation_id, None, '', 'unknown', 'multiple'}


def _relink(blob, conversation_ids):
    # One conditional write, so an original is never without a conversation.
    links = sorted(conversation_ids)
    blob.metadata = {
        **(blob.metadata or {}),
        'conversation_ids': json.dumps(links),
        'conversation_id': links[0] if len(links) == 1 else 'multiple',
    }
    retry = DEFAULT_RETRY.with_timeout(_RETRY_SECONDS)
    blob.patch(if_metageneration_match=blob.metageneration, timeout=_DELETE_TIMEOUT, retry=retry)


def delete_linked_originals(bucket, uid, conversation_id, *, real_gcs) -> int:
    """Erase the originals only this conversation uses and unlink it from the others.

    Returns how many were kept because their links cannot be read. The purge must run again for those.
    """
    unreadable = 0
    for blob, others in _originals(bucket, uid, conversation_id):
        if others is None:
            unreadable += 1
        elif others:
            holds.assert_destructive_gate_still_ours(uid, holds.AUDIO_GATE_KIND)
            _relink(blob, others)
        elif real_gcs and holds.audio_purge_authority() is not None:
            delete_generation(blob)
        else:
            blob.delete()
    return unreadable


def move_linked_originals(bucket, uid, conversation_id, target, *, write_gate):
    """Give a merged source's originals to the conversation that now holds its speech. Safe to repeat."""
    for blob, others in _originals(bucket, uid, conversation_id):
        if others is None:
            raise RuntimeError('original links cannot be read')
        with write_gate():
            _relink(blob, others | {target})


def _check_target(uid, path, generation, metageneration):
    prefix, _, suffix = path.partition('/')
    if (
        prefix not in _PREFIXES
        or not suffix.startswith(f'{uid}/')
        or not all(type(n) is int and n > 0 for n in (generation, metageneration))
    ):
        raise ValueError('invalid audio purge generation')


def _rejected(error):
    return (
        isinstance(error, GoogleAPICallError)
        and error.response is not None
        and isinstance(error.code, int)
        and 400 <= error.code < 500
    )


def _observe_delete(blob: Any, reason: str, outcome: str) -> None:
    # Never let instrumentation mask a storage error or trigger another delete.
    with suppress(Exception):
        GCS_DELETES.labels(reason, outcome).inc()
    size = 'unknown'
    with suppress(Exception):
        listed = blob.size  # Cached LIST metadata only. A replay normally has no size.
        if type(listed) is int and listed >= 0:
            size = listed
    with suppress(Exception):
        logger.info('event=audio_purge_gcs_delete reason=%s outcome=%s objects=1 bytes=%s', reason, outcome, size)


def _delete(blob: Any, generation: int, metageneration: int, *, recovery: bool = False) -> None:
    outcome = 'unknown'
    try:
        blob.delete(
            if_generation_match=generation,
            if_metageneration_match=metageneration,
            timeout=_DELETE_TIMEOUT,
            retry=None,
        )
        outcome = 'deleted'
    except NotFound:
        outcome = 'not_found'
        raise
    except PreconditionFailed:
        outcome = 'precondition_failed'
        raise
    except GoogleAPICallError as error:
        if _rejected(error):
            outcome = 'rejected'
        raise
    finally:
        _observe_delete(blob, 'recovery' if recovery else 'conversation_purge', outcome)


def delete_generation(blob):
    """One version-specific mutation, retried in place. Never release on a lost response."""
    authority = holds.audio_purge_authority()
    if authority is None:
        blob.delete(if_generation_match=blob.generation, if_metageneration_match=blob.metageneration)
        return
    generation, metageneration = int(blob.generation), int(blob.metageneration)
    _check_target(authority.uid, blob.name, generation, metageneration)
    target = json.dumps([blob.bucket.name, blob.name, generation, metageneration])
    owner = dict(kind=authority.kind, token=authority.token, firestore_client=authority.client)
    holds.mark_remote_erasure(authority.uid, **owner, inflight=True, target=target)
    unanswered: list[Exception] = []
    retried: list[Exception] = []

    def on_error(error):
        retried.append(error)
        if not _rejected(error):
            unanswered.append(error)

    retry = DEFAULT_RETRY.with_timeout(max(0.0, _RETRY_SECONDS - authority.retry_seconds))
    started = time.monotonic()
    try:
        retry(_delete, on_error=on_error)(blob, generation, metageneration)
    except (GoogleAPICallError, RetryError) as failure:
        error = failure.cause if isinstance(failure, RetryError) else failure
        # A missing or advanced version settles every attempt. Any other rejection
        # settles only itself, so an earlier unanswered attempt stays marked. A timeout,
        # cancellation or transport break leaves the exact version for recovery.
        if _rejected(error) and (not unanswered or isinstance(error, (NotFound, PreconditionFailed))):
            holds.mark_remote_erasure(authority.uid, **owner, inflight=False)
            if unanswered and isinstance(error, NotFound):
                return  # The unanswered attempt deleted this version.
        raise error from None
    finally:
        if retried:
            authority.retry_seconds += time.monotonic() - started
    holds.mark_remote_erasure(authority.uid, **owner, inflight=False)


def due(now, *, firestore_client=None):
    client = holds.account_deletion_firestore_client(firestore_client=firestore_client)
    query = (
        client.collection(holds.LEGAL_HOLD_DELETION_GATES_COLLECTION)
        .where(filter=firestore.FieldFilter('audio_recover_at', '<=', now))
        .order_by('audio_recover_at')
        .limit(4)
    )
    return list(query.stream(timeout=3, retry=None))


def reconcile(storage_client, buckets, *, firestore_client=None):
    """Run on the existing erasure tick. An unanswered replay stays fenced and due again."""
    client = holds.account_deletion_firestore_client(firestore_client=firestore_client)
    now = datetime.now(timezone.utc)
    for snapshot in due(now, firestore_client=client):
        uid, token = snapshot.id, uuid4().hex
        try:
            target = holds.claim_due_audio_purge(client.transaction(), client, snapshot, now, token)
            if target is None:
                continue
            bucket, path, generation, metageneration = json.loads(target)
            _check_target(uid, path, generation, metageneration)
            if bucket not in buckets:
                raise ValueError('unknown audio purge bucket')
            blob = storage_client().bucket(bucket).blob(path, generation=generation)
            try:
                _delete(blob, generation, metageneration, recovery=True)
            except (NotFound, PreconditionFailed):
                # The exact generation is gone or its metageneration advanced.
                # Neither the original request nor another replay can still act.
                pass
            holds.settle_stuck_remote_erasure(uid, kind=holds.AUDIO_GATE_KIND, token=token, firestore_client=client)
        except Exception as error:
            logger.error('event=audio_gate_recovery_failed error_type=%s', type(error).__name__)
