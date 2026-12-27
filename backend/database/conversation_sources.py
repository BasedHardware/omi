"""Check explicit conversation references on bounded pages of derived records."""

import json
import logging
import re
import time
from collections.abc import Iterable, Mapping
from datetime import datetime
from itertools import chain
from typing import TYPE_CHECKING, TypeVar

from database.conversation_markers import (
    BATCH_READ_SECONDS,
    ConversationMarkersUnavailable,
    deleted_ids,
    has_markers,
    has_untrusted,
)
from database.firestore_retry import FIRESTORE_NO_RETRY
from models.pre_pairing_quarantine import QUARANTINE_FIELD, is_pre_pairing_quarantined
from utils.other.list_budget import ListReadBudget

if TYPE_CHECKING:
    from database.live_sources import Source

logger = logging.getLogger(__name__)
T = TypeVar('T')
CHECK_SECONDS = 4.0
# One check for a new answer looks at this many conversations, those of the newest answers first, and reads at
# most this many documents. What it did not reach is left out.
CHECK_SOURCES = 50
CHECK_READS = 150

# A stored tool call keeps its input and output as text that can be cut anywhere, so it cannot be parsed.
_TOOL_IDS = re.compile(
    r'(?:source|conversation)_?ids?[\\"\s:\[]+([^\\"/\s,\]}]+)|\b([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b', re.I
)
# The ids it says are a source: one, or a list.
_TOOL_SOURCES = re.compile(r'(?:source|conversation)_?ids?[\\"\s:=]+(\[[^\]]*|[^\\"/\s,\[\]{}]+)', re.I)
_LISTED = re.compile(r'[^\\"/\s,\[\]{}]+')
# What a tool that reads conversations calls one. An id at the end of the text can be cut short.
_TOOL_CONVERSATIONS = re.compile(r'conversation_ids?[\\"\s:=]+(\[[^\]]*\]|[^\\"/\s,:=\[\]{}]+(?=[\\"\s,\]}]))', re.I)
# Before an id that only a tool call calls a source: no id has it.
_UNSURE = '/'
# The fields that name a conversation wherever they stand: cards, evidence, provenance, attachments.
_NAMES_ONE = ('conversation_id', 'conversationId', 'source_conversation_id')
_NAMES_SOME = ('memories_id', 'cited_conversation_ids')
_NAMES_BY_KIND = (
    ('kind', 'conversation', 'id'),
    ('kind', 'conversation', 'sourceId'),
    ('kind', 'capture', 'id'),
    ('source_type', 'conversation', 'source_id'),
    ('targetKind', 'conversation', 'targetId'),
    ('referenceKind', 'conversation', 'sourceID'),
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
    """More references to a conversation. The owner keeps these cards; a public read and a model's reuse check them."""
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
    # Every cited conversation; memories_id stops at the cards a client shows.
    yield from _field(memory, 'cited_conversation_ids') or ()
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


def _nodes(value):
    """Every mapping inside a stored value, however deep."""
    if isinstance(value, Mapping):
        yield value
    for item in value.values() if isinstance(value, Mapping) else value if isinstance(value, list) else ():
        yield from _nodes(item)


def _named(node):
    """The conversations that this part of an answer names. ``AnswerSources`` in Go reads the same fields."""
    yield from map(node.get, _NAMES_ONE)
    for key in _NAMES_SOME:
        yield from node[key] if isinstance(node.get(key), (list, tuple)) else ()
    linked = node.get('memories')
    yield from (_field(item, 'id') for item in (linked if isinstance(linked, (list, tuple)) else ()))
    yield from (node.get(key) for field, kind, key in _NAMES_BY_KIND if node.get(field) == kind)
    if node.get('type') == 'toolCall' and 'conversation' in str(node.get('name')).lower():
        yield from _tool_ids(node, _TOOL_CONVERSATIONS)


def _tool_ids(block, pattern):
    for text in (_field(block, 'inputDetails'), _field(block, 'output')):
        for found in pattern.findall(text) if isinstance(text, str) else ():
            yield from (key for key in _LISTED.findall(found) if key.lower() not in ('null', 'none'))


def _cited(message) -> tuple[set[str], set[str]]:
    """The conversations a stored answer names, and the ids that only a Mac tool call calls a source.

    One of the latter can also be a task. The person's own messages are their own words.
    """
    if message.get('sender') == 'human':
        return set(), set()
    nodes = [*_nodes(message), *_nodes(_metadata(message))]
    calls = (_tool_ids(node, _TOOL_SOURCES) for node in nodes if node.get('type') == 'toolCall')
    named, called = (
        {key for key in chain.from_iterable(found) if isinstance(key, str) and names_a_document(key)}
        for found in (map(_named, nodes), calls)
    )
    return named, called - named


def answer_sources(messages: Iterable[dict]) -> set[str]:
    """What these answers cite, as ``summary_can_stay`` takes it."""
    cited = [_cited(message) for message in messages]
    named = set().union(*(names for names, _ in cited))
    return named | {_UNSURE + key for key in set().union(*(called for _, called in cited)) - named}


def sources_now(
    uid: str, ids: Iterable[str], *, client, budget=None, since: datetime | None = None
) -> 'dict[str, Source]':
    """Where the words of each cited conversation are now, through every merge. Raises if that can't be read.

    All of them count as live if nothing was removed since ``since``, when they were still there, and no
    recording is set aside. That costs two reads instead of one or two for each of them.

    Without a budget only the first ``CHECK_SOURCES`` ids are looked at. One that the check did not reach
    before its documents ran out is ``unread``.
    """
    from database import live_sources
    from database.recent_removals import removed_since

    ids = list(dict.fromkeys(ids))
    if not ids:
        return {}
    looked = ids if budget else ids[:CHECK_SOURCES]
    budget = budget or ListReadBudget(deadline_monotonic=time.monotonic() + CHECK_SECONDS, max_documents=CHECK_READS)
    for _ in range(2):  # A second try within the same time.
        try:
            if since is not None and not removed_since(uid, since, client=client, budget=budget):
                if not has_untrusted(uid, client=client, budget=budget):
                    return {key: live_sources.Source(live_sources.State.live, key) for key in ids}
            marked = has_markers(uid, client=client, budget=budget)
        except ConversationMarkersUnavailable:
            continue
        found = live_sources.read(uid, looked, client=client, budget=budget, marked=marked)
        read = all(source.state is not live_sources.State.unread for source in found.values())
        if read or budget.exhaustion_reason == 'documents':
            unread = {key: live_sources.Source(live_sources.State.unread, key) for key in ids}
            return unread | found
    raise ConversationMarkersUnavailable('Conversation visibility unavailable')


def _refused(found: 'dict[str, Source]') -> set[str]:
    from database.live_sources import State

    return {key for key, source in found.items() if source.state in (State.gone, State.unread) or not source.reusable}


def _missing(found: 'dict[str, Source]') -> set[str]:
    from database.live_sources import State

    return {key for key, source in found.items() if source.state is State.missing}


def summary_can_stay(uid: str, sources: Iterable[str], *, client, budget=None) -> bool:
    """Whether a text drawn from the sources that ``kept_messages`` returned may still be used."""
    sources = set(sources)
    named = {key for key in sources if not key.startswith(_UNSURE)}
    found = sources_now(uid, {key.removeprefix(_UNSURE) for key in sources}, client=client, budget=budget)
    return not (_refused(found) | _missing(found) & named)


def _answered_since(messages: list[dict], cited) -> datetime | None:
    """Before which removals can't concern these answers: their sources were still there after it."""
    from database.recent_removals import ANSWER_MARGIN

    dates = [message.get('created_at') for message, ids in zip(messages, cited) if any(ids)]
    known = [at for at in dates if isinstance(at, datetime) and at.tzinfo]
    return min(known) - ANSWER_MARGIN if known and len(known) == len(dates) else None


def kept_messages(uid: str, messages: list[dict], *, client, budget=None) -> list[tuple[dict, set[str]]]:
    """The messages whose words may be used again, each with the sources that hold what it cites.

    After a removal, a conversation that is gone without a trace was one of those that leave no record of
    their own, so an answer that names it is left out too. An id from a tool call can be no conversation.
    """
    cited = [_cited(message) for message in messages]
    since = _answered_since(messages, cited)
    newest = sorted(zip(messages, cited), key=lambda pair: str(pair[0].get('created_at')), reverse=True)
    ids = [key for _, names in newest for key in sorted(set().union(*names))]
    found = sources_now(uid, ids, client=client, budget=budget, since=since)
    refused, missing = _refused(found), _missing(found)
    return [
        (
            message,
            {held for key in named for held in (key, found[key].id)}
            | {_UNSURE + held for key in called - missing for held in (key, found[key].id)},
        )
        for message, (named, called) in zip(messages, cited)
        if (named | called).isdisjoint(refused) and named.isdisjoint(missing)
    ]


def reusable_messages(uid: str, messages: list[dict], *, client, budget=None) -> list[dict]:
    """Leave out answers that cite a deleted or untrusted conversation when old chat feeds new text.

    The chat itself keeps them. If the deletion records can't be read, every answer
    that cites a conversation is left out. A caller with a budget gets the error instead:
    its reader pages through the chat and can ask for the same page again.
    """
    try:
        return [message for message, _ in kept_messages(uid, messages, client=client, budget=budget)]
    except ConversationMarkersUnavailable as error:
        if budget is not None:
            raise
        logger.warning(
            'event=chat_answer_reuse outcome=deletion_state_unavailable exc=%s', type(error.__cause__ or error).__name__
        )
        return [message for message in messages if not any(_cited(message))]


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
