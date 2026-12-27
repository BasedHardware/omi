"""Remove Review's copies after an owner deletes a memory, task or person.

The delete only leaves a notice. Encrypted journals cannot be queried by target, so a worker
scans the owner's rows once per batch. No scan of past deletions, and no free-text matching.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Iterator

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.api_core.retry import Retry
from google.cloud import firestore

from database import legal_holds, review_change_sources, review_erasure, review_store
from database.conversation_batch_purge_jobs import COLLECTION
from models.agent_refs import base_ref, canonical_ref

logger = logging.getLogger(__name__)

_COLLECTIONS = {'memory': 'memory_items', 'task': 'action_items', 'person': 'people'}


def _key(path: str) -> str:
    for prefix in ('entity_pages/person:', 'knowledge_nodes/person:'):
        if path.startswith(prefix):
            return 'people/' + path.removeprefix(prefix)
    return canonical_ref(path)


def _paths(row: dict[str, Any]) -> Iterator[str]:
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
    source = row.get('source') or {}
    for record in source if isinstance(source, list) else [source]:
        if key := record.get('memory_id'):
            yield f'memory_items/{key}'
        for field in ('records', 'auxiliary'):
            yield from record.get(field) or {}

    item = row.get('item') or {}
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


def existing_tasks(uid: str, ids: list[str], client: Any) -> list[str]:
    """The old batch writer succeeds even on a missing key. Don't revisit past deletions."""
    try:
        tasks = client.collection('users').document(uid).collection('action_items')
        refs = [tasks.document(key) for key in ids]
        return [s.id for s in client.get_all(refs, field_paths=[], timeout=2, retry=None) if s.exists]
    except Exception as error:
        logger.error('event=review_item_erasure outcome=lookup_failed error=%s', type(error).__name__)
        return []


def schedule(uid: str, kind: str, ids: Iterable[str], client: Any) -> None:
    """An unavailable history store must never turn a committed delete into a failed request."""
    try:
        keys = sorted({key for key in ids if key})
        if keys and client is None:
            client = review_store.client()
        for start in range(0, len(keys), 1000):
            ref = client.collection(COLLECTION).document()
            # Neither raw memory ids nor snapshots. Other dispatchers look for uid/due_at.
            targets = [
                review_store.safe_id(f'{ref.id}/{_COLLECTIONS[kind]}/{key}') for key in keys[start : start + 1000]
            ]
            ref.set(
                {'review_owner': uid, 'review_targets': targets, 'review_due_at': firestore.SERVER_TIMESTAMP},
                timeout=1,
                retry=Retry(initial=0.1, maximum=0.4, timeout=1),
            )
    except Exception as error:
        logger.error('event=review_item_erasure outcome=notice_failed error=%s', type(error).__name__)


class _NoLongerRelated(Exception):
    pass


def _erase(snapshot, client) -> None:
    job = snapshot.to_dict()
    uid, targets = job['review_owner'], set(job['review_targets'])

    def matches(row):
        # A retry must leave edits of a subsequently recreated item alone.
        created = row.get('created_at')
        if created and created > snapshot.create_time:
            return False
        return any(review_store.safe_id(f'{snapshot.id}/{_key(path)}') in targets for path in _paths(row))

    def current(row):
        if not matches(row):
            raise _NoLongerRelated
        # _rewrite can retry its transaction. Recheck on every attempt, after reading the row.
        legal_holds.assert_background_erase_permitted(uid)
        return patch(row)

    with legal_holds.background_erase_gate(uid, firestore_client=client):
        # Undo needs the entire change. Remove it as a unit, including any reversal fences.
        # Share the conversation eraser's transaction and receipt rules. Close proposals first.
        for collection, patch in (
            ('review_changes', lambda row: None),
            ('review_proposals', review_erasure._closed_question),  # pyright: ignore[reportPrivateUsage]
            ('review_answers', review_erasure._given_answer),  # pyright: ignore[reportPrivateUsage]
        ):
            for ref in review_erasure._found(uid, collection, matches, client):  # pyright: ignore[reportPrivateUsage]
                with legal_holds.background_erase_request(uid):
                    try:
                        review_erasure._rewrite(uid, ref, current, client)  # pyright: ignore[reportPrivateUsage]
                    except _NoLongerRelated:
                        continue
        # _found returns no rows for a hold. Never acknowledge a notice after losing the gate.
        legal_holds.assert_background_erase_permitted(uid)


def reconcile(limit: int = 40, budget_seconds: float = 20) -> int:
    """Retry independently of conversation purges. A held or failed job yields its place."""
    client = review_store.client()
    now = datetime.now(timezone.utc)
    due = (
        client.collection(COLLECTION)
        .where(filter=firestore.FieldFilter('review_due_at', '<=', now))
        .order_by('review_due_at')
        .limit(limit)
    )
    completed = 0
    started = time.monotonic()
    for snapshot in list(due.stream(timeout=3, retry=None)):
        if time.monotonic() - started >= budget_seconds:
            break
        version = client.write_option(last_update_time=snapshot.update_time)
        try:
            try:
                _erase(snapshot, client)
            except Exception as error:
                held = isinstance(error, legal_holds.LegalHoldActive)
                delay = timedelta(hours=1) if held else timedelta(minutes=5)
                logger.warning('event=review_item_erasure outcome=deferred error=%s', type(error).__name__)
                snapshot.reference.update({'review_due_at': now + delay}, option=version, timeout=3, retry=None)
            else:
                snapshot.reference.delete(option=version, timeout=3, retry=None)
                completed += 1
        except (FailedPrecondition, NotFound):
            continue
    return completed
