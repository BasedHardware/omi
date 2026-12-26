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
    with pytest.raises(ProjectionBlocked, match='ambiguous prior'):
        store.prepare_accounting(replace(binding, segment_ids=('seg', 'new', 'ordinary')), NOW + 2)


def test_no_wire_field_or_client_time_can_mark_service_recovery():
    from utils.batch_pipeline.contracts import WorkItem, WorkResult

    for typ in (WorkItem, WorkResult):
        assert {'service_recovery', 'language_unparked_at', 'held_requeued_at', 'recovery_state'}.isdisjoint(
            typ.__dataclass_fields__
        )
    assert not service_recovery({'service_recovery': 'true'}, {'recovered_release': True})
    assert not service_recovery({'release': 'owner'}, {'backlog_release': True})
    assert service_recovery({}, {'projection_redriven_at': NOW})
