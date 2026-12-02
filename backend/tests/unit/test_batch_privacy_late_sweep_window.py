"""The post-window artifact window bounds a receipt by the policy Commit."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from database import batch_privacy_late_sweeps as late_sweeps

COMMIT = datetime(2026, 12, 2, 6, 46, 52, 227070, tzinfo=timezone.utc)


def _receipt(**overrides):
    return {
        'owner_id': 'owner',
        'write_pending_until': COMMIT + timedelta(minutes=30),
        'record_origin': True,
        'record_lane_owner': 'batch_live_v1',
        **overrides,
    }


def test_window_keeps_an_artifact_registered_before_the_policy_commit():
    artifact = SimpleNamespace(create_time=COMMIT - timedelta(microseconds=1))
    assert late_sweeps._matches(artifact, _receipt(), 'owner', 'recording_policy', '', COMMIT)


def test_window_skips_an_artifact_registered_after_the_policy_commit():
    # No sub-millisecond slack: a later registration is the intake's to own.
    artifact = SimpleNamespace(create_time=COMMIT + timedelta(microseconds=1))
    assert not late_sweeps._matches(artifact, _receipt(), 'owner', 'recording_policy', '', COMMIT)


def test_window_skips_an_artifact_registered_after_the_upload_reservation():
    # Before the change, so only the reservation cap can reject it.
    artifact = SimpleNamespace(create_time=COMMIT + timedelta(minutes=30, microseconds=500))
    changed_at = COMMIT + timedelta(minutes=31)
    assert artifact.create_time <= changed_at
    assert not late_sweeps._matches(artifact, _receipt(), 'owner', 'recording_policy', '', changed_at)
