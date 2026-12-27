"""Reversible durable parking of historical enrichment, without deleting debt."""

from collections.abc import Callable
from datetime import datetime, timezone
import logging
import math
import time
import uuid

from config import enrichment as enrichment_config
from config.summary_guarantee import first_week_open
from config import held_backlog
from utils.enrichment import late_words

logger = logging.getLogger(__name__)
REASON = 'age_gate_72h'
# Deferral reason for an open capture nothing can finish: park it recoverably.
UNCLOSABLE = 'open_capture_unclosable'
LIVE_CUSTODY_DEFERRALS = ('pending_live_bridge', 'open_live_target')
# Waiting on a live capture for longer than this is backlog, not a recording.
LIVE_CUSTODY_MAX_SECONDS = 48 * 3600


def max_age_seconds() -> float:
    try:
        hours = float(enrichment_config.max_age_hours())
        seconds = hours * 3600
        if hours < 0 or not math.isfinite(seconds):
            return 72 * 3600
        return seconds
    except ValueError:
        return 72 * 3600


def timestamp(value) -> float | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        value = value.timestamp()
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            value = parsed.replace(tzinfo=timezone.utc).timestamp() if parsed.tzinfo is None else parsed.timestamp()
        except ValueError:
            return None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
        return float(value)
    return None


def expired(row, created_at=None, *, now: float) -> bool:
    # A stamped first-week window is not historical history: parking it would
    # silently end a new payer's guarantee days before the window closes.
    if first_week_open(row, now=now):
        return False
    seconds = max_age_seconds()
    if seconds == 0:
        return False
    cutoff = now - seconds
    # The live owner may keep deferring even if a projection refreshed the
    # conversation's age. Bound the custody episode independently.
    if row.get('deferred_reason') in LIVE_CUSTODY_DEFERRALS:
        since = timestamp(row.get('deferred_since'))
        if since is not None and since < now - min(seconds, LIVE_CUSTODY_MAX_SECONDS):
            return True
    reopened = timestamp(row.get('age_gate_reopened_at'))
    if reopened is not None and reopened >= cutoff:
        return False  # New content reopened it; the stamp ages out into normal expiry.
    return any(
        value is not None and value < cutoff
        for value in (timestamp(row.get('first_pending_at')), timestamp(created_at))
    )


def parked(row) -> bool:
    return bool(row.get('age_gate_parked') or row.get('deferred_reason') == REASON)


def reopened_fields(now: float) -> dict:
    """Clear a park (or any deferral) by value and grant one fresh age window."""
    return {'age_gate_parked': None, 'deferred_reason': None, 'deferred_since': None, 'age_gate_reopened_at': now}


def text_expired(row, written_at: float, *, now: float) -> bool:
    """Whether text written at ``written_at`` is itself too old to reopen this parked row."""
    return expired({**row, **reopened_fields(written_at), 'first_pending_at': written_at}, now=now)


def needs_park_repair(row) -> bool:
    return row.get('dormant') is not True or row.get('due_at') is not None


def park_row(row, *, now: float):
    # Keep identity, version, policy, first acceptance and every custody field.
    # A new token fences all old wakes; never steal an active lease.
    result = dict(row)
    result.update(
        age_gate_parked=True,
        dormant=True,
        deferred_reason=REASON,
        deferred_since=now,
        due_at=None,
        task_due_at=None,
        task_token=uuid.uuid4().hex,
        owner=None,
        lease_until=0,
    )
    return result


def conversation_created_at(row, client, *, transaction=None):
    if client is None or not row.get('uid') or not row.get('conversation_id'):
        return None
    snapshot = (
        client.collection('users')
        .document(row['uid'])
        .collection('conversations')
        .document(row['conversation_id'])
        .get(field_paths=['created_at', 'idle_backlog'], transaction=transaction)
    )
    data = snapshot.to_dict() or {} if snapshot.exists else {}
    marker = data.get('idle_backlog') or {}
    if (
        marker.get('conversation_id') == row['conversation_id']
        and marker.get('mode') in {'title_emoji', 'title_emoji_full_on_open', 'full'}
        and (marker.get('opened_at') or marker.get('projected_at'))
    ):
        return marker.get('opened_at') or marker['projected_at']
    return data.get('created_at')


def expiration_patch(
    row, client, *, now: float, load_created_at: Callable[[], object] | None = None, allow_pilot: bool = True
):
    """Return a parking update for the caller's current, unleased row."""
    if parked(row):
        return park_row(row, now=now) if needs_park_repair(row) else None
    seconds = max_age_seconds()
    if seconds == 0 or now <= seconds or first_week_open(row, now=now):
        return None
    if expired(row, now=now):
        return None if allow_pilot and held_backlog.candidate(row) else park_row(row, now=now)
    if load_created_at is None:
        if client is None:
            from utils.enrichment import outbox

            client = outbox.get_firestore_client()
        created_at = conversation_created_at(row, client)
    else:
        created_at = load_created_at()
    if expired(row, created_at, now=now):
        return None if allow_pilot and held_backlog.candidate(row) else park_row(row, now=now)
    return None


def record_parked(row=None) -> None:
    """``row`` is the obligation as it was before this park, when this call made it."""
    logger.info('event=enrichment_age_gate outcome=parked reason=%s', REASON)
    if row and not parked(row):
        late_words.record_expired(row)


def park_if_expired(
    row_id: str, token: str | None, *, now: float | None = None, client=None, allow_pilot: bool = True
) -> bool:
    """CAS park only this unleased wake. True means it is durably parked.

    HTTP preflight can nominate a marked row for a budgeted direct claim. Demand
    admission must disable this exemption before it can schedule another wake.
    """
    seconds = max_age_seconds()
    current = time.time() if now is None else now
    if seconds == 0 or current <= seconds:
        return False
    from utils.enrichment import outbox

    before = None

    def update(old):
        nonlocal before
        before = old
        if old is None:
            return old, False
        owns_wake = token is None or old.get('task_token') == token
        unleased = (old.get('lease_until') or 0) <= current
        if parked(old):
            if needs_park_repair(old) and owns_wake and unleased:
                return park_row(old, now=current), True
            return old, True
        if old.get('dormant') or not owns_wake or not unleased:
            return old, False
        updated = expiration_patch(old, client, now=current, allow_pilot=allow_pilot)
        return (updated, True) if updated else (old, False)

    result = outbox.mutate_row(row_id, update, client=client)
    if result:
        record_parked(before)
    return result
