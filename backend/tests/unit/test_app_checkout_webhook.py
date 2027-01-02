"""Creator checkout, revocation and legacy approval boundaries."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
import stripe
from fastapi import HTTPException

from database import apps as apps_db, redis_db
from routers import apps, payment
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore


def event(kind, obj):
    return asyncio.run(payment._handle_stripe_event({'type': kind, 'data': {'object': obj}}))


@pytest.fixture
def checkout(monkeypatch):
    session = dict(
        id='cs_1',
        metadata={'app_id': 'app'},
        client_reference_id='uid_buyer',
        subscription='sub_1',
        payment_status='paid',
    )
    monkeypatch.setattr(payment, '_deletion_webhook_blocks_entitlement', AsyncMock(return_value=False))
    monkeypatch.setattr(payment.users_db, 'get_user_profile', Mock(return_value={'uid': 'buyer'}))
    monkeypatch.setattr(apps_db, 'record_paid_app_subscription_id', Mock())
    monkeypatch.setattr(apps_db, 'record_unattributed_app_checkout', Mock())
    monkeypatch.setattr(payment.stripe_utils, 'modify_subscription', Mock(return_value={'current_period_end': 123}))
    monkeypatch.setattr(payment, 'paid_app', Mock())
    return session


@pytest.mark.parametrize('reference', [None, '', 'uid_', 'bad_buyer', 'uid_  ', 'uid_a/b', 123])
def test_unattributed_paid_session_is_acknowledged(checkout, reference):
    checkout['client_reference_id'] = reference
    assert event('checkout.session.completed', checkout) == {'status': 'success'}
    apps_db.record_unattributed_app_checkout.assert_called_once_with('cs_1', 'app')
    apps_db.record_paid_app_subscription_id.assert_not_called()
    payment.paid_app.assert_not_called()


def test_reconciliation_failure_does_not_retry_invalid_session(checkout):
    del checkout['client_reference_id']
    apps_db.record_unattributed_app_checkout.side_effect = RuntimeError()
    assert event('checkout.session.completed', checkout) == {'status': 'success'}
    payment.paid_app.assert_not_called()


@pytest.mark.parametrize('patch', [{'payment_status': 'unpaid'}, {'payment_status': None}, {'subscription': None}, {}])
def test_requires_paid_subscription_and_existing_profile(checkout, patch):
    if not patch:
        payment.users_db.get_user_profile.return_value = None
    assert event('checkout.session.completed', {**checkout, **patch}) == {'status': 'success'}
    apps_db.record_paid_app_subscription_id.assert_not_called()
    payment.stripe_utils.modify_subscription.assert_not_called()
    payment.paid_app.assert_not_called()


@pytest.mark.parametrize('error', [None, stripe.error.APIError('unavailable')])
def test_tag_failure_or_missing_period_retries(checkout, error):
    payment.stripe_utils.modify_subscription.side_effect = error
    payment.stripe_utils.modify_subscription.return_value = {}
    with pytest.raises(HTTPException) as exc:
        event('checkout.session.completed', checkout)
    assert exc.value.status_code == 503
    payment.paid_app.assert_not_called()


def test_checkout_grants_through_tagged_subscription_period(checkout):
    assert event('checkout.session.completed', checkout) == {'status': 'success'}
    payment.stripe_utils.modify_subscription.assert_called_once_with(
        'sub_1', metadata={'uid': 'buyer', 'app_id': 'app'}
    )
    payment.paid_app.assert_called_once_with('app', 'buyer', 123)


@pytest.mark.parametrize('kind', ['customer.subscription.deleted', 'customer.subscription.updated'])
def test_only_deletion_revokes(monkeypatch, kind):
    monkeypatch.setattr(payment, 'creator_app_subscription_isolation_enabled', lambda: True)
    monkeypatch.setattr(payment, 'delete_user_paid_app', Mock())
    assert event(
        kind, {'id': 'sub_1', 'metadata': {'uid': 'buyer', 'app_id': 'app'}, 'cancel_at_period_end': True}
    ) == {'status': 'success'}
    if kind.endswith('deleted'):
        payment.delete_user_paid_app.assert_called_once_with('app', 'buyer')
    else:
        payment.delete_user_paid_app.assert_not_called()


@pytest.mark.parametrize('kind', ['charge.refunded', 'credit_note.created'])
@pytest.mark.parametrize('amount', [99, 100])
def test_only_full_refund_revokes(monkeypatch, kind, amount):
    monkeypatch.setattr(payment, 'delete_user_paid_app', Mock())
    monkeypatch.setattr(
        payment.stripe.Invoice, 'retrieve', Mock(return_value={'subscription': 'sub_1', 'amount_paid': 100})
    )
    monkeypatch.setattr(
        payment.stripe.Subscription,
        'retrieve',
        Mock(return_value={'status': 'active', 'metadata': {'app_id': 'app', 'uid': 'buyer'}}),
    )
    refund = {'amount': 100, 'amount_refunded': amount} if kind == 'charge.refunded' else {'amount': amount}
    assert event(kind, {'invoice': 'in_1', **refund}) == {'status': 'success'}
    if amount == 100:
        payment.delete_user_paid_app.assert_called_once_with('app', 'buyer')
    else:
        payment.delete_user_paid_app.assert_not_called()


def test_payment_links_preserve_queries_and_anonymous_access(monkeypatch):
    link = 'https://buy.example/x?promo=1#top'
    items = [{'payment_link': link}]
    assert apps._project_payment_links(items, None, None)[0]['payment_link'] == link
    for _ in range(2):
        assert (
            apps._project_payment_links(items, None, 'buyer')[0]['payment_link']
            == 'https://buy.example/x?promo=1&client_reference_id=uid_buyer#top'
        )
    monkeypatch.setattr(apps.play_billing_config, 'hide_payment_links', lambda headers, uid: True)
    assert apps._project_payment_links(items, SimpleNamespace(headers={}), 'buyer')[0]['payment_link'] is None


@pytest.mark.parametrize('private', [True, None, False])
def test_legacy_approval_requires_public_and_freezes_access(monkeypatch, private):
    key = ('plugins_data', 'app')
    row = dict(
        uid='creator',
        private=private,
        approved=False,
        capabilities=['chat', 'new'],
        legacy_access=['capability:chat', 'capability:old'],
    )
    db = StrictFirestore({key: dict(row)})
    monkeypatch.setattr(apps_db, 'get_firestore_client', lambda: db)
    result = apps_db.change_app_approval_status('app', True)
    if private is False:
        assert result and db.rows[key]['approved']
        assert db.rows[key]['legacy_access'] == ['capability:chat']
    else:
        assert result is None and db.rows[key] == row


def test_replayed_unattributed_checkout_has_one_record():
    db = Mock()
    for _ in range(2):
        apps_db.record_unattributed_app_checkout('cs_1', 'app', firestore_client=db)
    assert db.collection.call_args_list == [call('unattributed_app_checkouts')] * 2
    document = db.collection.return_value.document
    assert document.call_args_list == [call('cs_1')] * 2
    assert document.return_value.set.call_args_list == [call({'app_id': 'app'})] * 2


def test_redis_revoke_is_scoped_and_fail_open(monkeypatch):
    redis = Mock()
    monkeypatch.setattr(redis_db, 'r', redis)
    redis.delete.side_effect = ConnectionError()
    redis_db.delete_user_paid_app('app', 'buyer')
    redis.delete.assert_called_once_with('users:buyer:paid_apps:app')
