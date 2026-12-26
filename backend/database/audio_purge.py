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
ORIGINALS = Counter(
    'omi_audio_purge_originals_total',
    'Stored versions of original uploads met by a purge, a merge or their finished upload, by what became of them.',
    ['outcome'],
)
_DELETE_TIMEOUT = 10
# Shared by every delete under one token. Each mark renews the 90-second recovery
# time, so one delete's retries always end before recovery may claim it.
_RETRY_SECONDS = 30
_PREFIXES = frozenset(
    ('chunks', 'audio', 'merged', 'playback', 'raw-live', 'audio-outbox', 'record-wal', 'raw-sync', 'raw-mobile-batch')
)
# Labels that name no conversation.
_UNNAMED = {None, '', 'unknown', 'multiple'}


def recoverable() -> bool:
    # Pack rewrites include uploads. Only GCS prefix deletes support exact version replay.
    return not (os.getenv('BUCKET_CANONICAL_AUDIO') or os.getenv('OMI_LOCAL_STORAGE_ROOT'))


def _links(blob):
    """The conversations this original names, and whether that is all of them."""
    metadata = blob.metadata or {}
    try:
        links = json.loads(metadata.get('conversation_ids', '[]'))
    except (TypeError, ValueError):
        links = None
    readable = isinstance(links, list)
    return {metadata.get('conversation_id'), *(links if readable else ())} - _UNNAMED, readable


def _originals(bucket, uid, conversation_ids):
    """Each stored original of these conversations, with all that it names or None if its links cannot be read."""
    for prefix in ('raw-sync', 'raw-mobile-batch'):
        for blob in list(bucket.list_blobs(prefix=f'{prefix}/{uid}/', versions=True)):
            linked, readable = _links(blob)
            if linked & conversation_ids or (
                not readable and (blob.metadata or {}).get('conversation_id') == 'multiple'
            ):
                yield blob, linked if readable else None
            elif not linked:
                ORIGINALS.labels('unnamed').inc()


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


def delete_linked_originals(bucket, uid, conversation_ids, *, holder, upload_users, real_gcs) -> int:
    """Erase the originals no other conversation uses and unlink these conversations from the rest.

    ``holder`` tells which conversation now holds what a linked one recorded, or None if that is deleted.
    ``upload_users`` tells which conversations hold speech of the unfinished uploads of a stored file, because its label
    does not name them all yet. It is None while such an upload has speech left to place. Then the file stays as it is,
    and the end of that upload owes its erasure.
    Returns how many originals were left as they are because one of these or their links cannot be read. The purge must
    run again for those. An original that names several conversations, but not which, is kept and not counted: it would
    fail every delete of the account.
    """
    unreadable = 0
    for blob, linked in _originals(bucket, uid, set(conversation_ids)):
        others, outcome = set(), 'unreadable'
        try:
            if linked is not None:
                users = linked
                others = {holder(cid) for cid in users} - {None}
                if not others:
                    users = upload_users(blob.name)
                    others = {holder(cid) for cid in users or ()} - {None}
                outcome = 'awaited' if users is None else 'still_used' if others else 'erased'
        except Exception as error:
            logger.warning('event=audio_purge_original outcome=unreadable exception_type=%s', type(error).__name__)
        if outcome == 'unreadable':
            unreadable += linked is not None or blob.metadata.get('conversation_id') != 'multiple'
        elif outcome == 'still_used':
            holds.assert_destructive_gate_still_ours(uid, holds.AUDIO_GATE_KIND)
            _relink(blob, others)
        elif outcome == 'erased' and real_gcs:
            delete_generation(blob)
        elif outcome == 'erased':
            blob.delete()
        ORIGINALS.labels(outcome).inc()
    return unreadable


def move_linked_originals(bucket, uid, conversation_id, targets, *, write_gate):
    """Give one conversation's originals to those that hold its speech from now on. Safe to repeat."""

    def busy(error):
        return isinstance(error, holds.DestructiveOperationInProgress)

    @DEFAULT_RETRY.with_predicate(busy).with_timeout(_RETRY_SECONDS)
    def move(blob, links):
        with write_gate():
            _relink(blob, links)

    for blob, linked in _originals(bucket, uid, {conversation_id}):
        if linked is None:
            ORIGINALS.labels('unreadable').inc()  # Nothing ever erases it, so it need not stop a merge.
            continue
        move(blob, linked - {conversation_id} | set(targets))
        ORIGINALS.labels('moved').inc()


def link_originals(bucket, uid, paths, conversation_ids, *, holder, write_gate):
    """Add conversations to the links of one upload's stored originals and return all links. Safe to repeat.

    ``conversation_ids`` is None if nobody can say who needs the files: they lose their links, and nothing erases them.
    That is counted once for each file (``lost``). They get none back from another upload of the same files, which knows only its own conversations.
    ``holder`` tells which conversation now holds what a linked one recorded. Its label takes that one's place.
    """
    found = set()
    for path in paths:
        if not path.startswith((f'raw-sync/{uid}/', f'raw-mobile-batch/{uid}/')):
            raise ValueError('original link crosses owner boundary')
        blob = bucket.get_blob(path, timeout=_DELETE_TIMEOUT)
        if blob is None:
            continue
        linked, readable = _links(blob)
        lost = not linked and (blob.metadata or {}).get('conversation_id') == 'multiple'
        if lost or not readable:
            ORIGINALS.labels('unnamed' if readable else 'unreadable').inc()
            continue
        links = set() if conversation_ids is None else {holder(cid) for cid in linked | conversation_ids}
        if links != linked or conversation_ids is None:  # Without links too, or another upload would add its own.
            with write_gate():
                _relink(blob, links)
        if links != linked or not links:
            ORIGINALS.labels('linked' if links else 'lost' if conversation_ids is None else 'unnamed').inc()
        found |= links
    return found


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
