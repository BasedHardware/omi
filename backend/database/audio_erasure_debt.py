"""Completed UTC rotation summaries. Only the individual sources carry erasure obligations."""

from datetime import datetime, timedelta, timezone
import os
import re
from typing import Any

RETENTION_DAYS = 30


def add_cap_window(
    batch: Any, client: Any, start: datetime, end: datetime, *, unknown_link: int, deferred: int, partial: int
) -> None:
    """Write only at completion, in the same conditional batch that advances the cursor."""
    if start.tzinfo is None or end.tzinfo is None or end <= start:
        raise ValueError('Invalid window')
    start, end = (dt.astimezone(timezone.utc).replace(microsecond=0) for dt in (start, end))
    if end <= start or any(type(n) is not int or n < 0 for n in (unknown_link, deferred, partial)):
        raise ValueError('Invalid rotation totals')
    key = f'cap_retained__{start:%Y%m%dT%H%M%SZ}__{end:%Y%m%dT%H%M%SZ}'
    sha = os.environ.get('OMI_BACKEND_RELEASE_SHA', '')
    batch.set(
        client.collection('audio_erasure_debt_windows').document(key),
        {
            'schema_version': 1,
            'type': 'cap_retained',
            'revision': sha if re.fullmatch('[0-9a-f]{40}', sha) else None,
            'window_start': start,
            'window_end': end,
            'unknown_link': unknown_link,
            'partial': partial,
            'deferred': deferred,
            # A dated cursor cannot observe undated writes or deduplicate across rotations.
            'undated_transitions': None,
            'revisits': None,
            'unique_remaining': None,
            'round_complete': True,
            'expires_at': end + timedelta(days=RETENTION_DAYS),
        },
    )
