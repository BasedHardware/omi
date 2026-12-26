"""Check only the graph citations selected for this chat answer, in answer order."""

from collections import Counter as Counts
from contextlib import suppress
from time import monotonic
from typing import Any

from prometheus_client import Counter, Histogram

from database.conversation_sources import memory_conversation_ids, names_a_document
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.memory_collections import MemoryCollections
from models.memory_state_head import trusted_memory_state_head_fields_from_state
from models.product_memory import MemoryItem
from utils.metric_collectors import reuse_or_create
from utils.observability.fallback import record_fallback

MAX_SOURCES = 100
ACCESS_TIMEOUT_SECONDS = 0.25
_LATENCY = reuse_or_create(
    Histogram,
    'omi_chat_graph_access_seconds',
    'Elapsed time for the graph access batch',
    [],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.15, 0.2, 0.25, 0.5, 1),
)
_UNVERSIONED = reuse_or_create(
    Counter, 'omi_chat_graph_unversioned_total', 'Citations checked by source without generation metadata', ['missing']
)
_REQUESTS = reuse_or_create(
    Counter, 'omi_chat_graph_access_requests_total', 'Graph traversals by distinct source count', ['sources']
)
_HIDDEN = reuse_or_create(
    Counter, 'omi_chat_graph_access_hidden_total', 'Cited memories withheld from graph answers', ['reason']
)


def _observe(size: int, hidden: Counts[str], unversioned: Counts[str]) -> None:
    bucket = next((name for end, name in ((0, '0'), (9, '1-9'), (50, '10-50'), (100, '51-100')) if size <= end), '101+')
    with suppress(Exception):
        _REQUESTS.labels(bucket).inc()
        for reason, count in hidden.items():
            _HIDDEN.labels(reason).inc(count)
        for missing, count in unversioned.items():
            _UNVERSIONED.labels(missing).inc(count)


def _read_access(uid: str, first: list[str], client: Any) -> tuple[int | None, set[str]]:
    # A single projection also covers an id equal to "head". Match full paths,
    # since BatchGet can return documents in any order.
    paths = MemoryCollections(uid=uid)
    head = paths.memory_state_head
    markers = {f'{paths.user_root}/deleted_conversations/{key}': key for key in first}
    pending = {head, *markers}
    snapshots = client.get_all(
        [client.document(path) for path in [head, *markers]],
        field_paths=['schema_version', 'uid', 'source', 'account_generation', 'head_commit_id', 'commit_sequence'],
        retry=FIRESTORE_NO_RETRY,
        timeout=ACCESS_TIMEOUT_SECONDS,
    )
    generation = None
    deleted: set[str] = set()
    for snapshot in snapshots:
        path = snapshot.reference.path
        pending.remove(path)
        if type(snapshot.exists) is not bool:
            raise ValueError('Invalid graph access result')
        if not snapshot.exists:
            continue
        if path == head:
            # Older ledger heads may have none of the canonical fields.
            # A partial or contradictory identity is not an absent head.
            state = snapshot.to_dict()
            trusted = trusted_memory_state_head_fields_from_state(state, uid=uid)
            if trusted is not None:
                generation = trusted['account_generation']
            elif 'account_generation' in state or state.get('uid', uid) != uid:
                raise ValueError('Invalid account generation')
        else:
            deleted.add(markers[path])
    if pending:
        raise ValueError('Incomplete graph access result')
    return generation, deleted


def visible_citations(uid: str, items: list[MemoryItem], *, client: Any) -> dict[str, MemoryItem] | None:
    """As in visible_records, even one removed conversation disqualifies the memory."""
    sources = {
        item.memory_id: tuple(k for k in memory_conversation_ids(item) if isinstance(k, str) and k) for item in items
    }
    keys = list(dict.fromkeys(k for refs in sources.values() for k in refs if names_a_document(k)))
    hidden: Counts[str] = Counts()
    unversioned: Counts[str] = Counts()
    try:
        if not items:
            return {}
        first = keys[:MAX_SOURCES]
        start = monotonic()
        try:
            generation, deleted = _read_access(uid, first, client)
        except Exception:
            record_fallback(
                component='knowledge_graph',
                from_mode='chat_access',
                to_mode='no_graph',
                reason='authorization_unavailable',
                outcome='degraded',
            )
            return None
        finally:
            with suppress(Exception):
                _LATENCY.observe(monotonic() - start)

        checked = set(first)
        visible: dict[str, MemoryItem] = {}
        for item in items:
            refs = sources[item.memory_id]
            versioned = 'account_generation' in item.model_fields_set
            if generation is not None and versioned and item.account_generation != generation:
                hidden['generation'] += 1
            elif not deleted.isdisjoint(refs):
                hidden['deleted'] += 1
            elif not checked.issuperset(refs):
                hidden['unchecked'] += 1
            else:
                if not versioned:
                    unversioned['item'] += 1
                if generation is None:
                    unversioned['head'] += 1
                visible[item.memory_id] = item
        return visible
    finally:
        _observe(len(keys), hidden, unversioned)
