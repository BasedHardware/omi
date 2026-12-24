"""Compatibility for released Windows clients that delete from list-view data."""

import re

from fastapi import Request
from prometheus_client import Counter

OMI_WINDOWS_RETENTION_GUARD_TOTAL = Counter(
    'omi_windows_retention_guard_total',
    'Empty conversation lists returned to prevent automatic deletion by legacy Windows cleanup',
)

# Both 1.0.0 tags and 1.0.1 through 1.0.35 use this sweep. The first tag sent no platform header.
_RELEASES = frozenset(f'omi-windows/1.0.{patch}' for patch in range(36))


def is_legacy_retention_sweep(request: Request | None) -> bool:
    if request is None:
        return False
    ua = request.headers.get('user-agent', '').lower()
    if 'windows nt ' not in ua or request.headers.get('x-app-platform', 'windows').lower() != 'windows':
        return False
    # Only retentionSweep sends this pair alone. Tasks adds statuses and sync uses 30.
    if request.scope.get('query_string') not in (b'limit=200&offset=0', b'offset=0&limit=200'):
        return False
    tokens = ua.split()
    return bool(_RELEASES.intersection(tokens)) and any(re.fullmatch(r'electron/\d+(?:\.\d+)*', t) for t in tokens)
