"""What is left of a stored daily recap for each reader once one of its conversations is gone, and what a new recap
may be made from.

``OWNER`` is the person in their own app: they keep the parts that come from other conversations. ``OUTSIDE`` is
everything else: the developer API, MCP, the public link, the push and the webhook. It gets a whole recap or none.
Reads only: the stored recap is never changed here.
"""

import logging
import time
from collections.abc import Callable, Mapping, Sized
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, NamedTuple, TypeVar

from google.cloud.firestore_v1 import FieldFilter

from database.conversation_markers import (
    BATCH_READ_SECONDS,
    MERGE_FIELDS,
    ConversationMarkersUnavailable,
    UnclearMerge,
    as_deleted,
    deleted_ids,
    merge_is_unclear,
)
from database.conversation_sources import (
    SUMMARY_SOURCE_FIELDS,
    earlier_recap_ids,
    earlier_recaps_readable,
    names_a_document,
    summary_sources,
    summary_sources_readable,
)
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.public_sources import any_hidden
from models import daily_summary as recap_models
from models.pre_pairing_quarantine import (
    PAIRING_READ_FIELDS,
    QUARANTINE_REASON,
    is_pre_pairing_quarantined,
    utc_datetime,
)
from utils.observability.fallback import record_fallback
from utils.other.list_budget import LIST_READ_MIN_RPC_SECONDS, ListReadBudget, ListReadBudgetExhausted

logger = logging.getLogger(__name__)
T = TypeVar('T')
Found = TypeVar('Found', bound=Sized)
OWNER, OUTSIDE = 'owner', 'outside'
# True: the owner loses what a deletion on record covers, and what carries the mark that already hides it from them
# everywhere else (``is_pre_pairing_quarantined``). A recording that waits for its proof, and a check that can't be
# made, change nothing for them. False: what closes a recap for everybody outside takes those parts from the owner too.
OWNER_KEEPS_WHAT_IS_UNPROVEN = True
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

# A server job that took back its own cards marks them like deleted ones. Their owner deleted nothing.
_TAKEN_BACK = 'v3_rederive_live_undone'
# What a conversation was made of: recordings, and what merges put into it.
_MADE_OF = ('v3_recording_ids', 'sync_merged_from', MERGED_BY_HAND, MERGED_EARLIER)
_ROW_FIELDS = ['deleted', 'sync_merged_into', _TAKEN_BACK, *PAIRING_READ_FIELDS, *_MADE_OF]
_DELETED = FieldFilter('deleted', '==', True)
# A row with one of these is hidden from everybody.
_MARKED = (
    FieldFilter('pre_pairing_quarantined', '==', True),
    FieldFilter('home_hidden_reason', '==', QUARANTINE_REASON),
)
# The owner's quick question starts from the deletions and marks of the account. It reads this many of each, or up to
# one and a half times as many as there are sources: looking up a source reads its row and that of each recording. With
# more, every source is looked up.
_FEW = 20
# What the checks of one new recap may read, 5,000 documents in all: the conversations of the day, the tasks from
# other ones, and then three times everything again, before the recap is stored, pushed and sent to the webhook.
_DAY, _TASKS, _AGAIN = 1_000, 250, 1_250
_CHECK_SECONDS = 5.0
# A recap takes conversations of the last three days (``recap_window.LOOKBACK``) and is written once a day.
_LAST_CHANCE = timedelta(days=2)

# The entries of a recap, and those of them that hold its text.
_ENTRIES = SUMMARY_SOURCE_FIELDS
_TEXT = ('highlights', 'action_items', 'unresolved_questions', 'decisions_made', 'knowledge_nuggets')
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

    gone: set[str]  # deleted by the owner, on record, or hidden by the mark
    missing: set[str]  # not stored, and nothing says why
    complete: bool  # False: a read failed, so ``gone`` holds only those that markers name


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

    def __call__(self, documents: int, read: Callable[[float], Found]) -> Found:
        def limit():
            if self.budget is None:
                return BATCH_READ_SECONDS
            left = self.budget.remaining_seconds - self.until
            if left < LIST_READ_MIN_RPC_SECONDS or self.documents < documents:
                raise ListReadBudgetExhausted('source check')
            self.documents -= documents
            self.budget.charge(documents)
            return min(BATCH_READ_SECONDS, left)

        answer = _twice(read, limit)
        if self.budget is not None:
            # Firestore counts what it finds, and at least one per question.
            self.budget.correct_scanned(documents - max(1, len(answer)))
        return answer


def _stored_rows(reads: _Reads, collection, ids: set[str], fields: list[str]) -> dict[str, dict | None]:
    """These fields of each document, None if it is not stored."""
    keys, rows = sorted(ids), {}
    for start in range(0, len(keys), 100):
        batch = keys[start : start + 100]

        def read(timeout):
            refs = [collection.document(key) for key in batch]
            docs = reads.client.get_all(refs, field_paths=fields, timeout=timeout, retry=FIRESTORE_NO_RETRY)
            found = {doc.id: (doc.to_dict() or {}) if doc.exists else None for doc in docs}
            if found.keys() != set(batch):
                raise ConversationMarkersUnavailable('Conversation visibility unavailable')
            return found

        rows.update(reads(len(batch), read))
    return rows


def _those_stored(reads: _Reads, collection, ids: set[str], fields: list[str]) -> dict[str, dict]:
    """These fields of each document that is stored. One that is not costs nothing."""
    keys, found = sorted(ids), {}
    for start in range(0, len(keys), 30):
        refs = [collection.document(key) for key in keys[start : start + 30]]
        query = collection.where(filter=FieldFilter('__name__', 'in', refs)).select(fields)
        docs = reads(len(refs), lambda timeout: list(query.stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)))
        found.update({doc.id: doc.to_dict() or {} for doc in docs})
    return found


def _listed_by(
    reads: _Reads, collection, field: str, ids: set[str], *, fields: list[str], how: str = 'array_contains_any'
) -> list:
    """The documents whose list ``field`` names one of these conversations."""
    keys, found = sorted(ids), []
    for start in range(0, len(keys), 30):
        query = collection.where(filter=FieldFilter(field, how, keys[start : start + 30]))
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


def _listed(row: Mapping, path: str) -> set[str]:
    """The conversations that a list of this row or record names."""
    value: Any = row
    for name in path.split('.'):
        value = value.get(name) if isinstance(value, Mapping) else None
    return (
        {name for name in value if isinstance(name, str) and names_a_document(name)}
        if isinstance(value, list)
        else set()
    )


def _few(reads: _Reads, query, fields: list[str], most: int) -> dict[str, dict]:
    """All documents of this query. Raises if there are ``most`` or more, or if the answer is shorter than their number."""
    count = query.limit(most).count()
    number = reads(1, lambda timeout: count.get(timeout=timeout, retry=FIRESTORE_NO_RETRY))[0][0].value
    if number >= most:
        raise ConversationMarkersUnavailable('Too many to start from')
    if not number:
        return {}
    listed = query.select(fields).limit(most)
    docs = reads(number, lambda timeout: list(listed.stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)))
    if len(docs) != number:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable')
    return {doc.id: doc.to_dict() or {} for doc in docs}


def _within_reach(uid: str, *, most: int, client, budget) -> set[str] | None:
    """The conversations whose words a deletion or a mark in this account can have reached. None if that can't be said.

    ``_follow_merges`` decides about them. It goes from a source to all that it was made of, which costs two reads or
    more for each. This goes the same ways back from the deletions, and an account has few of them.
    """
    reads = _Reads(client, budget)
    user = client.collection('users').document(uid)
    rows, markers = user.collection('conversations'), user.collection('deleted_conversations')
    jobs = client.collection('conversation_finalization_jobs')
    try:
        records = _few(reads, markers, [*MERGE_FIELDS, MARKED_WITH], most)
        records = {key: as_deleted(marker) for key, marker in records.items()}
        reached = set().union(*(_few(reads, rows.where(filter=mark), [], most) for mark in _MARKED))
        left = _few(reads, rows.where(filter=_DELETED), ['sync_merged_into'], most)

        into = {key: row.get('sync_merged_into') for key, row in {**left, **records}.items()}
        unclear = {key for key, marker in records.items() if merge_is_unclear(marker, key)}
        # A merge by sync points at a conversation. Anything else that is marked as deleted was deleted.
        merged = {
            key: end
            for key, end in into.items()
            if key not in unclear and isinstance(end, str) and names_a_document(end)
        }
        reached |= into.keys() - merged.keys()
        # One with a record was deleted as well if its words lead nowhere.
        ends = set()
        for key in merged:
            end = key
            for _hop in range(_MERGE_HOPS):
                end = merged.get(end, end)
            if end in merged:
                reached.add(key)
            elif key in records:
                ends.add(end)
        found = _those_stored(reads, rows, ends - into.keys(), ['sync_merged_into'])
        reached |= {end for end in ends - into.keys() if found.get(end, {'missing': True})}

        new = reached
        while new:
            found = {key for key, end in merged.items() if end in new}
            found |= {name for key in new & records.keys() for name in _listed(records[key], MARKED_WITH)}
            for row in _those_stored(reads, rows, new, [MERGED_BY_HAND, MERGED_EARLIER]).values():
                found |= _listed(row, MERGED_BY_HAND) | _listed(row, MERGED_EARLIER)
            found |= {doc.id for doc in _listed_by(reads, rows, 'sync_merged_into', new, fields=[], how='in')}
            for field in _MADE_OF:
                found |= {doc.id for doc in _listed_by(reads, rows, field, new, fields=[])}
            for doc in _listed_by(reads, jobs, 'merge_target_id', new, fields=['uid', 'conversation_ids'], how='in'):
                if doc.get('uid') == uid:
                    found |= _listed(doc.to_dict(), 'conversation_ids')
            new = found - reached
            reached |= new
        return reached
    except ConversationMarkersUnavailable:
        return None  # looking up every source decides, and says so if that fails too


def _made_of(key: str, row: dict) -> tuple[set[str], set[str]]:
    """The recordings and conversations a stored one came from, and which of them a merge by hand put there."""

    by_hand = _listed(row, MERGED_BY_HAND) | _listed(row, MERGED_EARLIER)
    return by_hand.union(*(_listed(row, path) for path in _MADE_OF)) - {key}, by_hand - {key}


def _limit(budget) -> Callable[[], float]:
    # Half of what a page has left, so that a second try is still possible.
    return lambda: BATCH_READ_SECONDS if budget is None else min(BATCH_READ_SECONDS, budget.rpc_timeout() / 2)


def _follow_merges(reads: _Reads, uid: str, ids: set[str], marks: set[str]) -> Sources:
    """The conversations that are gone: those the owner deleted, and those that are just missing.

    A merge moves the words on and is no deletion. It points its source at the merged conversation, lists
    it there, or names the merged conversation in the source's marker. A conversation made of a deleted
    recording, or of a deleted conversation, is gone too: its words can come from there.
    """
    user = reads.client.collection('users').document(uid)
    seen, marked, deleted, missing = set(), set(), set(), set()
    holders: dict[str, set[str]] = {}
    parts: dict[str, set[str]] = {}
    by_hand: dict[str, set[str]] = {}
    for hop in range(_MERGE_HOPS + 1):
        markers = _those_stored(reads, user.collection('deleted_conversations'), ids if hop else marks, MERGE_FIELDS)
        if not hop and markers.keys() != marks:
            raise ConversationMarkersUnavailable('Conversation visibility unavailable')
        markers = {key: as_deleted(marker) for key, marker in markers.items()}
        # A merge that kept the words does not lift the mark of the recording they came from.
        kept = {key for key, marker in markers.items() if marker.get('sync_merged_into') or marker.get('kept_by_merge')}
        stored = _those_stored(reads, user.collection('conversations'), kept, list(PAIRING_READ_FIELDS))
        for key, row in stored.items():
            markers[key] = {**row, **markers[key]}
        marks = set(markers)
        seen |= ids
        rows = _stored_rows(reads, user.collection('conversations'), ids - marks, _ROW_FIELDS)
        lost = set()
        for key, row in {**rows, **markers}.items():
            row = row or {}
            if is_pre_pairing_quarantined(row):
                deleted.add(key)
            if key in marks and merge_is_unclear(row, key):
                deleted.add(key)  # It doesn't say for sure that a merge kept the words, or where.
            elif into := row.get('sync_merged_into'):
                # A target nobody can look up is no conversation. It must not fail every recap on the page.
                holders[key] = {into} if isinstance(into, str) and names_a_document(into) else set()
                marked |= {key} & marks
            elif key in marks and not row.get('kept_by_merge') or row.get('deleted') and not row.get(_TAKEN_BACK):
                deleted.add(key)
            elif key in marks or rows[key] is None or row.get('deleted'):
                lost.add(key)
            if key not in marks and rows[key] is not None:
                parts[key], hand = _made_of(key, row)
                for donor in hand:
                    by_hand.setdefault(donor, set()).add(key)
        # A merge by hand removes what it took over, and the conversation it made says so.
        holders |= {key: by_hand[key] for key in lost & by_hand.keys()}
        lost -= by_hand.keys()
        found = _merged_away(reads, uid, lost) if lost else {}
        holders |= found
        missing |= lost - found.keys()
        ids = set().union(*(holders.get(key, set()) | parts.get(key, set()) for key in rows | markers)) - seen
        if not ids:
            break
    # A merged one is there only if its words lead to a stored conversation. Two that point at each other do not.
    while True:
        there = seen - deleted - missing - holders.keys()
        while more := {key for key, into in holders.items() if key not in there | deleted and into & there}:
            there |= more
        unresolved = holders.keys() - there - deleted
        more = {key for key in unresolved if key in marked or holders[key] & deleted}
        more |= {key for key, named in parts.items() if named & deleted} - deleted
        if not more:
            return Sources(deleted, missing | unresolved, True)
        deleted |= more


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

    marks = deleted_ids(uid, ids, client=client, budget=budget)
    if getattr(page, 'gave_up', False):
        return Sources(marks | _named_by_markers(uid, ids, client, budget), set(), False)
    try:
        found = _follow_merges(_Reads(client, budget), uid, ids, marks)
        return found._replace(gone=found.gone & ids, missing=found.missing & ids)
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
        return Sources(marks | _named_by_markers(uid, ids, client, budget), set(), False)


def _named_by_markers(uid: str, ids: set[str], client, budget) -> set[str]:
    """Those that went into a deleted conversation, as its marker says. None of them if that can't be read either."""
    markers = client.collection('users').document(uid).collection('deleted_conversations')
    try:
        found = _listed_by(_Reads(client, budget), markers, MARKED_WITH, ids, fields=[MARKED_WITH])
    except ConversationMarkersUnavailable:
        return set()
    return ids & set().union(*(doc.get(MARKED_WITH) for doc in found))


def summary_conversation_ids(row: Mapping) -> set[str]:
    """Every conversation a stored recap was written from, also those behind earlier recaps."""
    keys = (*summary_sources(row), *earlier_recap_ids(row))
    return {key for key in keys if isinstance(key, str) and names_a_document(key)}


def _sources_readable(row: Mapping) -> bool:
    return summary_sources_readable(row) and earlier_recaps_readable(row)


def hidden_conversations(
    uid: str,
    ids: set[str],
    *,
    client=None,
    budget=None,
    page=None,
    unclear_is_hidden: bool = False,
    reader: str = OUTSIDE,
) -> set[str]:
    """Which of these conversations nobody outside may get anything from: the rule of the public link, for each.

    For the ``OWNER`` those that only wait for a proof don't count. Raises if one can't be read. A broken deletion
    marker is no answer either, unless ``unclear_is_hidden``.
    """
    from database._client import db

    client = db if client is None else client
    # Nothing is read twice, neither while it halves them nor for the next recaps of a page.
    known = {} if page is None else page.known

    def allow(documents: int) -> float:
        if budget is not None:
            budget.charge(documents)
        return _limit(budget)()

    def hidden(some: list[str]) -> set[str]:
        """Halves them until it is known."""
        try:
            if not some or not any_hidden(
                uid, set(some), set(), client=client, known=known, allow=allow, for_owner=reader == OWNER
            ):
                return set()
        except UnclearMerge:
            if not unclear_is_hidden:
                raise
        if len(some) == 1:
            return set(some)
        middle = len(some) // 2
        return hidden(some[:middle]) | hidden(some[middle:])

    keys = sorted(key for key in ids if names_a_document(key))
    try:
        return hidden(keys)
    except UnclearMerge:
        raise
    except ConversationMarkersUnavailable:
        return hidden(keys)


def _names(entry, field: str) -> set[str]:
    """The conversations of an entry. None of them if one cannot be looked up: then nothing ties it for sure."""
    value = entry.get(_ENTRIES[field]) if isinstance(entry, Mapping) else None
    named = value if field == 'highlights' else [value]
    if not isinstance(named, list):
        return set()
    ids = [key for key in named if isinstance(key, str) and names_a_document(key)]
    return set(ids) if len(ids) == len(named) else set()


def _readable(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _entries(row: Mapping, field: str) -> list:
    stored = row.get(field)
    return stored if isinstance(stored, list) else []


def _added_by_the_owner(entry, field: str) -> bool:
    """Whether this is a task that its owner typed. No recording is behind it.

    Recaps keep the origin of a task since October 23 2026. Without it, and with any other origin, the task can have
    lost the conversation it came from.
    """
    return field == 'action_items' and entry.get('source') == 'manual' and not entry.get(_ENTRIES[field])


def _kept_entries(row: dict, field: str, gone: set[str]) -> list[dict]:
    """The entries of a list that surely come from no gone conversation, with the fields a client may see."""
    model, texts = _FIELDS[field]
    kept = []
    for entry in _entries(row, field):
        if not isinstance(entry, Mapping):
            continue
        named, own = _names(entry, field), _added_by_the_owner(entry, field)
        if (named and not named & gone or own) and (not texts or any(_readable(entry.get(text)) for text in texts)):
            # A task keeps its id, so a client can still open it.
            shown = {*model.model_fields, 'id', *(['source'] if own else [])}
            kept.append({key: entry[key] for key in entry if key in shown})
    return kept


def _is_finished(row: dict) -> bool:
    """Whether a recap was written and has something to read. A pending or failed one replaces nothing."""
    entries = [
        entry.get(text)
        for field in _TEXT
        for entry in _entries(row, field)
        for text in _FIELDS[field][1]
        if isinstance(entry, Mapping)
    ]
    texts = [row.get('headline'), row.get('overview'), *entries]
    return row.get('status') in (None, 'generated') and any(map(_readable, texts))


def _what_is_left(row: dict, gone: set[str]) -> dict | None:
    """The recap without all that comes, or may come, from a gone conversation. None if no text is left.

    An entry stays only if it names its conversations and each is there, or if it is a task the owner typed. Such a
    task alone is no recap. The headline, the overview and the remembered facts name none, so they go.
    """
    if not earlier_recaps_readable(row) or not gone.isdisjoint(earlier_recap_ids(row)):
        return None  # an earlier day's recap was at hand for every entry
    left = {field: _kept_entries(row, field, gone) for field in _ENTRIES}
    if not any(_names(entry, field) for field in _TEXT for entry in left[field]):
        return None
    refs = left['conversation_refs']
    named = {ref['id'] for ref in refs} or set().union(
        *(_names(entry, field) for field, entries in left.items() for entry in entries)
    )
    stored = row.get('stats')
    stats = stored if isinstance(stored, Mapping) else {}
    lengths = [ref.get('duration_seconds') for ref in refs]
    seconds = [value for value in lengths if isinstance(value, (int, float))]
    known = bool(refs) and len(seconds) == len(refs)
    carried = [key for key in _entries(row, 'carry_conversation_ids') if isinstance(key, str) and key not in gone]
    return {
        **{field: row[field] for field in _ABOUT_THE_RECAP if field in row},
        **({'carry_conversation_ids': carried} if carried else {}),
        **{field: entries for field, entries in left.items() if entries},
        'stats': {
            # Screen time comes from the Mac app, not from a conversation.
            **{key: stats[key] for key in stats if key.startswith(('watching_', 'reported_device_'))},
            'total_conversations': len(named),
            **({'total_duration_minutes': round(sum(seconds) / 60)} if known else {}),
            'action_items_count': len(left['action_items']),
        },
    }


def _gone_for_the_owner(uid: str, ids: set[str], *, client, budget, page) -> set[str]:
    """Which of these conversations a deletion on record or the mark takes from their owner.

    If that can't be read, only what was found so far counts, and the rest of the list does not wait for it again.
    """
    new = ids - page.looked_up
    if new and not page.unread:
        try:
            if page.asked is False:
                page.asked = _within_reach(uid, most=max(_FEW, len(new) * 3 // 2), client=client, budget=budget)
            suspects = new if page.asked is None else new & page.asked
            page.gone |= check_sources(uid, suspects, client=client, budget=budget, page=page).gone
        except ConversationMarkersUnavailable as error:
            page.unread = True
            page.gone |= getattr(error, 'deleted', set())
            _not_checked(error)
        page.looked_up |= new
    return ids & page.gone


def _not_checked(error: ConversationMarkersUnavailable) -> None:
    record_fallback(
        component='daily_summary',
        from_mode='source_check',
        to_mode='unchecked',
        reason='timeout' if error.budget_or_timeout else 'error',
        outcome='degraded',
        log=logger,
    )


def visible_summaries(
    uid: str,
    rows: list[dict],
    reader: str,
    *,
    client=None,
    budget=None,
    page=None,
    deleted_later: Callable[[list[dict]], list[dict]] = lambda rows: rows,
) -> list[dict]:
    """The recaps this reader may see. A whole recap is returned as the same object.

    Everybody outside gets only whole ones: a source that is hidden or missing, or that nobody can look up, leaves the
    recap out, and a check that can't be made raises.
    The owner loses only the parts that a deletion on record or the mark covers, and a finished whole recap replaces an
    incomplete one of the same day. A check that can't be made takes nothing from them. A source nobody can look up can
    be a deleted one, so ``deleted_later`` says which of such recaps a later deletion may have reached.
    """
    from database._client import db

    client = db if client is None else client
    page = one_page() if page is None else page
    strict = reader == OUTSIDE or not OWNER_KEEPS_WHAT_IS_UNPROVEN
    ids = set().union(*map(summary_conversation_ids, rows))
    unclear = [row for row in rows if not _sources_readable(row)]
    if not ids and not unclear:
        return rows
    if strict:
        gone = hidden_conversations(uid, ids, client=client, budget=budget, page=page)
    else:
        gone = _gone_for_the_owner(uid, ids, client=client, budget=budget, page=page)
        try:
            unclear = deleted_later(unclear) if unclear and not page.unread else []
        except ConversationMarkersUnavailable as error:
            unclear = []
            _not_checked(error)

    def whole(row: dict) -> bool:
        return gone.isdisjoint(summary_conversation_ids(row)) and not any(row is one for one in unclear)

    if reader == OUTSIDE:
        return [row for row in rows if whole(row)]
    shown = [(row, row if whole(row) else _what_is_left(row, gone)) for row in rows]
    page.whole_days |= {row.get('date') for row, left in shown if left is row and _is_finished(row)}
    return [left for row, left in shown if left is not None and (left is row or row.get('date') not in page.whole_days)]


def one_page() -> SimpleNamespace:
    """What the checks of one list remember from batch to batch."""
    return SimpleNamespace(
        gave_up=False, unread=False, asked=False, known={}, looked_up=set(), gone=set(), whole_days=set()
    )


def may_be_sent(uid: str, row: Mapping, *, client=None) -> bool:
    """Whether a recap lists its conversations and the public link would show each of them. Raises if one can't be read."""
    if not row.get('conversation_refs') or not _sources_readable(row):
        return False
    return not _hidden_now(uid, summary_conversation_ids(row), _allow(_AGAIN), client=client)


def summary_is_whole(uid: str, row: Mapping, *, client=None) -> bool:
    """Whether a recap may be sent: ``may_be_sent``, and a check that can't be made is a no."""
    try:
        return may_be_sent(uid, row, client=client)
    except ConversationMarkersUnavailable:
        return False


def _allow(documents: int) -> ListReadBudget:
    """What one check for a new recap may use."""
    return ListReadBudget(deadline_monotonic=time.monotonic() + _CHECK_SECONDS, max_documents=documents)


def _hidden_now(
    uid: str, ids: set[str], budget: ListReadBudget, *, client=None, page=None, reader: str = OUTSIDE
) -> set[str]:
    """Which of these this reader may get nothing from. Raises if that can't be found out within the budget."""
    if not ids:
        return set()
    page = one_page() if page is None else page
    try:
        # A broken marker stays broken. The recap goes on without that conversation.
        return hidden_conversations(
            uid, ids, client=client, budget=budget, page=page, unclear_is_hidden=True, reader=reader
        )
    except ListReadBudgetExhausted as error:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from error


def usable_conversations(uid: str, rows: list[dict], reader: str = OUTSIDE, *, client=None) -> list[dict]:
    """The conversations a new recap may be written from. Raises if they can't be checked.

    A recap that is sent as well (``OUTSIDE``) leaves out a recording that still waits for its proof: the recap of one
    of the next days takes it. If the wait outlasts those days no recap has it, and that is reported. A day with
    nothing else uses it: its recap is there for the owner, and is not sent before the proof.
    A recap for the ``OWNER`` alone keeps it, and stays closed to everybody else until then.

    If there are too many to check, the oldest are left out, and that is reported.
    """
    rows = [row for row in rows if not row.get('discarded')]
    never = datetime.min.replace(tzinfo=timezone.utc)
    newest = sorted(rows, key=lambda row: utc_datetime(row.get('started_at')) or never, reverse=True)
    keys = [str(row['id']) for row in newest]
    budget, page = _allow(_DAY), one_page()
    usable: set[str] = set()
    waiting: set[str] = set()
    for start in range(0, len(keys), 50):
        some = set(keys[start : start + 50])
        try:
            hidden = _hidden_now(uid, some, budget, client=client, page=page, reader=reader)
            if hidden and reader == OUTSIDE:
                waiting |= hidden - _hidden_now(uid, hidden, budget, client=client, page=page, reader=OWNER)
            usable |= some - hidden
        except ConversationMarkersUnavailable:
            if not start or budget.exhaustion_reason != 'documents':
                raise
            logger.warning('daily_summary_input_unchecked uid=%s kept=%d dropped=%d', uid, start, len(keys) - start)
            record_fallback(
                component='daily_summary',
                from_mode='full_day',
                to_mode='truncated_day',
                reason='quota',
                outcome='degraded',
                log=logger,
            )
            break
    if waiting and usable:
        _report_waiting([row for row in rows if str(row['id']) in waiting])
    return [row for row in rows if str(row['id']) in (usable or waiting)]


def _report_waiting(rows: list[dict]) -> None:
    """A recap goes out without these. The next ones look back three days, so an old one has no other chance."""
    late = datetime.now(timezone.utc) - _LAST_CHANCE
    lost = sum((utc_datetime(row.get('started_at')) or late) <= late for row in rows)
    logger.info('event=daily_summary_waits_for_proof later=%d lost=%d', len(rows) - lost, lost)
    record_fallback(
        component='daily_summary',
        from_mode='full_day',
        to_mode='without_unproven_lost' if lost else 'without_unproven_yet',
        reason='other',
        outcome='degraded',
        log=logger,
    )


def usable_tasks(uid: str, tasks: list[dict], day: set[str], reader: str = OUTSIDE, *, client=None) -> list[dict]:
    """The tasks a new recap may repeat. ``day`` holds its own conversations, which were just checked.

    A task can come from another conversation, or outlive its own. It costs the recap nothing but itself.
    """
    named = {task['conversation_id'] for task in tasks if task.get('conversation_id')}
    other = {key for key in named - day if names_a_document(key)}
    try:
        usable = day | other - _hidden_now(uid, other, _allow(_TASKS), client=client, reader=reader)
    except ConversationMarkersUnavailable as error:
        usable = day
        record_fallback(
            component='daily_summary',
            from_mode='all_tasks',
            to_mode='tasks_of_the_day',
            reason='timeout' if error.budget_or_timeout else 'error',
            outcome='degraded',
            log=logger,
        )
    return [task for task in tasks if not task.get('conversation_id') or task['conversation_id'] in usable]


def ready_to_store(uid: str, recap: Mapping, *, client) -> Callable[[Any], None]:
    """Raises if its owner may not see something any more that a new recap was made from.

    Returns the question for the transaction that stores it. That raises if one of the conversations, or anything
    they were found to be made of, was deleted since.
    """
    if not _sources_readable(recap):
        raise ConversationMarkersUnavailable('A source of the recap cannot be looked up')
    ids, page = summary_conversation_ids(recap), one_page()
    if _hidden_now(uid, ids, _allow(_AGAIN), client=client, page=page, reader=OWNER):
        raise ConversationMarkersUnavailable('A source of the recap is gone')
    deleted_since = later_deletion(uid, page.known, client=client)

    def nothing_deleted_since(transaction) -> None:
        if deleted_since(transaction):
            raise ConversationMarkersUnavailable('A source of the recap was deleted while it was written')

    return nothing_deleted_since


def later_deletion(uid: str, known: Mapping[str, Mapping], *, client) -> Callable[[Any], bool]:
    """The question whether one of the conversations that a check read, see ``any_hidden``, was deleted since."""
    markers = client.collection('users').document(uid).collection('deleted_conversations')
    read = known.get('deleted_conversations', {})
    keys = sorted(key for key, marker in read.items() if marker is None)
    questions = [
        markers.where(filter=FieldFilter('__name__', 'in', [markers.document(key) for key in group])).limit(1)
        for group in (keys[start : start + 30] for start in range(0, len(keys), 30))
    ]
    # A merge left these. Its owner can still delete one, which changes the marker.
    merged = {key: marker for key, marker in read.items() if marker is not None}

    def deleted_since(transaction) -> bool:
        deleted = any(list(question.select([]).stream(transaction=transaction)) for question in questions)
        for start in range(0, 0 if deleted else len(merged), 100):
            batch = sorted(merged)[start : start + 100]
            refs = [markers.document(key) for key in batch]
            docs = client.get_all(refs, field_paths=MERGE_FIELDS, transaction=transaction)
            now = {doc.id: as_deleted(doc.to_dict() or {}) if doc.exists else None for doc in docs}
            # An answer that leaves one out doesn't say that it is unchanged.
            deleted = deleted or now != {key: merged[key] for key in batch}
        return deleted

    return deleted_since
