"""Repair read diagnostics must remain bounded across the private child pipe."""

from contextlib import nullcontext
import io
import json
from unittest.mock import Mock

import pytest

from config import record_seal_repair as config
from database import batch_pipeline_store, raw_live_routes
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from scripts.repair_record_audio_seals import read_job_ids
from tests.unit.test_record_seal_cluster_repair import FakeProcess, proof
from tests.unit.test_record_seal_nojob import source, SCOPE, SERVER
from tests.unit.test_record_seal_repair import JOB_PATH, PATH, cli, source as pending
from utils.batch_pipeline import artifact_policy, live, record_seal_profile, record_seal_repair, record_seal_sweeper
from utils.batch_pipeline import record_seal_cluster_repair as cluster
from utils.other import local_storage, storage


@pytest.mark.parametrize(
    'operation,error,expected',
    [
        ('authorize', OSError('private-path'), 'OSError'),
        ('list_audio_chunks', TimeoutError('speaker audio listing budget exhausted'), 'inventory_limit'),
        ('list_audio_chunks', TimeoutError('private-path'), 'TimeoutError'),
        ('list_audio_chunks', ValueError('regional raw-live media digest mismatch'), 'regional_metadata_mismatch'),
        ('key_for_owner', RuntimeError('private-path'), 'other'),
    ],
)
def test_inventory_failure_keeps_seal_closed(source, proof, monkeypatch, operation, error, expected):
    store, client, artifacts = source
    monkeypatch.setattr(config, 'enabled', lambda: True)
    monkeypatch.setattr(config, 'require_runtime', lambda: None)
    monkeypatch.setattr(config, 'server_flags', lambda: SERVER)
    monkeypatch.setattr(cluster, 'silent_dependencies', nullcontext)
    monkeypatch.setattr(batch_pipeline_store, 'FirestoreStore', lambda _: store)
    monkeypatch.setattr(record_seal_sweeper, 'read_producer_pod_proof', proof)
    monkeypatch.setattr(local_storage, 'create_storage_client', object)
    monkeypatch.setattr(artifact_policy, 'artifacts_for', lambda *a, **kw: artifacts)
    # A newly identified listing failure must never acquire partial-finish authority.
    monkeypatch.setattr(cluster.partial_config, 'enabled', lambda: isinstance(error, ValueError))
    finish = Mock()
    monkeypatch.setattr(cluster, 'finish_partial', finish)
    target = record_seal_repair if operation == 'list_audio_chunks' else artifacts
    monkeypatch.setattr(target, operation, Mock(side_effect=error))
    result = cluster.row_main({'path': SCOPE[0], 'mode': 'apply', 'seconds': 240})
    if isinstance(error, ValueError):
        assert result['disposition'] == 'proof_refused'
        assert result['proof_reason'] == 'other'
    else:
        assert result['disposition'] == 'read_error'
    finish.assert_not_called()
    assert result['decode_status'] == 'not_reached'
    assert result['stage'] == 'list'
    assert result['read_operation'] == operation
    assert result['read_error_class'] == expected
    assert 'private-path' not in json.dumps(result)
    assert all(not tx.updates and not tx.sets for tx in client.transactions)


@pytest.mark.parametrize(
    'disposition,operation,kind,emit',
    [
        ('read_error', 'list_audio_chunks', 'NotFound', True),
        ('read_error', 'private-path', 'NotFound', False),
        ('read_error', 'authorize', 'private-path', False),
        ('proof_refused', 'list_audio_chunks', 'regional_scope_mismatch', True),
        ('proof_refused', 'decode_source', 'checksum_mismatch', True),
        ('proof_refused', 'list_audio_chunks', 'checksum_mismatch', False),
        ('proof_refused', 'list_audio_chunks', 'private-path', False),
        ('sealed', 'authorize', 'DeadlineExceeded', False),
    ],
)
def test_repair_read_failure_allowlist(disposition, operation, kind, emit):
    process = FakeProcess([0], 0)
    fields = {'read_operation': operation, 'read_error_class': kind}
    status = 'failed' if operation == 'decode_source' else 'private-path'
    process.stdout = io.BytesIO(json.dumps({'disposition': disposition, 'decode_status': status, **fields}).encode())
    events = []
    cluster.coordinate(
        [('private-path', 100)],
        workers=1,
        row_seconds=1,
        run_seconds=1,
        mode='apply',
        launch=lambda *_: process,
        progress=events.append,
    )
    assert events[0]['disposition'] == disposition
    assert events[0].get('decode_status') == ('failed' if operation == 'decode_source' else None)
    assert {k: events[0][k] for k in fields if k in events[0]} == (fields if emit else {})
    assert 'private-path' not in json.dumps(events)


def observed_plan(pending, client):
    store, db, artifacts = pending
    args = store, ['pending'], client, artifacts
    baseline = record_seal_repair.plan_seals(*args)
    counts = record_seal_profile.ProofCounts()
    plan = record_seal_repair.plan_seals(*args, proof_counts=counts)
    assert plan == baseline  # Includes the digest, proof reasons and overlap diagnostics.
    assert all(not tx.updates and not tx.sets for tx in db.transactions)
    return plan['entries'][0], counts.summary(plan)


@pytest.mark.parametrize('scope_ok,kind', [(False, 'regional_scope_mismatch'), (True, 'regional_metadata_mismatch')])
def test_regional_listing_refusals_before_decode(pending, monkeypatch, scope_ok, kind):
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', 'regional')
    monkeypatch.setattr(record_seal_repair, 'list_audio_chunks', storage.list_audio_chunks)
    receipt = {
        'bucket': 'regional',
        'path': 'raw-live/synthetic/record/private-path' if scope_ok else 'raw-live/synthetic/elsewhere/private-path',
        'generation': 1,
        'sha256': 'private-receipt',
    }
    monkeypatch.setattr(raw_live_routes, 'committed_receipts', Mock(return_value=[receipt]))
    client = Mock()
    bucket = client.bucket.return_value
    bucket.name, bucket.client = 'primary', client
    bucket.list_blobs.return_value = []
    bucket.blob.return_value.metadata = {'sha256': 'different'}
    entry, summary = observed_plan(pending, client)
    assert (entry['disposition'], entry['proof_reason']) == ('proof_refused', 'other')
    assert summary == {
        'proof_reasons': {'other': 1},
        'decode': {'not_reached': 1, 'returned': 0, 'failed': 0},
        'read_failures': [{'read_operation': 'list_audio_chunks', 'read_error_class': kind, 'count': 1}],
    }
    bucket.blob.return_value.download_as_bytes.assert_not_called()


@pytest.mark.parametrize(
    'path,raw,kind,reason',
    [
        ('chunks/synthetic/record/100.bin', bytes(64000), None, None),
        ('chunks/synthetic/record/100.bin', bytes(32000), None, 'tail_lagging'),
        ('raw-live/synthetic/record/media', bytes(32), 'checksum_mismatch', 'decode_or_checksum'),
        ('chunks/synthetic/record/100.enc', bytes(2), 'invalid_encrypted_frame', 'decode_or_checksum'),
        ('chunks/synthetic/record/100.enc', (28).to_bytes(4, 'big') + bytes(28), 'InvalidTag', None),
    ],
)
def test_decode_outcome_tracks_actual_call(pending, monkeypatch, path, raw, kind, reason):
    chunk = dict(path=path, generation=1, timestamp=100, metageneration=1, size=len(raw), metadata={})
    monkeypatch.setattr(record_seal_repair, 'list_audio_chunks', Mock(return_value=[chunk]))
    monkeypatch.setattr(record_seal_repair, 'retained_record_units', live.retained_record_units)
    client = Mock()
    client.bucket.return_value.blob.return_value.download_as_bytes.return_value = raw
    entry, summary = observed_plan(pending, client)
    assert entry['disposition'] == ('proof_refused' if reason else 'read_error' if kind else 'eligible')
    assert entry.get('proof_reason') == reason
    assert summary['decode'] == {'not_reached': 0, 'returned': int(not kind), 'failed': int(bool(kind))}
    assert summary['read_failures'] == (
        [{'read_operation': 'decode_source', 'read_error_class': kind, 'count': 1}] if kind else []
    )


@pytest.mark.parametrize(
    'operation,error,kind,disposition',
    [
        ('authorize', BatchPrivacyBlocked('private-path'), 'BatchPrivacyBlocked', 'privacy_refused'),
        ('key_for_owner', KeyError('private-key'), 'KeyError', 'proof_refused'),
        ('key_for_owner', PermissionError('private-key'), 'PermissionError', 'read_error'),
    ],
)
def test_predecode_failure_keeps_decision(pending, monkeypatch, operation, error, kind, disposition):
    monkeypatch.setattr(pending[2], operation, Mock(side_effect=error))
    entry, summary = observed_plan(pending, object())
    assert entry['disposition'] == disposition
    assert summary['decode']['not_reached'] == 1
    assert summary['read_failures'] == [{'read_operation': operation, 'read_error_class': kind, 'count': 1}]


def test_private_diagnostic_cli_counts_jobs_and_discards_unknown_details(pending, cli, monkeypatch, capsys):
    _, db, artifacts = pending
    private = 'private-owner/path?key=private-key'
    error = type('PrivateProviderName', (RuntimeError,), {})(private)
    for job_id in ('pending', 'second'):
        db.rows[('batch_pipeline_prod_jobs', job_id)] = dict(db.rows[JOB_PATH])
    monkeypatch.setattr(record_seal_repair, 'list_audio_chunks', Mock(side_effect=error))
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(cli.sys, 'argv', ['repair', '--ids-file', 'private.json', '--diagnostics'])
    cli.read_job_ids.return_value = ['pending', 'second', 'absent']
    cli.get_firestore_client.return_value = db
    cli.FirestoreStore.side_effect = batch_pipeline_store.FirestoreStore
    cli.artifacts_for.return_value = artifacts
    cli.plan_seals.side_effect = record_seal_repair.plan_seals
    cli.plan_summary.side_effect = record_seal_repair.plan_summary
    cli.main()
    captured = capsys.readouterr()
    assert not captured.err
    assert all(token not in captured.out for token in ('private', 'PrivateProviderName', 'synthetic', 'second'))
    report = json.loads(captured.out)
    assert report['apply'] is False
    assert report['dispositions'] == {'read_error': 2, 'unavailable': 1}
    assert report['diagnostics'] == {
        'proof_reasons': {},
        'decode': {'not_reached': 3, 'returned': 0, 'failed': 0},
        'read_failures': [{'read_operation': 'list_audio_chunks', 'read_error_class': 'other', 'count': 2}],
    }
    cli.apply_seals.assert_not_called()
    assert all(not tx.updates and not tx.sets for tx in db.transactions)


def test_exact_diagnostics_split_distinct_recordings_without_changing_plan(pending, cli, monkeypatch, capsys, tmp_path):
    _, db, artifacts = pending
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    cli.read_job_ids.side_effect = read_job_ids
    cli.get_firestore_client.return_value = db
    cli.FirestoreStore.side_effect = batch_pipeline_store.FirestoreStore
    cli.artifacts_for.return_value = artifacts
    cli.plan_seals.side_effect = record_seal_repair.plan_seals
    cli.plan_summary.side_effect = record_seal_repair.plan_summary
    ids, cohort = tmp_path / 'private-jobs', tmp_path / 'private-cohort'
    jobs = ['old', 'primary', 'retry', 'second-owner', 'third-owner', 'fourth-owner']
    ids.write_text(json.dumps(jobs[::-1]))
    cohort.write_text(json.dumps(['/'.join(PATH)] + [f'users/private/conversations/{i}' for i in range(117)]))
    for job_id in jobs:
        # The skipped first entry must not shift diagnostics. Two jobs share
        # a recording, and four owners share the same conversation ID.
        owner = 'synthetic' if job_id in jobs[:3] else job_id
        db.rows[('users', owner, 'conversations', 'record')] = dict(db.rows[PATH])
        db.rows[('batch_pipeline_prod_jobs', job_id)] = dict(
            db.rows[JOB_PATH], owner_id=owner, state='dead' if job_id == 'old' else 'record_pending'
        )

    def authorize(item):
        if item.owner_id == 'fourth-owner':
            raise BatchPrivacyBlocked('private-exception')

    artifacts.authorize.side_effect = authorize

    def listing(owner, *args, **kwargs):
        if owner == 'third-owner':
            raise PermissionError('private-exception')
        raise KeyError('private-exception')

    monkeypatch.setattr(record_seal_repair, 'list_audio_chunks', listing)
    args = ['repair', '--diagnostics', '--ids-file', str(ids)]

    def run(extra):
        monkeypatch.setattr(cli.sys, 'argv', args + extra)
        cli.main()
        captured = capsys.readouterr()
        assert not captured.err
        assert all(token not in captured.out for token in ('synthetic', 'private', '-owner'))
        return json.loads(captured.out)

    baseline = run([])
    original_plan = cli.plan_summary.call_args.args[0]
    reads = len(db.transactions)
    report = run(['--cohort-file', str(cohort)])
    assert cli.plan_summary.call_args.args[0] == original_plan
    assert baseline.pop('plan_sha256') == original_plan['plan_sha256']
    assert 'plan_sha256' not in report
    assert len(db.transactions) == 2 * reads
    assert report['diagnostics'].pop('exact_recordings') == {
        'scan_outcome': 'complete',
        'scanned': {'inside': 1, 'outside': 3},
        'affected': {'inside': 1, 'outside': 3},
        'failures': [
            {'operation': 'authorize', 'category': 'BatchPrivacyBlocked', 'inside': 0, 'outside': 1},
            {'operation': 'list_audio_chunks', 'category': 'KeyError', 'inside': 1, 'outside': 1},
            {'operation': 'list_audio_chunks', 'category': 'PermissionError', 'inside': 0, 'outside': 1},
        ],
    }
    assert report == baseline
    ids.write_text(json.dumps(jobs + ['missing']))
    assert run(['--cohort-file', str(cohort)])['diagnostics']['exact_recordings'] == {'scan_outcome': 'incomplete'}
    cli.apply_seals.assert_not_called()
    assert all(not tx.updates and not tx.sets for tx in db.transactions)


@pytest.mark.parametrize('extra', [[], ['--apply', '--approve-plan-sha256', 'digest']])
def test_exact_cohort_is_diagnostics_only(cli, extra, monkeypatch, capsys):
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    monkeypatch.setattr(cli.sys, 'argv', ['repair', '--ids-file', 'ids', '--cohort-file', 'private', *extra])
    with pytest.raises(SystemExit):
        cli.main()
    assert '--cohort-file requires --diagnostics' in capsys.readouterr().err
    cli.get_firestore_client.assert_not_called()
    cli.apply_seals.assert_not_called()


@pytest.mark.parametrize('contents', [None, 'private-bad-json', '[]', json.dumps(['users/u/conversations/c'] * 118)])
def test_exact_cohort_unavailable_stops_before_cloud_access(cli, tmp_path, monkeypatch, capsys, contents):
    path = tmp_path / 'private-cohort'
    if contents is not None:
        path.write_text(contents)
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    monkeypatch.setattr(cli.sys, 'argv', ['repair', '--ids-file', 'ids', '--diagnostics', '--cohort-file', str(path)])
    with pytest.raises(SystemExit) as error:
        cli.main()
    captured = capsys.readouterr()
    assert error.value.code == 2 and 'cohort membership unavailable' in captured.err
    assert not captured.out and 'private-cohort' not in captured.err and 'private-bad-json' not in captured.err
    cli.get_firestore_client.assert_not_called()
    cli.apply_seals.assert_not_called()
