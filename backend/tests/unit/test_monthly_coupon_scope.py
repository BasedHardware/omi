"""The same Stripe product sells both monthly and annual Pro."""

import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import stripe
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.unit.fixtures.subscription_mutation import subscription_locks  # noqa: F401
from models.users import PlanType, Subscription, SubscriptionStatus
from database import checkout_intents
from routers import payment, redeem_code
from utils import prepaid_code_redemption as prepaid
from utils import promotion_redemption as redemption

MONTH, YEAR, PLUS = 'price_pro_month', 'price_pro_year', 'price_plus_month'
CHECKOUT = '/v1/payments/checkout-session'
CHANGE = '/v1/payments/upgrade-subscription'
REDEEM = '/v1/payments/redeem-code'
SHORT = [
    ('31HHBoYp', 1),
    ('J772qq1M', 1),
    ('B5XN4vco', 3),
    ('6Y0T3Rby', 3),
    ('omi_shopify_pro_month_20261217', 1),
    ('omi_late_ship_month_20261217', 1),
    ('omi_shopify_pro_3month_20261217', 3),
]
AMOUNTS = {'usd': 2999, 'gbp': 2299, 'eur': 2699, 'jpy': 4750}


def price(pid):
    return stripe.Price.construct_from(
        dict(
            id=pid,
            currency='usd',
            product='prod_plus' if pid == PLUS else 'prod_pro',
            unit_amount=26991 if pid == YEAR else 2999,
            currency_options={k: {'unit_amount': v} for k, v in AMOUNTS.items()},
            recurring=dict(interval='year' if pid == YEAR else 'month', interval_count=1),
        ),
        'fake',
    )


@pytest.fixture
def case(subscription_locks, monkeypatch):
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', MONTH)
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', YEAR)
    monkeypatch.setenv('STRIPE_PLUS_MONTHLY_PRICE_ID', PLUS)
    now = int(time.time())
    sub = dict(
        id='sub_fixture',
        status='active',
        currency='usd',
        customer='cus_fixture',
        current_period_start=now - 100,
        current_period_end=now + 86400,
        items={'data': [{'id': 'si_fixture', 'price': price(MONTH)}]},
    )
    stored = Subscription(
        plan=PlanType.unlimited_v2, status=SubscriptionStatus.active, stripe_subscription_id=sub['id']
    )
    coupon = dict(
        id=SHORT[0][0],
        valid=True,
        percent_off=100,
        duration='repeating',
        duration_in_months=1,
        applies_to={'products': ['prod_pro']},
    )
    promo = dict(id='promo_fixture', active=True, max_redemptions=1, coupon=coupon)
    state = SimpleNamespace(sub=sub, promo=promo, coupon=coupon, currency='usd')

    def stub(owner, name, value=None):
        mock = Mock(return_value=value)
        monkeypatch.setattr(owner, name, mock)
        return mock

    stub(payment.users_db, 'get_user_subscription', stored)
    stub(payment.users_db, 'get_stripe_customer_id', 'cus_fixture')
    stub(payment.subscription_utils, 'can_user_make_payment', (True, None))
    stub(payment.subscription_utils, 'new_buyer_single_plan_violation')
    stub(payment.yearly_switch_price_test, 'arm')
    stub(payment.auth, '_enforce_rate_limit')
    state.reactivate = stub(payment, '_try_reactivate_subscription')
    state.release = stub(payment, '_release_attached_schedules', [])
    stub(stripe.SubscriptionSchedule, 'list', SimpleNamespace(data=[]))
    stub(payment, '_store_modified_subscription', stored)
    monkeypatch.setattr(
        payment, '_new_buyer_checkout_currency', lambda *a: None if state.currency == 'usd' else state.currency
    )
    monkeypatch.setattr(payment.local_currency, 'retrieve_with_options', price)
    monkeypatch.setattr(stripe.Price, 'retrieve', price)
    monkeypatch.setattr(
        stripe.Subscription, 'retrieve', lambda *a, **kw: stripe.Subscription.construct_from(sub, 'fake')
    )
    monkeypatch.setattr(
        stripe.PromotionCode,
        'list',
        lambda **kw: SimpleNamespace(data=[stripe.PromotionCode.construct_from(promo, 'fake')]),
    )
    monkeypatch.setattr(stripe.Coupon, 'retrieve', lambda *a, **kw: stripe.Coupon.construct_from(coupon, 'fake'))
    stub(checkout_intents, 'rollout', 'qa')
    stub(checkout_intents, 'intent', {'seed': 'fixture', 'customer': 'cus_fixture'})
    stub(stripe.Subscription, 'search', SimpleNamespace(data=[]))
    stub(stripe.checkout.Session, 'list', SimpleNamespace(data=[]))
    state.checkout = stub(
        stripe.checkout.Session, 'create', SimpleNamespace(id='cs_fixture', url='https://example.com')
    )
    stub(payment.redemptions_db, 'get')
    state.claim = stub(redemption.redemptions_db, 'claim', True)
    state.deactivate = stub(stripe.PromotionCode, 'modify')
    state.modify = stub(stripe.Subscription, 'modify')
    state.modify.side_effect = lambda sid, **kw: stripe.Subscription.construct_from({**sub, **kw}, 'fake')
    state.schedule = stub(stripe.SubscriptionSchedule, 'create', SimpleNamespace(id='sched_fixture'))
    state.phases = stub(stripe.SubscriptionSchedule, 'modify')
    app = FastAPI()
    app.include_router(payment.router)
    app.include_router(redeem_code.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: 'fixture'
    state.client = TestClient(app)
    return state


@pytest.fixture(params=SHORT)
def short(case, request):
    coupon_id, months = request.param
    case.coupon.update(id=coupon_id, duration_in_months=months)
    return case


def assert_refused(case, response):
    assert response.status_code == 400, response.text
    assert response.json() == {'detail': 'This code is for the monthly Omi Pro plan.'}
    for call in (
        case.reactivate,
        case.checkout,
        case.claim,
        case.deactivate,
        case.modify,
        case.release,
        case.schedule,
        case.phases,
    ):
        call.assert_not_called()


@pytest.mark.parametrize('currency', AMOUNTS)
def test_monthly_checkout_and_redemption(short, currency):
    short.currency = short.sub['currency'] = currency
    response = short.client.post(CHECKOUT, json={'price_id': MONTH, 'promotion_code': 'TEST', 'currency': currency})
    assert response.status_code == 200, response.text
    params = short.checkout.call_args.kwargs
    assert params['currency'] == currency
    assert params['discounts'] == [{'promotion_code': 'promo_fixture'}]
    response = short.client.post(REDEEM, json={'code': 'TEST'})
    assert response.status_code == 200, response.text
    assert short.modify.call_args.kwargs['discounts'] == [{'coupon': short.coupon['id']}]


@pytest.mark.parametrize('target', [YEAR, PLUS])
def test_checkout_rejects_wrong_price_before_reactivation(short, target):
    assert_refused(short, short.client.post(CHECKOUT, json={'price_id': target, 'promotion_code': 'TEST'}))


@pytest.mark.parametrize('target', [MONTH, YEAR, PLUS])
def test_checkout_without_preapplied_code_keeps_hosted_entry(case, target):
    response = case.client.post(CHECKOUT, json={'price_id': target})
    assert response.status_code == 200, response.text
    params = case.checkout.call_args.kwargs
    assert params['allow_promotion_codes'] is True
    assert ('choose Monthly' in params['custom_text']['submit']['message']) is (target == YEAR)


@pytest.mark.parametrize('status', ['trialing', 'active'])
def test_annual_redemption_never_consumes_code(short, status):
    short.sub['status'] = status
    short.sub['items']['data'][0]['price'] = price(YEAR)
    assert_refused(short, short.client.post(REDEEM, json={'code': 'TEST'}))


@pytest.mark.parametrize('current,status', [(PLUS, 'active'), (MONTH, 'trialing'), (MONTH, 'active')])
def test_cross_plan_trial_and_scheduled_change_refused(short, current, status):
    short.sub['items']['data'][0]['price'] = price(current)
    short.sub.update(status=status, trial_end=int(time.time()) + 86400)
    short.promo['coupon'] = short.coupon['id']
    assert_refused(short, short.client.post(CHANGE, json={'price_id': YEAR, 'promotion_code': 'TEST'}))


def test_switch_now_retains_its_stricter_refusal(short):
    response = short.client.post(CHANGE, json={'price_id': YEAR, 'switch_now': True, 'promotion_code': 'TEST'})
    assert response.status_code == 409
    short.modify.assert_not_called()
    short.release.assert_not_called()


def test_existing_discount_cannot_follow_trial_to_yearly(short):
    short.sub.update(
        status='trialing', trial_end=int(time.time()) + 86400, discount={'source': {'coupon': short.coupon['id']}}
    )
    assert_refused(short, short.client.post(CHANGE, json={'price_id': YEAR}))


def test_monthly_phase_gets_promotion(short):
    short.sub['items']['data'][0]['price'] = price(YEAR)
    response = short.client.post(CHANGE, json={'price_id': MONTH, 'promotion_code': 'TEST'})
    assert response.status_code == 200, response.text
    assert short.phases.call_args.kwargs['phases'][1]['discounts'] == [{'promotion_code': 'promo_fixture'}]


@pytest.mark.parametrize(
    'coupon_id,months', [('omi_shopify_pro_year_20261102', 12), ('omi_shopify_pro_2year_20261227', 24), ('rWZbg1Do', 3)]
)
def test_other_codes_still_pass_through_on_yearly(case, coupon_id, months):
    case.coupon.update(id=coupon_id, duration_in_months=months)
    for path in (CHECKOUT, CHANGE):
        response = case.client.post(path, json={'price_id': YEAR, 'promotion_code': 'TEST'})
        assert response.status_code == 200, response.text
    assert case.checkout.call_args.kwargs['discounts'] == [{'promotion_code': 'promo_fixture'}]
    assert case.phases.call_args.kwargs['phases'][1]['discounts'] == [{'promotion_code': 'promo_fixture'}]
    case.sub['items']['data'][0]['price'] = price(YEAR)
    response = case.client.post(REDEEM, json={'code': 'TEST'})
    assert response.status_code == 200, response.text
    assert case.modify.call_args.kwargs['discounts'] == [{'coupon': coupon_id}]


def test_cardless_uses_only_monthly_price_even_on_retry(short, monkeypatch):
    monkeypatch.setattr(prepaid, '_has_live_plan', lambda *a, **kw: False)
    monkeypatch.setattr(prepaid, '_play_live', lambda uid: (False, None))
    claim_read = Mock(return_value=None)
    monkeypatch.setattr(prepaid.redemptions_db, 'get', claim_read)
    monkeypatch.setattr(prepaid.redemptions_db, 'set_subscription', Mock())
    create = Mock(return_value=stripe.Subscription.construct_from(short.sub, 'fake'))
    monkeypatch.setattr(stripe.Subscription, 'create', create)
    result = prepaid.redeem_prepaid_code('fixture', 'TEST')
    assert result['months'] == short.coupon['duration_in_months']
    assert create.call_args.kwargs['items'] == [{'price': MONTH}]
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', YEAR)
    for claim in (None, {'uid': 'fixture', 'months': result['months'], 'ends_at': result['ends_at']}):
        claim_read.return_value = claim
        with pytest.raises(prepaid.PrepaidCodeError) as exc:
            prepaid.redeem_prepaid_code('fixture', 'TEST')
        assert exc.value.reason == prepaid.NOT_PREPAID
    create.assert_called_once()


@pytest.mark.parametrize('target', [MONTH, YEAR])
def test_redeem_checks_upcoming_schedule_before_claim(case, monkeypatch, target):
    case.sub['schedule'] = 'sched_fixture'
    phase = {'start_date': int(time.time()) + 86400, 'items': [{'price': price(target)}]}
    read = Mock(return_value=stripe.SubscriptionSchedule.construct_from({'phases': [phase]}, 'fake'))
    monkeypatch.setattr(stripe.SubscriptionSchedule, 'retrieve', read)
    response = case.client.post(REDEEM, json={'code': 'TEST'})
    read.assert_any_call('sched_fixture', expand=['phases.items.price'])
    if target == YEAR:
        assert_refused(case, response)
    else:
        assert response.status_code == 200, response.text


def test_existing_discount_ids_are_expanded_before_scheduling(case, monkeypatch):
    case.sub['discounts'] = ['di_1', 'di_2']
    expanded = [{'coupon': '31HHBoYp'}, {'coupon': case.coupon}]
    read = Mock(side_effect=[stripe.Subscription.construct_from(case.sub, 'fake'), {'discounts': expanded}])
    monkeypatch.setattr(stripe.Subscription, 'retrieve', read)
    assert_refused(case, case.client.post(CHANGE, json={'price_id': YEAR}))
    assert read.call_args.kwargs == {'expand': ['discounts']}


@pytest.mark.parametrize('first', [CHANGE, REDEEM])
def test_trial_change_and_redemption_serialize_before_stripe_write(case, first):
    case.sub.update(status='trialing', trial_end=int(time.time()) + 86400)
    requests = {CHANGE: {'price_id': YEAR}, REDEEM: {'code': 'TEST'}}
    other = REDEEM if first == CHANGE else CHANGE
    competing = []

    def write(sid, **params):
        # The winner has read monthly with no discount but has not written yet.
        competing.append(case.client.post(other, json=requests[other]))
        if first == CHANGE:
            case.sub['items']['data'][0]['price'] = price(YEAR)
        else:
            case.sub['discount'] = {'coupon': case.coupon}
        return stripe.Subscription.construct_from(case.sub, 'fake')

    case.modify.side_effect = write
    response = case.client.post(first, json=requests[first])
    assert response.status_code == 200, response.text
    assert [r.status_code for r in competing] == [503]
    # After release the loser sees the winner's new price or discount.
    retry = case.client.post(other, json=requests[other])
    assert retry.status_code == 400
    assert retry.json() == {'detail': 'This code is for the monthly Omi Pro plan.'}
    case.modify.assert_called_once()
    assert case.claim.call_count == (first == REDEEM)
    assert case.deactivate.call_count == (first == REDEEM)


@pytest.mark.parametrize('path', [CHANGE, REDEEM])
def test_no_stripe_write_if_subscription_lock_unavailable(case, subscription_locks, path):
    subscription_locks.lock.side_effect = ConnectionError()
    response = case.client.post(path, json={'price_id': YEAR} if path == CHANGE else {'code': 'TEST'})
    assert response.status_code == 503
    case.modify.assert_not_called()
    case.schedule.assert_not_called()
    case.claim.assert_not_called()
    case.deactivate.assert_not_called()


@pytest.mark.parametrize('path', [CHANGE, REDEEM])
def test_prepaid_account_lock_blocks_plan_and_promotion_before_subscription_write(case, monkeypatch, path):
    monkeypatch.setattr(payment.subscription_mutation, 'trial_overlap_enabled', lambda uid: True)
    with payment.subscription_mutation.claim_lock('fixture'):
        response = case.client.post(path, json={'price_id': YEAR} if path == CHANGE else {'code': 'TEST'})
    assert response.status_code == 503
    case.modify.assert_not_called()
    case.schedule.assert_not_called()
    case.claim.assert_not_called()
