"""Read-time privacy checks for existing media and operator or shared views."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Any, TypeGuard

from google.api_core.exceptions import GoogleAPICallError, RetryError
from prometheus_client import Counter

from database import conversation_tombstones, legal_holds
from database.conversation_merge_policy import TARGET_JOB
from database._client import get_firestore_client
from database.batch_account_authority_schema import recording_policy_denies
from database.conversation_disclosure import (
    CLEANED_AT,
    CLEAN_OF,
    LINE_FIELDS,
    MARKS_BESIDE,
    UNMARKED,
    UndecodedLines,
    disclose,
    project_intervals,
    recorded_no_speech,
    transcript_fits_card,
    unmarked_lines,
)
from database.conversation_markers import (
    BATCH_READ_SECONDS,
    ConversationMarkersUnavailable,
    deleted_ids,
    has_markers,
)
from database.conversation_revisions import firestore_revision_datetime
from database.conversations_v3_fence import ProcessingPersistenceFenced
from models.client_processing import PROJECTION_FAMILY_FIELDS
from utils.conversations import pre_pairing_quarantine as pairing
from utils.other.list_budget import ListReadBudget

# A read that failed. It never means that the conversation is gone.
READ_ERRORS = (GoogleAPICallError, RetryError, TimeoutError)

PAIRING_FIELDS = (
    'pre_pairing_quarantined',
    'home_hidden_reason',
    'capture_time_trust',
    'v3_derived',
    'manual_end',
    'client_device_id',
    'device_key',
    'capture_device_key',
    'started_at',
    'finished_at',
    pairing.OPENED_FIELD,
)


# How far a chain of merges is followed, and how many merged conversations the page of one card may ask about.
_MERGES_IN_A_ROW = 16
_MERGED_AT_MOST = 500

# A delete releases its claims right after it writes its marker. An older marker is not waited for.
_RELEASE_TIME = timedelta(minutes=10)


def pairing_allows(
    uid: str,
    row: dict[str, Any],
    *,
    firestore_client: Any = None,
    strict: bool = False,
    anchors: dict[Any, datetime | None] | None = None,
    budget: ListReadBudget | None = None,
) -> bool:
    """Old untrusted captures may predate the stored quarantine marker. ``strict`` raises a failed read.

    ``anchors`` keeps the anchor of each device, so the rows of a page share one account read.
    """
    if pairing.is_pre_pairing_quarantined(row):
        return False
    if row.get('capture_time_trust') != 'untrusted' or row.get('manual_end') or pairing.is_opened(row):
        return True
    try:
        anchors = {} if anchors is None else anchors
        device = tuple(row.get(key) for key in ('client_device_id', 'device_key', 'capture_device_key'))
        if any(value is not None and not isinstance(value, str) for value in device):
            return False
        if device not in anchors:
            anchors[device] = pairing.resolve_pairing_anchor(
                uid,
                recordings=[row],
                device_key=device[0],
                firestore_client=firestore_client,
                strict=strict,
                budget=budget,
            )
        anchor = anchors[device]
        if anchor is None or not any(pairing.utc_datetime(row.get(key)) for key in ('started_at', 'finished_at')):
            return False
        if row.get('v3_derived'):
            return not pairing.should_quarantine_derived(row, [row], anchor)
        return not pairing.should_quarantine_untrusted_conversation(row, anchor)
    except READ_ERRORS:
        if strict:
            raise
        return False
    except (ValueError, OverflowError):
        return False


_SOURCE_FIELDS = [
    'id',
    'recording',
    'owner_uid',
    'deleted',
    'v3_audio_erased',
    'v3_audio_purge_pending',
    'v3_claims_transferred_to',
    'sync_merged_into',
    'sync_merged_from',
    'is_locked',
    'claims',
    'deleted_spans',
    *PAIRING_FIELDS,
]


_Window = tuple[datetime, datetime]
# A row, and its deletion marker: the id a merge wrote there, or True.
_Source = tuple[dict[str, Any] | None, str | bool]
# Sources by id, deletion markers by path and pairing anchors by device, read once for a page of cards.
_Page = tuple[dict[str, _Source], dict[str, bool], dict[Any, datetime | None]]


def _interval(span: object) -> _Window:
    if not isinstance(span, dict):
        raise ValueError
    start, end = pairing.utc_datetime(span.get('start')), pairing.utc_datetime(span.get('end'))
    if start is None or end is None or start >= end:
        raise ValueError
    return start, end


def _claim_window(claim: dict[str, Any]) -> _Window:
    instant = pairing.utc_datetime(claim.get('start'))
    if instant is not None and instant == pairing.utc_datetime(claim.get('end')):
        # The planner claims a recording that added one single-instant word this way.
        return instant, instant
    return _interval(claim)


def _valid_id(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value) and '/' not in value


def _ids(values: object, key: str | None = None) -> set[str]:
    items = values if isinstance(values, list) else []
    if key:
        items = [item.get(key) for item in items if isinstance(item, dict)]
    return {item for item in items if _valid_id(item)}


# Why a save is refused for good: the text it was made from holds a deleted piece.
PIECE_DELETED = 'conversation_piece_deleted'

# Where the card is in the pipeline, never what was said: without it a client shows a recording
# that is still going as finished, and stops asking for news.
STATE_FIELDS = ('tile_state', 'home_step', 'v3_derived')
_PLAIN = ('visibility', 'source', 'discarded', *STATE_FIELDS)
# What the notes of a card say, without the tasks, events and claims that other readers act on.
_NOTES = ('title', 'overview', 'sections', 'emoji', 'category')
# Every other text a stored row has about the whole card. Each can retell a deleted line.
_RETELLS = (
    'apps_results',
    'plugins_results',
    'user_title',
    'user_overview',
    'user_corrections',
    'user_corrections_compressed',
    'live_summary',
    *PROJECTION_FAMILY_FIELDS,
)


class IntervalView(dict[str, Any]):
    """Output only. Never enrich this subset with stored derivatives of the entire card."""


class UnreadView(IntervalView):
    """Its lines cannot be read now, so nobody can tell whether a deletion reached them."""


class CardUnreadable(RuntimeError):
    """What was deleted from a card could not be read now. Ask again, and do not use its text until then."""


@dataclass(frozen=True)
class CardRead:
    # What may be shown. None: nothing, and asking again does not change that.
    view: dict[str, Any] | None
    # A deleted or withheld interval reaches the card or one of its lines.
    cut: bool = False
    # A deleted piece reaches one of the card's lines, or the card has none, or that cannot be told.
    # Make nothing from them.
    holds_deleted: bool = False
    # A delete is still releasing its claims. Until then it also seems to reach lines that stay.
    releasing: bool = False
    # Only a row awaiting its lines may be reconsidered after an empty result.
    needs_lines: bool = False


def _unmarked(row: dict[str, Any]) -> tuple[set[str], list[_Window]]:
    """The deleted lines the card itself names: by id, or a whole time when their words could not be read."""
    ids: set[str] = set()
    times: list[_Window] = []
    for mark in unmarked_lines(row):
        if named := _ids(mark.get('ids')):
            ids |= named
        else:
            times.append((mark['start'], mark['end']))
    return ids, times


def _line_id(line: object) -> str | None:
    found = line.get('id') if isinstance(line, dict) else None
    return found if isinstance(found, str) else None


def _lines(row: dict[str, Any]) -> list[Any] | None:
    """The lines of a card. None when they were not read, or not decoded: they could still hold a deleted one."""
    stored = row.get('transcript_segments')
    return stored if isinstance(stored, list) and not isinstance(stored, UndecodedLines) else None


def _without_ids(row: dict[str, Any], ids: set[str]) -> IntervalView | None:
    """The card less these lines, and less all that is about the whole of it. No clock is needed for that."""
    kept = [line for line in _lines(row) or [] if isinstance(line, dict) and _line_id(line) not in ids]
    if not kept:
        return None
    fields = ('id', 'recording', 'started_at', 'created_at', 'finished_at', 'status', *_PLAIN)
    view = IntervalView({key: row[key] for key in fields if key in row}, structured={'title': '', 'overview': ''})
    view['transcript_segments'] = [{key: line[key] for key in LINE_FIELDS if key in line} for line in kept]
    return view


def _windows(
    source: dict[str, Any],
    cid: str,
    others: dict[str, list[dict[str, Any]]],
    allowed: list[_Window],
    removed: list[_Window],
    reach: list[_Window],
    clean_of: object,
    clean: list[_Window],
) -> bool:
    claims = source.get('claims', [])
    deleted = source.get('deleted_spans', [])
    if not isinstance(claims, list) or not isinstance(deleted, list):
        raise ValueError
    for span in deleted:
        removed.append(_interval(span))
        if isinstance(clean_of, list) and _valid_id(gone := span.get('conversation_id')) and gone in clean_of:
            clean.append(removed[-1])
    mine: list[_Window] = []
    for claim in claims:
        if not isinstance(claim, dict) or not _valid_id(claim.get('conversation_id')):
            raise ValueError
        if claim['conversation_id'] != cid:
            others.setdefault(claim['conversation_id'], []).append(claim)
            continue
        mine.append(_claim_window(claim))
    allowed.extend(mine)
    if mine:
        reach.append((min(start for start, _ in mine), max(end for _, end in mine)))
    return bool(mine)


def _touches(claim: dict[str, Any], left: datetime, right: datetime) -> bool:
    start, end = pairing.utc_datetime(claim.get('start')), pairing.utc_datetime(claim.get('end'))
    return start is None or end is None or (start < right and end > left)


def _placed(line: Any) -> tuple[float, float] | None:
    """The seconds of a line from the start of its card, as ``project_intervals`` compares them. None: they do not say."""
    try:
        if any(isinstance(line[key], bool) or not math.isfinite(line[key]) for key in ('start', 'end')):
            return None
        left, right = sorted(float(line[key]) for key in ('start', 'end'))
    except (TypeError, KeyError, ValueError, OverflowError):
        return None
    return left, right


def _reaching(
    row: dict[str, Any], windows: list[_Window], marked: list[_Window] | None = None
) -> tuple[list[_Window], bool]:
    """The windows that reach this card, and whether one reaches a line of it or it has no lines.

    A line can run past the end of its card. A card that ends before it starts says nothing about its time.
    ``marked``: the times that the card itself names.
    """
    if not windows:
        return [], False
    start, end = pairing.utc_datetime(row.get('started_at')), pairing.utc_datetime(row.get('finished_at'))
    lines = [_placed(line) if start is not None else None for line in _lines(row) or []]
    found, holds = [], False
    for a, b in windows:
        inside = start is None or end is None or start > end or (a < end and b > start)
        left, right = ((at - (start or at)).total_seconds() for at in (a, b))
        on_line = any(line[0] < right and line[1] > left if line else inside for line in lines)
        # Nobody can tell on which side of an edge a word at a single instant was said. Where the card only ends at a
        # deletion, a word there is its own, unless the card names that time.
        on_edge = (inside or (a, b) in (marked or [])) and any(
            line and line[0] == line[1] and line[0] in (left, right) for line in lines
        )
        if inside or on_line or on_edge:
            found.append((a, b))
            holds = holds or on_line or on_edge or not lines
    return found, holds


def _is_pause(left: datetime, right: datetime, reach: list[_Window]) -> bool:
    """Each recording claims from its first line to its last, so the silence between two recordings has no claim.

    A hole inside one recording's own claims is still a boundary.
    """
    return (
        any(end <= left for _, end in reach)
        and any(start >= right for start, _ in reach)
        and not any(start < right and end > left for start, end in reach)
    )


def _claimed(segments: object, origin: datetime, windows: list[_Window]) -> bool:
    """Every line sits inside one claimed window, allowing for float rounding of its offsets."""
    if not isinstance(segments, list):
        return False
    bounds = [((a - origin).total_seconds() - 0.01, (b - origin).total_seconds() + 0.01) for a, b in windows]
    return all(any(a <= line['start'] and line['end'] <= b for a, b in bounds) for line in segments)


def _merged(windows: list[_Window], start: datetime, end: datetime) -> list[_Window]:
    """Ownership is continuous across touching windows; what is left between two is a boundary."""
    intervals: list[_Window] = []
    for left, right in sorted(windows):
        if left >= end or right <= start:
            continue
        left, right = max(left, start), min(right, end)
        if intervals and left <= intervals[-1][1]:
            previous, last = intervals[-1]
            intervals[-1] = (previous, max(last, right))
        else:
            intervals.append((left, right))
    return intervals


def _nothing_removed(row: dict[str, Any], removed: list[_Window], others: dict[str, list[dict[str, Any]]]) -> bool:
    """By time: no deletion reaches the card or a line of it. False also when that cannot be told.

    An app reads every live conversation of the account, so a late, missing or overlapping claim hides nothing from it.
    """
    start, end = pairing.utc_datetime(row.get('started_at')), pairing.utc_datetime(row.get('finished_at'))
    lines = row.get('transcript_segments')
    if start is None or end is None or start > end or not lines:
        return False
    claims = [claim for group in others.values() for claim in group]
    if any(pairing.utc_datetime(claim.get(key)) is None for claim in claims for key in ('start', 'end')):
        return False
    try:
        offsets = [(line['start'], line['end']) for line in lines]
        if any(not 0 <= a <= b for a, b in offsets):
            return False
        # A line can run past the end of its card.
        spots = [(start, end), *((start + timedelta(seconds=a), start + timedelta(seconds=b)) for a, b in offsets)]
    except (TypeError, KeyError, OverflowError):
        return False
    # A word at a single instant belongs to both sides of it.
    instant = timedelta(microseconds=1)
    low = min(a - instant if a == b else a for a, b in spots)
    high = max(b + instant if a == b else b for a, b in spots)
    return not any(a < high and b > low for a, b in removed)


def _merged_from(row: dict[str, Any]) -> list[str] | None:
    """The conversations the owner merged into this one, now or in an earlier merge. None if it does not say from what."""
    external = row.get('external_data')
    merge = external.get('merge_metadata') if isinstance(external, dict) else None
    if not merge:
        return []
    ids = merge.get('source_conversation_ids') if isinstance(merge, dict) else None
    earlier = merge.get('earlier_source_ids', []) if isinstance(merge, dict) else None
    if not isinstance(ids, list) or not ids or not isinstance(earlier, list):
        return None
    return [*ids, *earlier] if all(map(_valid_id, [*ids, *earlier])) else None


def _followed(sources: dict[str, _Source], rid: str) -> Iterator[dict[str, Any]]:
    """The row, then every row it was merged into."""
    for _ in range(_MERGES_IN_A_ROW):
        source = sources[rid][0] if rid in sources else None
        if source is None:
            return
        yield source
        if not _valid_id(target := source.get('sync_merged_into')):
            return
        rid = target


def _origins_kept(uid: str, row: dict[str, Any], page: _Page, client: Any, markers: Any) -> bool:
    """By origin: nothing merged into the card or into one of its recordings was deleted, whatever the times say.

    False also when that cannot be told. An app then gets nothing of the card. A merge removes its sources without a
    marker, or with one that names the merged card. Any other marker is the owner's. ``project_card`` checks the
    recordings themselves.
    """
    sources, deleted, anchors = page
    merged = _merged_from(row)
    used = [source for rid in _ids(row.get('v3_recording_ids')) for source in _followed(sources, rid)]
    donors = [item.get('sync_merged_from') or [] for item in (row, *used)]
    if merged is None or any(not isinstance(group, list) or not all(map(_valid_id, group)) for group in donors):
        return False
    if any(deleted[markers.document(rid).path] for group in donors for rid in group):
        return False
    # A source of an earlier merge moved into a card that is itself a source of this one.
    kept_in = {row['id'], *merged}
    for rid in merged:
        source, marker = sources[rid]
        if marker and marker not in kept_in or source and _withdrawn(uid, source, client, anchors):
            return False
        moved = any(step.get('sync_merged_into') in kept_in for step in _followed(sources, rid))
        if source and source.get('deleted') and not moved:
            return False
    return True


def _merge_kept(
    uid: str,
    cid: str,
    row: dict[str, Any],
    sources: dict[str, _Source],
    client: Any,
    user: Any,
    markers: Any,
    *,
    parts_checked: bool = False,
) -> bool:
    """``_origins_kept`` for a card that is read alone. A card that nothing was merged into costs no read.

    False also for one that would need too many. ``parts_checked`` leaves out what a person merged into the card:
    ``_ordinary_windows`` has judged each part of it.
    """
    if parts_checked:
        judged, listed = _merged_from(row) or [], row.get('sync_merged_from')
        left = [rid for rid in listed if rid not in judged] if isinstance(listed, list) else listed
        row = {**row, 'external_data': None, 'sync_merged_from': left}
    found = [source for source, _ in sources.values() if source]
    donors = set[str]().union(*(_ids(item.get('sync_merged_from')) for item in [row, *found]))
    if _merged_from(row) == [] and not any(item.get('sync_merged_from') for item in [row, *found]):
        return True
    sources, wanted = dict(sources), _ids(_merged_from(row))
    asked = set(donors)
    for _ in range(_MERGES_IN_A_ROW):
        wanted -= sources.keys()
        asked |= wanted
        if not wanted or len(asked) > _MERGED_AT_MOST:
            break
        sources.update(_load(client, user, [*wanted]))
        wanted = _ids([source for source, _ in sources.values()], 'sync_merged_into')
    if wanted - sources.keys() or len(donors) > _MERGED_AT_MOST:
        return False
    gone = deleted_ids(uid, donors, client=client)
    deleted = {markers.document(rid).path: rid in gone for rid in donors}
    return _origins_kept(uid, {**row, 'id': cid}, (sources, deleted, {}), client, markers)


HIDDEN_PARTS = Counter(
    'omi_conversation_merge_hidden_speech_total', 'Merged speech parts withheld on a read', ['reason']
)


def _knows_its_parts(row: dict[str, Any]) -> bool:
    """Whether ``_ordinary_windows`` can tell which words of the card came with which merged conversation."""
    details = row['external_data']['merge_metadata'].get('source_details') if _merged_from(row) else None
    typed = isinstance(details, list) and all(isinstance(detail, dict) and 'speech' in detail for detail in details)
    return bool(details) and typed


def _ordinary_windows(
    uid: str,
    row: dict[str, Any],
    merge: dict[str, Any],
    client: Any,
    user: Any,
    claims: list[_Window],
    deleted: list[_Window],
    unavailable: list[_Window],
    reads: list[datetime | None],
    neighbours: dict[str, list[dict[str, Any]]],
    hold_client: Any,
) -> list[_Window]:
    """Only the merge writer can identify a recording-free leaf. Its source row normally no longer exists."""
    ids = _merged_from(row)
    details = merge.get('source_details')
    if not ids or not isinstance(details, list) or not details or not all(isinstance(d, dict) for d in details):
        HIDDEN_PARTS.labels('unknown_kind').inc()
        return []
    if all('speech' not in detail for detail in details):
        return []
    if len(details) != len(_ids(details, 'id')) or _ids(details, 'id') != set(merge['source_conversation_ids']):
        HIDDEN_PARTS.labels('unknown_kind').inc()
        return []
    if not _valid_id(row.get(TARGET_JOB)):
        HIDDEN_PARTS.labels('unknown_kind').inc(len(details))
        return []
    start, end = pairing.utc_datetime(row.get('started_at')), pairing.utc_datetime(row.get('finished_at'))
    if start is None or end is None or start >= end:
        HIDDEN_PARTS.labels('missing_span' if start is None or end is None else 'invalid_span').inc()
        return []
    known = set(ids)
    candidates: list[tuple[_Window, list[str]]] = []
    protected: list[_Window] = []
    recording_claims = sorted(claims)
    for detail in details:
        speech = detail.get('speech')
        leaves = speech if isinstance(speech, list) else [detail]
        if not leaves:
            HIDDEN_PARTS.labels('unknown_kind').inc()
            return []
        for part in leaves:
            if not isinstance(part, dict):
                HIDDEN_PARTS.labels('unknown_kind').inc()
                return []
            kind = part.get('speech')
            left, right = (pairing.utc_datetime(part.get(key)) for key in ('started_at', 'finished_at'))
            if left is None or right is None or left >= right or left < start or right > end:
                reason = (
                    'missing_span'
                    if left is None or right is None
                    else ('invalid_span' if left >= right else 'outside_card')
                )
                HIDDEN_PARTS.labels(reason).inc()
                return []  # Without bounds, an overlap with another part cannot be excluded.
            via = part.get('via', [])
            if not isinstance(via, list) or not all(_valid_id(key) and key in known for key in (part.get('id'), *via)):
                HIDDEN_PARTS.labels('invalid_origin').inc()
                return []
            if kind != 'ordinary':
                if kind != 'v3':
                    protected.append((left, right))
                    HIDDEN_PARTS.labels('unknown_kind').inc()
                    continue
                # An overlap is safe only where this card already owns the recording time.
                cursor = left
                for a, b in recording_claims:
                    if a > cursor:
                        protected.append((cursor, min(a, right)))
                    cursor = max(cursor, b)
                    if cursor >= right:
                        break
                if cursor < right:
                    protected.append((cursor, right))
                continue
            chain = [part['id'], *via, detail['id']]
            candidates.append(((left, right), chain))
    if not candidates:
        return []
    try:
        hold = legal_holds.read_legal_hold(uid, firestore_client=hold_client, timeout=BATCH_READ_SECONDS)
    except legal_holds.LegalHoldAuthorityUnavailable:
        hold = {'active': True}
    origins = _load(client, user, [key for _, chain in candidates for key in chain], reads=reads)

    # Check every part before granting any. Only a marker changes recording coverage.
    eligible = []
    blocked = list(unavailable)
    for window, chain in candidates:
        kept_in = (row['id'], *chain)
        sources = [origins[key] for key in chain]
        if any(marker and marker not in kept_in for _, marker in sources):
            deleted.append(window)
            reason = 'source_deleted'
        elif hold and hold['active']:
            reason = 'legal_hold'
        elif any(
            source is not None
            and (
                _withdrawn(uid, source, client)
                or source.get('deleted_spans')
                or source.get('deleted')
                and (not _valid_id(target := source.get('sync_merged_into')) or target not in kept_in)
            )
            for source, _ in sources
        ):
            reason = 'source_unavailable'
            blocked.append(window)
        elif any(source is not None and not source.get('deleted') for source, _ in sources):
            reason = 'source_present'
            blocked.append(window)
        else:
            eligible.append(window)
            continue
        HIDDEN_PARTS.labels(reason).inc()

    allowed = []
    for left, right in eligible:
        if any(a < right and b > left for a, b in deleted):
            reason = 'deleted_time'
        elif any(a < right and b > left for a, b in blocked):
            reason = 'unavailable'
        elif any(a < right and b > left for a, b in protected):
            reason = 'v3_overlap'
        elif any(_touches(claim, left, right) for group in neighbours.values() for claim in group):
            reason = 'neighbour_claim'
        else:
            allowed.append((left, right))
            continue
        HIDDEN_PARTS.labels(reason).inc()
    return allowed


def _project(
    row: dict[str, Any],
    allowed: list[_Window],
    cuts: list[_Window],
    withheld: bool,
    reach: list[_Window],
    elsewhere: list[dict[str, Any]],
    clean: list[_Window],
    named: set[str],
    marked: list[_Window],
) -> dict[str, Any] | None:
    """``named``: the ids of deleted lines among those of the card. ``marked``: the deleted times it names."""
    if not allowed:
        return None
    start, end = pairing.utc_datetime(row.get('started_at')), pairing.utc_datetime(row.get('finished_at'))
    if start is None or end is None or start >= end:
        return None

    def spans(windows: list[_Window]) -> list[dict[str, Any]]:
        return [dict(start=a, end=b) for a, b in windows]

    # A gap is a boundary even if no stored word happens to cross it, unless it is only the
    # pause between two recordings.
    intervals = _merged(allowed, start, end)
    if not intervals:
        return None

    def whole(owned: list[_Window]) -> bool:
        return (
            owned[0][0] == start
            and owned[-1][1] == end
            and all(_is_pause(a[1], b[0], reach) for a, b in zip(owned, owned[1:]))
            # Joining across a pause needs a card no other conversation claims any part of.
            and (len(owned) == 1 or not any(_touches(claim, start, end) for claim in elsewhere))
            and not withheld
        )

    segments = row.get('transcript_segments')
    if named and isinstance(segments, list):
        row = {**row, 'transcript_segments': [line for line in segments if _line_id(line) not in named]}
    if (
        whole(intervals)
        and not cuts
        and not named
        and (
            recorded_no_speech(row)
            or transcript_fits_card(segments, (end - start).total_seconds())
            and _claimed(segments, start, intervals)
        )
    ):
        return row
    owned = spans([w for w in intervals if w[0] < w[1]])
    result = project_intervals(row, spans(cuts), claims=owned, points=bool(named) or any(cut in marked for cut in cuts))
    if not result.row:
        return None
    view = IntervalView(result.row, structured={'title': '', 'overview': ''})
    view.update({k: row[k] for k in _PLAIN if k in row})
    # The title and summary were written again without the deleted words, and every stored line is shown.
    if (
        all(cuts.count(cut) == clean.count(cut) for cut in cuts)
        and isinstance(segments, list)
        and len(result.row['transcript_segments']) == len(segments)
        and whole(_merged([*allowed, *clean], start, end))
    ):
        stored = row.get('structured')
        view['structured'].update({k: v for k, v in stored.items() if k in _NOTES} if isinstance(stored, dict) else {})
    return view


def _revision(doc: Any) -> datetime | None:
    return firestore_revision_datetime(getattr(doc, 'update_time', None))


def _stamp(view: dict[str, Any], row: dict[str, Any], reads: list[datetime | None]) -> None:
    """Deleting a piece writes the recording and a marker, never this card, so its own revision would not move.

    The latest write among the documents behind the view does, and a plain read leaves it alone. The Mac
    replaces its whole copy when an answer has a revision, so what the owner set on the card goes along.
    """
    view.update({key: row[key] for key in ('starred', 'folder_id') if key in row})
    if own := pairing.utc_datetime(row.get('updated_at')):
        view['updated_at'] = max([own, *(at for at in reads if at)])


def _load(
    client: Any, user: Any, ids: list[str], *, reads: list[datetime | None] | None = None, **limits: Any
) -> dict[str, _Source]:
    docs, markers = user.collection('conversations'), user.collection('deleted_conversations')
    pairs = [(docs.document(rid), markers.document(rid)) for rid in dict.fromkeys(ids)]
    refs = [ref for pair in pairs for ref in pair]
    snapshots = client.get_all(refs, field_paths=_SOURCE_FIELDS, **limits)
    rows: dict[str, dict[str, Any] | None] = {
        doc.reference.path: {**(doc.to_dict() or {}), 'updated_at': _revision(doc)} if doc.exists else None
        for doc in snapshots
    }
    if reads is not None:
        reads.extend(row['updated_at'] for row in rows.values() if row)
    found = [(ref.id, rows[ref.path], rows[marker.path]) for ref, marker in pairs]
    return {rid: (row, marker is not None and (marker.get('sync_merged_into') or True)) for rid, row, marker in found}


def _load_page(client: Any, user: Any, ids: list[str], budget: ListReadBudget | None = None) -> dict[str, _Source]:
    """A hundred ids at a time. Each batch has the time limit of a marker read and two attempts."""
    limits: dict[str, Any] = dict(retry=None, timeout=BATCH_READ_SECONDS)
    sources: dict[str, _Source] = {}
    for start in range(0, len(ids), 100):
        batch = ids[start : start + 100]
        for attempt in range(2):
            if budget is not None:
                limits['timeout'] = min(BATCH_READ_SECONDS, budget.rpc_timeout())
                budget.charge(2 * len(batch))
            try:
                sources.update(_load(client, user, batch, **limits))
                break
            except READ_ERRORS:
                if attempt:
                    raise
    return sources


def _withdrawn(
    uid: str, source: dict[str, Any], client: Any, anchors: dict[Any, datetime | None] | None = None
) -> bool:
    return bool(
        source.get('v3_audio_erased')
        or source.get('v3_audio_purge_pending')
        or source.get('is_locked')
        or not pairing_allows(uid, source, firestore_client=client, strict=True, anchors=anchors)
    )


def _only_locked(
    uid: str, source: dict[str, Any], marker: Any, client: Any, anchors: dict[Any, datetime | None] | None = None
) -> bool:
    """Withheld by the plan alone. Nobody deleted it."""
    return bool(source.get('is_locked')) and not (
        marker
        or source.get('deleted')
        or source.get('v3_claims_transferred_to')
        or _withdrawn(uid, {**source, 'is_locked': False}, client, anchors)
    )


def _resolve_source(
    uid: str,
    rid: str,
    client: Any,
    user: Any,
    sources: dict[str, _Source],
    anchors: dict[Any, datetime | None] | None = None,
) -> tuple[dict[str, Any] | None, bool, bool]:
    """Follow only same-owner merge donors with reciprocal live lineage.

    Returns the recording, whether it is unavailable, and whether that is because it was deleted.
    """
    seen: set[str] = set()
    for _ in range(16):
        if rid in seen:
            raise ValueError
        if rid not in sources:
            sources.update(_load(client, user, [rid]))
        source, marker = sources[rid]
        if source is None and not marker and not seen:
            return None, False, False
        if not isinstance(source, dict) or source.get('id', rid) != rid or source.get('owner_uid', uid) != uid:
            raise ValueError
        erased = marker or source.get('v3_audio_erased') or source.get('v3_audio_purge_pending')
        blocked = marker or _withdrawn(uid, source, client, anchors)
        target = source.get('sync_merged_into')
        if target or seen:
            if blocked:
                raise ValueError
            if target:
                if (
                    not _valid_id(target)
                    or not source.get('deleted')
                    or source.get('deleted_spans')
                    or source.get('v3_claims_transferred_to', target) != target
                ):
                    raise ValueError
                seen.add(rid)
                rid = target
                continue
            lineage = source.get('sync_merged_from')
            if (
                source.get('deleted')
                or not isinstance(lineage, list)
                or not all(_valid_id(x) for x in lineage)
                or not seen.issubset(lineage)
            ):
                raise ValueError
        if source.get('recording') is not True:
            raise ValueError
        gone = bool(erased or source.get('deleted'))
        return source, bool(blocked or gone or source.get('v3_claims_transferred_to')), gone
    raise ValueError


def _owner_text(row: dict[str, Any]) -> IntervalView:
    # Keep an existing owner view on legacy records without a reciprocal index.
    # Never turn an uncertain reference into authority to read additional media.
    fields = (
        'id',
        'created_at',
        'started_at',
        'finished_at',
        'status',
        'source',
        'visibility',
        'discarded',
        'structured',
        'transcript_segments',
        *STATE_FIELDS,
    )
    return IntervalView({key: row[key] for key in fields if key in row})


def project_card(
    uid: str,
    cid: str,
    row: dict[str, Any],
    *,
    firestore_client: Any = None,
    owner: bool = False,
    resolved_merges: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """What may be shown of a card. None also when that cannot be read now (``read_card`` tells the two apart)."""
    try:
        card = read_card(uid, cid, row, firestore_client=firestore_client, owner=owner, resolved_merges=resolved_merges)
    except CardUnreadable:
        return None
    return card.view


def _less_named_lines(row: dict[str, Any], named: set[str], *, listed: bool, dated: bool) -> CardRead:
    """A card without recordings, less the lines it names itself. ``dated``: it replaces the copy a client holds."""
    if not named:
        return CardRead(row)
    if listed and 'transcript_segments' not in row:
        return CardRead(None, needs_lines=True)
    shorter = _without_ids(row, named)
    if shorter is not None and dated:
        _stamp(shorter, row, [])
    return CardRead(shorter, cut=True, holds_deleted=True)


def read_card(
    uid: str,
    cid: str,
    row: dict[str, Any],
    *,
    firestore_client: Any = None,
    owner: bool = False,
    resolved_merges: dict[str, str] | None = None,
    page: _Page | None = None,
    listed: bool = False,
) -> CardRead:
    """Verify live reciprocal sources with masked reads, then check each card segment.

    With ``page`` an app gets nothing of a card if one of its recordings was deleted or is missing, the card as stored
    if no deleted time and no locked recording reaches it, and otherwise only the lines the check leaves. Its owner
    gets the card as stored if nothing was taken from it. No view of a ``listed`` one, read without its lines, means
    that only they can tell. Without ``page`` a stranger gets nothing of a card that a deleted conversation was merged
    into, as an app does, unless the card knows which words are from which conversation.
    """
    ids = row.get('v3_recording_ids')
    ids_out, times_out = _unmarked(row)
    stored = _lines(row)
    named = ids_out & set(map(_line_id, stored)) if stored is not None else ids_out
    # A page has asked by now what was merged into its cards.
    asks_origins = page is None and not owner
    if ids is None or ids == []:
        merged = _merged_from(row) != [] or row.get('sync_merged_from')
        if not times_out and not (asks_origins and merged):
            return _less_named_lines(row, named, listed=listed, dated=owner or page is None)
        ids = []
    if not isinstance(ids, list) or not all(_valid_id(rid) and rid != cid for rid in ids):
        return CardRead(None, holds_deleted=True)
    external = row.get('external_data')
    merge = external.get('merge_metadata') if page is None and isinstance(external, dict) else None
    if merge and row.get('deleted'):
        return CardRead(None, holds_deleted=True)
    releasing = False
    try:
        client = firestore_client if firestore_client is not None else get_firestore_client()
        user = client.collection('users').document(uid)
        markers = user.collection('deleted_conversations')
        sources = page[0] if page else _load(client, user, ids) if ids else {}
        anchors = page[2] if page else None
        others: dict[str, list[dict[str, Any]]] = {}
        allowed: list[_Window] = []
        deleted: list[_Window] = []
        unavailable: list[_Window] = []
        reach: list[_Window] = []
        shared: list[_Window] = []
        elsewhere: list[dict[str, Any]] = []
        clean: list[_Window] = []
        redirects: dict[str, str] = {}
        reads: list[datetime | None] = []
        withheld = uncertain = missing = withdrawn = False
        for rid in dict.fromkeys(ids):
            source, blocked, gone = _resolve_source(uid, rid, client, user, sources, anchors)
            if source is None:
                uncertain = missing = True
                continue
            if blocked:
                # An unavailable source can only be isolated with authoritative bounds.
                bounds = _interval(dict(start=source.get('started_at'), end=source.get('finished_at')))
                (deleted if gone else unavailable).append(bounds)
                withheld = True
                marker = sources.get(str(source.get('id')), (None, True))[1]
                if page and not owner and _only_locked(uid, source, marker, client, anchors):
                    # Its words are withheld, but what the owner deleted from it still counts.
                    _windows(source, cid, others, [], deleted, [], None, [])
                else:
                    withdrawn = True
            elif not _windows(source, cid, others, allowed, deleted, reach, row.get(CLEAN_OF), clean):
                uncertain = True
            elif _valid_id(target := source.get('id')) and target != rid:
                redirects[rid] = target
            reads.append(source['updated_at'])
        if not ids:
            # A card without recordings is its own authority: only the lines it names itself are taken from it.
            if asks_origins and not _merge_kept(uid, cid, row, sources, client, user, markers):
                return CardRead(None)
            if not times_out:
                return _less_named_lines(row, named, listed=listed, dated=True)
            allowed.append(_interval(dict(start=row.get('started_at'), end=row.get('finished_at'))))
        deleted.extend(times_out)
        if others:
            # Intent can precede claim removal. A partial batch response is not clearance.
            refs = [markers.document(other) for other in others]
            found = [] if page else list(client.get_all(refs, field_paths=['id']))
            intents = page[1] if page else {doc.reference.path: doc.exists for doc in found}
            marked = [at for doc in found if doc.exists and (at := _revision(doc))]
            releasing = any(datetime.now(timezone.utc) - at < _RELEASE_TIME for at in marked)
            reads.extend(_revision(doc) for doc in found)
            for ref in refs:
                if intents[ref.path]:
                    deleted.extend(_interval(claim) for claim in others[ref.id])
                    continue
                for claim in others[ref.id]:
                    # A line can straddle two live conversations. That hides nothing from the person who owns both.
                    if owner and claim.get('start') and claim.get('end'):
                        shared.append(_claim_window(claim))
                    else:
                        elsewhere.append(claim)
        if page and not owner:
            if withdrawn or missing:
                return CardRead(None)
            if not withheld and not named and _nothing_removed(row, deleted, others):
                return CardRead(row)
        if listed and withheld and not allowed:
            return CardRead(None, holds_deleted=bool(deleted))
        if ids and isinstance(merge, dict) and merge:
            ordinary = _ordinary_windows(
                uid, row, merge, client, user, allowed, deleted, unavailable, reads, others, firestore_client
            )
            if uncertain and ordinary:
                HIDDEN_PARTS.labels('uncertain_recording').inc(len(ordinary))
            else:
                allowed.extend(ordinary)
                reach.extend(ordinary)
        removed = [*deleted, *unavailable]
        if listed and (removed or ids_out) and 'transcript_segments' not in row:
            return CardRead(None, needs_lines=True)
        cuts, _ = _reaching(row, removed, times_out)
        _, holds_deleted = _reaching(row, deleted, times_out)
        # What was said in a time that the card itself names could not be read. A line of it can hold the words.
        holds_deleted = holds_deleted or any(cut in times_out for cut in cuts)
        # A deletion elsewhere in the same recording says nothing about this card.
        clear = not withheld and not cuts and not named
        if clear and (page and owner or not ids):
            return CardRead(row)
        if uncertain:
            view = _owner_text(row) if owner and clear else None
        else:
            view = _project(row, [*allowed, *shared], cuts, withheld, reach, elsewhere, clean, named, times_out)
        if asks_origins and ids and view is not None:
            # A reduced view has no title or summary, and none of the words of a merged part that is gone.
            checked = view is not row and _knows_its_parts(row)
            if not _merge_kept(uid, cid, row, sources, client, user, markers, parts_checked=checked):
                return CardRead(None)
        if view is not None and view is not row:
            if (cuts or named) and (owner or page is None):
                # A cut must supersede the cached full card, including on the owner's list.
                _stamp(view, row, reads)
            elif page is None and owner and not uncertain:
                # Keep the card's revision for a temporary boundary so the full view can replace it.
                _stamp(view, row, [])
        if view is row and resolved_merges is not None:
            resolved_merges.update(redirects)
        return CardRead(view, bool(cuts or named), bool(holds_deleted or named), releasing)
    except (*READ_ERRORS, KeyError, ConversationMarkersUnavailable) as error:
        raise CardUnreadable from error
    except (ValueError, OverflowError):
        return CardRead(None, holds_deleted=True, releasing=releasing)


def without_named_lines(row: dict[str, Any], *, one_hidden: bool = False) -> dict[str, Any]:
    """A stored row less the deleted lines it names. It reads nothing, so a list can ask for each of its rows.

    As on the card's own page, a deleted time that reaches the card takes its title and summary, also between two lines:
    the words there could not be read. So do named lines when the row came without its lines, and when
    ``one_hidden``: the stored row holds one that this view of it leaves out already.
    """
    ids, times = _unmarked(row)
    if not ids and not times:
        return row
    stored = _lines(row)
    kept = None if stored is None else [line for line in stored if _line_id(line) not in ids]
    reached, said = _reaching({**row, 'transcript_segments': kept}, times, times)
    if said and kept:
        cuts = [dict(start=a, end=b) for a, b in times]
        # The clock that told whether a time reaches a line. Without one no line has a place.
        timed = {**row, 'started_at': pairing.utc_datetime(row.get('started_at')), 'recorded_start': None}
        shown = project_intervals({**timed, 'transcript_segments': kept}, cuts, points=True).row
        kept = shown['transcript_segments'] if shown else []
    if not reached and not one_hidden and (not ids if kept is None else kept == stored):
        return row
    rest = {key: value for key, value in row.items() if key not in _RETELLS}
    return {
        **rest,
        **({} if kept is None else {'transcript_segments': kept}),
        'structured': {'title': '', 'overview': ''},
    }


def _marked_now(uid: str, cid: str, row: dict[str, Any]) -> dict[str, Any]:
    """The row with what its stored copy says by now of the deletions beside it."""
    client = get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(cid)
    stored = next((doc.to_dict() or {} for doc in client.get_all([ref], field_paths=MARKS_BESIDE) if doc.exists), row)
    return {**row, **{key: stored.get(key) for key in MARKS_BESIDE}}


def refuse_deleted_row(uid: str, cid: str, row: dict[str, Any], now: dict[str, Any]) -> None:
    """Raises when the text of ``row`` can hold what was deleted, as the stored copy of today (``now``) tells it."""
    try:
        card = read_card(uid, cid, now, owner=True)
    except CardUnreadable as error:
        raise ProcessingPersistenceFenced('deletion_state_unreadable') from error
    # Lines were taken out of the stored copy since: the save would put them back.
    if now.get(CLEANED_AT) != row.get(CLEANED_AT):
        raise ProcessingPersistenceFenced(PIECE_DELETED)
    if card.holds_deleted:
        raise ProcessingPersistenceFenced('deletion_state_unreadable' if card.releasing else PIECE_DELETED)


def refuse_deleted_text(uid: str, cid: str, row: dict[str, Any]) -> Callable[[Any], None]:
    """The check just before the save: a piece can be deleted while the model reads the text of ``row``."""

    def check(_conversation: Any) -> None:
        try:
            now = _marked_now(uid, cid, row)
        except READ_ERRORS as error:
            raise ProcessingPersistenceFenced('deletion_state_unreadable') from error
        refuse_deleted_row(uid, cid, row, now)

    return check


def is_visible(
    uid: str,
    cid: str | None,
    row: dict[str, Any],
    *,
    marked: bool | None = None,
    strict: bool = False,
    anchors: dict[Any, datetime | None] | None = None,
) -> bool:
    """A deletion marker revokes access even if the document still exists.

    ``marked`` is that marker, already read. ``strict`` raises a failed read.
    """
    if cid is None or not _valid_id(cid):
        return False
    if row.get('deleted') or row.get('v3_audio_erased') or row.get('v3_audio_purge_pending'):
        return False
    if marked is not None:
        return not marked and pairing_allows(uid, row, strict=True, anchors=anchors)
    try:
        return pairing_allows(uid, row, strict=strict, anchors=anchors) and not conversation_tombstones.is_deleted(
            uid, cid
        )
    except READ_ERRORS:
        if strict:
            raise
        return False


def visible_cards(
    uid: str,
    rows: list[dict[str, Any]],
    *,
    owner: bool = False,
    load: Callable[[list[str]], list[dict[str, Any]]] | None = None,
    budget: ListReadBudget | None = None,
) -> list[dict[str, Any]]:
    """What a reader may see of a page: ``is_visible``, then ``project_card``, with the reads of the page in batches.

    An app gets nothing of a conversation if something it was made from was deleted.

    Rows need ``v3_recording_ids``, ``started_at``, ``finished_at``, the decoded ``transcript_segments`` and, unless
    the reader is the owner, ``external_data`` and ``sync_merged_from``. A query that leaves out ``v3_recording_ids``
    gets nothing cut. Raises ConversationMarkersUnavailable if a source, a deletion marker or the pairing of an
    account cannot be read. A plan lock never overrides a refusal. The caller withholds a locked row's text.

    When a removed or withheld interval may reach a listed row, ``load`` reads it with its lines and the same
    visibility check runs once more on that snapshot. Only a partial cut with visible lines keeps a blank title.
    """
    if not rows:
        return []
    client = get_firestore_client()
    user = client.collection('users').document(uid)
    markers = user.collection('deleted_conversations')
    sources: dict[str, _Source] = {}
    listed = {row.get('id'): row for row in rows if owner and 'transcript_segments' not in row}
    cut: set[str] = set()
    needs_lines: set[str] = set()
    anchors: dict[Any, datetime | None] = {}

    def project(row: dict[str, Any]) -> dict[str, Any] | None:
        cid, locked = row['id'], bool(row.get('is_locked'))
        if locked and not owner:
            return row
        try:
            card = read_card(uid, cid, row, firestore_client=client, owner=owner, page=page, listed=cid in listed)
            view = card.view
            if card.needs_lines:
                needs_lines.add(cid)
            if card.cut and card.holds_deleted:
                cut.add(cid)
        except CardUnreadable as error:
            if isinstance(error.__cause__, (*READ_ERRORS, KeyError)):
                raise error.__cause__
            raise
        if not locked or view is None or view is row:
            return view
        return blank(row, transcript_segments=[])

    def blank(row: dict[str, Any], **changes: Any) -> IntervalView:
        view = _owner_text({**row, 'structured': {'title': '', 'overview': ''}, **changes})
        # Only a deletion makes it newer than the card. A client would keep it over a card that comes back.
        gone = row.get('id') in cut or row.get('id') in deleted
        read = [sources[rid][0] for rid in _ids(row.get('v3_recording_ids')) if gone and rid in sources]
        _stamp(view, row, [source['updated_at'] for source in read if source])
        if row.get('is_locked'):
            view['is_locked'] = True
        return view

    try:
        # Only source-free rows can be cleared by a marker probe alone.
        if (
            budget is None
            and len(listed) == len(rows)
            and not any('v3_recording_ids' in row or UNMARKED in row for row in rows)
            and not has_markers(uid, client=client)
        ):
            return [row for row in rows if is_visible(uid, row.get('id'), row, marked=False, anchors=anchors)]
        wanted = set[str]().union(*(_ids(row.get('v3_recording_ids')) for row in rows))
        # What was merged into a card or its recordings. The owner's view does not ask.
        wanted.update(*(_ids(_merged_from(row)) for row in rows if not owner))
        while wanted := wanted - sources.keys():
            loaded = _load_page(client, user, [*wanted], budget)
            if owner:
                # The plan is asked on the card. A locked recording under an open card takes nothing from its owner.
                loaded = {
                    rid: (source and {**source, 'is_locked': False}, mark) for rid, (source, mark) in loaded.items()
                }
            sources.update(loaded)
            # The claims of a merged recording are on the one it was merged into.
            wanted = _ids([source for source, _ in sources.values()], 'sync_merged_into')
        found = [source for source, _ in sources.values() if source]
        cids = _ids(rows, 'id').union(*(_ids(source.get('claims'), 'conversation_id') for source in found))
        cids.update(*(_ids(item.get('sync_merged_from')) for item in [*rows, *found] if not owner))
        deleted = deleted_ids(uid, cids, client=client, budget=budget)
        if budget is not None:
            # Fill the same per-device cache used below under the search deadline.
            for item in [*rows, *found]:
                pairing_allows(uid, item, firestore_client=client, strict=True, anchors=anchors, budget=budget)
        page = sources, {markers.document(cid).path: cid in deleted for cid in cids}, anchors
        shown = [
            row
            for row in rows
            if is_visible(uid, row.get('id'), row, marked=row.get('id') in deleted, anchors=anchors)
            and (owner or _origins_kept(uid, row, page, client, markers))
        ]
        cards = {row['id']: project(row) for row in shown}
        near = [row for row in shown if row['id'] in needs_lines]
        if near and load:
            # A reload can change both the card and its sources. Verify that snapshot in its own batch.
            full = load([row['id'] for row in near])
            for view in visible_cards(uid, full, owner=owner, budget=budget):
                cards[view['id']] = view
        else:
            for row in near:
                # Locked multipart words are intentionally absent. A retry cannot recover them.
                if not row.get('is_locked'):
                    cards[row['id']] = UnreadView(blank(row))
    except (*READ_ERRORS, KeyError) as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    return [card for row in shown if (card := cards[row['id']]) is not None]


def uncut(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cards that have their title, or one written again. Raises ConversationMarkersUnavailable if that cannot be
    told now."""
    if any(isinstance(card, UnreadView) for card in cards):
        raise ConversationMarkersUnavailable('Conversation lines unavailable')
    return [card for card in cards if not isinstance(card, IntervalView) or (card.get('structured') or {}).get('title')]


def audio_allowed(uid: str, cid: str, row: dict[str, Any], *, trim_source: bool = False) -> bool:
    if row.get('id', cid) != cid or row.get('owner_uid', uid) != uid:
        return False
    if row.get('record_audio_removal_pending') or row.get('v3_pending') or recording_policy_denies(row):
        return False
    if not is_visible(uid, cid, row):
        return False
    # The V3 renderer validates and subtracts spans on the audio clock. Keep
    # the claimant checks even before deletion intent has produced a span.
    authority = {'recording': True, 'claims': row.get('claims')} if trim_source else row
    return disclose(uid, authority).row is authority
