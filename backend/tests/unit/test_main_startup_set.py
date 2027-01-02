"""main.startup_event starts today's full background set in today's order."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import firebase_admin
import pytest

import main
from app_roles import AppRole
from database import pinecone_mutation_lifecycle, pinecone_partition_state
from database.legal_holds import DestructiveOperationInProgress
from utils.batch_pipeline import serving
from utils.messaging.adapters import runtime as messaging_runtime
from utils.other import fsr_leader_lease
import utils.held_content_cohort as held_content_cohort

SERVING_FLAG = 'BATCH_PIPELINE_SERVING_ENABLED'

FULL_TASKS = [
    'stt_cap_cohort_refresh',
    'live_stt_fleet_health',
    'held_content_cohort_refresh',
    'executor_health',
    'mcp_daily_rollup',
    'startup_deletion_wipe_reconcile',
    'periodic_deletion_wipe_reconcile',
    'startup_listen_finalization_reconcile',
    'startup_stale_processing_reconcile',
    'startup_stale_in_progress_reconcile',
    'startup_byok_abandonment_reconcile',
    'periodic_listen_finalization_reconcile',
    'auto_monthly_reconcile',
    'startup_conversation_batch_purge_reconcile',
    'periodic_conversation_batch_purge_reconcile',
    'conversation_search_index_retry',
    'periodic_durable_queue_age_publish',
    'proactive_message_dispatcher',
]


@pytest.fixture
def startup(monkeypatch):
    """Run the real startup_event with every starter replaced by a recorder."""

    tasks: list[str] = []

    def record_task(coro, *, name):
        if hasattr(coro, 'close'):
            coro.close()
        tasks.append(name)
        return SimpleNamespace(name=name)

    calls = {
        'owner_list': AsyncMock(),
        'start_mutations': Mock(),
        'install_shutdown_drain': Mock(return_value='restore'),
        'start_adapters': AsyncMock(return_value=None),
        'metrics_sidecar': Mock(),
        'live_stt_health': Mock(return_value='live-health'),
        'held_content_cohort': Mock(return_value='held'),
        'batch_pressure': Mock(),
        'soniox_usage': Mock(),
        'validate_account_deletion': Mock(),
        'validate_streaming_stt': Mock(),
        'run_blocking': Mock(return_value='reconcile'),
        'proactive_message_dispatcher': Mock(return_value='dispatch'),
    }
    monkeypatch.setattr(main, 'app', SimpleNamespace(state=SimpleNamespace()))
    monkeypatch.setattr(main.server_text, 'warm', calls['owner_list'])
    monkeypatch.setattr(main, 'start_background_task', record_task)
    monkeypatch.setattr(serving, 'start_background_task', record_task)
    monkeypatch.setattr(pinecone_partition_state, 'start_mutations', calls['start_mutations'])
    monkeypatch.setattr(pinecone_mutation_lifecycle, 'install_shutdown_drain', calls['install_shutdown_drain'])
    monkeypatch.setattr(messaging_runtime, 'start_adapters', calls['start_adapters'])
    monkeypatch.setattr(main, 'start_metrics_sidecar_server', calls['metrics_sidecar'])
    monkeypatch.setattr(main, 'refresh_stt_cap_cohort_forever', Mock(return_value='cohort'))
    monkeypatch.setattr(main, 'live_stt_health', SimpleNamespace(refresh_forever=calls['live_stt_health']))
    monkeypatch.setattr(held_content_cohort, 'refresh_held_content_cohort_forever', calls['held_content_cohort'])
    monkeypatch.setattr(main, 'batch_pressure', SimpleNamespace(start_from_env=calls['batch_pressure']))
    monkeypatch.setattr(main, 'start_soniox_usage_if_configured', calls['soniox_usage'])
    monkeypatch.setattr(main, 'validate_account_deletion_dispatch_configuration', calls['validate_account_deletion'])
    monkeypatch.setattr(main, 'validate_streaming_stt_env', calls['validate_streaming_stt'])
    monkeypatch.setattr(main, 'log_executor_health', Mock(return_value='health'))
    monkeypatch.setattr(main, 'run_blocking', calls['run_blocking'])
    monkeypatch.setattr(main, 'proactive_message_dispatcher', calls['proactive_message_dispatcher'])
    monkeypatch.setattr(main, 'OMI_APP_ROLE', AppRole.ALL)
    monkeypatch.setenv('TYPESENSE_HOST', 'localhost')
    monkeypatch.setenv('TYPESENSE_API_KEY', 'synthetic-key')
    for name in (SERVING_FLAG, 'MCP_DAILY_ROLLUP_ENABLED'):
        monkeypatch.delenv(name, raising=False)

    def run():
        asyncio.run(main.startup_event())
        return tasks

    return SimpleNamespace(run=run, calls=calls, tasks=tasks)


def test_startup_starts_todays_full_set_in_order(startup):
    assert startup.run() == FULL_TASKS
    for name, call in startup.calls.items():
        assert call.called, name
    assert startup.calls['run_blocking'].call_count == 6
    assert main.app.state.batch_pipeline_serving is None
    assert main.app.state.messaging_runtime is None


def test_index_retry_starts_only_where_the_index_is_configured(startup, monkeypatch):
    monkeypatch.delenv('TYPESENSE_HOST')
    assert startup.run() == [task for task in FULL_TASKS if task != 'conversation_search_index_retry']


@pytest.mark.parametrize(
    'role, enabled, starts',
    [
        (AppRole.API, 'true', True),
        (AppRole.API, 'false', False),
        (AppRole.REALTIME, 'true', False),
        (AppRole.WORKERS, 'true', False),
    ],
)
def test_mcp_sweeper_follows_service_role_and_kill_switch(startup, monkeypatch, role, enabled, starts):
    monkeypatch.setattr(main, 'OMI_APP_ROLE', role)
    monkeypatch.setenv('MCP_DAILY_ROLLUP_ENABLED', enabled)
    assert ('mcp_daily_rollup' in startup.run()) is starts


@pytest.mark.parametrize('key, starts', [('synthetic-key', True), (' ', False)])
def test_analytics_erase_starts_only_where_its_key_is(startup, monkeypatch, key, starts):
    monkeypatch.setenv('POSTHOG_PERSON_ERASE_API_KEY', key)
    assert ('periodic_account_analytics_erase' in startup.run()) is starts


def test_run_fsr_loop_leases_the_loop(monkeypatch):
    lease = SimpleNamespace(run=Mock(return_value={'requeued': 1}))
    monkeypatch.setattr(fsr_leader_lease, 'loop_lease', Mock(return_value=lease))
    assert main._run_fsr_loop('reconcile_pending_deletion_wipes', Mock(), 300) == {'requeued': 1}
    fsr_leader_lease.loop_lease.assert_called_once_with('reconcile_pending_deletion_wipes')


def test_the_served_app_answers_a_held_account_gate():
    assert DestructiveOperationInProgress in main.app.exception_handlers


def test_initializing_firebase_admin_again_reuses_the_existing_app():
    before = firebase_admin.get_app()
    main._initialize_firebase_admin()
    assert firebase_admin.get_app() is before
