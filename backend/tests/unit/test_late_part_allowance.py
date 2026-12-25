"""A page of a recording received over 72 h ago is not charged; on-time pages and other uploads are."""

from dataclasses import replace
from datetime import datetime, timezone
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import llm_usage
from database.batch_pipeline_projection import ProjectionStore
from database.sync_ledger import BATCH_PARTIAL_STATUS
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import idle_metrics
from utils.batch_pipeline.contracts import ProjectionBinding

NOW = datetime(2027, 1, 20, 12, tzinfo=timezone.utc).timestamp()
HOUR = 3600
JOBS, RESULTS = 'batch_pipeline_dev_jobs', 'batch_pipeline_dev_results'
LEDGER = ('users', 'owner', 'sync_content_ledger', 'content')


@pytest.fixture
def page(monkeypatch):
    """Two units of 30 s speech each, admitted an hour ago for a recording received ten days ago."""
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')
    rows = {
        ('batch_pipeline_dev_intakes', 'bp_content'): {
            'owner_id': 'owner',
            'server_batch_only': True,
            'record_partial_parent': 'recording',
        },
        (JOBS, 'recording'): {'enqueued_at': NOW - 240 * HOUR},
        LEDGER: {'status': 'processing', 'job_id': 'bp_content'},
    }
    for unit in ('a', 'b'):
        rows[JOBS, unit] = {'priority': 0, 'enqueued_at': NOW - HOUR, 'capture_at': NOW - 241 * HOUR}
        rows[RESULTS, unit] = {'projection': {'state': 'ready', 'speech_seconds': 30}}
    binding = ProjectionBinding(
        'owner', 'bp_content', 'content', ('a', 'b'), record_origin=True, native_record=True, partial_record=True
    )
    store = ProjectionStore(SimpleNamespace(client=StrictFirestore(rows), namespace='batch_pipeline_dev'))
    return SimpleNamespace(store=store, binding=binding, rows=store.client.rows)


def commit(page, accounting, status, now=NOW):
    """The real charge write. Returns the seconds charged by it."""
    client, tx = page.store.client, Mock()
    ref = client.collection('users').document('owner').collection('sync_content_ledger').document('content')
    page.store._commit_usage(tx, ref, page.rows[LEDGER], page.binding, accounting, accounting['seconds'], now)
    page.rows[LEDGER].update(tx.update.call_args.args[1], status=status)
    hourly = [call.args[1] for call in tx.set.call_args_list if 'hourly_usage' in call.args[0].path]
    return sum(update['transcription_seconds'].value for update in hourly)


def test_a_late_part_is_not_charged(page):
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert accounting['billing_hours'] == {} and accounting['billing_delta'] == 0
    assert accounting['late_part_seconds'] == 60
    assert accounting['fair_use_seconds'] == 0  # Like every late unit, it is not speech spoken now.
    assert commit(page, accounting, 'completed') == 0
    ledger = page.rows[LEDGER]
    assert ledger['usage_committed_seconds'] == 60 and ledger['allowance_billed_seconds'] == 0


@pytest.mark.parametrize('hours,charged', [(1, 60), (72, 60), (72.01, 0)])
def test_the_limit_is_72_hours_after_the_recording_was_received(page, hours, charged):
    page.rows[JOBS, 'recording']['enqueued_at'] = NOW - hours * HOUR
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert (accounting['billing_delta'], accounting['late_part_seconds']) == (charged, 60 - charged)
    assert accounting['fair_use_seconds'] == charged


@pytest.mark.parametrize('case', ['no parent', 'parent gone', 'parent undated', 'not a partial recording'])
def test_everything_else_is_charged_as_before(page, case):
    binding = page.binding
    if case == 'no parent':
        del page.rows['batch_pipeline_dev_intakes', 'bp_content']['record_partial_parent']
    elif case == 'parent gone':
        del page.rows[JOBS, 'recording']
    elif case == 'parent undated':
        page.rows[JOBS, 'recording']['enqueued_at'] = 0
    else:
        binding = replace(binding, partial_record=False)
    accounting = page.store.prepare_accounting(binding, NOW)
    assert accounting['billing_delta'] == 60 and accounting['late_part_seconds'] == 0


def test_only_the_rest_of_a_page_is_free_when_it_turns_late(page):
    """One unit settled and was charged on time. The other one follows after ten days."""
    early = NOW - 239 * HOUR
    page.rows[JOBS, 'a']['enqueued_at'] = early
    first = page.store.prepare_accounting(replace(page.binding, segment_ids=('a',)), early, held=True)
    assert commit(page, first, BATCH_PARTIAL_STATUS, early) == 30
    rest = page.store.prepare_accounting(page.binding, NOW)
    assert rest['late_part_seconds'] == 30
    assert commit(page, rest, 'completed') == 0
    assert page.rows[LEDGER]['allowance_billed_seconds'] == 30
    assert page.rows[LEDGER]['usage_committed_seconds'] == 60


def test_a_late_page_that_settles_in_two_steps_stays_free(page):
    first = page.store.prepare_accounting(replace(page.binding, segment_ids=('a',)), NOW, held=True)
    assert first['late_part_seconds'] == 30 and commit(page, first, BATCH_PARTIAL_STATUS) == 0
    rest = page.store.prepare_accounting(page.binding, NOW + 60)
    assert rest['late_part_seconds'] == 30 and commit(page, rest, 'completed', NOW + 60) == 0
    assert page.rows[LEDGER]['allowance_billed_seconds'] == 0


def test_uncharged_seconds_are_counted_without_identities(page, caplog):
    accounting = page.store.prepare_accounting(page.binding, NOW)
    before = idle_metrics.LATE_PART._value.get()
    with caplog.at_level(logging.INFO, logger=idle_metrics.__name__):
        idle_metrics.observe_billing(accounting, NOW)
        idle_metrics.observe_billing({**accounting, 'late_part_seconds': 0}, NOW)
        idle_metrics.observe_billing({**accounting, 'source_deleted': True}, NOW)
        idle_metrics.observe_billing({}, NOW)
    assert idle_metrics.LATE_PART._value.get() == before + 60
    assert [record.getMessage() for record in caplog.records] == ['event=batch_late_part_unbilled seconds=60']


@pytest.mark.parametrize('changed', [True, False])
def test_a_committed_completion_reports_them_once(page, monkeypatch, changed):
    accounting = page.store.prepare_accounting(page.binding, NOW)
    seen = []
    monkeypatch.setattr(idle_metrics, 'observe_billing', lambda *args: seen.append(args))
    monkeypatch.setattr(page.store, 'policy', lambda segment: None)
    monkeypatch.setattr(page.store, 'run', lambda commit, policy=None: ({}, changed, 60))
    monkeypatch.setattr(page.store, '_settle_allowance', lambda *args, **kwargs: None)
    page.store.complete('a', page.binding, NOW, accounting)
    assert seen == ([(accounting, NOW)] if changed else [])
