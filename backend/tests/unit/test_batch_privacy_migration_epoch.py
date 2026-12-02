"""FIRESTORE_MIGRATION_EPOCH: pre-copy late-sweep intents dead-letter visibly instead of completing."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import batch_privacy_late_sweeps as late_sweeps

EPOCH = datetime(2026, 12, 5, 8, 20, tzinfo=timezone.utc)
COPIED = EPOCH + timedelta(minutes=40)


def _event(reason='recording_policy', changed_at=EPOCH - timedelta(days=3), **extra):
    data = {'uid': 'owner', 'reason': reason, 'conversation_id': 'conversation', 'changed_at': changed_at, **extra}
    if reason != 'recording_policy':
        data['conversation_id'] = ''
    reference = MagicMock()
    return SimpleNamespace(
        id='intent', to_dict=lambda: dict(data), create_time=COPIED, update_time=COPIED, reference=reference
    )


@pytest.fixture
def no_metadata(monkeypatch):
    """Any metadata-dependent step would be a silent skip after a copy."""
    monkeypatch.setattr(late_sweeps, '_certify_scope', MagicMock(side_effect=AssertionError('scope from copy')))
    monkeypatch.setattr(late_sweeps, 'owner_documents', MagicMock(side_effect=AssertionError('receipts from copy')))


@pytest.mark.parametrize('value', ['', '   '])
def test_unset_epoch_is_off(monkeypatch, value):
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, value)
    assert late_sweeps.migration_epoch() is None


def test_unset_epoch_keeps_the_existing_path(monkeypatch):
    monkeypatch.delenv(late_sweeps.MIGRATION_EPOCH_ENV, raising=False)
    certify = MagicMock(return_value='scope_verified')
    monkeypatch.setattr(late_sweeps, '_certify_scope', certify)
    event = _event()
    assert late_sweeps._run(MagicMock(), event, COPIED) == 'scope_verified'
    # Unchanged: the intent's own create time stands in for the policy Commit.
    assert certify.call_args.args[5] == COPIED
    assert certify.call_args.args[7] is None


def test_epoch_parses_rfc3339(monkeypatch):
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, '2026-12-05T08:20:00Z')
    assert late_sweeps.migration_epoch() == EPOCH


@pytest.mark.parametrize('value', ['yesterday', '2026-12-05T08:20:00'])
def test_unreadable_epoch_fails_closed(monkeypatch, no_metadata, value):
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, value)
    # A RuntimeError is a transient retry in the reconciler: nothing completes.
    with pytest.raises(RuntimeError, match=late_sweeps.MIGRATION_EPOCH_ENV):
        late_sweeps._run(MagicMock(), _event(), COPIED)


@pytest.mark.parametrize('reason', ['recording_policy', 'data_protection'])
@pytest.mark.parametrize('verified', [False, True], ids=['unverified', 'scope-verified'])
def test_pre_epoch_intent_refuses_before_reading_metadata(monkeypatch, no_metadata, reason, verified):
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, EPOCH.isoformat())
    event = _event(reason, scope_verified=verified, execute_at=COPIED)
    with pytest.raises(late_sweeps.MigrationEpochError) as raised:
        late_sweeps._run(MagicMock(), event, COPIED)
    assert str(raised.value) == 'migration_epoch'
    assert isinstance(raised.value, late_sweeps.PermanentSweepError)


def test_pre_epoch_receipt_retry_refuses(monkeypatch, no_metadata):
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, EPOCH.isoformat())
    event = _event(artifact_id='receipt', scope_verified=True, execute_at=COPIED)
    with pytest.raises(late_sweeps.MigrationEpochError):
        late_sweeps._run(MagicMock(), event, COPIED)


def test_post_epoch_intent_is_unaffected(monkeypatch):
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, EPOCH.isoformat())
    monkeypatch.setattr(late_sweeps, '_certify_scope', MagicMock(return_value='scope_verified'))
    assert late_sweeps._run(MagicMock(), _event(changed_at=COPIED), COPIED) == 'scope_verified'


def test_epoch_not_yet_reached_is_inert(monkeypatch):
    # An epoch deployed ahead of the copy cannot dead-letter work the source can still finish.
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, EPOCH.isoformat())
    monkeypatch.setattr(late_sweeps, '_certify_scope', MagicMock(return_value='scope_verified'))
    early = _event(changed_at=EPOCH - timedelta(hours=1))
    assert late_sweeps._run(MagicMock(), early, EPOCH - timedelta(minutes=1)) == 'scope_verified'


def test_account_wipe_runs_without_metadata(monkeypatch):
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, EPOCH.isoformat())
    monkeypatch.setattr(late_sweeps, 'lever_enabled', lambda name: False)
    event = _event('account_deleted', execute_at=COPIED)
    assert late_sweeps._run(MagicMock(), event, COPIED) == 'paused'


def test_migration_epoch_dead_letters_on_the_first_attempt(monkeypatch):
    metric = late_sweeps.POST_WINDOW_DEAD_LETTERS.labels('migration_epoch')
    before = metric._value.get()
    event = _event()
    assert late_sweeps._intent_failure(event, COPIED, late_sweeps.MigrationEpochError(), 'due_at') == 'dead_lettered'
    changes = event.reference.update.call_args.args[0]
    assert changes['dead_letter_error'] == 'migration_epoch'
    assert changes['permanent_attempts'] == 1
    assert {'due_at', 'execute_at'} <= changes.keys()
    assert metric._value.get() == before + 1


def test_other_permanent_errors_still_retry_first(monkeypatch):
    event = _event()
    assert late_sweeps._intent_failure(event, COPIED, late_sweeps.PermanentSweepError('x'), 'due_at') == 'retry'


def test_reconcile_dead_letters_a_copied_intent(monkeypatch):
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, EPOCH.isoformat())
    monkeypatch.setattr(late_sweeps, '_now', lambda: COPIED)
    monkeypatch.setattr(late_sweeps, 'observe_post_window_pending', lambda *args: None)
    monkeypatch.setattr(late_sweeps, 'lever_enabled', lambda name: True)
    copied = _event(due_at=COPIED)
    monkeypatch.setattr(
        late_sweeps,
        'due_jobs',
        lambda now, limit, execution=False, firestore_client=None: [] if execution else [copied],
    )
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=MagicMock()) == {'dead_lettered': 1}
    assert copied.reference.update.call_args.args[0]['dead_letter_error'] == 'migration_epoch'


def test_window_uses_the_source_create_time():
    pending = EPOCH - timedelta(days=3)
    changed_at = pending - timedelta(minutes=5)
    receipt = {'owner_id': 'owner', 'write_pending_until': pending, 'record_origin': True}
    copied = SimpleNamespace(create_time=COPIED)
    assert not late_sweeps._matches(copied, receipt, 'owner', 'data_protection', '', changed_at)
    original = changed_at - timedelta(seconds=1)
    assert late_sweeps._matches(copied, receipt, 'owner', 'data_protection', '', changed_at, original)


def test_origin_parks_writes_off_the_live_queues():
    parked = late_sweeps.MigrationOrigin.park({'after': 'x', 'execute_at': COPIED})
    assert parked['after'] == 'x'
    assert parked['execute_at'] is late_sweeps.firestore.DELETE_FIELD
    assert parked['due_at'] is late_sweeps.firestore.DELETE_FIELD
    row = late_sweeps.MigrationOrigin.park_new({'artifact_id': 'a', 'execute_at': COPIED}, COPIED)
    assert row == {'artifact_id': 'a', 'dead_letter_error': 'migration_epoch', 'dead_lettered_at': COPIED}
    dead = late_sweeps.MigrationOrigin.park_new({'dead_letter_error': 'artifact_identity'}, COPIED)
    assert dead == {'dead_letter_error': 'artifact_identity'}
