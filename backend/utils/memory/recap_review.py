"""Refresh stored recap learning references without reviving retired memories.

A recap is a snapshot, not memory authority. Resolve explicit successor links
before rendering controls, and show the successor's text along with its id.
Source replacement receipts can resolve several old rows to one replacement;
a set of several newly extracted facts is not a per-fact successor.
"""

import logging
import os
import time
from concurrent.futures import FIRST_COMPLETED, Future, wait
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, TypeGuard

from fastapi import HTTPException
from google.cloud.firestore_v1 import FieldFilter
from prometheus_client import Counter

from database import memories as memories_db
from database._client import get_firestore_client
from database.conversation_markers import ConversationMarkersUnavailable, has_markers
from database.conversation_sources import HISTORICAL_SOURCE_FIELDS, historical_memory_sources, visible_records
from database.memory_collections import MemoryCollections
from models.daily_summary import DailySummaryResponse
from models.daily_summary_payload import LearnedMemoryRef
from models.memories import MemoryDB
from models.product_memory import MemoryItem
from utils.executors import db_executor
from utils.memory.canonical_memory_adapter import memory_item_to_memorydb
from utils.memory.memory_service import MemoryService
from utils.metric_collectors import reuse_or_create
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

_CARDS = reuse_or_create(
    Counter, 'omi_recap_learning_cards_total', 'Recaps by learning-card presence before and after refresh', ['state']
)

MAX_SUCCESSOR_HOPS = 12
MAX_RESPONSE_READ_SECONDS = 5
MAX_CONCURRENT_RESOLUTIONS = 4
MAX_RESPONSE_REFERENCES = 300  # 100 recaps with up to three learning cards each.
SUCCESSOR_FIELDS = (
    'canonical_memory_id',
    'superseded_by',
    'merged_into',
    'replaced_by',
    'replacement_memory_id',
)
_METADATA_FIELDS = ('uid', 'id', 'status', 'source_state', *SUCCESSOR_FIELDS, *HISTORICAL_SOURCE_FIELDS)


def _valid_id(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip() and '/' not in value


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Recap learning reference read budget exhausted')
    return remaining


def _source_successor(
    uid: str, memory_id: str, *, client: Any, deadline: float | None = None
) -> tuple[str | None, bool]:
    """Return a unique committed replacement and positive retirement evidence."""
    deadline = deadline if deadline is not None else time.monotonic() + MAX_RESPONSE_READ_SECONDS
    collection = client.collection('users').document(uid).collection('memory_source_replacements')
    rows = list(
        collection.where(filter=FieldFilter('retracted_memory_ids', 'array_contains', memory_id))
        .limit(2)
        .stream(timeout=_remaining(deadline), retry=None)
    )
    if len(rows) != 1:
        return None, False
    receipt = rows[0].to_dict() or {}
    retracted = receipt.get('retracted_memory_ids')
    if receipt.get('uid') != uid or not isinstance(retracted, list) or memory_id not in retracted:
        return None, False
    targets = receipt.get('committed_memory_ids')
    if not isinstance(targets, list):
        return None, False
    if len(targets) != 1 or not _valid_id(targets[0]):
        return None, True
    return targets[0], True


@dataclass(frozen=True)
class _CanonicalBatch:
    client: Any
    rows: dict[str, Any] = field(default_factory=dict)
    direct: dict[str, MemoryDB | None] = field(default_factory=dict)


def _canonical_batch(uid: str, memory_ids: list[str], client: Any, deadline: float) -> _CanonicalBatch:
    """One direct-live read round, independent of page size (at most 300 ids).

    Keep payloads local to the read workers; no worker receives recap objects.
    Firestore get_all is unordered, so snapshot identity is mandatory.
    """
    _remaining(deadline)
    client = client if client is not None else get_firestore_client()
    root = MemoryCollections(uid=uid).memory_items
    refs = [client.document(f'{root}/{mid}') for mid in memory_ids if _valid_id(mid)]
    if not refs:
        return _CanonicalBatch(client)
    rows = {}
    direct = {}
    for snapshot in client.get_all(refs, timeout=_remaining(deadline), retry=None):
        _remaining(deadline)
        mid = snapshot.id
        if mid not in memory_ids:
            raise ValueError('Unexpected canonical document identity')
        rows[mid] = snapshot.to_dict() if snapshot.exists else None
    candidates = [row for row in rows.values() if row]
    visible = {id(row) for row in visible_records(uid, candidates, client=client)}
    for mid, raw in rows.items():
        if raw and id(raw) not in visible:
            direct[mid] = None
            continue
        if (
            raw
            and raw.get('status') == 'active'
            and not any(raw.get(key) and raw[key] != mid for key in SUCCESSOR_FIELDS)
        ):
            try:
                direct[mid] = _project_active(uid, mid, raw)
            except Exception:
                # Bad payload/identity is unresolved, never deletion evidence.
                pass
    return _CanonicalBatch(client, rows, direct)


def _project_active(uid: str, mid: str, raw: dict[str, Any]) -> MemoryDB | None:
    # Same validation/projection as MemoryService.fetch's canonical branch.
    item = MemoryItem.model_validate(raw)
    if item.uid != uid or item.memory_id != mid:
        raise ValueError('Unverified canonical identity')
    return _reviewable(memory_item_to_memorydb(item), uid, mid, raw)


def _reviewable(memory: MemoryDB, uid: str, mid: str, raw: dict[str, Any] | None) -> MemoryDB | None:
    if memory.uid != uid or memory.id != mid:
        raise ValueError('Unverified hydrated identity')
    if (
        memory.invalid_at is not None
        or memory.user_review is False
        or (raw and raw.get('source_state') in {'tombstoned', 'purged'})
    ):
        return None
    if memory.is_locked or memory.superseded_by or not memory.content.strip():
        raise ValueError('Unverified live feedback target')
    return memory


class _Resolver:
    def __init__(self, uid: str, client: Any, canonical: dict[str, Any], deadline: float) -> None:
        self.uid = uid
        self.client = client
        self.canonical = canonical
        self.deadline = deadline

    def resolve(self, memory_id: str) -> MemoryDB | None:
        seen: set[str] = set()
        current = memory_id
        retired = False
        for _ in range(MAX_SUCCESSOR_HOPS):
            _remaining(self.deadline)
            if not _valid_id(current):
                raise ValueError('Unverified memory identity')
            if current in seen:
                if retired:
                    return None
                raise ValueError('Unverified successor cycle')
            seen.add(current)
            collections = MemoryCollections(uid=self.uid)
            raw = None
            canonical = False
            historical = False
            for collection in (
                collections.memory_items,
                f'{collections.user_root}/memories',
                collections.memory_historical_overrides,
            ):
                if collection == collections.memory_items and current in self.canonical:
                    raw = self.canonical[current]
                else:
                    snapshot = self.client.document(f'{collection}/{current}').get(
                        field_paths=None if collection == collections.memory_items else _METADATA_FIELDS,
                        timeout=_remaining(self.deadline),
                        retry=None,
                    )
                    raw = snapshot.to_dict() if snapshot.exists else None
                if raw is not None:
                    historical = collection == f'{collections.user_root}/memories'
                    if historical:
                        raw = historical_memory_sources(
                            current, memories_db.prepare_memory_for_read(raw, self.uid) or {}
                        )
                    # The direct batch checked the root. Check each newly followed link before projection.
                    checked_root = (
                        current == memory_id and current in self.canonical and collection == collections.memory_items
                    )
                    if not checked_root and not visible_records(self.uid, [raw], client=self.client):
                        return None
                    # Legacy documents may omit uid/id; canonical rows may not.
                    identity = raw.get('id', current) if historical else raw.get('memory_id', raw.get('id', current))
                    if raw.get('uid', self.uid) != self.uid or identity != current:
                        raise ValueError('Unverified memory identity')
                    canonical = collection == collections.memory_items
                    if canonical and (raw.get('uid') != self.uid or raw.get('memory_id') != current):
                        raise ValueError('Unverified canonical identity')
                    retired = retired or raw.get('status') in {'superseded', 'hidden', 'tombstoned'}
                    break
            targets: set[str] = set()
            for key in SUCCESSOR_FIELDS:
                target = raw.get(key) if raw else None
                if target:
                    if not _valid_id(target):
                        raise ValueError('Unverified successor identity')
                    if target != current:
                        targets.add(target)
            if len(targets) > 1:
                if retired:
                    return None
                raise ValueError('Ambiguous live identity')
            if targets:
                current = targets.pop()
                continue
            result = None
            try:
                if canonical and raw and raw.get('status') == 'active':
                    # Exactly the active-row validation/projection used by
                    # MemoryService.fetch, without repeating its point read.
                    return _project_active(self.uid, current, raw)
                elif historical:
                    # Still use universal suppression/decryption/lock authority.
                    # The coordinator deadline also bounds this unbudgeted fetch.
                    _remaining(self.deadline)
                    result = MemoryService(db_client=self.client).fetch(self.uid, current)
            except HTTPException as exc:
                if exc.status_code not in {402, 404}:
                    raise
                # Missing/locked is not proof of retirement. Preserve the card
                # unless metadata or a committed receipt positively retires it.
            _remaining(self.deadline)
            if result is None:
                successor, source_retired = _source_successor(
                    self.uid, current, client=self.client, deadline=self.deadline
                )
                retired = retired or source_retired
                if successor is not None:
                    current = successor
                    continue
            if result is not None:
                return _reviewable(result, self.uid, current, raw)
            if retired:
                return None
            raise ValueError('No retirement evidence')
        # A hop cap is resolution exhaustion, never proof of no live successor.
        raise TimeoutError('Recap learning reference hop budget exhausted')


def _resolve_one(uid: str, mid: str, client: Any, canonical: dict[str, Any], deadline: float) -> MemoryDB | None:
    # Leaf read only. Each worker owns its resolver; late completion can neither
    # write storage nor mutate the response or the coordinator's result map.
    return _Resolver(uid, client, canonical, deadline).resolve(mid)


def _read_results(uid: str, memory_ids: list[str], client: Any, deadline: float) -> dict[str, MemoryDB | None]:
    results: dict[str, MemoryDB | None] = {}
    pending: dict[Future, str] = {}
    batch = None
    try:
        batch = db_executor.submit(_canonical_batch, uid, memory_ids, client, deadline)
        read = batch.result(timeout=_remaining(deadline))
        client, canonical = read.client, read.rows
        results.update(read.direct)
        remaining = iter(mid for mid in memory_ids if mid not in results)
        while True:
            while len(pending) < MAX_CONCURRENT_RESOLUTIONS:
                mid = next(remaining, None)
                if mid is None:
                    break
                _remaining(deadline)
                future = db_executor.submit(_resolve_one, uid, mid, client, canonical, deadline)
                pending[future] = mid
            if not pending:
                break
            done, _ = wait(pending, timeout=_remaining(deadline), return_when=FIRST_COMPLETED)
            if not done:
                break
            for future in done:
                mid = pending.pop(future)
                try:
                    results[mid] = future.result()
                except ConversationMarkersUnavailable:
                    raise
                except Exception:
                    # The caller checks whether a stored snapshot is still safe.
                    pass
    except ConversationMarkersUnavailable:
        raise
    except Exception:
        # Unfinished refs remain unresolved on a batch failure or the wall deadline.
        pass
    finally:
        if batch is not None:
            batch.cancel()
        for future in pending:
            future.cancel()
    return results


def refresh_recap_learning_refs(
    uid: str, summaries: list[DailySummaryResponse], *, firestore_client: Any = None
) -> list[DailySummaryResponse]:
    """Read-only response projection shared by recap list, search and detail.

    The kill switch is on by default. No collection-wide memory scan, write,
    materialization, or model call is made. Memoization lasts one response only.
    """
    refreshed = _refresh_cards(uid, summaries, firestore_client)
    with suppress(Exception):
        before = sum(not row.memories_learned for row in summaries)
        after = sum(not row.memories_learned for row in refreshed)
        _CARDS.labels('already_empty').inc(before)
        _CARDS.labels('became_empty').inc(after - before)
        _CARDS.labels('retained').inc(len(refreshed) - after)
    return refreshed


def _refresh_cards(
    uid: str, summaries: list[DailySummaryResponse], firestore_client: Any
) -> list[DailySummaryResponse]:
    if not any(summary.memories_learned for summary in summaries):
        return summaries
    client = firestore_client if firestore_client is not None else get_firestore_client()
    memory_ids = list(dict.fromkeys(ref.memory_id for summary in summaries for ref in summary.memories_learned))
    try:
        if os.getenv('DAILY_RECAP_LEARNING_REFS_ENABLED', 'true').lower() in {'false', '0', 'off'}:
            if not has_markers(uid, client=client):
                return summaries
        deadline = time.monotonic() + MAX_RESPONSE_READ_SECONDS
        results = _read_results(uid, memory_ids[:MAX_RESPONSE_REFERENCES], client, deadline)
        # A timeout can interrupt a marker check. Stored cards carry no evidence of their own.
        keep_unresolved = len(results) < len(memory_ids) and not has_markers(uid, client=client)
    except ConversationMarkersUnavailable:
        # A recap can still be opened without any of its stored learning cards.
        results = {}
        keep_unresolved = False
    refreshed = []
    for summary in summaries:
        items: list[LearnedMemoryRef] = []
        used: set[str] = set()
        for ref in summary.memories_learned:
            if ref.memory_id not in results:
                if keep_unresolved:
                    items.append(ref)
                continue
            memory = results[ref.memory_id]
            if memory is None or memory.id in used:
                continue
            used.add(memory.id)
            items.append(
                LearnedMemoryRef(
                    memory_id=memory.id,
                    content=memory.content,
                    category=memory.category.value,
                    captured_at=memory.created_at,
                )
            )
        # Stored counts may include more than the displayed cards.
        delta = len(items) - len(summary.memories_learned)
        updates: dict[str, Any] = {'memories_learned': items}
        stored_count = (summary.model_extra or {}).get('memories_learned_count')
        if delta and isinstance(stored_count, int):
            updates['memories_learned_count'] = max(0, stored_count + delta)
        updated = summary.model_copy(update=updates)
        if delta and updated.stats is not None and updated.stats.memories_learned_count is not None:
            updated.stats = updated.stats.model_copy(
                update={'memories_learned_count': max(0, updated.stats.memories_learned_count + delta)}
            )
        refreshed.append(updated)
    if len(results) < len(memory_ids):
        record_fallback(
            component='daily_summary',
            from_mode='stored_learning_refs',
            to_mode='verified_learning_refs',
            reason='other',
            outcome='degraded',
            log=logger,
        )
    return refreshed
