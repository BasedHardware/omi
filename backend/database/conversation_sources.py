"""Check explicit conversation references on bounded pages of derived records."""

import json
from collections.abc import Mapping
from typing import TypeVar

from database.conversation_markers import deleted_ids

T = TypeVar('T')


def _field(row, name):
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def _evidence_sources(row):
    yield _field(row, 'conversation_id')
    if _field(row, 'source_type') == 'conversation':
        yield _field(row, 'source_id')


def _block_source(block):
    if _field(block, 'type') == 'itemLink' and _field(block, 'kind') == 'conversation':
        return _field(block, 'id')
    if _field(block, 'type') in ('captureLink', 'conversationLink'):
        return _field(block, 'conversation_id')
    return None


def _block_containers(row):
    if not isinstance(row, Mapping):
        return
    if isinstance(row.get('content_blocks'), list):
        yield row
    metadata = row.get('metadata')
    if isinstance(metadata, str) and metadata.lstrip().startswith('{'):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return
    if isinstance(metadata, Mapping) and isinstance(metadata.get('content_blocks'), list):
        yield metadata


def memory_conversation_ids(row):
    memory = getattr(row, 'memory', row)
    yield _field(memory, 'source_conversation_id')
    for container in _block_containers(memory):
        for block in container['content_blocks']:
            yield _block_source(block)
    for linked_memory in _field(memory, 'memories') or ():
        yield _field(linked_memory, 'id')
    # Legacy chat uses memories_id for references to conversation documents.
    linked = _field(memory, 'memories_id')
    if isinstance(linked, (list, tuple)):
        yield from linked
    for source in _field(memory, 'provenance') or ():
        if _field(source, 'kind') == 'conversation':
            yield _field(source, 'id')
    for item in (memory, _field(memory, 'candidate')):
        if item is None:
            continue
        yield from _evidence_sources(item)
        for key in ('evidence', 'evidence_set'):
            entries = _field(item, key) or ()
            if isinstance(entries, Mapping):
                yield from _evidence_sources(entries)
                entries = entries.get('references') or ()
            for evidence in entries:
                yield from _evidence_sources(evidence)


def _summary_sources(row):
    for field in (
        'conversation_refs',
        'highlights',
        'action_items',
        'unresolved_questions',
        'decisions_made',
        'knowledge_nuggets',
        'locations',
    ):
        for item in row.get(field) or ():
            if not isinstance(item, Mapping):
                continue
            if field == 'conversation_refs':
                yield item.get('id')
            elif field == 'highlights':
                values = item.get('conversation_ids')
                if isinstance(values, list):
                    yield from values
            elif field == 'action_items':
                yield item.get('source_conversation_id')
            else:
                yield item.get('conversation_id')


def visible_records(uid: str, rows: list[T], *, client, budget=None, summaries: bool = False) -> list[T]:
    """Keep unlinked rows. Suppress only records with a known removed source."""
    sources = _summary_sources if summaries else memory_conversation_ids
    refs = [{cid for cid in sources(row) if isinstance(cid, str) and cid} for row in rows]
    ids = set().union(*refs)
    if not ids:
        return rows
    removed = deleted_ids(uid, ids, client=client, budget=budget)
    return [row for row, linked in zip(rows, refs) if linked.isdisjoint(removed)]


class SourceRemoved(LookupError):
    """A message refers to a conversation its owner has deleted."""


def filter_chat_sources(uid: str, messages: list[dict], *, client, public: bool = False) -> set[str]:
    """Preserve the answer while removing unavailable supplemental references."""
    ids = {key for msg in messages for key in memory_conversation_ids(msg) if isinstance(key, str) and key}
    removed = deleted_ids(uid, ids, client=client) if ids else set()
    if removed and public:
        # The text can quote the source, so removing the reference is not enough for a stranger.
        raise SourceRemoved()
    hydrate = set()
    for msg in messages:
        if 'memories_id' in msg:
            msg['memories_id'] = [key for key in msg['memories_id'] if key not in removed]
            hydrate.update(msg['memories_id'])
        if 'memories' in msg and removed:
            msg['memories'] = [item for item in msg['memories'] if _field(item, 'id') not in removed]
        if removed:
            for container in _block_containers(msg):
                blocks = container['content_blocks']
                kept = [block for block in blocks if _block_source(block) not in removed]
                if len(kept) == len(blocks):
                    continue
                if container is msg:
                    msg['content_blocks'] = kept
                else:
                    updated = {**container, 'content_blocks': kept}
                    msg['metadata'] = json.dumps(updated) if isinstance(msg['metadata'], str) else updated
        envelope = msg.get('evidence')
        if isinstance(envelope, dict) and isinstance(envelope.get('references'), list) and removed:
            refs = [ref for ref in envelope['references'] if _field(ref, 'conversation_id') not in removed]
            msg['evidence'] = {**envelope, 'references': refs}
    return hydrate
