"""Mode and bounds for the listen socket's conversation epoch (SCA-6366).

``LISTEN_LIFECYCLE_EPOCH`` selects how the live socket learns that its current
conversation row changed elsewhere:

- ``off``: the 5 s Firestore re-read only; writers do not bump the epoch.
- ``shadow``: the 5 s re-read stays authoritative; writers bump and the socket
  also runs the epoch decision and counts what it would have missed.
- ``on``: the socket keeps a cached row and re-reads only on an epoch change, a
  missing/reset key, a Redis error, a pending writer, a degraded pod or every
  ``FALLBACK_SECONDS``; it confirms with a fresh read before any action.

Unset and unknown values mean ``off`` (an unknown value is logged once), so a
typo or a service that never declared the switch keeps the plain poll and its
writers do not bump. The deploy declares ``on`` in ``backend/deploy/runtime_env``
and the backend-listen and pusher charts; ``shadow`` or ``off`` is the kill
switch. Read at the call boundary, so a config roll needs no code change.
"""

from __future__ import annotations

import logging
import os
from typing import Literal, Mapping

logger = logging.getLogger(__name__)

LISTEN_LIFECYCLE_EPOCH_ENV = 'LISTEN_LIFECYCLE_EPOCH'

Mode = Literal['off', 'shadow', 'on']
OFF: Mode = 'off'
SHADOW: Mode = 'shadow'
ON: Mode = 'on'
_MODES = frozenset((OFF, SHADOW, ON))

POLL_SECONDS = 5
# David, 2026-12-03 00:48Z (SCA-6366): a lost bump is caught within 30 s.
FALLBACK_SECONDS = 30
# Writer pending set TTL (refreshed by each pre-bump); must exceed commit time (shadow measures it).
PENDING_MILLISECONDS = 60_000
EPOCH_TTL_SECONDS = 3600
# Per-pod Redis write probe: once per poll interval; a failure degrades the pod for 60 s.
PROBE_TTL_SECONDS = 30
DEGRADE_SECONDS = 60
# Bounded Redis waits so a hung Redis never stalls a writer's commit path.
REDIS_TIMEOUT_SECONDS = 0.5

_warned: set[str] = set()


def mode(environ: Mapping[str, str] | None = None) -> Mode:
    raw = (os.environ if environ is None else environ).get(LISTEN_LIFECYCLE_EPOCH_ENV, '').strip().lower()
    if raw in _MODES:
        return raw  # type: ignore[return-value]
    if raw and raw not in _warned:
        _warned.add(raw)
        logger.warning('event=config_value_unrecognized name=%s', LISTEN_LIFECYCLE_EPOCH_ENV)
    return OFF


def writers_bump(environ: Mapping[str, str] | None = None) -> bool:
    return mode(environ) != OFF
