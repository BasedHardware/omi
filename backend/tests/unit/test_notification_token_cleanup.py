from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Iterator
from unittest.mock import MagicMock

from firebase_admin import messaging as firebase_messaging

from testing.import_isolation import load_module_fresh, stub_modules

BACKEND_DIR = Path(__file__).resolve().parents[2]


class _FakeMessagingException(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class _FakeResponse:
    def __init__(self, success: bool, exception: Exception | None = None):
        self.success = success
        self.exception = exception


class _FakeBatchResponse:
    def __init__(self, responses: list[_FakeResponse]):
        self.responses = responses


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
        send_each=MagicMock(),
    )


@contextmanager
def _loaded_notifications() -> Iterator[tuple[ModuleType, ModuleType, ModuleType]]:
    messaging = _messaging_module()
    auth = _module('firebase_admin.auth', get_user=MagicMock())
    notification_db = _module(
        'database.notifications',
        get_all_tokens=MagicMock(),
        remove_bulk_tokens=MagicMock(),
    )
    stubs = {
        'firebase_admin': _module('firebase_admin', messaging=messaging, auth=auth),
        'firebase_admin.messaging': messaging,
        'firebase_admin.auth': auth,
        'database.notifications': notification_db,
        'database.account_deletion_marker': _module(
            'database.account_deletion_marker',
            account_deletion_blocks_user_work=MagicMock(return_value=False),
        ),
        'database.redis_db': _module(
            'database.redis_db',
            set_credit_limit_notification_sent=MagicMock(),
            has_credit_limit_notification_been_sent=MagicMock(),
            set_silent_user_notification_sent=MagicMock(),
            has_silent_user_notification_been_sent=MagicMock(),
        ),
        'database.auth': _module('database.auth', get_user_from_uid=MagicMock()),
        'utils.llm.notifications': _module(
            'utils.llm.notifications',
            generate_notification_message=MagicMock(),
            generate_credit_limit_notification=MagicMock(),
            generate_silent_user_notification=MagicMock(),
        ),
    }

    with stub_modules(stubs):
        notifications = load_module_fresh(
            'utils.notifications',
            str(BACKEND_DIR / 'utils' / 'notifications.py'),
        )
        yield notifications, notification_db, messaging


def test_send_notification_removes_not_found_tokens() -> None:
    with _loaded_notifications() as (notifications, notification_db, messaging):
        tokens = ['dead-token', 'live-token']
        notification_db.get_all_tokens.return_value = tokens
        messaging.send_each.return_value = _FakeBatchResponse(
            [
                _FakeResponse(success=False, exception=_FakeMessagingException('NOT_FOUND')),
                _FakeResponse(success=True),
            ]
        )

        notifications.send_notification('user-1', 'omi', 'hello')

        notification_db.remove_bulk_tokens.assert_called_once_with({'dead-token': 'NOT_FOUND'})


def test_send_notification_keeps_transient_failures() -> None:
    with _loaded_notifications() as (notifications, notification_db, messaging):
        notification_db.get_all_tokens.return_value = ['retry-token']
        messaging.send_each.return_value = _FakeBatchResponse(
            [_FakeResponse(success=False, exception=_FakeMessagingException('UNAUTHENTICATED'))]
        )

        notifications.send_notification('user-1', 'omi', 'hello')

        notification_db.remove_bulk_tokens.assert_not_called()


def test_send_notification_body_is_plain_text() -> None:
    """Markdown in the body must not reach the OS notification (asterisks showed up literally)."""
    with _loaded_notifications() as (notifications, notification_db, messaging):
        notification_db.get_all_tokens.return_value = ['live-token']
        messaging.send_each.return_value = _FakeBatchResponse([_FakeResponse(success=True)])

        notifications.send_notification(
            'user-1',
            'omi says',
            "- 🇺🇸 **US President**: Donald Trump\n- 🇮🇳 **India's President**: Droupadi Murmu",
        )

        sent_messages = messaging.send_each.call_args.args[0]
        body = sent_messages[0].notification.body
        assert '**' not in body
        assert body == "• 🇺🇸 US President: Donald Trump\n• 🇮🇳 India's President: Droupadi Murmu"


def test_visible_and_data_only_platform_configs(monkeypatch):
    monkeypatch.delenv('WEB_APP_ORIGIN', raising=False)
    with _loaded_notifications() as (notifications, _, _):
        notifications.messaging = firebase_messaging
        assert notifications._build_android_config('t', is_data_only=False).notification.channel_id == 'channel'
        assert notifications._build_android_config('t', is_data_only=True).notification is None
        web = notifications._build_webpush_config
        assert web('t', title=None, body=None).notification is None
        assert web('t', title='', body='').notification is None
        visible = web('t', title='T', body='B', link='/chat/omi')
        assert visible.notification.icon == '/logo.png'
        assert visible.fcm_options.link == 'https://app.omi.me/home?chatApp=omi'
        assert web('t', link='/chat').fcm_options.link == 'https://app.omi.me/home'
        assert web('t', link='/tasks/t&1').fcm_options.link == 'https://app.omi.me/tasks?highlight=t%261'
        assert web('t', link='/tasks').fcm_options.link == 'https://app.omi.me/tasks'
        assert web('t', link='/apps/a&1').fcm_options.link == 'https://app.omi.me/apps?id=a%261'
        assert web('t', link='/apps').fcm_options.link == 'https://app.omi.me/apps'
        for route in ('daily-summary', 'recaps'):
            assert web('t', link=f'/{route}/a&b').fcm_options.link == 'https://app.omi.me/conversations?recap=a%26b'
            assert web('t', link=f'/{route}').fcm_options.link == 'https://app.omi.me/conversations'
        for link in ('http://evil', '//evil.com', 'ftp://evil', 'relative'):
            assert web('t', link=link).fcm_options is None
        monkeypatch.setenv('WEB_APP_ORIGIN', 'https://example.org/')
        assert web('t', link='/x').fcm_options.link == 'https://example.org/x'
        monkeypatch.setenv('WEB_APP_ORIGIN', 'http://example.org')
        assert web('t', link='/x').fcm_options is None
        assert web('t', link='https://example.com/y').fcm_options.link == 'https://example.com/y'
