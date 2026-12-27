"""Check explicit conversation references on bounded pages of derived records."""

import json
import re
from collections.abc import Mapping
from typing import TypeVar

from database.conversation_markers import BATCH_READ_SECONDS, ConversationMarkersUnavailable, deleted_ids
from database.firestore_retry import FIRESTORE_NO_RETRY
from models.pre_pairing_quarantine import QUARANTINE_FIELD, is_pre_pairing_quarantined

T = TypeVar('T')

# A stored tool call keeps its input and output as text that can be cut anywhere, so it cannot be parsed.
_TOOL_IDS = re.compile(
    r'(?:source|conversation)_?ids?[\\"\s:\[]+([^\\"/\s,\]}]+)|\b([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b', re.I
)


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


def _metadata(row):
    metadata = _field(row, 'metadata')
    if isinstance(metadata, str) and metadata.lstrip().startswith('{'):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return {}
    return metadata if isinstance(metadata, Mapping) else {}


def _block_containers(row):
    if not isinstance(row, Mapping):
        return
    if isinstance(row.get('content_blocks'), list):
        yield row
    metadata = _metadata(row)
    if isinstance(metadata.get('content_blocks'), list):
        yield metadata


def _public_sources(row):
    """More references to a conversation. The owner keeps these cards, so only a public read checks them."""
    for container in _block_containers(row):
        for block in container['content_blocks']:
            # Stored by the Mac app, which leaves memories_id empty.
            yield _field(block, 'conversationId')
            if _field(block, 'type') == 'citation' and _field(block, 'kind') == 'conversation':
                yield _field(block, 'sourceId')
            if _field(_field(block, 'subject'), 'kind') == 'capture':
                yield _field(_field(block, 'subject'), 'id')
            # An answer that edited a conversation stores no memories_id either, only this receipt.
            if _field(block, 'targetKind') == 'conversation':
                yield _field(block, 'targetId')
    # A conversation attached to the question (Mac), or evidence for the answer (Windows).
    metadata = _metadata(row)
    for entries in (metadata.get('resources'), _field(metadata.get('evidence'), 'references')):
        for entry in entries if isinstance(entries, list) else ():
            yield _field(entry, 'conversationId')
            if _field(entry, 'referenceKind') == 'conversation':
                yield _field(entry, 'sourceID')


def names_a_document(key: str) -> bool:
    """Firestore refuses to look up any other id, so it names no conversation."""
    refused = re.fullmatch(r'\.\.?|__.*__|.*[/\ud800-\udfff].*', key, re.S)
    return not refused and 0 < len(key.encode()) <= 1500


def deletions_carried_out(uid: str, ids: set[str], *, client=None) -> set[str]:
    """The ids whose owner deleted the conversation for good.

    An id without a record is not one of them, nor is a record that a merge wrote (its words live on in
    another conversation) or that still waits on a legal hold.
    """
    if not uid or not names_a_document(uid):
        raise ConversationMarkersUnavailable("Invalid owner")
    keys = sorted(filter(names_a_document, ids))
    deleted: set[str] = set()
    if not keys:
        return deleted
    try:
        if client is None:
            from database._client import get_firestore_client

            client = get_firestore_client()
        user = client.collection('users').document(uid)
        for start in range(0, len(keys), 100):
            markers = client.get_all(
                [user.collection('deleted_conversations').document(key) for key in keys[start : start + 100]],
                field_paths=['sync_merged_into', 'kept_by_merge', 'legal_hold_deferred'],
                timeout=BATCH_READ_SECONDS,
                retry=FIRESTORE_NO_RETRY,
            )
            candidates = []
            for doc in markers:
                if not doc.exists:
                    continue
                marker = doc.to_dict() or {}
                if any(marker.get(key) for key in ('sync_merged_into', 'kept_by_merge', 'legal_hold_deferred')):
                    continue
                candidates.append(user.collection('conversations').document(doc.id))
            # A marker alone proves intent. Until the raw row is gone or retired it still backs shared rows.
            if candidates:
                for row in client.get_all(
                    candidates,
                    field_paths=['deleted', 'sync_merged_into'],
                    timeout=BATCH_READ_SECONDS,
                    retry=FIRESTORE_NO_RETRY,
                ):
                    data = row.to_dict() or {}
                    if not row.exists or (data.get('deleted') is True and not data.get('sync_merged_into')):
                        deleted.add(row.id)
    except Exception as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    return deleted


def _tool_call_ids(row):
    """Ids a Mac tool call mentions. Some belong to a memory or a task."""
    for container in _block_containers(row):
        for block in container['content_blocks']:
            if _field(block, 'type') == 'toolCall':
                for text in (_field(block, 'inputDetails'), _field(block, 'output')):
                    if isinstance(text, str):
                        yield from (named or bare for named, bare in _TOOL_IDS.findall(text))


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


def linked_conversation_ids(*rows) -> frozenset[str]:
    return frozenset(cid for row in rows for cid in memory_conversation_ids(row) if isinstance(cid, str) and cid)


HISTORICAL_SOURCE_FIELDS = ('memory_id', 'conversation_id', 'evidence', 'data_protection_level')


def historical_memory_sources(mid: str, row: dict) -> dict:
    """Check decrypted links before the legacy API replaces a conversation id with the memory's own id."""
    if row.get('evidence') is not None and not isinstance(row['evidence'], list):
        raise ConversationMarkersUnavailable('Historical evidence unavailable')
    if row.get('memory_id') and row['memory_id'] != mid:
        return {**row, 'source_conversation_id': row['memory_id']}
    return row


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


def removed_text_risk(uid: str, ids: set[str]) -> str | None:
    """Whether text its owner blanked can survive in records made from these conversations.

    Editing a line leaves the summary, memories, tasks and recap made from it unchanged. The flag only
    narrows the read; the corrected text decides.
    """
    from database import conversations

    if not all(names_a_document(key) for key in ids):
        return 'unknown_source'
    rows = conversations.db.collection('users').document(uid).collection('conversations')
    docs = conversations.db.get_all(
        [rows.document(key) for key in ids],
        field_paths=['has_user_transcript_corrections'],
        timeout=BATCH_READ_SECONDS,
        retry=FIRESTORE_NO_RETRY,
    )
    found = {doc.id: doc.to_dict() or {} for doc in docs if doc.exists}
    if found.keys() != ids:
        return 'unknown_source'
    corrected = {key for key, row in found.items() if row.get('has_user_transcript_corrections')}
    if not corrected:
        return None
    read = conversations.get_conversations_by_id_without_photos(uid, sorted(corrected), include_discarded=True)
    if {row['id'] for row in read if row.get('transcript_segments')} != corrected:
        return 'unknown_source'
    blanked = any(not (line.get('text') or '').strip() for row in read for line in row['transcript_segments'])
    return 'blanked_line' if blanked else None


class SourceRemoved(LookupError):
    """A message refers to a conversation its owner has deleted."""


def _source_removed(uid: str, named: set[str], mentioned: set[str], *, client) -> bool:
    """Whether a conversation behind a public answer is gone, by its own marker or through a merge.

    A merge removes a source or points it at the merged conversation, and marks neither. An id a tool
    call only mentions may not be a conversation, so its missing row proves nothing.
    """
    conversations = client.collection('users').document(uid).collection('conversations')
    required, ids, seen = set(named), named | mentioned, set()
    while ids:
        if deleted_ids(uid, ids, client=client):
            return True
        seen |= ids
        merged_into = set()
        refs = [conversations.document(key) for key in ids]
        rows = client.get_all(
            refs,
            field_paths=['deleted', 'sync_merged_into', QUARANTINE_FIELD, 'home_hidden_reason'],
            timeout=BATCH_READ_SECONDS,
            retry=FIRESTORE_NO_RETRY,
        )
        for doc in rows:
            row = (doc.to_dict() if doc.exists else None) or {}
            if row.get('sync_merged_into'):
                merged_into.add(row['sync_merged_into'])
            elif row.get('deleted') or is_pre_pairing_quarantined(row) or (not doc.exists and doc.id in required):
                return True
        required |= merged_into
        ids = merged_into - seen
    return False


def shared_summary_source_gone(uid: str, row: dict, *, client) -> bool:
    """A recap mixes every source in its text, so one that is gone closes the public link."""
    named = {key for key in _summary_sources(row) if isinstance(key, str) and names_a_document(key)}
    return _source_removed(uid, named, set(), client=client)


def filter_chat_sources(uid: str, messages: list[dict], *, client, public: bool = False, budget=None) -> set[str]:
    """Preserve the answer while removing unavailable supplemental references."""
    ids = {key for msg in messages for key in memory_conversation_ids(msg) if isinstance(key, str) and key}
    removed: set[str] = set()
    if public:
        ids.update(key for msg in messages for key in _public_sources(msg) if isinstance(key, str))
        named = {key for key in ids if names_a_document(key)}
        mentioned = {key for msg in messages for key in _tool_call_ids(msg) if names_a_document(key)}
        if _source_removed(uid, named, mentioned, client=client):
            # The text can quote the source, so removing the reference is not enough for a stranger.
            raise SourceRemoved()
    elif ids:
        removed = deleted_ids(uid, ids, client=client, budget=budget)
    hydrate = set()
    for msg in messages:
        if 'memories_id' in msg:
            msg['memories_id'] = [key for key in msg['memories_id'] or () if key not in removed]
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
