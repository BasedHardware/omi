"""Switch price test: who it enrolls, which arm, and what GET /v1/payments/yearly-switch offers each arm."""

import os
from collections import Counter
from types import SimpleNamespace
from unittest.mock import patch

import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

from models.users import PlanType, Subscription  # noqa: E402
import routers.yearly_switch as router  # noqa: E402
import utils.yearly_switch as ys  # noqa: E402
import utils.yearly_switch_price_test as pt  # noqa: E402
from utils import omi_flags  # noqa: E402
from tests.unit.test_yearly_switch import DEFINITIONS, NOW, YEARLY, _invoice, _sub  # noqa: E402

COUPON = SimpleNamespace(valid=True, duration='once', percent_off=None, currency='usd', amount_off=7091)


@pytest.fixture(autouse=True)
def _catalog(monkeypatch):
    monkeypatch.setattr(ys, '_plan_definitions', lambda: DEFINITIONS)


def _resolver(rules):
    return lambda key, uid: rules.get(key)


ON = omi_flags.Resolved(True)


# Enrollment and arms


@pytest.mark.parametrize('rule', [None, omi_flags.Resolved(False)])
def test_an_absent_or_off_rule_enrolls_nobody(rule):
    assert pt.arm('u1', resolve=_resolver({pt.TEST_FLAG_KEY: rule})) is None


def test_the_arm_is_a_third_each_and_independent_of_the_rollout_bucket():
    uids = [f'uid-{i}' for i in range(9000)]
    counts = Counter(pt.arm_for(uid) for uid in uids)
    assert set(counts) == set(pt.ARMS)
    assert all(2800 < n < 3200 for n in counts.values())
    # Readers in the first 10% of the rollout are spread over the arms, not packed into one.
    early = [uid for uid in uids if omi_flags.rollout_hash(pt.TEST_FLAG_KEY, uid) < 0.10]
    early_counts = Counter(pt.arm_for(uid) for uid in early)
    assert all(n > len(early) * 0.25 for n in early_counts.values())


def test_an_enrolled_reader_keeps_their_arm():
    resolve = _resolver({pt.TEST_FLAG_KEY: ON})
    assert all(pt.arm(f'u{i}', resolve=resolve) == pt.arm_for(f'u{i}') for i in range(50))


def test_a_closed_tests_winner_goes_to_every_enrolled_reader():
    won = _resolver({pt.TEST_FLAG_KEY: omi_flags.Resolved(True, variant=pt.FIRST_YEAR)})
    assert {pt.arm(f'u{i}', resolve=won) for i in range(50)} == {pt.FIRST_YEAR}
    typo = _resolver({pt.TEST_FLAG_KEY: omi_flags.Resolved(True, variant='first_year')})
    assert all(pt.arm(f'u{i}', resolve=typo) == pt.arm_for(f'u{i}') for i in range(50))


def test_a_reader_another_listed_experiment_enrolls_is_left_out():
    rule = omi_flags.Resolved(True, payload='{"exclusive_with": ["cancel-flow-offer"]}')
    assert pt.arm('u1', resolve=_resolver({pt.TEST_FLAG_KEY: rule, 'cancel-flow-offer': ON})) is None
    off = omi_flags.Resolved(False)
    assert pt.arm('u1', resolve=_resolver({pt.TEST_FLAG_KEY: rule, 'cancel-flow-offer': off})) == pt.arm_for('u1')


@pytest.mark.parametrize('payload', ['not json', '{"exclusive_with": "x"}', '{"exclusive_with": [""]}', '[]'])
def test_an_unreadable_payload_enrolls_nobody(payload):
    rule = omi_flags.Resolved(True, payload=payload)
    assert pt.arm('u1', resolve=_resolver({pt.TEST_FLAG_KEY: rule})) is None


# The coupon


def test_the_coupon_must_bring_the_yearly_price_to_exactly_199_once():
    assert pt.coupon_refusal(26991, COUPON) is None
    assert pt.coupon_refusal(29991, COUPON) == 'coupon_mismatch'  # a new yearly price: no silent other price
    assert pt.coupon_refusal(None, COUPON) == 'coupon_mismatch'
    for over in ({'valid': False}, {'duration': 'repeating'}, {'currency': 'eur'}, {'percent_off': 26.3}):
        assert pt.coupon_refusal(26991, SimpleNamespace(**{**COUPON.__dict__, **over})) == 'coupon_mismatch'


def test_an_unreadable_coupon_is_refused():
    with patch.object(pt.stripe.Coupon, 'retrieve', side_effect=pt.stripe.error.APIConnectionError('down')):
        assert pt.coupon_refusal(26991) == 'coupon_unavailable'
    with patch.object(pt.stripe.Coupon, 'retrieve', return_value=COUPON) as retrieve:
        assert pt.coupon_refusal(26991) is None
    retrieve.assert_called_once_with('omi-yearly-switch-first-year-199')


def test_switch_metadata_records_the_arm_and_monthly_tenure():
    assert pt.switch_metadata(_sub(), 'first_year_199', NOW) == {
        'omi_yearly_switch_arm': 'first_year_199',
        'omi_monthly_paid_days': '40',
    }
    # Paid time starts after a trial.
    trial = _sub(start_date=NOW - 100 * 86400, trial_end=NOW - 93 * 86400)
    assert pt.switch_metadata(trial, 'holdout', NOW)['omi_monthly_paid_days'] == '93'


# The offer


def _fy_invoice(amount_due=24492 - 7091, discounts=('di_fy',), off=7091):
    return dict(_invoice(amount_due=amount_due), discounts=list(discounts), total_discount_amounts=[{'amount': off}])


def _offer(first_year, invoice=None, coupon=COUPON, preview=True):
    with (
        patch.object(ys.stripe.Subscription, 'retrieve', return_value=_sub()),
        patch.object(ys.stripe.Price, 'retrieve', return_value=YEARLY),
        patch.object(ys.stripe.Invoice, 'create_preview', return_value=invoice or _fy_invoice()) as create_preview,
        patch.object(pt.stripe.Coupon, 'retrieve', return_value=coupon),
    ):
        return ys.get_offer('sub_1', preview=preview, now=NOW, first_year=first_year), create_preview


def test_the_first_year_offer_previews_the_switch_with_the_coupon():
    offer, create_preview = _offer(first_year=True)
    assert offer.eligible
    assert (offer.first_year_amount, offer.yearly_amount, offer.amount_due_today) == (19900, 26991, 17401)
    assert create_preview.call_args.kwargs['discounts'] == [{'coupon': 'omi-yearly-switch-first-year-199'}]


def test_the_first_year_offer_without_preview_reads_no_invoice():
    offer, create_preview = _offer(first_year=True, preview=False)
    assert offer.first_year_amount == 19900 and offer.amount_due_today is None
    create_preview.assert_not_called()


def test_a_broken_coupon_leaves_the_full_price_offer(monkeypatch, stored):
    bad = SimpleNamespace(**{**COUPON.__dict__, 'valid': False})
    offer, create_preview = _offer(first_year=True, invoice=_invoice(), coupon=bad)
    assert offer.eligible and offer.first_year_amount is None and offer.amount_due_today == 24492
    assert 'discounts' not in create_preview.call_args.kwargs
    monkeypatch.setattr(router.yearly_switch, 'get_offer', lambda *args, **kwargs: offer)
    monkeypatch.setattr(router.price_test, 'arm', lambda uid: pt.FIRST_YEAR)
    body = router.get_yearly_switch_endpoint(preview=True, first_year_offer=True, uid='u1')
    assert body.eligible and body.experiment_arm is None


@pytest.mark.parametrize(
    'invoice',
    [
        _fy_invoice(discounts=('di_fy', 'di_customer'), off=7591),  # a second discount
        _fy_invoice(off=5000),  # not the coupon's amount
        _invoice(amount_due=24492 - 7091),  # no discount at all
    ],
)
def test_a_first_year_preview_carrying_anything_but_the_coupon_hides_the_offer(invoice):
    offer, _ = _offer(first_year=True, invoice=invoice)
    assert (offer.eligible, offer.reason) == (False, 'discounted')


def test_the_full_price_offer_never_reads_the_coupon():
    with patch.object(pt.stripe.Coupon, 'retrieve') as retrieve:
        offer, create_preview = _offer(first_year=False, invoice=_invoice())
    assert offer.first_year_amount is None and offer.amount_due_today == 24492
    retrieve.assert_not_called()


# GET /v1/payments/yearly-switch per arm


@pytest.fixture
def stored(monkeypatch):
    subscription = Subscription(plan=PlanType.unlimited_v2, stripe_subscription_id='sub_1')
    monkeypatch.setattr(router.users_db, 'get_user_subscription', lambda uid: subscription)


def _endpoint(monkeypatch, arm, first_year_offer, eligible=True):
    seen = {}

    def fake_offer(subscription_id, preview=False, first_year=False):
        seen['first_year'] = first_year
        offer = ys.evaluate(_sub() if eligible else _sub(status='past_due'), YEARLY, NOW)
        return ys.replace(offer, first_year_amount=19900) if first_year and offer.eligible else offer

    monkeypatch.setattr(router.yearly_switch, 'get_offer', fake_offer)
    monkeypatch.setattr(router.price_test, 'arm', lambda uid: arm)
    body = router.get_yearly_switch_endpoint(preview=False, first_year_offer=first_year_offer, uid='u1')
    return body, seen['first_year']


def test_not_enrolled_gets_todays_offer(monkeypatch, stored):
    body, first_year = _endpoint(monkeypatch, None, True)
    assert body.eligible and body.experiment_arm is None and body.first_year_amount is None and not first_year


def test_control_arm_gets_todays_offer_labelled(monkeypatch, stored):
    body, first_year = _endpoint(monkeypatch, 'control', True)
    assert body.eligible and body.experiment_arm == 'control' and body.first_year_amount is None
    assert not first_year


def test_first_year_arm_gets_199_only_from_an_app_that_can_show_it(monkeypatch, stored):
    body, first_year = _endpoint(monkeypatch, 'first_year_199', True)
    assert body.eligible and first_year and body.first_year_amount == 19900
    assert body.experiment_arm == 'first_year_199' and body.yearly_amount == 26991
    # An older app would show "$199.00/yr" with no word about the renewal: it gets today's offer.
    body, first_year = _endpoint(monkeypatch, 'first_year_199', False)
    assert body.eligible and not first_year and body.first_year_amount is None and body.experiment_arm is None


@pytest.mark.parametrize('first_year_offer', [True, False])
def test_holdout_gets_no_offer_on_any_build_and_learns_its_arm(monkeypatch, stored, first_year_offer):
    body, _ = _endpoint(monkeypatch, 'holdout', first_year_offer)
    assert (body.eligible, body.reason, body.experiment_arm) == (False, 'holdout', 'holdout')
    assert body.savings_amount is None and body.price_id is None


@pytest.mark.parametrize('arm', ['control', 'first_year_199', 'holdout'])
def test_an_ineligible_reader_is_not_reported_in_any_arm(monkeypatch, stored, arm):
    body, _ = _endpoint(monkeypatch, arm, True, eligible=False)
    assert (body.eligible, body.reason, body.experiment_arm) == (False, 'status', None)


def test_a_reader_without_a_subscription_is_never_enrolled(monkeypatch):
    monkeypatch.setattr(router.users_db, 'get_user_subscription', lambda uid: None)
    monkeypatch.setattr(router.price_test, 'arm', lambda uid: pytest.fail('no lookup without a subscription'))
    body = router.get_yearly_switch_endpoint(preview=False, first_year_offer=True, uid='u1')
    assert (body.eligible, body.reason, body.experiment_arm) == (False, 'no_subscription', None)
