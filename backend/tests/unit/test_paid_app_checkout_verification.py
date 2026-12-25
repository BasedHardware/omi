"""Unit tests for live Stripe Checkout Session verification on paid creator-app webhooks."""

import os

os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)
os.environ.setdefault('OPENAI_API_KEY', 'test-openai-key-not-real')
os.environ.setdefault('PINECONE_API_KEY', 'test-pinecone-key-not-real')

import asyncio

import pytest
import stripe
from fastapi import HTTPException

import routers.payment as payment
from utils import paid_app_checkout


class _Request:
    @staticmethod
    async def body():
        return b'{}'


def _session(**overrides):
    base = {
        'id': 'cs_live_123',
        'status': 'complete',
        'payment_status': 'paid',
        'client_reference_id': 'uid_user-1',
        'metadata': {'app_id': 'app-1'},
        'subscription': 'sub_live_1',
        'customer': 'cus_live_1',
    }
    base.update(overrides)
    return base


def _refusal_count(reason: str) -> float:
    return paid_app_checkout.PAID_APP_CHECKOUT_REFUSED.labels(reason=reason)._value.get()


def _install_webhook_harness(monkeypatch, event_session, retrieve_fn):
    state = {
        'receipts': [],
        'customers': [],
        'modified': [],
        'granted': [],
        'deletion_checks': [],
    }

    async def _no_deletion(uid, sub_id=None):
        state['deletion_checks'].append((uid, sub_id))
        return False

    monkeypatch.setattr(
        payment.stripe_utils,
        'parse_event',
        lambda payload, sig: {'type': 'checkout.session.completed', 'data': {'object': event_session}},
    )
    monkeypatch.setattr(stripe.checkout.Session, 'retrieve', staticmethod(retrieve_fn))
    monkeypatch.setattr(payment, '_deletion_webhook_blocks_entitlement', _no_deletion)
    monkeypatch.setattr(
        payment.apps_db,
        'record_paid_app_subscription_id',
        lambda uid, app_id, sub_id: state['receipts'].append((uid, app_id, sub_id)),
    )
    monkeypatch.setattr(
        payment.stripe_utils,
        'modify_subscription',
        lambda sub_id, **kwargs: (
            state['modified'].append((sub_id, kwargs)) or {'id': sub_id, 'current_period_end': 1900000000}
        ),
    )
    monkeypatch.setattr(
        payment,
        'set_user_app_sub_customer_id',
        lambda app_id, uid, customer_id: state['customers'].append((app_id, uid, customer_id)),
    )
    monkeypatch.setattr(
        payment,
        'paid_app',
        lambda app_id, uid, current_period_end=None: state['granted'].append((app_id, uid, current_period_end)),
    )
    return state


def test_verified_paid_session_grants_using_authoritative_stripe_fields(monkeypatch):
    incoming = _session(subscription='sub_stale', customer='cus_stale')
    live = _session(subscription='sub_authoritative', customer='cus_authoritative')
    state = _install_webhook_harness(monkeypatch, incoming, lambda sid: live)

    result = asyncio.run(payment.stripe_webhook(_Request(), 'sig'))

    assert result == {'status': 'success'}
    assert state['deletion_checks'] == [('user-1', 'sub_authoritative')]
    assert state['receipts'] == [('user-1', 'app-1', 'sub_authoritative')]
    assert state['modified'] == [('sub_authoritative', {'metadata': {'uid': 'user-1', 'app_id': 'app-1'}})]
    assert state['customers'] == [('app-1', 'user-1', 'cus_authoritative')]
    assert state['granted'] == [('app-1', 'user-1', 1900000000)]


def test_verified_no_payment_required_one_time_session_grants_app(monkeypatch):
    incoming = _session(payment_status='no_payment_required', subscription=None, customer='cus_1')
    live = _session(payment_status='no_payment_required', subscription=None, customer='cus_1')
    state = _install_webhook_harness(monkeypatch, incoming, lambda sid: live)

    result = asyncio.run(payment.stripe_webhook(_Request(), 'sig'))

    assert result == {'status': 'success'}
    assert state['receipts'] == []
    assert state['granted'] == [('app-1', 'user-1', None)]


def test_resource_missing_404_is_refused_with_zero_writes_and_counted(monkeypatch):
    before = _refusal_count('resource_missing')

    def _missing(sid):
        raise stripe.InvalidRequestError(
            f'No such checkout.session: {sid!r}',
            param='id',
            code='resource_missing',
            http_status=404,
        )

    state = _install_webhook_harness(monkeypatch, _session(), _missing)

    result = asyncio.run(payment.stripe_webhook(_Request(), 'sig'))

    assert result == {'status': 'success', 'message': 'Checkout session ignored.'}
    assert state['deletion_checks'] == []
    assert state['receipts'] == []
    assert state['modified'] == []
    assert state['customers'] == []
    assert state['granted'] == []
    assert _refusal_count('resource_missing') == before + 1


@pytest.mark.parametrize(
    ('overrides', 'expected_reason'),
    [
        ({'status': 'open'}, 'not_complete'),
        ({'status': 'expired'}, 'not_complete'),
        ({'payment_status': 'unpaid'}, 'unpaid'),
        ({'payment_status': None}, 'unpaid'),
        ({'id': 'cs_other'}, 'id_mismatch'),
        ({'metadata': {'app_id': 'app-other'}}, 'app_mismatch'),
        ({'metadata': {}}, 'app_mismatch'),
        ({'client_reference_id': 'uid_other-user'}, 'client_mismatch'),
        ({'client_reference_id': None}, 'client_mismatch'),
    ],
)
def test_mismatched_or_unpaid_live_session_is_refused_with_zero_writes(monkeypatch, overrides, expected_reason):
    before = _refusal_count(expected_reason)
    live = _session(**overrides)
    state = _install_webhook_harness(monkeypatch, _session(), lambda sid: live)

    result = asyncio.run(payment.stripe_webhook(_Request(), 'sig'))

    assert result == {'status': 'success', 'message': 'Checkout session ignored.'}
    assert state['deletion_checks'] == []
    assert state['receipts'] == []
    assert state['customers'] == []
    assert state['granted'] == []
    assert _refusal_count(expected_reason) == before + 1


def test_missing_session_id_is_refused_without_calling_stripe(monkeypatch):
    before = _refusal_count('missing_session_id')
    called = []
    incoming = _session(id='   ')
    state = _install_webhook_harness(monkeypatch, incoming, lambda sid: called.append(sid))

    result = asyncio.run(payment.stripe_webhook(_Request(), 'sig'))

    assert result == {'status': 'success', 'message': 'Checkout session ignored.'}
    assert called == []
    assert state['granted'] == []
    assert _refusal_count('missing_session_id') == before + 1


def test_empty_uid_after_prefix_is_refused(monkeypatch):
    before = _refusal_count('client_mismatch')
    incoming = _session(client_reference_id='uid_')
    live = _session(client_reference_id='uid_')
    state = _install_webhook_harness(monkeypatch, incoming, lambda sid: live)

    result = asyncio.run(payment.stripe_webhook(_Request(), 'sig'))

    assert result == {'status': 'success', 'message': 'Checkout session ignored.'}
    assert state['granted'] == []
    assert _refusal_count('client_mismatch') == before + 1


@pytest.mark.parametrize(
    'error',
    [
        stripe.APIConnectionError('connection reset'),
        stripe.RateLimitError('rate limited', http_status=429),
        stripe.APIError('stripe 500', http_status=500),
        stripe.InvalidRequestError('bad request', param='id', code='invalid_request', http_status=400),
        TimeoutError('socket timeout'),
    ],
)
def test_transient_or_non_404_stripe_errors_return_503_for_retry(monkeypatch, error):
    def _boom(sid):
        raise error

    state = _install_webhook_harness(monkeypatch, _session(), _boom)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(payment.stripe_webhook(_Request(), 'sig'))

    assert exc_info.value.status_code == 503
    assert state['deletion_checks'] == []
    assert state['receipts'] == []
    assert state['granted'] == []


def test_malformed_stripe_response_returns_503_for_retry(monkeypatch):
    state = _install_webhook_harness(monkeypatch, _session(), lambda sid: 'not-a-mapping')

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(payment.stripe_webhook(_Request(), 'sig'))

    assert exc_info.value.status_code == 503
    assert state['granted'] == []


def test_stripe_object_with_to_dict_is_supported(monkeypatch):
    class _StripeObj:
        def to_dict(self):
            return _session()

    state = _install_webhook_harness(monkeypatch, _session(), lambda sid: _StripeObj())

    result = asyncio.run(payment.stripe_webhook(_Request(), 'sig'))

    assert result == {'status': 'success'}
    assert state['granted'] == [('app-1', 'user-1', 1900000000)]
