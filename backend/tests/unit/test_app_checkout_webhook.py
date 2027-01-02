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


def test_delayed_checkout_grants_only_after_payment(checkout):
    assert event('checkout.session.completed', {**checkout, 'payment_status': 'unpaid'}) == {'status': 'success'}
    payment.paid_app.assert_not_called()
    apps_db.record_paid_app_subscription_id.assert_not_called()
    assert event('checkout.session.async_payment_succeeded', checkout) == {'status': 'success'}
    apps_db.record_paid_app_subscription_id.assert_called_once_with('buyer', 'app', 'sub_1')
    payment.stripe_utils.modify_subscription.assert_called_once_with(
        'sub_1', metadata={'uid': 'buyer', 'app_id': 'app'}
    )
    payment.paid_app.assert_called_once_with('app', 'buyer', 123)


@pytest.fixture
def revocation(monkeypatch):
    monkeypatch.setattr(payment, 'creator_app_subscription_isolation_enabled', lambda: True)
    monkeypatch.setattr(apps_db, 'get_paid_app_subscription_ids', Mock(return_value=['sub_1']))
    monkeypatch.setattr(payment.stripe_utils, 'find_app_subscription_ids', Mock(return_value=[]))
    monkeypatch.setattr(
        payment.stripe.Invoice, 'retrieve', Mock(return_value={'subscription': 'sub_1', 'amount_paid': 100})
    )
    sub = {
        'id': 'sub_1',
        'latest_invoice': {'id': 'in_new'},
        'metadata': {'uid': 'buyer', 'app_id': 'app'},
        'status': 'active',
    }
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', Mock(return_value=sub))
    monkeypatch.setattr(redis_db, 'r', Mock())

    def deliver(kind, invoice='in_new'):
        if kind == 'charge.refunded':
            return event(kind, {'invoice': invoice, 'amount': 100, 'amount_refunded': 100})
        return event(kind, {**sub, 'status': 'canceled'})

    return deliver


@pytest.mark.parametrize('kind', ['customer.subscription.deleted', 'charge.refunded'])
def test_redis_outage_retries_revocation(revocation, kind):
    redis_db.r.delete.side_effect = ConnectionError()
    with pytest.raises(HTTPException) as exc:
        revocation(kind)
    assert exc.value.status_code == 503
    redis_db.r.delete.assert_called_once_with('users:buyer:paid_apps:app')


def test_refund_only_revokes_latest_invoice(revocation):
    revocation('charge.refunded', 'in_old')
    redis_db.r.delete.assert_not_called()
    revocation('charge.refunded')
    redis_db.r.delete.assert_called_once_with('users:buyer:paid_apps:app')


@pytest.mark.parametrize('kind', ['customer.subscription.deleted', 'charge.refunded'])
@pytest.mark.parametrize('status', ['active', 'trialing', 'canceled'])
def test_other_purchase_preserves_entitlement(revocation, kind, status):
    first = payment.stripe.Subscription.retrieve.return_value
    second = {**first, 'id': 'sub_2', 'status': status}
    payment.stripe.Subscription.retrieve.side_effect = {'sub_1': first, 'sub_2': second}.__getitem__
    if kind == 'charge.refunded':
        apps_db.get_paid_app_subscription_ids.return_value = ['sub_1', 'sub_2']
    else:
        payment.stripe_utils.find_app_subscription_ids.return_value = ['sub_2']
    revocation(kind)
    if status == 'canceled':
        redis_db.r.delete.assert_called_once_with('users:buyer:paid_apps:app')
    else:
        redis_db.r.delete.assert_not_called()


@pytest.mark.parametrize('other_uid', [None, 'other'])
def test_unstamped_receipt_preserves_entitlement_while_other_uid_does_not(revocation, other_uid):
    first = payment.stripe.Subscription.retrieve.return_value
    second_metadata = {'app_id': 'app'} if other_uid is None else {'app_id': 'app', 'uid': other_uid}
    second = {**first, 'id': 'sub_2', 'status': 'active', 'metadata': second_metadata}
    payment.stripe.Subscription.retrieve.side_effect = {'sub_1': first, 'sub_2': second}.__getitem__
    apps_db.get_paid_app_subscription_ids.return_value = ['sub_1', 'sub_2']
    revocation('customer.subscription.deleted')
    if other_uid is None:
        redis_db.r.delete.assert_not_called()
    else:
        redis_db.r.delete.assert_called_once_with('users:buyer:paid_apps:app')


@pytest.mark.parametrize('discovery', [True, False])
def test_transient_stripe_error_retries_revocation(revocation, discovery):
    payment.stripe_utils.find_app_subscription_ids.return_value = ['sub_2']
    lookup = payment.stripe_utils.find_app_subscription_ids if discovery else payment.stripe.Subscription.retrieve
    lookup.side_effect = stripe.error.APIError('retry')
    with pytest.raises(HTTPException) as exc:
        revocation('customer.subscription.deleted')
    assert exc.value.status_code == 503
    redis_db.r.delete.assert_not_called()


@pytest.mark.parametrize('kind', ['customer.subscription.deleted', 'customer.subscription.updated'])
def test_only_deletion_revokes(revocation, kind):
    assert event(
        kind, {'id': 'sub_1', 'metadata': {'uid': 'buyer', 'app_id': 'app'}, 'cancel_at_period_end': True}
    ) == {'status': 'success'}
    if kind.endswith('deleted'):
        redis_db.r.delete.assert_called_once_with('users:buyer:paid_apps:app')
    else:
        redis_db.r.delete.assert_not_called()


@pytest.mark.parametrize('kind', ['charge.refunded', 'credit_note.created'])
@pytest.mark.parametrize('amount', [99, 100])
def test_only_full_refund_revokes(revocation, kind, amount):
    payment.stripe.Subscription.retrieve.return_value['latest_invoice'] = 'in_1'
    refund = {'amount': 100, 'amount_refunded': amount} if kind == 'charge.refunded' else {'amount': amount}
    assert event(kind, {'invoice': 'in_1', **refund}) == {'status': 'success'}
    if amount == 100:
        redis_db.r.delete.assert_called_once_with('users:buyer:paid_apps:app')
    else:
        redis_db.r.delete.assert_not_called()


def test_payment_links_preserve_queries_and_anonymous_access(monkeypatch):
    assert apps._project_payment_links([{'payment_link': 'https://[invalid'}], None, 'buyer')[0]['payment_link'] is None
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
