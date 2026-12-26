"""Indexed recipient selection and notifications-job run lock (#13210).

``utils.other.notifications`` pulls heavy deps at import, so this file loads it
through the sanctioned ``stub_modules`` + ``load_module_fresh`` seam (same
fixture approach as ``test_daily_summary_job_resilience.py``). The selector is
stubbed on the ``notification_db`` module object; ``get_users_for_daily_summary_indexed``
is called by attribute name and does not have to exist on the real database module.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any, Iterator, List, Tuple

import pytest

from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules

# Imported for its cost, not its API. The job imports learned_today, which builds
# pydantic models at import; paying that here keeps the fast-unit CPU duration
# guard measuring the tests rather than a one-time import.
import utils.memory.learned_today  # noqa: F401

BACKEND_DIR = Path(__file__).resolve().parents[2]

UserRow = Tuple[str, List[str], str]


def _module(name: str, **attributes: Any) -> ModuleType:
    module = ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


async def _fake_run_blocking(_executor: Any, fn: Any, *args: Any) -> Any:
    return fn(*args)


@contextmanager
def _loaded_notifications() -> Iterator[Tuple[ModuleType, ModuleType, ModuleType]]:
    async def no_async_work(*_args: Any, **_kwargs: Any) -> None:
        return None

    def no_db_work(*_args: Any, **_kwargs: Any) -> List[Any]:
        return []

    notification_db = _module(
        'database.notifications',
        get_users_for_daily_summary_indexed=no_db_work,
        get_users_token_in_timezones=no_db_work,
        get_users_id_in_timezones=no_db_work,
    )
    redis_db = _module(
        'database.redis_db',
        try_acquire_daily_summary_lock=lambda *_args: True,
        release_daily_summary_lock=lambda *_args: None,
        try_acquire_notifications_job_run_lock=lambda *_args, **_kwargs: True,
        try_acquire_daily_wear_lock=lambda *_args, **_kwargs: True,
        release_notifications_job_run_lock=lambda *_args, **_kwargs: None,
    )
    notification_message = type(
        'NotificationMessage',
        (),
        {
            '__init__': lambda self, **kwargs: self.__dict__.update(kwargs),
            'get_message_as_dict': staticmethod(lambda message: dict(message.__dict__)),
        },
    )
    stubs = {
        'database._client': AutoMockModule('database._client'),
        'database.conversations': _module('database.conversations', get_conversations=lambda *_a, **_k: []),
        'database.notifications': notification_db,
        'database.redis_db': redis_db,
        'models.notification_message': _module(
            'models.notification_message',
            NotificationMessage=notification_message,
        ),
        'utils.conversations.factory': _module(
            'utils.conversations.factory',
            deserialize_conversation=lambda v: v,
            deserialize_conversations=lambda items: list(items),
        ),
        'utils.executors': _module(
            'utils.executors',
            db_executor=object(),
            postprocess_executor=object(),
            open_loops_executor=object(),
            run_blocking=_fake_run_blocking,
        ),
        'utils.llm.external_integrations': _module(
            'utils.llm.external_integrations',
            generate_comprehensive_daily_summary=lambda *_a, **_k: {},
        ),
        'utils.notifications': _module(
            'utils.notifications',
            send_bulk_notification=no_async_work,
            send_notification_result=lambda *_a, **_k: 1,
        ),
        'utils.webhooks': _module('utils.webhooks', day_summary_webhook=no_async_work),
        # The first-week silence pass reads its experiment rule there; the real module loads the Firestore SDK.
        'utils.omi_flags': _module('utils.omi_flags', resolve=lambda *_a: None, rollout_hash=lambda *_a: 0.0),
        'utils.mass_sends': _module('utils.mass_sends', skips=lambda: lambda _uid: False),
        'database.conversation_markers': _module(
            'database.conversation_markers', ConversationMarkersUnavailable=type('Unavailable', (RuntimeError,), {})
        ),
        'database.recap_sources': _module(
            'database.recap_sources', summary_is_whole=lambda *_args: True, refuse_deleted=lambda *_args: None
        ),
        'database.daily_summaries': _module(
            'database.daily_summaries',
            get_daily_summary_by_date=lambda *_args: None,
            create_daily_summary=lambda *_args: 'summary-id',
            mark_daily_summary_delivery_completed=lambda *_args: None,
        ),
    }

    with stub_modules(stubs):
        notifications = load_module_fresh(
            'utils.other.notifications',
            str(BACKEND_DIR / 'utils' / 'other' / 'notifications.py'),
        )
        notifications._RUN_LOCK_RETRY_DELAY_SECONDS = 0
        yield notifications, notification_db, redis_db


def _rows(*uids: str) -> List[UserRow]:
    return [(uid, [f'token-{uid}'], 'UTC') for uid in uids]


def _recording_selector(label: str, rows_by_chunk0: dict[str, List[UserRow]], calls: list) -> Any:
    def selector(chunk: List[str], hour: int) -> List[UserRow]:
        calls.append((label, tuple(chunk), hour))
        return list(rows_by_chunk0.get(chunk[0], []))

    return selector


# --------------------------------------------------------------- selector dispatch


def test_indexed_selector_is_the_only_recipient_query() -> None:
    with _loaded_notifications() as (notifications, notification_db, _redis):
        calls: list = []
        notification_db.get_users_for_daily_summary_indexed = _recording_selector(
            'indexed', {'UTC': _rows('uid-indexed')}, calls
        )

        users, error, every = asyncio.run(notifications._get_users_for_daily_summary(['UTC'], 22))

        assert users == _rows('uid-indexed')
        assert error is None
        assert every is True
        assert calls == [('indexed', ('UTC',), 22)]


def test_partial_read_reports_first_error() -> None:
    with _loaded_notifications() as (notifications, notification_db, _redis):
        zones = [f'tz{i:02d}' for i in range(31)]

        def indexed(chunk: List[str], _hour: int) -> List[UserRow]:
            if 'tz30' in chunk:
                raise RuntimeError('indexed chunk failed')
            return _rows('uid-ok')

        notification_db.get_users_for_daily_summary_indexed = indexed

        users, error, every = asyncio.run(notifications._get_users_for_daily_summary(zones, 22))

        assert users == _rows('uid-ok')
        assert every is False
        assert isinstance(error, RuntimeError)
        assert str(error) == 'indexed chunk failed'


# --------------------------------------------------------------- start_cron_job lock


def _install_send_spies(notifications: ModuleType) -> list[str]:
    calls: list[str] = []

    async def fake_daily() -> None:
        calls.append('daily')

    async def fake_summary(*, run_locked: bool) -> Any:
        calls.append('summary' if run_locked else 'summary_unlocked')
        return notifications.DailySummaryCronOutcome(ok=True)

    notifications.send_daily_notification = fake_daily
    notifications.send_daily_summary_notification = fake_summary
    return calls


def test_start_cron_job_skips_when_lock_held(caplog) -> None:
    with _loaded_notifications() as (notifications, _db, redis_db):
        redis_db.try_acquire_notifications_job_run_lock = lambda *_a, **_k: False
        released: list[str] = []
        redis_db.release_notifications_job_run_lock = lambda token: released.append(token)
        calls = _install_send_spies(notifications)

        with caplog.at_level(logging.WARNING):
            asyncio.run(notifications.start_cron_job())

        assert calls == []
        assert released == []
        assert 'notifications_job_run_skipped reason=overlap' in caplog.text


def test_start_cron_job_runs_and_releases_same_token() -> None:
    with _loaded_notifications() as (notifications, _db, redis_db):
        acquired: list[str] = []
        released: list[str] = []

        def acquire(token: str, ttl: int = 55 * 60) -> bool:
            acquired.append(token)
            assert ttl == 55 * 60
            return True

        redis_db.try_acquire_notifications_job_run_lock = acquire
        redis_db.release_notifications_job_run_lock = lambda token: released.append(token)
        calls = _install_send_spies(notifications)

        asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary']
        assert acquired == released
        assert len(acquired) == 1
        assert acquired[0]


def test_start_cron_job_fails_open_when_acquire_raises(caplog) -> None:
    with _loaded_notifications() as (notifications, _db, redis_db):
        attempts: list[str] = []

        def acquire(token: str, ttl: int = 55 * 60) -> bool:
            attempts.append(token)
            raise RuntimeError('redis down')

        released: list[str] = []
        redis_db.try_acquire_notifications_job_run_lock = acquire
        redis_db.release_notifications_job_run_lock = lambda token: released.append(token)
        calls = _install_send_spies(notifications)

        with caplog.at_level(logging.WARNING):
            asyncio.run(notifications.start_cron_job())

        assert len(attempts) == 2
        assert calls == ['summary_unlocked']
        assert released == [attempts[0]]
        assert 'notifications_job_run_lock_acquire_failed' in caplog.text
        assert 'redis down' in caplog.text


def test_start_cron_job_fails_open_and_releases_lock_after_lost_acquire_reply(caplog) -> None:
    with _loaded_notifications() as (notifications, _db, redis_db):
        attempts: list[str] = []
        owner: str | None = None

        def acquire(token: str) -> bool:
            nonlocal owner
            attempts.append(token)
            if owner is not None:
                return False
            owner = token
            raise TimeoutError('Redis applied SET but the reply was lost')

        def release(token: str) -> None:
            nonlocal owner
            if owner == token:
                owner = None

        redis_db.try_acquire_notifications_job_run_lock = acquire
        redis_db.release_notifications_job_run_lock = release
        calls = _install_send_spies(notifications)

        with caplog.at_level(logging.WARNING):
            asyncio.run(notifications.start_cron_job())

        assert len(attempts) == 2 and attempts[0] == attempts[1]
        assert calls == ['summary_unlocked']
        assert owner is None
        assert 'notifications_job_run_lock_acquire_failed' in caplog.text


def test_start_cron_job_retries_acquire_once_and_runs_locked(caplog) -> None:
    """#27749: a rollout's Redis client spike must not cost the tick its run lock."""
    with _loaded_notifications() as (notifications, _db, redis_db):
        attempts: list[str] = []

        def acquire(token: str, ttl: int = 55 * 60) -> bool:
            attempts.append(token)
            if len(attempts) == 1:
                raise RuntimeError('max number of clients reached')
            return True

        released: list[str] = []
        redis_db.try_acquire_notifications_job_run_lock = acquire
        redis_db.release_notifications_job_run_lock = lambda token: released.append(token)
        calls = _install_send_spies(notifications)

        with caplog.at_level(logging.WARNING):
            asyncio.run(notifications.start_cron_job())

        assert len(attempts) == 2 and attempts[0] == attempts[1]
        assert calls == ['daily', 'summary']
        assert released == [attempts[0]]
        assert 'notifications_job_run_lock_acquire_retry' in caplog.text
        assert 'notifications_job_run_lock_acquire_failed' not in caplog.text


def test_silent_device_pass_failure_keeps_the_recap(caplog) -> None:
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def failing_pass() -> None:
            calls.append('silent_device')
            raise RuntimeError('firestore down')

        notifications.run_silent_device_push = failing_pass
        notifications.silent_device_push_mode = lambda: 'dry_run'

        with caplog.at_level(logging.ERROR):
            asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary', 'silent_device']
        assert 'silent_device_push pass failed error_type=RuntimeError' in caplog.text


def test_silent_device_pass_that_hangs_is_given_up_on_and_the_recap_still_runs(caplog) -> None:
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def hanging_pass() -> None:
            calls.append('silent_device')
            await asyncio.Event().wait()  # never set: only the job's timeout ends it

        notifications.run_silent_device_push = hanging_pass
        notifications.silent_device_push_mode = lambda: 'dry_run'
        notifications.SILENT_DEVICE_PASS_TIMEOUT_SECONDS = 0.5

        with caplog.at_level(logging.ERROR):
            asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary', 'silent_device']
        assert 'silent_device_push pass failed error_type=TimeoutError' in caplog.text


def test_the_recap_runs_beside_the_silent_device_pass_not_after_it() -> None:
    """The pass is still in flight when the recap starts and finishes: it cannot hold the recap or its clock."""
    with _loaded_notifications() as (notifications, _db, _redis):
        calls: list[str] = []
        events: dict[str, asyncio.Event] = {}

        async def fake_daily() -> None:
            calls.append('daily')
            events.update(pass_started=asyncio.Event(), recap_done=asyncio.Event())

        async def slow_recap(*, run_locked: bool) -> Any:
            calls.append('recap_started')
            await asyncio.wait_for(events['pass_started'].wait(), 5)  # the pass starts while the recap is in flight
            calls.append('recap_done')
            events['recap_done'].set()
            return notifications.DailySummaryCronOutcome(ok=True)

        async def pass_that_outlasts_the_recap() -> None:
            calls.append('pass_started')
            events['pass_started'].set()
            await events['recap_done'].wait()
            calls.append('pass_done')

        notifications.send_daily_notification = fake_daily
        notifications.send_daily_summary_notification = slow_recap
        notifications.run_silent_device_push = pass_that_outlasts_the_recap
        notifications.silent_device_push_mode = lambda: 'on'

        asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'recap_started', 'pass_started', 'recap_done', 'pass_done']


def test_a_recap_that_raises_still_waits_for_the_silent_device_pass() -> None:
    with _loaded_notifications() as (notifications, _db, redis_db):
        released: list[str] = []
        redis_db.release_notifications_job_run_lock = lambda token: released.append(token)
        calls = _install_send_spies(notifications)

        async def failing_recap(*, run_locked: bool) -> Any:
            raise RuntimeError('recap failed')

        async def the_pass() -> None:
            await asyncio.sleep(0)
            calls.append('silent_device')

        notifications.send_daily_summary_notification = failing_recap
        notifications.run_silent_device_push = the_pass
        notifications.silent_device_push_mode = lambda: 'on'

        with pytest.raises(RuntimeError, match='recap failed'):
            asyncio.run(notifications.start_cron_job())

        # The run lock is let go only after the pass ended, so the next run cannot overlap it.
        assert calls == ['daily', 'silent_device'] and len(released) == 1


@pytest.mark.parametrize('value', [None, '', 'off', 'OFF', 'onn', 'true'])
def test_silent_device_pass_is_not_scheduled_while_off(monkeypatch, value) -> None:
    if value is None:
        monkeypatch.delenv('SILENT_DEVICE_PUSH_MODE', raising=False)
    else:
        monkeypatch.setenv('SILENT_DEVICE_PUSH_MODE', value)
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        def pass_called():  # recorded at the call, before any task could be scheduled
            calls.append('silent_device')
            return asyncio.sleep(0)

        notifications.run_silent_device_push = pass_called
        asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary']


def test_silent_device_pass_is_skipped_without_the_run_lock() -> None:
    with _loaded_notifications() as (notifications, _db, redis_db):

        def acquire(_token: str, ttl: int = 55 * 60) -> bool:
            raise RuntimeError('redis down')

        redis_db.try_acquire_notifications_job_run_lock = acquire
        calls = _install_send_spies(notifications)

        async def spy_pass() -> None:
            calls.append('silent_device')

        notifications.run_silent_device_push = spy_pass
        asyncio.run(notifications.start_cron_job())

        assert calls == ['summary_unlocked']


def test_trial_decline_pass_runs_after_the_silent_device_pass_in_the_same_task() -> None:
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def silent_pass() -> None:
            await asyncio.sleep(0)
            calls.append('silent_device')

        async def trial_pass() -> None:
            calls.append('trial_decline')

        notifications.run_silent_device_push = silent_pass
        notifications.silent_device_push_mode = lambda: 'on'
        notifications.run_trial_decline_deferred_push = trial_pass
        notifications.trial_decline_push_mode = lambda: 'dry_run'
        asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary', 'silent_device', 'trial_decline']


@pytest.mark.parametrize('trial_mode', ['off', 'on'])
def test_the_recap_starts_at_the_same_point_with_the_trial_decline_pass_on_or_off(trial_mode) -> None:
    """The recap starts before either pass can run, whatever the trial switch says."""
    with _loaded_notifications() as (notifications, _db, _redis):
        calls: list[str] = []

        async def fake_daily() -> None:
            calls.append('daily')

        async def recap(*, run_locked: bool) -> Any:
            calls.append('recap_started')
            await asyncio.sleep(0)
            return notifications.DailySummaryCronOutcome(ok=True)

        async def silent_pass() -> None:
            calls.append('silent_device')

        async def trial_pass() -> None:
            calls.append('trial_decline')

        notifications.send_daily_notification = fake_daily
        notifications.send_daily_summary_notification = recap
        notifications.run_silent_device_push = silent_pass
        notifications.silent_device_push_mode = lambda: 'on'
        notifications.run_trial_decline_deferred_push = trial_pass
        notifications.trial_decline_push_mode = lambda: trial_mode
        asyncio.run(notifications.start_cron_job())

        expected = ['daily', 'recap_started', 'silent_device']
        assert calls == (expected + ['trial_decline'] if trial_mode == 'on' else expected)


def test_trial_decline_pass_is_skipped_without_the_run_lock() -> None:
    with _loaded_notifications() as (notifications, _db, redis_db):

        def acquire(_token: str, ttl: int = 55 * 60) -> bool:
            raise RuntimeError('redis down')

        redis_db.try_acquire_notifications_job_run_lock = acquire
        calls = _install_send_spies(notifications)

        async def spy_pass() -> None:
            calls.append('trial_decline')

        notifications.run_trial_decline_deferred_push = spy_pass
        notifications.trial_decline_push_mode = lambda: 'on'
        asyncio.run(notifications.start_cron_job())

        assert calls == ['summary_unlocked']


def test_a_failing_silent_pass_still_runs_the_trial_decline_pass_and_its_failure_keeps_the_recap(caplog) -> None:
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def failing_silent() -> None:
            raise RuntimeError('firestore down')

        async def failing_trial() -> None:
            calls.append('trial_decline')
            raise RuntimeError('redis down')

        notifications.run_silent_device_push = failing_silent
        notifications.silent_device_push_mode = lambda: 'on'
        notifications.run_trial_decline_deferred_push = failing_trial
        notifications.trial_decline_push_mode = lambda: 'on'
        with caplog.at_level(logging.ERROR):
            asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary', 'trial_decline']
        assert 'silent_device_push pass failed error_type=RuntimeError' in caplog.text
        assert 'trial_decline_deferred_push pass failed error_type=RuntimeError' in caplog.text


def test_a_trial_decline_pass_that_hangs_is_given_up_on_and_the_lock_is_released(caplog) -> None:
    with _loaded_notifications() as (notifications, _db, redis_db):
        released: list[str] = []
        redis_db.release_notifications_job_run_lock = lambda token: released.append(token)
        calls = _install_send_spies(notifications)

        async def hanging_pass() -> None:
            calls.append('trial_decline')
            await asyncio.Event().wait()  # never set: only the job's timeout ends it

        notifications.run_trial_decline_deferred_push = hanging_pass
        notifications.trial_decline_push_mode = lambda: 'on'
        notifications.TRIAL_DECLINE_PASS_TIMEOUT_SECONDS = 0.5

        with caplog.at_level(logging.ERROR):
            asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary', 'trial_decline'] and len(released) == 1
        assert 'trial_decline_deferred_push pass failed error_type=TimeoutError' in caplog.text


def test_a_silent_pass_that_timed_out_skips_the_trial_pass_so_workers_stay_at_8(caplog) -> None:
    """The timed-out silent pass may still hold its 8 workers; the trial pass must not add 8 more."""
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def hanging_silent() -> None:
            await asyncio.Event().wait()

        async def trial_pass() -> None:
            calls.append('trial_decline')

        notifications.run_silent_device_push = hanging_silent
        notifications.silent_device_push_mode = lambda: 'on'
        notifications.SILENT_DEVICE_PASS_TIMEOUT_SECONDS = 0.5
        notifications.run_trial_decline_deferred_push = trial_pass
        notifications.trial_decline_push_mode = lambda: 'on'

        with caplog.at_level(logging.WARNING):
            asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary']
        assert 'trial_decline_deferred_push pass skipped reason=silent_pass_timed_out' in caplog.text


def test_the_trial_decline_pass_is_off_unless_its_switch_names_a_mode(monkeypatch) -> None:
    monkeypatch.delenv('TRIAL_DECLINE_PUSH_MODE', raising=False)
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        def pass_called():
            calls.append('trial_decline')
            return asyncio.sleep(0)

        notifications.run_trial_decline_deferred_push = pass_called
        asyncio.run(notifications.start_cron_job())
        assert calls == ['daily', 'summary']


def test_send_daily_wear_disabled_does_not_bulk_send() -> None:
    with _loaded_notifications() as (notifications, _db, _redis):
        sent: list[object] = []

        async def fake_bulk(*_a: Any, **_k: Any) -> None:
            sent.append(1)

        notifications.send_bulk_notification = fake_bulk
        asyncio.run(notifications.send_daily_notification())
        assert sent == []


def test_send_daily_wear_caps_one_send_per_uid(caplog) -> None:
    with _loaded_notifications() as (notifications, db, redis_db):
        notifications.should_send_wear_device_reminder = lambda: True
        notifications._get_timezones_at_time = lambda _t: ['America/New_York']
        db.get_users_id_in_timezones = lambda _chunk: [
            ('u1', ['t1'], 'America/New_York'),
            ('u2', [], 'America/New_York'),
            ('u3', ['t3a', 't3b'], 'America/New_York'),
            ('asked-for-deletion', ['t4'], 'America/New_York'),
        ]
        notifications.mass_sends.skips = lambda: {'asked-for-deletion'}.__contains__
        held: list[str] = []

        def wear_lock(uid: str, _date: str, ttl: int = 60 * 60 * 24) -> bool:
            assert ttl == 60 * 60 * 24
            if uid in held:
                return False
            held.append(uid)
            return True

        redis_db.try_acquire_daily_wear_lock = wear_lock
        sent: list[list[str]] = []

        async def fake_bulk(tokens: list[str], title: str, body: str) -> None:
            sent.append(list(tokens))
            assert title == 'omi says'

        notifications.send_bulk_notification = fake_bulk

        with caplog.at_level(logging.INFO):
            asyncio.run(notifications.send_daily_notification())
            asyncio.run(notifications.send_daily_notification())

        assert sent == [['t1', 't3a', 't3b']]
        assert held == ['u1', 'u3']
        assert 'notification_blast kind=wear users=2 tokens=3' in caplog.text


def _summary_ready_module():
    import utils.other.summary_ready_push as summary_ready

    return summary_ready


@pytest.mark.parametrize('mode', ['off', 'on'])
def test_recap_starts_and_ends_the_same_with_the_summary_ready_pass_on_or_off(monkeypatch, mode) -> None:
    """The side passes run in one task beside the recap: silent first, then summary-ready, never ahead of it."""
    summary_ready = _summary_ready_module()
    monkeypatch.setenv(summary_ready.MODE_ENV, mode)
    with _loaded_notifications() as (notifications, _db, _redis):
        calls: list[str] = []
        events: dict[str, asyncio.Event] = {}

        async def fake_daily() -> None:
            calls.append('daily')
            events.update(silent_started=asyncio.Event(), recap_done=asyncio.Event())

        async def recap(*, run_locked: bool) -> Any:
            calls.append('recap_started')
            await asyncio.wait_for(events['silent_started'].wait(), 5)
            calls.append('recap_done')
            events['recap_done'].set()
            return notifications.DailySummaryCronOutcome(ok=True)

        async def silent_pass() -> None:
            calls.append('silent_started')
            events['silent_started'].set()
            await events['recap_done'].wait()
            calls.append('silent_done')

        async def summary_pass(now: Any = None) -> None:
            calls.append('summary_ready')

        notifications.send_daily_notification = fake_daily
        notifications.send_daily_summary_notification = recap
        notifications.run_silent_device_push = silent_pass
        notifications.silent_device_push_mode = lambda: 'on'
        monkeypatch.setattr(summary_ready, 'run_summary_ready_push', summary_pass)

        asyncio.run(notifications.start_cron_job())

        expected = ['daily', 'recap_started', 'silent_started', 'recap_done', 'silent_done']
        assert calls == expected + (['summary_ready'] if mode == 'on' else [])


def test_summary_ready_pass_failure_keeps_the_recap(monkeypatch, caplog) -> None:
    summary_ready = _summary_ready_module()
    monkeypatch.setenv(summary_ready.MODE_ENV, 'dry_run')
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def failing_pass(now: Any = None) -> None:
            calls.append('summary_ready')
            raise RuntimeError('firestore down')

        monkeypatch.setattr(summary_ready, 'run_summary_ready_push', failing_pass)
        with caplog.at_level(logging.ERROR):
            asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary', 'summary_ready']
        assert 'summary_ready_push pass failed error_type=RuntimeError' in caplog.text


def test_summary_ready_pass_is_skipped_without_the_run_lock(monkeypatch) -> None:
    summary_ready = _summary_ready_module()
    monkeypatch.setenv(summary_ready.MODE_ENV, 'on')
    with _loaded_notifications() as (notifications, _db, redis_db):

        def acquire(_token: str, ttl: int = 55 * 60) -> bool:
            raise RuntimeError('redis down')

        redis_db.try_acquire_notifications_job_run_lock = acquire
        calls = _install_send_spies(notifications)

        async def spy_pass(now: Any = None) -> None:
            calls.append('summary_ready')

        monkeypatch.setattr(summary_ready, 'run_summary_ready_push', spy_pass)
        asyncio.run(notifications.start_cron_job())

        assert calls == ['summary_unlocked']


@pytest.mark.parametrize('value', [None, '', 'off', 'onn', 'true'])
def test_summary_ready_pass_reads_nothing_while_off(monkeypatch, value) -> None:
    summary_ready = _summary_ready_module()
    if value is None:
        monkeypatch.delenv(summary_ready.MODE_ENV, raising=False)
    else:
        monkeypatch.setenv(summary_ready.MODE_ENV, value)
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        def pass_called(now: Any = None):
            calls.append('summary_ready')
            return asyncio.sleep(0)

        monkeypatch.setattr(summary_ready, 'run_summary_ready_push', pass_called)
        asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary']


@pytest.mark.parametrize('silent_hangs', [False, True])
def test_all_three_passes_run_in_order_and_only_the_trial_pass_skips_after_a_silent_timeout(
    monkeypatch, silent_hangs
) -> None:
    import utils.other.summary_ready_push as summary_ready

    monkeypatch.setenv(summary_ready.MODE_ENV, 'on')
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def silent_pass() -> None:
            calls.append('silent_device')
            if silent_hangs:
                await asyncio.Event().wait()

        async def trial_pass() -> None:
            calls.append('trial_decline')

        async def summary_pass(now=None) -> None:
            calls.append('summary_ready')

        notifications.run_silent_device_push = silent_pass
        notifications.silent_device_push_mode = lambda: 'on'
        notifications.SILENT_DEVICE_PASS_TIMEOUT_SECONDS = 0.5
        notifications.run_trial_decline_deferred_push = trial_pass
        notifications.trial_decline_push_mode = lambda: 'on'
        monkeypatch.setattr(summary_ready, 'run_summary_ready_push', summary_pass)

        asyncio.run(notifications.start_cron_job())

        passes = ['silent_device'] + ([] if silent_hangs else ['trial_decline']) + ['summary_ready']
        assert calls == ['daily', 'summary'] + passes


@pytest.mark.parametrize('mode, ran', [('off', False), ('dry_run', True), ('on', True)])
def test_first_week_silence_pass_runs_last_and_only_when_switched_on(monkeypatch, mode, ran) -> None:
    import utils.other.first_week_silence_push as first_week
    import utils.other.summary_ready_push as summary_ready

    monkeypatch.setenv(summary_ready.MODE_ENV, 'on')
    monkeypatch.setenv(first_week.MODE_ENV, mode)
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def summary_pass(now=None) -> None:
            calls.append('summary_ready')

        async def first_week_pass(now=None) -> None:
            calls.append('first_week_silence')
            raise RuntimeError('firestore down')  # a failure costs neither the recap nor the job

        monkeypatch.setattr(summary_ready, 'run_summary_ready_push', summary_pass)
        monkeypatch.setattr(first_week, 'run_first_week_silence_push', first_week_pass)

        asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary', 'summary_ready'] + (['first_week_silence'] if ran else [])


@pytest.mark.parametrize('mode, ran', [('off', False), ('dry_run', True), ('on', True)])
def test_skip_day_silence_pass_runs_after_the_first_week_pass_and_only_when_switched_on(monkeypatch, mode, ran) -> None:
    import utils.other.first_week_silence_push as first_week
    import utils.other.skip_day_silence_push as skip_day
    import utils.other.summary_ready_push as summary_ready

    monkeypatch.setenv(summary_ready.MODE_ENV, 'on')
    monkeypatch.setenv(first_week.MODE_ENV, 'dry_run')
    monkeypatch.setenv(skip_day.MODE_ENV, mode)
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def summary_pass(now=None) -> None:
            calls.append('summary_ready')

        async def first_week_pass(now=None) -> None:
            calls.append('first_week_silence')
            raise RuntimeError('firestore down')  # costs the next pass nothing

        async def skip_day_pass(now=None) -> None:
            calls.append('skip_day_silence')
            raise RuntimeError('redis down')  # a failure costs neither the recap nor the job

        monkeypatch.setattr(summary_ready, 'run_summary_ready_push', summary_pass)
        monkeypatch.setattr(first_week, 'run_first_week_silence_push', first_week_pass)
        monkeypatch.setattr(skip_day, 'run_skip_day_silence_push', skip_day_pass)

        asyncio.run(notifications.start_cron_job())

        passes = ['summary_ready', 'first_week_silence'] + (['skip_day_silence'] if ran else [])
        assert calls == ['daily', 'summary'] + passes


def test_a_first_week_pass_that_timed_out_skips_the_skip_day_pass(monkeypatch, caplog) -> None:
    """The timed-out first-week pass may still hold its workers; the skip-day pass must not add more."""
    import utils.other.first_week_silence_push as first_week
    import utils.other.skip_day_silence_push as skip_day

    monkeypatch.setenv(first_week.MODE_ENV, 'dry_run')
    monkeypatch.setenv(skip_day.MODE_ENV, 'dry_run')
    monkeypatch.setattr(first_week, 'PASS_TIMEOUT_SECONDS', 0.5)
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def hanging_first_week(now=None) -> None:
            calls.append('first_week_silence')
            await asyncio.Event().wait()  # never set: only the pass's timeout ends it

        async def skip_day_pass(now=None) -> None:
            calls.append('skip_day_silence')

        monkeypatch.setattr(first_week, 'run_first_week_silence_push', hanging_first_week)
        monkeypatch.setattr(skip_day, 'run_skip_day_silence_push', skip_day_pass)

        with caplog.at_level(logging.WARNING):
            asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary', 'first_week_silence']
        assert 'first_week_silence_push pass failed error_type=TimeoutError' in caplog.text
        assert 'skip_day_silence_push pass skipped reason=first_week_pass_timed_out' in caplog.text


@pytest.mark.parametrize('mode, ran', [('off', False), ('dry_run', True), ('on', True)])
def test_wear_reactivation_pass_runs_last_and_only_when_its_rule_is_active(monkeypatch, mode, ran) -> None:
    import utils.other.first_week_silence_push as first_week
    import utils.other.skip_day_silence_push as skip_day
    import utils.other.wear_reactivation as reactivation

    monkeypatch.setenv(first_week.MODE_ENV, 'dry_run')
    monkeypatch.setenv(skip_day.MODE_ENV, 'dry_run')
    monkeypatch.setattr(reactivation, 'settings', lambda: (mode, 3000))
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def first_week_pass(now=None) -> None:
            calls.append('first_week_silence')

        async def skip_day_pass(now=None) -> None:
            calls.append('skip_day_silence')
            raise RuntimeError('redis down')  # costs the next pass nothing

        async def reactivation_pass(now=None) -> None:
            calls.append('wear_reactivation')
            raise RuntimeError('firestore down')  # a failure costs neither the recap nor the job

        monkeypatch.setattr(first_week, 'run_first_week_silence_push', first_week_pass)
        monkeypatch.setattr(skip_day, 'run_skip_day_silence_push', skip_day_pass)
        monkeypatch.setattr(reactivation, 'run_wear_reactivation', reactivation_pass)

        asyncio.run(notifications.start_cron_job())

        passes = ['first_week_silence', 'skip_day_silence'] + (['wear_reactivation'] if ran else [])
        assert calls == ['daily', 'summary'] + passes


def test_a_first_week_pass_that_timed_out_skips_the_wear_reactivation_pass(monkeypatch) -> None:
    """The timed-out first-week pass may still hold its workers; no later pass adds more."""
    import utils.other.first_week_silence_push as first_week
    import utils.other.wear_reactivation as reactivation

    monkeypatch.setenv(first_week.MODE_ENV, 'dry_run')
    monkeypatch.setattr(first_week, 'PASS_TIMEOUT_SECONDS', 0.5)
    monkeypatch.setattr(reactivation, 'settings', lambda: ('on', 3000))
    with _loaded_notifications() as (notifications, _db, _redis):
        calls = _install_send_spies(notifications)

        async def hanging_first_week(now=None) -> None:
            calls.append('first_week_silence')
            await asyncio.Event().wait()  # never set: only the pass's timeout ends it

        async def reactivation_pass(now=None) -> None:
            calls.append('wear_reactivation')

        monkeypatch.setattr(first_week, 'run_first_week_silence_push', hanging_first_week)
        monkeypatch.setattr(reactivation, 'run_wear_reactivation', reactivation_pass)

        asyncio.run(notifications.start_cron_job())

        assert calls == ['daily', 'summary', 'first_week_silence']
