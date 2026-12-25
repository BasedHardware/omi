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
    copied = _event(due_at=COPIED)
    monkeypatch.setattr(
        late_sweeps,
        'due_jobs',
        lambda now, limit, execution=False, firestore_client=None, after=None: [] if execution else [copied],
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
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, EPOCH.isoformat())
    args = ['--project', 'p', '--target-database', 'omi-uc1', '--epoch', EPOCH.isoformat(), '--apply']
    return lambda: redrive.main(args)


@pytest.mark.parametrize('tier,epoch', [('ro-prod', EPOCH.isoformat()), ('prod-operator', '')])
def test_apply_refuses_without_the_operator_tier_and_runtime_epoch(monkeypatch, tier, epoch):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    client = MagicMock(side_effect=AssertionError('no client before the preflight'))
    monkeypatch.setattr(redrive.firestore, 'Client', client)
    monkeypatch.setenv('GCP_AGENT_TIER', tier)
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, epoch)
    args = ['--project', 'p', '--target-database', 'omi-uc1', '--epoch', EPOCH.isoformat(), '--apply']
    with pytest.raises(SystemExit) as refused:
        redrive.main(args)
    assert refused.value.code == 2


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


def _custody_ledger_client(ledger_store):
    class _LedgerQuery:
        def __init__(self, flt):
            self.flt = flt

        def start_after(self, _):
            return self

        def limit(self, _):
            return self

        def stream(self):
            matched = []
            for doc_id, data in sorted(ledger_store.items()):
                if self.flt.op_string == '==' and data.get(self.flt.field_path) == self.flt.value:
                    matched.append(SimpleNamespace(id=doc_id, exists=True, to_dict=lambda d=data: dict(d)))
            return iter(matched)

    class _LedgerCollection:
        def where(self, *, filter):
            return _LedgerQuery(filter)

        def document(self, doc_id):
            def _get():
                if doc_id not in ledger_store:
                    return SimpleNamespace(id=doc_id, exists=False, to_dict=lambda: None)
                data = ledger_store[doc_id]
                return SimpleNamespace(id=doc_id, exists=True, to_dict=lambda d=data: dict(d))

            return SimpleNamespace(get=_get)

    class _Client:
        def collection(self, name):
            return _LedgerCollection()

    return _Client()


def _valid_ledger(redrive, intent_id, action, *, approval_digest='a' * 64, manifest_sha='b' * 64, epoch=EPOCH):
    disp_id = redrive.custody_disposition_id(epoch, intent_id)
    error = redrive.DISPOSITION_ERRORS[action]
    return disp_id, {
        'schema_version': redrive.CUSTODY_LEDGER_SCHEMA,
        'disposition_id': disp_id,
        'epoch': redrive.canonical_epoch_str(epoch),
        'intent_id': intent_id,
        'row_version': COPIED.isoformat(),
        'action': action,
        'dead_letter_error': error,
        'approval_digest': approval_digest,
        'approval_comment_id': '01a24d03-b54d-7638-a275-2035fd17e85d',
        'approval_revision': 1,
        'operator': {'user_id': 'operator-id', 'email': 'operator@example.com'},
        'reviewed_revision': 'a' * 40,
        'proof_action': 'terminal_review' if action == 'terminal_close' else 'retained',
        'proof_basis': 'test_basis',
        'manifest_sha256': manifest_sha,
        'evidence_digest': 'c' * 64,
        'custodian': 'omi-privacy-custody',
        'retention_policy': {'policy': 'retain_7y'},
        'obligations': ['retain_audit_record'],
        'source_proof_refs': {'proof_basis': 'receipt_lane_unknown'},
    }


def _redrive_with_ledger(monkeypatch, store, ledger_store, extra_args=()):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    client = _custody_ledger_client(ledger_store)
    monkeypatch.setattr(redrive.firestore, 'Client', lambda **kwargs: client)
    monkeypatch.setattr(redrive.rpc_deadline, 'bind_firestore_client', lambda c: c)

    def rows():
        return [
            SimpleNamespace(id=name, to_dict=lambda data=data: dict(data), reference=name, update_time=COPIED)
            for name, data in store.items()
        ]

    monkeypatch.setattr(redrive, 'pre_epoch_intents', lambda c, epoch, report: rows())
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, EPOCH.isoformat())
    args = ['--project', 'p', '--target-database', 'omi-uc1', '--epoch', EPOCH.isoformat(), '--apply', *extra_args]
    return redrive, lambda: redrive.main(args)


def test_a4_verifies_custody_dispositions_and_reconciles_manifest(monkeypatch, capsys, tmp_path):
    import json
    from scripts import batch_privacy_custody_manifest as custody
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    source_binding = {'proof_basis': 'test_basis'}
    rows = [
        {
            'intent_id': 'row-c',
            'expected_state': 'dead_lettered',
            'expected_cause': 'recording_lane_unproven',
            'expected_update_time': COPIED.isoformat(),
            'cohort': 'recording_lane_unproven',
            'action': 'transfer_custody',
            'reason': 'retained under custody policy',
            'explicit_history_required': False,
            'proof_action': 'retained',
            'proof_basis': 'test_basis',
            'source_binding': source_binding,
            'obligations': ['retain_audit_record'],
            'custodian': 'omi-privacy-custody',
            'retention_policy': {'policy': 'retain_7y'},
        },
        {
            'intent_id': 'row-a',
            'expected_state': 'dead_lettered',
            'expected_cause': 'scope_history_ambiguous',
            'expected_update_time': COPIED.isoformat(),
            'cohort': 'within_7d',
            'action': 'terminal_close',
            'reason': 'source scope proves no retained artifact',
            'explicit_history_required': False,
            'proof_action': 'terminal_review',
            'proof_basis': 'test_basis',
            'source_binding': source_binding,
            'obligations': ['archive_decision'],
            'custodian': 'omi-privacy-custody',
            'retention_policy': {'policy': 'closed_permanent'},
        },
    ]
    manifest = {
        **custody.CUSTODY_HEADER,
        'rows': rows,
        'inventory_digest': custody.compute_inventory_digest(rows),
        'inventory_counts': custody.compute_inventory_counts(rows),
    }
    manifest_sha = redrive.canonical_json_sha256(manifest)
    manifest_path = tmp_path / 'm.json'
    manifest_path.write_text(json.dumps(manifest))
    approval_sha = 'a' * 64

    disp_c, ledger_c = _valid_ledger(
        redrive,
        'row-c',
        'transfer_custody',
        approval_digest=approval_sha,
        manifest_sha=manifest_sha,
        epoch=custody.EPOCH,
    )
    disp_a, ledger_a = _valid_ledger(
        redrive,
        'row-a',
        'terminal_close',
        approval_digest=approval_sha,
        manifest_sha=manifest_sha,
        epoch=custody.EPOCH,
    )
    for ledger, row in ((ledger_c, rows[0]), (ledger_a, rows[1])):
        ledger.update(
            {
                'row_version': row['expected_update_time'],
                'expected_cause': row['expected_cause'],
                'cohort': row['cohort'],
                'explicit_history_required': row['explicit_history_required'],
                'proof_action': row['proof_action'],
                'proof_basis': row['proof_basis'],
                'manifest_sha256': manifest_sha,
                'inventory_digest': manifest['inventory_digest'],
                'custodian': row['custodian'],
                'retention_policy': row['retention_policy'],
                'obligations': row['obligations'],
                'reason': row['reason'],
                'source_proof_refs': row['source_binding'],
                'evidence_digest': custody.compute_evidence_digest(row, row['source_binding']),
            }
        )
    store = {
        'row-c': {
            'uid': 'owner',
            'reason': 'recording_policy',
            'changed_at': EPOCH - timedelta(days=2),
            'dead_letter_error': 'custody_transferred',
            'custody_disposition_id': disp_c,
            'custody_approval_digest': approval_sha,
            'custody_disposition_at': COPIED,
        },
        'row-a': {
            'uid': 'owner',
            'reason': 'recording_policy',
            'changed_at': EPOCH - timedelta(days=2),
            'dead_letter_error': 'terminal_closed',
            'custody_disposition_id': disp_a,
            'custody_approval_digest': approval_sha,
            'custody_disposition_at': COPIED,
        },
    }
    ledger_store = {disp_c: ledger_c, disp_a: ledger_a}

    # Without ledger verification, classify() and unresolved() fail closed.
    raw_rows = [SimpleNamespace(id=k, to_dict=lambda d=v: dict(d)) for k, v in store.items()]
    assert redrive.classify(raw_rows[0]) == 'skip_dead_letter:custody_transferred:unverified'
    unverified_causes, _ = redrive.unresolved(raw_rows)
    assert sum(unverified_causes.values()) == 2

    _, run = _redrive_with_ledger(
        monkeypatch,
        store,
        ledger_store,
        extra_args=['--custody-manifest', str(manifest_path), '--epoch', custody.EPOCH.isoformat()],
    )
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, custody.EPOCH.isoformat())
    assert run() == 0
    out = _report(capsys)
    assert out['unresolved'] == 0
    assert out['verified_dispositions'] == {'custody_transferred': 1, 'terminal_closed': 1}
    assert out['verified_dispositions_total'] == 2
    assert out['orphan_ledger_entries'] == 0
    assert out['conflicting_ledger_entries'] == 0
    assert out['custody_reconciliation']['matched'] is True
    assert out['rows_scanned_by_kind']['custody_ledger'] >= 2
    assert out['rows_scanned_by_kind']['custody_ledger_scan'] >= 1

    # Manifest expecting an additional disposition fails reconciliation with exit 3.
    manifest['rows'].append(
        {
            **rows[1],
            'intent_id': 'row-missing',
            'expected_state': 'dead_lettered',
        }
    )
    manifest['inventory_digest'] = custody.compute_inventory_digest(manifest['rows'])
    manifest['inventory_counts'] = custody.compute_inventory_counts(manifest['rows'])
    manifest_path.write_text(json.dumps(manifest))
    assert run() == 3
    out2 = _report(capsys)
    assert out2['custody_reconciliation']['matched'] is False
    assert out2['custody_reconciliation']['missing_dispositions'] == 1


@pytest.mark.parametrize(
    'defect',
    [
        'missing_ledger',
        'wrong_epoch',
        'wrong_action',
        'wrong_approval_digest',
        'invalid_evidence_digest',
        'invalid_manifest_sha256',
        'queue_fence_violated',
    ],
)
def test_a4_invalid_missing_or_mismatched_ledger_keeps_unresolved_and_exits_3(monkeypatch, capsys, defect):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    disp_id, ledger = _valid_ledger(redrive, 'row-bad', 'transfer_custody')
    intent = {
        'uid': 'owner',
        'reason': 'recording_policy',
        'changed_at': EPOCH - timedelta(days=2),
        'dead_letter_error': 'custody_transferred',
        'custody_disposition_id': disp_id,
        'custody_approval_digest': 'a' * 64,
        'custody_disposition_at': COPIED,
    }
    ledger_store = {}
    if defect == 'missing_ledger':
        pass
    elif defect == 'wrong_epoch':
        ledger['epoch'] = (EPOCH + timedelta(minutes=1)).isoformat()
        ledger_store[disp_id] = ledger
    elif defect == 'wrong_action':
        ledger['action'] = 'terminal_close'
        ledger_store[disp_id] = ledger
    elif defect == 'wrong_approval_digest':
        ledger['approval_digest'] = '9' * 64
        ledger_store[disp_id] = ledger
    elif defect == 'invalid_evidence_digest':
        ledger['evidence_digest'] = 'not-a-sha256'
        ledger_store[disp_id] = ledger
    elif defect == 'invalid_manifest_sha256':
        ledger['manifest_sha256'] = ''
        ledger_store[disp_id] = ledger
    elif defect == 'queue_fence_violated':
        intent['due_at'] = COPIED
        ledger_store[disp_id] = ledger

    _, run = _redrive_with_ledger(monkeypatch, {'row-bad': intent}, ledger_store)
    assert run() == 3
    out = _report(capsys)
    assert out['unresolved'] == 1
    assert out['unresolved_by_cause'] == {'custody_transferred:unverified': 1}
    assert out['verified_dispositions_total'] == 0
    assert out['conflicting_ledger_entries'] >= 1


def test_a4_orphan_ledger_entries_surfaced_separately_without_resolving_intent(monkeypatch, capsys):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    disp_live, ledger_live = _valid_ledger(redrive, 'row-still-unproven', 'transfer_custody')
    disp_gone, ledger_gone = _valid_ledger(redrive, 'row-nonexistent', 'terminal_close')
    store = {
        'row-still-unproven': {
            'uid': 'owner',
            'reason': 'recording_policy',
            'changed_at': EPOCH - timedelta(days=2),
            'dead_letter_error': 'recording_lane_unproven',
            'artifact_id': 'art-1',
        }
    }
    ledger_store = {disp_live: ledger_live, disp_gone: ledger_gone}
    _, run = _redrive_with_ledger(monkeypatch, store, ledger_store)
    assert run() == 3
    out = _report(capsys)
    assert out['unresolved'] == 1
    assert out['unresolved_by_cause'] == {'recording_lane_unproven': 1}
    assert out['verified_dispositions_total'] == 0
    assert out['orphan_ledger_entries'] == 2
    reasons = {entry['reason'] for entry in out['orphan_ledger_details']}
    assert reasons == {'orphan_live_intent_not_disposed', 'orphan_live_intent_missing'}


def test_a4_verified_authorized_reenter_ledger_counted_not_orphan(monkeypatch, capsys):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    disp_id = redrive.custody_disposition_id(EPOCH, 'row-opt-b')
    ledger_store = {
        disp_id: {
            'schema_version': redrive.CUSTODY_LEDGER_SCHEMA,
            'disposition_id': disp_id,
            'epoch': redrive.canonical_epoch_str(EPOCH),
            'intent_id': 'row-opt-b',
            'row_version': COPIED.isoformat(),
            'action': 'authorized_reenter',
            'status': 'completed',
            'preserve_original_provenance': True,
            'policy_override': {
                'reason': 'approved',
                'override_type': 'recording_lane_unproven',
                'authorized_by': 'David Zhang',
            },
            'approved_generations': [{'uri_sha256': 'd' * 64, 'generation': 42}],
            'executed_obligations': ['delete_storage_object', 'delete_receipt'],
            'approval_digest': 'a' * 64,
            'approval_comment_id': '01a24d03-b54d-7638-a275-2035fd17e85d',
            'approval_revision': 1,
            'operator': {'user_id': 'operator-id', 'email': 'operator@example.com'},
            'reviewed_revision': 'a' * 40,
            'manifest_sha256': 'b' * 64,
            'evidence_digest': 'c' * 64,
            'proof_action': 'retained',
            'proof_basis': 'test_basis',
            'source_proof_refs': {'proof_basis': 'receipt_lane_unknown'},
        }
    }
    # When live intent has been resolved (deleted), A4 counts verified_authorized_reenters and exits 0.
    _, run = _redrive_with_ledger(monkeypatch, {}, ledger_store)
    assert run() == 0
    out = _report(capsys)
    assert out['unresolved'] == 0
    assert out['verified_authorized_reenters'] == 1
    assert out['orphan_ledger_entries'] == 0

    # If live intent still exists, it stays unresolved and the ledger is surfaced as orphan (exit 3).
    store = {
        'row-opt-b': {
            'uid': 'owner',
            'reason': 'recording_policy',
            'changed_at': EPOCH - timedelta(days=2),
            'dead_letter_error': 'recording_lane_unproven',
            'artifact_id': 'art-b',
        }
    }
    _, run2 = _redrive_with_ledger(monkeypatch, store, ledger_store)
    assert run2() == 3
    out2 = _report(capsys)
    assert out2['unresolved'] == 1
    assert out2['orphan_ledger_entries'] == 1


def _approved_id(monkeypatch, redrive, intent_id='approved'):
    import hashlib

    monkeypatch.setattr(redrive, 'HISTORY_LOST_ERASE', frozenset({hashlib.sha256(intent_id.encode()).hexdigest()}))
    return intent_id


def test_history_lost_erase_admits_only_the_pinned_recording_policy_intents(monkeypatch):
    """David's SCA-6348 ruling: only the pinned intents re-enter; their cause alone admits nothing."""
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    approved = _approved_id(monkeypatch, redrive)
    lost = {'uid': 'owner', 'reason': 'recording_policy', 'dead_letter_error': 'receipt_history_unavailable'}

    def row(intent_id, **data):
        return SimpleNamespace(id=intent_id, to_dict=lambda: {**lost, **data})

    assert redrive.classify(row(approved)) == 'eligible'
    assert redrive.classify(row('other')) == 'skip_dead_letter:receipt_history_unavailable'
    assert redrive.classify(row(approved, reason='data_protection')) == 'skip_dead_letter:receipt_history_unavailable'
    assert redrive.classify(row(approved, artifact_id='receipt')) == 'skip_dead_letter:receipt_history_unavailable'
    assert redrive.classify(row(approved, dead_letter_error='scope_history_ambiguous')) == (
        'skip_dead_letter:scope_history_ambiguous'
    )
    assert len(redrive.HISTORY_LOST_ERASE) == 1


def test_pinned_set_holds_exactly_the_ruled_intents():
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    assert len(redrive.HISTORY_LOST_ERASE) == 36
    assert all(len(h) == 64 and set(h) <= set('0123456789abcdef') for h in redrive.HISTORY_LOST_ERASE)


def test_claim_relabels_an_approved_history_lost_intent(monkeypatch):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    approved = _approved_id(monkeypatch, redrive)
    reference = MagicMock()
    data = {'uid': 'owner', 'reason': 'recording_policy', 'dead_letter_error': 'receipt_history_unavailable'}
    snapshot = SimpleNamespace(id=approved, to_dict=lambda: dict(data), reference=reference, update_time=COPIED)
    report = redrive.Report()
    assert redrive.claim(snapshot, COPIED, report) is True
    fields = reference.update.call_args.args[0]
    assert fields == {
        'dead_letter_error': 'migration_epoch',
        'dead_lettered_at': COPIED,
        'due_at': redrive.firestore.DELETE_FIELD,
        'execute_at': redrive.firestore.DELETE_FIELD,
    }
    assert report.writes == 1

    other = SimpleNamespace(id='other', to_dict=lambda: dict(data), reference=MagicMock(), update_time=COPIED)
    assert redrive.claim(other, COPIED, report) is True
    other.reference.update.assert_not_called()


def test_history_lost_origin_counts_copied_receipts_as_before_the_change(monkeypatch):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    copied = SimpleNamespace(reference=SimpleNamespace(path='batch_pipeline_prod_artifacts/copied'), create_time=COPIED)
    copied.create_time = EPOCH - timedelta(hours=1)
    fresh = SimpleNamespace(
        reference=SimpleNamespace(path='batch_pipeline_prod_artifacts/fresh'), create_time=EPOCH + timedelta(hours=1)
    )
    kept_time = EPOCH - timedelta(days=4)
    kept = SimpleNamespace(reference=SimpleNamespace(path='batch_pipeline_prod_artifacts/kept'), create_time=COPIED)
    kept.create_time = EPOCH - timedelta(hours=1)
    source = MagicMock()
    source.document.side_effect = lambda path: SimpleNamespace(path=path)
    source.get_all.side_effect = lambda references, field_paths: [
        SimpleNamespace(exists=ref.path.endswith('kept'), reference=ref, create_time=kept_time) for ref in references
    ]

    def unavailable(client, references, fields, read_time):
        raise late_sweeps.InvalidArgument('outside the version retention window')

    monkeypatch.setattr(late_sweeps, '_historical_get_all', unavailable)
    plain = late_sweeps.MigrationOrigin(source, EPOCH - timedelta(days=3), EPOCH)
    with pytest.raises(late_sweeps.PermanentSweepError, match='receipt_history_unavailable'):
        plain.receipt_create_times([copied, fresh, kept])

    origin = redrive.HistoryLostOrigin(source, EPOCH - timedelta(days=3), EPOCH)
    assert origin.receipt_create_times([copied, fresh, kept]) == {
        'batch_pipeline_prod_artifacts/copied': redrive.EARLIEST,
        'batch_pipeline_prod_artifacts/kept': kept_time,
    }


def test_history_lost_origin_reraises_other_permanent_errors(monkeypatch):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    monkeypatch.setattr(
        late_sweeps.MigrationOrigin,
        'receipt_create_times',
        MagicMock(side_effect=late_sweeps.PermanentSweepError('scope_history_unavailable')),
    )
    origin = redrive.HistoryLostOrigin(MagicMock(), EPOCH - timedelta(days=3), EPOCH)
    with pytest.raises(late_sweeps.PermanentSweepError, match='scope_history_unavailable'):
        origin.receipt_create_times([SimpleNamespace(reference=SimpleNamespace(path='x'), create_time=COPIED)])


def test_origin_for_uses_history_lost_origin_only_for_approved_intents(monkeypatch):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    approved = _approved_id(monkeypatch, redrive)
    data = {'uid': 'owner', 'reason': 'recording_policy', 'changed_at': EPOCH - timedelta(days=3)}
    source = MagicMock()
    source.collection.return_value.document.return_value.get.return_value = SimpleNamespace(
        exists=True, to_dict=lambda: dict(data), create_time=EPOCH - timedelta(days=3)
    )
    report = redrive.Report()
    event = SimpleNamespace(id=approved, to_dict=lambda: dict(data))
    assert type(redrive.origin_for(source, event, EPOCH, report)) is redrive.HistoryLostOrigin
    event = SimpleNamespace(id='other', to_dict=lambda: dict(data))
    assert type(redrive.origin_for(source, event, EPOCH, report)) is late_sweeps.MigrationOrigin


class _ReachedErase(Exception):
    pass


def _unproven_lane_run(monkeypatch, origin):
    """Drive _run to the receipt stage with one matched receipt that carries no record_lane_owner."""
    from contextlib import contextmanager

    now = EPOCH + timedelta(days=7)
    changed_at = EPOCH - timedelta(days=3)
    receipt = SimpleNamespace(
        id='lane-unknown',
        reference=SimpleNamespace(path='batch_pipeline_prod_artifacts/lane-unknown'),
        create_time=changed_at - timedelta(hours=1),
        to_dict=lambda: {
            'owner_id': 'owner',
            'write_pending_until': changed_at + timedelta(minutes=5),
            'record_origin': True,
            'uri': 'gs://bucket/object',
        },
    )

    @contextmanager
    def unit(*args, **kwargs):
        yield MagicMock()

    refused = []
    monkeypatch.setattr(late_sweeps, '_settle', lambda client, uid: None)
    monkeypatch.setattr(late_sweeps.legal_holds, 'bounded_destructive_unit', unit)
    monkeypatch.setattr(late_sweeps, '_authorize', lambda *args, **kwargs: 'ready')
    monkeypatch.setattr(late_sweeps, 'purge_cursor', lambda *args: None)
    monkeypatch.setattr(late_sweeps, 'owner_documents', lambda *args, **kwargs: [receipt])
    monkeypatch.setattr(late_sweeps, '_receipt_failure', lambda *args: refused.append(str(args[7])) or 'refused')
    monkeypatch.setattr(late_sweeps, 'create_storage_client', MagicMock(side_effect=_ReachedErase))
    monkeypatch.setattr(origin, 'receipt_create_times', lambda page: {})
    event = _event(changed_at=changed_at, conversation_id='', scope_verified=True, execute_at=changed_at)
    event.to_dict = lambda data=dict(event.to_dict(), conversation_id=''): dict(data)
    return late_sweeps._run(MagicMock(), event, now, origin=origin), refused


def test_plain_origin_refuses_an_unproven_lane_receipt(monkeypatch):
    origin = late_sweeps.MigrationOrigin(MagicMock(), EPOCH - timedelta(days=3), EPOCH)
    assert _unproven_lane_run(monkeypatch, origin) == ('refused', ['recording_lane_unproven'])


def test_history_lost_origin_erases_an_unproven_lane_receipt(monkeypatch):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    origin = redrive.HistoryLostOrigin(MagicMock(), EPOCH - timedelta(days=3), EPOCH)
    with pytest.raises(_ReachedErase):
        _unproven_lane_run(monkeypatch, origin)
    assert late_sweeps.MigrationOrigin.erase_unproven_lane is False
