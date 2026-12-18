"""The post-window artifact window bounds a receipt by the policy Commit."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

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


def test_superseded_receipt_observes_immutable_birth_only_after_a_fenced_retirement(monkeypatch):
    client, reference, authority, observe = Mock(), Mock(), Mock(), Mock()
    event = SimpleNamespace(create_time=COMMIT, update_time=COMMIT + timedelta(days=1))
    latest = SimpleNamespace(exists=True, update_time=COMMIT + timedelta(days=2))
    reference.get.return_value = latest
    monkeypatch.setattr(late_sweeps.firestore, 'transactional', lambda operation: operation)
    monkeypatch.setattr(late_sweeps, '_account_is_erased', lambda *_: False)
    monkeypatch.setattr(late_sweeps, 'record_queue_rows', observe)
    args = client, reference, authority, event, 'owner', 'account_deleted', {}

    assert not late_sweeps._advance(*args, complete=True)
    observe.assert_not_called()
    latest.update_time = event.update_time
    assert late_sweeps._advance(*args, complete=True)
    client.transaction.return_value.delete.assert_called_once_with(reference)
    observe.assert_called_once_with('privacy_late_erasure', 'done', accepted_at=COMMIT, disposition='retired')
