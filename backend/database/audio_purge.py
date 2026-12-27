"""Recover abandoned conversation prefix sweeps without timing out a GCS mutation."""

import functools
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

from database import archive_links, conversation_tombstones, legal_holds as holds, session_audio_purge_jobs as jobs
from database._client import get_firestore_client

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


def _is_another(uid, conversation_id, link):
    """Whether a final link is a conversation of its own that its owner did not delete."""
    client = get_firestore_client()
    try:
        end, state = archive_links.end_of(client, uid, link)
        if end == archive_links.end_of(client, uid, conversation_id)[0]:
            return False  # They were merged, one into the other or both into a third.
    except archive_links.UnresolvedRedirect:
        return True
    return state != 'deleted' or conversation_tombstones.deletion_of(client, uid, end) is None


def _asked_once(ask):
    """One lookup for each link, also when it fails: a delete holds the gate of the account meanwhile."""
    answers: dict[str, Any] = {}

    def answer(link):
        if link not in answers:
            try:
                answers[link] = ask(link)
            except Exception as error:
                answers[link] = error
        if isinstance(answers[link], Exception):
            raise answers[link]
        return answers[link]

    return answer


def _shared(metadata, conversation_id, *, finished=False):
    """Whether an original may belong to another conversation. Links that cannot be read count as shared."""
    raw, owner = metadata.get('conversation_ids'), metadata.get('conversation_id')
    try:
        links = [] if raw is None else json.loads(raw)
        if finished and archive_links.final_ids(metadata) - {conversation_id}:
            return True
    except (TypeError, ValueError):
        return True
    return not isinstance(links, list) or any(link != conversation_id for link in [*links, owner or conversation_id])


def _has_words_of_another(metadata, conversation_id, is_another):
    """The final links name every conversation that got words of the original, also one that was merged since."""
    try:
        final = archive_links.final_ids(metadata) - {conversation_id}
    except (TypeError, ValueError):
        return True
    failed = None
    for link in final:
        try:
            if is_another(link):
                return True
        except Exception as error:  # Another link can still answer for the file.
            failed = error
    if failed is not None:
        raise failed
    return False


def _open_paths(uid):
    try:
        return archive_links.open_paths(uid)  # Its one query has a two-second deadline and no retry.
    except Exception:
        return None


def delete_linked_originals(
    bucket, uid, conversation_id, *, real_gcs, keep_shared=False, owner_delete=False, replay=False
) -> str | Exception:
    """The outcome, or the lookup that failed. The caller raises that one when the rest is erased."""
    follow = replay or (owner_delete and archive_links.cleanup_enabled())
    checked = pending = shared = False
    paths = failed = None
    is_another = _asked_once(functools.partial(_is_another, uid, conversation_id))
    for prefix in ('raw-sync', 'raw-mobile-batch'):
        for blob in list(bucket.list_blobs(prefix=f'{prefix}/{uid}/', versions=True)):
            metadata = blob.metadata or {}
            try:
                links = json.loads(metadata.get('conversation_ids', '[]'))
            except (TypeError, ValueError):
                links = []
            if metadata.get('conversation_id') != conversation_id and conversation_id not in links:
                continue
            if follow:
                if not checked:
                    paths = _open_paths(uid)
                    checked = True
                if paths is None or blob.name in paths:
                    pending = True
                    continue
                if _shared(metadata, conversation_id, finished=True):
                    shared = True
                    continue
            elif keep_shared:
                try:
                    kept = _shared(metadata, conversation_id) or _has_words_of_another(
                        metadata, conversation_id, is_another
                    )
                except Exception as error:  # Its other files must not wait for this read.
                    failed = error
                    continue
                if kept:
                    logger.info('event=conversation_audio_purge outcome=shared_original_kept')
                    continue
            if real_gcs and (follow or holds.audio_purge_authority() is not None):
                delete_generation(blob)
            else:
                blob.delete()
    outcome = 'open' if pending else 'shared' if shared else 'erased'
    if follow and not replay and (pending or shared):
        jobs.owe_originals(uid, conversation_id, outcome)
    return outcome if failed is None else failed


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
