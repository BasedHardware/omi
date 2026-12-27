"""Check explicit conversation references on bounded pages of derived records."""

import json
import re
from collections.abc import Mapping
from types import NoneType
from typing import TypeVar

from database.conversation_markers import BATCH_READ_SECONDS, ConversationMarkersUnavailable, deleted_ids
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.public_sources import any_hidden, names_a_document

T = TypeVar('T')
# The conversations behind the earlier recaps a recap was written from.
EARLIER_RECAP_REFS = 'earlier_recap_refs'
# The lists of a recap, and where an entry of each names its conversations.
SUMMARY_SOURCE_FIELDS = {
    'conversation_refs': 'id',
    'highlights': 'conversation_ids',
    'action_items': 'source_conversation_id',
    'unresolved_questions': 'conversation_id',
    'decisions_made': 'conversation_id',
    'knowledge_nuggets': 'conversation_id',
    'locations': 'conversation_id',
}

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


def earlier_recap_ids(row) -> list:
    """The ids in a list of ``{'id': <document id>}``. Anything else in the field gives None."""
    refs = row.get(EARLIER_RECAP_REFS)
    if refs is None:
        return []
    if not isinstance(refs, list):
        return [None]
    return [ref.get('id') if isinstance(ref, Mapping) else None for ref in refs]


def earlier_recaps_readable(row) -> bool:
    return all(isinstance(key, str) and names_a_document(key) for key in earlier_recap_ids(row))


def summary_sources(row):
    """What the lists of a recap name, in whatever shape it was stored."""
    for field, name in SUMMARY_SOURCE_FIELDS.items():
        entries = row.get(field)
        for entry in entries if isinstance(entries, list) else ():
            value = entry.get(name) if isinstance(entry, Mapping) else None
            yield from value if isinstance(value, list) else [value]


def summary_sources_readable(row) -> bool:
    """Whether a recap says for sure which conversations its entries came from. An entry may name none.

    The Go link check has the same rule (sourcesReadable, recap_sources.go).
    """
    for field, name in SUMMARY_SOURCE_FIELDS.items():
        entries = row.get(field)
        if not isinstance(entries, (list, NoneType)):
            return False
        for entry in entries or ():
            if not isinstance(entry, Mapping):
                return False
            value = entry.get(name)
            if isinstance(value, list) != (field == 'highlights') and value is not None:
                return False
            named = value if isinstance(value, list) else [value]
            if field == 'conversation_refs' and not value:
                return False
            if not all(key in (None, '') or isinstance(key, str) and names_a_document(key) for key in named):
                return False
    return True


def visible_records(uid: str, rows: list[T], *, client, budget=None, summaries: bool = False) -> list[T]:
    """Keep unlinked rows. Suppress only records with a known removed source."""
    sources = summary_sources if summaries else memory_conversation_ids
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


def shared_summary_source_gone(uid: str, row: dict, *, client, known: dict | None = None) -> bool:
    """A recap mixes every source in its text, so one that is gone or untrusted closes the public link.

    ``known`` keeps what was read, as for ``any_hidden``.
    """
    # Only the link asks for these. For its owner a recap goes with the conversations it names itself.
    if not earlier_recaps_readable(row):
        raise ConversationMarkersUnavailable('Conversation visibility unavailable')
    if not summary_sources_readable(row):
        return True
    named = {key for key in summary_sources(row) if key}
    return any_hidden(uid, named | set(earlier_recap_ids(row)), set(), client=client, known=known)


def filter_chat_sources(uid: str, messages: list[dict], *, client, public: bool = False, budget=None) -> set[str]:
    """Preserve the answer while removing unavailable supplemental references."""
    ids = {key for msg in messages for key in memory_conversation_ids(msg) if isinstance(key, str) and key}
    removed: set[str] = set()
    if public:
        ids.update(key for msg in messages for key in _public_sources(msg) if isinstance(key, str))
        named = {key for key in ids if names_a_document(key)}
        mentioned = {key for msg in messages for key in _tool_call_ids(msg) if names_a_document(key)}
        if any_hidden(uid, named, mentioned, client=client):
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
