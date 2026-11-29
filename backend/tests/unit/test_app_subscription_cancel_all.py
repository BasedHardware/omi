"""DELETE /v1/apps/{app_id}/subscription must cancel every live subscription for uid+app_id.

Payment links create a new Stripe customer and subscription per purchase, so one user can hold several.
"""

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


class _Updated:
    def __init__(self, sub_id):
        self.sub_id = sub_id

    def to_dict(self):
        return {'cancel_at_period_end': True, 'current_period_end': 1800000000}


@pytest.fixture
def stripe_mock(monkeypatch):
    state = SimpleNamespace(search=[], modified=[], fail_on=set(), queries=[])

    def search(query, limit=None):
        state.queries.append(query)
        return SimpleNamespace(auto_paging_iter=lambda: iter(state.search))

    def modify(sub_id, **kwargs):
        if sub_id in state.fail_on:
            raise stripe.error.APIError('Stripe is unavailable', http_status=500)
        state.modified.append((sub_id, kwargs))
        return _Updated(sub_id)

    monkeypatch.setattr(stripe_utils.stripe, 'api_key', 'sk_test_x')
    monkeypatch.setattr(stripe_utils.stripe.Subscription, 'search', staticmethod(search))
    monkeypatch.setattr(stripe_utils.stripe.Subscription, 'modify', staticmethod(modify))
    monkeypatch.setattr(payment, 'find_app_subscription', lambda *a, **k: state.primary)
    state.primary = None
    return state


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
    assert all(kw == {'cancel_at_period_end': True} for _, kw in stripe_mock.modified)
    assert (
        "metadata['uid']:'user-1'" in stripe_mock.queries[0] and "metadata['app_id']:'app-1'" in stripe_mock.queries[0]
    )
    assert result['status'] == 'success' and result['cancel_at_period_end'] is True


def test_duplicate_found_only_by_search_is_cancelled_when_primary_lookup_misses_it(stripe_mock):
    stripe_mock.search = [_Sub(id='sub_dup', status='trialing')]

    payment.cancel_app_subscription('app-1', uid='user-1')

    assert [sid for sid, _ in stripe_mock.modified] == ['sub_dup']


def test_single_subscription_user_behaves_as_before(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'active'}
    stripe_mock.search = [_Sub(id='sub_1', status='active')]

    result = payment.cancel_app_subscription('app-1', uid='user-1')

    assert stripe_mock.modified == [('sub_1', {'cancel_at_period_end': True})]
    assert result == {
        'status': 'success',
        'message': 'Subscription scheduled for cancellation at the end of the current billing period',
        'cancel_at_period_end': True,
        'current_period_end': 1800000000,
    }


def test_no_live_subscription_is_404(stripe_mock):
    with pytest.raises(HTTPException) as exc:
        payment.cancel_app_subscription('app-1', uid='user-1')
    assert exc.value.status_code == 404


def test_stripe_error_returns_clear_4xx_not_500_and_still_cancels_the_rest(stripe_mock):
    stripe_mock.primary = {'id': 'sub_1', 'status': 'active'}
    stripe_mock.search = [_Sub(id='sub_1', status='active'), _Sub(id='sub_2', status='active')]
    stripe_mock.fail_on = {'sub_1'}

    with pytest.raises(HTTPException) as exc:
        payment.cancel_app_subscription('app-1', uid='user-1')

    assert exc.value.status_code == 400
    assert exc.value.detail == 'Stripe is unavailable'  # route's existing 400 mapping (_stripe_client_error_detail)
    assert [sid for sid, _ in stripe_mock.modified] == ['sub_2']


def test_modify_subscription_raises_instead_of_returning_none(stripe_mock):
    stripe_mock.fail_on = {'sub_1'}
    with pytest.raises(stripe.error.StripeError):
        stripe_utils.modify_subscription('sub_1', cancel_at_period_end=True)
