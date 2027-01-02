"""POST /v1/integrations/notification honours the manifest's `chat_messages.notify`.

An app that chose `notify: false` still reaches chat, without a push. An app that never set the field
keeps pushing, whichever way its stored document came about.
"""

import json
from unittest.mock import MagicMock

import pytest

import routers.apps as apps
import routers.notifications as notifications
import utils.apps as app_utils
from utils import notification_dispatch as nd

pytestmark = pytest.mark.usefixtures('public_dns')


def _stored_settings(monkeypatch, manifest):
    """What the real manifest fetch and write path store for this manifest."""
    monkeypatch.setattr(app_utils, 'get_generic_cache', lambda key: None)
    monkeypatch.setattr(app_utils, 'set_generic_cache', lambda *a, **k: None)
    response = MagicMock(status_code=200)
    response.json.return_value = {'tools': [], **manifest}
    monkeypatch.setattr(app_utils, '_pinned_request', lambda *a, **k: response)
    return apps._manifest_message_settings(app_utils.fetch_app_chat_tools_from_manifest('https://app.example/t.json'))


@pytest.fixture
def send(monkeypatch):
    pushes, chats, reserved = [], [], []

    def _send(settings, *, allowed=True, failure=False):
        app = {
            'id': 'app1',
            'name': 'Planner',
            'uid': 'owner',
            'private': False,
            'approved': True,
            'status': 'approved',
            'category': 'productivity',
            'author': 'A',
            'description': 'd',
            'image': '',
            'capabilities': ['external_integration'],
            'external_integration': {
                'triggers_on': None,
                'webhook_url': 'https://app.example/hook',
                'setup_completed_url': None,
                'setup_instructions_file_path': '',
                **settings,
            },
        }

        def reserve(*args):
            reserved.append(args)
            return allowed, 9 if allowed else 0, 60

        def deliver(*args):
            if failure:
                raise RuntimeError('offline')
            pushes.append(args)

        dispatcher = nd.NotificationDispatcher(
            reserve=reserve, sync_delivery=deliver, deletion_blocks=lambda uid: False
        )
        monkeypatch.setattr(notifications, 'dispatch_notification', dispatcher.dispatch)
        monkeypatch.setattr(notifications, 'verify_api_key', lambda aid, key: True)
        monkeypatch.setattr(notifications, 'get_available_app_by_id', lambda aid, uid, fresh: app)
        monkeypatch.setattr(notifications, 'get_enabled_apps', lambda uid: ['app1'])
        monkeypatch.setattr(notifications, 'add_integration_chat_message', lambda *a: chats.append(a))
        return notifications.send_app_notification_to_user(
            request=MagicMock(), data={'aid': 'app1', 'uid': 'u1', 'message': 'Hello'}, authorization='Bearer k'
        )

    return _send, pushes, chats, reserved


def test_notify_false_reaches_chat_without_a_push(monkeypatch, send):
    call, pushes, chats, reserved = send
    settings = _stored_settings(monkeypatch, {'chat_messages': {'enabled': True, 'target': 'main', 'notify': False}})

    response = call(settings)

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'Ok'}
    assert chats == [('[Planner]: Hello', None, 'u1')]
    assert pushes == []
    assert len(reserved) == 1 and response.headers['X-RateLimit-Remaining'] == '9'


def test_notify_false_does_not_lift_the_hourly_limit(monkeypatch, send):
    call, pushes, chats, _ = send
    settings = _stored_settings(monkeypatch, {'chat_messages': {'enabled': True, 'notify': False}})

    assert call(settings, allowed=False).status_code == 429
    assert chats == [] and pushes == []


@pytest.mark.parametrize(
    'manifest', [{'enabled': True}, {'enabled': True, 'notify': None}, {'enabled': True, 'notify': True}]
)
def test_an_app_that_did_not_opt_out_still_pushes(monkeypatch, send, manifest):
    call, pushes, chats, _ = send

    assert call(_stored_settings(monkeypatch, {'chat_messages': manifest})).status_code == 200
    assert len(pushes) == 1
    assert chats == [('Hello', 'app1', 'u1')]


@pytest.mark.parametrize('stored', [{}, {'chat_messages_enabled': True}, {'chat_messages_notify': False}])
def test_older_documents_and_apps_without_chat_messages_still_push(send, stored):
    call, pushes, _, _ = send

    assert call(stored).status_code == 200
    assert len(pushes) == 1


def test_a_manifest_without_chat_messages_still_pushes(monkeypatch, send):
    call, pushes, chats, _ = send

    call(_stored_settings(monkeypatch, {}))

    assert len(pushes) == 1
    assert chats == []


def test_failed_push_does_not_duplicate_chat_on_retry(send, monkeypatch):
    call, _, chats, reserved = send
    refunds = []
    monkeypatch.setattr(nd, '_refund_slot', refunds.append)
    response = call({'chat_messages_enabled': True}, failure=True)
    assert response.status_code == 503 and json.loads(response.body) == {'detail': 'Notification delivery failed'}
    assert response.headers['X-RateLimit-Limit'] == str(nd.APP_NOTIFICATION_LIMIT)
    assert not chats and refunds == [reserved[0][0]]
    assert call({'chat_messages_enabled': True}).status_code == 200
    assert chats == [('Hello', 'app1', 'u1')]
