"""Aggregate-only Android Play recovery counters. No case, device, account or token keys."""

from datetime import date, datetime, timedelta, timezone
from typing import Any

from google.cloud.firestore import Increment

from database import _client

EVENTS = ('hint_shown', 'sign_in_completed', 'restore_succeeded', 'support_assisted_resolution')


def _bucket(day: date):
    return _client.get_firestore_client().collection('play_restore_totals').document(day.isoformat())


def increment(event: str) -> None:
    if event not in EVENTS:
        raise ValueError('Unknown restore event')
    now = datetime.now(timezone.utc)
    _bucket(now.date()).set({event: Increment(1), 'expires_at': now + timedelta(days=90)}, merge=True)


def fortnight(start: date) -> dict[str, int | float | None]:
    totals = dict.fromkeys(EVENTS, 0)
    for offset in range(14):
        row: dict[str, Any] = _bucket(start + timedelta(days=offset)).get().to_dict() or {}
        for event in EVENTS:
            totals[event] += row.get(event, 0)
    result = {event: count if count >= 10 else None for event, count in totals.items()}
    shown, restored = result['hint_shown'], result['restore_succeeded']
    return {**result, 'restore_per_hint': restored / shown if shown and restored else None}
