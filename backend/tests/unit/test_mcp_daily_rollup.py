"""MCP daily rollup: Redis accumulation matches the raw-stream cadence statistics (SCA-3665)."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import fakeredis
import pytest

from utils.mcp_server.handlers import other

from utils import mcp_analytics as analytics
from utils import mcp_daily_rollup as rollup

DAY = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)
T0 = int(DAY.timestamp())


@pytest.fixture
def redis(monkeypatch):
    server = fakeredis.FakeRedis()
    monkeypatch.delenv(rollup.ENABLED_ENV, raising=False)
    return server


def record(redis, at, *, uid='u1', client='codex', tool='get_memories', initiator='user'):
    return rollup.record_success(
        uid=uid,
        client=client,
        tool=tool,
        initiator=initiator,
        now=DAY + timedelta(seconds=at),
        redis=redis,
        clock_s=T0 + at,
    )


def raw_stats(calls):
    """The wall-mcp SQL definitions over raw eligible calls (seconds, tool)."""
    calls = sorted(calls)
    gaps = [b[0] - a[0] for a, b in zip(calls, calls[1:])]
    positive = [g for g in gaps if g > 0]
    tools = {}
    for _, tool in calls:
        tools[tool] = tools.get(tool, 0) + 1
    return {
        'calls': len(calls),
        'positive_gaps': len(positive),
        'sum_gap_s': sum(positive),
        'sum_gap_sq_s': sum(g * g for g in positive),
        'span_s': calls[-1][0] - calls[0][0],
        'dominant_tool_calls': max(tools.values()),
    }


def flush(redis, now):
    emit = Mock(return_value=True)
    count = rollup.flush_due(emit, now=now, redis=redis)
    return count, [call.kwargs for call in emit.call_args_list]


def test_snapshot_matches_raw_cadence_definitions(redis):
    calls = [
        (0, 'get_memories'),
        (60, 'get_memories'),
        (60, 'search_memories'),
        (185, 'get_memories'),
        (4000, 'get_goals'),
    ]
    for at, tool in calls:
        assert record(redis, at, tool=tool)
    record(redis, 5000, initiator='scheduled_agent')
    count, emitted = flush(redis, DAY + timedelta(days=1))
    assert count == 1
    props = emitted[0]['properties']
    assert emitted[0]['uid'] == 'u1' and emitted[0]['event'] == 'MCP Daily Activity'
    assert {k: props[k] for k in raw_stats(calls)} == raw_stats(calls)
    assert props['raw_calls'] == 6
    assert props['utc_day'] == '2026-11-23' and props['client'] == 'codex'
    assert props['last_call_s'] == T0 + 4000
    assert props['last_call_at'] == datetime.fromtimestamp(T0 + 4000, timezone.utc).isoformat()
    assert props['$process_person_profile'] is False


def test_snapshots_are_throttled_per_key_and_cumulative(redis):
    record(redis, 0)
    record(redis, 100)
    assert flush(redis, DAY)[0] == 0  # not due before the flush delay
    count, first = flush(redis, DAY + timedelta(seconds=rollup.FLUSH_DELAY_SECONDS + 1))
    assert count == 1 and first[0]['properties']['calls'] == 2
    assert flush(redis, DAY + timedelta(seconds=rollup.FLUSH_DELAY_SECONDS + 2))[0] == 0  # claimed once
    record(redis, 200)
    count, settled = flush(redis, DAY + timedelta(days=1))  # day over: flush regardless of due time
    assert count == 1 and settled[0]['properties']['calls'] == 3


def test_keys_are_per_uid_client_and_day(redis):
    record(redis, 0, uid='a')
    record(redis, 0, uid='b')
    record(redis, 0, uid='a', client='cursor')
    count, emitted = flush(redis, DAY + timedelta(days=1))
    assert count == 3
    assert sorted((e['uid'], e['properties']['client']) for e in emitted) == [
        ('a', 'codex'),
        ('a', 'cursor'),
        ('b', 'codex'),
    ]
    ttl = redis.ttl(rollup.stats_key('20261123', 'a', 'codex'))
    assert 0 < ttl <= rollup.KEY_TTL_SECONDS


def test_kill_switch_and_redis_failure_fail_open(redis, monkeypatch):
    monkeypatch.setenv(rollup.ENABLED_ENV, 'off')
    assert not record(redis, 0)
    assert redis.keys('*') == []
    monkeypatch.delenv(rollup.ENABLED_ENV)
    degraded = Mock()
    monkeypatch.setattr(rollup, 'record_fallback', degraded)
    broken = Mock()
    broken.eval.side_effect = ConnectionError('down')
    assert not rollup.record_success(uid='u', client='codex', tool='get_memories', initiator='user', redis=broken)
    assert degraded.call_args.kwargs['component'] == 'mcp_daily_rollup'
    assert degraded.call_args.kwargs['from_mode'] == 'redis_record'


def test_success_path_queues_rollup_and_sends_no_raw_event(monkeypatch):
    capture = Mock(return_value=True)
    queued = []
    monkeypatch.setattr(analytics, 'emit_product_event', capture)
    monkeypatch.setattr(analytics, 'submit_with_context', lambda executor, fn, **kw: queued.append((fn, kw)))
    monkeypatch.delenv(rollup.ENABLED_ENV, raising=False)
    before = datetime.now(timezone.utc)
    analytics.schedule_mcp_tool_use_succeeded(uid='u', tool_name='get_memories', client_name='codex', initiator='user')
    after = datetime.now(timezone.utc)
    # MCP-RAW-100: the daily rollup is the PostHog record; the raw event is not sent.
    assert capture.call_count == 0
    assert len(queued) == 1
    fn, kwargs = queued[0]
    assert fn is rollup.record_success
    assert kwargs == {
        'uid': 'u',
        'client': 'codex',
        'tool': 'get_memories',
        'initiator': 'user',
        'now': kwargs['now'],
        'agent': 'unknown',
        'plan_tier': 'unknown',
    }
    # The UTC day comes from the success time, not from when the queued task runs.
    assert kwargs['now'].tzinfo is not None and before <= kwargs['now'] <= after
    monkeypatch.setenv(rollup.ENABLED_ENV, 'false')
    queued.clear()
    analytics.schedule_mcp_tool_use_succeeded(uid='u', tool_name='get_memories', client_name='codex', initiator='user')
    # Rollup off: the raw event is the fallback source, so MCP activity never goes blind.
    assert queued == [] and capture.call_count == 1
    assert capture.call_args.kwargs['event'] == 'MCP Tool Use Succeeded'


def test_day_bucket_follows_the_success_time_not_the_worker_clock(redis):
    late = datetime(2026, 11, 23, 23, 59, 59, tzinfo=timezone.utc)
    rollup.record_success(
        uid='u1',
        client='codex',
        tool='get_memories',
        initiator='user',
        now=late,
        redis=redis,
        clock_s=int(late.timestamp()) + 5,
    )  # the worker runs after midnight
    assert redis.exists(rollup.stats_key('20261123', 'u1', 'codex'))
    assert not redis.exists(rollup.stats_key('20261124', 'u1', 'codex'))


def test_delayed_cross_midnight_success_keeps_reader_time_and_redis_cadence(redis):
    first_success = datetime(2026, 11, 23, 23, 59, 57, tzinfo=timezone.utc)
    latest_success = datetime(2026, 11, 23, 23, 59, 59, tzinfo=timezone.utc)
    older_queued_success = datetime(2026, 11, 23, 23, 59, 58, tzinfo=timezone.utc)
    first_processed = int(first_success.timestamp())
    latest_processed = int(datetime(2026, 11, 24, 0, 0, 4, tzinfo=timezone.utc).timestamp())
    older_processed = int(datetime(2026, 11, 24, 0, 0, 5, tzinfo=timezone.utc).timestamp())

    for success_at, redis_at in (
        (first_success, first_processed),
        (latest_success, latest_processed),
        (older_queued_success, older_processed),
    ):
        assert rollup.record_success(
            uid='u1',
            client='codex',
            tool='get_memories',
            initiator='user',
            now=success_at,
            redis=redis,
            clock_s=redis_at,
        )

    key = rollup.stats_key('20261123', 'u1', 'codex')
    assert int(redis.hget(key, 'last')) == older_processed
    count, emitted = flush(redis, datetime(2026, 11, 24, 0, 1, tzinfo=timezone.utc))

    assert count == 1
    props = emitted[0]['properties']
    assert props['utc_day'] == '2026-11-23'
    assert props['last_call_s'] == int(latest_success.timestamp())
    assert props['last_call_at'] == latest_success.isoformat()
    # Cadence remains ordered by Redis processing time, including the delayed queue.
    assert props['positive_gaps'] == 2
    assert props['sum_gap_s'] == 8
    assert props['span_s'] == 8


@pytest.mark.parametrize('error', [None, RuntimeError('capture failed')])
def test_refused_snapshot_is_requeued_and_retried(redis, error):
    record(redis, 0)
    refused = Mock(return_value=False, side_effect=error)
    assert rollup.flush_due(refused, now=DAY + timedelta(days=1), redis=redis) == 0
    assert refused.call_count == 1
    count, emitted = flush(redis, DAY + timedelta(days=1, minutes=2))
    assert count == 1 and emitted[0]['properties']['calls'] == 1


def test_failed_claim_preserves_pending_snapshot(redis, monkeypatch):
    record(redis, 0)
    with monkeypatch.context() as patch:
        patch.setattr(redis, 'eval', Mock(side_effect=ConnectionError('down')))
        assert flush(redis, DAY + timedelta(days=1))[0] == 0
    assert flush(redis, DAY + timedelta(days=1))[0] == 1


@pytest.mark.asyncio
async def test_sweeper_offloads_work_and_cancels(monkeypatch):
    import asyncio

    swept = asyncio.Event()

    async def blocking(executor, fn, emitter):
        assert executor is rollup.db_executor
        assert fn is rollup.flush_due
        assert emitter is rollup.emit_product_event
        swept.set()

    monkeypatch.setattr(rollup, 'run_blocking', blocking)
    monkeypatch.setattr(rollup, 'get_server_posthog_client', lambda event: object())
    task = asyncio.create_task(rollup.sweep_forever())
    try:
        await asyncio.wait_for(swept.wait(), timeout=1)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


def test_snapshot_reports_dominant_agent_without_changing_the_key(redis):
    for at, agent in ((0, 'muse'), (60, 'muse'), (120, 'custom')):
        assert rollup.record_success(
            uid='u1',
            client='unknown',
            tool='get_memories',
            initiator='user',
            now=DAY + timedelta(seconds=at),
            redis=redis,
            clock_s=T0 + at,
            agent=agent,
        )
    count, emitted = flush(redis, DAY + timedelta(days=1))
    assert count == 1
    props = emitted[0]['properties']
    assert props['agent'] == 'muse' and props['agent_count'] == 2
    assert props['raw_calls'] == 3 and props['schema_version'] == rollup.ROLLUP_SCHEMA_VERSION


def test_snapshot_without_agent_labels_reads_unknown(redis):
    assert record(redis, 0)
    _, emitted = flush(redis, DAY + timedelta(days=1))
    assert emitted[0]['properties']['agent'] == 'unknown'
    assert emitted[0]['properties']['agent_count'] == 0


def test_success_path_passes_a_bounded_agent_to_the_rollup(monkeypatch):
    queued = []
    monkeypatch.setattr(analytics, 'emit_product_event', Mock(return_value=True))
    monkeypatch.setattr(analytics, 'submit_with_context', lambda executor, fn, **kw: queued.append(kw))
    monkeypatch.delenv(rollup.ENABLED_ENV, raising=False)
    analytics.schedule_mcp_tool_use_succeeded(uid='u', tool_name='get_memories', client_name='codex', agent='muse')
    analytics.schedule_mcp_tool_use_succeeded(uid='u', tool_name='get_memories', client_name='codex', agent='Muse!')
    assert [kw['agent'] for kw in queued] == ['muse', 'unknown']


def test_snapshot_carries_bounded_plan_tier(redis):
    def record_plan(at, plan_tier):
        return rollup.record_success(
            uid='u1',
            client='codex',
            tool='get_memories',
            initiator='user',
            now=DAY + timedelta(seconds=at),
            redis=redis,
            clock_s=T0 + at,
            plan_tier=plan_tier,
        )

    assert record_plan(0, 'plus')
    # An unresolved later call (cap off, legacy account) keeps the known tier.
    assert record_plan(10, 'unknown')
    _, emitted = flush(redis, DAY + timedelta(days=1))
    assert emitted[0]['properties']['plan_tier'] == 'plus'


def test_snapshot_without_plan_reads_unknown_and_unbounded_values_are_dropped(redis):
    assert record(redis, 0)
    _, emitted = flush(redis, DAY + timedelta(days=1))
    assert emitted[0]['properties']['plan_tier'] == 'unknown'
    assert rollup.snapshot_properties('20261123', 'codex', {b'plan': b'enterprise'})['plan_tier'] == 'unknown'
    assert [rollup.plan_tier_enum(v) for v in ('basic', 'architect', 'unlimited', None, 7)] == [
        'basic',
        'architect',
        'unlimited',
        'unknown',
        'unknown',
    ]


def test_success_path_passes_plan_tier_without_reading_a_subscription(monkeypatch):
    from database import users as users_db

    queued = []
    monkeypatch.setattr(analytics, 'emit_product_event', Mock(return_value=True))
    monkeypatch.setattr(analytics, 'submit_with_context', lambda executor, fn, **kw: queued.append(kw))
    monkeypatch.delenv(rollup.ENABLED_ENV, raising=False)
    # Any subscription read on this path is a regression: 0 extra Firestore reads per call.
    for name in ('get_user_valid_subscription', 'get_existing_user_subscription', 'get_user_subscription'):
        monkeypatch.setattr(users_db, name, Mock(side_effect=AssertionError(f'{name} read on the MCP success path')))
    analytics.schedule_mcp_tool_use_succeeded(uid='u', tool_name='get_memories', client_name='codex', plan_tier='plus')
    analytics.schedule_mcp_tool_use_succeeded(uid='u', tool_name='get_memories', client_name='codex', plan_tier='vip')
    analytics.schedule_mcp_tool_use_succeeded(uid='u', tool_name='get_memories', client_name='codex')
    assert [kw['plan_tier'] for kw in queued] == ['plus', 'unknown', 'unknown']


def test_hosted_recap_has_both_counts_and_explains_missing_days(monkeypatch):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 10, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(other, 'datetime', FixedDatetime)
    recap = {
        'date': '2026-12-08',
        'window_start': '2026-12-06T01:00:00+00:00',
        'stats': {'total_conversations': 132, 'watching_minutes': 1440},
    }
    by_date = Mock(side_effect=lambda uid, date, *, read_budget, reader, page: recap if date == recap['date'] else None)
    monkeypatch.setattr(other.daily_summaries_db, 'get_daily_summary_by_date', by_date)
    monkeypatch.setattr(other.daily_summaries_db, 'get_daily_summary_generation_status', Mock(return_value=None))
    monkeypatch.setattr(other.daily_summaries_db, 'get_day_recording_count', Mock(return_value=91))
    ahead = Mock(return_value=[])
    monkeypatch.setattr(other.daily_summaries_db, 'get_daily_summaries', ahead)

    page = other.get_daily_summaries('synthetic-owner', {'start_date': '2026-12-01', 'end_date': '2026-12-09'})
    rows = {row['date']: row for row in page['daily_summaries']}
    assert rows['2026-12-08']['stats']['total_conversations'] == 132
    assert rows['2026-12-08']['stats']['conversations_started_in_local_day'] == 91
    assert 'Includes idle time' in rows['2026-12-08']['stats']['reported_device_watching_minutes_basis']
    assert rows['2026-12-07']['status'] == 'covered_by_later_recap'
    assert rows['2026-12-07']['covered_by_date'] == '2026-12-08'
    assert rows['2026-12-09']['status'] == 'pending_next_recap'
    assert rows['2026-12-01']['status'] == 'not_generated'
    budget = by_date.call_args_list[0].kwargs['read_budget']
    assert all(call.kwargs['read_budget'] is budget for call in by_date.call_args_list)
    ahead.assert_called_once_with(
        'synthetic-owner',
        limit=8,
        start_date='2026-12-10',
        end_date='2026-12-17',
        read_budget=budget,
        reader='outside',
    )


@pytest.mark.asyncio
async def test_sweeper_stands_down_without_a_capture_client(monkeypatch, caplog):
    monkeypatch.setattr(rollup, 'get_server_posthog_client', lambda event: None)
    monkeypatch.setattr(rollup, 'run_blocking', Mock(side_effect=AssertionError('swept')))
    await rollup.sweep_forever()
    assert 'outcome=sweep_off reason=config_incomplete' in caplog.text
