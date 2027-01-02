"""Compare PostHog captures from the same hosted MCP success stream."""

from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import fakeredis
import pytest

from utils import mcp_analytics
from utils import mcp_daily_rollup as rollup
from utils import product_telemetry as telemetry

DAY = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
def redis(monkeypatch):
    monkeypatch.delenv(rollup.ENABLED_ENV, raising=False)
    monkeypatch.delenv(rollup.COALESCE_ENV, raising=False)
    return fakeredis.FakeRedis()


def record(redis, minute, *, initiator='user', client='codex'):
    now = DAY + timedelta(minutes=minute)
    assert rollup.record_success(
        uid='account',
        client=client,
        tool='get_memories',
        initiator=initiator,
        now=now,
        clock_s=int(now.timestamp()),
        redis=redis,
    )


def sweep(redis, minute, emit):
    return rollup.flush_due(emit, now=DAY + timedelta(minutes=minute), redis=redis)


def test_same_first_and_qualifying_snapshots_and_settled_counters_with_fewer_captures(redis, monkeypatch):
    def replay(store):
        emit = Mock(return_value=True)
        for i in range(10):
            record(store, 31 * i)
            sweep(store, 31 * i + 30, emit)
        sweep(store, 1440, emit)
        return [call.kwargs for call in emit.call_args_list]

    combined = replay(redis)
    monkeypatch.setenv(rollup.COALESCE_ENV, 'false')
    original = replay(fakeredis.FakeRedis())
    assert len(original) == 10
    assert len(combined) == 4
    assert combined[:2] == original[:2]
    assert [event['properties']['calls'] for event in combined] == [1, 2, 6, 10]
    assert combined[-1] == original[-1]
    assert all(event['properties']['$process_person_profile'] is False for event in combined)


def test_scheduled_calls_do_not_delay_qualification_or_another_client(redis):
    emit = Mock(return_value=True)
    for minute in (0, 1, 2):
        record(redis, minute, initiator='scheduled_agent')
    assert sweep(redis, 30, emit) == 1
    record(redis, 31)
    record(redis, 32, initiator='unknown')
    assert sweep(redis, 61, emit) == 1
    record(redis, 62)
    record(redis, 62, client='cursor')
    assert sweep(redis, 92, emit) == 1
    assert emit.call_args.kwargs['properties']['client'] == 'cursor'
    assert sweep(redis, 182, emit) == 1
    assert emit.call_args.kwargs['properties']['calls'] == 3


def test_midnight_and_late_success_keep_the_original_day(redis):
    emit = Mock(return_value=True)
    record(redis, 0)
    record(redis, 1)
    assert sweep(redis, 30, emit) == 1
    record(redis, 1320)
    assert sweep(redis, 1350, emit) == 1
    record(redis, 1439)
    assert sweep(redis, 1440, emit) == 1
    assert emit.call_args.kwargs['properties']['utc_day'] == '2026-12-01'
    assert emit.call_args.kwargs['properties']['raw_calls'] == 4


def test_concurrent_repeat_cannot_delay_refused_capture_retry(redis):
    record(redis, 0)
    record(redis, 1)

    def refuse(**kwargs):
        record(redis, 30)
        return False

    assert sweep(redis, 30, refuse) == 0
    emit = Mock(return_value=True)
    assert sweep(redis, 31, emit) == 1
    assert emit.call_args.kwargs['properties']['calls'] == 3


def test_rollback_drains_pending_deadline_then_restores_original_interval(redis, monkeypatch):
    emit = Mock(return_value=True)
    record(redis, 0)
    record(redis, 1)
    assert sweep(redis, 30, emit) == 1
    record(redis, 31)
    monkeypatch.setenv(rollup.COALESCE_ENV, 'off')
    record(redis, 32)
    assert sweep(redis, 62, emit) == 0
    assert sweep(redis, 151, emit) == 1
    record(redis, 152)
    assert sweep(redis, 182, emit) == 1


def test_pending_repeat_does_not_filter_person_or_exposure_events(redis, monkeypatch):
    client = Mock()
    monkeypatch.setattr(telemetry, '_injected_client', client)
    record(redis, 0)
    record(redis, 1)
    assert sweep(redis, 30, telemetry.emit_product_event) == 1
    record(redis, 31)
    assert sweep(redis, 61, telemetry.emit_product_event) == 0
    monkeypatch.setattr(mcp_analytics.redis_db, 'r', redis)
    monkeypatch.setattr(mcp_analytics, '_mcp_active_seen_clients', OrderedDict())
    monkeypatch.setattr(mcp_analytics, '_mcp_active_seen_day', None)
    for _ in range(2):
        mcp_analytics.emit_mcp_active(
            uid='account', client_name='codex', transport='api_key', protocol_version='unknown'
        )
    events = [
        'Account Created',
        'MCP Key First Used',
        'Subscription Auto Monthly Assigned',
        'Billing Subscription Started',
        '$feature_flag_called',
        '$experiment_exposure',
    ]
    for event in events:
        for _ in range(2):
            assert telemetry.emit_product_event(
                uid='account', event=event, properties={'$insert_id': 'example'}, server_assigned=True
            )
    captures = [call.kwargs for call in client.capture.call_args_list]
    assert [c['event'] for c in captures] == [rollup.MCP_DAILY_ACTIVITY, 'MCP Active'] + [
        e for e in events for _ in range(2)
    ]
    assert captures[1]['properties']['$process_person_profile'] is False
    for capture in captures[2:]:
        assert capture['distinct_id'] == 'account'
        assert capture['properties']['$insert_id'] == 'example'
        assert '$process_person_profile' not in capture['properties']
