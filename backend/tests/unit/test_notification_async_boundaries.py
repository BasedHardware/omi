import asyncio
import inspect
import threading
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Iterator

from testing.import_isolation import load_module_fresh, stub_modules

BACKEND_DIR = Path(__file__).resolve().parents[2]


class _MessagingError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _module(name: str, **attributes: Any) -> ModuleType:
    module = ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


def _messaging_module() -> ModuleType:
    class Notification:
        def __init__(self, title: str, body: str):
            self.title = title
            self.body = body

    def constructor(**kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(**kwargs)

    return _module(
        'firebase_admin.messaging',
        Notification=Notification,
        AndroidConfig=constructor,
        AndroidNotification=constructor,
        APNSConfig=constructor,
        APNSPayload=constructor,
        Aps=constructor,
        WebpushConfig=constructor,
        WebpushNotification=constructor,
        WebpushFCMOptions=constructor,
        Message=constructor,
        send_each=lambda _messages: SimpleNamespace(responses=[]),
    )


@contextmanager
def _loaded_notifications() -> Iterator[tuple[ModuleType, ModuleType, ModuleType, dict[str, list[str]]]]:
    messaging = _messaging_module()
    auth = _module(
        'firebase_admin.auth',
        get_user=lambda _uid: SimpleNamespace(display_name='Ada', email='ada@example.com'),
    )
    firebase_admin = _module('firebase_admin', messaging=messaging, auth=auth)
    notification_db = _module(
        'database.notifications',
        get_all_tokens=lambda _uid: ['device-token'],
        remove_bulk_tokens=lambda _tokens: None,
    )
    cache_writes: dict[str, list[str]] = {'credit': [], 'silent': []}
    redis_db = _module(
        'database.redis_db',
        has_credit_limit_notification_been_sent=lambda _uid: False,
        set_credit_limit_notification_sent=lambda uid: cache_writes['credit'].append(uid),
        has_silent_user_notification_been_sent=lambda _uid: False,
        set_silent_user_notification_sent=lambda uid: cache_writes['silent'].append(uid),
    )
    database_auth = _module('database.auth', get_user_from_uid=lambda _uid: None)
    deletion_marker = _module('database.account_deletion_marker', account_deletion_blocks_user_work=lambda _uid: False)

    async def generate_notification_message(_uid: str, _name: str, _plan: str) -> tuple[str, str]:
        return 'Welcome', 'Subscription active'

    async def generate_credit_limit_notification(_uid: str, _name: str) -> tuple[str, str]:
        return 'Limit reached', 'Upgrade to continue'

    llm_notifications = _module(
        'utils.llm.notifications',
        generate_notification_message=generate_notification_message,
        generate_credit_limit_notification=generate_credit_limit_notification,
        generate_silent_user_notification=lambda _name: ('We miss you', 'Capture something today'),
    )
    stubs = {
        'firebase_admin': firebase_admin,
        'firebase_admin.messaging': messaging,
        'firebase_admin.auth': auth,
        'database.notifications': notification_db,
        'database.redis_db': redis_db,
        'database.auth': database_auth,
        'database.account_deletion_marker': deletion_marker,
        'utils.llm.notifications': llm_notifications,
    }

    with stub_modules(stubs):
        notifications = load_module_fresh(
            'utils.notifications',
            str(BACKEND_DIR / 'utils' / 'notifications.py'),
        )
        yield notifications, notification_db, messaging, cache_writes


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


def _success_response() -> SimpleNamespace:
    return SimpleNamespace(responses=[SimpleNamespace(success=True, exception=None)])


def test_subscription_notification_offloads_token_read_and_preserves_sync_api() -> None:
    with _loaded_notifications() as (notifications, notification_db, messaging, _cache_writes):
        assert not inspect.iscoroutinefunction(notifications.send_notification)
        assert inspect.iscoroutinefunction(notifications.send_notification_async)

        async def exercise() -> None:
            entered = asyncio.Event()
            release = threading.Event()
            loop = asyncio.get_running_loop()

            def blocking_token_read(_uid: str) -> list[str]:
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(timeout=2)
                return ['device-token']

            notification_db.get_all_tokens = blocking_token_read
            messaging.send_each = lambda _messages: _success_response()

            await _assert_loop_responsive_while_worker_waits(
                notifications.send_subscription_paid_personalized_notification('user-1', {'source': 'test'}),
                entered,
                release,
            )

        asyncio.run(exercise())


def test_credit_limit_notification_offloads_fcm_send_and_records_dedup() -> None:
    with _loaded_notifications() as (notifications, _notification_db, messaging, cache_writes):

        async def exercise() -> None:
            entered = asyncio.Event()
            release = threading.Event()
            loop = asyncio.get_running_loop()

            def blocking_send(_messages: list[Any]) -> SimpleNamespace:
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(timeout=2)
                return _success_response()

            messaging.send_each = blocking_send

            await _assert_loop_responsive_while_worker_waits(
                notifications.send_credit_limit_notification('user-2'),
                entered,
                release,
            )

        asyncio.run(exercise())
        assert cache_writes['credit'] == ['user-2']


def test_silent_notification_offloads_invalid_token_removal_and_preserves_fail_soft_send() -> None:
    with _loaded_notifications() as (notifications, notification_db, messaging, cache_writes):

        async def exercise() -> None:
            entered = asyncio.Event()
            release = threading.Event()
            loop = asyncio.get_running_loop()
            removed: list[dict[str, str]] = []

            messaging.send_each = lambda _messages: SimpleNamespace(
                responses=[SimpleNamespace(success=False, exception=_MessagingError('UNREGISTERED'))]
            )

            def blocking_remove(refused: dict[str, str]) -> None:
                removed.append(refused)
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(timeout=2)

            notification_db.remove_bulk_tokens = blocking_remove

            await _assert_loop_responsive_while_worker_waits(
                notifications.send_silent_user_notification('user-3'),
                entered,
                release,
            )
            assert removed == [{'device-token': 'UNREGISTERED'}]

        asyncio.run(exercise())
        assert cache_writes['silent'] == ['user-3']


def test_credit_limit_notification_keeps_fcm_failure_fail_soft() -> None:
    with _loaded_notifications() as (notifications, _notification_db, messaging, cache_writes):
        messaging.send_each = lambda _messages: (_ for _ in ()).throw(RuntimeError('fcm unavailable'))

        asyncio.run(notifications.send_credit_limit_notification('user-4'))

        assert cache_writes['credit'] == []


def test_notification_enrichment_uses_auth_and_fcm_pool_without_consuming_db_pool() -> None:
    with _loaded_notifications() as (notifications, notification_db, messaging, _cache_writes):
        calls: list[tuple[Any, Any]] = []

        async def tracking_run_blocking(executor: Any, func: Any, *args: Any, **kwargs: Any) -> Any:
            calls.append((executor, func))
            return func(*args, **kwargs)

        notifications.run_blocking = tracking_run_blocking
        messaging.send_each = lambda _messages: _success_response()

        asyncio.run(notifications.send_subscription_paid_personalized_notification('user-5'))

        assert calls == [
            (notifications.postprocess_executor, notifications._get_user),
            (notifications.db_executor, notifications.account_deletion_blocks_user_work),
            (notifications.db_executor, notification_db.get_all_tokens),
            (notifications.postprocess_executor, notifications._send_messages),
        ]


def test_async_send_counts_deliveries_and_dedup_skips_only_transient_fcm_failure():
    with _loaded_notifications() as (notifications, notification_db, messaging, writes):
        messaging.send_each = lambda messages: _success_response()
        assert asyncio.run(notifications.send_notification_async('uid', 'title', 'body')) == 1
        messaging.send_each = lambda messages: (_ for _ in ()).throw(RuntimeError('fcm outage'))
        asyncio.run(notifications.send_credit_limit_notification('uid-fail'))
        asyncio.run(notifications.send_silent_user_notification('uid-fail'))
        assert writes == {'credit': [], 'silent': []}
        notification_db.get_all_tokens = lambda uid: []
        assert asyncio.run(notifications.send_notification_async('uid', 'title', 'body')) == 0
        asyncio.run(notifications.send_credit_limit_notification('uid-notokens'))
        asyncio.run(notifications.send_silent_user_notification('uid-notokens'))
        assert writes == {'credit': ['uid-notokens'], 'silent': ['uid-notokens']}


def test_dispatcher_distinguishes_fcm_outage_from_no_devices():
    from utils.notification_dispatch import (
        NotificationDispatcher,
        NotificationDispatchStatus,
        NotificationIntent,
        NotificationKind,
    )

    with _loaded_notifications() as (_, notification_db, messaging, _writes):
        intent = NotificationIntent(
            user_id='uid', title='title', body='body', kind=NotificationKind.PAYMENT_RECOVERY, source='test'
        )
        dispatcher = NotificationDispatcher(deletion_blocks=lambda uid: False)
        messaging.send_each = lambda messages: (_ for _ in ()).throw(RuntimeError('provider offline'))
        assert dispatcher.dispatch(intent).status == NotificationDispatchStatus.FAILED
        assert asyncio.run(dispatcher.dispatch_async(intent)).status == NotificationDispatchStatus.FAILED
        notification_db.get_all_tokens = lambda uid: []
        for outcome in (dispatcher.dispatch(intent), asyncio.run(dispatcher.dispatch_async(intent))):
            assert outcome.status == NotificationDispatchStatus.DISPATCHED
            assert outcome.delivered == 0
