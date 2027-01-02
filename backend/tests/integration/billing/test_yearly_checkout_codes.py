"""Hosted Checkout regression. Use existing, unused sandbox promotion IDs. Never submit the form.

Set STRIPE_API_KEY (sk_test_), QA_YEARLY_PRICE, QA_PROMO_12 and QA_PROMO_24, then run
python -m pytest --confcutdir=tests/integration/billing tests/integration/billing/test_yearly_checkout_codes.py
with Aside CLI installed. The seven-day trial alone makes today's total zero, so check both totals.
"""

import json
import os
import subprocess
import uuid

import pytest
import stripe

from utils import stripe as stripe_utils

APPLY = """
const checkout = await openTab(%s);
try {
    const box = checkout.getByRole('textbox', {name: 'Add promotion code'});
    await box.fill(secret('promo'));
    await box.press('Enter');
    await checkout.getByRole('button', {name: 'Remove promotion code'}).waitFor({timeout: 15000});
    let result = '';
    for (let i = 0; i < 20; i++) {
        result = (await snapshot(checkout)).tree;
        if (result.includes('Total after trial US$0.00')) break;
        await sleep(250);
    }
    if (!result.includes('7 days free') || !result.includes('Total after trial US$0.00') ||
        !result.includes('Total due today US$0.00') || !result.includes('100%% off %d billing cycle')) {
        throw new Error('Wrong trial, discount duration or total');
    }
} finally {
    await closeTab(checkout);
}
"""


@pytest.mark.parametrize('months', [12, 24])
def test_typed_code_covers_yearly_trial(months):
    if not os.getenv('STRIPE_API_KEY', '').startswith('sk_test_'):
        pytest.skip('Requires Stripe sandbox credentials')
    price = stripe.Price.retrieve(os.environ['QA_YEARLY_PRICE'])
    promo = stripe.PromotionCode.retrieve(os.environ[f'QA_PROMO_{months}'])
    assert not price.livemode and not promo.livemode and promo.active
    assert price.recurring.interval == 'year' and price.recurring.interval_count == 1
    assert price.currency == 'usd' and price.unit_amount > 0
    assert promo.coupon.duration_in_months == months and promo.coupon.percent_off == 100
    assert not promo.restrictions.minimum_amount
    run = uuid.uuid4().hex
    session = stripe_utils.create_subscription_checkout_session(run, price.id, idempotency_key=run, trial_period_days=7)
    assert not session.livemode
    try:
        assert session.allow_promotion_codes and not session.discounts
        assert session.url.startswith('https://checkout.stripe.com/')
        proc = subprocess.run(
            ['aside', 'repl', '--secret', 'promo=env:QA_CODE', '--file', '-'],
            input=APPLY % (json.dumps(session.url), months // 12),
            env={'PATH': os.environ['PATH'], 'HOME': os.environ['HOME'], 'QA_CODE': promo.code},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, 'Hosted code entry or total check failed'
        updated = stripe.checkout.Session.retrieve(session.id)
        assert updated.status == 'open' and updated.amount_total == 0
        assert [d.promotion_code for d in updated.discounts] == [promo.id]
    finally:
        stripe.checkout.Session.expire(session.id)
