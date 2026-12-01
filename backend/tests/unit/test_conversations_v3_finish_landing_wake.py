"""The landing hint is a post-commit, one-task acceleration of a held End."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import fakeredis
import pytest

from config.conversations_v3 import SPEECH_LANDED_FIELD
from config import reliability_experiments
from config.reliability_experiments import ENV, MANUAL_END_LANDING_WAKE_FLAG_KEY
from utils import omi_flags, reliability_flags
from utils.conversations.v3 import finish_landing, metrics, triggers

UID = 'owner'
FINAL = 'last-recording'
FINISHING = 'finishing'
_real_measuring = finish_landing.measuring


@pytest.fixture
def projected(monkeypatch):
    pending = Mock(return_value=True)
    ordinary = Mock()
    redis = fakeredis.FakeRedis()
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    monkeypatch.setattr(triggers.store, 'mark_pending', pending)
    monkeypatch.setattr(triggers, 'enqueue_pending', ordinary)
    monkeypatch.setattr(triggers, 'task_base', lambda: 'https://tasks.example')
    monkeypatch.setattr(finish_landing, '_redis', lambda: redis)
    # A running experiment (an active rule at any percentage) measures both arms.
    monkeypatch.setattr(finish_landing, 'measuring', lambda: True)
    return pending, ordinary, redis


def first_projection(rid, landed_at=None):
    return {
        'id': rid,
        'recording': True,
        'record_projection_revision': 1,
        SPEECH_LANDED_FIELD: landed_at or datetime.now(timezone.utc),
    }


@pytest.mark.parametrize('stage_queues', [False, True])
def test_awaits_only_expected_first_projections_and_dedupes_across_minutes(monkeypatch, projected, stage_queues):
    pending, ordinary, _ = projected
    monkeypatch.setenv(ENV, MANUAL_END_LANDING_WAKE_FLAG_KEY + (',stage_queues' if stage_queues else ''))
    calls = []
    names = set()

    def submit(queue, url, name, payload, *, schedule_at):
        assert pending.call_args.args == (UID, FINAL)  # Pending is durable before dispatch.
        before = len(names)
        names.add(name)
        assert queue == ('conversations-v3-user' if stage_queues else 'conversations-v3')
        calls.append((name, payload, schedule_at))
        return len(names) > before

    monkeypatch.setattr(triggers, 'enqueue_named_task', submit)
    now = datetime.now(timezone.utc)
    until = now + timedelta(minutes=4)
    finish_landing.arm(UID, FINISHING, until, ('first', FINAL))
    triggers.committed_sync_assignment(UID, first_projection('unrelated'))
    triggers.committed_sync_assignment(UID, {**first_projection(FINAL), 'record_projection_revision': 2})
    triggers.committed_sync_assignment(UID, first_projection('first'))
    triggers.committed_sync_assignment(UID, first_projection('first'))
    assert len(calls) == 0
    assert ordinary.call_count == 4

    triggers.committed_sync_assignment(UID, first_projection(FINAL, now))
    assert len(calls) == 1
    assert ordinary.call_count == 4
    assert calls[0][1] == {
        'uid': UID,
        'finish_landed_at': now.isoformat(),
        **({'lane': 'user'} if stage_queues else {}),
    }

    # A stale pass can register the same cut again, even in another minute.
    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(calls[0][2] + 60, tz)

    monkeypatch.setattr(triggers, 'datetime', Later)
    finish_landing.arm(UID, FINISHING, until, (FINAL,))
    triggers.committed_sync_assignment(UID, first_projection(FINAL, Later.fromtimestamp(now.timestamp(), timezone.utc)))
    assert calls[0][0] == calls[1][0]
    assert calls[1][2] - calls[0][2] == 60
    assert len(names) == 1
    ordinary.assert_called_with(UID, manual_end_id=None)


@pytest.mark.parametrize('failure', ['off', 'expired', 'redis', 'dispatch'])
def test_ordinary_wake_survives_missing_or_failed_hint(monkeypatch, projected, failure):
    _, ordinary, _ = projected
    dispatch = Mock(side_effect=RuntimeError('queue unavailable'))
    monkeypatch.setattr(triggers, 'enqueue_named_task', dispatch)
    if failure != 'off':
        monkeypatch.setenv(ENV, MANUAL_END_LANDING_WAKE_FLAG_KEY)
    lifetime = -1 if failure == 'expired' else 60
    finish_landing.arm(UID, FINISHING, datetime.now(timezone.utc) + timedelta(seconds=lifetime), (FINAL,))
    if failure == 'redis':
        monkeypatch.setattr(finish_landing, '_redis', Mock(side_effect=ConnectionError('redis unavailable')))
    triggers.committed_sync_assignment(UID, first_projection(FINAL))
    assert dispatch.call_count == (failure == 'dispatch')
    ordinary.assert_called_once_with(UID, manual_end_id=None)


@pytest.mark.asyncio
async def test_landing_task_retries_busy_builder_on_shared_queue(monkeypatch):
    from fastapi import HTTPException
    from routers import conversations_v3_tasks as route

    now = datetime.now(timezone.utc)
    body = route.ReconcileRequest(uid=UID, finish_landed_at=now)
    builder = AsyncMock(side_effect=['busy', 'committed'])
    monkeypatch.setattr(route.service, 'reconcile', builder)
    with pytest.raises(HTTPException) as busy:
        await route._builder_task(body)
    assert busy.value.status_code == 503
    assert await route._builder_task(body) == {'outcome': 'committed'}
    builder.assert_awaited_with(UID, lane='background', finish_landed_at=now)


@pytest.mark.asyncio
async def test_held_cut_keeps_the_timed_wake(monkeypatch):
    from utils.conversations.v3 import outline, policy, service

    now = datetime.now(timezone.utc)
    until = now + policy.FINISH_WAIT
    enqueue = Mock()
    monkeypatch.setattr(service, 'enqueue', enqueue)
    before = metrics.FINISH_HELD._value.get()
    await service._after_projection(
        UID,
        'builder',
        'lease',
        [],
        {'finishing': {outline.HOLD_UNTIL: until, outline.HELD_TRANSCRIPTS: (FINAL,)}},
        [],
        {},
        derive=False,
        on_open=False,
        moved=set(),
        custom_timing=False,
        silence_gap=outline.SILENCE,
        lock_delay=outline.SILENCE,
        now=now,
    )
    assert metrics.FINISH_HELD._value.get() == before + 1
    enqueue.assert_called_once_with(UID, at=until)


@pytest.mark.parametrize('arm_name', ['off', 'on'])
def test_release_records_latest_awaited_landing_in_both_arms(monkeypatch, projected, arm_name):
    from utils.conversations.v3 import policy

    _, ordinary, _ = projected
    dispatch = Mock(return_value=True)
    monkeypatch.setattr(triggers, 'enqueue_named_task', dispatch)
    if arm_name == 'on':
        monkeypatch.setenv(ENV, MANUAL_END_LANDING_WAKE_FLAG_KEY)
    now = datetime.now(timezone.utc)
    cut = now - timedelta(seconds=70)
    first = now - timedelta(seconds=50)
    last = now - timedelta(seconds=42)
    held = Mock()
    release = Mock()
    monkeypatch.setattr(metrics, 'FINISH_LANDING_HELD_CUTS', held)
    monkeypatch.setattr(metrics, 'FINISH_LANDING_TO_RELEASE', release)

    until = cut + policy.FINISH_WAIT
    finish_landing.arm(UID, FINISHING, until, ('first', FINAL))
    triggers.committed_sync_assignment(UID, first_projection('first', first))
    finish_landing.arm(UID, FINISHING, until, (FINAL,))
    triggers.committed_sync_assignment(UID, first_projection(FINAL, last))
    # Later units can overwrite the stored speech clock. The receipt uses the first projection.
    recordings = {FINAL: {**first_projection(FINAL, now), 'record_projection_revision': 2}}
    # A recording's projection may extend finished_at without changing the End's identity.
    finish_landing.observe_release(UID, [(FINISHING, cut + timedelta(seconds=3))], recordings, now)
    finish_landing.observe_release(UID, [(FINISHING, cut)], recordings, now)

    held.labels.assert_called_once_with(arm_name)
    release.labels.assert_called_once_with(arm_name)
    release.labels.return_value.observe.assert_called_once_with(42)
    assert dispatch.call_count == (arm_name == 'on')
    assert ordinary.call_count == (1 if arm_name == 'on' else 2)


@pytest.mark.parametrize('revision', [0, 1, 2])
def test_release_racing_projection_callback_uses_only_first_revision(monkeypatch, projected, revision):
    from utils.conversations.v3 import policy

    now = datetime.now(timezone.utc)
    cut = now - timedelta(seconds=35)
    release = Mock()
    monkeypatch.setattr(metrics, 'FINISH_LANDING_TO_RELEASE', release)
    finish_landing.arm(UID, FINISHING, cut + policy.FINISH_WAIT, (FINAL,))
    snapshot = {**first_projection(FINAL, now - timedelta(seconds=12)), 'record_projection_revision': revision}
    finish_landing.observe_release(UID, [(FINISHING, cut)], {FINAL: snapshot}, now)
    if revision == 1:
        release.labels.assert_called_once_with('off')
        release.labels.return_value.observe.assert_called_once_with(12)
    else:
        release.labels.assert_not_called()


@pytest.fixture
def flag_store(monkeypatch):
    """Bind the real flag-store hooks over a snapshot the test sets."""
    monkeypatch.delenv(ENV, raising=False)
    reliability_flags.configure()
    try:
        yield lambda rules: monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(1, rules))
    finally:
        reliability_experiments.configure_resolver(None)
        reliability_flags.reset()


def test_no_rule_touches_no_redis_and_keeps_the_ordinary_wake(monkeypatch, projected, flag_store):
    """Deployed before the rule exists (or after it is deleted): no hint, no measurement, no Redis call."""
    _, ordinary, _ = projected
    flag_store({})
    monkeypatch.setattr(finish_landing, 'measuring', _real_measuring)
    redis = Mock(side_effect=AssertionError('redis must not be called'))
    monkeypatch.setattr(finish_landing, '_redis', redis)
    now = datetime.now(timezone.utc)
    finish_landing.arm(UID, FINISHING, now + timedelta(seconds=60), (FINAL,))
    triggers.committed_sync_assignment(UID, first_projection(FINAL))
    finish_landing.observe_release(UID, [(FINISHING, now - timedelta(seconds=30))], {}, now)
    redis.assert_not_called()
    ordinary.assert_called_once_with(UID, manual_end_id=None)


@pytest.mark.parametrize('active', [True, False])
def test_measuring_follows_the_rule_not_the_account(monkeypatch, flag_store, active):
    flag_store(
        {
            MANUAL_END_LANDING_WAKE_FLAG_KEY: omi_flags.FlagRule(
                key=MANUAL_END_LANDING_WAKE_FLAG_KEY, active=active, rollout_percentage=0.0
            )
        }
    )
    assert _real_measuring() is active
    flag_store({})
    assert _real_measuring() is False
    monkeypatch.setenv(ENV, MANUAL_END_LANDING_WAKE_FLAG_KEY)
    assert _real_measuring() is True


def test_running_without_a_bound_store_is_off(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    reliability_experiments.configure_resolver(None)
    assert reliability_experiments.running(MANUAL_END_LANDING_WAKE_FLAG_KEY) is False
