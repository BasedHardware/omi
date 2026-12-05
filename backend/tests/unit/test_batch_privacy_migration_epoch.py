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


def _scope_history(monkeypatch, version):
    reads = []

    def historical(client, reference, fields, read_time):
        reads.append(read_time)
        return version

    monkeypatch.setattr(late_sweeps, '_historical_scope', historical)
    client = MagicMock()
    # The current scope changed after the Commit, so only history can decide.
    client.collection.return_value.document.return_value.get.return_value = SimpleNamespace(
        exists=True, update_time=datetime.now(timezone.utc)
    )
    return client, reads


def _version(update_time, level='protected', exists=True):
    return SimpleNamespace(exists=exists, update_time=update_time, to_dict=lambda: {'data_protection_level': level})


def test_recent_commit_reads_its_exact_history(monkeypatch):
    commit = datetime.now(timezone.utc) - timedelta(minutes=10)
    client, reads = _scope_history(monkeypatch, _version(commit - timedelta(seconds=1)))
    assert late_sweeps.scope_denies(client, 'owner', 'data_protection', '', commit) is True
    assert reads == [commit]


def test_old_commit_is_proved_at_the_next_whole_minute(monkeypatch):
    # Beyond an hour Firestore serves only whole-minute reads (lead2, SCA-6184).
    commit = datetime(2026, 12, 3, 8, 20, 17, 123456, tzinfo=timezone.utc)
    client, reads = _scope_history(monkeypatch, _version(commit - timedelta(hours=2)))
    assert late_sweeps.scope_denies(client, 'owner', 'data_protection', '', commit) is True
    assert reads == [datetime(2026, 12, 3, 8, 21, tzinfo=timezone.utc)]


def test_whole_minute_commit_is_read_exactly(monkeypatch):
    commit = datetime(2026, 12, 3, 8, 20, tzinfo=timezone.utc)
    client, reads = _scope_history(monkeypatch, _version(commit))
    assert late_sweeps.scope_denies(client, 'owner', 'data_protection', '', commit) is True
    assert reads == [commit]


@pytest.mark.parametrize(
    'version',
    [
        _version(datetime(2026, 12, 3, 8, 20, 40, tzinfo=timezone.utc), level='standard'),
        _version(None, exists=False),
    ],
    ids=['write-inside-the-minute', 'missing-at-the-minute'],
)
def test_old_commit_without_proof_stays_unresolved(monkeypatch, version):
    # A re-enable inside the minute would otherwise read as "never owed" and supersede.
    commit = datetime(2026, 12, 3, 8, 20, 17, tzinfo=timezone.utc)
    client, _ = _scope_history(monkeypatch, version)
    with pytest.raises(late_sweeps.PermanentSweepError, match='scope_history_ambiguous'):
        late_sweeps.scope_denies(client, 'owner', 'data_protection', '', commit)


def _redrive(monkeypatch, store, driven):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    monkeypatch.setattr(redrive.firestore, 'Client', MagicMock())
    monkeypatch.setattr(redrive.rpc_deadline, 'bind_firestore_client', lambda client: client)

    def rows():
        return [
            SimpleNamespace(id=name, to_dict=lambda data=data: dict(data), reference=name, update_time=COPIED)
            for name, data in store.items()
        ]

    def drive(target, source, reference, epoch, report, max_steps):
        outcome = driven[reference]
        if outcome.startswith('dead_lettered:'):
            store[reference]['dead_letter_error'] = outcome.split(':', 1)[1]
        else:
            store.pop(reference)
        return outcome

    monkeypatch.setattr(redrive, 'pre_epoch_intents', lambda client, epoch, report: rows())
    monkeypatch.setattr(redrive, 'drive', drive)
    args = ['--project', 'p', '--target-database', 'omi-uc1', '--epoch', EPOCH.isoformat(), '--apply']
    return lambda: redrive.main(args)


def _report(capsys):
    import json

    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_relabelled_intent_still_blocks_custody_on_rerun(monkeypatch, capsys):
    """lead2's BLOCK at fe80ce92: a relabel must not let a rerun exit 0 with remaining_eligible 0."""
    parked = {'uid': 'owner', 'reason': 'recording_policy', 'dead_letter_error': 'migration_epoch'}
    store = {
        'intent': dict(parked, changed_at=EPOCH - timedelta(days=2)),
        'done': dict(parked, changed_at=EPOCH - timedelta(days=1)),
        'retry': dict(parked, artifact_id='receipt', changed_at=EPOCH - timedelta(days=1)),
        'wipe': {'uid': 'owner', 'reason': 'account_deleted', 'due_at': COPIED},
    }
    run = _redrive(
        monkeypatch,
        store,
        {
            'intent': 'dead_lettered:scope_history_ambiguous',
            'done': 'completed',
            'retry': 'dead_lettered:recording_lane_unproven',
        },
    )
    assert run() == 2
    first = _report(capsys)
    assert first['remaining_eligible'] == 0
    assert first['unresolved_by_cause'] == {'scope_history_ambiguous': 1, 'recording_lane_unproven': 1}
    assert first['unresolved_receipt_retries_by_cause'] == {'recording_lane_unproven': 1}

    # The rerun skips the relabelled rows, yet custody is still not complete.
    assert run() == 3
    rerun = _report(capsys)
    assert rerun['outcomes'] == {} and rerun['remaining_eligible'] == 0
    assert rerun['unresolved'] == 2

    # Reconciliation resolves them (SCA-6348 erasure without proof deletes the rows).
    store.pop('intent'), store.pop('retry')
    assert run() == 0
    assert _report(capsys)['unresolved'] == 0


def test_reverse_synced_source_receipt_is_read_at_the_epoch(monkeypatch):
    """A receipt that source TTL removed, then reverse sync re-created after the flip, has no genuine source time."""
    original = EPOCH - timedelta(days=2)
    path = 'batch_pipeline_prod_artifacts/owed'
    reference = SimpleNamespace(path=path)
    source = MagicMock()
    source.document.return_value = reference
    source.get_all.return_value = [SimpleNamespace(exists=True, reference=reference, create_time=COPIED)]
    at_epoch = []

    def historical(client, references, fields, read_time):
        at_epoch.append(read_time)
        return [SimpleNamespace(exists=True, reference=reference, create_time=original)]

    monkeypatch.setattr(late_sweeps, '_historical_get_all', historical)
    origin = late_sweeps.MigrationOrigin(source, EPOCH - timedelta(days=3), EPOCH)
    assert origin.receipt_create_times([SimpleNamespace(reference=reference)]) == {path: original}
    assert at_epoch == [EPOCH]
