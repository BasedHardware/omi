"""Read-only selection on the recording clock. Evidence lasts for one page or builder pass."""

from datetime import datetime, timedelta, timezone
from math import isfinite


from google.api_core.exceptions import GoogleAPICallError, RetryError
from google.cloud.firestore_v1 import FieldFilter

from database import conversation_tombstones as tombstones
from database.conversation_merge_policy import source_has_merge_receipt
from database._client import get_firestore_client
from database.conversation_disclosure import DECISIONS, cut_windows, own_windows, instant
from database.recording_cuts import SEND_BLOCKED
from utils.conversations.v3 import sync_repeats
from utils.other.list_budget import ListReadBudgetExhausted

_FIELDS = ('deleted_spans', SEND_BLOCKED)
_MASK = (*_FIELDS, 'started_at', 'finished_at', 'owner_uid', 'recording', 'claims', 'data_protection_level')
_LIMIT = 129
_PAGES = 8
_BATCH = 100
_READ_ERRORS = (GoogleAPICallError, ListReadBudgetExhausted, RetryError, TimeoutError)
DEFER_AT_MOST = timedelta(minutes=10)
_MARK = [
    'delete_scope',
    'erases_voice_samples',
    'erased_with',
    'kept_by_merge',
    'sync_merged_into',
    'transcript_corrections_moved_to',
]


class Sources(dict):
    def __init__(self, user, budget):
        super().__init__()
        self.markers = user.collection('deleted_conversations')
        self.budget = budget
        self.records = {}
        self.incomplete = False
        self.retryable = False

    def record(self, cid):
        if not isinstance(cid, str) or not cid or '/' in cid:
            return {}
        if cid not in self.records:
            try:
                if self.budget:
                    self.budget.charge(1)
                timeout = min(2.0, self.budget.rpc_timeout()) if self.budget else 2.0
                doc = self.markers.document(cid).get(field_paths=_MARK, timeout=timeout, retry=None)
                self.records[cid] = dict(doc.to_dict() or {}, accepted=doc.create_time)
            except _READ_ERRORS:
                self.records[cid] = None
                self.incomplete = self.retryable = True
        return self.records[cid]


def has_sync(row):
    lines = row.get('transcript_segments')
    if not isinstance(lines, list):
        return bool(row.get('sync_content_revision') or row.get('sync_live_target') is False)
    return any(isinstance(s, dict) and sync_repeats.is_sync(s, row) for s in lines)


def live_batch(row, source):
    # A derived card has its own revision even for a live batch. Classify its unit scopes on the source.
    return (
        source is not None
        and source.get('record_lane_owner') == 'batch_live_v1'
        and source.get('recording') is True
        and not source.get('sync_merged_into')
        and not source.get('sync_merged_from')
        and source.get('sync_live_target') is not False
        and source.get('sync_content_revision') is None
        and isinstance(row.get('transcript_segments'), list)
        and all(
            isinstance(s, dict)
            and not sync_repeats.is_sync(s, source)
            and isinstance(s.get('provider_speaker') or {}, dict)
            and (s.get('provider_speaker') or {}).get('timing_store') != 'sync'
            for s in row['transcript_segments']
        )
    )


def _timed(row):
    origin = instant(row.get('started_at') or row.get('recorded_start'))
    for segment in row.get('transcript_segments') or ():
        if not isinstance(segment, dict):
            continue
        start, end = segment.get('start'), segment.get('end')
        if (
            not isinstance(start, (float, int))
            or not isinstance(end, (float, int))
            or isinstance(start, bool)
            or isinstance(end, bool)
            or not isfinite(start)
            or not isfinite(end)
            or not 0 <= start <= end
            or segment.get('audio_alignment') == 'unplaced'
        ):
            yield segment, None, None
            continue
        yield segment, origin + timedelta(seconds=start), origin + timedelta(seconds=end)


def evidence(uid, rows, *, client=None, budget=None, cards=False):
    """None or ``incomplete`` means unknown. Incomplete sources still prove what they hold.

    Two separate queries include documents that lack the other field.
    """
    targets = [
        r for r in rows if has_sync(r) or (cards and 'transcript_segments' not in r and r.get('v3_recording_ids'))
    ]
    if not targets:
        return {}

    from database.transcript_pointer import (
        TranscriptPointerError,
        TranscriptPointerFetchError,
        TranscriptSegmentsDecodeError,
        decode_stored_transcript,
    )

    def read(query, limit):
        timeout = min(2.0, budget.rpc_timeout()) if budget else 2.0
        docs = list(query.select(_MASK).limit(limit).stream(timeout=timeout, retry=None))
        if budget:
            budget.charge(max(1, len(docs)))
        return docs

    loaded = None
    try:
        client = client if client is not None else get_firestore_client()
        coll = client.collection('users').document(uid).collection('conversations')
        loaded = Sources(coll.parent, budget)
        found = {}
        overflow = False
        for field in _FIELDS:
            try:
                docs = read(coll.where(filter=FieldFilter(field, '!=', [])), 65)
            except _READ_ERRORS:
                loaded.incomplete = loaded.retryable = True
                continue
            overflow |= len(docs) == 65
            found.update((doc.id, doc) for doc in docs)
        if not found:
            return loaded
        left = min(instant(r['started_at']) for r in targets) - sync_repeats.WINDOW
        ends = []
        for row in targets:
            ends.append(instant(row.get('finished_at') or row['started_at']))
            ends.extend(b for _, _, b in _timed(row) if b is not None)
            ends.extend(b for _, b in cut_windows(row))
            ends.extend(instant(c['end']) for c in row.get('claims') or () if c.get('end'))
        right = max(ends) + sync_repeats.WINDOW
        if overflow:
            query = coll.where(filter=FieldFilter('started_at', '>=', left - timedelta(days=1)))
            query = query.where(filter=FieldFilter('started_at', '<=', right)).order_by('started_at')
            for _ in range(_PAGES):
                try:
                    docs = read(query, _LIMIT)
                except _READ_ERRORS:
                    loaded.incomplete = loaded.retryable = True
                    break
                found.update((doc.id, doc) for doc in docs)
                if len(docs) < _LIMIT:
                    break
                query = query.start_after(docs[-1])
            else:
                loaded.incomplete = True
        near = {}
        for rid, doc in found.items():
            raw = doc.to_dict()
            try:
                if not any(a < right and b > left for a, b in cut_windows(raw)):
                    continue
            except (ValueError, OverflowError):
                loaded.incomplete = True
                continue
            if raw.get('owner_uid', uid) != uid or raw.get('data_protection_level') == 'private':
                loaded.incomplete = True
                continue
            near[rid] = doc
        if budget and near:
            budget.charge(len(near))
        refs = [d.reference for d in near.values()]
        for at in range(0, len(refs), _BATCH):
            for doc in client.get_all(
                refs[at : at + _BATCH],
                field_paths=['transcript_segments', 'transcript_segments_compressed'],
                timeout=min(2.0, budget.rpc_timeout()) if budget else 2.0,
                retry=None,
            ):
                if not doc.exists or doc.update_time != near[doc.id].update_time:
                    continue
                raw = doc.to_dict()
                try:
                    lines = decode_stored_transcript(
                        uid,
                        raw['transcript_segments'],
                        bool(raw.get('transcript_segments_compressed')),
                        require_decryption=True,
                    )
                    source = dict(near[doc.id].to_dict(), transcript_segments=lines, updated_at=doc.update_time)
                    list(_timed(source))
                except TranscriptPointerFetchError:
                    continue
                except (
                    TranscriptPointerError,
                    TranscriptSegmentsDecodeError,
                    KeyError,
                    TypeError,
                    ValueError,
                    OverflowError,
                ):
                    loaded.incomplete = True
                else:
                    # A record without lines has nothing to match.
                    if lines:
                        loaded[doc.id] = source
                del near[doc.id]
        if near:
            # Missing, changed or unreadable just now. Another read can settle these.
            loaded.incomplete = loaded.retryable = True
        return loaded
    except _READ_ERRORS:
        if loaded is None:
            return None
        loaded.incomplete = loaded.retryable = True
        return loaded
    except (KeyError, TypeError, ValueError, OverflowError):
        if loaded is None:
            return None
        loaded.incomplete = True
        return loaded


def can_retry(sources):
    """Another read may tell what this one could not."""
    return sources is None or getattr(sources, 'retryable', False)


def defers_build(sources, eligible, now):
    """Wait for the evidence, but never longer than DEFER_AT_MOST after the oldest recording became due."""
    due = [r['v3_pending_since'] for r in eligible if r.get('v3_pending') and r.get('v3_pending_since')]
    return can_retry(sources) and bool(due) and now - min(map(instant, due)) < DEFER_AT_MOST


def copy_decision(mark, created):
    """The source decision applies only to a distinct copy."""
    if mark is None:
        return 'unavailable'
    scope = mark.get('delete_scope')
    if (
        scope == tombstones.NOT_BY_PERSON
        or mark.get('kept_by_merge')
        or mark.get('sync_merged_into')
        or mark.get('erased_with')
        or source_has_merge_receipt(mark)
    ):
        return 'merge'
    if mark.get(tombstones.ERASES_VOICE_SAMPLES) is not True:
        return 'unknown_actor'
    if not isinstance(created, datetime) or not created.tzinfo:
        return 'unavailable'
    accepted = mark.get('accepted')
    if not isinstance(accepted, datetime) or not accepted.tzinfo or created <= accepted:
        return 'prior_or_uncertain'
    return 'later'


def line_key(segment):
    return tuple(segment.get(k) for k in ('id', 'start', 'end', 'text', 'speaker_id_scope'))


def matching_lines(row, sources):
    """Pure mapping from origin to whole copy lines on the absolute clock."""
    sync = []
    result = {}
    for s, a, b in _timed(row):
        if not sync_repeats.is_sync(s, row):
            continue
        if a is None:
            result.setdefault(None, {})[line_key(s)] = (
                instant(row['started_at']),
                instant(row.get('finished_at') or row['started_at']),
            )
            continue
        sync.append(dict(start=a, end=b, text=s['text'], segment=s, conversation_id=row['id']))
    sync.sort(key=lambda line: line['start'])
    covers = {}
    for rid, other in sources.items():
        if rid == row['id'] or rid in (row.get('v3_recording_ids') or ()):
            continue
        cuts = cut_windows(other)
        spans = [*other.get('deleted_spans', []), *other.get(SEND_BLOCKED, [])]
        for segment, a, b in _timed(other):
            if a is None or b is None:
                continue
            for (start, end), span in zip(cuts, spans, strict=True):
                if a < end and b > start:
                    covers.setdefault(span.get('conversation_id'), []).append(sync_repeats.Cover(a, b, segment['text']))
    for cid, candidates in covers.items():
        matches = sync_repeats.hide(sync, candidates, recordings={row['id']: row})
        for line, match in zip(sync, matches, strict=True):
            a, b = line['start'], line['end']
            tokens = sync_repeats.Cover(a, b, line['text']).tokens
            if line is not match or any(
                tokens
                and c.tokens == tokens
                and a <= c.end + timedelta(seconds=2)
                and b >= c.start - timedelta(seconds=2)
                for c in candidates
            ):
                result.setdefault(cid, {})[line_key(line['segment'])] = (a, max(b, a + timedelta(microseconds=1)))
    return result


def selection(row, sources, *, card=None, existing=None):
    target = row if card is None else card
    ranges = own_windows(row, target.get('id')) if card is not None else cut_windows(row)
    if not has_sync(row):
        return ranges, {}
    if sources is None or getattr(sources, 'incomplete', False):
        DECISIONS.labels('unavailable').inc()
    if not sources:
        # Unknown is not a match. Every line stays as stored.
        return ranges, {}
    created = target.get('_v3_created') if existing is not None else getattr(target, 'created', None)
    now = datetime.now(timezone.utc)
    omitted = {}
    for cid, lines in matching_lines(row, sources).items():
        mark = sources.record(cid)
        for key, (a, b) in lines.items():
            at = created
            if existing is not None and card is None:
                # Background passes can contain both prior cards and first outlines.
                owners = {
                    c['conversation_id']
                    for c in row.get('claims') or ()
                    if instant(c['start']) < b and instant(c['end']) > a
                }
                at = (
                    now
                    if not owners
                    else existing.get(next(iter(owners)), {}).get('_v3_created') if len(owners) == 1 else None
                )
            decision = copy_decision(mark, at)
            if decision == 'unavailable':
                # Shared by every projection in the export page, including project_card.
                sources.incomplete = True
            DECISIONS.labels(decision).inc()
            # An unread marker proves nothing. One by the person with no known order still withholds.
            if decision == 'later' or (decision == 'unavailable' and mark is not None):
                omitted[key] = a, b
    return ranges, omitted
