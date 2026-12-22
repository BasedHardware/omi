"""Barrier-blocked record_pending rows back off by age instead of re-reading every 60 s."""

import asyncio
import logging
from unittest.mock import Mock

import pytest

from tests.unit.test_batch_pipeline_scheduler import MemoryStore


@pytest.mark.parametrize('age,delay', [(0, 60), (599, 60), (600, 900), (86399, 900), (86400, 3600), (9e6, 3600)])
def test_barrier_retry_delay_steps(age, delay):
    from config.record_drain import barrier_retry_delay

    assert barrier_retry_delay(age) == delay


@pytest.fixture
def drained(monkeypatch):
    from utils.batch_pipeline import live

    monkeypatch.setenv('RECORD_DRAIN_CONCURRENCY', '1')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'false')
    monkeypatch.setattr(live.time, 'time', lambda: 100000.0)

    def run(enqueued_at, error, env='on', failure_env='on', stage='start'):
        monkeypatch.setenv('RECORD_DRAIN_BARRIER_BACKOFF', env)
        monkeypatch.setenv('RECORD_DRAIN_FAILURE_BACKOFF', failure_env)
        store = MemoryStore()
        store.rows['jobs', 's'] = {
            'owner_id': 'synthetic-owner',
            'segment_id': 's',
            'state': 'record_pending',
            'available_at': 0,
            'enqueued_at': enqueued_at,
            'record_content_id': 'c0ffee' * 4,
        }

        async def admission(store, pending):
            live._admission_stage.set(stage)
            raise error

        monkeypatch.setattr(live, 'admit_recording', admission)
        asyncio.run(live.drain_recordings(store))
        return store.rows['jobs', 's']['available_at'] - 100000.0

    return run, live


@pytest.mark.parametrize('enqueued_ago,delay', [(30, 60), (3600, 900), (2 * 86400, 3600)])
def test_open_barrier_backs_off_by_age(drained, enqueued_ago, delay):
    run, live = drained
    assert run(100000.0 - enqueued_ago, ValueError(live.BARRIER_NOT_CLOSED)) == delay


@pytest.mark.parametrize('age,delay', [(0, 60), (599, 60), (600, 300), (3599, 300), (3600, 900), (9e6, 900)])
def test_failure_retry_delay_steps_are_capped_at_fifteen_minutes(age, delay):
    from config.record_drain import failure_retry_delay

    assert failure_retry_delay(age) == delay


NOT_READY = 'retained capture tail not durable yet'


@pytest.mark.parametrize('reason', ['retained capture not durable yet', NOT_READY])
@pytest.mark.parametrize('cut', ['on', 'off'])
async def test_late_audio_without_seal_wake_retries_after_five_minutes(monkeypatch, reason, cut):
    from utils.batch_pipeline import live

    monkeypatch.setenv('RECORD_READ_CUT_ENABLED', cut)
    monkeypatch.setenv('RECORD_DRAIN_FAILURE_BACKOFF', 'on')
    now = 1800.0
    monkeypatch.setattr(live.time, 'time', lambda: now)
    store = MemoryStore()
    store.rows['jobs', 's'] = {
        'owner_id': 'synthetic-owner',
        'segment_id': 's',
        'state': 'record_pending',
        'available_at': 0,
        'enqueued_at': 0,
    }
    attempts = []

    async def admission(store, pending):
        attempts.append(now)
        if now < 1801:  # Audio arrives one second after the refusal, without updating the job.
            raise ValueError(reason)
        store.rows['jobs', 's']['state'] = 'ready'

    monkeypatch.setattr(live, 'admit_recording', admission)
    await live.drain_recordings(store)
    now = 2099.0
    await live.drain_recordings(store)
    assert attempts == [1800]
    now = 2100.0
    await live.drain_recordings(store)
    assert attempts == [1800, 2100]
    assert store.rows['jobs', 's']['state'] == 'ready'


@pytest.mark.parametrize('enqueued_ago,delay', [(30, 60), (1800, 300), (3 * 3600, 900), (2 * 86400, 900)])
@pytest.mark.parametrize(
    'reason',
    ['retained capture not durable yet', NOT_READY, 'retained capture finish missing', 'invalid retained audio size'],
)
def test_not_ready_and_deterministic_refusals_back_off_by_age(drained, enqueued_ago, delay, reason):
    run, _ = drained
    assert run(100000.0 - enqueued_ago, ValueError(reason)) == delay


@pytest.mark.parametrize(
    'error',
    [
        RuntimeError('store contention'),
        RuntimeError(NOT_READY),  # Only a ValueError carries a refusal.
        ValueError('audio staging reservation missing or reclaimed'),
        ValueError('partial continuation changed'),
        ValueError('some new transient text'),
    ],
)
def test_transient_failures_keep_the_flat_retry(drained, error):
    run, _ = drained
    assert run(100000.0 - 2 * 86400, error) == 60


def test_backoff_reasons_are_known_admission_refusals():
    from config.record_drain import FAILURE_BACKOFF_REASONS
    from utils.batch_pipeline import live

    assert FAILURE_BACKOFF_REASONS <= live._RETRY_REASONS
    assert live.BARRIER_NOT_CLOSED not in FAILURE_BACKOFF_REASONS


def test_deterministic_and_transient_refusals_partition_the_backoff_reasons():
    from config.record_drain import (
        DETERMINISTIC_RECORD_ADMISSION_REFUSALS,
        FAILURE_BACKOFF_REASONS,
        TRANSIENT_RECORD_ADMISSION_BACKOFF,
    )

    assert not DETERMINISTIC_RECORD_ADMISSION_REFUSALS & TRANSIENT_RECORD_ADMISSION_BACKOFF
    assert DETERMINISTIC_RECORD_ADMISSION_REFUSALS | TRANSIENT_RECORD_ADMISSION_BACKOFF == FAILURE_BACKOFF_REASONS


def _drain_once(monkeypatch, error, enqueued_at=100000.0 - 30, wake=False):
    from utils.batch_pipeline import live

    monkeypatch.setenv('RECORD_DRAIN_CONCURRENCY', '1')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setattr(live.time, 'time', lambda: 100000.0)
    store = MemoryStore()
    store.rows['jobs', 's'] = {
        'owner_id': 'synthetic-owner',
        'segment_id': 's',
        'state': 'record_pending',
        'merge_pending': True,
        'available_at': 0,
        'enqueued_at': enqueued_at,
        'record_content_id': 'c0ffee' * 4,
    }
    calls = []

    async def admission(store, pending):
        calls.append(pending['segment_id'])
        if wake:
            # A seal wake committed a due-now available_at during this attempt.
            store.rows['jobs', 's']['available_at'] = 100000.0 - 1
        raise error

    monkeypatch.setattr(live, 'admit_recording', admission)
    asyncio.run(live.drain_recordings(store))
    return store, calls, live


def test_checksum_refusal_is_dead_and_not_reclaimed(monkeypatch):
    store, calls, live = _drain_once(monkeypatch, ValueError('retained capture checksum mismatch'))
    job = store.rows['jobs', 's']
    assert job['state'] == 'dead'
    assert job['merge_pending'] is False
    assert job['dead_letter_reason'] == 'record_admission_refused'
    assert job['record_dead_letter_at'] == 100000.0
    asyncio.run(live.drain_recordings(store))
    assert calls == ['s']


def test_checksum_refusal_after_a_newer_wake_is_not_dead_lettered(monkeypatch):
    store, _, _ = _drain_once(monkeypatch, ValueError('retained capture checksum mismatch'), wake=True)
    job = store.rows['jobs', 's']
    assert job['state'] == 'record_pending'
    assert 'dead_letter_reason' not in job


@pytest.mark.parametrize('message', ['raw capture has no unique custody manifest', 'uncovered raw capture is invalid'])
@pytest.mark.parametrize('age,delay', [(30, 60), (7200, 900)])
def test_strict_raw_refusal_backs_off_by_age_and_stays_pending(monkeypatch, message, age, delay):
    store, _, _ = _drain_once(monkeypatch, ValueError(message), enqueued_at=100000.0 - age)
    job = store.rows['jobs', 's']
    assert job['state'] == 'record_pending'
    assert job['available_at'] == 100000.0 + delay
    assert 'dead_letter_reason' not in job


@pytest.mark.parametrize('message', ['raw capture has no unique custody manifest', 'uncovered raw capture is invalid'])
def test_strict_raw_refusal_past_the_grace_is_dead_lettered(monkeypatch, message):
    from config.record_drain import RAW_REFUSAL_GRACE_SECONDS

    store, _, _ = _drain_once(monkeypatch, ValueError(message), enqueued_at=100000.0 - RAW_REFUSAL_GRACE_SECONDS)
    job = store.rows['jobs', 's']
    assert job['state'] == 'dead'
    assert job['dead_letter_reason'] == 'record_admission_refused'


def test_not_durable_yet_stays_pending_under_the_dead_letter_switch(monkeypatch):
    store, _, _ = _drain_once(monkeypatch, ValueError('retained capture not durable yet'))
    job = store.rows['jobs', 's']
    assert job['state'] == 'record_pending'
    assert job['available_at'] == 100000.0 + 60
    assert 'dead_letter_reason' not in job


def test_dead_letter_switch_off_keeps_checksum_backoff(drained):
    run, _ = drained
    assert run(100000.0 - 30, ValueError('retained capture checksum mismatch')) == 60


def test_failure_kill_switch_restores_the_flat_retry(drained):
    run, live = drained
    for off in ('off', 'false', '0', 'no'):
        assert run(100000.0 - 2 * 86400, ValueError(NOT_READY), failure_env=off) == 60
    # The two switches are independent in both directions.
    assert run(100000.0 - 2 * 86400, ValueError(live.BARRIER_NOT_CLOSED), failure_env='off') == 3600
    assert run(100000.0 - 2 * 86400, ValueError(live.BARRIER_NOT_CLOSED), env='off') == 60
    assert run(100000.0 - 2 * 86400, ValueError(NOT_READY), env='off') == 900


def test_successful_admission_is_not_deferred_by_the_failure_backoff(drained, monkeypatch):
    run, live = drained
    store = MemoryStore()
    store.rows['jobs', 's'] = {
        'owner_id': 'synthetic-owner',
        'segment_id': 's',
        'state': 'record_pending',
        'available_at': 0,
        'enqueued_at': 100000.0 - 2 * 86400,
        'record_content_id': 'c0ffee' * 4,
    }

    async def admission(store, pending):
        return None  # A no-op return (for example an unchanged partial poll) is not a failure.

    monkeypatch.setattr(live, 'admit_recording', admission)
    asyncio.run(live.drain_recordings(store))
    assert store.rows['jobs', 's']['available_at'] - 100000.0 == 60


def test_kill_switch_restores_the_flat_retry(drained):
    run, live = drained
    assert run(100000.0 - 2 * 86400, ValueError(live.BARRIER_NOT_CLOSED), env='off') == 60
    assert run(100000.0 - 2 * 86400, ValueError(live.BARRIER_NOT_CLOSED)) == 3600


@pytest.mark.parametrize(
    'enqueued_at', [None, True, False, float('nan'), float('inf'), -float('inf'), 'bad', {}, 100001.0]
)
def test_unknown_or_future_enqueued_at_is_treated_as_young(drained, monkeypatch, enqueued_at):
    run, live = drained
    retry = Mock(wraps=live.barrier_retry_delay)
    monkeypatch.setattr(live, 'barrier_retry_delay', retry)
    assert run(enqueued_at, ValueError(live.BARRIER_NOT_CLOSED)) == 60
    retry.assert_called_once_with(0.0)


def test_barrier_text_matches_the_raise_site():
    from config.record_audio import BARRIER_NOT_CLOSED as shared_barrier, require_record_audio_barrier
    from utils.batch_pipeline.live import BARRIER_NOT_CLOSED

    with pytest.raises(ValueError) as raised:
        require_record_audio_barrier({'status': 'in_progress'})
    assert str(raised.value) == BARRIER_NOT_CLOSED == shared_barrier


def test_retry_line_carries_the_record_key_without_owner(drained, caplog):
    run, live = drained
    with caplog.at_level(logging.WARNING, logger=live.__name__):
        run(100000.0 - 30, ValueError(live.BARRIER_NOT_CLOSED))
    line = next(r.getMessage() for r in caplog.records if 'event=batch_live_admission outcome=retry' in r.getMessage())
    # The record content prefix is the same key the sync pending line logs.
    assert line.endswith(' record=' + ('c0ffee' * 4)[:16])
    assert 'synthetic-owner' not in line


@pytest.mark.parametrize('stage', ['discovery', 'partial'])
@pytest.mark.parametrize(
    'message',
    [
        'speaker audio listing budget exhausted',
        'raw capture manifest index budget exhausted',
        'raw capture index budget exhausted',
        'regional raw-live index budget exhausted',
    ],
)
def test_strict_inventory_overflow_stops_minute_rescans(drained, monkeypatch, stage, message):
    run, _ = drained
    monkeypatch.delenv('RECORD_DRAIN_INVENTORY_BACKOFF', raising=False)
    error = TimeoutError(message)
    assert run(99990, error, stage=stage) == 60
    assert run(99400, error, stage=stage) == 300
    # Past the first hour a fixed object count cannot clear: retry daily (SCA-6215).
    assert run(96400, error, stage=stage) == 86400
    assert run(96400, error, stage=stage, failure_env='off') == 60
    monkeypatch.setenv('RECORD_DRAIN_INVENTORY_BACKOFF', 'off')
    assert run(96400, error, stage=stage) == 60
    assert run(96400, ValueError(NOT_READY), stage='tail') == 900


@pytest.mark.parametrize('age,delay', [(0, 60), (599, 60), (600, 300), (3599, 300), (3600, 86400), (9e6, 86400)])
def test_inventory_limit_retry_delay_steps(age, delay):
    from config.record_drain import inventory_limit_retry_delay

    assert inventory_limit_retry_delay(age) == delay


def test_inventory_limit_daily_retry_leaves_tail_refusals_alone(drained):
    run, _ = drained
    # A tail that is not durable keeps the reviewed 15 min cap: it can clear on its own.
    assert run(96400, ValueError(NOT_READY), stage='tail') == 900


def test_inventory_backoff_excludes_transient_and_unrelated_timeouts(drained):
    run, _ = drained
    assert run(0, TimeoutError('deadline exceeded'), stage='discovery') == 60
    assert run(0, TimeoutError('speaker audio listing budget exhausted'), stage='staging') == 60
    assert run(0, TimeoutError('batch artifact upload deadline exceeded'), stage='partial') == 60


async def test_aged_row_counts_unchanged_tail_refusals_and_keeps_the_fifteen_minute_fallback(monkeypatch):
    """SCA-6215: an 8-day-old row with no seal wake still retries every 15 min, whatever it refuses."""
    from utils.batch_pipeline import live

    monkeypatch.setenv('RECORD_DRAIN_CONCURRENCY', '1')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'false')
    now = 100 * 86400.0
    monkeypatch.setattr(live.time, 'time', lambda: now)
    store = MemoryStore()
    store.rows['jobs', 's'] = {
        'owner_id': 'synthetic-owner',
        'segment_id': 's',
        'state': 'record_pending',
        'available_at': 0,
        'enqueued_at': now - 8 * 86400,
    }
    errors = []

    async def admission(store, pending):
        raise errors.pop(0)

    monkeypatch.setattr(live, 'admit_recording', admission)
    # First failure of an aged row: non-tail refusal, then a first tail refusal.
    for error, refusals in [
        (ValueError('retained capture not durable yet'), None),
        (live._tail_tagged(ValueError(live.TAIL_NOT_DURABLE), 'a'), 1),
        (live._tail_tagged(ValueError(live.TAIL_NOT_DURABLE), 'a'), 2),
        (live._tail_tagged(ValueError(live.TAIL_NOT_DURABLE), 'a'), 3),
        (live._tail_tagged(ValueError(live.TAIL_NOT_DURABLE), 'b'), 1),  # Changed inputs restart the count.
        (ValueError('retained capture not durable yet'), None),  # Any other outcome resets it.
    ]:
        errors.append(error)
        await live.drain_recordings(store)
        assert not errors
        row = store.rows['jobs', 's']
        assert row['available_at'] - now == 900
        assert row.get('record_tail_refusals') == refusals
        now += 900
