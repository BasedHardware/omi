"""Budget contracts for the highest-cardinality Omi metric emitters.

Every series these emitters pre-create is re-created by each listen/pusher pod
and each Cloud Run instance replacement (121 listen pods and ~1,500 bridge
instances per 6h on 2026-10-21), so a label or bucket product is a standing
Prometheus-head and churn cost. These tests pin the products to what their
consumers read; extending a product here needs the consumer that reads it.
"""

import os
import subprocess
import sys

from utils.metrics import (
    CONVERSATION_DURATION_BUCKETS,
    JOURNEY_LATENCY_BUCKETS,
    OMI_APP_DELIVERY_ATTEMPTS_TOTAL,
    record_app_delivery_attempt,
)
from utils.observability import fallback
from utils.observability.sync_phases import CALLS, DURATION


def test_app_delivery_has_a_final_outcome_baseline_and_bounded_labels():
    record_app_delivery_attempt('developer-app', 'unknown-outcome')
    samples = [s for f in OMI_APP_DELIVERY_ATTEMPTS_TOTAL.collect() for s in f.samples if s.name.endswith('_total')]
    final = {'delivered', 'rejected_auth', 'rejected_other', 'dropped'}
    apps = {'google_drive', 'other'}
    labels = {(s.labels['app'], s.labels['outcome']) for s in samples}
    assert all(set(s.labels) == {'app', 'outcome'} for s in samples)
    assert {(app, outcome) for app in apps for outcome in final} <= labels
    assert labels <= {(app, outcome) for app in apps for outcome in final | {'retry', 'refused', 'unsettled'}}


def test_journey_latency_bucket_budget():
    # 3 journeys x 4 outcomes are pre-created per emitter; 10 finite buckets
    # keep that at 12 x 11 = 132 series instead of the 15-bucket 192.
    assert JOURNEY_LATENCY_BUCKETS == (0.5, 1, 2.5, 5, 10, 30, 60, 300, 3600, 21600)


def test_conversation_duration_bucket_budget():
    # 6 sources are pre-created per emitter for duration and speech seconds
    # each: 11 finite buckets keep that at 6 x 12 = 72 series per histogram.
    # 10 and 15 back the omi_conversation_shape contract log; 120 backs the
    # Core Features long-conversation-share panel (le="120.0").
    assert CONVERSATION_DURATION_BUCKETS == (5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600, 14400)


def _finite_buckets(histogram):
    # A labelled histogram exposes no bucket samples until a child exists.
    histogram.labels('unknown', 'gcs')
    metric = next(iter(histogram.collect()))
    les = {float(s.labels['le']) for s in metric.samples if s.name.endswith('_bucket')}
    return tuple(sorted(les - {float('inf')}))


def test_sync_phase_bucket_budget():
    assert _finite_buckets(DURATION) == (0.05, 0.5, 1, 5, 15, 60, 600)
    # le=0 isolates zero-call attempts (empty-result retries) from le=1.
    assert _finite_buckets(CALLS) == (0, 1, 4, 16, 64, 512)


def _fallback_samples():
    # The counter family collects as omi_fallback; the counter samples keep _total.
    metric = next(iter(fallback.OMI_FALLBACK_TOTAL.collect()))
    return [s for s in metric.samples if s.name == 'omi_fallback_total']


def test_fallback_zero_baseline_covers_the_alert_matrix_but_not_transcript_tokens():
    """The retired-provider alert reads the full from x to x reason product, so
    the zero baseline backend-listen builds (OMI_FALLBACK_STT_ZERO_BASELINE=1)
    must cover it; transcript-outcome tokens must stay out (they were 48 dead
    series per emitter)."""
    fallback.initialize_live_stt_exhausted_children()
    samples = _fallback_samples()
    assert samples, 'zero baseline missing'
    reasons = {s.labels['reason'] for s in samples}
    assert 'text' not in reasons and 'no_text' not in reasons
    # One probe per structural leg of the alert matrix.
    labels = {tuple(sorted(s.labels.items())) for s in samples}
    for probe in (
        {
            'component': 'stt_live_session',
            'from_mode': 'soniox',
            'to_mode': 'deepgram',
            'reason': 'capacity_full',
            'outcome': 'exhausted',
        },
        {
            'component': 'stt_live_session',
            'from_mode': 'parakeet',
            'to_mode': 'unavailable',
            'reason': 'connection_lost',
            'outcome': 'exhausted',
        },
        {
            'component': 'stt_selection',
            'from_mode': 'modulate',
            'to_mode': 'unavailable',
            'reason': 'circuit_open',
            'outcome': 'exhausted',
        },
    ):
        assert tuple(sorted(probe.items())) in labels, probe


def test_capture_transport_admission_series_budget():
    from utils.sync import capture_end
    from utils.sync.capture_end import ADMISSION_LATENCY_BUCKETS

    _UPLOAD_PROVENANCE = getattr(capture_end, '_UPLOAD_PROVENANCE')

    assert set(_UPLOAD_PROVENANCE.values()) == {
        ('batch_journal', 'fresh'),
        ('batch_journal', 'recovery'),
        ('batch_journal', 'mixed'),
        ('safety_wal', 'fresh'),
        ('safety_wal', 'recovery'),
        ('safety_wal', 'mixed'),
        ('device_storage', 'recovery'),
    }
    # Per pair: nine finite buckets, +Inf, sum and count.
    assert len(_UPLOAD_PROVENANCE) * (len(ADMISSION_LATENCY_BUCKETS) + 3) == 84


def test_only_alert_emitters_seed_stt_and_vertex_children():
    # Import-time registration needs fresh registries for each service.
    probe = """
import os
from types import SimpleNamespace
from config.live_stt_registry import DEFAULT_TARGETS
from config.vertex_reservations import INACTIVE_DESTINATIONS
from utils.llm.vertex_policy_metrics import NON_DREAM_FLASH_AFTER_CUTOVER
from utils.observability.demand_cohort import FAILURE_DETAIL
from utils.stt.live_cost_health import CostHealthMixin, COST_SETTLEMENTS, LIVE_STT_REASONS

listen = os.environ['OMI_FALLBACK_STT_ZERO_BASELINE'] == '1'
CostHealthMixin._init_cost_metrics(SimpleNamespace(_cost_metrics_targets=set()), DEFAULT_TARGETS)
assert len(COST_SETTLEMENTS._metrics) == (len(DEFAULT_TARGETS) * len(LIVE_STT_REASONS) * 3 if listen else 0)
detail = [s.labels for f in FAILURE_DETAIL.collect() for s in f.samples if s.name.endswith('_total')]
assert detail == ([dict(demand_cohort='admitted', reason='gate_unavailable', capacity_subtype='none',
                        outcome='degraded')] if listen else [])
from llm_gateway.gateway.providers import VertexAccessTokenSupplier
assert not NON_DREAM_FLASH_AFTER_CUTOVER._metrics
from llm_gateway import main
assert len(NON_DREAM_FLASH_AFTER_CUTOVER._metrics) == len(INACTIVE_DESTINATIONS) * 6
"""
    for enabled in ('0', '1'):
        subprocess.run(
            [sys.executable, '-c', probe], env={**os.environ, fallback.STT_ZERO_BASELINE_ENV: enabled}, check=True
        )
