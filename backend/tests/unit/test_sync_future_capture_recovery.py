"""Broken future clocks reuse receipt recovery without claiming wall-clock proof."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from tests.unit.test_sync_capture_time_skew import _default_skew  # noqa: F401
from tests.unit.test_sync_cross_job_assignment import chunk, conversations, intake
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline.contracts import WorkItem, Priority
from utils.sync import capture_clock, lanes
from utils.observability.reasons import SyncCaptureTimeReason

# Future-window cases move with the clock instead of expiring in 2038.
FUTURE = int(datetime.now(timezone.utc).timestamp()) + 12 * 365 * 86400
NAME = f'audio_omi_pcm16_16000_clkeone_{int(FUTURE)}.bin'


@pytest.mark.parametrize(
    'ahead,accepted', [(170, True), (600, True), (601, False), (3600, False), (86400, False), (86401, True)]
)
def test_future_recovery_only_beyond_day_and_retains_normal_skew_refusal(ahead, accepted):
    now = datetime(2026, 11, 15, tzinfo=timezone.utc)
    reason = capture_clock.capture_time_rejection(now + timedelta(seconds=ahead), now=now)
    assert reason is (None if accepted else SyncCaptureTimeReason.REJECTED_FUTURE)
    assert capture_clock.maximum_future_skew_seconds() == 600


@pytest.fixture(autouse=True)
def enable_future_recovery(_default_skew, monkeypatch):
    monkeypatch.setenv('SYNC_FUTURE_CAPTURE_CLAMP_ENABLED', 'true')


def test_future_recovery_is_untrusted_backfill_and_historical_siblings_keep_lookback():
    now = datetime.now(timezone.utc).timestamp()
    decision = lanes.classify_sync_lane([NAME], client_device_id='pendant', now=now, allow_legacy_fresh=True)
    assert decision.lane is lanes.SyncLane.BACKFILL
    assert decision.trust is lanes.CaptureTimeTrust.UNTRUSTED
    assert decision.reason == 'future_capture_clamped'
    assert decision.oldest_capture_at == decision.newest_capture_at == now
    assert decision.maximum_age_seconds is None and decision.automatic_recovery_allowed
    stale = f'audio_omi_pcm16_16000_{int(now - 31 * 86400)}.bin'
    mixed = lanes.classify_sync_lane([NAME, stale], client_device_id='pendant', now=now)
    assert not mixed.automatic_recovery_allowed and mixed.reason == 'lookback_exceeded'


@pytest.mark.parametrize('untrusted_first', [False, True])
def test_assignment_blocks_time_only_binding_in_both_directions_and_replays_identity(untrusted_first):
    store = StrictFirestore()
    trusted, untrusted = chunk('trusted', 1800000000), chunk('untrusted', 1800000000)
    untrusted['capture_time_trust'] = 'untrusted'
    first, second = (untrusted, trusted) if untrusted_first else (trusted, untrusted)
    intake(store, first)
    before = deepcopy(store.rows[('users', 'u', 'conversations', first['id'])])
    assigned, created, _ = intake(store, second, candidate_id=first['id'])
    assert created and assigned['id'] == second['id']
    assert store.rows[('users', 'u', 'conversations', first['id'])] == before
    assert len(conversations(store)) == 2
    replayed, created, _ = intake(store, untrusted)
    assert not created and replayed['id'] == untrusted['id']


def test_batch_job_freezes_untrusted_time_even_without_manifest_or_compute_admission():
    item = WorkItem(
        'segment', 'synthetic', 1800000000, 'gs://synthetic/audio', 2, Priority.DEEP, capture_time_trust='untrusted'
    )
    assert WorkItem(**item.to_dict()).capture_time_trust == 'untrusted'
    assert replace(item, capture_at=item.capture_at + 1).capture_time_trust == 'untrusted'
    assert not item.requires_compute_admission
    assert 'capture_time_trust' not in replace(item, capture_time_trust=None).to_dict()
    with pytest.raises(ValueError, match='capture_time_trust'):
        replace(item, capture_time_trust='device_bound')
