"""Remove Review's copies after an owner deletes a memory, task or person.

The request writes intent before deletion. A worker verifies deletion before erasing.
Encrypted journals cannot be queried by target, so it scans this owner's rows in pages.
No scan of past deletions, and no free-text matching.
"""

from __future__ import annotations

import logging
import time
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Any, Iterable, Iterator

from google.api_core.exceptions import FailedPrecondition, InvalidArgument, NotFound
from google.api_core.retry import Retry
from google.cloud import firestore
from prometheus_client import Counter

from database import legal_holds, review_change_sources, review_erasure, review_store
from database.firestore_transaction_retry import run_with_transaction_contention_retry
from database.reason_labels import ReasonFamily, reason_label
from models.agent_refs import base_ref, canonical_ref

logger = logging.getLogger(__name__)

_EVENTS = Counter('omi_review_item_erasure_total', 'Review cleanup exceptions and alerts', ['outcome'])
# Conversation jobs have due_at. These use review_due_at and share the uid ownership rule.
COLLECTION = review_erasure.JOBS
_PAGE = 100
_ROWS_PER_JOB = 1000
_ATTEMPTS = 5
_DELETE_GRACE = review_erasure.UNFINISHED_AFTER
# Firestore stamps request time at millisecond precision. A transaction can run for
# up to 270 seconds. Neither end of a cursor may cut through that in-flight window.
_WRITE_WINDOW = timedelta(minutes=5)
_MAX_ACTIVE_TARGETS = 8000  # Leave ample space for both cursors in a 1 MiB document.
_REVIEW = (
    ('review_changes', lambda row: None),
    ('review_proposals', review_erasure._closed_question),  # pyright: ignore[reportPrivateUsage]
    ('review_answers', review_erasure._given_answer),  # pyright: ignore[reportPrivateUsage]
)
_COLLECTIONS = {'memory': 'memory_items', 'task': 'action_items', 'person': 'people'}


def _key(path: str) -> str:
    for prefix in ('entity/person:', 'entity_pages/person:', 'knowledge_nodes/person:'):
        if path.startswith(prefix):
            return 'people/' + path.removeprefix(prefix)
    return canonical_ref(path)


def _paths(uid: str, row: dict[str, Any], *, created_tasks: bool = True) -> Iterator[str]:
    """Only typed links. An id may also occur in another collection, a title or a quote."""
    for field in ('edits', 'reversal_fences'):
        for edit in row.get(field) or ():
            yield f"{edit['collection']}/{edit['document_id']}"
    yield from row.get('witness_fences') or {}
    for entity in row.get('entity_merge') or ():
        yield f'knowledge_nodes/{entity}'
    for ref in (row.get('change') or {}).get('refs') or ():
        if collection := _COLLECTIONS.get(ref.get('type')):
            key = ref['id'].removeprefix('person:') if collection == 'people' else ref['id']
            yield f'{collection}/{key}'

    for key in review_change_sources._memory_ids(row):  # pyright: ignore[reportPrivateUsage]
        yield f'memory_items/{key}'
    memory = row.get('memory_edit') or {}
    for key in (row.get('after_memory_id'), memory.get('memory_id'), memory.get('duplicate_memory_id')):
        if key:
            yield f'memory_items/{key}'
    item = row.get('item') or {}
    source = row.get('source') or {}
    for record in source if isinstance(source, list) else [source]:
        candidate = (item.get('task') or {}).get('candidate_id')
        if created_tasks and candidate and record.get('proposed_action') == 'create':
            from database.candidates import task_id_for_candidate

            yield 'action_items/' + task_id_for_candidate(uid, record['account_generation'], candidate)
        if person := record.get('suggested_person_id'):
            yield f'people/{person}'
        for person in record.get('suggested_person_ids') or ():
            yield f'people/{person}'
        for candidate in record.get('candidates') or ():
            if person := candidate.get('person_id'):
                yield f'people/{person}'
        if key := record.get('memory_id'):
            yield f'memory_items/{key}'
        for person in record.get('speaker_names') or {}:
            yield f'people/{person}'
        for ref, snapshot in (record.get('records') or {}).items():
            if ref.startswith('conversations/') and isinstance(snapshot, dict):
                for segment in snapshot.get('transcript_segments') or ():
                    if segment.get('person_id') and (segment.get('person_name') or segment.get('speaker_label')):
                        yield f"people/{segment['person_id']}"
        for field in ('records', 'auxiliary', 'fences'):
            yield from record.get(field) or {}

    if path := item.get('source_ref'):
        yield base_ref(path)
    for candidate in (item.get('speaker') or {}).get('candidates') or ():
        if person := candidate.get('person_id'):
            yield f'people/{person}'
    for entity in (item.get('same_person') or {}).values():
        if isinstance(entity, dict) and entity.get('entity_id'):
            yield f"knowledge_nodes/{entity['entity_id']}"
    proposal = item.get('agent_proposal') or {}
    for op in (proposal.get('operation'), proposal.get('edit'), (row.get('memory_hygiene') or {}).get('edit')):
        if op:
            for field in ('target', 'other'):
                if path := op.get(field):
                    yield base_ref(path)


class ErasureOutcome(StrEnum):
    NOTICE_FAILED = 'notice_failed'
    LOOKUP_FAILED = 'lookup_failed'
    STATE_FAILED = 'state_failed'
    BLOCKED = 'blocked'
    UNREADABLE = 'unreadable'
    UNKNOWN = 'unknown'


def _event(outcome: str, count: int = 1) -> None:
    with suppress(Exception):
        _EVENTS.labels(outcome=reason_label(ReasonFamily.REVIEW_ITEM_ERASURE, outcome, ErasureOutcome)).inc(count)
    if outcome in {'notice_failed', 'lookup_failed', 'blocked', 'state_failed'}:
        logger.critical('event=review_item_erasure outcome=%s count=%d', outcome, count)
    else:
        warning = 'unreadable' if outcome == 'unreadable' else 'unknown'
        logger.warning('event=review_item_erasure outcome=%s count=%d', warning, count)


def lookup_failed(count: int) -> None:
    _event('lookup_failed', count)


def existing_tasks(uid: str, ids: list[str], client: Any) -> list[str]:
    """The old batch writer succeeds even on a missing key. Don't revisit past deletions."""
    try:
        tasks = client.collection('users').document(uid).collection('action_items')
        refs = [tasks.document(key) for key in ids]
        return [s.id for s in client.get_all(refs, field_paths=[], timeout=2, retry=None) if s.exists]
    except Exception:
        lookup_failed(len(ids))
        return []


def schedule(uid: str, kind: str, ids: Iterable[str], client: Any) -> None:
    """Append before deletion. One pending document per owner, separate from any frozen scan."""
    keys = sorted({key for key in ids if key})
    for start in range(0, len(keys), 1000):
        chunk = keys[start : start + 1000]
        try:
            if client is None:
                client = review_store.client()
            pending = client.collection(COLLECTION).document(review_store.safe_id(f'review/{uid}'))
            targets = [review_store.safe_id(f'{pending.id}/{_COLLECTIONS[kind]}/{key}') for key in chunk]
            data = {'uid': uid, 'review_due_at': firestore.SERVER_TIMESTAMP, 'review_salt': pending.id}
            # No transaction or primary-delete write budget needed. Concurrent writers cannot overwrite each other.
            try:
                pending.set(
                    {**data, 'review_targets': firestore.ArrayUnion(targets)},
                    merge=True,
                    timeout=1,
                    retry=Retry(initial=0.1, maximum=0.4, timeout=1),
                )
            except InvalidArgument as error:
                from database._client import is_document_size_limit_error

                if not is_document_size_limit_error(error):
                    raise
                # An exceptionally large delete must still be tracked when the accumulator is full.
                data.update(review_targets=targets, review_due_at=datetime.now(timezone.utc) + _DELETE_GRACE)
                client.collection(COLLECTION).document().set(data, timeout=1, retry=None)
        except Exception:
            _event('notice_failed', len(chunk))


def _freeze(snapshot, client):
    """Move a pending set atomically. A concurrent append either wins the CAS or creates the next set."""
    data = snapshot.to_dict()
    if snapshot.id != data['review_salt']:
        return snapshot
    active = client.collection(COLLECTION).document()
    batch = client.batch()
    targets = data['review_targets']
    # Freeze promptly so later appends cannot starve this pass. Leave the same time as
    # conversation erasure for the foreground delete to finish before scanning an empty journal.
    batch.create(
        active,
        {
            'uid': data['uid'],
            'review_salt': data['review_salt'],
            'review_targets': targets[:_MAX_ACTIVE_TARGETS],
            'review_due_at': snapshot.update_time + _DELETE_GRACE,
        },
    )
    version = client.write_option(last_update_time=snapshot.update_time)
    if len(targets) > _MAX_ACTIVE_TARGETS:
        batch.update(
            snapshot.reference, {'review_targets': targets[_MAX_ACTIVE_TARGETS:], 'review_attempts': 0}, option=version
        )
    else:
        batch.delete(snapshot.reference, option=version)
    batch.commit(timeout=3, retry=None)
    return active.get(timeout=3, retry=None)


def _deleted(owner, path: str, tx) -> bool:
    """Read the authority in the same transaction that rewrites the history row."""
    collection, _, key = path.partition('/')
    if collection not in _COLLECTIONS.values() or not key or '/' in key:
        raise review_store.ReviewStale('Invalid Review source')
    ref = owner.collection(collection).document(key)
    if collection != 'memory_items':
        return not ref.get(field_paths=[], transaction=tx).exists
    canonical = ref.get(field_paths=['status'], transaction=tx)
    if canonical.exists:
        return canonical.to_dict().get('status') == 'tombstoned'
    old = owner.collection('memories').document(key)
    if not old.get(field_paths=[], transaction=tx).exists:
        return True
    fence = owner.collection('memory_historical_overrides').document(key)
    return (fence.get(field_paths=['status'], transaction=tx).to_dict() or {}).get('status') == 'tombstoned'


def require_live_sources(uid, tx, item, source) -> None:
    """Fence a delayed Review write against a deletion that already finished its scan."""
    owner = review_store.user(uid)
    row = {'item': item.model_dump(mode='python'), 'source': source}
    if item.kind == 'task' and item.task:
        # A pending create has no task yet. The candidate must still be pending in this generation.
        from database.candidates import CANDIDATES_COLLECTION

        candidate_id = item.task.candidate_id
        if not candidate_id or '/' in candidate_id or not isinstance(source, dict):
            raise review_store.ReviewStale('Invalid task candidate')
        ref = owner.collection(CANDIDATES_COLLECTION).document(candidate_id)
        current = ref.get(transaction=tx, field_paths=['status', 'account_generation']).to_dict() or {}
        if current.get('status') != 'pending' or current.get('account_generation') != source.get('account_generation'):
            raise review_store.ReviewStale('Task candidate resolved')
    for path in sorted({_key(ref) for ref in _paths(uid, row, created_tasks=False)}):
        collection, _, key = path.partition('/')
        if collection not in _COLLECTIONS.values():
            continue
        if not key or '/' in key or _deleted(owner, path, tx):
            raise review_store.ReviewStale('Review source deleted')


def _rewrite(uid, ref, matches, patch, client) -> bool:
    """A live target defers cleanup. A concurrent edit or hold invalidates this commit."""

    @firestore.transactional
    def rewrite(tx):
        snap = ref.get(transaction=tx)
        if not snap.exists:
            return True
        row = review_store.require_doc(uid, snap.to_dict())
        paths = matches(row)
        if not paths:
            return True
        owner = client.collection('users').document(uid)
        if not any(_deleted(owner, path, tx) for path in paths):
            return False
        legal_holds.assert_legal_hold_inactive_transaction(tx, client, uid=uid)
        fields = patch(row)
        if fields is None:
            tx.delete(ref)
        else:
            tx.update(ref, review_store.encode_doc(uid, fields))
        return True

    return run_with_transaction_contention_retry(client.transaction, rewrite, operation_name='review_item_erasure')


def _page(owner, collection: str, after: str, limit: int):
    rows = owner.collection(collection)
    query = rows.order_by('__name__')
    if after:
        query = query.start_after({'__name__': rows.document(after)})
    return list(query.limit(limit).stream(timeout=3, retry=None))


def _written_since(owner, collection: str, since, cursor, limit: int, tx):
    rows = owner.collection(collection)
    query = rows.where(filter=firestore.FieldFilter('review_written_at', '>=', since))
    query = query.order_by('review_written_at').order_by('__name__')
    if cursor:
        at, key = cursor
        query = query.start_after({'review_written_at': at, '__name__': rows.document(key)})
    return list(query.limit(limit).stream(transaction=tx, timeout=3, retry=None))


def _catch_up(snapshot, client, owner, progress, size):
    """A concurrent insert can sort before the cursor. Check all three ranges in the commit that closes the job."""

    @firestore.transactional
    def read(tx):
        pending = False
        for collection, patch in _REVIEW:
            cursor = progress.get('recent', {}).get(collection)
            page = _written_since(owner, collection, progress['since'], cursor, size, tx)
            if page:
                cutoff = page[0].read_time - _WRITE_WINDOW
                stable = [doc for doc in page if doc.get('review_written_at') < cutoff]
                if stable:
                    return collection, patch, stable
                pending = True
        if pending:
            # Do not advance past a key until every write with the same or an
            # earlier request timestamp must have committed or expired.
            return None, None, []
        tx.delete(snapshot.reference, option=client.write_option(last_update_time=snapshot.update_time))
        return None

    return run_with_transaction_contention_retry(client.transaction, read, operation_name='review_item_catch_up')


def _erase(snapshot, client, progress, deadline) -> bool:
    job = snapshot.to_dict()
    uid, targets = job['uid'], set(job['review_targets'])
    owner = client.collection('users').document(uid)

    def matches(row):
        # Also cover a Review copy made between the notice and the delete. A recreated
        # target is protected by the transactional existence check, not by a client clock.
        keys = {_key(path) for path in _paths(uid, row)}
        return [key for key in keys if review_store.safe_id(f"{job['review_salt']}/{key}") in targets]

    progress.setdefault('since', snapshot.read_time - _WRITE_WINDOW)
    remaining = _ROWS_PER_JOB
    with legal_holds.background_erase_gate(uid, firestore_client=client):
        while remaining > 0 and time.monotonic() < deadline:
            size = min(remaining, _PAGE)
            recent = progress['phase'] == len(_REVIEW)
            if recent:
                if 'gap' in progress:
                    return True
                legal_holds.assert_background_erase_permitted(uid)
                batch = _catch_up(snapshot, client, owner, progress, size)
                if batch is None:
                    return True
                collection, patch, page = batch
                if not page:
                    progress['settling'] = True
                    return False
            else:
                collection, patch = _REVIEW[progress['phase']]
                page = _page(owner, collection, progress['after'], size)
            for doc in page:
                if time.monotonic() >= deadline:
                    return False
                try:
                    wanted = matches(review_store.require_doc(uid, doc.to_dict()))
                except Exception:
                    # Finish the other rows. Retry from the earliest gap, even across page boundaries.
                    _event('unreadable')
                    finished = False
                else:
                    finished = True
                    if wanted:
                        legal_holds.assert_background_erase_permitted(uid)
                        with legal_holds.background_erase_request(uid):
                            finished = _rewrite(uid, doc.reference, matches, patch, client)
                if not finished and 'gap' not in progress:
                    progress['gap'] = dict(progress)
                if recent:
                    cursor = [doc.get('review_written_at'), doc.id]
                    progress['recent'] = {**progress.get('recent', {}), collection: cursor}
                else:
                    progress['after'] = doc.id
                remaining -= 1
            if not recent and len(page) < size:
                progress.update(phase=progress['phase'] + 1, after='')
    return False


def _process(snapshot, client, deadline) -> bool:
    job = snapshot.to_dict()
    progress = job.get('review_cursor') or {'phase': 0, 'after': ''}
    delay = timedelta()
    attempts = job.get('review_attempts', 0)
    try:
        done = _erase(snapshot, client, progress, deadline)
    except (legal_holds.LegalHoldActive, legal_holds.DestructiveOperationInProgress):
        delay = timedelta(hours=1)
    except Exception as error:
        logger.warning('event=review_item_erasure outcome=deferred error=%s', type(error).__name__)
        attempts += 1
        delay = timedelta(minutes=5)
    else:
        if progress.pop('settling', False):
            delay = _WRITE_WINDOW
        if done:
            if 'gap' not in progress:
                return True
            progress = progress['gap']
            attempts += 1
            delay = timedelta(minutes=5)
    _save_progress(snapshot, client, attempts, delay, progress)
    return False


def _save_progress(snapshot, client, attempts, delay, progress=None):
    blocked = attempts >= _ATTEMPTS
    fields = {
        'review_due_at': firestore.DELETE_FIELD if blocked else datetime.now(timezone.utc) + delay,
        'review_attempts': attempts,
        'review_state': 'blocked' if blocked else 'pending',
    }
    if progress is not None:
        fields['review_cursor'] = progress
    snapshot.reference.update(
        fields, option=client.write_option(last_update_time=snapshot.update_time), timeout=3, retry=None
    )
    if blocked:
        _event('blocked')


def _defer_state_failure(snapshot, client) -> None:
    """Retry from the last durable cursor. A concurrent successful write takes precedence."""
    try:
        attempts = snapshot.to_dict().get('review_attempts', 0) + 1
        _save_progress(snapshot, client, attempts, timedelta(minutes=5))
    except (FailedPrecondition, NotFound):
        return
    except Exception:
        _event('state_failed')


def reconcile(limit: int = 20, budget_seconds: float = 20) -> int:
    """Budget both the pass and each owner. A yielded scan resumes after its last completed row."""
    client = review_store.client()
    deadline = time.monotonic() + budget_seconds
    due = (
        client.collection(COLLECTION)
        .where(filter=firestore.FieldFilter('review_due_at', '<=', datetime.now(timezone.utc)))
        .order_by('review_due_at')
        .limit(limit)
    )
    completed = 0
    for snapshot in list(due.stream(timeout=3, retry=None)):
        if time.monotonic() >= deadline:
            break
        try:
            snapshot = _freeze(snapshot, client)
            if snapshot.get('review_due_at') > datetime.now(timezone.utc):
                continue
            completed += int(_process(snapshot, client, deadline))
        except (FailedPrecondition, NotFound):
            continue
        except Exception:
            _defer_state_failure(snapshot, client)
    return completed
