"""Held staging inputs: age proxy, retained terminal, approved redrive and warning."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest

from tests.unit.test_timeliness_metrics_are_scraped import SCOPE, FRESH_NEWEST
from tests.unit.test_batch_pipeline_projection_release import rows as projection_rows, store_for, OWNER, TARGET
from prometheus_client import CollectorRegistry

from config.batch_pipeline import scheduler_control_key
from config.refactor_modes import batch_input_expiring_enabled
from database.batch_pipeline_quarantine_recovery import RecoveryStore
from database.batch_pipeline_artifact_missing import ArtifactMissingStore
from database.batch_pipeline_projection_release import ProjectionReleaseStore
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from database.batch_pipeline_projection_protocol import ProjectionBlocked
from scripts import redrive_staging_inputs as cli

# Load shared helpers at collection; their provider/model imports are setup,
# not part of the release operation's per-test CPU budget.
from tests.unit.test_batch_pipeline_projection_release import rows, store_for, OWNER, TARGET
from tests.unit.test_batch_pipeline_quarantine_recovery import setup as setup, row, ledger_row
from tests.unit.test_batch_pipeline_timeliness import _sample, NOW, EPOCH  # pyright: ignore[reportPrivateUsage]

# Resolve shared fixture/provider-model imports at collection, as the fixture's
# own module does. The fast call budget must measure the retained/release checks,
# rather than the first import of another test module's dependencies.
from tests.unit.test_batch_pipeline_projection_release import rows, store_for, OWNER, TARGET
from utils.batch_pipeline.input_retention import STAGING_BUCKET, TERMINAL_SECONDS, WARNING_SECONDS, staged_enqueue
from utils.batch_pipeline.intake import durable_status, get_durable_job_status
from utils.batch_pipeline.metrics import QueueMetrics
from utils.batch_pipeline.scheduler import Scheduler

# session-staging/ is the one prefix the bucket still deletes by age, so only it can reach the day-59 terminal.
SESSION_OBJECT = 'batch-pipeline/batch_pipeline_prod/session-staging/owners/synthetic/unit/audio'
URI = f'gs://{STAGING_BUCKET}/{SESSION_OBJECT}#1'
KEPT_URI = f'gs://{STAGING_BUCKET}/batch-pipeline/batch_pipeline_prod/owners/synthetic/unit/audio/a.enc#1'
ENQUEUED = 1_000_000.0
NOW_TERMINAL = ENQUEUED + TERMINAL_SECONDS
BACKEND = Path(__file__).resolve().parents[2]
BAD_STAGED_CLOCKS = [None, False, True, 0, -1, float('nan'), float('inf'), float('-inf'), '123', {}, []]


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    disabled = logging.root.manager.disable
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.delenv('BATCH_INPUT_EXPIRING_ENABLED', raising=False)
    yield
    logging.disable(disabled)


def seed(setup, leg='gpu'):
    client, store, binding, *_ = setup
    job = row(client)
    job.update(audio_uri=URI, input_age_deleted=True, enqueued_at=ENQUEUED, held_deadline_at=NOW_TERMINAL + 86400)
    if leg == 'assignment':
        job.update(state='committed', recovery_state='held', result={'result_uri': 'gs://synthetic/result'})
        client.rows['batch_pipeline_prod_results', 'bad'] = {
            'segment_id': 'bad',
            'owner_key': job['owner_key'],
            'projection_state': 'quarantine_held',
            'projection': {'state': 'quarantined', 'disposition': 'ambiguous_generation'},
        }
    return client, store, binding


@pytest.mark.parametrize('leg', ['gpu', 'assignment'])
def test_exact_terminal_day_terminal_retains_all_bytes_receipts_and_attempts(setup, leg):
    client, store, _ = seed(setup, leg)
    before = deepcopy(client.rows)
    recovery = RecoveryStore(store)
    assert recovery.expire_held('bad', NOW_TERMINAL - 1) == 'held'
    assert client.rows == before
    assert recovery.expire_held('bad', NOW_TERMINAL) == 'expired'
    job = row(client)
    assert job == {
        **before['batch_pipeline_prod_jobs', 'bad'],
        'state': 'dead',
        'merge_pending': leg == 'gpu',
        'dead_letter_reason': 'input_expiring',
        'input_expiring_at': NOW_TERMINAL,
        'input_expiring_leg': leg,
    }
    assert all(value == client.rows[key] for key, value in before.items() if key[0].endswith(('results', 'artifacts')))
    terminal = deepcopy(client.rows)
    assert recovery.expire_held('bad', NOW_TERMINAL + 1) == 'held'
    assert client.rows == terminal
    assert not setup[3].mock_calls  # no artifact or provider calls


@pytest.mark.parametrize('leg', ['gpu', 'assignment'])
def test_existing_sweep_reaches_both_held_legs_without_nightly_terminal_redrive(setup, monkeypatch, leg):
    from utils.batch_pipeline import held_dead_letter as sweep

    client, store, _ = seed(setup, leg)
    monkeypatch.setattr(sweep, 'input_expiring_candidates', lambda *a, **kw: ([], {}))
    monkeypatch.setattr(sweep, 'held_candidates', lambda *a, **kw: [('bad', deepcopy(row(client)))])
    monkeypatch.setattr(sweep, 'dead_held_candidates', lambda *a, **kw: [])
    monkeypatch.setattr(sweep, 'held_expired_stock', lambda *a: 0)
    assert sweep.HeldDeadLetter(store).tick(NOW_TERMINAL) == {'expired': 1, 'requeued': 0}
    assert row(client)['dead_letter_reason'] == 'input_expiring'
    assert sweep.HeldDeadLetter(store).tick(NOW_TERMINAL + 86400) == {'expired': 0, 'requeued': 0}
    assert row(client)['state'] == 'dead'


@pytest.mark.parametrize('leg', ['gpu', 'assignment'])
def test_terminal_cannot_arm_completed_artifact_cleanup(setup, monkeypatch, leg):
    from utils.batch_pipeline import retention

    client, store, binding = seed(setup, leg)
    assert RecoveryStore(store).expire_held('bad', NOW_TERMINAL) == 'expired'
    monkeypatch.setattr(retention.queries, 'segment_artifacts', lambda *a: [])
    before = deepcopy(client.rows)
    assert not retention.expire_completed_segment(store, binding.owner_id, 'bad', NOW_TERMINAL + 1)
    assert client.rows == before
    assert 'expires_at' not in row(client)


@pytest.mark.parametrize('value', ['off', 'false', '0'])
@pytest.mark.parametrize('leg', ['gpu', 'assignment'])
def test_kill_preserves_existing_held_behavior(setup, monkeypatch, value, leg):
    client, store, _ = seed(setup, leg)
    monkeypatch.setenv('BATCH_INPUT_EXPIRING_ENABLED', value)
    assert not batch_input_expiring_enabled()
    before = deepcopy(client.rows)
    assert RecoveryStore(store).expire_held('bad', NOW_TERMINAL) == 'held'
    assert client.rows == before


@pytest.mark.parametrize(
    'patch',
    [
        {'state': 'record_pending'},
        {'state': 'ready'},
        {'recovery_state': 'running'},
        {'token': 'active'},
        {'lease_until': NOW_TERMINAL + 1},
        {'lease_until': float('nan')},
        {'enqueued_at': False},
        {'enqueued_at': float('nan')},
        {'enqueued_at': None},
        {'audio_uri': 'gs://other/audio'},
        {'stt_route': {'stt_route': 'provider'}},
        {'speech_redrive': {'state': 'prepared'}},
    ],
)
def test_terminal_scope_and_active_intent_fences(setup, patch):
    client, store, _ = seed(setup)
    row(client).update(patch)
    before = deepcopy(client.rows)
    assert RecoveryStore(store).expire_held('bad', NOW_TERMINAL) == 'held'
    assert client.rows == before


@pytest.mark.parametrize('leg', ['gpu', 'assignment'])
@pytest.mark.parametrize('fence', ['privacy', 'ledger'])
def test_terminal_content_and_privacy_fences(setup, leg, fence):
    client, store, binding = seed(setup, leg)
    error = ProjectionBlocked
    if fence == 'privacy':
        client.rows['batch_pipeline_privacy', privacy_owner_key(binding.owner_id)] = {'generation': 1}
        error = BatchPrivacyBlocked
    else:
        ledger_row(client, binding)['job_id'] = 'other'
    before = deepcopy(client.rows)
    with pytest.raises(error):
        RecoveryStore(store).expire_held('bad', NOW_TERMINAL)
    assert client.rows == before


def test_terminal_failed_status_precedes_partial_and_never_poll_redrives(setup, monkeypatch):
    from utils.batch_pipeline import intake

    client, store, binding = seed(setup)
    assert RecoveryStore(store).expire_held('bad', NOW_TERMINAL) == 'expired'
    client.rows['batch_pipeline_prod_intakes', binding.job_id] = {
        'owner_id': binding.owner_id,
        'content_id': binding.content_id,
        'segment_ids': list(binding.segment_ids),
        'lane': 'backfill',
        'total_files': 2,
    }
    before = deepcopy(client.rows)
    status = durable_status(store, binding.owner_id, binding.job_id)
    assert isinstance(status, dict)
    assert status['status'] == 'failed' and status['reason_code'] == 'batch_artifact_missing'
    assert status['failed_segments'] == 1 and status['poll_after_ms'] == 0
    monkeypatch.setattr(intake, 'FirestoreStore', lambda namespace: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda value: value)
    capable = get_durable_job_status(binding.job_id, binding.owner_id, artifact_retry=True)
    legacy = get_durable_job_status(binding.job_id, binding.owner_id)
    assert isinstance(capable, dict) and capable['status'] == 'failed'
    assert isinstance(legacy, dict) and legacy['status'] == 'processing'
    assert client.rows == before
    assert not store.run(lambda tx: Scheduler.redrive_in_transaction(tx, tx.get('jobs', 'bad'), NOW_TERMINAL + 1))
    # Operator-only requeue uses the existing content/privacy/intent transaction, even with the kill off.
    monkeypatch.setenv('BATCH_INPUT_EXPIRING_ENABLED', 'false')
    client.rows['batch_pipeline_prod_control', scheduler_control_key(row(client)['owner_key'])] = {'p2_active': True}
    assert RecoveryStore(store).requeue_quarantined('bad', NOW_TERMINAL + 1)
    assert row(client)['state'] == 'ready'


def test_expiring_gpu_reuses_exact_bundle_client_reupload(setup, monkeypatch):
    from database import batch_pipeline_store
    from tests.unit.test_batch_artifact_missing_reupload import staged

    monkeypatch.setattr(batch_pipeline_store, 'service_frontier', lambda *a, **kw: 0.0)
    client, store, binding = seed(setup)
    RecoveryStore(store).expire_held('bad', NOW_TERMINAL)
    assert row(client)['input_age_deleted'] is True
    repair = ArtifactMissingStore(store)
    assert set(repair.reupload_snapshot(binding.owner_id, binding.content_id)[2]) == {'bad'}
    snapshot = deepcopy(row(client))
    uri = f'gs://{STAGING_BUCKET}/synthetic/replacement#2'
    staged(client, binding, uri)
    good = deepcopy(row(client, 'results', 'good'))
    repair.restore_reupload(binding.owner_id, binding.content_id, {'bad': snapshot}, {'bad': uri}, NOW_TERMINAL + 1)
    assert row(client)['audio_uri'] == uri and row(client)['state'] == 'ready'
    assert 'input_age_deleted' not in row(client)
    assert row(client)['audio_staged_at'] == NOW_TERMINAL + 1
    assert row(client)['enqueued_at'] == ENQUEUED
    row(client).update(state='quarantined', recovery_state='failed_held')
    assert RecoveryStore(store).expire_held('bad', NOW_TERMINAL + 2) == 'held'
    assert row(client, 'results', 'good') == good


@pytest.mark.parametrize('leg', ['gpu', 'assignment'])
def test_fresh_current_object_does_not_expire_on_old_enqueue(setup, leg):
    client, store, _ = seed(setup, leg)
    row(client)['audio_staged_at'] = NOW_TERMINAL
    assert staged_enqueue(row(client)) == NOW_TERMINAL
    assert RecoveryStore(store).expire_held('bad', NOW_TERMINAL) == 'held'
    assert RecoveryStore(store).expire_held('bad', NOW_TERMINAL + TERMINAL_SECONDS) == 'expired'


@pytest.mark.parametrize('stamp', BAD_STAGED_CLOCKS)
def test_bad_restage_clock_falls_back_to_earlier_admission(stamp):
    assert staged_enqueue({'audio_uri': URI, 'enqueued_at': ENQUEUED, 'audio_staged_at': stamp}) == ENQUEUED
    assert staged_enqueue({'audio_uri': URI, 'enqueued_at': 0, 'audio_staged_at': stamp}) is None


@pytest.mark.parametrize('stamp', BAD_STAGED_CLOCKS)
@pytest.mark.parametrize('leg', ['gpu', 'assignment'])
def test_bad_restage_clock_expires_by_admission_at_terminal_day(setup, stamp, leg):
    client, store, _ = seed(setup, leg)
    row(client)['audio_staged_at'] = stamp
    assert RecoveryStore(store).expire_held('bad', NOW_TERMINAL - 1) == 'held'
    assert RecoveryStore(store).expire_held('bad', NOW_TERMINAL) == 'expired'
    assert row(client)['dead_letter_reason'] == 'input_expiring'


@pytest.mark.parametrize('stamp', BAD_STAGED_CLOCKS)
@pytest.mark.parametrize('enqueued', [ENQUEUED, 0, None])
def test_bad_clocks_are_visible_in_the_age_sample_and_exported_count(monkeypatch, stamp, enqueued):
    from utils.batch_pipeline import metrics as metrics_module

    job = {
        'state': 'quarantined',
        'recovery_state': 'held',
        'quarantine_reason': 'worker_failed',
        'audio_uri': URI,
        'input_age_deleted': True,
        'enqueued_at': enqueued,
        'audio_staged_at': stamp,
    }
    sample = _sample(jobs=[job], now=NOW_TERMINAL)
    assert sample['held_oldest']['staged_input'] == (ENQUEUED if enqueued else None)
    assert sample['staged_input_clock_invalid'] == 1
    assert sample['truncated']['staged_input'] is (not bool(enqueued))
    registry = CollectorRegistry()
    metrics = QueueMetrics(registry)
    monkeypatch.setattr(metrics_module, 'timeliness_sample', lambda *a, **kw: sample)
    monkeypatch.setattr(metrics_module, 'lever_enabled', lambda name: False)
    monkeypatch.setattr(metrics_module, 'batch_timeliness_alarm_enabled', lambda: True)
    metrics.refresh_timeliness(cast(Any, SimpleNamespace(client=None, namespace='ns')), NOW_TERMINAL)
    assert registry.get_sample_value('omi_batch_staged_input_clock_invalid_total') == 1
    assert registry.get_sample_value('omi_batch_held_oldest_age_seconds', {'leg': 'staged_input'}) == (
        TERMINAL_SECONDS if enqueued else 0
    )
    assert registry.get_sample_value('omi_batch_timeliness_scan_truncated', {'leg': 'staged_input'}) == (
        0 if enqueued else 1
    )


def test_metric_uses_current_object_and_does_not_mask_older_legacy_input():
    base = {
        'state': 'quarantined',
        'recovery_state': 'held',
        'quarantine_reason': 'worker_failed',
        'audio_uri': URI,
        'input_age_deleted': True,
    }
    assert _sample(jobs=[{**base, 'enqueued_at': 1, 'audio_staged_at': NOW}])['held_oldest']['staged_input'] == NOW
    assert (
        _sample(jobs=[{**base, 'enqueued_at': 1, 'audio_staged_at': NOW}, {**base, 'enqueued_at': 2}])['held_oldest'][
            'staged_input'
        ]
        == 2
    )


def test_terminal_assignment_is_not_automatically_released_but_operator_uses_existing_target_gate(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'true')
    seeded = projection_rows()
    key = ('batch_pipeline_prod_jobs', 'held')
    seeded[key].update(state='dead', dead_letter_reason='input_expiring', input_expiring_leg='assignment')
    client, projection = store_for(seeded)
    release = ProjectionReleaseStore(projection)
    before = deepcopy(client.rows)
    assert not release.release('held', NOW_TERMINAL)
    assert client.rows == before
    client.rows['users', OWNER, 'conversations', TARGET]['discarded'] = True
    assert not release.release('held', NOW_TERMINAL, operator=True)
    assert row(client, sid='held')['state'] == 'dead'
    client.rows['users', OWNER, 'conversations', TARGET]['discarded'] = False
    assert release.release('held', NOW_TERMINAL, operator=True)
    assert row(client, sid='held')['state'] == 'committed'
    assert row(client, 'results', 'held')['projection_state'] == 'pending'


def test_enqueue_proxy_export_is_all_epoch_staging_only_and_excludes_record_pending(monkeypatch):
    from utils.batch_pipeline import metrics as metrics_module

    base = {
        'state': 'quarantined',
        'recovery_state': 'held',
        'quarantine_reason': 'worker_failed',
        'audio_uri': URI,
        'input_age_deleted': True,
    }
    sample = _sample(
        jobs=[
            {**base, 'enqueued_at': 1},
            {**base, 'enqueued_at': 2, 'audio_uri': 'gs://other/audio'},
            {**base, 'enqueued_at': 0},
            {**base, 'enqueued_at': 0.5, 'state': 'record_pending'},
            {**base, 'enqueued_at': 3, 'state': 'committed'},
        ]
    )
    assert sample['held_oldest']['staged_input'] == 1 < EPOCH
    registry = CollectorRegistry()
    metrics = QueueMetrics(registry)
    monkeypatch.setattr(metrics_module, 'timeliness_sample', lambda *a, **kw: sample)
    monkeypatch.setattr(metrics_module, 'lever_enabled', lambda name: False)
    monkeypatch.setattr(metrics_module, 'batch_timeliness_alarm_enabled', lambda: True)
    metrics.refresh_timeliness(cast(Any, SimpleNamespace(client=None, namespace='ns')), NOW)
    assert registry.get_sample_value('omi_batch_held_oldest_age_seconds', {'leg': 'staged_input'}) == NOW - 1
    empty = _sample()
    assert empty['held_oldest']['staged_input'] is None


def test_staging_age_scan_fails_sample_instead_of_publishing_false_zero():
    with pytest.raises(RuntimeError, match='staged input age scan incomplete'):
        _sample(
            jobs=[
                {
                    'state': 'quarantined',
                    'recovery_state': 'held',
                    'quarantine_reason': 'worker_failed',
                    'enqueued_at': index + 1,
                    'audio_uri': 'gs://other/audio',
                    'input_age_deleted': True,
                }
                for index in range(129)
            ]
        )


@pytest.mark.parametrize('queue_hold', ['true', 'false'])
@pytest.mark.parametrize('clock', [None, 'created_at', 'home_transcription_pending_at'])
def test_existing_record_conversation_failure_presentation_at_terminal_day(monkeypatch, queue_hold, clock):
    from utils.conversations import home_step

    monkeypatch.setattr(home_step, 'home_step_projection_enabled', lambda: True)
    monkeypatch.setenv('HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED', queue_hold)
    arrived = datetime.now(timezone.utc) - timedelta(days=29)
    server_clock = {clock: arrived} if clock else {}
    assert home_step.classify(
        {
            'status': 'completed',
            'record_lane_owner': 'batch_sync_v1',
            'finished_at': datetime.now(timezone.utc) - timedelta(days=29),
            **server_clock,
        }
    ) == ('transcribing' if queue_hold == 'true' and clock is None else 'failed')


def test_digest_requires_exact_approval_before_any_writer_and_binds_whole_snapshot(setup, monkeypatch):
    client, store, _ = seed(setup)
    units: list[dict[str, Any]] = [{'id': 'bad', 'leg': 'gpu', 'job': deepcopy(row(client)), 'entry': {}}]
    digest = cli.plan_digest(units, NOW_TERMINAL, 128, None)
    untouched = Mock()
    with pytest.raises(cli.Refused, match='approval_digest_changed'):
        cli.apply_plan(untouched, units, digest, 'wrong', NOW_TERMINAL)
    assert not untouched.mock_calls
    monkeypatch.setattr(cli, 'pinned_audio_exists', lambda *a: True)
    row(client)['attempt'] = 99
    assert cli.apply_plan(store, units, digest, digest, NOW_TERMINAL) == {'refused': 1}
    units[0]['job']['attempt'] = 99
    assert cli.plan_digest(units, NOW_TERMINAL, 128, None) != digest


def test_operator_discovery_is_bounded_oldest_first_and_scopes_warning_age_proxy():
    query = Mock()
    for name in ('where', 'order_by', 'limit', 'start_after'):
        getattr(query, name).return_value = query
    query.stream.return_value = []
    client = Mock()
    client.collection.return_value = query
    assert cli.discover(client, NOW_TERMINAL, 128, {'enqueued_at': 1, 'id': 'private'}) == ([], 0, None)
    query.limit.assert_called_once_with(128)
    assert [c.args for c in query.order_by.call_args_list] == [('enqueued_at',), ('__name__',)]
    assert ('enqueued_at', '<=', NOW_TERMINAL - WARNING_SECONDS) in [c.args for c in query.where.call_args_list]
    with pytest.raises(cli.Refused, match='invalid_page_size'):
        cli.discover(client, NOW_TERMINAL, 129)


@pytest.mark.parametrize('tier', ['ro-prod', 'prod-operator'])
def test_default_dry_run_prints_only_counts_and_digest_without_constructing_writer(monkeypatch, capsys, tier):
    from google.cloud import firestore
    from database import batch_pipeline_store

    monkeypatch.setenv('GCP_AGENT_TIER', tier)
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setattr(firestore, 'Client', lambda **kw: Mock())
    units = [{'id': 'private-id', 'leg': 'gpu', 'job': {'audio_uri': URI}, 'entry': {}}]
    monkeypatch.setattr(cli, 'discover', lambda *a, **_kw: (units, 1, None))
    writer = Mock(side_effect=AssertionError('dry-run constructed a writer'))
    monkeypatch.setattr(batch_pipeline_store, 'FirestoreStore', writer)
    cli.main(['--as-of', '2026-01-01T00:00:00Z'])
    output = capsys.readouterr().out
    result = json.loads(output)
    assert result['firestore_writes'] == 0 and result['selected'] == 1
    assert result['by_leg'] == {'gpu': 1} and len(result['plan_sha256']) == 64
    assert 'private-id' not in output and 'gs://' not in output
    writer.assert_not_called()


def test_warning_rule_threshold_freshness_route_and_pending_period():
    from scripts import alert_backtest as b

    rule = next(
        r
        for r in json.loads((BACKEND / 'charts/monitoring/alert-rules.json').read_text())
        if r['uid'] == 'omi-batch-staged-input-age'
    )
    assert json.loads((BACKEND / 'charts/monitoring/alerts/batch-input-retention.json').read_text()) == [rule]
    assert rule['data'][0]['model']['expr'] == (
        f'max(omi_batch_held_oldest_age_seconds{{{SCOPE},leg="staged_input"}} and ignoring(leg) ' f'{FRESH_NEWEST})'
    )
    for age in (WARNING_SECONDS - 1, WARNING_SECONDS, WARNING_SECONDS + 1):
        assert b.evaluate(rule, {'A': {(): [age]}}) == {(): float(age > WARNING_SECONDS)}
    assert b.evaluate(rule, {'A': {}}) == {}
    assert rule['for'] == '10m' and not rule['isPaused']
    assert rule['labels']['severity'] == 'warning' and rule['labels']['audience'] == 'human'
    assert not rule['notification_settings']['mute_time_intervals']
    assert 'session-staging/' in rule['annotations']['scope']
    assert 'owners/' in rule['annotations']['scope']


@pytest.mark.parametrize('leg', ['gpu', 'assignment'])
@pytest.mark.parametrize(
    'age_days,offset,terminal',
    [
        (29, -1, False),
        (29, 0, False),
        (29, 1, False),
        (51, -1, False),
        (51, 0, False),
        (51, 1, False),
        (59, -1, False),
        (59, 0, True),
        (59, 1, True),
        (60, -1, True),
        (60, 0, True),
        (60, 1, True),
    ],
)
def test_sixty_day_lifecycle_boundaries(setup, leg, age_days, offset, terminal):
    client, store, _ = seed(setup, leg)
    now = ENQUEUED + age_days * 86400 + offset
    before = deepcopy(client.rows)
    assert (RecoveryStore(store).expire_held('bad', now) == 'expired') is terminal
    if terminal:
        assert row(client)['dead_letter_reason'] == 'input_expiring'
    else:
        assert client.rows == before


@pytest.mark.parametrize(
    'age_days,offset,selected',
    [(29, 0, False), (51, -1, False), (51, 0, True), (51, 1, True), (59, 0, True), (60, 0, True)],
)
def test_redrive_selection_uses_current_object_warning_age(age_days, offset, selected):
    as_of = ENQUEUED + 100 * 86400
    job = {
        'segment_id': 'synthetic',
        'state': 'quarantined',
        'quarantine_reason': 'worker_failed',
        'recovery_state': 'held',
        'audio_uri': URI,
        'enqueued_at': ENQUEUED,
        'audio_staged_at': as_of - age_days * 86400 - offset,
    }
    query = Mock()
    for name in ('where', 'order_by', 'limit'):
        getattr(query, name).return_value = query
    query.stream.return_value = [SimpleNamespace(id='synthetic', to_dict=lambda: job)]
    client = Mock()
    client.collection.return_value = query
    query.document.return_value.get.return_value.to_dict.return_value = {}
    units, examined, _ = cli.discover(client, as_of)
    assert len(units) == int(selected)
    assert examined == 1
    assert ('enqueued_at', '<=', as_of - 51 * 86400) in [c.args for c in query.where.call_args_list]


@pytest.mark.parametrize('leg', ['gpu', 'assignment'])
@pytest.mark.parametrize('evidence', ['deleted', 'wrong_generation', 'existing', 'unavailable', 'unpinned'])
def test_redrive_requires_exact_generation_metadata_before_either_writer(monkeypatch, leg, evidence):
    from google.api_core.exceptions import NotFound, Forbidden
    from database.batch_pipeline_quarantine_recovery import RecoveryStore
    from database.batch_pipeline_projection_release import ProjectionReleaseStore

    job = {'state': 'dead', 'dead_letter_reason': 'input_expiring', 'audio_uri': URI}
    if evidence == 'unpinned':
        job['audio_uri'] = URI.split('#')[0]
    units = [{'id': 'synthetic', 'leg': leg, 'job': job, 'entry': {'synthetic': True}}]
    digest = cli.plan_digest(units, NOW_TERMINAL, 128, None)
    storage = Mock()
    blob = storage.bucket.return_value.blob.return_value
    blob.generation = 2 if evidence == 'wrong_generation' else 1
    if evidence == 'deleted':
        blob.reload.side_effect = NotFound('private diagnostic')
    if evidence == 'unavailable':
        blob.reload.side_effect = Forbidden('private diagnostic')
    gpu = Mock(return_value=True)
    assignment = Mock(return_value=True)
    monkeypatch.setattr(RecoveryStore, 'requeue_quarantined', gpu)
    monkeypatch.setattr(ProjectionReleaseStore, 'release', assignment)
    store = Mock()
    result = cli.apply_plan(store, units, digest, digest, NOW_TERMINAL, storage_client=storage)
    if evidence == 'existing':
        assert result == {'requeued': 1}
        if leg == 'gpu':
            gpu.assert_called_once_with('synthetic', NOW_TERMINAL, expected_job=job)
            assignment.assert_not_called()
        else:
            assignment.assert_called_once_with(
                'synthetic', NOW_TERMINAL, operator=True, expected_job=job, expected_entry=units[0]['entry']
            )
            gpu.assert_not_called()
    else:
        assert result == {'skipped_input_unproven': 1}
        gpu.assert_not_called()
        assignment.assert_not_called()
        assert not store.mock_calls
    if evidence == 'unpinned':
        storage.bucket.assert_not_called()
    else:
        storage.bucket.assert_called_once_with(STAGING_BUCKET)
        storage.bucket.return_value.blob.assert_called_once_with(SESSION_OBJECT, generation=1)
        blob.reload.assert_called_once_with(if_generation_match=1, timeout=10, retry=None)
    blob.download_as_bytes.assert_not_called()
    blob.delete.assert_not_called()


def test_unapproved_redrive_never_reads_object_metadata():
    storage = Mock()
    with pytest.raises(cli.Refused, match='approval_digest_changed'):
        cli.apply_plan(Mock(), [], 'approved', 'wrong', NOW_TERMINAL, storage_client=storage)
    assert not storage.mock_calls


def _seed_allowance(setup, state='allowance_held', recovery_state=None):
    from utils.batch_pipeline.scheduler import owner_key

    client, store, binding, *_ = setup
    key = owner_key(binding.owner_id)
    job = row(client)
    for field in ('quarantine_reason', 'recovery_state'):
        job.pop(field, None)
    job.update(
        audio_uri=URI,
        enqueued_at=ENQUEUED,
        state=state,
        merge_pending=state == 'retry',
        available_at=ENQUEUED,
        compute_decision={'outcome': 'held', 'reason': 'allowance_exhausted', 'at': ENQUEUED},
    )
    if state == 'allowance_held':
        job['allowance_held_at'] = ENQUEUED
    if recovery_state is not None:
        # A quarantined unit requeued by the held_expired redrive keeps this marker.
        job['recovery_state'] = recovery_state
    if state == 'allowance_held':
        client.rows['batch_pipeline_prod_allowance_holds', key] = {
            'owner_id': binding.owner_id,
            'held_count': 1,
            'active': True,
            'revision': 1,
        }
    return client, store, binding, key


@pytest.mark.parametrize('recovery_state', [None, 'held', 'failed_held'])
@pytest.mark.parametrize('allowance_state', ['allowance_held', 'retry'])
def test_allowance_staging_input_lifecycle_and_hold_accounting(setup, allowance_state, recovery_state):
    client, store, _, key = _seed_allowance(setup, allowance_state, recovery_state)
    before = deepcopy(client.rows)
    recovery = RecoveryStore(store)
    assert recovery.expire_held('bad', NOW_TERMINAL - 1) == 'held'
    assert client.rows == before
    assert recovery.expire_held('bad', NOW_TERMINAL) == 'expired'
    expired = row(client)
    assert expired['state'] == 'dead'
    assert expired['merge_pending'] is False
    assert expired['dead_letter_reason'] == 'input_expiring'
    assert expired['input_expiring_leg'] == 'allowance'
    assert expired['input_expiring_at'] == NOW_TERMINAL
    if allowance_state == 'allowance_held':
        hold = client.rows['batch_pipeline_prod_allowance_holds', key]
        assert hold['held_count'] == 0 and hold['active'] is False
    assert row(client)['enqueued_at'] == ENQUEUED
    assert not setup[3].mock_calls


@pytest.mark.parametrize('allowance_state', ['allowance_held', 'retry'])
def test_allowance_input_expiry_respects_fences_and_fresh_restage(setup, allowance_state):
    client, store, binding, _ = _seed_allowance(setup, allowance_state)
    recovery = RecoveryStore(store)
    row(client)['audio_staged_at'] = NOW_TERMINAL
    before = deepcopy(client.rows)
    assert recovery.expire_held('bad', NOW_TERMINAL) == 'held'
    assert client.rows == before

    row(client)['audio_staged_at'] = ENQUEUED
    client.rows['batch_pipeline_prod_results', 'bad'] = {'segment_id': 'bad', 'projection_state': 'pending'}
    assert recovery.expire_held('bad', NOW_TERMINAL) == 'held'
    client.rows.pop(('batch_pipeline_prod_results', 'bad'))

    client.rows['batch_pipeline_privacy', privacy_owner_key(binding.owner_id)] = {'generation': 1}
    with pytest.raises(BatchPrivacyBlocked):
        recovery.expire_held('bad', NOW_TERMINAL)


@pytest.mark.parametrize('recovery_state', [None, 'held'])
@pytest.mark.parametrize('allowance_state', ['allowance_held', 'retry'])
def test_allowance_recovery_enforces_entitlement_privacy_generation_and_fences(
    setup, monkeypatch, allowance_state, recovery_state
):
    from database import batch_pipeline_store

    monkeypatch.setattr(batch_pipeline_store, 'service_frontier', lambda *a, **kw: 0.0)
    client, store, binding, key = _seed_allowance(setup, allowance_state, recovery_state)
    snapshot = deepcopy(row(client))
    units = [{'id': 'bad', 'leg': 'allowance', 'job': snapshot, 'entry': {}}]
    digest = cli.plan_digest(units, NOW_TERMINAL, 128, None, scope='allowance')
    storage = Mock()
    blob = storage.bucket.return_value.blob.return_value
    blob.generation = 1

    # Unentitled operator release must refuse and preserve both job and allowance hold counter.
    assert cli.apply_plan(
        store, units, digest, digest, NOW_TERMINAL, storage_client=storage, entitlement_check=lambda _uid: False
    ) == {'refused': 1}
    assert row(client) == snapshot

    # Privacy-blocked owner must fail closed even when entitled.
    client.rows['batch_pipeline_privacy', privacy_owner_key(binding.owner_id)] = {'generation': 1}
    assert cli.apply_plan(
        store, units, digest, digest, NOW_TERMINAL, storage_client=storage, entitlement_check=lambda _uid: True
    ) == {'refused': 1}
    client.rows.pop(('batch_pipeline_privacy', privacy_owner_key(binding.owner_id)))

    # Entitled pre-expiry recovery with matching GCS generation promotes cleanly to ready and decrements hold_count.
    assert cli.apply_plan(
        store, units, digest, digest, NOW_TERMINAL, storage_client=storage, entitlement_check=lambda _uid: True
    ) == {'requeued': 1}
    released = row(client)
    assert released['state'] == 'ready' and released['compute_decision'] == {'outcome': 'unattempted'}
    assert released['merge_pending'] is True
    if allowance_state == 'allowance_held':
        hold = client.rows['batch_pipeline_prod_allowance_holds', key]
        assert hold['held_count'] == 0 and hold['active'] is False


def test_allowance_dead_terminal_redrive_and_discovery(setup, monkeypatch):
    from database import batch_pipeline_store

    monkeypatch.setattr(batch_pipeline_store, 'service_frontier', lambda *a, **kw: 0.0)
    client, store, binding, _ = _seed_allowance(setup, 'allowance_held')
    assert RecoveryStore(store).expire_held('bad', NOW_TERMINAL) == 'expired'
    client.rows['batch_pipeline_prod_intakes', binding.job_id] = {
        'owner_id': binding.owner_id,
        'content_id': binding.content_id,
        'segment_ids': list(binding.segment_ids),
        'lane': 'backfill',
        'total_files': 2,
    }
    status = durable_status(store, binding.owner_id, binding.job_id)
    assert (
        isinstance(status, dict) and status['status'] == 'failed' and status['reason_code'] == 'batch_artifact_missing'
    )
    assert not store.run(lambda tx: Scheduler.redrive_in_transaction(tx, tx.get('jobs', 'bad'), NOW_TERMINAL + 1))

    snapshot = deepcopy(row(client))
    units = [{'id': 'bad', 'leg': 'allowance', 'job': snapshot, 'entry': {}}]
    digest = cli.plan_digest(units, NOW_TERMINAL + 1, 128, None, scope='allowance')
    storage = Mock()
    storage.bucket.return_value.blob.return_value.generation = 1
    assert cli.apply_plan(
        store, units, digest, digest, NOW_TERMINAL + 1, storage_client=storage, entitlement_check=lambda _uid: True
    ) == {'requeued': 1}
    assert row(client)['state'] == 'ready'
    assert 'dead_letter_reason' not in row(client)
    assert 'input_expiring_leg' not in row(client)


def test_allowance_redrive_discovery_is_bounded_and_selects_held_retry_and_dead():
    from scripts.redrive_staging_inputs import _discover_allowance as _unused  # noqa: F401

    as_of = ENQUEUED + 100 * 86400
    rows = [
        SimpleNamespace(
            id='held-1',
            to_dict=lambda: {
                'segment_id': 'held-1',
                'state': 'allowance_held',
                'audio_uri': URI,
                'enqueued_at': ENQUEUED,
                'audio_staged_at': as_of - 51 * 86400,
            },
        ),
        SimpleNamespace(
            id='retry-1',
            to_dict=lambda: {
                'segment_id': 'retry-1',
                'state': 'retry',
                'compute_decision': {'outcome': 'held', 'reason': 'allowance_exhausted'},
                'audio_uri': URI,
                'enqueued_at': ENQUEUED,
            },
        ),
        SimpleNamespace(
            id='dead-1',
            to_dict=lambda: {
                'segment_id': 'dead-1',
                'state': 'dead',
                'dead_letter_reason': 'input_expiring',
                'input_expiring_leg': 'allowance',
                'audio_uri': URI,
                'enqueued_at': ENQUEUED,
            },
        ),
    ]
    call_idx = {'i': 0}

    class FakeQuery:
        def where(self, *a):
            return self

        def order_by(self, *a):
            return self

        def start_after(self, *a):
            return self

        def limit(self, n):
            return self

        def document(self, sid):
            return SimpleNamespace(id=sid, get=lambda **kw: SimpleNamespace(to_dict=lambda: {}))

        def stream(self, **kw):
            idx = call_idx['i']
            call_idx['i'] += 1
            return [rows[idx]] if idx < len(rows) else []

    client = SimpleNamespace(collection=lambda name: FakeQuery())
    units, examined, cursor = cli.discover(client, as_of, 128, scope='allowance')
    assert [u['id'] for u in units] == ['held-1', 'retry-1', 'dead-1']
    assert [u['leg'] for u in units] == ['allowance', 'allowance', 'allowance']
    assert examined == 3 and cursor is None


def test_held_input_leg_preserves_provider_routed_assignment_holds_while_excluding_gpu_and_allowance():
    from utils.batch_pipeline.input_retention import held_input_leg

    provider_route = {'stt_route': 'provider'}
    assert held_input_leg({'state': 'committed', 'recovery_state': 'held', 'stt_route': provider_route}) == 'assignment'
    assert (
        held_input_leg(
            {
                'state': 'quarantined',
                'quarantine_reason': 'worker_failed',
                'recovery_state': 'held',
                'stt_route': provider_route,
            }
        )
        is None
    )
    assert held_input_leg({'state': 'allowance_held', 'stt_route': provider_route}) is None
    assert (
        held_input_leg(
            {
                'state': 'retry',
                'compute_decision': {'outcome': 'held', 'reason': 'allowance_exhausted'},
                'stt_route': provider_route,
            }
        )
        is None
    )


@pytest.mark.parametrize('recovery_state', ['held', 'failed_held', 'cancelled'])
def test_held_input_leg_classifies_requeued_quarantine_units_by_their_allowance_hold(recovery_state):
    # requeue_quarantined keeps recovery_state; a later allowance park must keep
    # the age alert, terminal and operator release (review F1 on #26512).
    from utils.batch_pipeline.input_retention import held_input_leg

    exhausted = {'outcome': 'held', 'reason': 'allowance_exhausted'}
    parked = {'state': 'allowance_held', 'recovery_state': recovery_state, 'compute_decision': exhausted}
    retry = {'state': 'retry', 'recovery_state': recovery_state, 'compute_decision': exhausted}
    assert held_input_leg(parked) == 'allowance'
    assert held_input_leg(retry) == 'allowance'
    assert held_input_leg({**parked, 'stt_route': {'stt_route': 'provider'}}) is None
    assert held_input_leg({**parked, 'result': {'words': 1}}) is None
    assert held_input_leg({**retry, 'compute_decision': {'outcome': 'held', 'reason': 'budget'}}) is None
    # A requeued unit that is ready, not held, is in no held leg.
    assert held_input_leg({**retry, 'state': 'ready'}) is None


def test_allowance_redrive_discovery_paginates_per_stream_cursors_without_duplicate_reads():
    as_of = ENQUEUED + 100 * 86400
    docs_by_id = {
        'held-a': {
            'segment_id': 'held-a',
            'state': 'allowance_held',
            'audio_uri': URI,
            'enqueued_at': ENQUEUED - 5,
        },
        'held-b': {
            'segment_id': 'held-b',
            'state': 'allowance_held',
            'audio_uri': URI,
            'enqueued_at': ENQUEUED - 4,
        },
        'retry-a': {
            'segment_id': 'retry-a',
            'state': 'retry',
            'compute_decision': {'outcome': 'held', 'reason': 'allowance_exhausted'},
            'audio_uri': URI,
            'enqueued_at': ENQUEUED - 3,
        },
        'retry-b': {
            'segment_id': 'retry-b',
            'state': 'retry',
            'compute_decision': {'outcome': 'held', 'reason': 'allowance_exhausted'},
            'audio_uri': URI,
            'enqueued_at': ENQUEUED - 2,
        },
        'dead-a': {
            'segment_id': 'dead-a',
            'state': 'dead',
            'dead_letter_reason': 'input_expiring',
            'input_expiring_leg': 'allowance',
            'audio_uri': URI,
            'enqueued_at': ENQUEUED - 1,
        },
        'dead-gpu': {
            'segment_id': 'dead-gpu',
            'state': 'dead',
            'dead_letter_reason': 'input_expiring',
            'input_expiring_leg': 'gpu',
            'audio_uri': URI,
            'enqueued_at': ENQUEUED - 1,
        },
    }

    def _get_field(doc, field):
        cur = doc
        for part in field.split('.'):
            cur = cur.get(part) if isinstance(cur, dict) else None
        return cur

    class CursorQuery:
        def __init__(self, filters=(), orders=(), after=None, count=None):
            self.filters, self.orders, self.after, self.count = filters, orders, after, count

        def where(self, field, op, value):
            return CursorQuery(self.filters + ((field, op, value),), self.orders, self.after, self.count)

        def order_by(self, field):
            return CursorQuery(self.filters, self.orders + (field,), self.after, self.count)

        def start_after(self, cursor):
            return CursorQuery(self.filters, self.orders, cursor, self.count)

        def limit(self, count):
            return CursorQuery(self.filters, self.orders, self.after, count)

        def document(self, sid):
            return SimpleNamespace(id=sid, get=lambda **kw: SimpleNamespace(to_dict=lambda: {}))

        def stream(self, **kw):
            assert self.orders == ('enqueued_at', '__name__')
            matched = []
            for sid, job in docs_by_id.items():
                if any(
                    (_get_field(job, f) != v if op == '==' else _get_field(job, f) > v) for f, op, v in self.filters
                ):
                    continue
                if self.after is not None:
                    after_key = (self.after['enqueued_at'], self.after['__name__'].id)
                    if (job['enqueued_at'], sid) <= after_key:
                        continue
                matched.append((sid, job))
            matched.sort(key=lambda pair: (pair[1]['enqueued_at'], pair[0]))
            return [
                SimpleNamespace(id=sid, to_dict=lambda job=job: deepcopy(job)) for sid, job in matched[: self.count]
            ]

    client = SimpleNamespace(collection=lambda _name: CursorQuery())
    all_ids = []
    p1_units, p1_examined, c1 = cli.discover(client, as_of, limit=2, scope='allowance')
    assert [u['id'] for u in p1_units] == ['held-a', 'held-b']
    assert p1_examined == 2
    assert c1 == {
        'scope': 'allowance',
        'streams': {'held': {'enqueued_at': ENQUEUED - 4, 'id': 'held-b'}},
    }
    all_ids.extend(u['id'] for u in p1_units)

    p2_units, p2_examined, c2 = cli.discover(client, as_of, limit=2, cursor=c1, scope='allowance')
    assert [u['id'] for u in p2_units] == ['retry-a', 'retry-b']
    assert p2_examined == 2
    assert c2 == {
        'scope': 'allowance',
        'streams': {'held': 'done', 'retry': {'enqueued_at': ENQUEUED - 2, 'id': 'retry-b'}},
    }
    all_ids.extend(u['id'] for u in p2_units)

    p3_units, p3_examined, c3 = cli.discover(client, as_of, limit=2, cursor=c2, scope='allowance')
    assert [u['id'] for u in p3_units] == ['dead-a']
    assert p3_examined == 1 and c3 is None
    all_ids.extend(u['id'] for u in p3_units)
    assert all_ids == ['held-a', 'held-b', 'retry-a', 'retry-b', 'dead-a']


def test_entitled_for_allowance_release_passes_support_credit_and_fails_closed(monkeypatch):
    from config import support_credit as credit_cfg
    from database import _client as db_client
    from database.batch_pipeline_quarantine_recovery import _entitled_for_allowance_release
    from utils import stt_cap_dispatch as cap

    credit_payload = {'grant-1': {'seconds': 600, 'granted_at': 100, 'expires_at': 9999}}
    users_doc = Mock(
        get=Mock(
            return_value=SimpleNamespace(exists=True, to_dict=lambda: {'support_transcription_credit': credit_payload})
        )
    )
    users_coll = Mock(document=Mock(return_value=users_doc))
    fake_db = Mock(collection=Mock(return_value=users_coll))
    monkeypatch.setattr(credit_cfg, 'enabled', lambda: True)
    monkeypatch.setattr(db_client, 'get_data_plane_firestore_client', lambda: fake_db)

    seen_calls = []

    def fake_funded(owner_id, *, lane=None, support_credit=None):
        seen_calls.append((owner_id, lane, support_credit))
        return SimpleNamespace(managed=True, reason='support_credit')

    monkeypatch.setattr(cap, 'funded_allowance', fake_funded)
    assert _entitled_for_allowance_release('owner-1') is True
    assert seen_calls == [('owner-1', 'batch', credit_payload)]

    # Transient reason still fails closed even when managed looks truthy.
    monkeypatch.setattr(
        cap, 'funded_allowance', lambda *a, **kw: SimpleNamespace(managed=True, reason='allowance_unavailable')
    )
    assert _entitled_for_allowance_release('owner-1') is False

    # Disabled support credit skips user doc read and forwards None.
    fake_db.collection.reset_mock()
    seen_calls.clear()
    monkeypatch.setattr(credit_cfg, 'enabled', lambda: False)
    monkeypatch.setattr(cap, 'funded_allowance', fake_funded)
    assert _entitled_for_allowance_release('owner-2') is True
    fake_db.collection.assert_not_called()
    assert seen_calls == [('owner-2', 'batch', None)]


def test_redrive_main_passes_explicit_scope_through(monkeypatch, capsys):
    from google.cloud import firestore

    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setattr(firestore, 'Client', lambda **kw: object())

    discover_calls = []

    def fake_discover(client, as_of, limit=128, cursor=None, *, scope='held'):
        discover_calls.append((limit, cursor, scope))
        return [], 0, None

    monkeypatch.setattr(cli, 'discover', fake_discover)
    cli.main(['--as-of', '2026-11-01T00:00:00Z'])
    cli.main(['--as-of', '2026-11-01T00:00:00Z', '--scope', 'allowance'])
    capsys.readouterr()
    assert discover_calls == [(128, None, 'held'), (128, None, 'allowance')]


@pytest.mark.parametrize('audio_uri,expect_deleted', [(URI, True), (KEPT_URI, False)])
def test_projection_session_persist_stamps_input_age_deleted_only_for_session_staging(
    monkeypatch, audio_uri, expect_deleted
):
    from dataclasses import asdict
    from google.cloud import firestore
    from database import batch_pipeline_queue_flow as flow
    from database.batch_pipeline_projection_session import ProjectionSession
    from database.sync_ledger import sync_content_ledger_ref
    from tests.unit.test_batch_pipeline_projection_release import BINDING
    from utils.batch_pipeline.scheduler import owner_key

    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-source-secret')
    result_payload = {'segment_id': 'held', 'result_uri': 'gs://synthetic/result', 'outcome': 'speech'}
    seeded = rows()
    seeded[('batch_pipeline_prod_jobs', 'held')] = {
        'segment_id': 'held',
        'owner_id': OWNER,
        'owner_key': owner_key(OWNER),
        'state': 'committed',
        'audio_uri': audio_uri,
        'enqueued_at': ENQUEUED,
        'capture_at': ENQUEUED,
        'projection_binding': asdict(BINDING),
        'result': result_payload,
    }
    seeded[('batch_pipeline_prod_results', 'held')] = {
        'segment_id': 'held',
        'owner_key': owner_key(OWNER),
        'projection_state': 'pending',
        'protocol_version': 1,
        'committed_at': ENQUEUED + 10,
        'capture_at': ENQUEUED,
        'previous_segment_id': None,
        'result': result_payload,
    }
    seeded[('batch_pipeline_prod_owners', owner_key(OWNER))] = {}
    client, store = store_for(seeded)
    ledger_ref = sync_content_ledger_ref(client, OWNER, BINDING.content_id)
    client.rows[ledger_ref.path] = {
        'status': 'processing',
        'job_id': BINDING.job_id,
        'dispatch_protocol': 'batch_v1',
        'batch_pipeline': {
            'protocol_version': 1,
            'namespace': 'batch_pipeline_prod',
            'segment_ids': list(BINDING.segment_ids),
        },
    }

    staged_targets = []
    real_stage_job = flow.stage_job
    monkeypatch.setattr(
        flow,
        'stage_job',
        lambda tx, old, new: (staged_targets.append(deepcopy(new)), real_stage_job(tx, old, new)),
    )

    @firestore.transactional
    def commit(transaction):
        session = ProjectionSession(store, 'held', BINDING, NOW_TERMINAL - 86400)
        session.prepare(transaction)
        session.persist(transaction, quarantined=True)

    commit(client.transaction())
    persisted = client.rows[('batch_pipeline_prod_jobs', 'held')]
    assert persisted['recovery_state'] == 'held'
    assert ('input_age_deleted' in persisted) is expect_deleted
    if expect_deleted:
        assert persisted['input_age_deleted'] is True
        assert staged_targets and staged_targets[-1].get('input_age_deleted') is True
    else:
        assert staged_targets and 'input_age_deleted' not in staged_targets[-1]
