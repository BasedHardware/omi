from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from database import llm_usage
from database.batch_pipeline_projection import BATCH_PARTIAL_STATUS, ProjectionBlocked
from database.batch_pipeline_projection_usage import commit_usage, service_recovery
from tests.unit.test_cap_hold_batch_debit import UID, projection
from utils.sync.stage import collection_name

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc).timestamp()


@pytest.fixture
def batch(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BATCH_SERVICE_RECOVERY_WAIVER', 'on')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')
    return projection(None)


def piece(store, sid, seconds, **job):
    store.client.rows['batch_pipeline_dev_jobs', sid] = job
    store.client.rows['batch_pipeline_dev_results', sid] = {
        'projection': {'state': 'ready', 'speech_seconds': seconds, 'persisted_at': NOW - 1},
    }


@pytest.mark.parametrize('field', ['language_unparked_at', 'empty_asr_unparked_at', 'held_requeued_at'])
def test_pending_server_recovery_keeps_gross_speech(batch, field):
    store, binding = batch
    piece(store, 'seg', 30, **{field: NOW - 10})
    result = store.prepare_accounting(binding, NOW)
    assert result['billing_delta'] == 0
    assert result['updates']['speech_seconds'].value == 30
    assert 'transcription_seconds' not in result['updates']
    assert result['seconds'] == 30


@pytest.mark.parametrize(
    'job',
    [
        {'allowance_held_at': NOW - 1},
        {'journal_generation': 1},
        {'idle_backlog': {'period': '2026-11'}},
    ],
)
def test_owner_funded_holds_and_imports_keep_their_terms(batch, job):
    store, binding = batch
    piece(store, 'seg', 30, service_recovery=True, **job)
    assert store.prepare_accounting(binding, NOW)['billing_delta'] == 30


def test_requested_import_preserves_charge_and_original_hour(batch):
    store, binding = batch
    piece(store, 'seg', 30, release='manual', legacy_usage_period='2026-10', service_recovery=True)
    result = store.prepare_accounting(binding, NOW)
    assert result['billing_delta'] == 30
    assert result['billing_hours']['2026-10-31-23']['transcription_seconds'].value == 30


def test_exhausted_allowance_preserves_charge_and_admission_hour(batch):
    store, binding = batch
    piece(store, 'seg', 30, last_policy_hold={'reason': 'allowance_exhausted'}, held_requeued_at=NOW - 10)
    store.client.rows['batch_pipeline_dev_intakes', 'bp_job']['usage_period'] = '2026-11'
    result = store.prepare_accounting(binding, NOW)
    assert result['billing_delta'] == 30
    assert result['billing_hours']['2026-11-30-23']['transcription_seconds'].value == 30


def test_offline_and_device_metadata_leave_ordinary_siblings_billable(batch):
    store, binding = batch
    piece(store, 'first', 20, capture_at=NOW - 86400, device_id='a', fresh_capture=False)
    piece(store, 'second', 10, capture_at=NOW + 86400, device_id='b', fresh_capture=True)
    piece(store, 'recovered', 15, language_unparked_at=NOW - 10)
    result = store.prepare_accounting(replace(binding, segment_ids=('first', 'second', 'recovered')), NOW)
    assert result['billing_delta'] == 30
    assert result['basis']['exempt'] == ['recovered']


def test_cap_period_and_age_are_not_waivers(batch):
    store, binding = batch
    piece(store, 'seg', 30, service_recovery=True)
    store.client.rows['batch_pipeline_dev_intakes', 'bp_job']['usage_period'] = '2026-11'
    a = store.prepare_accounting(binding, NOW)
    assert (a['hour'], a['billing_delta']) == ('2026-11-30-23', 30)
    assert not service_recovery(
        {'enqueued_at': NOW - 1e6, 'fresh_capture': False}, {'recovered_release': True, 'recovery_version': 1}
    )


def test_mixed_months_round_only_billable_siblings(batch):
    store, binding = batch
    piece(store, 'seg', 20.8, legacy_usage_period='2026-10', recovery_state='recovered')
    piece(store, 'later', 3.4, legacy_usage_period='2026-11')
    a = store.prepare_accounting(replace(binding, segment_ids=('seg', 'later')), NOW)
    assert a['billing_delta'] == 3
    assert 'transcription_seconds' not in a['billing_hours']['2026-10-31-23']
    assert a['billing_hours']['2026-11-30-23']['transcription_seconds'].value == 3


def test_free_fraction_does_not_consume_next_paid_second_or_repeat(batch):
    store, binding = batch
    piece(store, 'seg', 0.8, service_recovery=True)
    piece(store, 'ordinary', 0.7)
    binding = replace(binding, segment_ids=('seg', 'ordinary'))
    ledger = store.client.rows.setdefault(('users', UID, collection_name('sync_content_ledger'), 'content'), {})
    ledger.update(status='processing', job_id=binding.job_id)
    a = store.prepare_accounting(binding, NOW, held=True)
    assert a['billing_delta'] == 0 and a['seconds'] == 1.5
    # A later plan increment may cross a whole second without new gross
    # seconds. Attribute that cost only once, in the first partial.
    (shadow,) = [v for k, v in a['updates'].items() if k.startswith('shadow_')]
    assert shadow['features']['transcription']['funding']['omi']['quantity_attributed_seconds'].value == 1
    tx = Mock()
    commit_usage(store.client, tx, Mock(), ledger, binding, a, 1.5, NOW, Mock())
    ledger.update(tx.update.call_args.args[1], status=BATCH_PARTIAL_STATUS)
    assert ledger['allowance_billed_seconds'] == 0
    # Replay after a change to a job. The committed decision on each segment wins.
    piece(store, 'seg', 0.8)
    piece(store, 'ordinary', 0.7, service_recovery=True)
    piece(store, 'last', 0.4)
    binding = replace(binding, segment_ids=(*binding.segment_ids, 'last'))
    b = store.prepare_accounting(binding, NOW + 1)
    assert b['billing_delta'] == 1 and 'speech_seconds' not in b['updates']
    assert not any(k.startswith('shadow_') for k in b['updates'])
    assert b['basis']['exempt'] == ['seg']
    commit_usage(store.client, tx, Mock(), ledger, binding, b, 1.9, NOW + 1, Mock())
    assert tx.update.call_args.args[1]['allowance_billed_seconds'] == 1
    with pytest.raises(ProjectionBlocked, match='basis changed'):
        commit_usage(
            store.client, tx, Mock(), {**ledger, 'usage_allowance_basis': {}}, binding, b, 1.9, NOW + 1, Mock()
        )
    ledger.update(tx.update.call_args.args[1], status='completed')
    assert store.prepare_accounting(binding, NOW + 2)['billing_hours'] == {}


def test_pre_rollout_partial_never_reverses_old_debit(batch):
    store, binding = batch
    piece(store, 'seg', 10, service_recovery=True)
    piece(store, 'new', 5, service_recovery=True)
    piece(store, 'ordinary', 3)
    store.client.rows['batch_pipeline_dev_results', 'ordinary']['projection']['persisted_at'] = NOW + 1
    store.client.rows['batch_pipeline_dev_results', 'new']['projection']['persisted_at'] = NOW + 1
    store.client.rows['users', UID, collection_name('sync_content_ledger'), 'content'] = dict(
        status=BATCH_PARTIAL_STATUS,
        usage_committed_seconds=10,
        usage_committed_at=datetime.fromtimestamp(NOW, timezone.utc),
    )
    a = store.prepare_accounting(replace(binding, segment_ids=('seg', 'new', 'ordinary')), NOW + 2)
    assert a['billing_delta'] == 3 and a['basis']['exempt'] == ['new']
    store.client.rows['batch_pipeline_dev_results', 'new']['projection']['persisted_at'] = NOW - 1
    fallback = store.prepare_accounting(replace(binding, segment_ids=('seg', 'new', 'ordinary')), NOW + 2)
    assert fallback['billing_delta'] == 8 and fallback['basis'] is None


def test_no_wire_field_or_client_time_can_mark_service_recovery():
    from utils.batch_pipeline.contracts import WorkItem, WorkResult

    for typ in (WorkItem, WorkResult):
        assert {
            'attempt',
            'compute_repeated',
            'allowance_waited',
            'service_recovery',
            'language_unparked_at',
            'held_requeued_at',
            'recovery_state',
        }.isdisjoint(typ.__dataclass_fields__)
    assert not service_recovery({'service_recovery': 'true'}, {'recovered_release': True})
    assert not service_recovery({'last_policy_hold': {'reason': 'allowance_exhausted'}}, {'service_recovery': True})
    assert not service_recovery({'allowance_waited': True}, {'service_recovery': True})
    assert not service_recovery({'release': 'owner'}, {'backlog_release': True})
    assert service_recovery({}, {'projection_redriven_at': NOW})


@pytest.mark.parametrize('field', ['aged_gpu_release', 'service_recovery'])
def test_receipt_mark_only_waives_when_enabled(batch, monkeypatch, field):
    store, binding = batch
    piece(store, 'seg', 30)
    store.client.rows['batch_pipeline_dev_results', 'seg'][field] = True
    monkeypatch.delenv('BATCH_SERVICE_RECOVERY_WAIVER')
    assert store.prepare_accounting(binding, NOW)['billing_delta'] == 30
    monkeypatch.setenv('BATCH_SERVICE_RECOVERY_WAIVER', 'on')
    assert store.prepare_accounting(binding, NOW)['billing_delta'] == 0


@pytest.mark.parametrize('bad', [float('nan'), -1, 0, True, float('inf'), 'bad'])
def test_invalid_service_mark_is_charged_as_ordinary(batch, bad):
    store, binding = batch
    piece(store, 'seg', 30, held_requeued_at=bad)
    assert store.prepare_accounting(binding, NOW)['billing_delta'] == 30
    assert not service_recovery({'last_policy_hold': 'bad', 'service_recovery': True}, {})


@pytest.mark.parametrize(
    'basis',
    [
        'bad',
        {'seconds': 0, 'periods': {}},
        {'included': ['seg'], 'exempt': ['seg'], 'periods': {}, 'gross': 30, 'seconds': 0},
        {'included': [], 'exempt': ['seg'], 'periods': {}, 'gross': 30, 'seconds': 0},
        {'included': ['seg'], 'exempt': [], 'periods': {'intake': float('nan')}, 'gross': 30, 'seconds': 30},
    ],
)
def test_damaged_partial_never_reissues_debit(batch, basis):
    store, binding = batch
    piece(store, 'seg', 30)
    ledger = store.client.rows.setdefault(('users', UID, collection_name('sync_content_ledger'), 'content'), {})
    ledger.update(
        status=BATCH_PARTIAL_STATUS,
        usage_committed_seconds=30,
        allowance_billed_seconds=30,
        usage_committed_nonidle_periods={'intake': 30},
        usage_allowance_basis=basis,
    )
    assert store.prepare_accounting(binding, NOW)['billing_delta'] == 0
    piece(store, 'new', 5, service_recovery=True)
    assert store.prepare_accounting(replace(binding, segment_ids=('seg', 'new')), NOW)['billing_delta'] == 5


def test_unchanged_invalid_number_does_not_block_partial_commit(batch):
    store, binding = batch
    piece(store, 'seg', 30)
    ledger = store.client.rows.setdefault(('users', UID, collection_name('sync_content_ledger'), 'content'), {})
    ledger.update(
        status=BATCH_PARTIAL_STATUS,
        usage_committed_seconds=30,
        allowance_billed_seconds=30,
        usage_committed_nonidle_periods={'intake': 30},
        usage_allowance_basis={'periods': {'intake': float('nan')}},
    )
    prepared = store.prepare_accounting(binding, NOW)
    assert prepared['billing_delta'] == 0
    ledger['usage_allowance_basis'] = {'periods': {'intake': float('nan')}}
    tx = Mock()
    commit_usage(store.client, tx, Mock(), ledger, binding, prepared, 30, NOW, Mock())
    assert tx.update.call_args.args[1]['allowance_billed_seconds'] == 30
    assert tx.update.call_args.args[1]['usage_allowance_basis'] is None
    ledger['usage_allowance_basis'] = {'periods': {'intake': 0}}
    with pytest.raises(ProjectionBlocked, match='basis changed'):
        commit_usage(store.client, tx, Mock(), ledger, binding, prepared, 30, NOW, Mock())


@pytest.mark.parametrize('enabled', [True, False])
def test_legacy_writer_advanced_gross_after_waiver(batch, monkeypatch, enabled):
    store, binding = batch
    ledger = store.client.rows.setdefault(('users', UID, collection_name('sync_content_ledger'), 'content'), {})
    ledger.update(status='processing', job_id=binding.job_id)
    piece(store, 'seg', 10, service_recovery=True)
    first = store.prepare_accounting(binding, NOW, held=True)
    assert first['billing_delta'] == 0
    piece(store, 'paid', 5)
    piece(store, 'last', 3, service_recovery=True)
    ledger.update(
        status=BATCH_PARTIAL_STATUS,
        usage_committed_seconds=15,
        allowance_billed_seconds=5,
        usage_committed_nonidle_periods={'intake': 15},
        usage_allowance_basis=first['basis'],
    )
    monkeypatch.setenv('BATCH_SERVICE_RECOVERY_WAIVER', 'on' if enabled else 'off')
    result = store.prepare_accounting(replace(binding, segment_ids=('seg', 'paid', 'last')), NOW + 2)
    assert result['billing_delta'] == 3 and result['basis'] is None


def test_switch_off_preserves_paid_and_waived_partial_decisions(batch, monkeypatch):
    store, binding = batch
    ledger = store.client.rows.setdefault(('users', UID, collection_name('sync_content_ledger'), 'content'), {})
    ledger.update(status='processing', job_id=binding.job_id)
    for i, (sid, amount, mode, want) in enumerate([('seg', 10, 'on', 0), ('b', 5, 'off', 5), ('c', 3, 'on', 0)]):
        monkeypatch.setenv('BATCH_SERVICE_RECOVERY_WAIVER', mode)
        piece(store, sid, amount, service_recovery=True)
        current = replace(binding, segment_ids=('seg', 'b', 'c')[: i + 1])
        accounting = store.prepare_accounting(current, NOW + i, held=i < 2)
        assert accounting['billing_delta'] == want
        tx = Mock()
        commit_usage(store.client, tx, Mock(), ledger, current, accounting, accounting['seconds'], NOW + i, Mock())
        ledger.update(tx.update.call_args.args[1], status=BATCH_PARTIAL_STATUS if i < 2 else 'completed')
    assert ledger['allowance_billed_seconds'] == 5
    assert ledger['usage_committed_seconds'] == 18


@pytest.mark.parametrize('mode', [None, 'off'])
@pytest.mark.parametrize('partial', [False, True])
@pytest.mark.parametrize('source', ['ordinary', 'retry', 'release', 'receipt', 'import', 'exhausted'])
def test_disabled_never_starts_an_allowance_receipt(batch, monkeypatch, mode, partial, source):
    if mode is None:
        monkeypatch.delenv('BATCH_SERVICE_RECOVERY_WAIVER')
    else:
        monkeypatch.setenv('BATCH_SERVICE_RECOVERY_WAIVER', mode)
    store, binding = batch
    ledger = store.client.rows.setdefault(('users', UID, collection_name('sync_content_ledger'), 'content'), {})
    ledger.update(status='processing', job_id=binding.job_id)
    job = {
        'ordinary': {},
        'retry': {'attempt': 2},
        'release': {'language_unparked_at': NOW - 10},
        'receipt': {},
        'import': {'release': 'manual', 'attempt': 2},
        'exhausted': {'allowance_waited': True, 'attempt': 2},
    }[source]
    piece(store, 'seg', 30, **job)
    if source == 'receipt':
        store.client.rows['batch_pipeline_dev_results', 'seg']['service_recovery'] = True
    accounting = store.prepare_accounting(binding, NOW, held=partial)
    assert accounting['billing_delta'] == 30 and 'basis' not in accounting
    tx = Mock()
    commit_usage(store.client, tx, Mock(), ledger, binding, accounting, 30, NOW, Mock())
    for call in tx.update.call_args_list:
        assert {'intro_receipt', 'usage_allowance_basis'}.isdisjoint(call.args[1])
