"""Aggregate ingress/receipt comparisons without retaining payloads or granting custody."""

import os

from prometheus_client import Counter

OBSERVED = Counter(
    'omi_pendant_journal_shadow_bytes', 'Observed audio bytes by available custody proof.', ('transport', 'proof')
)
RANGES = Counter(
    'omi_pendant_journal_shadow_frames', 'Verified v1 frame ordinals by comparison outcome.', ('transport', 'proof')
)


def enabled():
    return os.getenv('PENDANT_JOURNAL_SHADOW', '1').lower() not in ('0', 'false', 'off')


def legacy(transport, size):
    if enabled() and type(size) is int and size > 0:
        OBSERVED.labels(transport, 'unbound').inc(size)


def ranges(transport, proof, frames):
    if enabled() and frames:
        RANGES.labels(transport, proof).inc(frames)
