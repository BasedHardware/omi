"""Read-time privacy checks for existing media and operator or shared views."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict, TypeGuard

from google.api_core.exceptions import DeadlineExceeded, GoogleAPICallError, RetryError

from database import conversation_tombstones, legal_holds, memory_source_diagnostics as diagnostics
from database.conversation_merge_policy import unsafe_speech
from utils.conversations import disclosure_probes, merge_speech
from database._client import get_firestore_client
from database.batch_account_authority_schema import recording_policy_denies
from database.conversation_disclosure import (
    ERASURE_FIELDS as _ERASURE_FIELDS,
    WITHDRAWAL_FIELDS,
    withdrawn,
    cut_windows,
    disclose,
    project_intervals,
    recorded_no_speech,
    transcript_fits_card,
)
from database.conversation_markers import (
    BATCH_READ_SECONDS,
    ConversationMarkersUnavailable,
    MarkerReadUnavailable,
    deleted_ids,
    has_markers,
)
from database.conversation_revisions import firestore_revision_datetime
from database.conversations_v3_fence import ProcessingPersistenceFenced
from utils.conversations import pre_pairing_quarantine as pairing
from database import conversation_disclosure
from utils.conversations import recording_intervals as copies
from database.recording_cuts import SEND_BLOCKED, shows_deletion
from utils.other.list_budget import ListReadBudget, budgeted_get_all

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
_MERGED_AT_MOST = merge_speech.LIMIT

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
    'v3_pending',
    *WITHDRAWAL_FIELDS,
    'v3_claims_transferred_to',
    'v3_recording_ids',
    'sync_merged_into',
    'sync_merged_from',
    'is_locked',
    'claims',
    'deleted_spans',
    'sync_content_revision',
    'has_sync_speech',
    'record_lane_owner',
    'sync_live_target',
    SEND_BLOCKED,
    *PAIRING_FIELDS,
]


LIVE_SOURCE_FIELDS = tuple(_SOURCE_FIELDS)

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


class IntervalView(dict[str, Any]):
    """Output only. Never enrich this subset with stored derivatives of the entire card."""

    photo_ranges: list[_Window]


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
    # Notes were admitted through this card's claim on a source that is also listed.
    listed_source: bool = False


def _windows(
    source: dict[str, Any],
    cid: str,
    others: dict[str, list[dict[str, Any]]],
    allowed: list[_Window],
    removed: list[_Window],
    reach: list[_Window],
) -> bool:
    claims = source.get('claims', [])
    if not isinstance(claims, list):
        raise ValueError
    removed.extend(conversation_disclosure.own_windows(source, cid))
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


def _placed(line: Any, start: Any) -> _Window | None:
    """Where a line lies, or None when its times do not say."""
    try:
        left, right = sorted(start + timedelta(seconds=line[key]) for key in ('start', 'end'))
    except (TypeError, KeyError, ValueError, OverflowError):
        return None
    return left, right


def _reaching(row: dict[str, Any], windows: list[_Window]) -> tuple[list[_Window], bool]:
    """The windows that reach this card, and whether one reaches a line of it or it has no lines.

    A line can run past the end of its card.
    """
    if not windows:
        return [], False
    start, end = pairing.utc_datetime(row.get('started_at')), pairing.utc_datetime(row.get('finished_at'))
    stored = row.get('transcript_segments')
    lines = [_placed(line, start) for line in stored] if isinstance(stored, list) else []
    found, holds = [], False
    for a, b in windows:
        inside = start is None or end is None or (a < end and b > start)
        on_line = any(line[0] < b and line[1] > a if line else inside for line in lines)
        if inside or on_line:
            found.append((a, b))
            holds = holds or on_line or not lines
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
    if len(ids) + len(earlier) > _MERGED_AT_MOST:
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
) -> bool:
    """``_origins_kept`` for a card that is read alone. A card that nothing was merged into costs no read.

    False also for one that would need too many.
    """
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


def _project(
    row: dict[str, Any],
    allowed: list[_Window],
    cuts: list[_Window],
    withheld: bool,
    reach: list[_Window],
    elsewhere: list[dict[str, Any]],
    *,
    preview: bool = False,
) -> dict[str, Any] | None:
    if not allowed:
        return None
    start, end = pairing.utc_datetime(row.get('started_at')), pairing.utc_datetime(row.get('finished_at'))
    if start is None or end is None or start >= end:
        return None

    def spans(windows: list[_Window]) -> list[dict[str, Any]]:
        return [dict(start=a, end=b) for a, b in windows]

    # Ownership is continuous across touching claims. A gap is a boundary even if no
    # stored word happens to cross it, unless it is only the pause between two recordings.
    intervals: list[_Window] = []
    for left, right in sorted(allowed):
        if left >= end or right <= start:
            continue
        left, right = max(left, start), min(right, end)
        if intervals and left <= intervals[-1][1]:
            previous, last = intervals[-1]
            intervals[-1] = (previous, max(last, right))
        else:
            intervals.append((left, right))
    if not intervals:
        return None
    segments = row.get('transcript_segments')
    if merge_speech.typed(row) and isinstance(segments, list):
        # Recording windows are already joined and bounded. Ordinary leaves remain exact.
        strict = [((a - start).total_seconds(), (b - start).total_seconds()) for a, b in allowed]
        kept = []
        for raw in segments:
            if not transcript_fits_card([raw], float('inf')) or raw.get('audio_alignment') == 'unplaced':
                continue
            line = merge_speech.clock_line(raw)
            if transcript_fits_card([line], (end - start).total_seconds()) and any(
                a <= line['start'] and line['end'] <= b for a, b in strict
            ):
                kept.append(line)
        withheld = withheld or len(kept) != len(segments)
        segments = kept
    if (
        intervals[0][0] == start
        and intervals[-1][1] == end
        and all(_is_pause(a[1], b[0], reach) for a, b in zip(intervals, intervals[1:]))
        # Joining across a pause needs a card no other conversation claims any part of.
        and (len(intervals) == 1 or not any(_touches(claim, start, end) for claim in elsewhere))
        and not withheld
        and not cuts
        and (
            preview
            or recorded_no_speech(row)
            or transcript_fits_card(segments, (end - start).total_seconds())
            and _claimed(segments, start, intervals)
        )
    ):
        return row
    if preview:
        return None
    if segments is not row.get('transcript_segments'):
        row = dict(row, transcript_segments=segments)
    result = project_intervals(row, spans(cuts), claims=spans([w for w in intervals if w[0] < w[1]]))
    if not result.row:
        return None
    view = IntervalView(result.row, structured={'title': '', 'overview': ''})
    view.update({k: row[k] for k in ('visibility', 'source', 'discarded', *STATE_FIELDS) if k in row})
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


class _LoadOptions(TypedDict, total=False):
    generation: bool


def _load_options(generation: bool) -> _LoadOptions:
    return {'generation': True} if generation else {}


def _load(
    client: Any, user: Any, ids: list[str], *, generation=False, checked_markers: set[str] | None = None, **limits: Any
) -> dict[str, _Source]:
    docs, markers = user.collection('conversations'), user.collection('deleted_conversations')
    pairs = [(docs.document(rid), markers.document(rid)) for rid in dict.fromkeys(ids)]
    refs = [ref for pair in pairs for ref in pair] if checked_markers is None else [ref for ref, _ in pairs]
    snapshots = client.get_all(refs, field_paths=_SOURCE_FIELDS, **limits)
    rows: dict[str, dict[str, Any] | None] = {
        doc.reference.path: {**(doc.to_dict() or {}), 'updated_at': _revision(doc)} if doc.exists else None
        for doc in snapshots
    }
    if checked_markers is not None:
        for ref, marker in pairs:
            rows[marker.path] = {} if ref.id in checked_markers else None
    found: list[tuple[str, dict[str, Any] | None, dict[str, Any] | None]] = []
    for ref, marker in pairs:
        try:
            found.append((ref.id, rows[ref.path], rows[marker.path]))
        except KeyError:
            diagnostics.note('short_read', ref.id)
            raise
    return {
        rid: (
            row,
            (marker is not None and (marker.get('sync_merged_into') or True))
            or (generation and any((row or {}).get(key) for key in _ERASURE_FIELDS)),
        )
        for rid, row, marker in found
    }


def generation_page(uid, cid, row, fields, client):
    """Batch the current card, recordings and markers, then check the live claimants."""
    user = client.collection('users').document(uid)
    ids = row['v3_recording_ids']
    keys = {cid, *ids}
    refs = [user.collection('conversations').document(key) for key in keys]
    mask = list(dict.fromkeys([*_SOURCE_FIELDS, *fields]))
    docs = client.get_all(refs, field_paths=mask, retry=None, timeout=BATCH_READ_SECONDS)
    found = {doc.id: dict(doc.to_dict() or {}, updated_at=_revision(doc)) for doc in docs if doc.exists}
    claimants = _ids(row.get('claims', []), 'conversation_id')
    for key in ids:
        source = found.get(key)
        if source is None:
            continue
        # A redirect is checked against the live recording and reciprocal lineage in _resolve_source.
        if (source.get('deleted') and not source.get('sync_merged_into')) or any(
            source.get(key) for key in ('v3_audio_erased', *_ERASURE_FIELDS)
        ):
            return None, None
        if _reaching(row, cut_windows(source))[0]:
            return None, None
        claimants.update(_ids(source.get('claims', []), 'conversation_id'))
    # Resolve all recording and claimant markers together. On an unmarked account
    # one empty probe covers the set, including a card with many recordings.
    removed = deleted_ids(uid, keys | claimants, client=client, compact=True)
    if removed & keys:
        return None, None
    if found.keys() != keys:
        raise CardUnreadable
    card = found.pop(cid)
    sources: dict[str, _Source] = {key: (source, False) for key, source in found.items()}
    markers = user.collection('deleted_conversations')
    intents = {markers.document(key).path: key in removed for key in claimants}
    return card, (sources, intents, {})


class SourceBatchReadUnavailable(ConversationMarkersUnavailable):
    """The combined BatchGet of source recordings and their markers failed."""

    operation = 'source_batch_get'


def _load_page(
    client: Any, user: Any, ids: list[str], budget: ListReadBudget | None = None, *, generation=False, compact=False
) -> dict[str, _Source]:
    """A hundred ids at a time. Charge both sources and markers on each attempt."""
    limits: dict[str, Any] = dict(retry=None, timeout=BATCH_READ_SECONDS)
    sources: dict[str, _Source] = {}
    # Owner search pages only need marker presence. Group missing keys instead
    # of charging a point miss for every recording. Shared reads also need
    # the actual redirect stored on a marker and retain their paired reads.
    grouped = compact and len(ids) >= 10
    if grouped:
        limits['checked_markers'] = deleted_ids(user.id, ids, client=client, budget=budget, compact=True)
    for start in range(0, len(ids), 100):
        batch = ids[start : start + 100]
        timeout = BATCH_READ_SECONDS
        for attempt in range(2):
            if budget is not None:
                limits['timeout'] = min(timeout, budget.rpc_timeout())
                budget.charge(len(batch) if grouped else 2 * len(batch))
            try:
                sources.update(_load(client, user, batch, **_load_options(generation), **limits))
                break
            except KeyError:
                # A missing BatchGet result is different from an explicit absent snapshot.
                # Recaps retry it once under the same deadline as their top-level source rows.
                if attempt or not isinstance(budget, ListReadBudget) or budget.route != 'daily_summaries':
                    raise
            except READ_ERRORS as exc:
                if attempt:
                    diagnostics.note_read(exc, batch[0] if len(batch) == 1 else None)
                    raise
                if (
                    isinstance(exc, DeadlineExceeded)
                    and isinstance(budget, ListReadBudget)
                    and budget.route in {'developer-conversations', 'mcp_conversations'}
                ):
                    # A source pair reads more than a marker. Give the existing retry up to
                    # two marker windows when there is still one left for disclosure.
                    spare = budget.remaining_seconds - BATCH_READ_SECONDS
                    timeout = max(BATCH_READ_SECONDS, min(2 * BATCH_READ_SECONDS, spare))
    return sources


def _withdrawn(
    uid: str, source: dict[str, Any], client: Any, anchors: dict[Any, datetime | None] | None = None
) -> bool:
    return bool(
        withdrawn(source)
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
    *,
    claimant: str | None = None,
    generation: bool = False,
) -> tuple[dict[str, Any] | None, bool, bool]:
    """Follow only same-owner merge donors with reciprocal live lineage.

    Returns the recording, whether it is unavailable, and whether that is because it was deleted.
    """
    seen: set[str] = set()
    for _ in range(_MERGES_IN_A_ROW):
        if rid in seen:
            raise ValueError
        if rid not in sources:
            sources.update(_load(client, user, [rid], **_load_options(generation)))
        source, marker = sources[rid]
        if source is None and not marker and not seen:
            return None, False, False
        if not isinstance(source, dict) or source.get('id', rid) != rid or source.get('owner_uid', uid) != uid:
            raise ValueError
        erased = marker or withdrawn(source)
        blocked = marker or _withdrawn(uid, source, client, anchors)
        target = source.get('sync_merged_into')
        if target or seen:
            if blocked:
                raise ValueError
            if target:
                if (
                    not _valid_id(target)
                    or not source.get('deleted')
                    or shows_deletion(source)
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
        gone = bool(erased or source.get('deleted'))
        blocked = bool(blocked or gone or source.get('v3_claims_transferred_to'))
        if source.get('recording') is not True:
            # Check the final source for this card on every read. A page can share the source cache.
            claims = source.get('claims')
            if (
                not claimant
                or blocked
                or not isinstance(claims, list)
                or not any(isinstance(claim, dict) and claim.get('conversation_id') == claimant for claim in claims)
            ):
                raise ValueError
        return source, blocked, gone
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


def locked_search_view(row: dict[str, Any]) -> IntervalView:
    """Only identity and state are available to a search caller before recovery."""
    view = _owner_text({**row, 'structured': {'title': '', 'overview': ''}, 'transcript_segments': []})
    view['is_locked'] = True
    return view


def project_card(
    uid: str,
    cid: str,
    row: dict[str, Any],
    *,
    firestore_client: Any = None,
    owner: bool = False,
    resolved_merges: dict[str, str] | None = None,
    exporting: bool = False,
    copy_sources: Any = ...,
) -> dict[str, Any] | None:
    """What may be shown of a card. None also when that cannot be read now (``read_card`` tells the two apart)."""
    try:
        card = read_card(
            uid,
            cid,
            row,
            firestore_client=firestore_client,
            owner=owner,
            resolved_merges=resolved_merges,
            exporting=exporting,
            copy_sources=copy_sources,
        )
    except CardUnreadable:
        return None
    return card.view


def _preview_origins_kept(uid: str, cid: str, row: dict, sources: dict[str, _Source], client: Any, user: Any) -> bool:
    """A missing merge origin cannot vouch for the note. Check manual and sync origins, including recording donors."""
    external = row.get('external_data')
    if external is not None and not isinstance(external, dict):
        return False
    external = external or {}
    merge = external.get('merge_metadata', {})
    merged = _merged_from(row)
    if merged is None or ('merge_metadata' in external and not merged):
        return False
    groups = [merged, merge.get('joined_source_ids', []), row.get('sync_merged_from', [])]
    groups.extend(source.get('sync_merged_from', []) for source, _ in sources.values() if source)
    if any(not isinstance(group, list) or not all(map(_valid_id, group)) for group in groups):
        return False
    ids = {rid for group in groups for rid in group}
    if cid in ids or len(ids) > _MERGED_AT_MOST:
        return False
    if wanted := ids - sources.keys():
        sources.update(_load(client, user, list(wanted)))
    for rid in ids:
        source, marker = sources[rid]
        if (
            marker
            or not source
            or source.get('id', rid) != rid
            or source.get('owner_uid', uid) != uid
            or source.get('deleted')
            or shows_deletion(source)
            or source.get('sync_merged_into')
            or source.get('v3_claims_transferred_to')
            or _withdrawn(uid, source, client)
        ):
            return False
    return True


def preview_allowed(uid: str, cid: str, row: dict[str, Any]) -> bool:
    """Only for the owner's unreadable multipart response. Never authorize lines or a partial note."""
    if row.get('id') != cid or row.get('owner_uid', uid) != uid or row.get('sync_merged_into'):
        return False
    try:
        _interval(dict(start=row.get('started_at'), end=row.get('finished_at')))
        return read_card(uid, cid, row, owner=True, preview=True).view is row
    except (CardUnreadable, ValueError, OverflowError):
        return False


@dataclass
class _SourceWindows:
    allowed: list[_Window] = field(default_factory=list)
    deleted: list[_Window] = field(default_factory=list)
    unavailable: list[_Window] = field(default_factory=list)
    prior: list[_Window] = field(default_factory=list)
    reach: list[_Window] = field(default_factory=list)
    others: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    redirects: dict[str, str] = field(default_factory=dict)
    reads: list[datetime | None] = field(default_factory=list)
    withheld: bool = False
    uncertain: bool = False
    unclaimed: bool = False
    missing: bool = False
    withdrawn: bool = False
    listed_source: bool = False


def _source_windows(
    uid: str,
    cid: str,
    ids: list[str],
    claims: list[Any],
    client: Any,
    user: Any,
    sources: dict[str, _Source],
    page: _Page | None,
    *,
    owner: bool,
    owner_notes: bool,
    allow_claimed_sources: bool,
    generation: bool,
) -> _SourceWindows:
    result = _SourceWindows()
    anchors = page[2] if page else None
    for claim in claims:
        if not isinstance(claim, dict) or not _valid_id(claim.get('conversation_id')):
            raise ValueError
        result.others.setdefault(claim['conversation_id'], []).append(claim)
    for rid in dict.fromkeys(ids):
        source, blocked, gone = _resolve_source(
            uid,
            rid,
            client,
            user,
            sources,
            anchors,
            claimant=cid if allow_claimed_sources or owner_notes else None,
            generation=generation,
        )
        if source is None:
            result.uncertain = result.missing = True
            continue
        if owner_notes and source.get('recording') is not True:
            result.listed_source = True
        result.prior.extend(cut_windows(source)[: len(source.get('deleted_spans', []))])
        if blocked:
            # An unavailable source can only be isolated with authoritative bounds.
            bounds = _interval(dict(start=source.get('started_at'), end=source.get('finished_at')))
            (result.deleted if gone else result.unavailable).append(bounds)
            result.withheld = True
            marker = sources.get(str(source.get('id')), (None, True))[1]
            if page and not owner and _only_locked(uid, source, marker, client, anchors):
                # Its words are withheld, but what the owner deleted from it still counts.
                _windows(source, cid, result.others, [], result.deleted, [])
            else:
                result.withdrawn = True
        elif not _windows(source, cid, result.others, result.allowed, result.deleted, result.reach):
            result.uncertain = result.unclaimed = True
        elif _valid_id(target := source.get('id')) and target != rid:
            result.redirects[rid] = target
        result.reads.append(source['updated_at'])
    return result


def _claim_intervals(client, markers, page, others, claims, reads, *, protect, share):
    # Intent can precede claim removal. A partial batch response is not clearance.
    refs = [markers.document(other) for other in others]
    found = [] if page else list(client.get_all(refs, field_paths=['id']))
    intents = page[1] if page else {doc.reference.path: doc.exists for doc in found}
    marked = [at for doc in found if doc.exists and (at := _revision(doc))]
    releasing = any(datetime.now(timezone.utc) - at < _RELEASE_TIME for at in marked)
    reads.extend(_revision(doc) for doc in found)
    removed, protected, shared, elsewhere = [], [], [], []
    for ref in refs:
        if intents[ref.path]:
            removed.extend(_interval(claim) for claim in others[ref.id])
            continue
        for claim in others[ref.id]:
            if any(claim is local for local in claims):
                if protect:
                    protected.append(_claim_window(claim))
                continue
            # A line can straddle two live conversations that belong to the same owner.
            if share and claim.get('start') and claim.get('end'):
                shared.append(_claim_window(claim))
            else:
                elsewhere.append(claim)
    return releasing, removed, protected, shared, elsewhere


def _standalone_view(row, deleted, matched, reads, *, listed, preview, allow_claimed_sources, owner):
    if not deleted and not matched:
        return CardRead(row)
    if listed and 'transcript_segments' not in row:
        return CardRead(None, needs_lines=True)
    if preview:
        return CardRead(None)
    result = project_intervals(row, [dict(start=a, end=b) for a, b in deleted])
    if not result.row:
        return CardRead(None, holds_deleted=True)
    view = IntervalView(result.row, structured={'title': '', 'overview': ''})
    view.update({k: row[k] for k in ('visibility', 'source', 'discarded', *STATE_FIELDS) if k in row})
    _stamp(view, row, reads)
    if allow_claimed_sources:
        retain_content(view, row, [*deleted, *matched.values()], owner=owner, whole=True)
    return CardRead(view, True, True)


@dataclass
class _Origins:
    rows: dict[str, _Source]
    held: bool


def _load_origins(uid, rows, client, user, budget, existing, hold_client):
    wanted = set()
    for row in rows:
        if not row.get('v3_recording_ids') or not merge_speech.typed(row):
            continue
        try:
            parts = merge_speech.leaves(row)
        except (ValueError, OverflowError):
            continue
        for kind, _, chain in parts:
            if kind == 'ordinary':
                wanted.update(chain)
    if not wanted:
        return _Origins({}, False)
    try:
        timeout = BATCH_READ_SECONDS
        if budget is not None:
            budget.charge(1)
            timeout = min(timeout, budget.rpc_timeout())
        hold = legal_holds.read_legal_hold(uid, firestore_client=hold_client, timeout=timeout)
        held = bool(hold and hold['active'])
    except (legal_holds.LegalHoldAuthorityUnavailable, *READ_ERRORS):
        held = True
    origins = {key: existing[key] for key in wanted & existing.keys()}
    if missing := wanted - origins.keys():
        origins.update(_load_page(client, user, sorted(missing), budget))
    return _Origins(origins, held)


def _ordinary_windows(uid, row, windows, client, user, sources, budget, hold_client, batch, matched):
    """Check every origin before granting any ordinary window, including overlapping siblings."""
    try:
        parts = merge_speech.leaves(row)
    except (ValueError, OverflowError):
        windows.withheld = True
        return []
    candidates = [(span, chain) for kind, span, chain in parts if kind == 'ordinary']
    protected = conversation_disclosure.subtract([span for kind, span, _ in parts if kind == 'v3'], windows.allowed)
    # A neighbouring claim, unavailable leaf or unclaimed recording interval bounds rounding.
    barriers = [
        *protected,
        *matched.values(),
        *windows.deleted,
        *windows.unavailable,
        *(span for span, _ in candidates),
    ]
    for group in windows.others.values():
        for claim in group:
            barriers.append(_claim_window(claim))
    windows.allowed = merge_speech.recording_windows(windows.allowed, barriers)
    if not candidates:
        return []
    if batch is None:
        batch = _load_origins(uid, [row], client, user, budget, sources, hold_client)
    origins = {key: batch.rows[key] for _, chain in candidates for key in chain}
    held = batch.held
    windows.reads.extend(source.get("updated_at") for source, _ in origins.values() if source)
    sources.update(origins)
    eligible = []
    anchors = {}
    for span, chain in candidates:
        order = {key: i for i, key in enumerate([*chain, row['id']])}

        def kept(key, target):
            return _valid_id(target) and order.get(target, -1) > order[key]

        if any(mark and not kept(key, mark) for key in chain for _, mark in [origins[key]]):
            windows.deleted.append(span)
        elif held or any(
            source is not None
            and (
                source.get('id', key) != key
                or source.get('owner_uid', uid) != uid
                or not source.get('deleted')
                or not kept(key, source.get('sync_merged_into'))
                or withdrawn(source)
                or unsafe_speech(source)
                or source.get('v3_recording_ids')
                or source.get('v3_derived')
                or source.get('is_locked')
                or not pairing_allows(uid, source, firestore_client=client, strict=True, anchors=anchors, budget=budget)
            )
            for key in chain
            for source, _ in [origins[key]]
        ):
            windows.unavailable.append(span)
        else:
            eligible.append(span)
    blocked = [*windows.deleted, *windows.unavailable, *protected]
    allowed = []
    for left, right in eligible:
        if any(a < right and b > left for a, b in blocked) or any(
            _touches(claim, left, right) for group in windows.others.values() for claim in group
        ):
            windows.unavailable.append((left, right))
            continue
        allowed.append((left, right))
    if len(allowed) != len(candidates):
        windows.withheld = True
    return allowed


def _same_lines(view, row):
    # An interval view omits annotation fields. Only whole, unchanged lines may be copied.
    def signature(card):
        for s in card.get('transcript_segments') or []:
            yield tuple(
                round(v, 6) if isinstance(v, (float, int)) else v for v in (s.get('start'), s.get('end'))
            ), s.get('text')

    return view is row or (view is not None and list(signature(view)) == list(signature(row)))


def mergeable(uid, row, *, firestore_client=None):
    """A destructive writer needs the entire input, including every backing recording."""
    if (
        unsafe_speech(row)
        or any(row.get(k) for k in _ERASURE_FIELDS)
        or row.get('deleted')
        or row.get('is_locked')
        or row.get('owner_uid', uid) != uid
    ):
        return False
    if (
        bool(row.get('v3_derived')) != bool(row.get('v3_recording_ids'))
        or row.get('v3_pending')
        or (row.get('recording_pieces') and not row.get('v3_derived'))
    ):
        return False
    try:
        card = read_card(uid, row['id'], row, owner=True, for_merge=True, firestore_client=firestore_client)
    except CardUnreadable:
        return False
    return (
        card.view is not None
        and not (card.cut or card.holds_deleted or card.releasing or card.listed_source)
        and _same_lines(card.view, row)
    )


def _stored_lines(card):
    from utils.agent_capabilities.transcripts import originals

    return {'transcript_segments': originals(card.get('transcript_segments') or [])}


def verify_merge_target(uid, target, stub):
    """Check the target itself, including withdrawals during source cleanup."""
    if (
        not target
        or target.get('owner_uid', uid) != uid
        or target.get('sync_merged_into')
        or any(target.get(k) for k in _ERASURE_FIELDS)
        or unsafe_speech(target)
        or target.get('deleted')
        or target.get('is_locked')
        or any(
            target.get(k) != stub.get(k)
            for k in ('id', 'merge_target_job_id', 'started_at', 'finished_at', 'v3_recording_ids')
        )
        or merge_speech.metadata(target) != merge_speech.metadata(stub)
        # An owner's correction is a read-time overlay. The seal moves it, so compare the stored words.
        or not _same_lines(_stored_lines(target), _stored_lines(stub))
    ):
        raise ValueError('Changed merge target')


def projected_merge_claims(uid, target, stub, inputs):
    """Check the persisted target as it will read after transfer. Return the claims the seal must still see."""
    verify_merge_target(uid, target, stub)
    cid = target['id']
    if not target.get('v3_recording_ids'):
        return {}
    client = get_firestore_client()
    user = client.collection('users').document(uid)
    direct = {row['id'] for row in inputs}
    recordings = _load_page(client, user, target['v3_recording_ids'], generation=True)
    expected = {}
    neighbours = set()
    for rid, (source, marker) in recordings.items():
        if not source or marker:
            raise ValueError('Missing recording')
        expected[rid] = source.get('claims', [])
        claims = []
        for claim in expected[rid]:
            if claim['conversation_id'] in direct:
                claims.append(dict(claim, conversation_id=cid))
            else:
                neighbours.add(claim['conversation_id'])
                claims.append(claim)
        recordings[rid] = (dict(source, claims=claims), False)
    deleted = deleted_ids(uid, neighbours, client=client) if neighbours else set()
    markers = user.collection('deleted_conversations')
    page = (recordings, {markers.document(key).path: key in deleted for key in neighbours}, {})
    # Only the direct job inputs will be removed. All earlier origins keep their actual state.
    origins = _load_origins(uid, [target], client, user, None, {key: (None, False) for key in direct}, client)
    card = read_card(uid, cid, target, firestore_client=client, owner=True, for_merge=True, page=page, origins=origins)
    if card.cut or card.holds_deleted or card.releasing or card.listed_source or not _same_lines(card.view, target):
        raise ValueError('Merged speech unavailable after transfer')
    return expected


def _copy_sources(uid, row, ids, sources, copy_sources, firestore_client, *, for_notes, owner_notes):
    if for_notes and copy_sources is not ... and copies.needs_evidence(row) and copies.unavailable(copy_sources):
        raise CardUnreadable
    if copy_sources is ...:
        live_only = (
            owner_notes
            and ids
            and not row.get('sync_merged_from')
            and _merged_from(row) == []
            and all(copies.live_batch(row, sources[rid][0]) for rid in ids)
        )
        copy_sources = (
            {} if live_only or not copies.needs_evidence(row) else copies.evidence(uid, [row], client=firestore_client)
        )
    return copy_sources


def _project_sources(row, windows, shared, cuts, matched, elsewhere, *, owner, preview, clear, mixed):
    if windows.uncertain:
        view = _owner_text(row) if owner and clear and not mixed else None
    else:
        view = _project(
            row,
            [*windows.allowed, *shared],
            cuts,
            windows.withheld or bool(matched),
            windows.reach,
            elsewhere,
            preview=preview,
        )
        # A gap inside one recording still hides the overview and media. Keep
        # line identities only for the owner when every line survived in order.
        if owner and clear and isinstance(view, IntervalView):
            original = row['transcript_segments']
            shown = view['transcript_segments']
            if len(shown) == len(original):
                for line, stored in zip(shown, original):
                    line.update({key: stored[key] for key in ('person_id', 'speaker_id') if key in stored})
    return view


def _present_card(
    row,
    original_card,
    windows,
    shared,
    matched,
    elsewhere,
    *,
    owner,
    preview,
    listed,
    page,
    mixed,
    writing,
    releasing,
    allow_claimed_sources,
    exporting,
    resolved_merges,
    allow_missing=False,
) -> CardRead:
    removed = [*windows.deleted, *windows.unavailable]
    if listed and removed and 'transcript_segments' not in row:
        return CardRead(None, needs_lines=True)
    cuts, _ = _reaching(row, removed)
    _, holds_deleted = _reaching(row, windows.deleted)
    # A deletion elsewhere in the same recording says nothing about this card.
    clear = not windows.withheld and not cuts and not matched
    # A confirmed absent legacy recording has neither a row nor a marker.
    # It cannot authorize a merge or override a refusal on another source.
    if (
        (page or (allow_missing and windows.missing and not windows.unclaimed and not releasing))
        and owner
        and clear
        and not mixed
    ):
        return CardRead(row)
    view = _project_sources(
        row, windows, shared, cuts, matched, elsewhere, owner=owner, preview=preview, clear=clear, mixed=mixed
    )
    # A writer uses the stored transcript, never a reduced view. Require full coverage by
    # the card's own claims, without borrowing time from its neighbours.
    if mixed and writing and (windows.withheld or view is None or not _same_lines(view, original_card)):
        return CardRead(None, holds_deleted=True, releasing=releasing)
    if windows.listed_source and view is not row:
        return CardRead(None, holds_deleted=True, releasing=releasing)
    if view is not None and view is not row:
        if (cuts or matched) and (owner or page is None):
            # A cut must supersede the cached full card, including on the owner's list.
            _stamp(view, row, windows.reads)
        elif page is None and owner and not windows.uncertain:
            # Keep the card's revision for a temporary boundary so the full view can replace it.
            _stamp(view, row, [])
    if view is row and resolved_merges is not None:
        resolved_merges.update(windows.redirects)
    if (
        (cuts or matched)
        and isinstance(view, IntervalView)
        and not mixed
        and not windows.withheld
        and not windows.uncertain
        and (allow_claimed_sources or exporting)
    ):
        whole = (
            not _reaching(original_card, windows.prior)[0]
            and _project(original_card, [*windows.allowed, *shared], [], False, windows.reach, elsewhere)
            is original_card
        )
        retain_content(view, row, [*cuts, *matched.values()], owner=owner or exporting, whole=whole)
    return CardRead(
        view, bool(cuts or matched), holds_deleted or bool(matched), releasing, listed_source=windows.listed_source
    )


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
    preview: bool = False,
    allow_claimed_sources: bool = False,
    for_notes: bool = False,
    for_merge: bool = False,
    for_search: bool = False,
    require_sources: bool = False,
    budget: ListReadBudget | None = None,
    ordinary_audio: list[_Window] | None = None,
    origins: _Origins | None = None,
    exporting: bool = False,
    copy_sources: Any = ...,
) -> CardRead:
    """Verify live reciprocal sources with masked reads, then check each card segment.

    With ``page`` an app gets nothing of a card if one of its recordings was deleted or is missing, the card as stored
    if no deleted time and no locked recording reaches it, and otherwise only the lines the check leaves. Its owner
    gets the card as stored if nothing was taken from it. No view of a ``listed`` one, read without its lines, means
    that only they can tell. Without ``page`` a stranger gets nothing of a card that a deleted conversation was merged
    into, as an app does.
    """
    if withdrawn(row):
        return CardRead(None, holds_deleted=True)
    if row.get('_recovery_transcript_decoded') is False:
        raise CardUnreadable
    ids = row.get('v3_recording_ids')
    owner_notes = for_notes and owner and row.get('v3_derived') is True and row.get('id') == cid
    # A page has asked by now what was merged into its cards.
    asks_origins = page is None and not owner
    mixed = bool(ids) and merge_speech.typed(row)
    original_card = row
    releasing = False
    try:
        if mixed:
            if row.get('deleted') or row.get('id') != cid:
                return CardRead(None, holds_deleted=True)
            if listed and 'transcript_segments' not in row:
                return CardRead(None, needs_lines=True)
        if ids is None:
            ids = []
        if not isinstance(ids, list) or not all(_valid_id(rid) and rid != cid for rid in ids):
            return CardRead(None, holds_deleted=True)
        sources = page[0] if page else {}
        if page and mixed:
            sources = {rid: sources[rid] for rid in ids} if owner else dict(sources)
        if ids and page is None:
            if firestore_client is None:
                firestore_client = get_firestore_client()
            sources = _load(
                firestore_client,
                firestore_client.collection('users').document(uid),
                ids,
                **_load_options(require_sources),
            )
        if owner and page is None and for_search:
            # Match page reads. A donor's claims live on its redirect target.
            # _resolve_source still checks cycles, reciprocal lineage and removal.
            for _ in range(_MERGES_IN_A_ROW - 1):
                targets = _ids([source for source, _ in sources.values()], 'sync_merged_into') - sources.keys()
                if not targets:
                    break
                sources.update(
                    _load(
                        firestore_client,
                        firestore_client.collection('users').document(uid),
                        list(targets),
                        **_load_options(require_sources),
                    )
                )
            if not require_sources:
                _owner_source_locks(sources, allow_claimed_sources=True)
        copy_sources = _copy_sources(
            uid, row, ids, sources, copy_sources, firestore_client, for_notes=for_notes, owner_notes=owner_notes
        )
        own, matched = copies.selection(row, copy_sources)
        if matched:
            row = dict(
                row, transcript_segments=[s for s in row['transcript_segments'] if copies.line_key(s) not in matched]
            )
        if (for_merge or mixed or (for_search and copies.needs_evidence(row))) and copies.unavailable(copy_sources):
            raise CardUnreadable
        claims = row.get('claims', [])
        if not isinstance(claims, list):
            return CardRead(None, holds_deleted=True)
        if (preview or listed) and 'transcript_segments' not in row:
            if (
                (listed and copies.unavailable(copy_sources))
                or (copy_sources and copies.overlaps_any(row, copy_sources))
            ) and copies.needs_evidence(row, cards=True):
                return CardRead(None, needs_lines=listed)
        if (
            not ids
            and not own
            and not matched
            and not claims
            and not preview
            and (not asks_origins or _merged_from(row) == [] and not row.get('sync_merged_from'))
        ):
            return CardRead(row)
        client = firestore_client if firestore_client is not None else get_firestore_client()
        user = client.collection('users').document(uid)
        markers = user.collection('deleted_conversations')
        windows = _source_windows(
            uid,
            cid,
            ids,
            claims,
            client,
            user,
            sources,
            page,
            owner=owner,
            owner_notes=owner_notes,
            allow_claimed_sources=allow_claimed_sources,
            generation=require_sources,
        )
        if require_sources and (windows.uncertain or windows.withheld):
            return CardRead(None, holds_deleted=True)
        if owner and for_search and windows.unclaimed:
            return CardRead(None, holds_deleted=True)
        if for_merge and (
            windows.uncertain
            or windows.withheld
            or any(
                not source
                or mark
                or has_ranges(source)
                or source.get('recording') is not True
                or source.get('v3_pending')
                for source, mark in sources.values()
            )
        ):
            return CardRead(None, holds_deleted=True)
        if matched:
            windows.reads[:0] = [s['updated_at'] for s in (copy_sources or {}).values()]
        protected: list[_Window] = []
        shared: list[_Window] = []
        elsewhere: list[dict[str, Any]] = []
        if (preview or listed) and 'transcript_segments' not in row:
            if (
                preview
                and any(copies.needs_evidence(sources[r][0] or {}) for r in ids)
                and copies.evidence(uid, [row], client=client, cards=True)
            ):
                return CardRead(None)
        if preview:
            if (
                matched
                or windows.uncertain
                or windows.withheld
                or not _preview_origins_kept(uid, cid, row, sources, client, user)
            ):
                return CardRead(None)
        if windows.others:
            releasing, marked, protected, shared, elsewhere = _claim_intervals(
                client,
                markers,
                page,
                windows.others,
                claims,
                windows.reads,
                protect=bool(own),
                share=owner and not for_merge and not windows.listed_source,
            )
            windows.deleted.extend(marked)
            if ids:
                windows.prior.extend(marked)
        if own:
            windows.deleted.extend(conversation_disclosure.protected_windows(row, protected, applied=True))
        if not ids:
            if asks_origins and not _merge_kept(uid, cid, row, sources, client, user, markers):
                return CardRead(None)
            return _standalone_view(
                row,
                windows.deleted,
                matched,
                windows.reads,
                listed=listed,
                preview=preview,
                allow_claimed_sources=allow_claimed_sources,
                owner=owner,
            )
        if preview and elsewhere:
            return CardRead(None)
        if page and not owner:
            if windows.withdrawn or windows.missing:
                return CardRead(None)
            if (
                not mixed
                and not matched
                and not windows.withheld
                and _nothing_removed(row, windows.deleted, windows.others)
            ):
                return CardRead(row)
        if listed and windows.withheld and not windows.allowed:
            return CardRead(None, holds_deleted=bool(windows.deleted))
        if mixed:
            # Neighbours cannot authorize ordinary speech, even on an owner page.
            shared = []
            if not windows.uncertain:
                ordinary = _ordinary_windows(
                    uid, row, windows, client, user, sources, budget, firestore_client, origins, matched
                )
                windows.allowed.extend(ordinary)
                windows.reach.extend(ordinary)
                if ordinary_audio is not None:
                    ordinary_audio.extend(
                        conversation_disclosure.subtract(
                            ordinary, [*windows.deleted, *windows.unavailable, *matched.values()]
                        )
                    )
            windows.deleted.extend(matched.values())
        result = _present_card(
            row,
            original_card,
            windows,
            shared,
            matched,
            elsewhere,
            owner=owner,
            preview=preview,
            listed=listed,
            page=page,
            mixed=mixed,
            writing=for_notes or for_merge,
            releasing=releasing,
            allow_claimed_sources=allow_claimed_sources,
            exporting=exporting,
            resolved_merges=resolved_merges,
            allow_missing=for_search and for_notes,
        )
        if asks_origins and result.view is not None and not _merge_kept(uid, cid, row, sources, client, user, markers):
            return CardRead(None)
        return result
    except (*READ_ERRORS, KeyError, ConversationMarkersUnavailable) as error:
        raise CardUnreadable from error
    except (ValueError, OverflowError):
        return CardRead(None, holds_deleted=True, releasing=releasing)


def admit_text(uid: str, cid: str, row: dict[str, Any]) -> CardRead:
    """The read before the model gets the text of ``row``; ``refuse_deleted_text`` is the one before the save."""
    card = read_card(uid, cid, row, owner=True, for_notes=True)
    if card.holds_deleted and not card.releasing:
        raise ProcessingPersistenceFenced(PIECE_DELETED)
    # A card without lines (photos only) has no view: there is no text to admit.
    if card.holds_deleted or card.view is None and row.get('transcript_segments'):
        raise CardUnreadable
    return card


def refuse_deleted_text(
    uid: str, cid: str, row: dict[str, Any], *, admitted: CardRead | None = None
) -> Callable[[Any], None]:
    """The check just before the save: a piece can be deleted while the model reads the text of ``row``."""

    def check(_conversation: Any) -> None:
        try:
            card = read_card(uid, cid, row, owner=True, for_notes=True)
        except CardUnreadable as error:
            raise ProcessingPersistenceFenced('deletion_state_unreadable') from error
        if card.holds_deleted or (admitted and admitted.listed_source and not card.listed_source):
            raise ProcessingPersistenceFenced('deletion_state_unreadable' if card.releasing else PIECE_DELETED)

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
    if row.get('deleted') or withdrawn(row):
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


def _owner_source_locks(sources: dict[str, _Source], allow_claimed_sources: bool) -> None:
    # A hidden recording or merge donor uses the owner card's plan entitlement.
    # Listed survivors keep their own lock. All removal checks still apply.
    for rid, (source, mark) in sources.items():
        if source and (not allow_claimed_sources or source.get('recording') is True or source.get('sync_merged_into')):
            sources[rid] = ({**source, 'is_locked': False}, mark)


def visible_cards(
    uid: str,
    rows: list[dict[str, Any]],
    *,
    owner: bool = False,
    allow_claimed_sources: bool = False,
    load: Callable[[list[str]], list[dict[str, Any]]] | None = None,
    budget: ListReadBudget | None = None,
    copy_sources: Any = ...,
    listed_sources: dict[str, dict[str, Any] | None] | None = None,
    checked_markers: dict[str, bool] | None = None,
    unreadable: set[str] | None = None,
    for_search: bool = False,
    require_sources: bool = False,
    keep_cut_notes: bool = True,
    allow_partial: bool = False,
    firestore_client: Any = None,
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
    if (allow_claimed_sources or listed_sources is not None or checked_markers is not None) and not owner:
        raise ValueError('Only owner pages may accept claimed sources')
    if not rows:
        return []
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    markers = user.collection('deleted_conversations')
    # A projected listing cannot establish all current source claims.
    if require_sources:
        listed_sources = None
    sources: dict[str, _Source] = {}
    if copy_sources is ...:
        if for_search and load:
            copy_sources = copies.evidence(
                uid, rows, client=client, budget=budget, search_cards=True, isolate_windows=require_sources
            )
        else:
            copy_sources = copies.evidence(uid, rows, client=client, budget=budget, isolate_windows=require_sources)
    listed = {row.get('id'): row for row in rows if owner and 'transcript_segments' not in row}
    cut: set[str] = set()
    needs_lines: set[str] = set()
    anchors: dict[Any, datetime | None] = {}

    incomplete = unreadable if unreadable is not None else set()

    def project(row: dict[str, Any]) -> dict[str, Any] | None:
        cid, locked = row['id'], bool(row.get('is_locked'))
        if not isinstance(cid, str):
            return None
        if locked and owner and for_search:
            return locked_search_view(row)
        if locked and not owner:
            return row
        selected = copies.for_row(copy_sources, row) if require_sources else copy_sources
        if for_search and load and cid in listed and copies.has_sync(row):
            if copies.unavailable(selected) or (copy_sources and copies.overlaps_any(row, copy_sources)):
                needs_lines.add(cid)
                return None
        if (
            for_search
            and copies.unavailable(selected)
            and copies.needs_evidence(row, cards=True)
            and not (load and cid in listed)
        ):
            incomplete.add(cid)
            return None
        if load and copies.unavailable(selected) and copies.needs_evidence(row, cards=True):
            needs_lines.add(cid)
            return None
        try:
            card = read_card(
                uid,
                cid,
                row,
                firestore_client=client,
                owner=owner,
                page=page,
                for_search=for_search,
                require_sources=require_sources,
                for_notes=require_sources and not allow_partial,
                budget=budget,
                copy_sources=selected,
                listed=cid in listed,
                origins=origins,
                allow_claimed_sources=allow_claimed_sources and not locked,
            )
            if (
                require_sources
                and not allow_partial
                and (card.view is not row or card.cut or card.holds_deleted or card.releasing)
            ):
                return None
            view = card.view
            if not keep_cut_notes and card.cut and isinstance(view, IntervalView):
                view['structured'] = {'title': '', 'overview': ''}
                view.pop('user_overview', None)
                view.pop('user_corrections', None)
            if card.needs_lines:
                needs_lines.add(cid)
            if card.cut and card.holds_deleted:
                cut.add(cid)
        except CardUnreadable as error:
            if require_sources:
                diagnostics.note_read(error, cid)
                incomplete.add(cid)
                return None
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
            and not (for_search and load and copy_sources)
            and not copies.unavailable(copy_sources)
            and len(listed) == len(rows)
            and all('v3_recording_ids' not in row and not row.get('claims') and not shows_deletion(row) for row in rows)
            and not has_markers(uid, client=client)
        ):
            return [
                locked_search_view(row) if owner and for_search and row.get('is_locked') else row
                for row in rows
                if is_visible(uid, row.get('id'), row, marked=False, anchors=anchors)
            ]
        wanted = set[str]().union(*(_ids(row.get('v3_recording_ids')) for row in rows))
        # What was merged into a card or its recordings. The owner's view does not ask.
        wanted.update(*(_ids(_merged_from(row)) for row in rows if not owner))
        checked = {cid: True for cid, gone in (checked_markers or {}).items() if gone}
        while wanted := wanted - sources.keys():
            reused = wanted.intersection(listed_sources or {})
            try:
                loaded = (
                    _load_page(
                        client,
                        user,
                        list(wanted - reused),
                        budget,
                        **({"compact": True} if owner and for_search and require_sources else {}),
                        **_load_options(require_sources),
                    )
                    if wanted - reused
                    else {}
                )
                if listed_sources is not None:
                    # Owner reads only need marker presence. Redirect lineage still comes from the source.
                    loaded.update({rid: (listed_sources[rid], False) for rid in reused})
            except (*READ_ERRORS, KeyError) as exc:
                raise SourceBatchReadUnavailable('Conversation visibility unavailable') from exc
            if owner and not require_sources:
                _owner_source_locks(loaded, allow_claimed_sources)
            if listed_sources is not None:
                checked.update({rid: bool(mark) for rid, (_, mark) in loaded.items() if rid not in reused})
            sources.update(loaded)
            # The claims of a merged recording are on the one it was merged into.
            wanted = _ids([source for source, _ in sources.values()], 'sync_merged_into')
        found = [source for source, _ in sources.values() if source]
        cids = _ids(rows, 'id').union(*(_ids(source.get('claims'), 'conversation_id') for source in [*found, *rows]))
        cids.update(*(_ids(item.get('sync_merged_from')) for item in [*rows, *found] if not owner))
        try:
            pending = (cids | sources.keys()) - checked.keys() if listed_sources is not None else cids
            if for_search and checked_markers:
                pending = pending - checked_markers.keys()
            deleted = deleted_ids(uid, pending, client=client, budget=budget) if pending else set()
            deleted.update(cid for cid, gone in checked.items() if gone)
            if listed_sources is not None:
                for rid in sources.keys() & listed_sources.keys():
                    sources[rid] = sources[rid][0], rid in deleted
        except MarkerReadUnavailable as exc:
            exc.in_disclosure = True
            raise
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
        origins = _load_origins(
            uid,
            [r for r in shown if 'transcript_segments' in r],
            client,
            user,
            budget,
            {} if owner else sources,
            client,
        )
        cards = {row['id']: project(row) for row in shown}
        near = [row for row in shown if row['id'] in needs_lines]
        if near and load:
            # A reload can change both the card and its sources. Verify that snapshot in its own batch.
            full = load([row['id'] for row in near])
            for view in visible_cards(
                uid,
                full,
                owner=owner,
                keep_cut_notes=keep_cut_notes,
                for_search=for_search,
                firestore_client=client,
                budget=budget,
                allow_claimed_sources=allow_claimed_sources,
                # The full card can have gained sync speech or moved outside the original window.
                copy_sources=copies.evidence(uid, full, client=client, budget=budget, cards=listed_sources is not None),
            ):
                cards[view['id']] = view
        else:
            for row in near:
                # Locked multipart words are intentionally absent. A retry cannot recover them.
                if not row.get('is_locked'):
                    cards[row['id']] = UnreadView(blank(row))
    except (*READ_ERRORS, KeyError) as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    result = [card for row in shown if (card := cards[row['id']]) is not None]
    if incomplete and not result and unreadable is None:
        raise CardUnreadable
    return result


def outside_ranges(photo, ranges):
    at = pairing.utc_datetime(photo.get('created_at')) if isinstance(photo, dict) else None
    return at is not None and not any(a <= at < b for a, b in ranges)


def retain_content(view, row, ranges, *, owner, whole):
    if row.get('is_locked'):
        return
    if whole and row.get('status') == 'completed' and 'structured' in row:
        view['structured'] = row['structured']
    if owner:
        view.update({k: row[k] for k in ('user_overview', 'user_corrections') if k in row})
        if isinstance(view, IntervalView):
            view.photo_ranges = ranges
        if 'photos' in row:
            view['photos'] = [p for p in row.get('photos') or () if outside_ranges(p, ranges)]


def capture_view(row, marked):
    from database.conversations import effective_user_title

    claims = row.get('claims') or []
    try:
        ranges = cut_windows(row)
        if not isinstance(claims, list) or not all(
            isinstance(c, dict) and _valid_id(c.get('conversation_id')) for c in claims
        ):
            raise ValueError('Invalid claims')
        removed = cut_windows({'deleted_spans': [c for c in claims if c['conversation_id'] in marked]})
        if not ranges and not removed:
            return row
        protected = [_claim_window(c) for c in claims if c['conversation_id'] not in marked]
        cuts = [*conversation_disclosure.protected_windows(row, protected, applied=True), *removed]
        result = project_intervals(row, [dict(start=a, end=b) for a, b in cuts], translations=True)
        kept = (result.row or {}).get('transcript_segments', [])
    except (KeyError, TypeError, ValueError, OverflowError):
        conversation_disclosure.DECISIONS.labels('malformed').inc()
        kept = []
    view = {
        k: row[k]
        for k in (
            'id',
            'created_at',
            'started_at',
            'finished_at',
            'updated_at',
            'recording',
            'source',
            'language',
            'status',
            'record_lane_owner',
            *STATE_FIELDS,
        )
        if k in row
    }
    return dict(
        view,
        transcript_segments=kept,
        structured={'title': effective_user_title(row.get('user_title')) or '', 'overview': ''},
    )


def has_ranges(row):
    return any(row.get(k, []) != [] for k in ('deleted_spans', SEND_BLOCKED))


def _needs_pairing(row):
    return row.get('capture_time_trust') == 'untrusted' or pairing.is_pre_pairing_quarantined(row)


def _valid_claims(row):
    claims = row.get('claims', [])
    return isinstance(claims, list) and all(isinstance(c, dict) and _valid_id(c.get('conversation_id')) for c in claims)


def disclosure_probes_needed(rows):
    """Return (needs_sources, needs_evidence) so plain pages without v3 sources or sync speech run zero probes."""
    candidates = [r for r in rows if not r.get('is_locked')]
    needs_sources = any(r.get('v3_recording_ids') or r.get('claims') for r in candidates)
    needs_evidence = any(copies.needs_evidence(r, cards=True) for r in candidates)
    return needs_sources, needs_evidence


def page_views(uid, rows, budget, load, *, capture=False, prefetched=None):
    """Only recheck affected list entries, retaining the original page checkpoints."""
    hidden = {row['id']: None for row in rows if withdrawn(row)}
    rows = [row for row in rows if row['id'] not in hidden]
    if capture:
        claimants = set().union(*(_ids(row.get('claims'), 'conversation_id') for row in rows))
        marked = deleted_ids(uid, claimants, budget=budget) if claimants else set()
        return {**hidden, **{r['id']: capture_view(r, marked) for r in rows if not r.get('is_locked')}}
    candidates = [r for r in rows if not r.get('is_locked')]
    probes = prefetched if prefetched is not None else {}
    if budget and probes:
        budget.charge(disclosure_probes.charged_reads(probes))
    clean = probes.get('markers') is False and all(probes.get(k) == [] for k in copies.PROBE_FIELDS)
    ids = set().union(
        *(
            _ids(r.get('v3_recording_ids'))
            for r in candidates
            if not clean
            or _needs_pairing(r)
            or has_ranges(r)
            or r.get('sync_merged_from')
            or _merged_from(r) != []
            or not _valid_claims(r)
        )
    )
    affected_sources = set(ids)
    listed = _ids(candidates, 'id')
    off_page = {}
    listed_sources = {}
    if ids:
        client = get_firestore_client()
        coll = client.collection('users').document(uid).collection('conversations')
        withdrawal = ('deleted', *WITHDRAWAL_FIELDS, 'is_locked', 'v3_claims_transferred_to')
        docs = budgeted_get_all(client, [coll.document(rid) for rid in sorted(ids)], budget, field_paths=_SOURCE_FIELDS)
        for doc in docs:
            source = doc.to_dict() or {}
            listed_sources[doc.id] = dict(source, updated_at=_revision(doc)) if doc.exists else None
            if (
                doc.exists
                and not source.get('sync_merged_into')
                and not has_ranges(source)
                and _valid_claims(source)
                and not _needs_pairing(source)
                and not any(source.get(key) for key in withdrawal)
            ):
                others = _ids(source.get('claims'), 'conversation_id') - listed
                # Preserve the source's own marker check when clearing a living sibling.
                off_page[doc.id] = others | {doc.id} if others else set()
    claimants = set().union(*off_page.values(), *(_ids(r.get('claims'), 'conversation_id') for r in candidates))
    checked = claimants if probes.get('markers') is not False else set()
    marked = deleted_ids(uid, checked, budget=budget) if checked else set()
    affected_sources.difference_update(rid for rid, others in off_page.items() if not marked.intersection(others))
    copy_sources = (
        {}
        if disclosure_probes.skip_evidence(probes, not clean and disclosure_probes_needed(candidates)[1])
        else copies.evidence(uid, candidates, budget=budget, cards=True, prefetched=probes)
    )
    incomplete_copies = copies.unavailable(copy_sources)
    affected = [
        row
        for row in candidates
        if (
            (incomplete_copies or (copy_sources and copies.overlaps_any(row, copy_sources)))
            and copies.needs_evidence(row, cards=True)
        )
        or (row.get("v3_recording_ids") and merge_speech.typed(row))
        or has_ranges(row)
        or _needs_pairing(row)
        or not _valid_claims(row)
        or marked.intersection(_ids(row.get('claims'), 'conversation_id'))
        or affected_sources.intersection(_ids(row.get('v3_recording_ids')))
    ]
    if not affected:
        return disclosure_probes.finish_views(probes, hidden)
    views: dict[str, dict[str, Any] | None] = {**hidden, **{row['id']: None for row in affected}}
    for view in visible_cards(
        uid,
        affected,
        owner=True,
        allow_claimed_sources=True,
        load=load,
        budget=budget,
        copy_sources=copy_sources,
        listed_sources=listed_sources,
        checked_markers={cid: True for cid in marked},
    ):
        views[view['id']] = view
    for row in affected:
        view = views[row['id']]
        if (
            isinstance(view, IntervalView)
            and not isinstance(view, UnreadView)
            and row.get('status') == 'completed'
            and not merge_speech.typed(row)
        ):
            # Leave validation of the required notes field to the normal Home response model.
            if 'structured' in row:
                view['structured'] = row['structured']
            else:
                view.pop('structured', None)
    return disclosure_probes.finish_views(probes, views)


def uncut(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cards that still have their title. Raises ConversationMarkersUnavailable if that cannot be told now."""
    if any(isinstance(card, UnreadView) for card in cards):
        raise ConversationMarkersUnavailable('Conversation lines unavailable')
    return [card for card in cards if not isinstance(card, IntervalView)]


def audio_allowed(uid: str, cid: str, row: dict[str, Any], *, trim_source: bool = False, pieces: bool = False) -> bool:
    if row.get('id', cid) != cid or row.get('owner_uid', uid) != uid:
        return False
    if row.get('record_audio_removal_pending') or row.get('v3_pending') or recording_policy_denies(row):
        return False
    if not is_visible(uid, cid, row):
        return False
    # The V3 renderer validates and subtracts spans on the audio clock. Keep
    # the claimant checks even before deletion intent has produced a span.
    if not pieces and not trim_source and row.get('v3_recording_ids') and merge_speech.typed(row):
        try:
            return read_card(uid, cid, row, owner=True).view is row
        except CardUnreadable:
            return False
    if not trim_source and not pieces and copies.has_sync(row):
        _, matched = copies.selection(row, copies.evidence(uid, [row]))
        if matched:
            return False
    authority = {'recording': True, 'claims': row.get('claims')} if trim_source else row
    return disclose(uid, authority).row is authority
