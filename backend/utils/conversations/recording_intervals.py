"""Read-only selection on the recording clock. Evidence lasts for one page or builder pass."""

from copy import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone
from math import ceil, isfinite

from google.api_core.exceptions import GoogleAPICallError, RetryError
from google.cloud.firestore_v1 import FieldFilter

from database import conversation_tombstones as tombstones, disclosure_memo, memory_source_diagnostics as diagnostics
from database.conversation_merge_policy import source_has_merge_receipt
from database._client import get_firestore_client
from database.conversation_disclosure import DECISIONS, cut_windows, own_windows, instant
from database.recording_cuts import SEND_BLOCKED, recording_ids, shows_deletion
from utils.conversations.disclosure_probes import PROBE_FIELDS, Probes
from utils.conversations.v3 import Conflict, sync_offset, sync_repeats
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

_MASK = (*PROBE_FIELDS, 'started_at', 'finished_at', 'owner_uid', 'recording', 'claims', 'data_protection_level')
_MEMORY_MASK = tuple(field for field in _MASK if field != 'claims')
_TRANSCRIPT = ('transcript_segments', 'transcript_segments_compressed')
READ_ERRORS = (GoogleAPICallError, RetryError, TimeoutError)
_LIMIT = 129
_PAGES = 8
_BATCH = 100
_READ_ERRORS = (*READ_ERRORS, ListReadBudgetExhausted)
DEFER_AT_MOST = timedelta(minutes=10)
_MARK = [
    'delete_scope',
    'erases_voice_samples',
    'erased_with',
    'kept_by_merge',
    'sync_merged_into',
    'transcript_corrections_moved_to',
]


def _marker_id(cid):
    return isinstance(cid, str) and bool(cid) and '/' not in cid


class Sources(dict):
    def __init__(self, user, budget):
        super().__init__()
        self.markers = user.collection('deleted_conversations')
        self.budget = budget
        self.records = {}
        self.incomplete = False
        self.unreadable_windows = []
        self.retryable = False

    def record(self, cid):
        if not _marker_id(cid):
            return {}
        if cid not in self.records:
            try:
                if self.budget:
                    self.budget.charge(1)
                timeout = min(2.0, self.budget.rpc_timeout()) if self.budget else 2.0
                doc = self.markers.document(cid).get(field_paths=_MARK, timeout=timeout, retry=None)
                self.records[cid] = dict(doc.to_dict() or {}, accepted=doc.create_time)
            except _READ_ERRORS as error:
                diagnostics.note_read(error, cid)
                self.records[cid] = None
        if self.records[cid] is None:
            self.incomplete = self.retryable = True
        return self.records[cid]


def has_sync(row):
    lines = row.get('transcript_segments')
    if not isinstance(lines, list):
        revision = row.get('sync_content_revision')
        return not (
            row.get('has_sync_speech') is False
            and row.get('sync_live_target') is not False
            and 'has_sync_speech_revision' in row
            and (revision is None or type(revision) is int)
            and type(row['has_sync_speech_revision']) is type(revision)
            and row['has_sync_speech_revision'] == revision
        )
    return sync_repeats.has_sync(row)


def needs_evidence(row, *, cards=False):
    # Legacy projections without source references never opted into copy checks.
    return has_sync(row) and bool(
        isinstance(row.get('transcript_segments'), list)
        or (cards and 'transcript_segments' not in row and row.get('v3_recording_ids'))
        or row.get('has_sync_speech') is True
        or row.get('sync_content_revision')
        or row.get('sync_live_target') is False
    )


def live_batch(row, source):
    # A derived card has its own revision even for a live batch. Classify its unit scopes on the source.
    return (
        source is not None
        and source.get('record_lane_owner') == 'batch_live_v1'
        and source.get('recording') is True
        and source.get('has_sync_speech') is not True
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


def _row_window(row, *, cards=True):
    start = instant(row['started_at'])
    ends = [instant(row.get('finished_at') or start)]
    ends.extend(b for _, _, b in _timed(row) if b is not None)
    ends.extend(b for _, b in cut_windows(row))
    ends.extend(instant(c['end']) for c in row.get('claims') or () if isinstance(c, dict) and c.get('end'))
    # A compact card can acquire sync lines on reload. Anchor deltas shift their
    # clock before the phrase matcher applies its own tolerance.
    margin = sync_repeats.WINDOW
    if cards:
        margin += timedelta(seconds=sync_offset.ANCHOR_REACH)
    return start - margin, max(ends) + margin


def _windows(targets, *, cards):
    return _merge_windows(sorted(_row_window(row, cards=cards) for row in targets))


def _merge_windows(ordered):
    merged = []
    for a, b in ordered:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def overlaps_any(row, sources):
    try:
        left, right = _row_window(row)
        return any(
            a < right and b > left
            for rid, source in sources.items()
            if rid != row['id'] and rid not in (row.get('v3_recording_ids') or ())
            for a, b in cut_windows(source)
        )
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return True


def page_probes(uid, rows, budget, markers):
    def windows():
        targets = [row for row in rows if not row.get('is_locked') and needs_evidence(row, cards=True)]
        return _windows(targets, cards=True)

    return Probes(uid, None, budget, windows, markers=markers)


def probe(uid, field, timeout, *, client=None, limit=65, live=False):
    client = client if client is not None else get_firestore_client()
    probes = None if live or field not in PROBE_FIELDS else Probes(uid, client, None, None)
    if probes is not None and probes.skipped:
        return []
    coll = client.collection('users').document(uid).collection('conversations')
    query = coll.where(filter=FieldFilter(field, '!=', []))
    docs = list(query.select(_MASK).limit(limit).stream(timeout=timeout, retry=None))
    if probes is not None:
        probes.finish_presence(bool(docs))
    return docs


def has_cuts(uid, client):
    probes = Probes(uid, client, None, None)
    if probes.skipped:
        return False
    for field in PROBE_FIELDS:
        if probe(uid, field, 2.0, client=client, limit=1, live=True):
            probes.finish_presence(True)
            return True
    probes.finish({}, True)
    return False


def _filter_markers(client, loaded, near, intersecting):
    ids = {cid for spans in intersecting.values() for cid in spans if _marker_id(cid)}
    if not ids:
        return
    budget = loaded.budget
    try:
        if budget:
            budget.charge(len(ids))
        docs = client.get_all(
            [loaded.markers.document(cid) for cid in sorted(ids)],
            field_paths=_MARK,
            timeout=min(2.0, budget.rpc_timeout()) if budget else 2.0,
            retry=None,
        )
        for doc in docs:
            if doc.exists:
                loaded.records[doc.id] = dict(doc.to_dict(), accepted=doc.create_time)
    except _READ_ERRORS as error:
        diagnostics.note_read(error)
        loaded.incomplete = loaded.retryable = True
    # Missing or unread markers cannot clear a cut. Keep the normal selection path.
    for rid, spans in intersecting.items():
        if all(
            _marker_id(cid)
            and cid in loaded.records
            and copy_decision(loaded.records[cid], None, new_card=True) in ('merge', 'unknown_actor')
            for cid in spans
        ):
            del near[rid]


def _cut_lines(row):
    cuts = cut_windows(row)
    spans = [*row.get('deleted_spans', []), *row.get(SEND_BLOCKED, [])]
    for segment, a, b in _timed(row):
        if a is not None and b is not None:
            for (start, end), span in zip(cuts, spans, strict=True):
                if a < end and b > start:
                    yield span.get('conversation_id'), a, b, segment['text']


def _interval_state(raw, cuts):
    """Only the selected ranges and their source metadata participate in the commit fence."""
    spans = ((field, span['conversation_id']) for field in PROBE_FIELDS for span in raw.get(field, ()))
    # finished_at moves with every new phrase and selects nothing. The ranges and the lines inside them are compared.
    state = {key: raw[key] for key in _MASK if key not in (*PROBE_FIELDS, 'finished_at') and key in raw}
    state['cuts'] = sorted(zip(spans, cuts, strict=True))
    return state


def evidence(
    uid,
    rows,
    *,
    client=None,
    budget=None,
    cards=False,
    versions=None,
    transaction=None,
    prefetched=None,
    search_cards=False,
    isolate_windows=False,
):
    """Incomplete sources still prove what they hold. Two separate queries include documents that lack the other field."""
    # Search summaries can predate sync hints. Only a current negative hint rules out copies without lines.
    if search_cards:
        cards = True
        targets = [r for r in rows if not r.get('is_locked') and has_sync(r)]
    else:
        targets = [r for r in rows if needs_evidence(r, cards=cards)]
    if not targets and transaction is None:
        return {}

    from database.transcript_pointer import (
        TranscriptPointerError,
        TranscriptPointerFetchError,
        TranscriptSegmentsDecodeError,
        decode_stored_transcript,
    )

    # Only project speech on queries that returned a nearby cut. A newly appearing cut races by ID or range.
    recheck = versions if transaction is not None else None
    fields = set()
    if recheck:
        for state in recheck['near'].values():
            fields.update(kind for (kind, _), _ in state['cuts'])

    # Decoded memory sources need both cut fields. Their target windows
    # already include claims. A prefetched 65-row probe must keep its own cap.
    memory_budget = None
    if (
        isinstance(budget, ListReadBudget)
        and budget.route == 'memories'
        and not budget.scan_cap_enabled
        and not cards
        and versions is None
        and transaction is None
        and prefetched is None
    ):
        memory_budget = budget
    probe_limit = _LIMIT if memory_budget is not None else 65

    def read(query, limit, field=None):
        mask = (*_MASK, *_TRANSCRIPT) if fields and (field is None or field in fields) else _MASK
        allowed = limit
        if memory_budget is not None:
            mask = _MEMORY_MASK
            allowed = min(limit, memory_budget.remaining_documents)
            if not allowed:
                memory_budget.mark_exhausted('documents')
                raise ListReadBudgetExhausted('documents')
        timeout = min(2.0, budget.rpc_timeout()) if budget else 2.0
        options = {} if transaction is None else {'transaction': transaction}
        docs = list(query.select(mask).limit(allowed).stream(timeout=timeout, retry=None, **options))
        if budget:
            budget.charge(max(1, len(docs)))
            if len(docs) == allowed < limit:
                # A budget-shortened full page cannot prove the end of a scan.
                budget.mark_exhausted('documents')
                raise ListReadBudgetExhausted('documents')
        return docs

    loaded = None
    pending: set[str] = set()
    try:
        client = client if client is not None else get_firestore_client()
        coll = client.collection('users').document(uid).collection('conversations')
        memo = None
        if transaction is None and versions is None:
            if isinstance(prefetched, Probes):
                if prefetched.uid != uid:
                    prefetched = None
                else:
                    memo = prefetched
            elif not prefetched:
                memo = Probes(uid, client, budget, lambda: _windows(targets, cards=cards))
            if memo is not None and memo.skipped.intersection(PROBE_FIELDS):
                if memo.result == 'hit_clean' or (
                    memo.lookup
                    and memo.lookup.payload
                    and disclosure_memo.disjoint(
                        lambda: _windows(targets, cards=cards), memo.lookup.payload['cut_windows']
                    )
                ):
                    return {}
        loaded = Sources(coll.parent, budget)
        found = {}
        overflow = recheck is not None and recheck['bounded']
        # Only successful probes can be repeated after a bounded wait for unavailable evidence.
        probes = []
        for field in recheck.get('probes', PROBE_FIELDS) if recheck else PROBE_FIELDS:
            try:
                if prefetched is not None and versions is None and transaction is None and field in prefetched:
                    docs = prefetched[field]
                else:
                    docs = read(coll.where(filter=FieldFilter(field, '!=', [])), probe_limit, field)
            except _READ_ERRORS as error:
                diagnostics.note_read(error)
                if transaction is not None:
                    raise
                loaded.incomplete = loaded.retryable = True
                continue
            probes.append(field)
            overflow |= len(docs) == probe_limit
            found.update((doc.id, doc) for doc in docs)
        if not found and versions is None:
            if memo is not None:
                memo.finish(found, not unavailable(loaded))
            return loaded
        windows = recheck['windows'] if recheck else _windows(targets, cards=cards and versions is None)
        if recheck and overflow and not recheck['bounded']:
            # The previously exhaustive query no longer fits. Replan without
            # scanning a window that could never satisfy this commit fence.
            return None
        if not overflow and (versions is not None or not cards):
            windows = [(windows[0][0], windows[-1][1])]
        pages = cap = _PAGES
        window_ids = set()
        covered = 0
        if overflow:
            # Coalesce the smallest gaps first. The ordered windows and tie
            # break are identical when the transaction repeats the selection.
            scans = _merge_windows((a - timedelta(days=1), b) for a, b in windows)
            while len(scans) > _PAGES:
                at = min(range(1, len(scans)), key=lambda i: scans[i][0] - scans[i - 1][1])
                scans[at - 1 : at + 1] = [(scans[at - 1][0], scans[at][1])]
            # Each split can cost one extra partial page, even for an empty scan.
            cap = _PAGES + len(scans) - 1
            if memory_budget is not None:
                # Each continuation consumes a full page. Allow one final
                # short page per scan, all charged to the same request budget.
                cap = ceil(memory_budget.remaining_documents / _LIMIT) + len(scans) - 1
            pages = recheck['pages'] if recheck else cap
            used = 0
            for left, right in scans:
                query = coll.where(filter=FieldFilter('started_at', '>=', left))
                query = query.where(filter=FieldFilter('started_at', '<=', right)).order_by('started_at')
                while used < pages:
                    try:
                        docs = read(query, _LIMIT)
                    except _READ_ERRORS as error:
                        diagnostics.note_read(error)
                        if transaction is not None:
                            raise
                        loaded.retryable = True
                        pages = used
                        break
                    used += 1
                    if versions is not None:
                        window_ids.update(doc.id for doc in docs)
                    for doc in docs:
                        if memory_budget is not None:
                            # Do not retain a dense window of unrelated rows.
                            # Keep malformed values for cut_windows to reject.
                            data = doc.to_dict()
                            if all(data.get(key, []) == [] for key in PROBE_FIELDS):
                                continue
                        found[doc.id] = doc
                    if len(docs) < _LIMIT:
                        covered += 1
                        break
                    query = query.start_after(docs[-1])
                if used == pages:
                    break
            # A concurrent insertion can push an entire later window past the
            # page cap. Loss of coverage must invalidate even an empty selection.
            if covered != len(scans):
                if used == cap:
                    diagnostics.note('evidence_window_limit')
                loaded.incomplete = True
        near, states, intersecting = {}, {}, {}
        for rid, doc in found.items():
            raw = doc.to_dict()
            try:
                cuts = cut_windows(raw)
                hits = [i for i, (a, b) in enumerate(cuts) if any(a < end and b > start for start, end in windows)]
                if not hits:
                    continue
            except (ValueError, OverflowError):
                # A malformed interval cannot release speech, but a reliable recording clock
                # still bounds the affected cards. Keep transaction evidence conservative.
                if versions is None and transaction is None and raw.get('recording') is True:
                    left, right = instant(raw.get('started_at')), instant(raw.get('finished_at'))
                    if left < right:
                        if any(left < end and right > start for start, end in windows):
                            diagnostics.note('damaged_deletion_evidence', rid)
                            if isolate_windows:
                                loaded.unreadable_windows.append((left, right))
                            else:
                                loaded.incomplete = True
                        continue
                diagnostics.note('damaged_deletion_evidence', rid)
                loaded.incomplete = True
                continue
            if raw.get('owner_uid', uid) != uid or raw.get('data_protection_level') == 'private':
                diagnostics.note('evidence_restricted')
                if isolate_windows:
                    loaded.unreadable_windows.extend(cuts)
                else:
                    loaded.incomplete = True
                continue
            if versions is not None:
                if any(
                    not _marker_id(span.get('conversation_id')) for field in PROBE_FIELDS for span in raw.get(field, [])
                ):
                    loaded.incomplete = True
                    continue
                states[rid] = _interval_state(raw, cuts)
            near[rid] = doc
            if cards and versions is None and transaction is None:
                spans = [*raw.get('deleted_spans', []), *raw.get(SEND_BLOCKED, [])]
                intersecting[rid] = [spans[i].get('conversation_id') for i in hits]
        if recheck and states.keys() != recheck['near'].keys():
            return None
        if versions is not None:
            # The bounded window alone usually covers every hit, including after paging.
            if overflow and near.keys() <= window_ids and pages == cap:
                probes = []
            versions.update(windows=windows, bounded=overflow, probes=probes, pages=pages, covered=covered, near=states)
            if transaction is None:
                versions['unread'] = set(near)
        if intersecting:
            _filter_markers(client, loaded, near, intersecting)
        if budget and near:
            budget.charge(len(near))
        ids = list(near)
        for at in range(0, len(ids), _BATCH):
            batch = [near[rid] for rid in ids[at : at + _BATCH]]
            if diagnostics.active():
                pending = set(ids[at : at + _BATCH])
            docs = (
                batch
                if transaction is not None
                else client.get_all(
                    [d.reference for d in batch],
                    field_paths=list(_TRANSCRIPT),
                    timeout=min(2.0, budget.rpc_timeout()) if budget else 2.0,
                    retry=None,
                )
            )
            for doc in docs:
                if pending:
                    pending.discard(doc.id)
                if not doc.exists or doc.update_time != near[doc.id].update_time:
                    diagnostics.note('evidence_changed', doc.id)
                    continue
                raw = doc.to_dict()
                if recheck and doc.id in recheck.get('unread', ()):
                    continue
                pointer = isinstance(raw.get('transcript_segments'), dict)
                if versions is not None and transaction is None:
                    versions['unread'].discard(doc.id)
                if versions is not None and pointer:
                    # Immutable references fence their content without fetching blobs in a transaction.
                    states[doc.id]['pointer'] = raw['transcript_segments']
                    if transaction is not None:
                        continue
                try:
                    lines = decode_stored_transcript(
                        uid,
                        raw['transcript_segments'],
                        bool(raw.get('transcript_segments_compressed')),
                        require_decryption=True,
                    )
                    source = dict(near[doc.id].to_dict(), transcript_segments=lines, updated_at=doc.update_time)
                    if versions is not None and not pointer:
                        if any(not isinstance(s, dict) or not isinstance(s.get('text'), str) for s in lines):
                            raise ValueError('Invalid recording lines')
                        inputs = sorted(
                            (cid, a.isoformat(), b.isoformat(), text) for cid, a, b, text in _cut_lines(source)
                        )
                        states[doc.id]['lines'] = hashlib.sha256(json.dumps(inputs).encode()).digest()
                    else:
                        list(_timed(source))
                except _READ_ERRORS as error:
                    # A timeout decoding this recording is distinct from a timeout fetching the remaining batch.
                    diagnostics.note_read(error, doc.id)
                    raise
                except TranscriptPointerFetchError as error:
                    diagnostics.note_read(error, doc.id)
                    continue
                except (
                    TranscriptPointerError,
                    TranscriptSegmentsDecodeError,
                    KeyError,
                    TypeError,
                    ValueError,
                    OverflowError,
                ) as error:
                    reason = (
                        'transcript_unavailable'
                        if isinstance(error, TranscriptPointerError)
                        else 'damaged_deletion_evidence'
                    )
                    diagnostics.note(reason, doc.id)
                    if isolate_windows and versions is None and transaction is None:
                        loaded.unreadable_windows.extend(cut_windows(near[doc.id].to_dict()))
                    else:
                        loaded.incomplete = True
                else:
                    if lines:
                        loaded[doc.id] = source
                del near[doc.id]
            if pending:
                diagnostics.note('short_read', min(pending))
                pending.clear()
        if transaction is None and near:
            loaded.incomplete = loaded.retryable = True
        if memo is not None:
            memo.finish(found, not overflow and not unavailable(loaded))
        return loaded
    except _READ_ERRORS as error:
        diagnostics.note_read(error, next(iter(pending)) if len(pending) == 1 else None)
        if transaction is not None:
            raise
        if loaded is None:
            return None
        loaded.incomplete = loaded.retryable = True
        return loaded
    except (KeyError, TypeError, ValueError, OverflowError):
        if loaded is None or transaction is not None:
            return None
        loaded.incomplete = True
        return loaded


def for_row(sources, row):
    """Isolate unreadable recordings without repeating the page's probes for every card."""
    windows = getattr(sources, 'unreadable_windows', ())
    if not windows:
        return sources
    try:
        start, end = _row_window(row)
        if any(left < end and right > start for left, right in windows):
            return sources
    except (KeyError, TypeError, ValueError, OverflowError):
        return sources
    from copy import copy

    subset = copy(sources)
    subset.unreadable_windows = []
    return subset


def unavailable(sources):
    return (
        can_retry(sources) or getattr(sources, 'incomplete', False) or bool(getattr(sources, 'unreadable_windows', ()))
    )


def can_retry(sources):
    """Another read may tell what this one could not."""
    return sources is None or getattr(sources, 'retryable', False)


def defers_build(sources, eligible, now):
    """Wait for the evidence, but never longer than DEFER_AT_MOST after the oldest recording became due."""
    due = [r['v3_pending_since'] for r in eligible if r.get('v3_pending') and r.get('v3_pending_since')]
    return can_retry(sources) and bool(due) and now - min(map(instant, due)) < DEFER_AT_MOST


def copy_decision(mark, created, *, new_card=False):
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
    if new_card:
        return 'later'
    if not isinstance(created, datetime) or not created.tzinfo:
        return 'unavailable'
    accepted = mark.get('accepted')
    if not isinstance(accepted, datetime) or not accepted.tzinfo or created <= accepted:
        return 'prior_or_uncertain'
    return 'later'


def line_key(segment):
    return tuple(segment.get(k) for k in ('id', 'start', 'end', 'text', 'speaker_id_scope'))


def matching_lines(row, sources, *, builder=False):
    """Pure mapping from origin to whole copy lines on the absolute clock."""
    sync, unplaced = [], []
    result = {}
    for s, a, b in _timed(row):
        if not sync_repeats.is_sync(s, row):
            continue
        if a is None:
            span = instant(row['started_at']), instant(row.get('finished_at') or row['started_at'])
            if builder and sources and s.get('audio_alignment') == 'unplaced':
                unplaced.append((s, span))
            else:
                result.setdefault(None, {})[line_key(s)] = span
            continue
        sync.append(dict(start=a, end=b, text=s['text'], segment=s, conversation_id=row['id']))
    sync.sort(key=lambda line: line['start'])
    # A page may span months. Only compare groups that could reach a timed
    # sync line even after clock alignment. Keep the entire group when it
    # intersects, since dropping individual lines would change phrase order.
    reach = sync_repeats.WINDOW + timedelta(seconds=sync_offset.ANCHOR_REACH)
    covers = {}
    for rid, other in sources.items():
        if rid == row['id'] or rid in (row.get('v3_recording_ids') or ()):
            continue
        for cid, a, b, text in _cut_lines(other):
            covers.setdefault(cid, []).append((a, b, text))
    if sync and not builder:
        start, end = sync[0]['start'], max(line['end'] for line in sync)
        covers = {
            cid: lines
            for cid, lines in covers.items()
            if any(a - end <= reach and start - b <= reach for a, b, _ in lines)
        }
    for cid, lines in covers.items():
        candidates = [sync_repeats.Cover(a, b, text) for a, b, text in lines]
        # An unplaced line has no trustworthy offset. Require identical words on a nearby cut.
        for segment, (a, b) in unplaced:
            tokens = sync_repeats.Cover(a, b, segment['text']).tokens
            if tokens and any(
                c.tokens == tokens and c.start < b + sync_repeats.WINDOW and c.end > a - sync_repeats.WINDOW
                for c in candidates
            ):
                # The planner uses the stored offsets for claims even when playback is unplaced.
                start = a + timedelta(seconds=float(segment.get('start') or 0))
                end = a + timedelta(seconds=float(segment.get('end') or 0))
                result.setdefault(cid, {})[line_key(segment)] = (start, max(end, start + timedelta(microseconds=1)))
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


def _claimed(claim, a, b):
    if claim.get('start') is None or claim.get('end') is None:
        return True
    start, end = instant(claim['start']), instant(claim['end'])
    return start < b and max(end, start + timedelta(microseconds=1)) > a


def _published(row, existing):
    # A claim is an audio range. Its card can have gaps between the lines it actually published.
    for claim in row.get('claims') or ():
        card = existing.get(claim['conversation_id'])
        if not card or card.get('deleted'):
            continue
        segments = card.get('transcript_segments')
        if isinstance(segments, list):
            yield claim, {s['id'] for s in segments if s.get('id')}, {line_key(s) for s in segments if not s.get('id')}


CLAIM_HYDRATION_SECONDS = 5.0


def _preserve_published(uid, row, existing, omitted, hydrate_claims):
    from database import transcript_multipart
    from database.transcript_pointer import TranscriptPointerError

    # Only the stored transcript proves membership. The incoming lines cannot fill gaps in a claim.
    claimed = {
        c['conversation_id']
        for c in row['claims']
        if not existing.get(c['conversation_id'], {}).get('deleted')
        and any(_claimed(c, a, b) for a, b in omitted.values())
    }
    if not claimed:
        return True
    try:
        with transcript_multipart.use_read_deadline(transcript_multipart.ReadDeadline.start(CLAIM_HYDRATION_SECONDS)):
            if hydrate_claims is not None:
                hydrate_claims(uid, existing, (), claimed=claimed)
    except (
        Conflict,
        TranscriptPointerError,
        GoogleAPICallError,
        RetryError,
        OSError,
        ListReadBudgetExhausted,
        ValueError,
        TypeError,
    ):
        return False
    for claim, ids, keys in _published(row, existing):
        for key, (a, b) in list(omitted.items()):
            if _claimed(claim, a, b) and (key[0] in ids or key in keys):
                del omitted[key]
    return True


def selection(row, sources, *, card=None, existing=None, new_card=False):
    target = row if card is None else card
    ranges = own_windows(row, target.get('id')) if card is not None else cut_windows(row)
    # The prompt sees the same decoded rows we already selected before grouping.
    if not has_sync(row) or (existing is not None and '_v3_evidence' in row and not row.get('claims')):
        return ranges, {}
    if sources is None or getattr(sources, 'incomplete', False):
        DECISIONS.labels('unavailable').inc()
    if not sources:
        return ranges, {}
    created = target.get('_v3_created') if existing is not None else getattr(target, 'created', None)
    now = datetime.now(timezone.utc)
    omitted = {}
    for cid, lines in matching_lines(row, sources, builder=new_card or existing is not None).items():
        if new_card and cid not in sources.records and len(sources.records) >= 64:
            sources.incomplete = True
            continue
        mark = sources.record(cid)
        for key, (a, b) in lines.items():
            at = created
            if not new_card and existing is not None and card is None:
                # Background passes can contain both prior cards and first outlines.
                owners = {c['conversation_id'] for c in row.get('claims') or () if _claimed(c, a, b)}
                at = (
                    now
                    if not owners
                    else existing.get(next(iter(owners)), {}).get('_v3_created') if len(owners) == 1 else None
                )
            decision = copy_decision(mark, at, new_card=new_card)
            if decision == 'unavailable':
                # Shared by every projection in the export page, including project_card.
                sources.incomplete = True
            DECISIONS.labels(decision).inc()
            if decision == 'later' or (decision == 'unavailable' and mark is not None):
                omitted[key] = a, b
    return ranges, omitted


def _exclude_held(held, recordings, existing, eligible):
    # A card and its claimed sources must be replanned together. Leave the whole linked set untouched.
    while True:
        cards = {cid for cid, card in existing.items() if held.intersection(recording_ids(card))}
        cards.update(c['conversation_id'] for rid in held for c in recordings.get(rid, {}).get('claims') or ())
        linked = {rid for cid in cards for rid in recording_ids(existing.get(cid, {}))}
        linked.update(
            rid
            for rid, row in recordings.items()
            if any(c['conversation_id'] in cards for c in row.get('claims') or ())
        )
        if linked <= held:
            break
        held.update(linked)
    eligible[:] = [r for r in eligible if r['id'] not in held]
    for rid in held:
        recordings.pop(rid, None)
    for cid in cards:
        existing.pop(cid, None)
    return cards


RETRIES = 'v3_interval_retry_at'


def deferred_sources(state, page):
    """Use the lease already read for pending-page selection. Expiry makes each source eligible again."""
    if page is None:
        return frozenset()
    now = datetime.now(timezone.utc)
    page.interval_loaded = bool(state.get(RETRIES))
    page.interval_retries = {rid: at for rid, at in (state.get(RETRIES) or {}).items() if at > now}
    return frozenset(page.interval_retries)


def builder_evidence(uid, eligible, existing, recordings, *, derive, page=None, hydrate_claims=None):
    """Select unclaimed lines on decoded inputs before grouping. Never change stored speech."""
    fresh = [
        row
        for row in eligible
        if not derive
        and not shows_deletion(row)
        and isinstance(row.get('transcript_segments'), list)
        and has_sync(row)
        and all(c.get('start') is not None and c.get('end') is not None for c in row.get('claims') or ())
    ]
    versions = {} if fresh else None
    sources = evidence(uid, eligible, versions=versions)
    # A successful per-recording lookup must also supply its exact marker decisions to the outline.
    by_recording = dict.fromkeys(recordings, sources)
    held = set()
    now = datetime.now(timezone.utc)
    retries = {}
    for row in fresh:
        probe, local = versions, sources
        if len(fresh) > 1 and (local is None or (probe and probe.get('unread'))):
            # A failed transcript fetch may be outside this recording. Retry
            # once per distinct interval, keeping its own commit fence.
            try:
                window = _row_window(row, cards=False)
            except (KeyError, TypeError, ValueError, OverflowError):
                window = row['id']
            if window not in retries:
                probe = {}
                retries[window] = probe, evidence(uid, [row], versions=probe)
            probe, local = retries[window]
        if local and len(fresh) > 1:
            # Share marker reads, but a failed marker affects only rows matching that marker.
            local = copy(local)
        _, omitted = selection(row, local, existing=existing, new_card=True)
        if defers_build(local, [row], now):
            held.add(row['id'])
            continue
        if omitted and row.get('claims') and not _preserve_published(uid, row, existing, omitted, hydrate_claims):
            if defers_build(None, [row], now):
                held.add(row['id'])
                continue
            # Past the deadline, unverified membership cannot justify stripping claimed speech.
            for key, (a, b) in list(omitted.items()):
                if any(_claimed(c, a, b) for c in row['claims']):
                    del omitted[key]
        by_recording[row['id']] = local
        if probe and 'near' in probe:
            row['_v3_evidence'] = probe
        if omitted:
            row['_v3_exact_capture_input'] = True
            row['transcript_segments'] = [s for s in row['transcript_segments'] if line_key(s) not in omitted]
    selected = {row['id'] for row in fresh}
    for row in eligible:
        # The outline selects these lines later. Do not let it start on evidence that another read may complete.
        if row['id'] in selected or not has_sync(row) or not isinstance(row.get('transcript_segments'), list):
            continue
        if defers_build(None, [row], now):
            local = copy(sources)
            selection(row, local, existing=existing)
            if defers_build(local, [row], now):
                held.add(row['id'])
    if held:
        # Linked recordings must wake together and never past the earliest affected deadline.
        due = min(
            now + timedelta(minutes=5), *(instant(recordings[r]['v3_pending_since']) + DEFER_AT_MOST for r in held)
        )
        cards = _exclude_held(held, recordings, existing, eligible)
        if page is not None:
            page.interval_cards = cards
            page.interval_retries.update(dict.fromkeys(held, due))
    return by_recording, held


def check_builder_evidence(uid, recordings, client, transaction):
    checked = set()
    for row in recordings.values():
        # A settling recording contributes nothing to this plan and will be checked on its next pass.
        probe = row.get('_v3_evidence')
        if probe is None or id(probe) in checked or row.get('_v3_settle_until'):
            continue
        checked.add(id(probe))
        current = dict(probe)
        result = evidence(uid, [], client=client, versions=current, transaction=transaction)
        if result is None or current != probe:
            raise Conflict('source_changed')


def advance_evidence(recordings, rid, patch):
    """Advance only claims staged by our own batch. The next transaction checks the actual state."""
    if 'claims' not in patch:
        return
    for row in recordings.values():
        probe = row.get('_v3_evidence')
        if probe and rid in probe['near']:
            probe['near'][rid]['claims'] = patch['claims']
