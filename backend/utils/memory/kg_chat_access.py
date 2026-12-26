"""Check only the graph citations selected for this chat answer, in answer order."""

from collections import Counter as Counts
from contextlib import suppress
from typing import Any

from prometheus_client import Counter

from database.conversation_sources import memory_conversation_ids, names_a_document
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.memory_collections import MemoryCollections
from models.memory_state_head import trusted_memory_state_head_fields_from_state
from models.product_memory import MemoryItem
from utils.metric_collectors import reuse_or_create
from utils.observability.fallback import record_fallback

MAX_SOURCES = 100
ACCESS_TIMEOUT_SECONDS = 0.045
_REQUESTS = reuse_or_create(
    Counter, 'omi_chat_graph_access_requests_total', 'Graph traversals by distinct source count', ['sources']
)
_HIDDEN = reuse_or_create(
    Counter, 'omi_chat_graph_access_hidden_total', 'Cited memories withheld from graph answers', ['reason']
)


def _observe(size: int, hidden: Counts[str]) -> None:
    bucket = next((name for end, name in ((0, '0'), (9, '1-9'), (50, '10-50'), (100, '51-100')) if size <= end), '101+')
    with suppress(Exception):
        _REQUESTS.labels(bucket).inc()
        for reason, count in hidden.items():
            _HIDDEN.labels(reason).inc(count)


def _read_access(uid: str, first: list[str], client: Any) -> tuple[int, set[str]]:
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
            trusted = trusted_memory_state_head_fields_from_state(snapshot.to_dict(), uid=uid)
            if trusted is not None:
                generation = trusted['account_generation']
        else:
            deleted.add(markers[path])
    if pending or generation is None:
        raise ValueError('Incomplete graph access result')
    return generation, deleted


def visible_citations(uid: str, items: list[MemoryItem], *, client: Any) -> dict[str, MemoryItem] | None:
    """As in visible_records, even one removed conversation disqualifies the memory."""
    sources = {
        item.memory_id: tuple(k for k in memory_conversation_ids(item) if isinstance(k, str) and k) for item in items
    }
    keys = list(dict.fromkeys(k for refs in sources.values() for k in refs if names_a_document(k)))
    hidden: Counts[str] = Counts()
    try:
        if not items:
            return {}
        first = keys[:MAX_SOURCES]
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

        checked = set(first)
        visible: dict[str, MemoryItem] = {}
        for item in items:
            refs = sources[item.memory_id]
            if 'account_generation' not in item.model_fields_set or item.account_generation != generation:
                hidden['generation'] += 1
            elif not deleted.isdisjoint(refs):
                hidden['deleted'] += 1
            elif not checked.issuperset(refs):
                hidden['unchecked'] += 1
            else:
                visible[item.memory_id] = item
        return visible
    finally:
        _observe(len(keys), hidden)
