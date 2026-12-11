"""Proof and atomic metadata repair for the SCA-6348 cutover cohort."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import stat

import pytest
from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.api_core.exceptions import AlreadyExists, FailedPrecondition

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
        if self.db.on_get is not None:
            self.db.on_get(self.path, kwargs)
        return self.db.rows.get(self.path, Snapshot(self, None))

    def create(self, payload, **kwargs):
        if self.path in self.db.rows:
            raise AlreadyExists(f'fixture exists: {self.path}')
        snap = self.db.put(self.path, payload, create_time=NOW, update_time=NOW)
        self.db.creates.append((self.path, dict(payload)))
        return snap


class Transaction:
    def __init__(self, db):
        self.db, self.staged = db, []

    def update(self, reference, patch):
        self.staged.append((reference, patch))

    def delete(self, reference):
        self.staged.append((reference, None))

    def commit(self):
        if self.db.fail_commit:
            raise FailedPrecondition('fixture commit refused')
        for ref, patch in self.staged:
            if patch is None:
                self.db.rows.pop(ref.path, None)
                continue
            snapshot = ref.get()
            updated = snapshot.to_dict()
            for key, value in patch.items():
                if value is repair.firestore.DELETE_FIELD:
                    updated.pop(key, None)
                else:
                    updated[key] = value
            self.db.put(ref.path, updated, create_time=snapshot.create_time, update_time=NOW + timedelta(seconds=1))
        self.db.commits.append(self.staged)


class Query:
    def __init__(self, db, collection_name, filters=(), limit_n=None):
        self.db = db
        self.collection_name = collection_name
        self.filters = list(filters)
        self.limit_n = limit_n

    def where(self, *, filter):
        return Query(self.db, self.collection_name, [*self.filters, filter], self.limit_n)

    def select(self, fields):
        return self

    def limit(self, count):
        return Query(self.db, self.collection_name, self.filters, count)

    def stream(self, **kwargs):
        prefix = f'{self.collection_name}/'
        matched = []
        for path, snap in sorted(self.db.rows.items()):
            if not path.startswith(prefix) or not snap.exists:
                continue
            payload = snap.to_dict()
            ok = True
            for flt in self.filters:
                val = payload.get(flt.field_path)
                if flt.op_string == '<':
                    if val is None or not (val < flt.value):
                        ok = False
                        break
                elif flt.op_string == '==':
                    if val != flt.value:
                        ok = False
                        break
            if ok:
                matched.append(snap)
        if self.limit_n is not None:
            matched = matched[: self.limit_n]
        return iter(matched)


class Collection:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def document(self, row_id):
        return self.db.document(f'{self.name}/{row_id}')

    def where(self, *, filter):
        return Query(self.db, self.name, [filter])


class DB:
    def __init__(self):
        self.rows, self.commits, self.creates = {}, [], []
        self.fail_commit = False
        self.transaction_calls = 0
        self.on_get = None

    def document(self, path):
        return Reference(self, path)

    def collection(self, name):
        return Collection(self, name)

    def transaction(self, **kwargs):
        self.transaction_calls += 1
        return Transaction(self)

    def put(self, path, payload, **kwargs):
        snapshot = Snapshot(self.document(path), payload, **kwargs)
        self.rows[path] = snapshot
        return snapshot


def _test_reconciler(target, source, *args, **kwargs):
    kwargs.setdefault('approval_readback_fn', lambda _approval: None)
    return repair.Reconciler(target, source, *args, **kwargs)


def test_at_epoch_defaults_to_historical_pitr_read(monkeypatch):
    source = DB()
    snapshot = Snapshot(source.document(RECEIPT_PATH), {'kind': 'audio'}, update_time=COMMIT)

    def historical(client, ref, fields, read_time):
        assert client is source
        assert ref.path == RECEIPT_PATH
        assert fields == repair.RECEIPT_FIELDS
        assert read_time == repair.EPOCH
        return snapshot

    monkeypatch.setattr(source, 'on_get', lambda *_: pytest.fail('default mode attempted a live read'))
    monkeypatch.setattr(repair.sweeps, '_historical_scope', historical)
    reconciler = repair.Reconciler(DB(), source, NOW)
    assert reconciler.at_epoch(RECEIPT_PATH, 'source_receipt', repair.RECEIPT_FIELDS) is snapshot
    assert reconciler.report.snapshot_reads() == {'source_receipt': 1}


@pytest.mark.parametrize(
    ('exists', 'update_time'),
    [(False, None), (True, COMMIT), (True, repair.EPOCH)],
    ids=['missing', 'before_epoch', 'at_epoch'],
)
def test_at_epoch_frozen_source_reads_live_with_projection(monkeypatch, exists, update_time):
    source = DB()
    snapshot = source.put(RECEIPT_PATH, {'kind': 'audio'} if exists else None, update_time=update_time)
    calls = []
    monkeypatch.setattr(source, 'on_get', lambda path, kwargs: calls.append((path, kwargs)))
    monkeypatch.setattr(repair.sweeps, '_historical_scope', lambda *_: pytest.fail('frozen source attempted PITR'))
    reconciler = repair.Reconciler(DB(), source, NOW, source_frozen_no_pitr=True)

    assert reconciler.at_epoch(RECEIPT_PATH, 'source_receipt', repair.RECEIPT_FIELDS) is snapshot
    assert calls == [
        (RECEIPT_PATH, {'field_paths': repair.RECEIPT_FIELDS, 'transaction': None, 'retry': None, 'timeout': 5})
    ]
    assert reconciler.report.snapshot_reads() == {'source_receipt': 1}


@pytest.mark.parametrize(
    'update_time',
    [None, NOW, DatetimeWithNanoseconds.from_rfc3339('2026-12-05T23:37:00.000000001Z')],
    ids=['missing_timestamp', 'after_epoch', 'one_nanosecond_after_epoch'],
)
def test_at_epoch_frozen_source_rejects_unproven_version(monkeypatch, update_time):
    source = DB()
    source.put(RECEIPT_PATH, {'kind': 'audio'}, update_time=update_time)
    monkeypatch.setattr(repair.sweeps, '_historical_scope', lambda *_: pytest.fail('frozen source attempted PITR'))
    reconciler = repair.Reconciler(DB(), source, NOW, source_frozen_no_pitr=True)

    with pytest.raises(repair.FrozenSourceSnapshotUnproven):
        reconciler.at_epoch(RECEIPT_PATH, 'source_receipt', repair.RECEIPT_FIELDS)
    assert reconciler.report.snapshot_reads() == {'source_receipt': 1}


@pytest.fixture
def clients(monkeypatch):
    def transactional(fn):
        def wrapped(tx, *args, **kwargs):
            outcome = fn(tx, *args, **kwargs)
            if tx.staged:
                tx.commit()
            return outcome

        return wrapped

    monkeypatch.setattr(repair.firestore, 'transactional', transactional)
    target, source = DB(), DB()
    reconciler = _test_reconciler(target, source, NOW)
    monkeypatch.setattr(
        reconciler,
        'at_epoch',
        lambda path, kind, fields: (reconciler.report.read(kind), source.document(path).get())[1],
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
        # SCA-8001: cleanup deletes the receipt after its object; a valid source receipt proves the rest.
        ('missing', 'terminal_review', 'receipt_deleted_after_cleanup'),
        ('missing_both', 'retained', 'target_receipt_missing'),
        ('missing_window', 'retained', 'receipt_identity_or_window_unproven'),
        ('missing_shadow', 'retained', 'receipt_identity_or_window_unproven'),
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
    elif case == 'missing_both':
        target.rows.pop(RECEIPT_PATH)
        source.rows.pop(RECEIPT_PATH)
    elif case == 'missing_window':
        target.rows.pop(RECEIPT_PATH)
        source.put(RECEIPT_PATH, {**receipt, 'write_pending_until': COMMIT - timedelta(seconds=1)})
    elif case == 'missing_shadow':
        target.rows.pop(RECEIPT_PATH)
        source.put(RECEIPT_PATH, {**receipt, 'shadow': True})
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
    if case.startswith('missing'):
        assert checked.receipt is None and checked.binding['target_receipt_exists'] is False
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


def _unproven_receipt_row(target, source, *, row_id='unproven-row', uri=URI, segment=SEGMENT):
    artifact = hashlib.sha256(f'{segment}\0{uri}'.encode()).hexdigest()
    intent_path = f'{repair.COLLECTION}/{row_id}'
    receipt_path = f'{NAMESPACE}_artifacts/{artifact}'
    job_path = f'{NAMESPACE}_jobs/{segment}'
    row = target.put(
        intent_path,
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
            'artifact_id': artifact,
        },
        update_time=NOW,
    )
    receipt = {
        'owner_id': OWNER,
        'owner_key': repair.privacy_owner_key(OWNER),
        'segment_id': segment,
        'privacy_generation': 2,
        'conversation_ids': ['fixture-conversation'],
        'uri': uri,
        'kind': 'audio',
        'write_pending_until': COMMIT + timedelta(minutes=1),
    }
    source.put(receipt_path, receipt, create_time=COMMIT, update_time=COMMIT)
    target.put(receipt_path, receipt, create_time=repair.EPOCH, update_time=NOW)
    source.put(
        job_path,
        {
            **{key: receipt[key] for key in ('owner_id', 'owner_key', 'segment_id', 'privacy_generation')},
            'projection_binding': {'native_record': True, 'partial_record': True},
        },
        create_time=COMMIT,
        update_time=COMMIT,
    )
    return row, receipt, receipt_path, artifact


def _explicit_history_row(target, source, *, row_id='history-row'):
    intent_path = f'{repair.COLLECTION}/{row_id}'
    identity = {
        'uid': OWNER,
        'reason': 'recording_policy',
        'conversation_id': '',
        'changed_at': COMMIT,
        'scope_history_required': True,
    }
    source.put(intent_path, identity, create_time=COMMIT, update_time=COMMIT)
    return target.put(
        intent_path,
        {**identity, 'dead_letter_error': 'scope_history_ambiguous'},
        create_time=repair.EPOCH,
        update_time=NOW,
    )


def _write_approval(
    tmp_path, manifest, *, permitted_actions=None, valid_from=None, valid_until=None, manifest_sha=None
):
    m_sha = manifest_sha if manifest_sha is not None else repair.canonical_json_sha256(manifest)
    approval = {
        'schema_version': repair.APPROVAL_SCHEMA,
        'manifest_sha256': m_sha,
        'epoch': repair.EPOCH.isoformat(),
        'source_database': repair.SOURCE,
        'target_database': repair.TARGET,
        'permitted_actions': (
            permitted_actions
            if permitted_actions is not None
            else ['hold', 'transfer_custody', 'terminal_close', 'authorized_reenter']
        ),
        'reviewed_revision': 'a' * 40,
        'operator': {'user_id': 'operator-id', 'email': 'operator@example.com'},
        'valid_from': (valid_from or (NOW - timedelta(hours=1))).isoformat(),
        'valid_until': (valid_until or (NOW + timedelta(hours=1))).isoformat(),
    }
    path = tmp_path / f'approval-{len(list(tmp_path.glob("approval-*.json")))}.json'
    path.write_text(json.dumps(approval, sort_keys=True))
    return path, approval


def _load_approval(approval, manifest, *, expected_manifest_sha256=None, now=NOW):
    payload, approval_sha = repair.validate_approval_payload(
        approval,
        expected_manifest_sha256=expected_manifest_sha256 or repair.canonical_json_sha256(manifest),
        manifest=manifest,
        now=now,
        operator_principal=approval['operator'],
        running_revision=approval['reviewed_revision'],
    )
    return (
        {
            **payload,
            '_approval_comment_id': '01a24d03-b54d-7638-a275-2035fd17e85d',
            '_approval_revision': 1,
            '_approver_member_id': repair.APPROVER_USER_ID,
        },
        approval_sha,
    )


def _save_manifest(tmp_path, plan, name='custody-manifest.json'):
    path = tmp_path / name
    path.write_text(json.dumps(plan, sort_keys=True))
    return path


def test_write_custody_plan_is_private_read_only_zero_writes_and_defaults_to_hold(clients, tmp_path):
    reconciler, target, source = clients
    unproven, _, _, _ = _unproven_receipt_row(target, source, row_id='row-lane', segment='unproven-segment')
    history = _explicit_history_row(target, source, row_id='row-history')
    # Account-deleted and provable reenter rows must not enter the custody plan.
    target.put(
        f'{repair.COLLECTION}/row-wipe',
        {'uid': OWNER, 'reason': 'account_deleted', 'changed_at': COMMIT, 'due_at': NOW},
    )
    provable, _ = receipt_retry(target, source)

    summary, plan = repair.run_custody_plan(reconciler)
    plan_path = tmp_path / 'custody-plan.json'
    plan_sha = repair.write_custody_plan(plan_path, plan)

    assert stat.S_IMODE(plan_path.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        repair.write_custody_plan(plan_path, plan)
    assert summary['committed_document_updates'] == 0
    assert summary['execution_writes'] == 0
    assert target.commits == [] and target.creates == [] and source.commits == []
    assert reconciler.report.max_writes == 0 and reconciler.report.max_execution_writes == 0
    assert summary['manifest_sha256'] == plan_sha
    assert plan['schema_version'] == repair.CUSTODY_MANIFEST_SCHEMA
    assert plan['inventory_counts'] == {
        'total': 2,
        'by_cohort': {'explicit_history_required': 1, 'recording_lane_unproven': 1},
        'by_cause': {'recording_lane_unproven': 1, 'scope_history_ambiguous': 1},
    }
    rows_by_id = {r['intent_id']: r for r in plan['rows']}
    assert set(rows_by_id) == {unproven.id, history.id}
    assert provable.id not in rows_by_id
    for item in plan['rows']:
        assert item['action'] == 'hold'
        assert item['expected_state'] == 'dead_lettered'
        assert item['custodian'] == 'unassigned'
        assert item['retention_policy']['policy'] == 'hold_pending_review'
        assert isinstance(item['source_binding'], dict)
    assert rows_by_id[unproven.id]['explicit_history_required'] is False
    assert rows_by_id[history.id]['explicit_history_required'] is True
    assert all(secret not in json.dumps(summary) for secret in (OWNER, URI, 'row-lane', 'row-history'))


def test_custody_apply_transfer_and_terminal_close_happy_path_and_idempotent_rerun(clients, monkeypatch, tmp_path):
    monkeypatch.setattr(repair, 'lever_enabled', lambda name: name == 'bpp_late_erasure_execute')
    reconciler, target, source = clients
    row_c, _, _, _ = _unproven_receipt_row(target, source, row_id='row-c')
    row_a = _explicit_history_row(target, source, row_id='row-a')

    _, plan = repair.run_custody_plan(reconciler)
    for item in plan['rows']:
        if item['intent_id'] == row_c.id:
            item['action'] = 'transfer_custody'
            item['custodian'] = 'omi-privacy-custody'
            item['retention_policy'] = {'policy': 'retain_7y', 'review_after': '2027-06-05T00:00:00+00:00'}
            item['obligations'] = ['retain_audit_record']
        else:
            item['action'] = 'transfer_custody'
            item['custodian'] = 'omi-privacy-custody'
            item['retention_policy'] = {'policy': 'retain_7y', 'review_after': None}
            item['obligations'] = ['retain_audit_record']

    manifest_path = _save_manifest(tmp_path, plan)
    manifest, manifest_sha = repair.read_custody_manifest(manifest_path)
    _, approval_payload = _write_approval(tmp_path, manifest)
    approval, approval_sha = _load_approval(approval_payload, manifest, expected_manifest_sha256=manifest_sha)

    reconciler2 = _test_reconciler(target, source, NOW)
    monkeypatch.setattr(
        reconciler2,
        'at_epoch',
        lambda path, kind, fields: (reconciler2.report.read(kind), source.document(path).get())[1],
    )
    summary = repair.run_custody(reconciler2, manifest, manifest_sha, approval, approval_sha, apply=True)
    assert summary['outcomes'] == {'custody_transferred': 2}
    assert summary['approval_comment_id'] == approval['_approval_comment_id']
    assert summary['approval_revision'] == approval['_approval_revision']
    assert summary['committed_document_updates'] == 4  # <= 2 writes per row: 1 ledger create + 1 intent update
    assert summary['execution_writes'] == 0
    assert source.commits == [] and source.creates == []

    for row_id, expected_error, expected_action in [
        (row_c.id, 'custody_transferred', 'transfer_custody'),
        (row_a.id, 'custody_transferred', 'transfer_custody'),
    ]:
        disp_id = repair.custody_disposition_id(repair.EPOCH, row_id)
        ledger = target.collection(repair.CUSTODY_COLLECTION).document(disp_id).get()
        assert ledger.exists
        ldata = ledger.to_dict()
        assert ldata['intent_id'] == row_id
        assert ldata['action'] == expected_action
        assert ldata['dead_letter_error'] == expected_error
        assert ldata['approval_digest'] == approval_sha
        assert ldata['approval_comment_id'] == approval['_approval_comment_id']
        assert ldata['approval_revision'] == approval['_approval_revision']
        assert ldata['manifest_sha256'] == manifest_sha
        assert ldata['epoch'] == repair.EPOCH.isoformat()
        live = target.collection(repair.COLLECTION).document(row_id).get().to_dict()
        assert live['dead_letter_error'] == expected_error
        assert live['custody_disposition_id'] == disp_id
        assert live['custody_approval_digest'] == approval_sha
        assert 'due_at' not in live and 'execute_at' not in live

    # Idempotent rerun with the same manifest and approval makes 0 writes.
    reconciler3 = _test_reconciler(target, source, NOW)
    monkeypatch.setattr(
        reconciler3,
        'at_epoch',
        lambda path, kind, fields: (reconciler3.report.read(kind), source.document(path).get())[1],
    )
    rerun = repair.run_custody(reconciler3, manifest, manifest_sha, approval, approval_sha, apply=True)
    assert rerun['outcomes'] == {'already_applied': 2}
    assert rerun['committed_document_updates'] == 0


@pytest.mark.parametrize(
    'tamper_field',
    [None, 'action', 'approval_digest', 'manifest_sha256', 'row_version', 'evidence_digest'],
)
def test_crash_retry_after_ledger_create_idempotent_match_or_conflict_fail_closed(
    clients, monkeypatch, tmp_path, tamper_field
):
    monkeypatch.setattr(repair, 'lever_enabled', lambda name: name == 'bpp_late_erasure_execute')
    reconciler, target, source = clients
    row, _, _, _ = _unproven_receipt_row(target, source, row_id='row-crash')
    _, plan = repair.run_custody_plan(reconciler)
    row_spec = plan['rows'][0]
    row_spec['action'] = 'transfer_custody'
    row_spec['custodian'] = 'omi-privacy-custody'
    row_spec['retention_policy'] = {'policy': 'retain_7y'}
    row_spec['obligations'] = ['retain_audit_record']

    manifest_path = _save_manifest(tmp_path, plan)
    manifest, manifest_sha = repair.read_custody_manifest(manifest_path)
    _, approval_payload = _write_approval(tmp_path, manifest)
    approval, approval_sha = _load_approval(approval_payload, manifest, expected_manifest_sha256=manifest_sha)

    # Pre-create the ledger doc to simulate a crash between ledger create and live-intent transaction.
    disp_id = repair.custody_disposition_id(repair.EPOCH, row.id)
    evidence_digest = repair.compute_evidence_digest(row_spec, row_spec['source_binding'])
    ledger_doc = {
        'schema_version': repair.CUSTODY_LEDGER_SCHEMA,
        'disposition_id': disp_id,
        'epoch': repair.EPOCH.isoformat(),
        'intent_id': row.id,
        'row_version': row_spec['expected_update_time'],
        'expected_cause': row_spec['expected_cause'],
        'cohort': row_spec['cohort'],
        'explicit_history_required': False,
        'action': 'transfer_custody',
        'dead_letter_error': 'custody_transferred',
        'approval_digest': approval_sha,
        'approval_comment_id': approval['_approval_comment_id'],
        'approval_revision': approval['_approval_revision'],
        'operator': approval['operator'],
        'reviewed_revision': approval['reviewed_revision'],
        'proof_action': row_spec['proof_action'],
        'proof_basis': row_spec['proof_basis'],
        'manifest_sha256': manifest_sha,
        'inventory_digest': manifest['inventory_digest'],
        'evidence_digest': evidence_digest,
        'custodian': 'omi-privacy-custody',
        'retention_policy': {'policy': 'retain_7y'},
        'obligations': ['retain_audit_record'],
        'reason': row_spec['reason'],
        'source_proof_refs': row_spec['source_binding'],
        'created_at': NOW - timedelta(seconds=30),
    }
    if tamper_field is not None:
        if tamper_field == 'action':
            ledger_doc['action'] = 'terminal_close'
        elif tamper_field == 'row_version':
            ledger_doc['row_version'] = '2026-12-06T00:00:00+00:00'
        else:
            ledger_doc[tamper_field] = 'f' * 64
    target.put(f'{repair.CUSTODY_COLLECTION}/{disp_id}', ledger_doc, create_time=NOW, update_time=NOW)

    reconciler2 = _test_reconciler(target, source, NOW)
    monkeypatch.setattr(
        reconciler2,
        'at_epoch',
        lambda path, kind, fields: (reconciler2.report.read(kind), source.document(path).get())[1],
    )
    summary = repair.run_custody(reconciler2, manifest, manifest_sha, approval, approval_sha, apply=True)
    if tamper_field is None:
        assert summary['outcomes'] == {'custody_transferred': 1}
        assert summary['committed_document_updates'] == 1  # Only live-intent update; ledger reused
        assert (
            target.collection(repair.COLLECTION).document(row.id).get().to_dict()['dead_letter_error']
            == 'custody_transferred'
        )
    else:
        assert summary['outcomes'] == {'ledger_conflict': 1}
        assert summary['committed_document_updates'] == 0
        assert (
            target.collection(repair.COLLECTION).document(row.id).get().to_dict()['dead_letter_error']
            == repair.LANE_CAUSE
        )


@pytest.mark.parametrize('blocker', ['legal_hold', 'destructive_gate', 'receipt_drift'])
def test_concurrent_authority_or_receipt_change_inside_transaction_aborts_cleanly(
    clients, monkeypatch, tmp_path, blocker
):
    monkeypatch.setattr(repair, 'lever_enabled', lambda name: name == 'bpp_late_erasure_execute')
    reconciler, target, source = clients
    row, receipt, receipt_path, _ = _unproven_receipt_row(target, source, row_id='row-race')
    _, plan = repair.run_custody_plan(reconciler)
    plan['rows'][0]['action'] = 'transfer_custody'
    plan['rows'][0]['custodian'] = 'omi-privacy-custody'
    plan['rows'][0]['retention_policy'] = {'policy': 'retain_7y'}
    plan['rows'][0]['obligations'] = ['retain_audit_record']

    manifest_path = _save_manifest(tmp_path, plan)
    manifest, manifest_sha = repair.read_custody_manifest(manifest_path)
    _, approval_payload = _write_approval(tmp_path, manifest)
    approval, approval_sha = _load_approval(approval_payload, manifest, expected_manifest_sha256=manifest_sha)

    injected = {'done': False}

    def inject_on_tx_read(path, kwargs):
        if kwargs.get('transaction') is not None and path == f'{repair.COLLECTION}/{row.id}' and not injected['done']:
            injected['done'] = True
            if blocker == 'legal_hold':
                target.put(
                    HOLD_PATH,
                    {
                        'schema_version': repair.legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
                        'issuer': 'legal_hold_service',
                        'active': True,
                    },
                )
            elif blocker == 'destructive_gate':
                live_now = datetime.now(timezone.utc)
                target.put(
                    f'{repair.legal_holds.LEGAL_HOLD_DELETION_GATES_COLLECTION}/{OWNER}',
                    {
                        'schema_version': repair.legal_holds.LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION,
                        'uid': OWNER,
                        'kind': 'account_deletion',
                        'token': 'concurrent-tok',
                        'state': 'running',
                        'started_at': live_now,
                        'expires_at': live_now + timedelta(minutes=5),
                    },
                )
            else:
                target.put(receipt_path, receipt, create_time=repair.EPOCH, update_time=NOW + timedelta(seconds=5))

    target.on_get = inject_on_tx_read
    reconciler2 = _test_reconciler(target, source, NOW)
    monkeypatch.setattr(
        reconciler2,
        'at_epoch',
        lambda path, kind, fields: (reconciler2.report.read(kind), source.document(path).get())[1],
    )
    summary = repair.run_custody(reconciler2, manifest, manifest_sha, approval, approval_sha, apply=True)
    expected_outcome = 'cas_mismatch' if blocker == 'receipt_drift' else 'authority_changed'
    assert summary['outcomes'] == {expected_outcome: 1}
    assert target.commits == []
    assert (
        target.collection(repair.COLLECTION).document(row.id).get().to_dict()['dead_letter_error'] == repair.LANE_CAUSE
    )


def test_approval_expiry_wrong_sha_and_cohort_drift_fail_closed(clients, monkeypatch, tmp_path):
    monkeypatch.setattr(repair, 'lever_enabled', lambda name: name == 'bpp_late_erasure_execute')
    reconciler, target, source = clients
    row1, _, _, _ = _unproven_receipt_row(target, source, row_id='row-1', segment='seg-1')
    row2 = _explicit_history_row(target, source, row_id='row-2')
    _, plan = repair.run_custody_plan(reconciler)
    for item in plan['rows']:
        item['action'] = 'transfer_custody'
        item['custodian'] = 'omi-privacy-custody'
        item['retention_policy'] = {'policy': 'retain_7y'}

    manifest_path = _save_manifest(tmp_path, plan)
    manifest, manifest_sha = repair.read_custody_manifest(manifest_path)

    # 1. Wrong manifest SHA-256 fails closed.
    _, bad_sha_approval = _write_approval(tmp_path, manifest, manifest_sha='0' * 64)
    with pytest.raises(ValueError, match='manifest_sha256'):
        repair.validate_approval_payload(
            bad_sha_approval,
            expected_manifest_sha256=manifest_sha,
            manifest=manifest,
            now=NOW,
            operator_principal=bad_sha_approval['operator'],
            running_revision=bad_sha_approval['reviewed_revision'],
        )

    # 2. Embedded approval inside manifest is rejected.
    embedded_path = _save_manifest(tmp_path, {**plan, 'approval': {'approved_by': 'David Zhang'}}, name='embedded.json')
    with pytest.raises(ValueError, match='independently'):
        repair.read_custody_manifest(embedded_path)

    # 3. Expired approval fails closed at preflight.
    _, expired_approval = _write_approval(
        tmp_path, manifest, valid_from=NOW - timedelta(hours=2), valid_until=NOW - timedelta(seconds=1)
    )
    with pytest.raises(repair.ApprovalExpiredError):
        repair.validate_approval_payload(
            expired_approval,
            expected_manifest_sha256=manifest_sha,
            manifest=manifest,
            now=NOW,
            operator_principal=expired_approval['operator'],
            running_revision=expired_approval['reviewed_revision'],
        )

    # 4. Duplicate intent_id in manifest fails closed.
    dup_plan = {**plan, 'rows': [plan['rows'][0], plan['rows'][0]]}
    dup_path = _save_manifest(tmp_path, dup_plan, name='dup.json')
    with pytest.raises(ValueError, match='duplicate'):
        repair.read_custody_manifest(dup_path)

    # 5. Omitted live cohort row fails closed before any write.
    _, approval_payload = _write_approval(tmp_path, manifest)
    approval, approval_sha = _load_approval(approval_payload, manifest, expected_manifest_sha256=manifest_sha)
    _explicit_history_row(target, source, row_id='row-extra-omitted')
    with pytest.raises(ValueError, match='omitted'):
        repair.run_custody(reconciler, manifest, manifest_sha, approval, approval_sha, apply=True)
    assert target.commits == [] and target.creates == []
    target.rows.pop(f'{repair.COLLECTION}/row-extra-omitted')

    # 6. Out-of-cohort row in manifest fails closed before any write.
    target.rows.pop(f'{repair.COLLECTION}/{row2.id}')
    with pytest.raises(ValueError, match='out-of-cohort'):
        repair.run_custody(reconciler, manifest, manifest_sha, approval, approval_sha, apply=True)
    assert target.commits == [] and target.creates == []
    target.put(f'{repair.COLLECTION}/{row2.id}', row2.to_dict(), create_time=repair.EPOCH, update_time=NOW)

    # 7. Target version drift fails closed before any write.
    target.put(
        f'{repair.COLLECTION}/{row1.id}',
        row1.to_dict(),
        create_time=repair.EPOCH,
        update_time=NOW + timedelta(seconds=2),
    )
    with pytest.raises(ValueError, match='version drift'):
        repair.run_custody(reconciler, manifest, manifest_sha, approval, approval_sha, apply=True)
    assert target.commits == [] and target.creates == []
    target.put(f'{repair.COLLECTION}/{row1.id}', row1.to_dict(), create_time=repair.EPOCH, update_time=NOW)

    # 8. Mid-run approval expiry between row 1 and row 2 stops row 2 with 0 writes on row 2.
    clock = {'calls': 0}

    def expiring_clock():
        clock['calls'] += 1
        # Allow preflight + row 1 (ledger create + tx update), then expire before row 2.
        return NOW if clock['calls'] <= 5 else NOW + timedelta(hours=2)

    reconciler_exp = _test_reconciler(target, source, NOW, now_fn=expiring_clock)
    monkeypatch.setattr(
        reconciler_exp,
        'at_epoch',
        lambda path, kind, fields: (reconciler_exp.report.read(kind), source.document(path).get())[1],
    )
    summary = repair.run_custody(reconciler_exp, manifest, manifest_sha, approval, approval_sha, apply=True)
    assert summary['outcomes'] == {'custody_transferred': 1, 'approval_expired': 1}
    assert (
        target.collection(repair.COLLECTION).document(row2.id).get().to_dict()['dead_letter_error']
        == 'scope_history_ambiguous'
    )

    # 9. Execution switch flipped off mid-run stops remaining rows cleanly before writing.
    gate_calls = {'n': 0}

    def flipping_lever(name):
        if name != 'bpp_late_erasure_execute':
            return False
        gate_calls['n'] += 1
        return gate_calls['n'] <= 1  # Allow preflight check, then close before row 2 write boundary.

    monkeypatch.setattr(repair, 'lever_enabled', flipping_lever)
    reconciler_gate = _test_reconciler(target, source, NOW)
    monkeypatch.setattr(
        reconciler_gate,
        'at_epoch',
        lambda path, kind, fields: (reconciler_gate.report.read(kind), source.document(path).get())[1],
    )
    summary_gate = repair.run_custody(reconciler_gate, manifest, manifest_sha, approval, approval_sha, apply=True)
    assert summary_gate['outcomes'] == {'already_applied': 1, 'execution_gate_closed': 1}
    assert summary_gate['committed_document_updates'] == 0
    assert (
        target.collection(repair.COLLECTION).document(row2.id).get().to_dict()['dead_letter_error']
        == 'scope_history_ambiguous'
    )


def _cli_manifest(tmp_path):
    target, source = DB(), DB()
    _explicit_history_row(target, source, row_id='cli-history-row')
    reconciler = _test_reconciler(target, source, NOW)
    reconciler.at_epoch = lambda path, kind, fields: (reconciler.report.read(kind), source.document(path).get())[1]
    _, plan = repair.run_custody_plan(reconciler)
    path = _save_manifest(tmp_path, plan)
    manifest, manifest_sha = repair.read_custody_manifest(path)
    return path, manifest, manifest_sha


def _approval_comment(payload, *, author_type='member', author_id=None, revision=1, parent_id=None):
    return {
        'id': '01a24d03-b54d-7638-a275-2035fd17e85d',
        'revision': revision,
        'author_type': author_type,
        'author_id': author_id or repair.APPROVER_USER_ID,
        'parent_id': parent_id,
        'content': json.dumps(payload, sort_keys=True),
    }


@pytest.mark.parametrize('modify_source_job', [False, True], ids=['frozen', 'source_job_modified'])
def test_cli_frozen_source_custody_transfer(clients, monkeypatch, capsys, tmp_path, modify_source_job):
    reconciler, target, source = clients
    row, _, _, _ = _unproven_receipt_row(target, source)
    # Build the reviewed plan from the historical-read fixture, as before PITR was disabled.
    _, plan = repair.run_custody_plan(reconciler)
    plan['rows'][0].update(
        action='transfer_custody',
        custodian='omi-privacy-custody',
        retention_policy={'policy': 'retain_7y', 'review_after': None},
        obligations=['retain_audit_record'],
    )
    manifest_path = _save_manifest(tmp_path, plan)
    manifest, manifest_sha = repair.read_custody_manifest(manifest_path)
    now = datetime.now(timezone.utc)
    _, payload = _write_approval(
        tmp_path,
        manifest,
        permitted_actions=['transfer_custody'],
        valid_from=now - timedelta(minutes=5),
        valid_until=now + timedelta(hours=1),
    )
    comment = _approval_comment(payload)
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    monkeypatch.setattr(repair.sweeps, 'migration_epoch', lambda: repair.EPOCH)
    monkeypatch.setattr(repair, 'lever_enabled', lambda name: name == 'bpp_late_erasure_execute')
    monkeypatch.setattr(repair, 'verify_running_revision', lambda: payload['reviewed_revision'])
    monkeypatch.setattr(repair, 'authenticated_operator_principal', lambda: payload['operator'])
    monkeypatch.setattr(repair, 'resolve_approver_member_id', lambda: repair.APPROVER_USER_ID)
    monkeypatch.setattr(repair, 'multica_json', lambda _args, **_kwargs: [comment])
    monkeypatch.setattr(
        repair.firestore,
        'Client',
        lambda *, project, database: {repair.TARGET: target, repair.SOURCE: source}[database],
    )
    monkeypatch.setattr(repair.rpc_deadline, 'bind_firestore_client', lambda client: client)
    monkeypatch.setattr(repair.sweeps, '_historical_scope', lambda *_: pytest.fail('frozen source attempted PITR'))
    args = [
        '--migration-epoch',
        '2026-12-05T23:37:00Z',
        '--source-frozen-no-pitr',
        '--custody-manifest',
        str(manifest_path),
    ]

    assert repair.main([*args, '--dry-run']) == 0
    dry_run = json.loads(capsys.readouterr().out)
    assert dry_run['outcomes'] == {'would_transfer_custody': 1}
    assert dry_run['document_reads_by_kind']['source_receipt'] == 1
    assert dry_run['document_reads_by_kind']['source_job'] == 1
    assert dry_run['committed_document_updates'] == dry_run['execution_writes'] == 0
    assert not target.creates and not target.commits

    if modify_source_job:
        job = source.rows[JOB_PATH]
        source.put(JOB_PATH, job.to_dict(), create_time=job.create_time, update_time=NOW)
    result = repair.main([*args, '--apply', '--approval-comment', comment['id']])
    output = json.loads(capsys.readouterr().out)
    assert output['execution_writes'] == 0
    assert not source.creates and not source.commits
    if modify_source_job:
        assert result == 1
        assert output['status'] == 'failed'
        assert output['error_type'] == 'FrozenSourceSnapshotUnproven'
        assert output['committed_document_updates'] == 0
        assert not target.creates and not target.commits
        assert row.reference.get().to_dict()['dead_letter_error'] == repair.LANE_CAUSE
    else:
        assert result == 0
        assert output['outcomes'] == {'custody_transferred': 1}
        assert output['committed_document_updates'] == 2
        assert row.reference.get().to_dict()['dead_letter_error'] == 'custody_transferred'
        [(ledger_path, ledger)] = target.creates
        assert ledger_path == f'{repair.CUSTODY_COLLECTION}/{repair.custody_disposition_id(repair.EPOCH, row.id)}'
        assert ledger['manifest_sha256'] == manifest_sha
        assert ledger['source_proof_refs'] == manifest['rows'][0]['source_binding']


def test_cli_custody_apply_requires_multica_approval_reference_and_rejects_forged_file(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    monkeypatch.setattr(repair.sweeps, 'migration_epoch', lambda: repair.EPOCH)
    monkeypatch.setattr(repair, 'lever_enabled', lambda _: True)
    monkeypatch.setattr(repair.firestore, 'Client', lambda **_: pytest.fail('client created before approval check'))
    manifest_file = tmp_path / 'custody.json'
    manifest_file.write_text('{}')
    with pytest.raises(SystemExit) as err:
        repair.main(['--migration-epoch', '2026-12-05T23:37:00Z', '--apply', '--custody-manifest', str(manifest_file)])
    assert err.value.code == 2
    assert '--approval-comment' in capsys.readouterr().err

    forged_file = tmp_path / 'forged-approval.json'
    forged_file.write_text(json.dumps({'approved_by': 'David Zhang'}))
    with pytest.raises(SystemExit) as forged:
        repair.main(
            [
                '--migration-epoch',
                '2026-12-05T23:37:00Z',
                '--apply',
                '--custody-manifest',
                str(manifest_file),
                '--approval',
                str(forged_file),
            ]
        )
    assert forged.value.code == 2
    assert 'local approval files are not trusted' in capsys.readouterr().err


@pytest.mark.parametrize('failure', ['agent_author', 'reply', 'missing', 'revision', 'operator', 'manifest'])
def test_cli_custody_apply_rejects_untrusted_or_mismatched_multica_approval(monkeypatch, capsys, tmp_path, failure):
    manifest_path, manifest, manifest_sha = _cli_manifest(tmp_path)
    _, payload = _write_approval(
        tmp_path,
        manifest,
        valid_from=datetime.now(timezone.utc) - timedelta(minutes=5),
        valid_until=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    if failure == 'revision':
        payload['reviewed_revision'] = 'b' * 40
    elif failure == 'operator':
        payload['operator'] = {'user_id': 'wrong-operator', 'email': 'operator@example.com'}
    elif failure == 'manifest':
        payload['manifest_sha256'] = '0' * 64

    comment = _approval_comment(
        payload,
        author_type='agent' if failure == 'agent_author' else 'member',
        parent_id='01a24d03-b54d-7638-a275-2035fd17e85d' if failure == 'reply' else None,
    )
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    monkeypatch.setattr(repair.sweeps, 'migration_epoch', lambda: repair.EPOCH)
    monkeypatch.setattr(repair, 'lever_enabled', lambda _: True)
    monkeypatch.setattr(repair, 'verify_running_revision', lambda: 'a' * 40)
    monkeypatch.setattr(
        repair,
        'authenticated_operator_principal',
        lambda: {'user_id': 'operator-id', 'email': 'operator@example.com'},
    )
    monkeypatch.setattr(repair, 'resolve_approver_member_id', lambda: repair.APPROVER_USER_ID)
    monkeypatch.setattr(repair, 'multica_json', lambda _args, **_kwargs: [] if failure == 'missing' else [comment])
    monkeypatch.setattr(repair.firestore, 'Client', lambda **_: pytest.fail('client created after approval mismatch'))

    result = repair.main(
        [
            '--migration-epoch',
            '2026-12-05T23:37:00Z',
            '--apply',
            '--custody-manifest',
            str(manifest_path),
            '--approval-comment',
            comment['id'],
        ]
    )
    assert result == 1
    output = json.loads(capsys.readouterr().out)
    assert output['status'] == 'failed'
    assert output['committed_document_updates'] == 0
    assert output['execution_writes'] == 0


@pytest.mark.parametrize('change', ['revision', 'removed'])
def test_cli_latches_closed_when_approval_changes_at_write_boundary(monkeypatch, capsys, tmp_path, change):
    manifest_path, manifest, _manifest_sha = _cli_manifest(tmp_path)
    _, payload = _write_approval(
        tmp_path,
        manifest,
        valid_from=datetime.now(timezone.utc) - timedelta(minutes=5),
        valid_until=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    initial = _approval_comment(payload)
    edited = _approval_comment(payload, revision=2)
    reads = {'count': 0}

    def fetch(_comment_id):
        reads['count'] += 1
        if reads['count'] == 1:
            return initial
        if change == 'removed':
            raise repair.ApprovalRecordMismatch('approval comment is missing')
        return edited

    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    monkeypatch.setattr(repair.sweeps, 'migration_epoch', lambda: repair.EPOCH)
    monkeypatch.setattr(repair, 'lever_enabled', lambda _: True)
    monkeypatch.setattr(repair, 'verify_running_revision', lambda: 'a' * 40)
    monkeypatch.setattr(
        repair,
        'authenticated_operator_principal',
        lambda: {'user_id': 'operator-id', 'email': 'operator@example.com'},
    )
    monkeypatch.setattr(repair, 'resolve_approver_member_id', lambda: repair.APPROVER_USER_ID)
    monkeypatch.setattr(repair, 'fetch_approval_comment', fetch)
    monkeypatch.setattr(repair.firestore, 'Client', lambda **_: DB())
    monkeypatch.setattr(repair.rpc_deadline, 'bind_firestore_client', lambda client: client)

    def stop_at_boundary(reconciler, _manifest, _manifest_sha, approval, _approval_sha, *, apply, **_kwargs):
        assert apply is True
        first = reconciler.check_write_boundary(approval)
        second = reconciler.check_write_boundary(approval)
        assert first == 'approval_changed'
        assert second == 'approval_changed'
        assert reads['count'] == 2
        return {'outcomes': {'approval_changed': 1}}

    monkeypatch.setattr(repair, 'run_custody', stop_at_boundary)
    result = repair.main(
        [
            '--migration-epoch',
            '2026-12-05T23:37:00Z',
            '--apply',
            '--custody-manifest',
            str(manifest_path),
            '--approval-comment',
            initial['id'],
        ]
    )
    assert result == 1
    assert json.loads(capsys.readouterr().out)['outcomes'] == {'approval_changed': 1}


def test_option_b_authorized_reenter_valid_binding_preserves_provenance_and_limits_obligations(
    clients, monkeypatch, tmp_path
):
    monkeypatch.setattr(repair, 'lever_enabled', lambda name: name == 'bpp_late_erasure_execute')

    class UnitAuthority:
        def remote(self, operation, *, target):
            return operation()

        def fence(self, _transaction):
            return None

    class UnitContext:
        def __enter__(self):
            return UnitAuthority()

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(repair.legal_holds, 'bounded_destructive_unit', lambda *_args, **_kwargs: UnitContext())
    reconciler, target, source = clients
    row, receipt, receipt_path, artifact = _unproven_receipt_row(target, source, row_id='row-opt-b')
    _, plan = repair.run_custody_plan(reconciler)

    item = plan['rows'][0]
    item['action'] = 'authorized_reenter'
    item['custodian'] = 'omi-privacy-custody'
    item['retention_policy'] = {'policy': 'authorized_erasure'}
    item['obligations'] = ['delete_storage_object', 'delete_receipt']
    item['reenter_authority'] = {
        'schema_version': repair.OPTION_B_SCHEMA,
        'intent_id': row.id,
        'preserve_original_provenance': True,
        'policy_override': {
            'reason': 'David explicitly authorized erasure of pinned generation 42',
            'override_type': 'recording_lane_unproven',
            'authorized_by': 'caller supplied display name is ignored',
        },
        'owner_key': repair.privacy_owner_key(OWNER),
        'owner_id_sha256': repair.digest(OWNER),
        'segment_id': SEGMENT,
        'namespace': NAMESPACE,
        'artifact_id': artifact,
        'approved_generations': [{'uri': URI, 'generation': 42}],
        'follow_on_obligations': ['delete_storage_object', 'delete_receipt'],
    }
    manifest_path = _save_manifest(tmp_path, plan)
    manifest, manifest_sha = repair.read_custody_manifest(manifest_path)
    _, approval_payload = _write_approval(tmp_path, manifest, permitted_actions=['authorized_reenter'])
    approval, approval_sha = _load_approval(approval_payload, manifest, expected_manifest_sha256=manifest_sha)

    deleted_objects = []
    purged_pg = []
    exec_reconciler = _test_reconciler(
        target,
        source,
        NOW,
        delete_object_fn=lambda uid, uri: deleted_objects.append((uid, uri)),
        purge_postgres_fn=lambda ns, uid: purged_pg.append((ns, uid)) or 1,
    )
    monkeypatch.setattr(
        exec_reconciler,
        'at_epoch',
        lambda path, kind, fields: (exec_reconciler.report.read(kind), source.document(path).get())[1],
    )
    summary = repair.run_custody(exec_reconciler, manifest, manifest_sha, approval, approval_sha, apply=True)
    assert summary['outcomes'] == {'authorized_reenter_completed': 1}
    assert deleted_objects == [(OWNER, URI)]
    assert purged_pg == []  # Not listed in follow_on_obligations!
    assert not target.collection(repair.COLLECTION).document(row.id).get().exists
    assert not target.document(receipt_path).get().exists
    assert summary['committed_document_updates'] == 2  # 1 completion ledger + 1 intent delete
    assert summary['execution_writes'] == 2  # 1 storage object delete + 1 receipt delete
    assert summary['execution_ops'] == {'delete_storage_object': 1, 'delete_receipt': 1}

    disp_id = repair.custody_disposition_id(repair.EPOCH, row.id)
    ledger = target.collection(repair.CUSTODY_COLLECTION).document(disp_id).get().to_dict()
    assert ledger['action'] == 'authorized_reenter'
    assert ledger['status'] == 'completed'
    assert ledger['preserve_original_provenance'] is True
    assert ledger['original_provenance'] == {'record_lane_owner': None, 'record_origin': None}
    assert ledger['executed_obligations'] == ['delete_storage_object', 'delete_receipt']


@pytest.mark.parametrize('failure', ['wrong_generation', 'unversioned_uri', 'wrong_segment', 'expired_approval'])
def test_option_b_authorized_reenter_holds_on_unproven_binding_or_expired_approval(
    clients, monkeypatch, tmp_path, failure
):
    monkeypatch.setattr(repair, 'lever_enabled', lambda name: name == 'bpp_late_erasure_execute')
    reconciler, target, source = clients
    uri = 'gs://fixture-bucket/opaque-object' if failure == 'unversioned_uri' else URI
    row, receipt, receipt_path, artifact = _unproven_receipt_row(target, source, row_id='row-opt-b-hold', uri=uri)
    _, plan = repair.run_custody_plan(reconciler)

    item = plan['rows'][0]
    item['action'] = 'authorized_reenter'
    item['custodian'] = 'omi-privacy-custody'
    item['retention_policy'] = {'policy': 'authorized_erasure'}
    item['obligations'] = ['delete_storage_object', 'delete_receipt']
    item['reenter_authority'] = {
        'schema_version': repair.OPTION_B_SCHEMA,
        'intent_id': row.id,
        'preserve_original_provenance': True,
        'policy_override': {
            'reason': 'override',
            'override_type': 'recording_lane_unproven',
            'authorized_by': 'David Zhang',
        },
        'owner_key': repair.privacy_owner_key(OWNER),
        'segment_id': 'different-segment' if failure == 'wrong_segment' else SEGMENT,
        'namespace': NAMESPACE,
        'artifact_id': artifact,
        'approved_generations': [
            (
                {'uri': 'gs://fixture-bucket/opaque-object#99', 'generation': 99}
                if failure in {'wrong_generation', 'unversioned_uri'}
                else {'uri': URI, 'generation': 42}
            )
        ],
        'follow_on_obligations': ['delete_storage_object', 'delete_receipt'],
    }
    manifest_path = _save_manifest(tmp_path, plan)
    manifest, manifest_sha = repair.read_custody_manifest(manifest_path)
    _, approval_payload = _write_approval(tmp_path, manifest, permitted_actions=['authorized_reenter'])
    approval, approval_sha = _load_approval(approval_payload, manifest, expected_manifest_sha256=manifest_sha)

    clock = {'calls': 0}

    def clock_fn():
        clock['calls'] += 1
        if failure == 'expired_approval' and clock['calls'] >= 2:
            return NOW + timedelta(hours=2)
        return NOW

    deleted_objects = []
    exec_reconciler = _test_reconciler(
        target,
        source,
        NOW,
        now_fn=clock_fn,
        delete_object_fn=lambda uid, u: deleted_objects.append((uid, u)),
    )
    monkeypatch.setattr(
        exec_reconciler,
        'at_epoch',
        lambda path, kind, fields: (exec_reconciler.report.read(kind), source.document(path).get())[1],
    )
    summary = repair.run_custody(exec_reconciler, manifest, manifest_sha, approval, approval_sha, apply=True)
    expected = 'approval_expired' if failure == 'expired_approval' else 'binding_unproven'
    assert summary['outcomes'] == {expected: 1}
    assert deleted_objects == []
    assert summary['committed_document_updates'] == 0
    assert summary['execution_writes'] == 0
    assert (
        target.collection(repair.COLLECTION).document(row.id).get().to_dict()['dead_letter_error'] == repair.LANE_CAUSE
    )
    assert target.document(receipt_path).get().to_dict() == receipt


def test_thread_safe_budget_accounting_caps_and_discovery_sentinel(clients, monkeypatch, tmp_path):
    monkeypatch.setattr(repair, 'lever_enabled', lambda name: name == 'bpp_late_erasure_execute')
    # 1. Thread-safe Report accounting under concurrent workers.
    report = repair.Report()
    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(lambda _: (report.read('k', 1), report.wrote(1), report.wrote_execution('obj', 1)), range(200)))
    assert report.total_reads() == 200
    assert report.writes == 200
    assert report.execution_writes == 200

    # 2. Pre-fan-out read/write cap enforcement fails before any reads/writes.
    reconciler, target, source = clients
    _unproven_receipt_row(target, source, row_id='row-cap')
    _, plan = repair.run_custody_plan(reconciler)
    plan['rows'][0]['action'] = 'transfer_custody'
    plan['rows'][0]['custodian'] = 'omi-privacy-custody'
    plan['rows'][0]['retention_policy'] = {'policy': 'retain_7y'}
    manifest_path = _save_manifest(tmp_path, plan)
    manifest, manifest_sha = repair.read_custody_manifest(manifest_path)
    _, approval_payload = _write_approval(tmp_path, manifest)
    approval, approval_sha = _load_approval(approval_payload, manifest, expected_manifest_sha256=manifest_sha)
    with pytest.raises(repair.BudgetExceededError, match='read budget'):
        repair.run_custody(
            _test_reconciler(target, source, NOW),
            manifest,
            manifest_sha,
            approval,
            approval_sha,
            apply=True,
            max_reads=5,
        )
    with pytest.raises(repair.BudgetExceededError, match='write budget'):
        repair.run_custody(
            _test_reconciler(target, source, NOW),
            manifest,
            manifest_sha,
            approval,
            approval_sha,
            apply=True,
            max_writes=1,
        )
    assert target.commits == [] and target.creates == []

    # 3. Discovery cap+1 sentinel is counted and fails closed.
    _explicit_history_row(target, source, row_id='row-cap-2')
    _explicit_history_row(target, source, row_id='row-cap-3')
    monkeypatch.setattr(repair, 'MAX_ROWS', 2)
    sentinel_reconciler = _test_reconciler(target, source, NOW)
    with pytest.raises(ValueError, match='discovery cap exceeded'):
        repair.discover_pre_epoch(sentinel_reconciler)
    assert sentinel_reconciler.report.reads['target_intent'] == 2
    assert sentinel_reconciler.report.reads['discovery_cap_sentinel'] == 1
