"""Opt-in synthetic Stripe sandbox verification of schedule discount preservation and promo redemption.

STRIPE_API_KEY must be a standard ``sk_test_`` key. Creates disposable sandbox products,
prices, coupons, promotion codes, customers, and subscriptions; never touches production data.

Run from backend:
  python -m pytest --confcutdir=tests/integration/billing \
    tests/integration/billing/test_schedule_promo_discounts_stripe.py -v
"""

import os
import time
import uuid
from unittest.mock import Mock

import pytest
import stripe
from fastapi import FastAPI
from fastapi.testclient import TestClient

if not os.environ.get('STRIPE_API_KEY', '').startswith('sk_test_'):
    pytest.skip('Requires an explicitly supplied standard Stripe sandbox key', allow_module_level=True)

from models.users import PlanType, Subscription, SubscriptionStatus  # noqa: E402
from routers import payment  # noqa: E402
from utils import promotion_redemption  # noqa: E402


@pytest.fixture(scope='module')
def sandbox_env():
    stripe.api_key = os.environ['STRIPE_API_KEY']
    product = stripe.Product.create(name='Omi Schedule Discount QA', metadata={'purpose': 'schedule-discount-qa'})
    monthly = stripe.Price.create(
        product=product.id,
        currency='usd',
        unit_amount=2999,
        recurring={'interval': 'month'},
        metadata={'purpose': 'schedule-discount-qa'},
    )
    annual = stripe.Price.create(
        product=product.id,
        currency='usd',
        unit_amount=26991,
        recurring={'interval': 'year'},
        metadata={'purpose': 'schedule-discount-qa'},
    )
    coupon = stripe.Coupon.create(
        percent_off=100,
        duration='repeating',
        duration_in_months=12,
        applies_to={'products': [product.id]},
        metadata={'purpose': 'schedule-discount-qa'},
    )
    try:
        yield {'product': product, 'monthly': monthly, 'annual': annual, 'coupon': coupon}
    finally:
        stripe.Coupon.delete(coupon.id)
        stripe.Price.modify(monthly.id, active=False)
        stripe.Price.modify(annual.id, active=False)
        stripe.Product.modify(product.id, active=False)


def _setup_client(monkeypatch, sandbox_env, sub_id: str, period_start: int, period_end: int):
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', sandbox_env['monthly'].id)
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', sandbox_env['annual'].id)
    stored = Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id=sub_id,
        current_price_id=sandbox_env['monthly'].id,
        current_period_start=period_start,
        current_period_end=period_end,
    )
    monkeypatch.setattr(payment.users_db, 'get_user_subscription', lambda uid: stored)
    monkeypatch.setattr(payment.users_db, 'get_user_valid_subscription', lambda uid: stored)
    monkeypatch.setattr(payment.users_db, 'update_user_subscription', Mock())
    monkeypatch.setattr(promotion_redemption.users_db, 'get_user_subscription', lambda uid: stored)
    monkeypatch.setattr(promotion_redemption.redemptions_db, 'claim', lambda *a, **kw: True)
    monkeypatch.setattr(promotion_redemption.redemptions_db, 'release', Mock())
    app = FastAPI()
    app.include_router(payment.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: 'sandbox-uid'
    app.dependency_overrides[payment.auth.get_current_user_uid_no_byok_validation] = lambda: 'sandbox-uid'
    return TestClient(app)


def test_redeem_then_switch_to_annual_preserves_discount_on_both_phases(monkeypatch, sandbox_env):
    customer = stripe.Customer.create(
        payment_method='pm_card_visa',
        invoice_settings={'default_payment_method': 'pm_card_visa'},
        metadata={'purpose': 'schedule-discount-qa'},
    )
    promo = stripe.PromotionCode.create(
        coupon=sandbox_env['coupon'].id,
        code=f'OMISCHED{uuid.uuid4().hex[:8].upper()}',
        max_redemptions=1,
    )
    sub = stripe.Subscription.create(
        customer=customer.id,
        items=[{'price': sandbox_env['monthly'].id}],
        metadata={'uid': 'sandbox-uid', 'sub_type': 'unlimited_v2'},
    )
    try:
        client = _setup_client(monkeypatch, sandbox_env, sub.id, sub.current_period_start, sub.current_period_end)
        res = promotion_redemption.redeem_promotion_code('sandbox-uid', promo.code)
        assert res['status'] == 'applied'

        resp = client.post('/v1/payments/upgrade-subscription', json={'price_id': sandbox_env['annual'].id})
        assert resp.status_code == 200, resp.text
        sched = stripe.SubscriptionSchedule.retrieve(resp.json()['schedule_id'])
        assert len(sched.phases) == 2
        assert sched.phases[0].get('discounts')
        assert sched.phases[1].get('discounts')
    finally:
        stripe.Subscription.cancel(sub.id)
        stripe.Customer.delete(customer.id)


def test_switch_to_annual_then_redeem_is_refused_and_leaves_the_code_active(monkeypatch, sandbox_env):
    customer = stripe.Customer.create(
        payment_method='pm_card_visa',
        invoice_settings={'default_payment_method': 'pm_card_visa'},
        metadata={'purpose': 'schedule-discount-qa'},
    )
    promo = stripe.PromotionCode.create(
        coupon=sandbox_env['coupon'].id,
        code=f'OMIREV{uuid.uuid4().hex[:8].upper()}',
        max_redemptions=1,
    )
    sub = stripe.Subscription.create(
        customer=customer.id,
        items=[{'price': sandbox_env['monthly'].id}],
        metadata={'uid': 'sandbox-uid', 'sub_type': 'unlimited_v2'},
    )
    try:
        client = _setup_client(monkeypatch, sandbox_env, sub.id, sub.current_period_start, sub.current_period_end)
        resp = client.post('/v1/payments/upgrade-subscription', json={'price_id': sandbox_env['annual'].id})
        assert resp.status_code == 200, resp.text
        sched_id = resp.json()['schedule_id']

        with pytest.raises(promotion_redemption.RedemptionError) as excinfo:
            promotion_redemption.redeem_promotion_code('sandbox-uid', promo.code)
        assert excinfo.value.status_code == 409
        sched = stripe.SubscriptionSchedule.retrieve(sched_id)
        assert not sched.phases[1].get('discounts')
        assert stripe.PromotionCode.retrieve(promo.id).active is True
    finally:
        stripe.Subscription.cancel(sub.id)
        stripe.Customer.delete(customer.id)


@pytest.mark.parametrize('billing_mode', ['classic', 'flexible'])
def test_scheduled_yearly_price_is_invoiced_once_at_the_switch(monkeypatch, sandbox_env, billing_mode):
    clock = stripe.test_helpers.TestClock.create(frozen_time=int(time.time()))

    def advance(frozen_time: int) -> None:
        stripe.test_helpers.TestClock.advance(clock.id, frozen_time=frozen_time)
        deadline = time.monotonic() + 120
        while stripe.test_helpers.TestClock.retrieve(clock.id).status != 'ready':
            assert time.monotonic() < deadline, 'test clock did not settle'
            time.sleep(2)

    try:
        customer = stripe.Customer.create(
            payment_method='pm_card_visa',
            invoice_settings={'default_payment_method': 'pm_card_visa'},
            test_clock=clock.id,
        )
        created = stripe.Subscription.create(
            customer=customer.id,
            items=[{'price': sandbox_env['monthly'].id}],
            metadata={'uid': 'sandbox-uid', 'sub_type': 'unlimited_v2'},
            billing_mode={'type': billing_mode},
            stripe_version='2025-06-30.basil',  # first version that accepts billing_mode
        )
        sub = stripe.Subscription.retrieve(created.id)
        client = _setup_client(monkeypatch, sandbox_env, sub.id, sub.current_period_start, sub.current_period_end)
        resp = client.post('/v1/payments/upgrade-subscription', json={'price_id': sandbox_env['annual'].id})
        assert resp.status_code == 200, resp.text

        def totals() -> list[int]:
            return sorted(row.total for row in stripe.Invoice.list(subscription=sub.id, limit=10).data)

        advance(sub.current_period_end - 3600)
        assert totals() == [2999]
        advance(sub.current_period_end + 7200)
        switched = stripe.Subscription.retrieve(sub.id)
        assert switched.current_period_start == sub.current_period_end
        assert totals() == [2999, 26991]
        assert not stripe.InvoiceItem.list(customer=customer.id, pending=True).data
        advance(switched.current_period_end + 7200)
        assert totals() == [2999, 26991, 26991]
    finally:
        stripe.test_helpers.TestClock.delete(clock.id)
