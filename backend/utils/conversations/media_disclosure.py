"""Read-time privacy checks for existing media and operator or shared views."""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, TypeGuard

from google.api_core.exceptions import GoogleAPICallError, RetryError

from database import conversation_tombstones
from database._client import get_firestore_client
from database.batch_account_authority_schema import recording_policy_denies
from database.conversation_disclosure import disclose, project_intervals, recorded_no_speech, transcript_fits_card
from database.conversation_markers import ConversationMarkersUnavailable, deleted_ids, has_markers
from utils.conversations import pre_pairing_quarantine as pairing

_READ_ERRORS = (GoogleAPICallError, RetryError, TimeoutError)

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
)


def pairing_allows(uid: str, row: dict[str, Any], *, firestore_client: Any = None, strict: bool = False) -> bool:
    """Old untrusted captures may predate the stored quarantine marker. ``strict`` raises a failed read."""
    if pairing.is_pre_pairing_quarantined(row):
        return False
    if row.get('capture_time_trust') != 'untrusted' or row.get('manual_end'):
        return True
    try:
        anchor = pairing.resolve_pairing_anchor(
            uid, recordings=[row], device_key=row.get("client_device_id"), firestore_client=firestore_client
        )
        if anchor is None or not any(pairing.utc_datetime(row.get(key)) for key in ('started_at', 'finished_at')):
            return False
        if row.get('v3_derived'):
            return not pairing.should_quarantine_derived(row, [row], anchor)
        return not pairing.should_quarantine_untrusted_conversation(row, anchor)
    except _READ_ERRORS:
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
_Source = tuple[dict[str, Any] | None, bool]
# Sources by id and deletion markers by path, read once for a page of cards.
_Page = tuple[dict[str, _Source], dict[str, bool]]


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


# Where the card is in the pipeline, never what was said: without it a client shows a recording
# that is still going as finished, and stops asking for news.
STATE_FIELDS = ('tile_state', 'home_step', 'v3_derived')


class IntervalView(dict[str, Any]):
    """Output only. Never enrich this subset with stored derivatives of the entire card."""


def _windows(
    source: dict[str, Any],
    cid: str,
    others: dict[str, list[dict[str, Any]]],
    allowed: list[_Window],
    removed: list[_Window],
    reach: list[_Window],
) -> bool:
    claims = source.get('claims', [])
    deleted = source.get('deleted_spans', [])
    if not isinstance(claims, list) or not isinstance(deleted, list):
        raise ValueError
    removed.extend(_interval(span) for span in deleted)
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


def _project(
    row: dict[str, Any],
    allowed: list[_Window],
    removed: list[_Window],
    withheld: bool,
    reach: list[_Window],
    elsewhere: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if not allowed:
        return None
    start, end = pairing.utc_datetime(row.get('started_at')), pairing.utc_datetime(row.get('finished_at'))
    if start is None or end is None or start >= end:
        return None

    def spans(windows: list[_Window]) -> list[dict[str, Any]]:
        return [dict(start=a, end=b) for a, b in windows]

    cuts = [(a, b) for a, b in removed if a < end and b > start]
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
    if (
        intervals[0][0] == start
        and intervals[-1][1] == end
        and all(_is_pause(a[1], b[0], reach) for a, b in zip(intervals, intervals[1:]))
        # Joining across a pause needs a card no other conversation claims any part of.
        and (len(intervals) == 1 or not any(_touches(claim, start, end) for claim in elsewhere))
        and not withheld
        and not cuts
        and (
            recorded_no_speech(row)
            or transcript_fits_card(segments, (end - start).total_seconds())
            and _claimed(segments, start, intervals)
        )
    ):
        return row
    result = project_intervals(row, spans(cuts), claims=spans([w for w in intervals if w[0] < w[1]]))
    if not result.row:
        return None
    view = IntervalView(result.row, structured={'title': '', 'overview': ''})
    view.update({k: row[k] for k in ('visibility', 'source', 'discarded', *STATE_FIELDS) if k in row})
    return view


def _load(client: Any, user: Any, ids: list[str]) -> dict[str, _Source]:
    docs, markers = user.collection('conversations'), user.collection('deleted_conversations')
    pairs = [(docs.document(rid), markers.document(rid)) for rid in dict.fromkeys(ids)]
    refs = [ref for pair in pairs for ref in pair]
    snapshots = {doc.reference.path: doc for doc in client.get_all(refs, field_paths=_SOURCE_FIELDS)}
    return {
        ref.id: (snapshots[ref.path].to_dict() if snapshots[ref.path].exists else None, snapshots[marker.path].exists)
        for ref, marker in pairs
    }


def _resolve_source(uid: str, rid: str, client: Any, user: Any, sources: dict[str, _Source], strict: bool) -> _Source:
    """Follow only same-owner merge donors with reciprocal live lineage."""
    seen: set[str] = set()
    for _ in range(16):
        if rid in seen:
            raise ValueError
        if rid not in sources:
            sources.update(_load(client, user, [rid]))
        source, marker = sources[rid]
        if source is None and not marker and not seen:
            return None, False
        if not isinstance(source, dict) or source.get('id', rid) != rid or source.get('owner_uid', uid) != uid:
            raise ValueError
        blocked = (
            marker
            or source.get('v3_audio_erased')
            or source.get('v3_audio_purge_pending')
            or source.get('is_locked')
            or not pairing_allows(uid, source, firestore_client=client, strict=strict)
        )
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
        return source, bool(blocked or source.get('deleted') or source.get('v3_claims_transferred_to'))
    raise ValueError


def _last_word(row: dict[str, Any]) -> datetime | None:
    """A line can run past the end of its card. None if the row does not tell, as one read without its lines."""
    start, end = pairing.utc_datetime(row.get('started_at')), pairing.utc_datetime(row.get('finished_at'))
    lines = row.get('transcript_segments')
    if start is None or end is None or not isinstance(lines, list):
        return None
    try:
        return max([end, *(start + timedelta(seconds=line['end']) for line in lines)])
    except (TypeError, KeyError, ValueError, OverflowError):
        return None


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
    page: _Page | None = None,
    listed: bool = False,
) -> dict[str, Any] | None:
    """Verify live reciprocal sources with masked reads, then check each card segment.

    With ``page`` a failed read raises instead of hiding the card. A ``listed`` card of an owner stays as stored
    unless a deletion touches it. None for one read without its lines means that only they can tell.
    """
    ids = row.get('v3_recording_ids')
    if ids is None or ids == []:
        return row
    if not isinstance(ids, list) or not all(_valid_id(rid) and rid != cid for rid in ids):
        return None
    try:
        client = firestore_client if firestore_client is not None else get_firestore_client()
        user = client.collection('users').document(uid)
        markers = user.collection('deleted_conversations')
        sources = page[0] if page else _load(client, user, ids)
        others: dict[str, list[dict[str, Any]]] = {}
        allowed: list[_Window] = []
        removed: list[_Window] = []
        reach: list[_Window] = []
        shared: list[_Window] = []
        elsewhere: list[dict[str, Any]] = []
        redirects: dict[str, str] = {}
        withheld = uncertain = False
        for rid in dict.fromkeys(ids):
            source, blocked = _resolve_source(uid, rid, client, user, sources, page is not None)
            if source is None:
                uncertain = True
            elif blocked:
                # An unavailable source can only be isolated with authoritative bounds.
                removed.append(_interval(dict(start=source.get('started_at'), end=source.get('finished_at'))))
                withheld = True
            elif not _windows(source, cid, others, allowed, removed, reach):
                uncertain = True
            elif _valid_id(target := source.get('id')) and target != rid:
                redirects[rid] = target
        if others:
            # Intent can precede claim removal. A partial batch response is not clearance.
            refs = [markers.document(other) for other in others]
            found = [] if page else client.get_all(refs, field_paths=['id'])
            intents = page[1] if page else {doc.reference.path: doc.exists for doc in found}
            for ref in refs:
                if intents[ref.path]:
                    removed.extend(_interval(claim) for claim in others[ref.id])
                    continue
                for claim in others[ref.id]:
                    # A line can straddle two live conversations. That hides nothing from the person who owns both.
                    if owner and claim.get('start') and claim.get('end'):
                        shared.append(_claim_window(claim))
                    else:
                        elsewhere.append(claim)
        start, end = pairing.utc_datetime(row.get('started_at')), _last_word(row)
        # A deletion elsewhere in the same recording says nothing about this card.
        clear = not removed or bool(
            not withheld and start and end and not any(a < end and b > start for a, b in removed)
        )
        if page and owner and clear and (uncertain or listed):
            return row
        if uncertain:
            return _owner_text(row) if owner and clear else None
        view = _project(row, [*allowed, *shared], removed, withheld, reach, elsewhere)
        if view is row and resolved_merges is not None:
            resolved_merges.update(redirects)
        return view
    except _READ_ERRORS:
        if page:
            raise
        return None
    except (KeyError, ValueError, OverflowError):
        return None


def is_visible(uid: str, cid: str | None, row: dict[str, Any], *, marked: bool | None = None) -> bool:
    """A deletion marker revokes access even if the document still exists. ``marked`` is that marker, already read."""
    if cid is None or not _valid_id(cid):
        return False
    if row.get('deleted') or row.get('v3_audio_erased') or row.get('v3_audio_purge_pending'):
        return False
    if marked is not None:
        return not marked and pairing_allows(uid, row, strict=True)
    try:
        return pairing_allows(uid, row) and not conversation_tombstones.is_deleted(uid, cid)
    except _READ_ERRORS:
        return False


def visible_cards(
    uid: str,
    rows: list[dict[str, Any]],
    *,
    owner: bool = False,
    load: Callable[[list[str]], list[dict[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """What a reader may see of a page: ``is_visible``, then ``project_card``, with the reads of the page in batches.

    Rows need ``v3_recording_ids``, ``started_at``, ``finished_at`` and the decoded ``transcript_segments``. A query
    that leaves out ``v3_recording_ids`` gets nothing cut. Raises ConversationMarkersUnavailable if a source or a
    deletion marker cannot be read, so a failed read never looks like a shorter list. A locked row comes back as
    stored: the caller must withhold its text.

    An owner's list row, read without ``transcript_segments``, comes back as stored unless a deletion touches it. Near a
    deletion only its lines tell, so ``load`` reads those rows again. A row with a cut comes back with its lines.
    """
    if not rows:
        return []
    client = get_firestore_client()
    user = client.collection('users').document(uid)
    markers = user.collection('deleted_conversations')
    sources: dict[str, _Source] = {}
    listed = {row.get('id'): row for row in rows if 'transcript_segments' not in row}

    def ids(values: object, key: str | None = None) -> set[str]:
        items = values if isinstance(values, list) else []
        if key:
            items = [item.get(key) for item in items if isinstance(item, dict)]
        return {item for item in items if _valid_id(item)}

    def project(row: dict[str, Any]) -> dict[str, Any] | None:
        if row.get('is_locked'):
            return row
        cid = row['id']
        return project_card(uid, cid, row, firestore_client=client, owner=owner, page=page, listed=cid in listed)

    try:
        if owner and len(listed) == len(rows) and not has_markers(uid, client=client):
            # Every deletion leaves a marker, so nothing was cut from these cards.
            return [row for row in rows if is_visible(uid, row.get('id'), row, marked=False)]
        wanted = set[str]().union(*(ids(row.get('v3_recording_ids')) for row in rows))
        while wanted := wanted - sources.keys():
            sources.update(_load(client, user, [*wanted]))
            # The claims of a merged recording are on the one it was merged into.
            wanted = ids([source for source, _ in sources.values()], 'sync_merged_into')
        claims = [source.get('claims') for source, _ in sources.values() if source]
        cids = ids(rows, 'id').union(*(ids(group, 'conversation_id') for group in claims))
        deleted = deleted_ids(uid, cids, client=client)
        page = sources, {markers.document(cid).path: cid in deleted for cid in cids}
        shown = [row for row in rows if is_visible(uid, row.get('id'), row, marked=row.get('id') in deleted)]
        cards = {row['id']: project(row) for row in shown}
        near = [row for row in shown if owner and cards[row['id']] is None and row['id'] in listed]
        for row in load([row['id'] for row in near]) if load and near else near:
            if 'transcript_segments' in row:
                view = project(row)
                cards[row['id']] = listed[row['id']] if view is row else view
            else:
                # Its lines cannot be read now. The card keeps its place without its notes.
                cards[row['id']] = _owner_text({**row, 'structured': {'title': '', 'overview': ''}})
    except (*_READ_ERRORS, KeyError) as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    return [card for row in shown if (card := cards[row['id']]) is not None]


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
