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
from database import merged_sources
from database.privacy_check_metrics import ORIGINAL_DECISIONS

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
_LOOKUP: dict[str, Any] = {'timeout': 2, 'retry': None}
# Time budget for shared records during an owner delete.
_EARLIER_SECONDS = 10
_REVIEW_SECONDS = 30
_PREFIXES = frozenset(
    ('chunks', 'audio', 'merged', 'playback', 'raw-live', 'audio-outbox', 'record-wal', 'raw-sync', 'raw-mobile-batch')
)


def recoverable() -> bool:
    # Pack rewrites include uploads. Only GCS prefix deletes support exact version replay.
    return not (os.getenv('BUCKET_CANONICAL_AUDIO') or os.getenv('OMI_LOCAL_STORAGE_ROOT'))


def _shared(metadata, conversation_id, *, finished=False):
    """Whether an original may belong to another conversation. Links that cannot be read count as shared."""
    raw, owner = metadata.get('conversation_ids'), metadata.get('conversation_id')
    try:
        links = [] if raw is None else json.loads(raw)
        if finished and archive_links.final_ids(metadata) - {conversation_id}:
            return True
    except (TypeError, ValueError):
        links = None
    if not isinstance(links, list) or any(not isinstance(link, str) for link in links):
        from database.merged_sources import SOURCES

        SOURCES.labels('kept', 'unreadable_links').inc()
        return True
    return any(link != conversation_id for link in [*links, owner or conversation_id])


def original_names(metadata):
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


def _uncertain(blob, metadata, names):
    # A settled, sole destination retains the ordinary owner rule. With several,
    # even a complete-looking list can be a partial or joined projection.
    if len(names) > 1:
        created = getattr(blob, 'time_created', None)
        if not isinstance(created, datetime) or created < archive_links.FIRST_CREATION:
            ORIGINAL_DECISIONS.labels('legacy').inc()
            return True
        if not archive_links.enabled() or archive_links.FINAL not in metadata:
            ORIGINAL_DECISIONS.labels('incomplete').inc()
            return True
    flag = metadata.get(archive_links.UNCERTAIN)
    if flag is None or (
        metadata.get('conversation_id') not in (None, '', 'unknown')
        and len(names) == 1
        and flag in (archive_links.INCOMPLETE, archive_links.LEGACY, 'true')
    ):
        return False
    reason = flag if flag in (archive_links.INCOMPLETE, archive_links.LEGACY) else 'uncertain'
    ORIGINAL_DECISIONS.labels(reason).inc()
    return True


class _ReviewLimit(TimeoutError):
    """The review used its time or read allowance."""


class _ReviewBudget:
    """Reserve the maximum reads of each lookup before starting it. A limit keeps the original."""

    def __init__(self):
        self.living = set()
        self.left = 3000
        self.until = time.monotonic() + _REVIEW_SECONDS

    def __call__(self, reads):
        self.left -= reads
        if self.left < 0 or time.monotonic() > self.until:
            raise _ReviewLimit('shared review limit')


def recording_needed(
    client,
    uid,
    name,
    mark,
    charge=None,
    multiple=False,
    ancestry=frozenset(),
    *,
    besides=None,
    tx=None,
    current=None,
    cleanup=None,
    into=None,
    check_listings=True,
):
    ref = client.collection('users').document(uid).collection('conversations').document(name)
    limits = _LOOKUP if tx is None else {}
    if current is None:
        current = ref.get(field_paths=['recording', 'claims'], transaction=tx, **limits)
    row = current.to_dict() or {}
    # Only the released recording itself can disregard a stale card list. Donors and older marks
    # still require the listing proof. An active merge always fences cleanup.
    released = (mark or {}).get('recording_purge') and row.get('recording') and name == (besides or name)
    if check_listings and released and cleanup is None and not row.get('claims'):
        if charge:
            charge(3)
        if merged_sources.recording_in_merge(client, uid, name, tx, **limits):
            return True
    elif check_listings and merged_sources.listed_by_a_living(
        client, uid, name, besides or name, tx, charge=charge, cleanup=cleanup, into=into, **limits
    ):
        if cleanup is not None:
            raise conversation_tombstones.CleanupRefused('refused_listing')
        return True
    if mark is None:
        # A redirect may never have had a deletion mark. Its row must still be there to prove its claims.
        if not current.exists:
            return True
        mark = {'recording_claimants': []}
    # A reverse listing cannot establish that there were no claim-only cards.
    if 'recording_claimants' not in mark and (multiple or ('open_at_delete' in mark and not current.exists)):
        return True
    previous = mark.get('recording_claimants', [])
    if not isinstance(previous, list) or len(previous) > 64:
        return True
    claimants = set(conversation_tombstones.source_list(previous))
    claimants.update(conversation_tombstones.recording_claimants(row))
    if len(claimants) > 64:
        return True
    return any(
        _is_needed_by(
            uid, None, cid, charge=charge, multiple=multiple, ancestry=ancestry | {name}, tx=tx, client=client
        )
        for cid in claimants - {name}
    )


def _is_needed_by(
    uid,
    deleting,
    name,
    *,
    charge=None,
    multiple=False,
    ancestry=frozenset(),
    recorded=None,
    step_claimants=None,
    source_of=None,
    tx=None,
    client=None,
):
    """Whether the words of this conversation are still somewhere, or nobody can say. A merged one is where they went.

    The mark of a delete is no proof by itself. A merge can have had the words by then: such a mark does not say who
    started the delete, has no times because the card was gone already, or says that a merge wrote it. A mark from
    before marks said who is trusted only for ``deleting``, the one of this very delete, and after the merges.

    A source that no living conversation listed when it was erased with another is needed again once one does."""
    client = client or get_firestore_client()
    lookup = dict(_LOOKUP, transaction=tx)
    marks = client.collection('users').document(uid).collection(conversation_tombstones.COLLECTION)
    source_name = name
    steps, seen = dict(recorded or {}), set()
    histories = dict(step_claimants or {})
    incomplete_history = False

    def other_mark_needed(source, mark, following):
        # Neither destination supersedes the other. A row redirect can also skip this mark.
        if not mark or 'sync_merged_into' not in mark or conversation_tombstones.ERASED_WITH not in mark:
            return False
        if source in ancestry:
            return True
        for other in (mark['sync_merged_into'], mark[conversation_tombstones.ERASED_WITH]):
            if not isinstance(other, str) or not other or '/' in other:
                return True
            if other != following and _is_needed_by(
                uid,
                None,
                other,
                charge=charge,
                multiple=multiple,
                ancestry=ancestry | {source},
                recorded=steps,
                step_claimants=histories,
                tx=tx,
                client=client,
            ):
                return True
        return False

    redirects = {}
    try:
        for _ in range(8):
            if charge:
                charge(14)  # Record, mark, recording and the manual merge query.
            hops = {}
            name, state = archive_links.resolve(
                client, uid, name, tx, edges=hops, charge=charge, manual=False, **_LOOKUP
            )
            if any(steps.get(source, target) != target for source, target in hops.items()):
                return True
            if state == 'live' and charge:
                charge.living.add(source_name)
            if state == 'live' or name in seen or name in ancestry or len(ancestry) >= 8:
                return True
            # A Go-bound donor can redirect straight to the last merge, skipping the destination
            # saved at the first one. Prove that branch separately, even for an intermediate taker.
            redirects.update(hops)
            for source, target in hops.items():
                # The delete already claimed this donor with its parent. A stopped merge
                # on that parent must not block the same cascade from finishing.
                besides = source_of if source == deleting and source_of else source
                if charge:
                    charge(3)  # Mark, current claims and the skipped record.
                mark = marks.document(source).get(**lookup).to_dict()
                if recording_needed(client, uid, source, mark, charge, multiple, ancestry, tx=tx, besides=besides):
                    return True
                if other_mark_needed(source, mark, target):
                    return True
                skipped = jobs.originals_ref(client, uid, source).get(**lookup).to_dict() or {}
                if skipped.get('original_conflict') or source in ancestry or len(ancestry) >= 8:
                    return True
                saved = skipped.get('original_steps', {})
                for other in {skipped.get('original_merged_into'), saved.get(source)} - {None, target}:
                    if _is_needed_by(
                        uid,
                        None,
                        other,
                        charge=charge,
                        multiple=multiple,
                        ancestry=ancestry | {source},
                        recorded=saved,
                        step_claimants=skipped.get('original_step_claimants'),
                        tx=tx,
                        client=client,
                    ):
                        return True
            record = jobs.originals_ref(client, uid, name).get(**lookup).to_dict() or {}
            seen.add(name)
            if record.get('original_conflict'):
                return True
            for source, destination in record.get('original_steps', {}).items():
                if (
                    redirects.get(source, destination) != destination
                    or steps.setdefault(source, destination) != destination
                ):
                    return True
                if source in record.get('original_step_claimants', {}):
                    claims = record['original_step_claimants'][source]
                    histories[source] = sorted(set(histories.get(source, ())) | set(claims))
            into = record.get('original_merged_into') or steps.get(name)
            if into == name or (name in steps and steps[name] != into):
                return True
            if state != 'deleted':
                target = archive_links.manual_target(client, uid, name, tx, sure=True, **_LOOKUP)
                if target and into and target != into:
                    return True
                if not target and not into:
                    if len(seen) > 1:
                        ORIGINAL_DECISIONS.labels('unknown_destination').inc()
                    return True
                if charge:
                    charge(1)
                # An absent claim history cannot prove that the source was unclaimed.
                if 'original_claimants' not in record and name not in histories:
                    ORIGINAL_DECISIONS.labels('missing_claimants').inc()
                    # Follow the destination for living-owner diagnostics only.
                    incomplete_history = True
                claims = set(record.get('original_claimants', ())) | set(histories.get(name, ()))
                history = {'recording_claimants': sorted(claims)}
                if recording_needed(client, uid, name, history, charge, multiple, ancestry, tx=tx):
                    return True
                name = target or into
                continue
            mark = marks.document(name).get(**lookup).to_dict() or {}
            if recording_needed(client, uid, name, mark, charge, multiple, ancestry, tx=tx):
                return True
            taker = mark.get(conversation_tombstones.ERASED_WITH)
            target = mark.get('sync_merged_into') or taker
            if other_mark_needed(name, mark, target):
                return True
            if not target:
                had_card = not mark.get('kept_by_merge') and (mark.get('created_at') or mark.get('started_at'))
                if not into and (
                    mark.get('recording_purge') is True
                    or had_card
                    and conversation_tombstones.ERASES_VOICE_SAMPLES in mark
                ):
                    return incomplete_history
                target = archive_links.manual_target(client, uid, name, tx, sure=True, **_LOOKUP)
                if not target and into:
                    target = into
                if not target:
                    since = mark.get('deleted_at')
                    older = isinstance(since, datetime) and since <= _MARKS_SAY_WHO
                    return incomplete_history or not (had_card and older and name == deleting)
            # A donor went to its taker first. The taker's next step must agree with the recorded merge.
            if into and target != into and (target != taker or steps.setdefault(taker, into) != into):
                return True
            name = target
    except archive_links.UnresolvedRedirect:
        pass
    return True


class _Needs:
    """Cache by conversation and evidence requirement under a single account gate and deadline."""

    def __init__(self, ask, *, until=None):
        self.ask, self.known, self.failed, self.until = ask, {}, None, until
        self.expired = False

    def any(self, names, own=True, *, source_of=None):
        multiple = len(names) > 1
        if any(self.known.get((name, multiple)) for name in names):
            return True
        for name in names:
            key = name, multiple
            if key not in self.known:
                if self.failed is not None:
                    raise self.failed
                self.until = self.until or time.monotonic() + _EARLIER_SECONDS
                if not own and time.monotonic() > self.until:
                    self.expired = True
                    return True
                try:
                    options = {'multiple': True} if multiple else {}
                    if source_of:
                        options['source_of'] = source_of
                    self.known[key] = self.ask(name, **options)
                except Exception as error:
                    self.failed = error
                    raise
            if self.known[key]:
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


_REVIEW_FILES = 32


def _original_page(bucket, prefix, uid, tokens, following):
    directory = f'{prefix}/{uid}/'
    if tokens is None:
        return list(bucket.list_blobs(prefix=directory, versions=True))
    if prefix in tokens and tokens[prefix] is None:
        following[prefix] = None
        return []
    files = bucket.list_blobs(
        prefix=directory, versions=True, page_size=_REVIEW_FILES, page_token=tokens.get(prefix), **_LOOKUP
    )
    if isinstance(files, list):  # Local storage.
        # Path-component order differs from object-name order for nested keys.
        files.sort(key=lambda blob: blob.name)
        # R2 parses the prefix token as an integer. Use a separate key so either version can
        # restart this prefix safely on a version change, even after earlier objects disappear.
        cursor = f'local:{prefix}'
        after = tokens.get(cursor)
        if after:
            files = [blob for blob in files if blob.name > after]
        if len(files) > _REVIEW_FILES:
            following[cursor] = files[_REVIEW_FILES - 1].name
        else:
            following[prefix] = None
        return files[:_REVIEW_FILES]
    page = list(next(files.pages, ()))
    following[prefix] = files.next_page_token
    return page


def delete_linked_originals(
    bucket,
    uid,
    conversation_id,
    *,
    real_gcs,
    keep_shared=False,
    owner_delete=False,
    replay=False,
    source_of=None,
    review=None,
):
    """Check named destinations and prior shared records under the account gate.

    ``replay``: an open owner delete can finish on the same proof as a direct one. During the pause,
    an older mark alone cannot authorize an erase.

    ``review``: a bounded page of shared records. Only names on this page can select files.

    ``source_of``: the conversation that had taken this one in and is deleted now. This look is for what names this one.
    The look at that conversation covers the account."""
    paused = replay and released_audio_purge_paused()
    tokens, following = None, {}
    if review is not None:
        tokens = next(iter(review.values())).to_dict().get('shared_tokens', {})
        review = {cid: row for cid, row in review.items() if row.to_dict().get('shared_tokens', {}) == tokens}
    follow = review is not None or replay or bool(source_of) or owner_delete
    checked = shared = unread = False
    paths = None
    left = review
    if review is None:
        left = _left_before(uid) if follow and archive_links.cleanup_enabled() and not source_of else {}
    pending = left is None
    left = left or {}
    if replay:
        # Only the dispatcher may settle its own generation.
        left.pop(conversation_id, None)
    kept = set()
    charge = _ReviewBudget() if review is not None else None
    # A recording sweep carries its recording id, never an exception for a pre-attribution owner mark.
    deleting = None if paused or (source_of and not owner_delete) else conversation_id
    ask = functools.partial(_is_needed_by, uid, deleting)
    needs = _Needs(functools.partial(ask, charge=charge), until=charge.until) if charge else _Needs(ask)
    uncertain = set()
    doubtful = []
    for prefix in ('raw-sync', 'raw-mobile-batch'):
        try:
            page = _original_page(bucket, prefix, uid, tokens, following)
        except Exception:
            # Leave the cursor at this page. A storage error cannot certify an empty review.
            if review is not None:
                for row in left.values():
                    jobs.advance_shared(row, tokens, kept=True, failed=True)
            raise
        for blob in page:
            metadata = blob.metadata or {}
            try:
                links = json.loads(metadata.get('conversation_ids', '[]'))
            except (TypeError, ValueError):
                links = []
            own = conversation_id is not None and (
                metadata.get('conversation_id') == conversation_id
                or isinstance(links, list)
                and conversation_id in links
            )
            names = original_names(metadata) if follow else None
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
                    doubtful_list = names is not None and not (held and own) and _uncertain(blob, metadata, names)
                    if review is not None and doubtful_list and names:
                        doubtful.append((names, getattr(blob, 'time_created', None)))
                    needed = (
                        names is None or held and own or doubtful_list or needs.any(names, own, source_of=source_of)
                    )
                    # What another conversation needs as well is not owed by this delete.
                    wait = held and (own or not needed)
                except Exception:
                    wait = needed = True
                if needed or held:
                    if needed:
                        uncertain.update(names or ())
                    pending |= wait
                    shared |= own and not wait
                    kept |= names or set()
                    continue
            elif keep_shared and _shared(metadata, conversation_id, finished=owner_delete):
                logger.info('event=conversation_audio_purge outcome=shared_original_kept')
                continue
            if real_gcs and (follow or holds.audio_purge_authority() is not None):
                # Only a definitive rejection with a cleared gate lets us try the next file.
                if not follow:
                    delete_generation(blob)
                    continue
                try:
                    if delete_generation(blob, defer_rejected=True) is not False:
                        continue
                except Exception:
                    if review is not None:
                        for row in left.values():
                            jobs.advance_shared(row, tokens, kept=True, failed=True)
                    elif not replay:
                        jobs.owe_originals(uid, conversation_id, 'open')
                    raise
            else:
                try:
                    blob.delete()
                    continue
                except Exception:
                    if not follow:
                        raise
            pending = True
            kept.update(names or ())
            ORIGINAL_DECISIONS.labels('file_retry').inc()
    outcome = 'open' if pending else 'shared' if shared else 'erased'
    if follow and not replay and review is None and (pending or shared):
        jobs.owe_originals(uid, conversation_id, outcome)
    # Diagnostics come last and use only spare review reads. Check each known owner on its own:
    # an older mark can establish its deletion without supplying the claim history required for erasure.
    observed = {}
    failed = checked and paths is None
    shared_names = dict.fromkeys(left, True)
    for names, created in doubtful:
        try:
            if charge is None or any(needs.any({name}, own=False) for name in names):
                continue
            # Attribute once to the first shared record, even when it is on another page.
            for name in sorted(names):
                if name not in shared_names:
                    charge(1)
                    ref = jobs.originals_ref(get_firestore_client(), uid, name)
                    row = ref.get(field_paths=['last_outcome'], **_LOOKUP).to_dict() or {}
                    shared_names[name] = row.get('last_outcome') == 'shared'
                if shared_names[name]:
                    observed.setdefault(name, []).append(created)
                    break
        except _ReviewLimit:
            needs.expired = True
        except Exception:
            failed = True
    unresolved_ids = set()
    for cid, row in left.items():
        data = row.to_dict()
        # A taker's record can be the only evidence for an upload naming just its donor.
        # Do not retire that evidence in a separate review of the taker.
        if cid not in kept and (
            data.get('original_merged_into') or data.get('original_steps') or data.get('original_conflict')
        ):
            try:
                if needs.any({cid}, own=False):
                    kept.add(cid)
            except _ReviewLimit:
                kept.add(cid)
                needs.expired = True
            except Exception:
                kept.add(cid)
                failed = True
        # Classify the owed source itself, independently of any other living owner of a shared file.
        unresolved = False
        if charge and cid in kept and data.get('original_owed_at'):
            unresolved = True
            with suppress(Exception):
                unresolved = needs.any({cid}, own=False) and cid not in charge.living
        if unresolved:
            unresolved_ids.add(cid)
    if isinstance(needs.failed, _ReviewLimit):
        needs.expired = True
    elif needs.failed is not None:
        failed = True
    for cid, row in left.items():
        unresolved = cid in unresolved_ids
        jobs.advance_shared(
            row,
            following,
            unread or cid in kept,
            unread or cid in uncertain,
            review is not None,
            observed.get(cid, ()),
            unresolved=unresolved,
            limited=review is not None and needs.expired,
            failed=review is not None and failed,
        )
    return 'paused' if paused and pending else outcome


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


def delete_generation(blob, *, defer_rejected=False):
    """One version-specific mutation. False only for a settled rejection the caller will retry later."""
    authority = holds.audio_purge_authority()
    if authority is None:
        try:
            blob.delete(if_generation_match=blob.generation, if_metageneration_match=blob.metageneration)
        except GoogleAPICallError as error:
            if defer_rejected and _rejected(error):
                return False
            raise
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
            if defer_rejected:
                return False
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


def delete_controlled_generation(client, uid, token, blob, item, fence):
    """No retries or legacy replay. An unanswered call pins the account gate."""
    generation, meta = item['generation'], item['metageneration']
    _check_target(uid, blob.name, generation, meta)
    if (blob.bucket.name, blob.name, int(blob.generation)) != (item['bucket'], item['path'], generation):
        raise ValueError('controlled audio scope changed')
    # This gate has no audio_recover_at. Never hand the legacy replay worker
    # a target it could erase after stop or expiry.
    owner = dict(kind=holds.AUDIO_GATE_KIND, token=token, firestore_client=client, unit='controlled', target='receipt')
    holds.mark_remote_erasure(uid, **owner, inflight=True)
    try:
        fence()
    except BaseException:
        holds.mark_remote_erasure(uid, **owner, inflight=False)
        raise
    try:
        _delete(blob, generation, meta)
    except GoogleAPICallError as error:
        if isinstance(error.code, int) and 400 <= error.code < 500:
            holds.mark_remote_erasure(uid, **owner, inflight=False)
        raise
    holds.mark_remote_erasure(uid, **owner, inflight=False)
