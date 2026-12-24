"""Fresh status-only authorization for batch STT uploads and paid submissions.

A piece of audio may be sent only while its recording, its source and every card they were merged
into are still wanted by the owner. The outcomes are shared with the Go sender:

- ``deleted``: a tombstone, purge mark or erased mark on any link, or the whole piece lies in deleted time.
  Final for this piece.
- ``span_overlap``: only part of the piece is deleted time. It waits: sending it would leak that part.
- ``span_unknown``: some time was deleted but the piece or the cut has no usable bounds. It waits.
- ``unavailable``: a failed read, or a merge chain that is broken, loops or is too long. It waits.
"""

from datetime import datetime, timedelta, timezone
import math

from database.batch_pipeline_policy import unit_privacy_ids
from database.batch_pipeline_privacy import _assert_active_account
from utils.observability.reasons import DispatchRefusalReason

FIELDS = ['wipe_status', 'deleted', 'sync_merged_into', 'v3_audio_purge_pending', 'v3_audio_erased', 'deleted_spans']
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


def check_dispatch(client, item, job) -> None:
    """Return when the whole piece may be sent now, else raise ``DispatchBlocked``."""
    try:
        spans = _deleted_spans(client, item, job)
        outcome = span_outcome(_bounds(item), spans)
    except DispatchBlocked:
        raise
    except Exception as error:
        raise DispatchBlocked(DispatchRefusalReason.UNAVAILABLE) from error
    if outcome is not None:
        raise DispatchBlocked(outcome, inside_live=outcome == DispatchRefusalReason.DELETED)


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


def _bounds(item) -> tuple[int, int] | None:
    # A receipt clock places audio when it arrived, not when it was recorded.
    if item.capture_time_trust == 'untrusted':
        return None
    start, seconds = item.capture_at, item.duration_seconds
    if not (math.isfinite(start) and math.isfinite(seconds) and start > 0 and seconds > 0):
        return None
    return round(start * 1e6), round((start + seconds) * 1e6)


def _deleted_spans(client, item, job) -> list:
    binding = job.get('projection_binding') or {}
    target = binding.get('target_conversation_id')
    required = set()
    if binding.get('native_record') or binding.get('record_origin'):
        required.add(target or item.conversation_id)
    ids = unit_privacy_ids(job)
    ids.update(
        k for k in (item.conversation_id, item.capture_source_conversation_id, *item.source_conversation_ids) if k
    )
    user = client.collection('users').document(item.owner_id)
    account = client.collection('account_deletions').document(item.owner_id)
    # A chunk identity can precede its first card. A redirect must terminate at an existing card.
    # Re-read the whole chain together whenever it grows.
    for _ in range(MAX_ROUNDS):
        if len(ids) > MAX_IDS or None in required:
            break
        refs = {account.path: account}
        for cid in ids:
            if not isinstance(cid, str) or not cid or '/' in cid or len(cid.encode()) > 256:
                raise ValueError('invalid source')
            for collection in ('conversations', 'deleted_conversations'):
                ref = user.collection(collection).document(cid)
                refs[ref.path] = ref
        redirects, present, spans, malformed = {}, set(), [], False
        for snap in client.get_all(list(refs.values()), field_paths=FIELDS, retry=None, timeout=READ_SECONDS):
            ref = refs.pop(snap.reference.path)
            if ref.path == account.path:
                _assert_active_account(snap)
            elif ref.parent.id == 'deleted_conversations':
                if snap.exists:
                    raise DispatchBlocked(DispatchRefusalReason.DELETED)
            elif snap.exists:
                present.add(ref.id)
                row = snap.to_dict() or {}
                flags = [row.get(k) for k in ('v3_audio_purge_pending', 'v3_audio_erased', 'deleted')]
                link = row.get('sync_merged_into')
                if flags[0] is True or flags[1] is True or (flags[2] is True and not link):
                    raise DispatchBlocked(DispatchRefusalReason.DELETED)
                # Keep reading: a definite mark on another link still decides over a malformed one.
                if any(flag is not None and type(flag) is not bool for flag in flags):
                    malformed = True
                    continue
                cut = row.get('deleted_spans')
                if cut is not None:
                    spans.extend(cut if isinstance(cut, list) else [None])
                if link:
                    if isinstance(link, str):
                        redirects[ref.id] = link
                    else:
                        malformed = True
        if refs or malformed:
            raise DispatchBlocked(DispatchRefusalReason.UNAVAILABLE)
        targets = set(redirects.values())
        if not targets <= ids:
            ids.update(targets)
            continue
        if not (required | targets) <= present:
            raise DispatchBlocked(DispatchRefusalReason.UNAVAILABLE)
        for cid in redirects:
            seen = set()
            while cid in redirects:
                if cid in seen:
                    raise DispatchBlocked(DispatchRefusalReason.UNAVAILABLE)
                seen.add(cid)
                cid = redirects[cid]
        return spans
    raise DispatchBlocked(DispatchRefusalReason.UNAVAILABLE)
