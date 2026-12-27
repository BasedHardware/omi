"""Shadow count of owner claims lost only because two voices both sound like the owner.

``speaker_match.arbitrate_owner_matches`` accepts neither voice when two are within the margin. One person split into
two clusters loses the owner label that way. This counts how often the closest voice alone would qualify under a much
stricter distance. It reads finished decisions and returns nothing, so it cannot change a label.
Kill switch: ``OWNER_SELF_CONTENTION_SHADOW_ENABLED``.
"""

from __future__ import annotations

import logging
from math import isfinite
from typing import Any, Mapping, Optional

from prometheus_client import REGISTRY, Counter

from config.refactor_modes import default_on

logger = logging.getLogger(__name__)

OWNER_SELF_CONTENTION_SHADOW_ENV = 'OWNER_SELF_CONTENTION_SHADOW_ENABLED'
# 0.30 sat next to a probable passenger at 0.305 in the 2026-12-23 audit.
OWNER_SELF_CONTENTION_SHADOW_THRESHOLD = 0.25
OUTCOMES = ('would_recover', 'rejected_threshold', 'rejected_person_margin')
PHASES = ('live', 'finished')
# The omi_speaker_evidence_ prefix is already kept by all three sync-family Cloud Run GMP profiles (speaker_evidence_.*).
_NAME = 'omi_speaker_evidence_owner_self_contention_shadow_total'


def _counter() -> Counter:
    try:
        return Counter(
            _NAME,
            'Arbitrations that left no owner because owner-like voices tied, by what a closest-voice rule would do',
            ['phase', 'outcome'],
        )
    except ValueError:  # Already registered by an earlier import (module reload in tests).
        return REGISTRY._names_to_collectors[_NAME]  # type: ignore[attr-defined,return-value]


SHADOW = _counter()
for _phase in PHASES:
    SHADOW.labels(phase=_phase, outcome='would_recover')
    SHADOW.labels(phase=_phase, outcome='rejected_threshold')
    SHADOW.labels(phase=_phase, outcome='rejected_person_margin')


def _inc_shadow(phase: str, outcome: str) -> None:
    if outcome == 'would_recover':
        SHADOW.labels(phase=phase, outcome='would_recover').inc()
    elif outcome == 'rejected_threshold':
        SHADOW.labels(phase=phase, outcome='rejected_threshold').inc()
    else:
        SHADOW.labels(phase=phase, outcome='rejected_person_margin').inc()


def closest_voice_outcome(scores: Mapping[str, float], margin: float) -> str:
    """What the stricter rule would do with the closest owner-like voice."""
    owner = scores['user']
    if not owner < OWNER_SELF_CONTENTION_SHADOW_THRESHOLD:
        return 'rejected_threshold'
    if any(isfinite(other) and other - owner < margin for person, other in scores.items() if person != 'user'):
        return 'rejected_person_margin'
    return 'would_recover'


def observe_owner_contention(
    distances: Mapping[Any, Mapping[str, float]], decisions: Mapping[Any, Any], *, margin: float, live: bool
) -> None:
    """Count one arbitration that rejected every owner claim as contended; never raises."""
    try:
        if not any(d.owner_contended for d in decisions.values()):
            return
        if any(d.person_id == 'user' for d in decisions.values()):
            return  # A clear owner remains; nothing was lost.
        if not default_on(OWNER_SELF_CONTENTION_SHADOW_ENV):
            return
        voices = sorted(
            (
                scores
                for key, scores in distances.items()
                if decisions[key].person_id is None and isfinite(scores.get('user', float('inf')))
            ),
            key=lambda scores: scores['user'],
        )
        closest = voices[0]
        outcome = closest_voice_outcome(closest, margin)
        _inc_shadow('live' if live else 'finished', outcome)
        if live:
            return  # One line per new clip would flood the log; the counter is enough.
        rival: Optional[float] = voices[1]['user'] if len(voices) > 1 else None
        logger.info(
            'event=owner_self_contention_shadow outcome=%s closest=%.3f rival=%s voices=%d people=%d',
            outcome,
            closest['user'],
            'none' if rival is None else f'{rival:.3f}',
            len(voices),
            sum(person != 'user' for person in closest),
        )
    except Exception:  # noqa: BLE001 - telemetry must never change an identity decision
        return
