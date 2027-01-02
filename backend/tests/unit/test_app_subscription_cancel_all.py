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
        final={},
        invoices=set(),
        siblings=[],
        reads=[],
        labels={},
        owners={},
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

    def retrieve(sub_id, **params):
        state.reads.append((sub_id, len(state.modified)))
        return {
            'id': sub_id,
            'latest_invoice': {'status': 'paid'},
            'items': {'data': [{'price': {'id': 'price_app', 'product': 'prod_app'}}]},
            'status': state.recorded_status.get(sub_id, 'active'),
            'metadata': state.labels.get(sub_id, {'uid': 'user-1', 'app_id': 'app-1'}),
            'cancel_at_period_end': sub_id in state.scheduled,
            'cancel_at': state.fixed_end.get(sub_id),
            'current_period_end': 1800000000 if sub_id == 'sub_1' else 1900000000,
            **(state.final.get(sub_id, {}) if params else {}),
        }

    monkeypatch.setattr(
        stripe.Invoice,
        'list',
        lambda subscription, status, limit: SimpleNamespace(
            data=[{}] if (subscription, status) in state.invoices else []
        ),
    )
    monkeypatch.setattr(
        stripe.Price,
        'list',
        lambda **kw: SimpleNamespace(auto_paging_iter=lambda: iter([{'id': 'price_app'}, {'id': 'price_old'}])),
    )
    monkeypatch.setattr(
        stripe.Subscription,
        'list',
        lambda price, **kw: SimpleNamespace(
            auto_paging_iter=lambda: iter(state.siblings if price == 'price_old' else [])
        ),
    )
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
    monkeypatch.setattr(payment.apps_db, 'paid_app_receipt_owners', lambda app, sid: state.owners.get(sid, []))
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
    assert exc.value.status_code == 409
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


def assert_unconfirmed():
    with pytest.raises(HTTPException) as error:
        payment.cancel_app_subscription('app-1', uid='user-1')
    assert error.value.status_code == 409


@pytest.mark.parametrize(
    'change',
    [
        {'cancel_at_period_end': False},
        {'id': 'other'},
        {'metadata': {'uid': 'other', 'app_id': 'app-1'}},
        {'latest_invoice': {'status': 'open'}},
        {'latest_invoice': {'status': 'draft'}},
        {'latest_invoice': 'in_unexpanded'},
        {'latest_invoice': None},
        {'cancel_at': 2000000000},
        {'current_period_end': 2000000000},
    ],
)
def test_recheck_each_purchase_after_last_write(stripe_mock, change):
    stripe_mock.search = [_Sub(id=sid, status='active') for sid in ('sub_1', 'sub_2')]
    stripe_mock.final['sub_1'] = change
    assert_unconfirmed()
    assert ('sub_1', 2) in stripe_mock.reads and ('sub_2', 2) in stripe_mock.reads


@pytest.mark.parametrize('status', ['draft', 'open'])
def test_older_outstanding_invoice_prevents_confirmation(stripe_mock, status):
    stripe_mock.search = [_Sub(id='sub_1', status='active')]
    stripe_mock.invoices.add(('sub_1', status))
    assert_unconfirmed()


def test_receipt_arriving_during_cancel_needs_another_confirmation(stripe_mock, monkeypatch):
    stripe_mock.search = [_Sub(id='sub_1', status='active')]
    monkeypatch.setattr(
        payment.apps_db, 'get_paid_app_subscription_ids', lambda *args: ['sub_new'] if stripe_mock.modified else []
    )
    assert_unconfirmed()
    assert stripe_mock.scheduled == {'sub_1'}


def test_receipt_cannot_authorize_unlabelled_purchase(stripe_mock):
    stripe_mock.recorded = ['sub_1']
    stripe_mock.labels['sub_1'] = {'uid': 'user-1'}
    assert_unconfirmed()
    assert not stripe_mock.modified


def test_search_misses_sibling_on_older_price_after_first_page(stripe_mock):
    stripe_mock.recorded = ['sub_1']
    stripe_mock.search = [_Sub(id='sub_1', status='active')]
    stripe_mock.siblings = [{'id': str(n), 'status': 'active', 'metadata': {'uid': 'other'}} for n in range(100)]
    stripe_mock.siblings.append({'id': 'sub_2', 'status': 'active', 'metadata': {'uid': 'user-1', 'app_id': 'app-1'}})
    assert_unconfirmed()
    assert stripe_mock.scheduled == {'sub_1'}


@pytest.mark.parametrize('missing', [True, False])
def test_final_read_never_confirms_missing_or_unavailable_purchase(stripe_mock, monkeypatch, missing):
    stripe_mock.search = [_Sub(id='sub_1', status='active')]
    original = stripe.Subscription.retrieve

    def retrieve(sid, **kwargs):
        if kwargs.get('expand'):
            if missing:
                raise stripe.InvalidRequestError('fixture', param='id', code='resource_missing')
            raise stripe.APIError('fixture')
        return original(sid)

    monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    with pytest.raises(HTTPException) as error:
        payment.cancel_app_subscription('app-1', uid='user-1')
    assert error.value.status_code == (409 if missing else 503)


def test_final_read_proves_a_terminal_subscription(stripe_mock):
    stripe_mock.recorded = ['sub_1']
    stripe_mock.final['sub_1'] = {'status': 'canceled', 'cancel_at_period_end': False}
    result = payment.cancel_app_subscription('app-1', uid='user-1')
    assert result['current_period_end'] is None and not result['cancel_at_period_end']


def test_only_unique_receipt_can_supply_a_missing_payer(stripe_mock):
    stripe_mock.recorded = ['sub_1', 'sub_2']
    stripe_mock.labels = {sid: {'app_id': 'app-1'} for sid in stripe_mock.recorded}
    stripe_mock.owners = {'sub_1': ['user-1'], 'sub_2': ['user-1', 'other']}
    assert_unconfirmed()
    assert stripe_mock.scheduled == {'sub_1'}
    stripe_mock.recorded = ['sub_1']
    assert payment.cancel_app_subscription('app-1', uid='user-1')['status'] == 'success'


def test_ended_card_keeps_cancel_when_search_fails(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'canceled'}
    stripe_mock.search_unavailable = True
    assert payment.get_app_subscription('app-1', uid='user-1')['has_cancellable_subscription']


def test_search_cannot_forget_an_observed_purchase(stripe_mock, monkeypatch):
    hits = iter([['sub_1', 'sub_2'], ['sub_1']])
    monkeypatch.setattr(stripe_utils, 'find_app_subscription_ids', lambda *args: next(hits))
    assert_unconfirmed()
    assert stripe_mock.scheduled == {'sub_1', 'sub_2'}


def test_detail_cannot_confirm_an_issued_renewal_after_cancel(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'active', 'cancel_at_period_end': True}
    stripe_mock.scheduled.add('sub_1')
    stripe_mock.final['sub_1'] = {'latest_invoice': {'status': 'open'}}
    assert payment.get_app_subscription('app-1', uid='user-1')['has_cancellable_subscription']
    stripe_mock.final.clear()
    assert not payment.get_app_subscription('app-1', uid='user-1')['has_cancellable_subscription']
