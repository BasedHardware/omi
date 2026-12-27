import asyncio
import threading
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any, Iterator

import pytest

from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules

# Imported for its cost, not its API. The job imports learned_today, which builds
# the pydantic models in models.daily_summary_payload. Without this the build lands
# inside the call phase of the fresh-module loads below and trips the fast-unit CPU
# duration guard, which measures the call phase only.
import utils.memory.learned_today  # noqa: F401

BACKEND_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _legacy_recipient_engine(monkeypatch):
    # These cases pin the legacy full-partition selector; the paged engine is opted in per test.
    monkeypatch.setenv('DAILY_SUMMARY_PAGED_COHORTS_ENABLED', 'false')


def _module(name: str, **attributes: Any) -> ModuleType:
    module = ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


@contextmanager
def _loaded_other_notifications() -> Iterator[tuple[ModuleType, ModuleType]]:
    async def no_async_work(*_args: Any, **_kwargs: Any) -> None:
        return None

    def no_db_work(*_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    notification_db = _module(
        'database.notifications',
        get_users_for_daily_summary_indexed=no_db_work,
        get_users_token_in_timezones=no_db_work,
        get_users_id_in_timezones=no_db_work,
        get_daily_summary_recipients_by_uid=no_db_work,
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
        # utils.memory.learned_today -> models.memories -> database._client pulls
        # the Firestore SDK into the import graph; the job never touches it here.
        'database._client': AutoMockModule('database._client'),
        'database.conversations': _module('database.conversations', get_conversations=lambda *_args, **_kwargs: []),
        'database.notifications': notification_db,
        'database.redis_db': _module(
            'database.redis_db',
            try_acquire_daily_summary_lock=lambda *_args: True,
            # Declines before the LLM call hand the day back instead of sitting on the 2h key.
            release_daily_summary_lock=lambda *_args: None,
            try_acquire_notifications_job_run_lock=lambda *_args, **_kwargs: True,
            try_acquire_daily_wear_lock=lambda *_args, **_kwargs: True,
            release_notifications_job_run_lock=lambda *_args, **_kwargs: None,
        ),
        'models.notification_message': _module(
            'models.notification_message',
            NotificationMessage=notification_message,
        ),
        'utils.conversations.factory': _module(
            'utils.conversations.factory',
            deserialize_conversation=lambda value: value,
            deserialize_conversations=lambda items: list(items),
        ),
        'utils.llm.external_integrations': _module(
            'utils.llm.external_integrations',
            generate_comprehensive_daily_summary=lambda *_args: {},
        ),
        'utils.notifications': _module(
            'utils.notifications',
            send_bulk_notification=no_async_work,
            send_notification_result=lambda *_args, **_kwargs: 1,
        ),
        'utils.webhooks': _module('utils.webhooks', day_summary_webhook=no_async_work),
        # The first-week silence pass reads its experiment rule there; the real module loads the Firestore SDK.
        'utils.omi_flags': _module('utils.omi_flags', resolve=lambda *_a: None, rollout_hash=lambda *_a: 0.0),
        'utils.mass_sends': _module('utils.mass_sends', skips=lambda: lambda _uid: False),
        'utils.durable_queue_metrics': _module(
            'utils.durable_queue_metrics',
            observe_oldest_ready_age=lambda *_args, **_kwargs: None,
        ),
        'database.conversation_markers': _module(
            'database.conversation_markers', ConversationMarkersUnavailable=type('Unavailable', (RuntimeError,), {})
        ),
        'database.recap_sources': _module(
            'database.recap_sources',
            OWNER='owner',
            may_be_sent=lambda *_args: True,
            usable_conversations=lambda _uid, rows: rows,
        ),
        'database.daily_summaries': _module(
            'database.daily_summaries',
            get_daily_summary_by_date=lambda *_args: None,
            create_daily_summary=lambda *_args: 'summary-id',
            was_sent=lambda *_args: False,
            mark_daily_summary_delivery_completed=lambda *_args: None,
        ),
    }

    with stub_modules(stubs):
        load_module_fresh(
            'database.durable_queue',
            str(BACKEND_DIR / 'database' / 'durable_queue.py'),
        )
        notifications = load_module_fresh(
            'utils.other.notifications',
            str(BACKEND_DIR / 'utils' / 'other' / 'notifications.py'),
        )
        yield notifications, notification_db


async def _assert_loop_responsive_while_worker_waits(
    awaitable: Any,
    entered: asyncio.Event,
    release: threading.Event,
) -> Any:
    task = asyncio.create_task(awaitable)
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        loop_tick = asyncio.Event()
        asyncio.get_running_loop().call_soon(loop_tick.set)
        await asyncio.wait_for(loop_tick.wait(), timeout=1)
        assert not task.done()
    finally:
        release.set()
    return await asyncio.wait_for(task, timeout=2)


@pytest.mark.parametrize('paged', [False, True])
def test_daily_summary_user_read_runs_off_loop_and_preserves_empty_result(monkeypatch, paged) -> None:
    monkeypatch.setenv('DAILY_SUMMARY_PAGED_COHORTS_ENABLED', 'true' if paged else 'false')
    with _loaded_other_notifications() as (notifications, notification_db):

        async def exercise() -> None:
            entered = asyncio.Event()
            release = threading.Event()
            loop = asyncio.get_running_loop()
            calls: list[tuple[list[str], int]] = []

            def blocking_read(timezones: list[str], target_hour: int, *_page: Any) -> Any:
                calls.append((timezones, target_hour))
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(timeout=2)
                return ([], None) if paged else []

            notifications._get_timezones_grouped_by_hour = lambda *_args: {8: ['UTC']}
            notification_db.get_users_for_daily_summary_indexed = blocking_read
            notification_db.get_daily_summary_recipients_page = blocking_read

            result = await _assert_loop_responsive_while_worker_waits(
                notifications.send_daily_summary_notification(),
                entered,
                release,
            )
            assert result.ok is True
            assert calls == [(['UTC'], 8)]

        asyncio.run(exercise())


def test_timezone_token_read_runs_off_loop_and_returns_tokens() -> None:
    with _loaded_other_notifications() as (notifications, notification_db):

        async def exercise() -> None:
            entered = asyncio.Event()
            release = threading.Event()
            loop = asyncio.get_running_loop()
            calls: list[list[str]] = []

            def blocking_read(timezones: list[str]) -> list[Any]:
                calls.append(timezones)
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(timeout=2)
                return [('u1', ['token-a', 'token-b'], 'Asia/Kolkata')]

            notifications._get_timezones_at_time = lambda _target: ['Asia/Kolkata']
            notification_db.get_users_id_in_timezones = blocking_read

            result = await _assert_loop_responsive_while_worker_waits(
                notifications._get_wear_recipients('08:00'),
                entered,
                release,
            )
            assert result == [('u1', ['token-a', 'token-b'], 'Asia/Kolkata')]
            assert calls == [['Asia/Kolkata']]

        asyncio.run(exercise())


def test_daily_summary_db_failure_remains_fail_soft() -> None:
    with _loaded_other_notifications() as (notifications, notification_db):
        notifications._get_timezones_grouped_by_hour = lambda *_args: {8: ['UTC']}

        def fail_read(_timezones: list[str], _target_hour: int) -> list[Any]:
            raise RuntimeError('firestore unavailable')

        notification_db.get_users_for_daily_summary_indexed = fail_read

        outcome = asyncio.run(notifications.send_daily_summary_notification())
        assert outcome.ok is False
        assert 'firestore unavailable' in (outcome.error_text or '')


def test_daily_summary_all_chunks_failed_is_a_typed_hour_reject() -> None:
    """Two timezone chunks, both raising, must not ACK the hour as an empty success."""
    with _loaded_other_notifications() as (notifications, notification_db):
        timezones = [f'tz-{index}' for index in range(31)]
        notifications._get_timezones_grouped_by_hour = lambda *_args: {8: timezones}
        calls: list[int] = []

        def fail_every_chunk(chunk: list[str], _target_hour: int) -> list[Any]:
            calls.append(len(chunk))
            raise RuntimeError('all chunks unavailable')

        notification_db.get_users_for_daily_summary_indexed = fail_every_chunk
        outcome = asyncio.run(notifications.send_daily_summary_notification())
        assert calls == [30, 1]
        assert outcome.ok is False
        assert 'all chunks unavailable' in (outcome.error_text or '')


def test_daily_summary_poison_hour_does_not_block_later_hours() -> None:
    with _loaded_other_notifications() as (notifications, notification_db):
        processed: list[int] = []

        def users_for_hour(timezones: list[str], target_hour: int) -> list[Any]:
            processed.append(target_hour)
            if target_hour == 8:
                raise RuntimeError('malformed payload')
            return []

        notifications._get_timezones_grouped_by_hour = lambda *_args: {8: ['UTC'], 9: ['US/Eastern']}
        notification_db.get_users_for_daily_summary_indexed = users_for_hour

        outcome = asyncio.run(notifications.send_daily_summary_notification())
        assert outcome.ok is False
        assert processed == [8, 9]


def test_daily_summary_hour_send_failures_are_a_typed_cron_failure() -> None:
    with _loaded_other_notifications() as (notifications, notification_db):
        notifications._get_timezones_grouped_by_hour = lambda *_args: {8: ['UTC']}
        notification_db.get_users_for_daily_summary_indexed = lambda *_args: [('uid', 'token')]

        async def fail_sends(_users: list[Any], **kwargs: Any) -> bool:
            stats = kwargs.get('stats')
            if stats is not None:
                stats.failed += 2
                stats.retry_pending += 2
            return True

        notifications._send_bulk_summary_notification = fail_sends
        outcome = asyncio.run(notifications.send_daily_summary_notification())
        assert outcome.ok is False
        assert 'user send' in (outcome.error_text or '')
