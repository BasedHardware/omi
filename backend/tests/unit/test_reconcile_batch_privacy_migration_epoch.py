"""Proof and atomic metadata repair for the SCA-6348 cutover cohort."""

from datetime import timedelta
import hashlib
import json
import stat

import pytest
from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.api_core.exceptions import FailedPrecondition

from scripts import reconcile_batch_privacy_migration_epoch as repair

NOW = repair.EPOCH + timedelta(hours=5)
COMMIT = NOW - timedelta(days=2)
OWNER = 'fixture-owner'
SEGMENT = 'fixture-segment'
URI = 'gs://fixture-bucket/opaque-object#42'
ARTIFACT = hashlib.sha256(f'{SEGMENT}\0{URI}'.encode()).hexdigest()
NAMESPACE = repair.NAMESPACES[0]
RECEIPT_PATH = f'{NAMESPACE}_artifacts/{ARTIFACT}'
JOB_PATH = f'{NAMESPACE}_jobs/{SEGMENT}'
INTENT_PATH = f'{repair.COLLECTION}/row'
HOLD_PATH = f'{repair.legal_holds.LEGAL_HOLDS_COLLECTION}/{OWNER}'


class Snapshot:
    def __init__(self, ref, payload, create_time=COMMIT, update_time=NOW):
        self.reference = ref
        self.id = ref.path.rsplit('/', 1)[-1]
        self.exists = payload is not None
        self.payload = dict(payload) if payload is not None else None
        self.create_time = create_time
        self.update_time = update_time

    def to_dict(self):
        return dict(self.payload or {})


class Reference:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def get(self, **kwargs):
        return self.db.rows.get(self.path, Snapshot(self, None))


class Transaction:
    def __init__(self, db):
        self.db, self.staged = db, []

    def update(self, reference, patch):
        self.staged.append((reference, patch))

    def commit(self):
        if self.db.fail_commit:
            raise FailedPrecondition('fixture commit refused')
        for ref, patch in self.staged:
            snapshot = ref.get()
            updated = snapshot.to_dict()
            for key, value in patch.items():
                if value is repair.firestore.DELETE_FIELD:
                    updated.pop(key, None)
                else:
                    updated[key] = value
            self.db.put(ref.path, updated, create_time=snapshot.create_time, update_time=NOW + timedelta(seconds=1))
        self.db.commits.append(self.staged)


class DB:
    def __init__(self):
        self.rows, self.commits = {}, []
        self.fail_commit = False
        self.transaction_calls = 0

    def document(self, path):
        return Reference(self, path)

    def collection(self, name):
        return self

    def transaction(self, **kwargs):
        self.transaction_calls += 1
        return Transaction(self)

    def put(self, path, payload, **kwargs):
        snapshot = Snapshot(self.document(path), payload, **kwargs)
        self.rows[path] = snapshot
        return snapshot


@pytest.fixture
def clients(monkeypatch):
    def transactional(fn):
        def wrapped(tx):
            outcome = fn(tx)
            if tx.staged:
                tx.commit()
            return outcome

        return wrapped

    monkeypatch.setattr(repair.firestore, 'transactional', transactional)
    target, source = DB(), DB()
    reconciler = repair.Reconciler(target, source, NOW)
    monkeypatch.setattr(reconciler, 'at_epoch', lambda path, kind, fields: source.document(path).get())
    monkeypatch.setattr(
        source,
        'collection',
        lambda name: type(
            'Collection',
            (),
            {
                'document': lambda self, row_id: source.document(f'{name}/{row_id}'),
            },
        )(),
    )
    monkeypatch.setattr(
        target,
        'collection',
        lambda name: type(
            'Collection',
            (),
            {
                'document': lambda self, row_id: target.document(f'{name}/{row_id}'),
            },
        )(),
    )
    return reconciler, target, source


def scope_intent(target, source, *, commit=COMMIT, required=False, cause='scope_history_ambiguous'):
    identity = {
        'uid': OWNER,
        'reason': 'recording_policy',
        'conversation_id': '',
        'changed_at': commit,
        'scope_history_required': required,
    }
    source.put(INTENT_PATH, identity, create_time=commit)
    return target.put(INTENT_PATH, {**identity, 'dead_letter_error': cause}, create_time=repair.EPOCH)


def receipt_retry(target, source):
    row = target.put(
        INTENT_PATH,
        {
            'uid': OWNER,
            'reason': 'recording_policy',
            'conversation_id': '',
            'changed_at': COMMIT,
            'scope_verified': True,
            'dead_letter_error': repair.LANE_CAUSE,
            'dead_lettered_at': NOW,
            'permanent_attempts': 4,
            'namespace_index': 0,
            'artifact_id': ARTIFACT,
            'after': 'cursor',
        },
    )
    receipt = {
        'owner_id': OWNER,
        'owner_key': repair.privacy_owner_key(OWNER),
        'segment_id': SEGMENT,
        'privacy_generation': 2,
        'conversation_ids': ['fixture-conversation'],
        'uri': URI,
        'kind': 'audio',
        'write_pending_until': COMMIT + timedelta(minutes=1),
    }
    source.put(RECEIPT_PATH, receipt)
    target.put(RECEIPT_PATH, receipt, create_time=repair.EPOCH)
    source.put(
        JOB_PATH,
        {
            **{key: receipt[key] for key in ('owner_id', 'owner_key', 'segment_id', 'privacy_generation')},
            'projection_binding': {'native_record': True, 'partial_record': False},
        },
    )
    return row, receipt


@pytest.mark.parametrize('cause', sorted(repair.SCOPE_CAUSES))
def test_expired_legacy_uses_source_commit_and_keeps_proof_for_a4(clients, monkeypatch, cause):
    reconciler, target, source = clients
    row = scope_intent(target, source, commit=COMMIT - timedelta(days=7), cause=cause)
    monkeypatch.setattr(repair.sweeps, 'scope_denies', lambda *_: pytest.fail('legacy re-drive owns fallback'))
    proof = reconciler.proof(row)
    assert (proof.action, proof.cohort) == ('reenter', 'expired_legacy')
    assert reconciler.apply(row, proof) == 'applied'
    updated = row.reference.get()
    assert updated.to_dict() == {**row.to_dict(), 'dead_letter_error': 'migration_epoch'}
    assert updated.create_time == row.create_time


@pytest.mark.parametrize(('denies', 'expected'), [(True, 'reenter'), (False, 'terminal_review'), (None, 'retained')])
def test_within_7d_requires_commit_scope(clients, monkeypatch, denies, expected):
    reconciler, target, source = clients
    row = scope_intent(target, source)

    def check(client, uid, reason, cid, commit):
        assert (client, uid, reason, cid, commit) == (source, OWNER, 'recording_policy', '', COMMIT)
        if denies is None:
            raise repair.sweeps.PermanentSweepError('scope_history_ambiguous')
        return denies

    monkeypatch.setattr(repair.sweeps, 'scope_denies', check)
    proof = reconciler.proof(row)
    assert (proof.action, proof.cohort) == (expected, 'within_7d')
    assert target.commits == []


def test_expired_history_required_remains_parked(clients):
    reconciler, target, source = clients
    row = scope_intent(target, source, commit=COMMIT - timedelta(days=7), required=True)
    proof = reconciler.proof(row)
    assert (proof.action, proof.cohort) == ('retained', 'history_required')
    assert reconciler.apply(row, proof) == 'retained'
    assert target.transaction_calls == 0


def test_dry_run_and_atomic_receipt_repair(clients, tmp_path):
    reconciler, target, source = clients
    row, receipt = receipt_retry(target, source)
    expected = reconciler.proof(row).entry(row)
    summary, entries = repair.run(reconciler, [expected], apply=False)
    assert entries == [expected]
    assert summary['outcomes'] == {'reenter': 1}
    assert summary['row_hashes'] == {repair.digest(row.id): 'reenter'}
    assert all(value not in json.dumps(summary) for value in (OWNER, URI, ARTIFACT, '"row"'))
    assert target.transaction_calls == 0
    plan = tmp_path / 'plan.json'
    repair.write_plan(plan, entries)
    assert stat.S_IMODE(plan.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        repair.write_plan(plan, entries)
    summary, _ = repair.run(reconciler, repair.read_plan(plan), apply=True)
    assert summary['outcomes'] == {'applied': 1}
    assert len(target.commits) == 1 and len(target.commits[0]) == 2
    assert target.document(RECEIPT_PATH).get().to_dict() == {
        **receipt,
        'record_origin': True,
        'record_lane_owner': 'batch_live_v1',
    }
    updated = row.reference.get().to_dict()
    expected_row = {**row.to_dict(), 'dead_letter_error': 'migration_epoch'}
    expected_row.pop('permanent_attempts')
    assert updated == expected_row
    assert source.commits == []


@pytest.mark.parametrize(
    ('case', 'action', 'basis'),
    [
        ('partial', 'retained', 'receipt_lane_unknown'),
        ('missing', 'retained', 'target_receipt_missing'),
        ('window', 'retained', 'receipt_identity_or_window_unproven'),
        ('generation', 'retained', 'receipt_identity_or_window_unproven'),
        ('conflict', 'retained', 'receipt_provenance_conflict'),
        ('stamped_sync', 'terminal_review', 'source_receipt_lane'),
        ('cleaned', 'terminal_review', 'receipt_cleanup_proven'),
        ('held', 'retained', 'receipt_cleanup_hold'),
    ],
)
def test_receipt_evidence_boundaries(clients, case, action, basis):
    reconciler, target, source = clients
    row, receipt = receipt_retry(target, source)
    if case == 'partial':
        job = source.document(JOB_PATH).get().to_dict()
        job['projection_binding'] = {'native_record': True, 'partial_record': True}
        source.put(JOB_PATH, job)
    elif case == 'missing':
        target.rows.pop(RECEIPT_PATH)
    elif case == 'window':
        for db in (source, target):
            db.put(RECEIPT_PATH, {**receipt, 'write_pending_until': COMMIT - timedelta(seconds=1)})
    elif case == 'generation':
        target.put(RECEIPT_PATH, {**receipt, 'privacy_generation': 3})
    elif case == 'conflict':
        target.put(RECEIPT_PATH, {**receipt, 'record_lane_owner': 'legacy_final_pass_v1'})
    elif case == 'stamped_sync':
        source.put(RECEIPT_PATH, {**receipt, 'record_lane_owner': 'batch_sync_v1'})
    elif case == 'cleaned':
        receipt.pop('uri')
        target.put(RECEIPT_PATH, {**receipt, 'expires_at': NOW + timedelta(days=1)})
    else:
        target.put(RECEIPT_PATH, {**receipt, 'cleanup_hold': 'fixture-hold'})
    checked = reconciler.proof(row)
    assert (checked.action, checked.basis) == (action, basis)
    assert reconciler.apply(row, checked) == 'retained'
    assert target.commits == []


@pytest.mark.parametrize('path', [INTENT_PATH, RECEIPT_PATH])
def test_cas_refuses_a_version_change_under_one_microsecond(clients, path):
    reconciler, target, source = clients
    row, _ = receipt_retry(target, source)
    snapshot = target.document(path).get()
    first = DatetimeWithNanoseconds.from_rfc3339('2026-12-06T04:37:00.123456001Z')
    second = DatetimeWithNanoseconds.from_rfc3339('2026-12-06T04:37:00.123456002Z')
    target.put(path, snapshot.to_dict(), update_time=first)
    row = target.document(INTENT_PATH).get()
    checked = reconciler.proof(row)
    target.put(path, snapshot.to_dict(), update_time=second)
    assert reconciler.apply(row, checked) == 'cas_mismatch'
    assert target.commits == []


def test_hold_added_between_proof_and_cas_retains_both_documents(clients):
    reconciler, target, source = clients
    row, _ = receipt_retry(target, source)
    checked = reconciler.proof(row)
    target.put(
        HOLD_PATH,
        {
            'schema_version': repair.legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
            'issuer': 'legal_hold_service',
            'active': True,
        },
    )
    assert reconciler.proof(row).basis == 'legal_hold'
    assert reconciler.apply(row, checked) == 'authority_changed'
    assert target.commits == []


def test_failed_commit_leaves_receipt_and_intent_unchanged(clients):
    reconciler, target, source = clients
    row, receipt = receipt_retry(target, source)
    checked = reconciler.proof(row)
    target.fail_commit = True
    assert reconciler.apply(row, checked) == 'cas_mismatch'
    assert target.document(RECEIPT_PATH).get().to_dict() == receipt
    assert row.reference.get().to_dict() == row.to_dict()
    assert target.commits == []


def test_wrong_epoch_or_changed_plan_cannot_apply(clients, tmp_path):
    reconciler, target, source = clients
    row, _ = receipt_retry(target, source)
    entry = reconciler.proof(row).entry(row)
    entry['proof'] = '0' * 64
    summary, _ = repair.run(reconciler, [entry], apply=True)
    assert summary['outcomes'] == {'proof_changed': 1}
    assert target.transaction_calls == 0
    path = tmp_path / 'wrong-epoch.json'
    path.write_text(json.dumps({**repair.HEADER, 'epoch': '2026-12-05T23:38:00+00:00', 'rows': [entry]}))
    with pytest.raises(ValueError, match='migration binding'):
        repair.read_plan(path)


@pytest.mark.parametrize(
    ('original_segment', 'stamped_lane', 'action'),
    [
        (SEGMENT, None, 'reenter'),
        ('coalesced-original', 'batch_live_v1', 'reenter'),
        ('coalesced-original', None, 'retained'),
    ],
)
def test_staging_and_coalescing_keep_original_receipt_keys(clients, original_segment, stamped_lane, action):
    reconciler, target, source = clients
    row, receipt = receipt_retry(target, source)
    staging_id = repair.staging_artifact_id(original_segment, URI)
    assert staging_id != ARTIFACT
    path = f'{NAMESPACE}_artifacts/{staging_id}'
    target.put(path, receipt, create_time=repair.EPOCH)
    source.put(path, {**receipt, 'record_lane_owner': stamped_lane})
    row = target.put(INTENT_PATH, {**row.to_dict(), 'artifact_id': staging_id})
    checked = reconciler.proof(row)
    assert checked.action == action
    if stamped_lane:
        assert checked.basis == 'source_receipt_lane'
    if original_segment != SEGMENT:
        assert reconciler.report.reads['source_job'] == 0


def test_stale_row_does_not_prevent_independent_manifest_row(clients):
    reconciler, target, source = clients
    stale, _ = receipt_retry(target, source)
    legacy_commit = COMMIT - timedelta(days=7)
    legacy_path = f'{repair.COLLECTION}/legacy'
    legacy = target.put(
        legacy_path,
        {
            'uid': OWNER,
            'reason': 'recording_policy',
            'conversation_id': '',
            'changed_at': legacy_commit,
            'dead_letter_error': 'scope_history_unavailable',
        },
    )
    source.put(legacy_path, legacy.to_dict(), create_time=legacy_commit)
    manifest = [reconciler.proof(row).entry(row) for row in (stale, legacy)]
    target.put(INTENT_PATH, stale.to_dict(), update_time=NOW + timedelta(seconds=1))
    summary, _ = repair.run(reconciler, manifest, apply=True)
    assert summary['outcomes'] == {'cas_mismatch': 1, 'applied': 1}
    assert stale.reference.get().to_dict() == stale.to_dict()
    assert legacy.reference.get().to_dict()['dead_letter_error'] == 'migration_epoch'


@pytest.mark.parametrize('blocked', ['tier', 'runtime_epoch', 'execution_gate'])
def test_cli_apply_checks_authority_before_creating_clients(monkeypatch, capsys, blocked):
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod' if blocked == 'tier' else 'prod-operator')
    monkeypatch.setattr(repair.sweeps, 'migration_epoch', lambda: None if blocked == 'runtime_epoch' else repair.EPOCH)
    monkeypatch.setattr(repair, 'lever_enabled', lambda _: blocked != 'execution_gate')
    monkeypatch.setattr(repair.firestore, 'Client', lambda **_: pytest.fail('client created before gate check'))
    with pytest.raises(SystemExit) as error:
        repair.main(['--migration-epoch', '2026-12-05T23:37:00Z', '--apply', '--manifest', 'unused.json'])
    assert error.value.code == 2
    assert 'exact runtime epoch and execution gate' in capsys.readouterr().err
