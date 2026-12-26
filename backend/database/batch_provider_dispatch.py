"""Fresh status-only authorization for batch STT uploads and paid submissions.

A piece of audio may be sent only while its recording, its source and every card they were merged
into are still wanted by the owner. The outcomes are shared with the Go sender:

- ``deleted``: a tombstone, purge mark or erased mark on any link, or the whole piece lies in deleted time.
  Final for this piece.
- ``span_overlap``: only part of the piece is deleted time, or a card made from it is being deleted. It waits:
  sending it would leak that part. Sound from a time the account's owner deleted waits here too
  (``config.deleted_time``): a recorder's date is never proof enough to erase it.
- ``span_unknown``: some time was deleted but the piece or the cut has no usable bounds. It waits.
- ``unavailable``: a failed read, or a merge chain that is broken, loops or is too long. It waits.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
import time

from config import deleted_time
from database.batch_pipeline_policy import unit_privacy_ids
from database.batch_pipeline_privacy import _assert_active_account  # pyright: ignore[reportPrivateUsage]
from database.deleted_time import reference as deleted_time_reference
from utils import deleted_time_counts
from utils.observability.deleted_time import Site, observe
from utils.observability.reasons import DispatchRefusalReason

FIELDS = [
    'wipe_status',
    'deleted',
    'sync_merged_into',
    'v3_audio_purge_pending',
    'v3_audio_erased',
    'deleted_spans',
    'claims',
]
DELETED_TIME_FIELDS = ['version', 'spans']
MAX_ROUNDS = 8
MAX_IDS = 256
READ_SECONDS = 3
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class DispatchBlocked(RuntimeError):
    """No byte of this piece may leave now.

    ``inside_live`` marks a ``deleted`` piece whose recording is still wanted: only its time was deleted.
    """

    def __init__(self, outcome: DispatchRefusalReason, *, inside_live: bool = False):
        super().__init__(outcome.value)
        self.outcome, self.inside_live = outcome, inside_live


def check_dispatch(client, item, job, *, seconds: float = 0.0) -> None:
    """Return when the whole piece may be sent now, else raise ``DispatchBlocked``.

    ``seconds`` is the measured length of the audio about to leave. A decoder may find more than was declared.
    """
    try:
        spans, pending, account = _deleted_time(client, item, job)
        bounds = _bounds(item, seconds)
        outcome = span_outcome(bounds, spans)
        if pending and outcome != DispatchRefusalReason.DELETED:
            # Part of a claim may stay with a surviving card, so it can hold a piece but never retire one.
            outcome = span_outcome(bounds, spans + pending)
            if outcome == DispatchRefusalReason.DELETED:
                outcome = DispatchRefusalReason.SPAN_OVERLAP
        if outcome == DispatchRefusalReason.DELETED and 'capture_clock_reset' not in job:
            # Queued before units said whether their time is only a receipt time: deleted time cannot end it.
            # A recording's own units come from kept pieces, never from the decoder that sets a receipt time.
            if not (job.get('projection_binding') or {}).get('native_record'):
                outcome = DispatchRefusalReason.SPAN_UNKNOWN
        if outcome is None:
            outcome = _account_outcome(account, bounds)
            if deleted_time.mode() is deleted_time.Mode.COUNT:
                deleted_time_counts.later(
                    item.owner_id, lambda spans, now: [_judge(bounds, spans, now)], site=Site.SEND, client=client
                )
    except DispatchBlocked:
        raise
    except Exception as error:
        raise DispatchBlocked(DispatchRefusalReason.UNAVAILABLE) from error
    if outcome is not None:
        raise DispatchBlocked(outcome, inside_live=outcome == DispatchRefusalReason.DELETED)


def _account_outcome(document: dict | None, bounds: tuple[int, int] | None) -> DispatchRefusalReason | None:
    """Whether the time this owner deleted keeps the piece waiting. It never ends a piece."""
    if document is None:
        return None
    verdict = None
    try:
        verdict = _judge(bounds, deleted_time.parse_spans(document), time.time())
    except deleted_time.DeletedTimeUnreadable:
        pass
    observe(Site.SEND, deleted_time.Mode.ON, verdict)
    if verdict is deleted_time.Verdict.KEEP:
        return None
    return DispatchRefusalReason.SPAN_UNKNOWN if verdict is None else DispatchRefusalReason.SPAN_OVERLAP


def _judge(bounds: tuple[int, int] | None, spans, now: float) -> deleted_time.Verdict:
    start, seconds = (None, None) if bounds is None else (bounds[0] / 1e6, (bounds[1] - bounds[0]) / 1e6)
    return deleted_time.judge(spans, start, seconds, trusted=bounds is not None, now=now)


def span_outcome(bounds: tuple[int, int] | None, spans: list) -> DispatchRefusalReason | None:
    """Compare ``[start, end)`` of the piece with the union of the deleted ``[start, end)`` spans.

    Both are whole microseconds, the precision of the stored times. Touching a span is not an overlap.
    Any span without usable bounds makes the answer unknown.
    """
    if not spans:
        return None
    cuts = []
    for span in spans:
        start, end = (_micros(span.get(key)) for key in ('start', 'end')) if isinstance(span, dict) else (None, None)
        if start is None or end is None or end <= start:
            return DispatchRefusalReason.SPAN_UNKNOWN
        cuts.append((start, end))
    if bounds is None:
        return DispatchRefusalReason.SPAN_UNKNOWN
    start, end = bounds
    inside = sorted((a, b) for a, b in cuts if a < end and b > start)
    if not inside:
        return None
    covered = start
    for a, b in inside:
        if a > covered:
            return DispatchRefusalReason.SPAN_OVERLAP
        covered = max(covered, b)
    return DispatchRefusalReason.DELETED if covered >= end else DispatchRefusalReason.SPAN_OVERLAP


def _micros(value) -> int | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None:
        return None
    return (value - _EPOCH) // timedelta(microseconds=1)


def _bounds(item, measured: float) -> tuple[int, int] | None:
    # A receipt clock places audio when it arrived, not when it was recorded.
    if item.capture_time_trust == 'untrusted' or item.capture_clock_reset:
        return None
    start, seconds = item.capture_at, max(item.duration_seconds, measured)
    if not (math.isfinite(start) and math.isfinite(seconds) and start > 0 and seconds > 0):
        return None
    return round(start * 1e6), round((start + seconds) * 1e6)


def _deleted_time(client, item, job) -> tuple[list, list, dict | None]:
    """Published deleted spans, the claims of deleted cards whose spans are not published yet, and the
    account's own deleted time."""
    binding = job.get('projection_binding') or {}
    target = binding.get('target_conversation_id')
    required = set()
    if binding.get('native_record') or binding.get('record_origin'):
        required.add(target or item.conversation_id)
    roots = unit_privacy_ids(job)
    roots.update(
        k for k in (item.conversation_id, item.capture_source_conversation_id, *item.source_conversation_ids) if k
    )
    cards, claimed = set(roots), set()
    # One batch is one consistent snapshot. Links are followed again from the roots in each: a card
    # that an earlier batch passed through may since have been deleted while the audio moved elsewhere.
    for _ in range(MAX_ROUNDS):
        if len(cards) + len(claimed) > MAX_IDS or None in required:
            break
        rows, marked, account = _read(client, item.owner_id, cards, claimed)
        walk = _walk(roots, rows, marked)
        if not (walk.reached <= cards and walk.claimed <= claimed):
            cards, claimed = walk.reached, walk.claimed
            continue
        # A chunk identity can precede its first card. A link must end at an existing one.
        if walk.broken or not (required | walk.targets) <= rows.keys():
            break
        pending = [c for c in walk.claims if c is None or c['conversation_id'] in marked]
        return walk.spans, pending, account
    raise DispatchBlocked(DispatchRefusalReason.UNAVAILABLE)


def _read(client, uid, cards, claimed) -> tuple[dict, set, dict | None]:
    """``{id: row}`` of the cards that exist, which cards and claimed cards carry a delete mark, and the
    account's deleted time."""
    user = client.collection('users').document(uid)
    account = client.collection('account_deletions').document(uid)
    refs = {account.path: account}
    for collection, ids in (('conversations', cards), ('deleted_conversations', cards | claimed)):
        for cid in ids:
            if not _valid(cid):
                raise ValueError('invalid source')
            ref = user.collection(collection).document(cid)
            refs[ref.path] = ref
    fields, rows, marked, deleted = FIELDS, {}, set(), None
    if deleted_time.mode() is deleted_time.Mode.ON:
        ref = deleted_time_reference(client, uid)
        refs[ref.path], fields = ref, FIELDS + DELETED_TIME_FIELDS
    for snap in client.get_all(list(refs.values()), field_paths=fields, retry=None, timeout=READ_SECONDS):
        ref = refs.pop(snap.reference.path)
        if ref.path == account.path:
            _assert_active_account(snap)
        elif ref.parent.id == deleted_time.COLLECTION:
            deleted = snap.to_dict() if snap.exists else None
        elif snap.exists and ref.parent.id == 'deleted_conversations':
            marked.add(ref.id)
        elif snap.exists:
            rows[ref.id] = snap.to_dict() or {}
    if refs:
        raise ValueError('incomplete read')
    return rows, marked, deleted


def _valid(cid) -> bool:
    return isinstance(cid, str) and bool(cid) and '/' not in cid and len(cid.encode()) <= 256


@dataclass
class _Walk:
    reached: set = field(default_factory=set)
    targets: set = field(default_factory=set)
    claimed: set = field(default_factory=set)
    claims: list = field(default_factory=list)
    spans: list = field(default_factory=list)
    broken: bool = False


def _walk(roots, rows, marked) -> _Walk:
    """Follow every merge link from the roots. A definite mark on any card reached decides at once."""
    walk = _Walk()
    for root in roots:
        cid, seen = root, set()
        while cid is not None:
            if cid in seen:
                walk.broken = True
                break
            seen.add(cid)
            row = rows.get(cid)
            if cid in marked:
                raise DispatchBlocked(DispatchRefusalReason.DELETED)
            link = None
            if row is not None and cid not in walk.reached:
                _collect(walk, row)
            if row is not None:
                link = row.get('sync_merged_into') or None
                if link is not None and not _valid(link):
                    walk.broken, link = True, None
            walk.reached.add(cid)
            if link is not None:
                walk.targets.add(link)
            cid = link
    return walk


def _collect(walk: _Walk, row: dict) -> None:
    purge, erased, deleted = (row.get(k) for k in ('v3_audio_purge_pending', 'v3_audio_erased', 'deleted'))
    if purge is True or erased is True or (deleted is True and not row.get('sync_merged_into')):
        raise DispatchBlocked(DispatchRefusalReason.DELETED)
    # Keep walking: a definite mark on another card still decides over a malformed one.
    if any(flag is not None and type(flag) is not bool for flag in (purge, erased, deleted)):
        walk.broken = True
    spans = row.get('deleted_spans')
    if spans is not None:
        walk.spans.extend(spans if isinstance(spans, list) else [None])
    # Deleting a card marks it first. Its claim leaves the recording, and its span appears, a moment later.
    claims = row.get('claims')
    for claim in (claims if isinstance(claims, list) else [None]) if claims is not None else ():
        cid = claim.get('conversation_id') if isinstance(claim, dict) else None
        if _valid(cid):
            walk.claimed.add(cid)
            walk.claims.append(claim)
        else:
            walk.claims.append(None)
