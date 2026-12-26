"""What the owner still sees of a daily recap after one of its conversations was deleted.

Reads only: the stored recap is never changed here.
"""

import logging
from collections.abc import Callable, Mapping
from types import SimpleNamespace
from typing import NamedTuple, TypeVar

from google.cloud.firestore_v1 import FieldFilter

from database.conversation_markers import BATCH_READ_SECONDS, ConversationMarkersUnavailable, deleted_ids, has_markers
from database.conversation_sources import (
    EARLIER_RECAP_REFS,
    memory_conversation_ids,
    names_a_document,
    summary_sources,
)
from database.firestore_retry import FIRESTORE_NO_RETRY
from models import daily_summary as recap_models
from utils.observability.fallback import record_fallback
from utils.other.list_budget import LIST_READ_MIN_RPC_SECONDS, ListReadBudgetExhausted

logger = logging.getLogger(__name__)
T = TypeVar('T')
# A merge by hand removes its sources. The conversation it makes lists them, and those they were made of.
MERGED_BY_HAND = 'external_data.merge_metadata.source_conversation_ids'
MERGED_EARLIER = 'external_data.merge_metadata.earlier_source_ids'
# Once that conversation is deleted, its marker lists them.
MARKED_WITH = 'merged_source_ids'
# The merge's own job names the result too, for 90 days. It covers deletions from before markers had the list.
_JOB_FIELDS = ['uid', 'kind', 'phase', 'status', 'merge_target_id', 'conversation_ids']
_MOST_JOBS = 300
# As in the Go readers (maxMergeHops). What lies further away counts as gone.
_MERGE_HOPS = 16

# The entries of a recap and where each names its conversations. The first five hold its text.
_TEXT = {
    'highlights': 'conversation_ids',
    'action_items': 'source_conversation_id',
    'unresolved_questions': 'conversation_id',
    'decisions_made': 'conversation_id',
    'knowledge_nuggets': 'conversation_id',
}
_ENTRIES = {**_TEXT, 'locations': 'conversation_id', 'conversation_refs': 'id'}
# What may stay of an entry, and which of it is text a person can read.
_FIELDS = {
    'highlights': (recap_models.DailySummaryTopicHighlight, ('topic', 'summary')),
    'action_items': (recap_models.DailySummaryActionItem, ('description',)),
    'unresolved_questions': (recap_models.DailySummaryUnresolvedQuestion, ('question',)),
    'decisions_made': (recap_models.DailySummaryDecisionMade, ('decision',)),
    'knowledge_nuggets': (recap_models.DailySummaryKnowledgeNugget, ('insight',)),
    'locations': (recap_models.DailySummaryLocationPin, ()),
    'conversation_refs': (recap_models.DailySummaryConversationRef, ()),
}
# All else that may stay. A field this does not name is left out, so a new one cannot repeat a gone source.
_ABOUT_THE_RECAP = (
    'id',
    'date',
    'created_at',
    'generated_at',
    'regenerated_at',
    'status',
    'visibility',
    'notification_delivery_completed',
    'read_contract_version',
    'action_items_coverage',
    'coverage_basis',
    'window_start',
    'window_end',
    'window_basis',
    'covers_until',
)


class Sources(NamedTuple):
    """What is known about the conversations behind a recap."""

    deleted: set[str]  # by the owner, on record
    missing: set[str]  # not stored, and nothing says why
    complete: bool  # False: a read failed, so ``deleted`` holds only those with a marker of their own


def _twice(read: Callable[[float], T], limit: Callable[[], float]) -> T:
    """One retry. A check that could not finish raises, so it never passes for an answer."""
    for attempt in range(2):
        try:
            return read(limit())
        except Exception as exc:
            if attempt or isinstance(exc, ListReadBudgetExhausted):
                raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    raise AssertionError('unreachable')


class _Reads:
    """Reads that follow merges. They take at most half of what a page has left, so they never cost the page."""

    def __init__(self, client, budget):
        self.client, self.budget = client, budget
        self.until = budget.remaining_seconds / 2 if budget is not None else 0
        self.documents = budget.remaining_documents // 2 if budget is not None else 0

    def __call__(self, documents: int, read: Callable[[float], T]) -> T:
        def limit():
            if self.budget is None:
                return BATCH_READ_SECONDS
            left = self.budget.remaining_seconds - self.until
            if left < LIST_READ_MIN_RPC_SECONDS or self.documents < documents:
                raise ListReadBudgetExhausted('source check')
            self.documents -= documents
            self.budget.charge(documents)
            return min(BATCH_READ_SECONDS, left)

        return _twice(read, limit)


def _stored_rows(reads: _Reads, collection, ids: set[str]) -> dict[str, dict | None]:
    """The merge and deletion fields of each document, None if it is not stored."""
    keys, rows = sorted(ids), {}
    for start in range(0, len(keys), 100):
        batch = keys[start : start + 100]

        def read(timeout):
            refs = [collection.document(key) for key in batch]
            fields = ['deleted', 'sync_merged_into']
            docs = reads.client.get_all(refs, field_paths=fields, timeout=timeout, retry=FIRESTORE_NO_RETRY)
            found = {doc.id: (doc.to_dict() or {}) if doc.exists else None for doc in docs}
            if found.keys() != set(batch):
                raise ConversationMarkersUnavailable('Conversation visibility unavailable')
            return found

        rows.update(reads(len(batch), read))
    return rows


def _listed_by(reads: _Reads, collection, field: str, ids: set[str], *, fields: list[str]) -> list:
    """The documents whose list ``field`` names one of these conversations."""
    keys, found = sorted(ids), []
    for start in range(0, len(keys), 30):
        query = collection.where(filter=FieldFilter(field, 'array_contains_any', keys[start : start + 30]))
        query = query.select(fields).limit(_MOST_JOBS)
        docs = reads(30, lambda timeout: list(query.stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)))
        if len(docs) == _MOST_JOBS:
            raise ConversationMarkersUnavailable('Too many merges to follow')
        found += docs
    return found


def _merged_away(reads: _Reads, uid: str, ids: set[str]) -> dict[str, set[str]]:
    """The conversations that took over the words of these removed ones."""
    user = reads.client.collection('users').document(uid)
    holders: dict[str, set[str]] = {}
    for name, field in (
        ('conversations', MERGED_BY_HAND),
        ('conversations', MERGED_EARLIER),
        ('deleted_conversations', MARKED_WITH),
    ):
        left = ids - holders.keys()
        for doc in _listed_by(reads, user.collection(name), field, left, fields=[field]):
            for source in left.intersection(doc.get(field)) - {doc.id}:
                holders.setdefault(source, set()).add(doc.id)
    left = ids - holders.keys()
    jobs = reads.client.collection('conversation_finalization_jobs')
    for doc in _listed_by(reads, jobs, 'conversation_ids', left, fields=_JOB_FIELDS):
        job = doc.to_dict()
        into = job.get('merge_target_id')
        ended = job.get('status') == 'completed' or job.get('phase') == 'source_cleanup'
        if (
            job.get('uid') == uid
            and job.get('kind') == 'conversation_merge'
            and job.get('phase') != 'rolled_back'
            and ended
            and isinstance(into, str)
            and names_a_document(into)
        ):
            for source in left.intersection(job['conversation_ids']) - {into}:
                holders.setdefault(source, set()).add(into)
    return holders


def _follow_merges(reads: _Reads, uid: str, ids: set[str], marks: set[str]) -> tuple[set[str], set[str]]:
    """The conversations that are gone: those the owner deleted, and those that are just missing.

    A merge moves the words on and is no deletion. It points its source at the merged conversation, lists
    it there, or (the Go server) names the merged conversation in the source's marker.
    """
    user = reads.client.collection('users').document(uid)
    seen, marked, deleted, missing = set(), set(), set(), set()
    holders: dict[str, set[str]] = {}
    for hop in range(_MERGE_HOPS + 1):
        if hop:
            marks = reads(len(ids), lambda timeout: deleted_ids(uid, ids, client=reads.client, timeout_limit=timeout))
        seen |= ids
        marked |= marks
        rows = _stored_rows(reads, user.collection('conversations'), ids - marks)
        markers = _stored_rows(reads, user.collection('deleted_conversations'), marks)
        rows |= {key: {**(row or {}), 'deleted': True} for key, row in markers.items()}
        lost = set()
        for key, row in rows.items():
            if row is None:
                lost.add(key)
            elif into := row.get('sync_merged_into'):
                # A target nobody can look up is no conversation. It must not fail every recap on the page.
                holders[key] = {into} if isinstance(into, str) and names_a_document(into) else set()
            elif row.get('deleted'):
                (deleted if key in marks else missing).add(key)
        found = _merged_away(reads, uid, lost) if lost else {}
        holders |= found
        missing |= lost - found.keys()
        ids = set().union(*(holders.get(key, ()) for key in rows)) - seen
        if not ids:
            break
    # A merged one is there only if its words lead to a stored conversation. Two that point at each other do not.
    there = seen - deleted - missing - holders.keys()
    while more := {key for key, into in holders.items() if key not in there and into & there}:
        there |= more
    unresolved = holders.keys() - there
    deleted |= unresolved & marked
    while more := {key for key in unresolved - deleted if holders[key] & deleted}:
        deleted |= more
    return deleted, missing | (unresolved - deleted)


def check_sources(uid: str, ids: set[str], *, client=None, budget=None, page=None) -> Sources:
    """Which of these conversations were deleted, and which are missing.

    A failed read of the markers raises, as it always did. If only the merges can't be followed, the answer
    is what the markers alone say. ``page`` remembers that for the rest of a list.
    """
    from database._client import db

    ids = {key for key in ids if names_a_document(key)}
    if not ids:
        return Sources(set(), set(), True)
    client = db if client is None else client

    def limit():
        return BATCH_READ_SECONDS if budget is None else min(BATCH_READ_SECONDS, budget.rpc_timeout())

    # An account with no deletion marker has no deleted source, so nothing else has to be read.
    if not _twice(lambda timeout: has_markers(uid, client=client, budget=budget, timeout_limit=timeout), limit):
        return Sources(set(), set(), True)
    marks = deleted_ids(uid, ids, client=client, budget=budget)
    if getattr(page, 'gave_up', False):
        return Sources(marks, set(), False)
    try:
        deleted, missing = _follow_merges(_Reads(client, budget), uid, ids, marks)
        return Sources(deleted & ids, missing & ids, True)
    except ConversationMarkersUnavailable as error:
        if page is not None:
            page.gave_up = True
        record_fallback(
            component='daily_summary',
            from_mode='source_check',
            to_mode='markers_only',
            reason='timeout' if error.budget_or_timeout else 'error',
            outcome='degraded',
            log=logger,
        )
        return Sources(marks, set(), False)


def summary_conversation_ids(row: Mapping) -> set[str]:
    """Every conversation a stored recap names as a source."""
    return {key for key in summary_sources(row) if isinstance(key, str) and names_a_document(key)}


def gone_conversations(uid: str, ids: set[str], *, client=None) -> set[str]:
    """Which of these conversations a new recap must not use: all of them if that can't be checked."""
    found = check_sources(uid, ids, client=client)
    return found.deleted | found.missing if found.complete else ids


def usable_memories(uid: str, memories: list[T], *, client=None) -> list[T]:
    """The memories a new recap may use: none that a deleted conversation is a source of."""
    refs = [{key for key in memory_conversation_ids(memory) if isinstance(key, str)} for memory in memories]
    found = check_sources(uid, set().union(*refs), client=client)
    if not found.complete:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable')
    return [memory for memory, named in zip(memories, refs) if named.isdisjoint(found.deleted)]


def _names(entry, field: str) -> set[str]:
    """The conversations of an entry. None of them if one cannot be looked up: then nothing ties it for sure."""
    value = entry.get(_ENTRIES[field]) if isinstance(entry, Mapping) else None
    named = value if field == 'highlights' else [value]
    if not isinstance(named, list) or not all(isinstance(key, str) and names_a_document(key) for key in named):
        return set()
    return set(named)


def _readable(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _kept_entries(row: dict, field: str, gone: set[str]) -> list[dict]:
    """The entries of a list that surely come from other conversations, with the fields a client may see."""
    model, texts = _FIELDS[field]
    kept = []
    for entry in row.get(field) or ():
        named = _names(entry, field)
        if named and not named & gone and (not texts or any(_readable(entry.get(text)) for text in texts)):
            # A task keeps its id, so a client can still open it.
            kept.append({key: entry[key] for key in entry if key in model.model_fields or key == 'id'})
    return kept


def _is_finished(row: dict) -> bool:
    """Whether a recap was written and has something to read. A pending or failed one replaces nothing."""
    entries = [
        entry.get(text)
        for field in _TEXT
        for entry in row.get(field) or ()
        for text in _FIELDS[field][1]
        if isinstance(entry, Mapping)
    ]
    texts = [row.get('headline'), row.get('overview'), *entries]
    return row.get('status') in (None, 'generated') and any(map(_readable, texts))


def _what_is_left(row: dict, gone: set[str]) -> dict | None:
    """The recap without all that comes, or may come, from a gone conversation. None if no text is left.

    An entry stays only if it names its conversations and each is there. The headline, the overview and
    the remembered facts name none, so they go.
    """
    if gone & {ref.get('id') for ref in row.get(EARLIER_RECAP_REFS) or () if isinstance(ref, Mapping)}:
        return None  # an earlier day's recap was at hand for every entry
    left = {field: _kept_entries(row, field, gone) for field in _ENTRIES}
    if not any(left[field] for field in _TEXT):
        return None
    refs = left['conversation_refs']
    named = {ref['id'] for ref in refs} or set().union(
        *(_names(entry, field) for field, entries in left.items() for entry in entries)
    )
    stats = row.get('stats') if isinstance(row.get('stats'), Mapping) else {}
    seconds = [ref.get('duration_seconds') for ref in refs]
    known = bool(seconds) and all(isinstance(value, (int, float)) for value in seconds)
    carried = row.get('carry_conversation_ids')
    return {
        **{field: row[field] for field in _ABOUT_THE_RECAP if field in row},
        **({'carry_conversation_ids': [key for key in carried if key not in gone]} if carried else {}),
        **{field: entries for field, entries in left.items() if entries},
        'stats': {
            # Screen time comes from the Mac app, not from a conversation.
            **{key: stats[key] for key in stats if key.startswith(('watching_', 'reported_device_'))},
            'total_conversations': len(named),
            **({'total_duration_minutes': round(sum(seconds) / 60)} if known else {}),
            'action_items_count': len(left['action_items']),
        },
    }


def visible_summaries(uid: str, rows: list[dict], *, client=None, budget=None, page=None) -> list[dict]:
    """The recaps the owner may see, each without the parts whose conversation was deleted.

    A whole recap is returned as the same object. A finished one replaces an incomplete one of the same day.
    One whose source is missing, or can't be checked, stays whole: only a deletion on record hides anything.
    """
    refs = [summary_conversation_ids(row) for row in rows]
    gone = check_sources(uid, set().union(*refs), client=client, budget=budget, page=page).deleted
    shown = [(row, row if named.isdisjoint(gone) else _what_is_left(row, gone)) for row, named in zip(rows, refs)]
    whole_days = {row.get('date') for row, left in shown if left is row and _is_finished(row)}
    return [left for row, left in shown if left is row or (left and row.get('date') not in whole_days)]


def one_page() -> SimpleNamespace:
    """What the checks of one list remember from batch to batch."""
    return SimpleNamespace(gave_up=False)


def summary_is_whole(uid: str, row: dict, *, client=None) -> bool:
    """Whether a recap may leave the server: every source was looked up and is there."""
    found = check_sources(uid, summary_conversation_ids(row), client=client)
    return found.complete and not found.deleted and not found.missing


def refuse_deleted(uid: str, row: dict) -> None:
    """The last look before a new recap is stored: a conversation can be deleted while it is written."""
    if check_sources(uid, summary_conversation_ids(row)).deleted:
        raise ConversationMarkersUnavailable('A source of the recap was deleted while it was written')
