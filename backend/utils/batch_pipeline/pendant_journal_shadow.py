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
    return os.getenv('PENDANT_JOURNAL_SHADOW', '1').lower() not in ('0', 'false', 'off', 'no')


def legacy(transport, size, proof='unbound'):
    if enabled() and type(size) is int and size > 0:
        OBSERVED.labels(transport, proof).inc(size)


def ranges(transport, proof, frames):
    if enabled() and frames:
        RANGES.labels(transport, proof).inc(frames)


def socket(data, source_claim):
    """Count arrival even for a dropped/undecodable packet. A claim alone cannot earn an ack."""
    if not enabled() or not data:
        return
    from utils.capture_evidence import parse_live_frame

    valid = isinstance(source_claim, dict) and parse_live_frame(source_claim, len(data)) is not None
    legacy('socket', len(data), 'claimed' if valid else 'unbound')
