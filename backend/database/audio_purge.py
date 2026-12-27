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

from config.conversations_v3 import released_audio_purge_paused
from database import archive_links, conversation_tombstones, legal_holds as holds, session_audio_purge_jobs as jobs
from database._client import get_firestore_client
from database.go_conversation_purge import UNLISTED
from database.merged_sources import listed_by_a_living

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
# Since then the mark of a delete says who started it, and the mark of a source that a merge took over does not.
_MARKS_SAY_WHO = datetime(2026, 12, 27, 3, 0, tzinfo=timezone.utc)
# One look at a conversation. No retry: the account is held, and the delete stays owed when a look fails.
_LOOKUP = {'timeout': 2, 'retry': None}
# How long one delete looks at what earlier deletes had to leave. The next delete looks at the rest.
_EARLIER_SECONDS = 10
_PREFIXES = frozenset(
    ('chunks', 'audio', 'merged', 'playback', 'raw-live', 'audio-outbox', 'record-wal', 'raw-sync', 'raw-mobile-batch')
)


def recoverable() -> bool:
    # Pack rewrites include uploads. Only GCS prefix deletes support exact version replay.
    return not (os.getenv('BUCKET_CANONICAL_AUDIO') or os.getenv('OMI_LOCAL_STORAGE_ROOT'))


def _shared(metadata, conversation_id):
    """Whether an original may belong to another conversation. Links that cannot be read count as shared."""
    raw, owner = metadata.get('conversation_ids'), metadata.get('conversation_id')
    try:
        links = [] if raw is None else json.loads(raw)
        final = archive_links.final_ids(metadata)
    except (TypeError, ValueError):
        links, final = None, frozenset()
    if not isinstance(links, list) or any(not isinstance(link, str) for link in links):
        from database.merged_sources import SOURCES

        SOURCES.labels('kept', 'unreadable_links').inc()
        return True
    named = [*links, *final, owner or conversation_id]
    return any(name != conversation_id for name in named)


def _names(metadata):
    """Every conversation an original names: where it was sent and where its words went. None if that cannot be read."""
    raw, owner = metadata.get('conversation_ids'), metadata.get('conversation_id')
    try:
        links = [] if raw is None else json.loads(raw)
        if not isinstance(links, list) or not all(isinstance(link, str) and link for link in links):
            return None
        names = {*links, *archive_links.final_ids(metadata)}
    except (TypeError, ValueError):
        return None
    if owner in (None, '', 'unknown') or owner == 'multiple' and len(links) > 1:
        return names  # Not a conversation: none was known, or the list has them all.
    return names | {owner}


def _is_needed_by(uid, deleting, name):
    """Whether the words of this conversation are still somewhere, or nobody can say. A merged one is where they went.

    The mark of a delete is no proof by itself. A merge can have had the words by then: such a mark does not say who
    started the delete, has no times because the card was gone already, or says that a merge wrote it. A mark from
    before marks said who is trusted only for ``deleting``, the one of this very delete, and after the merges.

    A source that no living conversation listed when it was erased with another is needed again once one does."""
    client = get_firestore_client()
    marks = client.collection('users').document(uid).collection(conversation_tombstones.COLLECTION)
    try:
        for _ in range(8):
            name, state = archive_links.resolve(client, uid, name, **_LOOKUP)
            if state != 'deleted':
                return True
            mark = marks.document(name).get(**_LOOKUP).to_dict() or {}
            taker = mark.get(conversation_tombstones.ERASED_WITH)
            if mark.get(UNLISTED) and listed_by_a_living(client, uid, name, str(taker), **_LOOKUP):
                return True
            target = mark.get('sync_merged_into') or taker
            if not target:
                had_card = not mark.get('kept_by_merge') and (mark.get('created_at') or mark.get('started_at'))
                if had_card and conversation_tombstones.ERASES_VOICE_SAMPLES in mark:
                    return False
                target = archive_links.manual_target(client, uid, name, None, sure=True, **_LOOKUP)
                if not target:
                    since = mark.get('deleted_at')
                    older = isinstance(since, datetime) and since <= _MARKS_SAY_WHO
                    return not (had_card and older and name == deleting)
            name = target
    except archive_links.UnresolvedRedirect:
        pass
    return True


class _Needs:
    """Asks once for each conversation, and no more after a failure: the account is held meanwhile."""

    def __init__(self, ask):
        self.ask, self.known, self.failed, self.until = ask, {}, None, None

    def any(self, names, own=True):
        if any(self.known.get(name) for name in names):
            return True
        for name in names:
            if name not in self.known:
                if self.failed is not None:
                    raise self.failed
                self.until = self.until or time.monotonic() + _EARLIER_SECONDS
                if not own and time.monotonic() > self.until:
                    return True
                try:
                    self.known[name] = self.ask(name)
                except Exception as error:
                    self.failed = error
                    raise
            if self.known[name]:
                return True
        return False


def _open_paths(uid):
    try:
        return archive_links.open_paths(uid)  # Its one query has a two-second deadline and no retry.
    except Exception:
        return None


def _left_before(uid):
    try:
        return jobs.shared_originals(uid)  # The same limits.
    except Exception:
        return None


def delete_linked_originals(
    bucket, uid, conversation_id, *, real_gcs, keep_shared=False, owner_delete=False, replay=False, source_of=None
):
    """An owner's delete takes every original that no other conversation needs any more. That includes originals an
    earlier delete had to leave: its row is looked at again here, and goes with the last of them.

    ``replay``: a row that is still open asks again by itself. While the audio purge is paused it erases nothing and
    stays owed.

    ``source_of``: the conversation that had taken this one in and is deleted now. This look is for what names this one.
    The look at that conversation covers the account."""
    if replay and released_audio_purge_paused():
        return 'paused'
    follow = replay or (owner_delete and archive_links.cleanup_enabled())
    checked = shared = unread = False
    paths = None
    left = _left_before(uid) if follow and archive_links.cleanup_enabled() and not source_of else {}
    pending = left is None
    left = left or {}
    kept = set()
    needs = _Needs(functools.partial(_is_needed_by, uid, conversation_id))
    for prefix in ('raw-sync', 'raw-mobile-batch'):
        for blob in list(bucket.list_blobs(prefix=f'{prefix}/{uid}/', versions=True)):
            metadata = blob.metadata or {}
            try:
                links = json.loads(metadata.get('conversation_ids', '[]'))
            except (TypeError, ValueError):
                links = []
            own = metadata.get('conversation_id') == conversation_id or conversation_id in links
            names = _names(metadata) if follow else None
            unread |= names is None
            if names is not None:
                own = own or conversation_id in names
            if not own and not (names and names & left.keys()):
                continue
            if follow:
                if not checked:
                    paths = _open_paths(uid)
                    checked = True
                held = paths is None or blob.name in paths
                try:
                    needed = names is None or held and own or needs.any(names, own)
                    # What another conversation needs as well is not owed by this delete.
                    wait = held and (own or not needed)
                except Exception:
                    wait = needed = True
                if needed or held:
                    pending |= wait
                    shared |= own and not wait
                    kept |= names or set()
                    continue
            elif keep_shared and _shared(metadata, conversation_id):
                logger.info('event=conversation_audio_purge outcome=shared_original_kept')
                continue
            if real_gcs and (follow or holds.audio_purge_authority() is not None):
                delete_generation(blob)
            else:
                blob.delete()
    outcome = 'open' if pending else 'shared' if shared else 'erased'
    if follow and not replay and (pending or shared):
        jobs.owe_originals(uid, conversation_id, outcome)
    if left and not unread:
        for name in left.keys() - kept:
            jobs.settle_shared(left[name])
    return outcome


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
