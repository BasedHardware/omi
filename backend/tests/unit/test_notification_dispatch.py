import logging
import asyncio
from types import ModuleType

from testing.import_isolation import stub_modules
from utils.notification_dispatch import dispatch_action_item_reminder
from datetime import datetime, timezone

import pytest

from utils import notification_dispatch as notification_dispatch_module
from utils.notification_dispatch import (
    APP_NOTIFICATION_LIMIT,
    APP_NOTIFICATION_RATE_LIMIT_POLICY,
    APP_NOTIFICATION_WINDOW_SECONDS,
    NotificationDispatchStatus,
    NotificationDispatcher,
    NotificationIntent,
    NotificationPolicy,
)


@pytest.fixture(autouse=True)
def _allow_test_users_through_deletion_fence(monkeypatch):
    monkeypatch.setattr(notification_dispatch_module, 'account_deletion_blocks_user_work', lambda _uid: False)


class _RateLimitReserve:
    def __init__(self) -> None:
        self.counts: dict[tuple[str, str], int] = {}
        self.calls: list[tuple[str, str, int, int]] = []

    def __call__(self, key: str, policy: str, limit: int, window: int) -> tuple[bool, int, int]:
        self.calls.append((key, policy, limit, window))
        bucket = (key, policy)
        count = self.counts.get(bucket, 0)
        if count >= limit:
            return False, 0, 177
        count += 1
        self.counts[bucket] = count
        return True, limit - count, 177


def _intent(
    *,
    user_id: str = 'user-1',
    app_id: str = 'calendar',
    policy: NotificationPolicy = NotificationPolicy.EXTERNAL_APP_HOURLY,
) -> NotificationIntent:
    return NotificationIntent.app_integration(
        user_id=user_id,
        app_name='Calendar',
        app_id=app_id,
        message='Your event starts soon',
        source='test',
        policy=policy,
    )


def _noon_utc() -> datetime:
    return datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc)


def test_external_app_policy_delivers_full_quota_then_suppresses() -> None:
    reserve = _RateLimitReserve()
    deliveries: list[tuple[object, ...]] = []
    dispatcher = NotificationDispatcher(
        reserve=reserve, sync_delivery=lambda *args: deliveries.append(args), clock=_noon_utc
    )

    outcomes = [dispatcher.dispatch(_intent()) for _ in range(APP_NOTIFICATION_LIMIT + 1)]

    assert [outcome.status for outcome in outcomes[:APP_NOTIFICATION_LIMIT]] == [
        NotificationDispatchStatus.DISPATCHED
    ] * APP_NOTIFICATION_LIMIT
    assert outcomes[-1].status == NotificationDispatchStatus.SUPPRESSED
    assert len(deliveries) == APP_NOTIFICATION_LIMIT
    assert outcomes[0].rate_limit is not None
    assert outcomes[0].rate_limit.headers() == {
        'X-RateLimit-Limit': str(APP_NOTIFICATION_LIMIT),
        'X-RateLimit-Remaining': str(APP_NOTIFICATION_LIMIT - 1),
        'X-RateLimit-Reset': '177',
    }
    assert outcomes[-1].rate_limit is not None
    assert outcomes[-1].rate_limit.headers()['Retry-After'] == '177'
    assert reserve.calls[0] == (
        'calendar:user-1:2026-08-30-12',
        APP_NOTIFICATION_RATE_LIMIT_POLICY,
        APP_NOTIFICATION_LIMIT,
        APP_NOTIFICATION_WINDOW_SECONDS,
    )


def test_external_app_policy_isolated_by_app_and_user() -> None:
    reserve = _RateLimitReserve()
    deliveries: list[tuple[object, ...]] = []
    dispatcher = NotificationDispatcher(
        reserve=reserve, sync_delivery=lambda *args: deliveries.append(args), clock=_noon_utc
    )

    for _ in range(APP_NOTIFICATION_LIMIT):
        assert dispatcher.dispatch(_intent()).status == NotificationDispatchStatus.DISPATCHED

    assert dispatcher.dispatch(_intent(app_id='tasks')).status == NotificationDispatchStatus.DISPATCHED
    assert dispatcher.dispatch(_intent(user_id='user-2')).status == NotificationDispatchStatus.DISPATCHED
    assert len(deliveries) == APP_NOTIFICATION_LIMIT + 2


def test_external_app_policy_expires_at_next_utc_hour() -> None:
    reserve = _RateLimitReserve()
    dispatcher = NotificationDispatcher(
        reserve=reserve,
        sync_delivery=lambda *_args: None,
        clock=lambda: datetime(2026, 8, 30, 12, 45, tzinfo=timezone.utc),
    )

    dispatcher.dispatch(_intent())

    assert reserve.calls[0] == (
        'calendar:user-1:2026-08-30-12',
        APP_NOTIFICATION_RATE_LIMIT_POLICY,
        APP_NOTIFICATION_LIMIT,
        15 * 60,
    )


def test_internal_app_notification_bypasses_external_quota() -> None:
    reserve = _RateLimitReserve()
    deliveries: list[tuple[object, ...]] = []
    dispatcher = NotificationDispatcher(reserve=reserve, sync_delivery=lambda *args: deliveries.append(args))

    outcome = dispatcher.dispatch(_intent(policy=NotificationPolicy.DIRECT))

    assert outcome.status == NotificationDispatchStatus.DISPATCHED
    assert outcome.rate_limit is None
    assert reserve.calls == []
    assert len(deliveries) == 1


def test_pending_deletion_suppresses_sync_and_async_notifications() -> None:
    deliveries: list[str] = []

    async def async_delivery(*_args: object) -> None:
        deliveries.append('async')

    dispatcher = NotificationDispatcher(
        sync_delivery=lambda *_args: deliveries.append('sync'),
        async_delivery=async_delivery,
        deletion_blocks=lambda uid: uid == 'user-1',
    )

    sync_result = dispatcher.dispatch(_intent())

    async def dispatch_async():
        return await dispatcher.dispatch_async(_intent(policy=NotificationPolicy.DIRECT))

    async_result = asyncio.run(dispatch_async())

    assert sync_result.status == NotificationDispatchStatus.SUPPRESSED
    assert sync_result.reason == 'account_pending_deletion'
    assert async_result.status == NotificationDispatchStatus.SUPPRESSED
    assert async_result.reason == 'account_pending_deletion'
    assert deliveries == []


def test_notification_authority_failure_suppresses_delivery() -> None:
    deliveries: list[object] = []

    def unavailable(_uid: str) -> bool:
        raise RuntimeError('synthetic marker outage')

    dispatcher = NotificationDispatcher(
        sync_delivery=lambda *args: deliveries.append(args),
        deletion_blocks=unavailable,
    )

    result = dispatcher.dispatch(_intent())

    assert result.status == NotificationDispatchStatus.SUPPRESSED
    assert result.reason == 'deletion_authority_unavailable'
    assert deliveries == []


def test_app_intent_preserves_plugin_attribution_and_navigation() -> None:
    intent = NotificationIntent.app_integration(
        user_id='user-1',
        app_name='Calendar',
        app_id='app-123',
        message='Hello',
        target='main',
        source='test',
    )

    assert intent.title == 'Calendar says'
    assert intent.data['plugin_id'] == 'app-123'
    assert intent.data['navigate_to'] == '/chat/omi'
    assert 'app_id' not in intent.data


def test_delivery_failure_is_observable_without_logging_content(caplog: pytest.LogCaptureFixture) -> None:
    def fail(*_args: object) -> None:
        raise RuntimeError('transport unavailable')

    dispatcher = NotificationDispatcher(sync_delivery=fail)
    intent = _intent(policy=NotificationPolicy.DIRECT)

    with caplog.at_level(logging.ERROR):
        outcome = dispatcher.dispatch(intent)

    assert outcome.status == NotificationDispatchStatus.FAILED
    assert outcome.reason == 'delivery_failed'
    assert 'transport unavailable' in caplog.text
    assert intent.body not in caplog.text


@pytest.mark.asyncio
async def test_async_dispatch_uses_async_transport() -> None:
    deliveries: list[tuple[object, ...]] = []

    async def deliver(*args: object) -> None:
        deliveries.append(args)

    dispatcher = NotificationDispatcher(async_delivery=deliver)
    outcome = await dispatcher.dispatch_async(_intent(policy=NotificationPolicy.DIRECT))

    assert outcome.status == NotificationDispatchStatus.DISPATCHED
    assert len(deliveries) == 1


def test_refresh_reminder_uses_existing_silent_transport():
    calls = []
    transport = ModuleType('utils.notifications')
    transport.send_action_item_data_message = lambda *args, **kwargs: calls.append((args, kwargs))
    with stub_modules({'utils.notifications': transport}):
        result = dispatch_action_item_reminder(
            user_id='synthetic', action_item_id='task', description='Synthetic task', due_at='2026-10-03T00:00:00+00:00'
        )
    assert result.status == NotificationDispatchStatus.DISPATCHED
    assert calls == [
        (
            ('synthetic', 'task', 'Synthetic task', '2026-10-03T00:00:00+00:00'),
            {'completed': False, 'status': None, 'deleted': False},
        )
    ]


def test_merge_completion_preserves_data_only_background_transport():
    from utils.notification_dispatch import dispatch_merge_completed

    calls = []
    transport = ModuleType('utils.notifications')
    transport.send_merge_completed_message = lambda *args: calls.append(args)
    with stub_modules({'utils.notifications': transport}):
        result = dispatch_merge_completed('synthetic', 'survivor', ['source-a', 'source-b'])
    assert result.status == NotificationDispatchStatus.DISPATCHED
    assert calls == [('synthetic', 'survivor', ['source-a', 'source-b'])]


@pytest.mark.parametrize('asynchronous', [False, True])
@pytest.mark.parametrize('failed', [False, True])
def test_failed_delivery_refunds_only_its_original_hour(monkeypatch, asynchronous, failed):
    from database import redis_db

    reserved = _RateLimitReserve()
    refunds = []
    monkeypatch.setattr(redis_db, 'release_rate_limit', lambda *args: refunds.append(args))
    times = iter([_noon_utc(), _noon_utc().replace(hour=13)])

    def send(*args):
        if failed:
            raise RuntimeError('transport offline')
        return 0

    async def send_async(*args):
        return send(*args)

    dispatcher = NotificationDispatcher(
        reserve=reserved, sync_delivery=send, async_delivery=send_async, clock=lambda: next(times)
    )
    result = asyncio.run(dispatcher.dispatch_async(_intent())) if asynchronous else dispatcher.dispatch(_intent())
    assert result.status == (NotificationDispatchStatus.FAILED if failed else NotificationDispatchStatus.DISPATCHED)
    assert refunds == ([reserved.calls[0][:2]] if failed else [])
