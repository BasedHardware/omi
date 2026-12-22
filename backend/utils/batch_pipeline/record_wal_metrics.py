"""Closed-vocabulary custody answers and durable, phone-independent backlog."""

import math
import time

from prometheus_client import Counter, Gauge, Histogram

from database.record_wal_handoff import pending_sample
from database.record_wal_capacity import sample as capacity_sample

_fresh_until = 0.0


class _SampleGauge(Gauge):
    def collect(self):
        if time.monotonic() < _fresh_until:
            yield from super().collect()


def deactivate():
    global _fresh_until
    _fresh_until = 0.0


answers = Counter('omi_record_wal_handoff_answers_total', 'WAL custody answers', ['outcome'])
settlements = Counter(
    'omi_record_wal_handoff_settlements_total',
    'Phase 2 settlement decisions for held WAL originals, by closed outcome',
    ['outcome'],
)
# SCA-9435: one count per decision on an expired upload. The omi_record_wal_handoff_ prefix keeps it scraped.
late_uploads = Counter(
    'omi_record_wal_handoff_late_upload_total',
    'Expired uploads accepted by recording origin, and closed-record settlement results without a grant',
    ['outcome'],
)
for _outcome in (
    'identity_accepted',
    'covered',
    'uncovered',
    'differs',
    'memo_uncovered',
    'check_failed',
    'busy',
    'not_ready',
    'custody_refused',
    'write_failed',
):
    late_uploads.labels(_outcome)
settled_speech_seconds = Counter(
    'omi_record_wal_handoff_settled_speech_seconds_total',
    'Phone-copy speech seconds proven heard by the record at settlement',
)
pending = _SampleGauge('omi_record_wal_handoff_pending_files', 'Exact count of reserved/unsettled WAL originals')
pending_bytes = _SampleGauge('omi_record_wal_handoff_pending_bytes', 'Reserved WAL bytes including crash orphans')
capacity_refusals = Counter(
    'omi_record_wal_handoff_capacity_refusals_total', 'WAL admission stopped by pending quota', ['scope']
)
settle_shadow = Counter(
    'omi_record_wal_settle_shadow_total',
    'Read-only settle-proof shadow on strict-path uploads: v1 (level) and v2 (level + shape) outcomes',
    ['v1', 'v2'],
)
settle_shadow_skipped = Counter(
    'omi_record_wal_settle_shadow_skipped_total', 'Settle-proof shadow skipped: another shadow was running'
)
settle_shadow_fetch_bytes = Counter(
    'omi_record_wal_settle_shadow_fetch_bytes_total', 'Record-unit bytes fetched by the settle-proof shadow'
)
settle_shadow_seconds = Counter(
    'omi_record_wal_settle_shadow_seconds_total', 'Wall seconds spent in the settle-proof shadow'
)
# Packet-hash diff verdicts (SCA-5807). Named under omi_record_wal_handoff_ so the
# restricted backend-sync scrape profile keeps them with the other handoff series.
packet_diff = Counter(
    'omi_record_wal_handoff_packet_diff_total',
    'Packet-hash diff verdicts on fresh strict-path coverage checks, by mode and closed state (or skipped_busy)',
    ['mode', 'state'],
)
packet_diff_audio_seconds = Counter(
    'omi_record_wal_handoff_packet_diff_audio_seconds_total',
    'Uploaded WAL audio seconds the packet-hash diff found matched or unmatched in live custody',
    ['mode', 'outcome'],
)
# Shadow evidence for removing the decoded-PCM check: what it answered beside each verdict.
packet_diff_pcm = Counter(
    'omi_record_wal_handoff_packet_diff_pcm_total',
    'Decoded-PCM coverage answer beside each packet-hash diff verdict',
    ['state', 'pcm'],
)
packet_diff_seconds = Counter(
    'omi_record_wal_handoff_packet_diff_seconds_total', 'Wall seconds spent in the packet-hash diff'
)
packet_diff_fetch_bytes = Counter(
    'omi_record_wal_handoff_packet_diff_fetch_bytes_total', 'Live manifest bytes fetched by the packet-hash diff'
)
packet_diff_duration_seconds = Histogram(
    'omi_record_wal_handoff_packet_diff_duration_seconds',
    'Wall seconds per packet-hash diff check',
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)
packet_diff_fetch_bytes_hist = Histogram(
    'omi_record_wal_handoff_packet_diff_manifest_bytes',
    'Manifest bytes fetched per packet-hash diff check',
    buckets=(65536, 262144, 1048576, 4194304, 16777216, 33554432, 50331648),
)
age = _SampleGauge('omi_record_wal_handoff_oldest_age_seconds', 'Age of oldest unsettled original')
sampled_at = Gauge('omi_record_wal_handoff_sampled_at_seconds', 'Last successful durable backlog sample')
sample_errors = Counter('omi_record_wal_handoff_sample_errors_total', 'Unavailable durable backlog samples')


def refresh(store, now, *, expires_at=None):
    global _fresh_until
    try:
        count, oldest = pending_sample(store.client, store.namespace)
        volume = capacity_sample(store.client)
        pending.set(count)
        pending_bytes.set(volume['bytes'])
        age.set(max(0, now - oldest) if oldest is not None else 0)
        sampled_at.set(now)
        _fresh_until = expires_at if expires_at is not None else time.monotonic() + 120
    except Exception:
        deactivate()
        pending.set(math.nan)
        pending_bytes.set(math.nan)
        age.set(math.nan)
        sample_errors.inc()
