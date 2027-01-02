"""Operator guards: no inventory writes, no unreviewed rollout, owned resumes only."""

from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import pinecone_partition_state as state
from scripts import migrate_pinecone_partitions as cli
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore


@pytest.fixture
def args(tmp_path, monkeypatch):
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    return cli.parse_args(['--index', cli.DEV_INDEX, '--uid', 'owner', '--output-dir', str(tmp_path)])


@pytest.fixture
def key():
    return state.PartitionKey(cli.DEV_INDEX, 'ns1', 'owner')


def route(key, mode='copying', **changes):
    return replace(
        state.Route(mode, key.family, key.family, key.partition_namespace, 0, 0, 'owned-token', 0, False, 0),
        **changes,
    )


def test_inventory_does_not_register_missing_owner(args, key, monkeypatch):
    db = StrictFirestore()
    monkeypatch.setattr(state, 'get_route', Mock(side_effect=AssertionError('serving registration invoked')))
    result = cli.process_key(args, key, db, None)
    assert result['status'] == 'inventory'
    assert result['registered'] is False
    assert db.rows == {}


@pytest.fixture
def receipts(args, tmp_path, monkeypatch):
    def artifact(name, content):
        path = tmp_path / name
        cli.atomic_json(path, content)
        return {'path': name, 'sha256': sha256(path.read_bytes()).hexdigest()}

    evidence = artifact('evidence.json', {'unit_test_fixture': True})
    inventory = artifact('inventory.json', {'writer_names': sorted(cli.CORE_WRITERS)})
    commit = 'a' * 40
    fleet = {
        'schema_version': 1,
        'index_name': 'memories-backend',
        'implementation_commit': commit,
        'reviewed_by': 'unit-test-reviewer',
        'reviewed_at': datetime.now(timezone.utc).isoformat(),
        'writer_inventory_complete': True,
        'writer_inventory_artifact': inventory,
        'writers': [
            {
                'name': name,
                'source_sha': commit,
                'image': 'unit-test@sha256:' + 'b' * 64,
                'implementation_present': True,
                'runtime_verified': True,
                'evidence': evidence,
            }
            for name in cli.CORE_WRITERS
        ],
    }
    proof = {
        'schema_version': 1,
        'status': 'GO',
        'implementation_commit': commit,
        'families_verified': sorted(state.FAMILIES),
        'real_user_path_verified': True,
        'cleanup_verified': True,
        'repeats': 3,
        'artifacts': [evidence],
        'allowed_production_test_uids': ['owner'],
        'stage': 'production_pilot',
        'index_name': 'memories-backend',
    }
    args.apply = True
    args.index = 'memories-backend'
    args.fleet_receipt = tmp_path / 'fleet.json'
    args.test_user_proof = tmp_path / 'proof.json'

    def persist():
        cli.atomic_json(args.fleet_receipt, fleet)
        cli.atomic_json(args.test_user_proof, proof)

    persist()
    monkeypatch.setattr(cli, '_running_operator_commit', lambda: fleet['implementation_commit'])
    return fleet, proof, persist


def test_production_apply_requires_receipts(args):
    args.apply, args.index = True, 'memories-backend'
    with pytest.raises(cli.OperatorGateError, match='requires reviewed'):
        cli.production_gate(args, ['owner'])


def test_production_receipt_passes_exact_reviewed_scope(args, receipts):
    result = cli.production_gate(args, ['owner'])
    assert result['implementation_commit'] == 'a' * 40
    assert result['fleet_receipt_sha256'] == sha256(args.fleet_receipt.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    'change',
    ['mutable_image', 'missing_writer', 'wrong_commit', 'missing_family', 'not_production_pilot', 'stale_review'],
)
def test_production_evidence_failures_refuse_apply(args, receipts, change):
    fleet, proof, persist = receipts
    if change == 'mutable_image':
        fleet['writers'][0]['image'] = 'mutable:main'
    elif change == 'missing_writer':
        fleet['writers'].pop()
    elif change == 'wrong_commit':
        proof['implementation_commit'] = 'c' * 40
    elif change == 'missing_family':
        proof['families_verified'].pop()
    elif change == 'not_production_pilot':
        proof['stage'] = 'development'
    elif change == 'stale_review':
        fleet['reviewed_at'] = '2020-01-01T00:00:00Z'
    persist()
    with pytest.raises(cli.OperatorGateError):
        cli.production_gate(args, ['owner'])


def test_reviewed_fleet_may_reuse_earlier_pilot_proof(args, receipts):
    fleet, proof, persist = receipts
    fleet['implementation_commit'] = 'c' * 40
    fleet['pilot_proof_commit'] = 'a' * 40
    persist()
    result = cli.production_gate(args, ['owner'])
    assert result['implementation_commit'] == 'c' * 40
    assert result['pilot_proof_commit'] == 'a' * 40


@pytest.mark.parametrize('pilot_commit', ['d' * 40, 'A' * 40, 'a' * 39, '', None])
def test_pilot_proof_commit_must_match_proof(args, receipts, pilot_commit):
    fleet, proof, persist = receipts
    fleet['implementation_commit'] = 'c' * 40
    fleet['pilot_proof_commit'] = pilot_commit
    persist()
    with pytest.raises(cli.OperatorGateError):
        cli.production_gate(args, ['owner'])


@pytest.mark.parametrize('running', ['c' * 40, ''])
def test_running_operator_commit_must_equal_reviewed_commit(args, receipts, monkeypatch, running):
    monkeypatch.setattr(cli, '_running_operator_commit', lambda: running)
    with pytest.raises(cli.OperatorGateError, match='running operator must be a clean checkout'):
        cli.production_gate(args, ['owner'])


def test_running_operator_commit_requires_clean_checkout(tmp_path):
    def git(*argv):
        return subprocess.run(['git', *argv], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    assert cli._running_operator_commit(tmp_path) == ''
    git('init', '-q')
    (tmp_path / 'op.py').write_text('x = 1\n')
    git('add', 'op.py')
    git('-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-qm', 'op')
    assert cli._running_operator_commit(tmp_path) == git('rev-parse', 'HEAD')
    (tmp_path / 'op.py').write_text('x = 2\n')
    assert cli._running_operator_commit(tmp_path) == ''
    git('checkout', '-q', 'op.py')
    (tmp_path / 'shadow.py').write_text('')
    assert cli._running_operator_commit(tmp_path) == ''


@pytest.mark.parametrize('pilot', [True, False])
def test_proof_must_name_target_index(args, receipts, pilot):
    fleet, proof, persist = receipts
    proof['index_name'] = 'other-index'
    persist()
    args.pilot = pilot
    with pytest.raises(cli.OperatorGateError, match='target index'):
        cli.production_gate(args, ['owner'])


def test_tampered_evidence_refuses_apply(args, receipts):
    (args.output_dir / 'evidence.json').write_text('{"changed":true}')
    with pytest.raises(cli.OperatorGateError, match='hash'):
        cli.production_gate(args, ['owner'])


def test_pilot_cannot_include_unapproved_owner(args, receipts):
    args.pilot = True
    with pytest.raises(cli.OperatorGateError, match='explicitly identified'):
        cli.production_gate(args, ['different-owner'])


@pytest.mark.parametrize('pending,uncertain', [(1, 0), (0, 1), (1, 1)])
def test_unsettled_provider_operations_never_retry(args, key, monkeypatch, pending, uncertain):
    args.apply = True
    monkeypatch.setattr(
        state, 'get_route', lambda *a, **kw: route(key, pending_count=pending, uncertain_count=uncertain)
    )
    factory = Mock(side_effect=AssertionError('migration must not start'))
    monkeypatch.setattr(cli, 'BoundedMigration', factory)
    assert cli.process_key(args, key, None, None)['status'] == 'blocked_unsettled_operations'
    factory.assert_not_called()


@pytest.mark.parametrize('resume,journal_token', [(False, 'owned-token'), (True, None), (True, 'foreign-token')])
def test_copying_requires_explicit_resume_and_matching_journal(args, key, monkeypatch, resume, journal_token):
    args.apply, args.resume = True, resume
    monkeypatch.setattr(state, 'get_route', lambda *a, **kw: route(key))
    if journal_token:
        cli.atomic_json(
            args.output_dir / 'owners' / f'{key.document_id}.json',
            {'key': asdict(key), 'rollback': False, 'migration_token': journal_token},
        )
    assert cli.process_key(args, key, None, None)['status'] == 'blocked_foreign_or_unowned_migration'


class SweepDB:
    """Only models the operator's bounded single-field discovery calls."""

    def __init__(self, keys_by_mode):
        self.keys_by_mode = keys_by_mode
        self.filters = []

    def collection(self, name):
        assert name == state.COLLECTION
        return self

    def where(self, *, filter):
        assert filter.field_path == 'mode'
        self.mode = filter.value
        self.filters.append(self.mode)
        return self

    def limit(self, value):
        self.bound = value
        return self

    def stream(self):
        return iter(
            [
                SimpleNamespace(id=key.document_id, to_dict=lambda key=key: asdict(key))
                for key in self.keys_by_mode.get(self.mode, [])[: self.bound]
            ]
        )


def test_sweep_resume_discovers_owned_copy_and_completes_cas(args, key, monkeypatch):
    args.uid, args.sweep, args.resume, args.apply = None, True, True, True
    db = SweepDB({'copying': [key]})
    keys, inventory = cli.select_keys(args, db)
    assert {item.uid for item in keys} == {key.uid}
    assert {item.family for item in keys} == state.FAMILIES
    assert db.filters == ['copying', 'legacy']
    assert inventory['scan_complete']
    cli.atomic_json(
        args.output_dir / 'owners' / f'{key.document_id}.json',
        {'key': asdict(key), 'rollback': False, 'migration_token': 'owned-token'},
    )
    monkeypatch.setattr(state, 'get_route', lambda *a, **kw: route(key))
    args.dimension = 3072
    receipt = {'revision': 11, 'records': 3}
    qualify = Mock(return_value=receipt)
    monkeypatch.setattr(cli, 'BoundedMigration', lambda *a, **kw: SimpleNamespace(qualify=qualify))
    cutover = Mock(return_value=route(key, mode='partitioned'))
    monkeypatch.setattr(state, 'cutover', cutover)
    result = cli.process_key(args, key, db, None)
    assert result['status'] == 'complete'
    qualify.assert_called_once_with('owned-token', dimension=3072, rollback=False)
    cutover.assert_called_once_with(key, 'owned-token', 11, receipt, firestore_client=db)
    journal = json.loads((args.output_dir / 'owners' / f'{key.document_id}.json').read_text())
    assert journal['status'] == 'complete'


def test_sweep_owner_limit_and_document_limit_are_reported(args, key):
    args.uid, args.sweep, args.resume = None, True, True
    args.max_owners = 1
    other = state.PartitionKey(cli.DEV_INDEX, 'ns1', 'other')
    db = SweepDB({'copying': [key], 'legacy': [other]})
    keys, inventory = cli.select_keys(args, db)
    assert {item.uid for item in keys} == {key.uid}
    assert {item.family for item in keys} == state.FAMILIES
    assert inventory['deferred_owners_in_scan'] == 1
    assert not inventory['scan_complete']
    args.max_route_docs = 1
    db = SweepDB({'copying': [key], 'legacy': [other]})
    _, inventory = cli.select_keys(args, db)
    assert db.filters == ['copying']
    assert not inventory['scan_complete']


@pytest.mark.parametrize('selected', [None, ['ns2'], ['ns2', 'ns_tchunks']])
def test_sweep_discovers_owner_once_and_expands_selected_families(args, key, selected):
    args.uid, args.sweep, args.family = None, True, selected
    # Only ns1 has a durable row; old vectors can still exist in all other families.
    other_family = state.PartitionKey(cli.DEV_INDEX, 'ns3', key.uid)
    foreign_index = state.PartitionKey('unrelated-index', 'ns1', 'unrelated-owner')
    db = SweepDB({'legacy': [key, other_family, foreign_index]})
    keys, inventory = cli.select_keys(args, db)
    expected_families = set(selected or state.FAMILIES)
    assert {(item.uid, item.family) for item in keys} == {(key.uid, family) for family in expected_families}
    assert len(keys) == len(expected_families)
    assert inventory['owners'] == 1
    assert inventory['route_documents_scanned'] == 3
    assert inventory['scan_complete']


def test_budget_refuses_before_durable_write_admission(args, key, monkeypatch):
    transport = cli.BudgetTransport('unit-test.pinecone.io', 'unit-test-key', args)
    try:
        transport.requests = args.max_provider_requests
        parent_write = Mock(side_effect=AssertionError('durable admission invoked'))
        monkeypatch.setattr(cli.OwnerMigration, '_write', parent_write)
        migration = cli.BoundedMigration(key, transport, firestore_client=None)
        with pytest.raises(cli.BudgetExceeded):
            migration._write('owned-token', 'vectors/upsert', key.family, ['id'], vectors=[])
        parent_write.assert_not_called()
    finally:
        transport.client.close()


@pytest.fixture
def stop_args(tmp_path, monkeypatch):
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    stop = tmp_path / 'STOP'
    return (
        cli.parse_args(
            ['--index', cli.DEV_INDEX, '--uid', 'owner', '--output-dir', str(tmp_path), '--stop-file', str(stop)]
        ),
        stop,
    )


def test_stop_file_refuses_before_durable_write_admission(stop_args, key, monkeypatch):
    args, stop = stop_args
    transport = cli.BudgetTransport('unit-test.pinecone.io', 'unit-test-key', args)
    try:
        parent_write = Mock(side_effect=AssertionError('durable admission invoked'))
        monkeypatch.setattr(cli.OwnerMigration, '_write', parent_write)
        migration = cli.BoundedMigration(key, transport, firestore_client=None)
        stop.touch()
        with pytest.raises(cli.BudgetExceeded, match='stop requested'):
            migration._write('owned-token', 'vectors/upsert', key.family, ['id'], vectors=[])
        parent_write.assert_not_called()
    finally:
        transport.client.close()


def test_stop_file_stops_reads_but_never_a_write_inside_its_admission(stop_args, monkeypatch):
    args, stop = stop_args
    transport = cli.BudgetTransport('unit-test.pinecone.io', 'unit-test-key', args)
    try:
        monkeypatch.setattr(cli.PartitionTransport, 'call', lambda self, path, payload: ({}, {}))
        assert transport.call('query', {'namespace': 'ns1'}) == ({}, {})
        stop.touch()
        with pytest.raises(cli.BudgetExceeded, match='stop requested'):
            transport.call('query', {'namespace': 'ns1'})
        # The write was admitted before the stop appeared: its own request must still go out and settle.
        for path in sorted(cli.WRITE_PATHS):
            assert transport.call(path, {'namespace': 'ns1', 'ids': ['a']}) == ({}, {})
    finally:
        transport.client.close()


def test_qualification_script_direct_execution_reaches_safety_gate(tmp_path):
    script = Path(cli.__file__).with_name('qualify_pinecone_partitions.py')
    env = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
    env.update(PINECONE_INDEX_NAME='memories-backend', FIRESTORE_EMULATOR_HOST='127.0.0.1:1')
    result = subprocess.run(
        [sys.executable, str(script), str(tmp_path / 'unused-proof.json')],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert 'This qualification permits only a dev index and loopback Firestore emulator' in result.stderr
    assert 'ModuleNotFoundError' not in result.stderr
    assert not (tmp_path / 'unused-proof.json').exists()


# --- SCA-8262 audit/recovery of routes the new-owner probe placed --------------------------------

AFTER_CUTOFF = datetime(2026, 12, 17, 9, tzinfo=timezone.utc)
BEFORE_CUTOFF = datetime(2026, 11, 1, tzinfo=timezone.utc)


@pytest.fixture
def audit_args(tmp_path, monkeypatch):
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.delenv('PINECONE_NEW_OWNER_CUTOFF_ISO', raising=False)
    monkeypatch.setattr(state, '_reset_unwritten_partitioned_route', state._reset_unwritten_partitioned_route.to_wrap)
    return cli.parse_args(['--index', cli.DEV_INDEX, '--audit-auto-partitioned', '--output-dir', str(tmp_path)])


@pytest.mark.parametrize('extra', [['--rollback'], ['--pilot'], ['--resume'], ['--since', '2026-12-17T08:30:00']])
def test_audit_refuses_migration_flags_and_naive_since(tmp_path, monkeypatch, extra):
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    with pytest.raises(SystemExit):
        cli.parse_args(['--index', cli.DEV_INDEX, '--audit-auto-partitioned', '--output-dir', str(tmp_path), *extra])


def auto_route(key, *, revision=0, **extra):
    row = {
        'schema_version': 1,
        'index_name': key.index_name,
        'family': key.family,
        'uid': key.uid,
        'mode': 'partitioned',
        'primary_namespace': key.partition_namespace,
        'revision': revision,
        'pending': {},
        'latest_write_lsn': 0,
        'unknown_freshness': True,
        'uncertain_count': 0,
    }
    row.update(extra)
    return row


class PartitionedScanDB:
    def __init__(self, rows):
        self.rows = rows  # (key, row, create_time)
        self.filters = []

    def collection(self, name):
        assert name == state.COLLECTION
        return self

    def where(self, *, filter):
        self.filters.append((filter.field_path, filter.value))
        return self

    def limit(self, value):
        self.bound = value
        return self

    def stream(self):
        return iter(
            SimpleNamespace(id=key.document_id, to_dict=lambda row=row: row, create_time=created)
            for key, row, created in self.rows[: self.bound]
        )


def test_audit_selects_only_probe_placed_routes(audit_args):
    since = audit_args.since_at
    stamped = state.PartitionKey(cli.DEV_INDEX, 'ns2', 'stamped')
    unstamped_new = state.PartitionKey(cli.DEV_INDEX, 'ns4', 'unstamped-new')
    unstamped_old = state.PartitionKey(cli.DEV_INDEX, 'ns2', 'migrated-long-ago')
    operator = state.PartitionKey(cli.DEV_INDEX, 'ns2', 'operator-cutover-today')
    foreign = state.PartitionKey('other-index', 'ns2', 'foreign')
    db = PartitionedScanDB(
        [
            (stamped, auto_route(stamped, registration_source='new_owner_probe'), since - timedelta(days=1)),
            (unstamped_new, auto_route(unstamped_new), since + timedelta(minutes=5)),
            (unstamped_old, auto_route(unstamped_old), since - timedelta(days=30)),
            (operator, auto_route(operator, last_receipt_id='receipt-1'), since + timedelta(minutes=5)),
            (foreign, auto_route(foreign, registration_source='new_owner_probe'), since),
        ]
    )
    candidates, inventory = cli.select_auto_partitioned(audit_args, db)
    assert db.filters == [('mode', 'partitioned')]
    assert [key for key, _ in candidates] == [stamped, unstamped_new]
    assert inventory == {'route_documents_scanned': 5, 'scan_complete': True}
    audit_args.max_route_docs = 2
    _, inventory = cli.select_auto_partitioned(audit_args, PartitionedScanDB(db.rows))
    assert inventory['scan_complete'] is False


class FakeShared:
    def __init__(self, holds):
        self.holds, self.requests = holds, 0

    def holds_vectors(self, key):
        self.requests += 1
        return self.holds


def audit_db(key, created_at, **route_extra):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    db = StrictFirestore()
    db.rows[(state.COLLECTION, key.document_id)] = auto_route(key, **route_extra)
    db.rows[('users', key.uid)] = {'created_at': created_at}
    return db


@pytest.mark.parametrize(
    'created_at, holds, revision, apply, status, mode_after',
    [
        (AFTER_CUTOFF, False, 0, True, 'keep', 'partitioned'),
        (AFTER_CUTOFF, True, 0, False, 'reset_eligible', 'partitioned'),  # dry run writes nothing
        (AFTER_CUTOFF, True, 0, True, 'reset', 'legacy'),
        (AFTER_CUTOFF, None, 0, True, 'reset', 'legacy'),  # unproven shared copy
        (BEFORE_CUTOFF, False, 0, True, 'reset', 'legacy'),  # dormant owner
        (BEFORE_CUTOFF, True, 3, True, 'rollback_required', 'partitioned'),  # written: never reset
        (AFTER_CUTOFF, True, 3, True, 'rollback_required', 'partitioned'),
    ],
)
def test_audit_classifies_and_resets_only_never_written_routes(
    audit_args, created_at, holds, revision, apply, status, mode_after
):
    key = state.PartitionKey(cli.DEV_INDEX, 'ns2', 'owner')
    db = audit_db(key, created_at, revision=revision)
    audit_args.apply = apply
    result = cli.audit_auto_partitioned_key(audit_args, key, None, db, FakeShared(holds))
    assert result['status'] == status
    assert result['shared_namespace_holds_vectors'] is holds
    assert db.rows[(state.COLLECTION, key.document_id)]['mode'] == mode_after


def test_audit_reset_races_with_a_write_and_refuses(audit_args, monkeypatch):
    key = state.PartitionKey(cli.DEV_INDEX, 'ns2', 'owner')
    db = audit_db(key, BEFORE_CUTOFF)
    audit_args.apply = True
    real_reset = state.reset_unwritten_partitioned_route

    def write_lands_first(key, *, firestore_client):
        row = db.rows[(state.COLLECTION, key.document_id)]
        row['revision'] = 2  # a writer admitted and finished between audit read and reset
        return real_reset(key, firestore_client=firestore_client)

    monkeypatch.setattr(state, 'reset_unwritten_partitioned_route', write_lands_first)
    result = cli.audit_auto_partitioned_key(audit_args, key, None, db, FakeShared(True))
    assert result['status'] == 'rollback_required'
    assert db.rows[(state.COLLECTION, key.document_id)]['mode'] == 'partitioned'


def test_audit_main_writes_a_receipt_and_needs_the_provider_key(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.delenv('PINECONE_API_KEY', raising=False)
    monkeypatch.setattr(cli, 'get_data_plane_firestore_client', lambda: PartitionedScanDB([]))
    code = cli.main(['--index', cli.DEV_INDEX, '--audit-auto-partitioned', '--output-dir', str(tmp_path)])
    assert code == 2
    (receipt,) = tmp_path.glob('run-*.json')
    report = json.loads(receipt.read_text())
    assert (report['mode'], report['status'], report['apply']) == ('audit_auto_partitioned', 'STOPPED', False)
    assert report['inventory']['scan_complete'] is True
