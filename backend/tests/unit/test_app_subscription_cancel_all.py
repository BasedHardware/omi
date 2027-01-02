"""DELETE /v1/apps/{app_id}/subscription must cancel every live subscription for uid+app_id.

Payment links create a new Stripe customer and subscription per purchase, so one user can hold several.
"""

import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
import stripe  # noqa: E402
from fastapi import HTTPException  # noqa: E402

import routers.payment as payment  # noqa: E402
import utils.stripe as stripe_utils  # noqa: E402


class _Sub(dict):
    id = property(lambda self: self['id'])


CANCEL = {'cancel_at_period_end': True, 'proration_behavior': 'none'}


@pytest.fixture
def stripe_mock(monkeypatch):
    state = SimpleNamespace(
        search=[],
        search_unavailable=False,
        recorded=[],
        modified=[],
        fail_on=set(),
        queries=[],
        scheduled=set(),
        unconfirmed=set(),
        fixed_end={},
    )

    def search(query, limit=None):
        if state.search_unavailable:
            raise stripe.error.APIError('Search is unavailable', http_status=503)
        state.queries.append(query)
        return SimpleNamespace(auto_paging_iter=lambda: iter(state.search))

    def modify(sub_id, **kwargs):
        if sub_id in state.fail_on:
            raise stripe.error.APIError('Stripe is unavailable', http_status=500)
        state.modified.append((sub_id, kwargs))
        if sub_id not in state.unconfirmed:
            state.scheduled.add(sub_id)
        return retrieve(sub_id)

    def retrieve(sub_id):
        return {
            'status': state.recorded_status.get(sub_id, 'active'),
            'metadata': {'uid': 'user-1', 'app_id': 'app-1'},
            'cancel_at_period_end': sub_id in state.scheduled,
            'cancel_at': state.fixed_end.get(sub_id),
            'current_period_end': 1800000000 if sub_id == 'sub_1' else 1900000000,
        }

    monkeypatch.setattr(stripe_utils.stripe, 'api_key', 'sk_test_x')
    monkeypatch.setattr(stripe_utils.stripe.Subscription, 'search', staticmethod(search))
    monkeypatch.setattr(stripe_utils.stripe.Subscription, 'modify', staticmethod(modify))
    monkeypatch.setattr(
        stripe_utils.stripe.Subscription,
        'retrieve',
        staticmethod(retrieve),
    )
    monkeypatch.setattr(payment, 'find_app_subscription', lambda *a, **k: state.primary)
    monkeypatch.setattr(payment.apps_db, 'get_paid_app_subscription_ids', lambda *a: state.recorded)
    state.primary = None
    state.recorded_status = {}
    return state


def test_subscription_read_reports_cancellable_duplicate_when_latest_is_terminal(stripe_mock):
    stripe_mock.primary = {'id': 'sub_latest', 'status': 'canceled'}
    stripe_mock.search = [_Sub(id='sub_duplicate', status='active')]

    result = payment.get_app_subscription('app-1', uid='user-1')

    assert result['subscription']['status'] == 'canceled'
    assert result['has_cancellable_subscription'] is True


def test_every_live_subscription_for_the_app_is_cancelled(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'active'}
    stripe_mock.search = [
        _Sub(id='sub_1', status='active'),
        _Sub(id='sub_2', status='active'),
        _Sub(id='sub_3', status='past_due'),
        _Sub(id='sub_old', status='canceled'),
    ]

    result = payment.cancel_app_subscription('app-1', uid='user-1')

    assert [sid for sid, _ in stripe_mock.modified] == ['sub_1', 'sub_2', 'sub_3']
    assert all(kw == CANCEL for _, kw in stripe_mock.modified)
    assert (
        "metadata['uid']:'user-1'" in stripe_mock.queries[0] and "metadata['app_id']:'app-1'" in stripe_mock.queries[0]
    )
    assert result['status'] == 'success' and result['cancel_at_period_end'] is True


def test_duplicate_found_only_by_search_is_cancelled_when_primary_lookup_misses_it(stripe_mock):
    stripe_mock.search = [_Sub(id='sub_dup', status='trialing')]

    payment.cancel_app_subscription('app-1', uid='user-1')

    assert [sid for sid, _ in stripe_mock.modified] == ['sub_dup']


def test_cancel_finds_recent_duplicate_before_search_indexes_it(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'active'}
    stripe_mock.search = [_Sub(id='sub_1', status='active')]
    stripe_mock.recorded = ['sub_new', 'sub_old']
    stripe_mock.recorded_status = {'sub_new': 'trialing', 'sub_old': 'canceled'}

    assert payment.cancel_app_subscription('app-1', uid='user-1')['status'] == 'success'
    assert [sid for sid, _ in stripe_mock.modified] == ['sub_1', 'sub_new']


def test_search_error_still_cancels_known_ids_and_reports_unverified_legacy_purchases(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'active'}
    stripe_mock.recorded = ['sub_new']
    stripe_mock.recorded_status = {'sub_new': 'active'}
    stripe_mock.search_unavailable = True

    with pytest.raises(HTTPException) as exc:
        payment.cancel_app_subscription('app-1', uid='user-1')

    assert exc.value.status_code == 503
    assert [sid for sid, _ in stripe_mock.modified] == ['sub_1', 'sub_new']


def test_single_subscription_user_behaves_as_before(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'active'}
    stripe_mock.search = [_Sub(id='sub_1', status='active')]

    result = payment.cancel_app_subscription('app-1', uid='user-1')

    assert stripe_mock.modified == [('sub_1', CANCEL)]
    assert result == {
        'status': 'success',
        'message': 'Subscription scheduled for cancellation at the end of the current billing period',
        'cancel_at_period_end': True,
        'current_period_end': 1800000000,
    }


def test_app_subscription_that_already_ends_earlier_keeps_its_end(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'active'}
    stripe_mock.fixed_end = {'sub_1': 1800000000}

    result = payment.cancel_app_subscription('app-1', uid='user-1')

    assert stripe_mock.modified == []
    assert result['cancel_at_period_end'] is True and result['current_period_end'] == 1800000000


def test_no_live_subscription_is_404(stripe_mock):
    with pytest.raises(HTTPException) as exc:
        payment.cancel_app_subscription('app-1', uid='user-1')
    assert exc.value.status_code == 404


def test_provider_error_is_retryable_and_still_cancels_the_rest(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'active'}
    stripe_mock.search = [_Sub(id='sub_1', status='active'), _Sub(id='sub_2', status='active')]
    stripe_mock.fail_on = {'sub_1'}

    with pytest.raises(HTTPException) as exc:
        payment.cancel_app_subscription('app-1', uid='user-1')

    assert exc.value.status_code == 503
    assert exc.value.detail == 'Could not confirm cancellation for all purchases. Please try again.'
    assert [sid for sid, _ in stripe_mock.modified] == ['sub_2']


def test_stripe_error_text_with_ids_never_reaches_the_client():
    # stripe-python's user_message is the raw message for every error type (seen live in sandbox).
    missing = stripe.error.InvalidRequestError(
        "No such subscription: 'sub_1Abc'", param='id', code='resource_missing', http_status=404
    )
    declined = stripe.error.CardError('Your card was declined.', param=None, code='card_declined', http_status=402)

    assert missing.user_message == "No such subscription: 'sub_1Abc'"
    assert payment._stripe_client_error_detail(missing, 'fallback') == 'fallback'
    assert payment._stripe_client_error_detail(declined, 'fallback') == 'Your card was declined.'


def test_modify_subscription_raises_instead_of_returning_none(stripe_mock):
    stripe_mock.fail_on = {'sub_1'}
    with pytest.raises(stripe.error.StripeError):
        stripe_utils.modify_subscription('sub_1', cancel_at_period_end=True)


def test_response_describes_the_last_paid_through_date_when_several_are_cancelled(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'active'}
    stripe_mock.search = [_Sub(id='sub_2', status='active'), _Sub(id='sub_1', status='active')]

    result = payment.cancel_app_subscription('app-1', uid='user-1')

    assert [sid for sid, _ in stripe_mock.modified] == ['sub_1', 'sub_2']
    assert result['current_period_end'] == 1900000000


def test_duplicate_unconfirmed_then_retry_skips_the_confirmed_purchase(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'active'}
    stripe_mock.search = [_Sub(id='sub_2', status='active')]
    stripe_mock.unconfirmed = {'sub_2'}

    with pytest.raises(HTTPException) as exc:
        payment.cancel_app_subscription('app-1', uid='user-1')
    assert exc.value.status_code == 503
    assert stripe_mock.scheduled == {'sub_1'}

    stripe_mock.unconfirmed.clear()
    stripe_mock.modified.clear()
    assert payment.cancel_app_subscription('app-1', uid='user-1')['status'] == 'success'
    assert [sid for sid, _ in stripe_mock.modified] == ['sub_2']


def test_subscriptions_that_never_billed_are_not_cancel_targets(stripe_mock):
    stripe_mock.search = [
        _Sub(id='sub_incomplete', status='incomplete'),
        _Sub(id='sub_paused', status='paused'),
        _Sub(id='sub_unpaid', status='unpaid'),
    ]

    payment.cancel_app_subscription('app-1', uid='user-1')

    assert [sid for sid, _ in stripe_mock.modified] == ['sub_unpaid']


def test_search_escape_keeps_quotes_and_backslashes_inside_the_value(stripe_mock):
    assert stripe_utils._search_escape("a'b") == "a\\'b"
    assert stripe_utils._search_escape('a\\b') == 'a\\\\b'

    stripe_utils.find_app_subscription_ids("x' OR metadata['uid']:'other", 'user-1')

    assert stripe_mock.queries[-1] == (
        "metadata['uid']:'user-1' AND metadata['app_id']:'x\\' OR metadata[\\'uid\\']:\\'other'"
    )


class _Request:
    @staticmethod
    async def body():
        return b'{}'


def test_purchase_still_grants_the_app_when_tagging_the_subscription_fails(monkeypatch):
    session = {
        'id': 'cs_1',
        'client_reference_id': 'uid_user-1',
        'metadata': {'app_id': 'app-1'},
        'subscription': 'sub_1',
        'customer': 'cus_1',
    }
    receipts = []
    granted = []

    def _modify(sub_id, **kwargs):
        raise stripe.error.APIError('Stripe is unavailable', http_status=500)

    monkeypatch.setattr(
        payment.stripe_utils,
        'parse_event',
        lambda payload, sig: {'type': 'checkout.session.completed', 'data': {'object': session}},
    )
    monkeypatch.setattr(payment.stripe_utils, 'modify_subscription', _modify)
    monkeypatch.setattr(payment.apps_db, 'record_paid_app_subscription_id', lambda *receipt: receipts.append(receipt))
    monkeypatch.setattr(payment, 'set_user_app_sub_customer_id', lambda app_id, uid, customer_id: None)
    monkeypatch.setattr(
        payment,
        'paid_app',
        lambda app_id, uid, current_period_end=None: granted.append((app_id, uid, current_period_end)),
    )

    assert asyncio.run(payment.stripe_webhook(_Request(), 'sig')) == {"status": "success"}
    assert receipts == [('user-1', 'app-1', 'sub_1')]
    assert granted == [('app-1', 'user-1', None)]

    def receipt_unavailable(*args):
        raise ValueError('synthetic Firestore error')

    monkeypatch.setattr(payment.apps_db, 'record_paid_app_subscription_id', receipt_unavailable)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(payment.stripe_webhook(_Request(), 'sig'))
    assert exc.value.status_code == 503
    assert granted == [('app-1', 'user-1', None)]


class _DictSub(_Sub):
    def to_dict(self):
        return dict(self)


def test_find_app_subscription_by_customer_id_iterates_all_pages(monkeypatch):
    seen_limits = []
    subs = [
        _DictSub(id=f'sub_{i}', created=i, metadata={'app_id': 'other', 'uid': 'user-1'})
        for i in range(6)
    ]
    subs.append(_DictSub(id='sub_target_old', created=10, metadata={'app_id': 'app-1', 'uid': 'user-1'}))
    subs.append(_DictSub(id='sub_target_new', created=20, metadata={'app_id': 'app-1', 'uid': 'user-1'}))

    def list_subs(customer, status, limit):
        seen_limits.append((customer, status, limit))
        return SimpleNamespace(data=subs[:5], auto_paging_iter=lambda: iter(subs))

    monkeypatch.setattr(stripe_utils.stripe.Subscription, 'list', staticmethod(list_subs))

    found = stripe_utils.find_app_subscription_by_customer_id('cus_1', 'app-1', 'user-1', status_filter='all')

    assert seen_limits == [('cus_1', 'all', 100)]
    assert found is not None and found['id'] == 'sub_target_new'


def test_find_app_subscription_by_metadata_searches_and_filters_status(stripe_mock):
    stripe_mock.search = [
        _DictSub(id='sub_active_old', status='active', created=10, metadata={'app_id': 'app-1', 'uid': 'user-1'}),
        _DictSub(id='sub_active_new', status='active', created=20, metadata={'app_id': 'app-1', 'uid': 'user-1'}),
        _DictSub(id='sub_canceled_newest', status='canceled', created=30, metadata={'app_id': 'app-1', 'uid': 'user-1'}),
    ]

    active = stripe_utils.find_app_subscription_by_metadata('app-1', 'user-1', status_filter='active')
    ended = stripe_utils.find_app_subscription_by_metadata('app-1', 'user-1', status_filter='ended')
    any_status = stripe_utils.find_app_subscription_by_metadata('app-1', 'user-1', status_filter='all')

    assert stripe_mock.queries[-1] == "metadata['uid']:'user-1' AND metadata['app_id']:'app-1'"
    assert active is not None and active['id'] == 'sub_active_new'
    assert ended is not None and ended['id'] == 'sub_canceled_newest'
    assert any_status is not None and any_status['id'] == 'sub_canceled_newest'
