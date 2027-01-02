"""Exercise the Firestore selection and provider payloads without any external calls."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import httpx

from tests.unit.fixtures.generic_firestore_fake import FakeFirestore, FakeQuery
from utils.email import lifecycle, waiting_room as mail

NOW = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)


def test_query_only_due_first_hour(monkeypatch):
    monkeypatch.setattr(FakeQuery, 'select', lambda self, fields: self, raising=False)
    client = FakeFirestore(
        {f'users/{minute}': {'waiting_room_due_at': NOW - timedelta(minutes=minute)} for minute in (-1, 0, 59, 60)}
    )
    assert set(mail.due_accounts(NOW, firestore_client=client)) == {'0', '59'}


def test_shopify_requires_complete_history_and_no_orders(monkeypatch):
    monkeypatch.setenv('SHOPIFY_ADMIN_ACCESS_TOKEN', 'fake')
    scopes = []
    orders = []
    data = {'currentAppInstallation': {'accessScopes': scopes}, 'orders': {'nodes': orders}}
    post = Mock(return_value=Mock(json=lambda: {'data': data}))
    monkeypatch.setattr(httpx, 'post', post)
    email = 'a+b@example.org'
    assert not mail._confirmed_nonbuyer(email)
    scopes.append({'handle': 'read_all_orders'})
    assert mail._confirmed_nonbuyer(email)
    assert post.call_args.kwargs['json']['variables'] == {'query': 'email:"a+b@example.org"'}
    orders.append({'id': 'order'})
    assert not mail._confirmed_nonbuyer(email)
    post.return_value.json = lambda: {'errors': [{}]}
    assert not mail._confirmed_nonbuyer(email)


def test_klaviyo_requires_explicit_unsuppressed_consent(monkeypatch):
    monkeypatch.setenv('KLAVIYO_PRIVATE_API_KEY', 'fake')
    marketing = {'consent': 'NEVER_SUBSCRIBED', 'can_receive_email_marketing': True}
    email = 'test@example.org'
    attrs = {'email': email, 'subscriptions': {'email': {'marketing': marketing}}}
    profiles = []
    monkeypatch.setattr(httpx, 'get', Mock(return_value=Mock(json=lambda: {'data': profiles})))
    assert not mail._subscribed(email)
    profiles.append({'attributes': attrs})
    assert not mail._subscribed(email)
    marketing['consent'] = 'SUBSCRIBED'
    assert mail._subscribed(email)
    for field in ('suppression', 'list_suppressions'):
        marketing[field] = [{'reason': 'UNSUBSCRIBE'}]
        assert not mail._subscribed(email)
        del marketing[field]
    marketing['consent'] = 'UNSUBSCRIBED'
    assert not mail._subscribed(email)
    marketing['consent'] = 'SUBSCRIBED'
    marketing['can_receive_email_marketing'] = False
    assert not mail._subscribed(email)


def test_multipart_copy_and_unsubscribe(monkeypatch):
    monkeypatch.setenv('RESEND_API_KEY', 'fake')
    monkeypatch.setenv('BASE_API_URL', 'https://api.example.org')
    monkeypatch.setenv('LIFECYCLE_EMAIL_SIGNING_SECRET', 'test-only')
    post = Mock(return_value=Mock(status_code=200))
    monkeypatch.setattr(httpx, 'post', post)
    client = FakeFirestore({'users/test': {}})
    url = lifecycle.unsubscribe_url('test')
    lifecycle.send_lifecycle_email(
        uid='test', campaign=mail.CAMPAIGN, to_email='test@example.org', firestore_client=client, **mail.message(url)
    )
    payload = post.call_args.kwargs['json']
    assert mail.STORE in payload['text'] and mail.STORE.replace('&', '&amp;') in payload['html']
    assert url in payload['text'] and url in payload['html']
    assert payload['headers']['List-Unsubscribe'] == f'<{url}>'
    assert payload['headers']['List-Unsubscribe-Post'] == 'List-Unsubscribe=One-Click'
