"""Support's immediate-cancel rule (Dec 13 2026): until when a canceled-now subscription keeps its plan.

Shapes follow live Stripe (API 2024-04-10 events, 2024-11-20 SDK reads): a subscription's ``discount`` carries its
coupon object; the older Shopify year coupon is ``once``, so after the first invoice only that invoice names it.
"""

import pytest

from utils import cancel_grace
from utils.subscription_state_machine import project_subscription
from models.users import PlanType

DAY = 86400
NOW = 1_900_000_000
PERIOD_END = NOW + 20 * DAY
TRIAL_END = NOW + 5 * DAY
YEAR_END = NOW + 360 * DAY

ZERO = {'id': 'in_1', 'status': 'paid', 'total': 0, 'amount_paid': 0}
PAID = {'id': 'in_1', 'status': 'paid', 'total': 26991, 'amount_paid': 26991}


def _coupon(coupon_id, percent_off=100.0, **fields):
    return {'id': coupon_id, 'percent_off': percent_off, **fields}


def _discount(coupon, end=None):
    return {'id': 'di_1', 'coupon': coupon, 'start': NOW - 10 * DAY, 'end': end}


CODE_YEAR_DISCOUNT = _discount(_coupon('omi_shopify_pro_year_20261102', duration='repeating'), end=YEAR_END)
CREATOR = _discount(_coupon('creator_three_months', duration='repeating'))
HALF_OFF = _discount(_coupon('stay_offer', percent_off=50.0))
OLD_YEAR = _discount(_coupon('PchpQw20', duration='once'))


def _sub(metadata=None, **fields):
    sub = {
        'id': 'sub_1',
        'status': 'canceled',
        'metadata': {'uid': 'uid_1', **(metadata or {})},
        'current_period_start': NOW - 10 * DAY,
        'current_period_end': PERIOD_END,
        'trial_end': None,
        'ended_at': NOW - 60,
        'canceled_at': NOW - 60,
        'discount': None,
        'discounts': [],
        'items': {'data': [{'price': {'id': 'price_pro'}}]},
    }
    sub.update(fields)
    return sub


def _trial(**fields):
    return _sub(trial_end=TRIAL_END, current_period_end=TRIAL_END, **fields)


def kept(sub, invoice, refunded=False):
    calls = []

    def read_refund():
        calls.append(1)
        return refunded

    result = cancel_grace.kept_until(sub, invoice, NOW, read_refund)
    kept.refund_reads = len(calls)
    return result


MARKER = {'prepaid_code_redemption': '1'}
EXTENSION = {'shopify_order': '#1001', 'prepaid_days': '365', 'manual_extension': 'intercom-1'}


# --- rule 1: the marker ends it now, before every other rule --------------------------------------------------


@pytest.mark.parametrize(
    'sub,invoice',
    [
        (_sub(MARKER), PAID),
        (_sub(MARKER, discount=CODE_YEAR_DISCOUNT), ZERO),  # beats a code year
        (_trial(metadata={**MARKER, **EXTENSION}), ZERO),  # beats a Shopify extension
        (_trial(metadata=MARKER), ZERO),  # beats an ordinary trial
    ],
)
def test_marker_ends_now(sub, invoice):
    assert kept(sub, invoice) is None
    assert kept.refund_reads == 0


# --- rule 3a: code year, to the discount's end ----------------------------------------------------------------


@pytest.mark.parametrize('invoice', [ZERO, PAID, None, {'id': 'in_1', 'status': 'void', 'total': 0}])
def test_code_year_keeps_to_the_discount_end_whatever_the_invoice(invoice):
    assert kept(_sub(discount=CODE_YEAR_DISCOUNT), invoice) == YEAR_END
    assert kept.refund_reads == 0  # a Shopify refund ends it only through the marker


def test_code_year_behind_a_trial_runs_past_stripes_period_end():
    canceled = _trial(discount=CODE_YEAR_DISCOUNT)
    assert canceled['current_period_end'] < YEAR_END
    assert kept(canceled, ZERO) == YEAR_END
    assert cancel_grace.latest_end(canceled) == YEAR_END


def test_refunded_code_year_without_the_marker_keeps_pro():
    assert kept(_sub(discount=CODE_YEAR_DISCOUNT), PAID, refunded=True) == YEAR_END


def test_code_year_beats_rule_5_its_own_zero_invoice_is_100_percent_off():
    assert kept(_sub(discount=CODE_YEAR_DISCOUNT), ZERO) == YEAR_END
    assert kept(_sub(discount=CREATOR), ZERO) is None


def test_code_year_that_is_over_falls_through_to_the_later_rules():
    over = _discount(CODE_YEAR_DISCOUNT['coupon'], end=NOW - 1)
    assert kept(_sub(discount=over), ZERO) is None
    assert kept(_sub(discount=over), PAID) == PERIOD_END


def test_newer_api_discount_shape_is_read():
    newer = {'id': 'di_1', 'source': {'coupon': 'omi_shopify_pro_year_20261102'}, 'end': YEAR_END}
    assert kept(_sub(discounts=[newer]), ZERO) == YEAR_END


# --- rule 3b: a Shopify term redeemed as a coupon, to the period its first invoice paid for -----------------


def test_old_year_coupon_on_the_first_invoice_keeps_the_paid_period():
    year = _sub(current_period_end=NOW + 300 * DAY)
    assert kept(year, {**ZERO, 'discount': OLD_YEAR}) == NOW + 300 * DAY
    assert kept(year, {**ZERO, 'discounts': [OLD_YEAR]}) == NOW + 300 * DAY


def test_old_year_coupon_still_on_a_trialing_subscription_keeps_its_date():
    assert kept(_trial(discount=OLD_YEAR), ZERO) == TRIAL_END


def test_old_year_renewed_with_a_card_is_rule_6():
    assert kept(_sub(), PAID) == PERIOD_END
    assert kept(_sub(), PAID, refunded=True) is None


def _amount_off(coupon_id, cents, duration='once'):
    return _coupon(coupon_id, percent_off=None, amount_off=cents, duration=duration)


# Paid on Shopify, redeemed in Stripe as an amount-off coupon (never 100% off, so rule 5 would end them now).
SHOPIFY_ONCE = {
    'monthly_first_month': _discount(_amount_off('31HHBoYp', 2999)),
    'pro_year': _discount(_amount_off('7Yu36kA7', 27000)),
    'bundle': _discount(_amount_off('OJTiG8hS', 20000)),
}


@pytest.mark.parametrize('discount', SHOPIFY_ONCE.values(), ids=SHOPIFY_ONCE.keys())
def test_shopify_once_coupon_keeps_the_paid_period_whatever_the_invoice(discount):
    term = _sub(current_period_end=NOW + 300 * DAY)
    for invoice in ({**ZERO, 'discount': discount}, {**ZERO, 'discounts': [discount]}):
        assert kept(term, invoice) == NOW + 300 * DAY
        assert kept(term, {**invoice, 'status': 'void'}) == NOW + 300 * DAY
    assert kept(_trial(discount=discount), ZERO) == TRIAL_END


def _on_a_line(discount):
    return {**ZERO, 'discount': None, 'discounts': [], 'lines': {'data': [{'id': 'il_1', 'discounts': [discount]}]}}


def test_shopify_once_coupon_on_an_invoice_line_keeps_the_paid_period():
    assert kept(_sub(), _on_a_line(SHOPIFY_ONCE['bundle'])) == PERIOD_END
    # Unexpanded, a line names only the discount's id: no coupon, so the read must expand line discounts.
    assert kept(_sub(), _on_a_line('di_1')) is None


def test_100_percent_code_on_an_invoice_line_ends_a_trial_now():
    assert kept(_trial(), _on_a_line(CREATOR)) is None


FIRST_3_MONTHS = 'B5XN4vco'


@pytest.mark.parametrize(
    'discount_end,period_end,expected',
    [
        (NOW + 60 * DAY, PERIOD_END, NOW + 60 * DAY),  # the paid 3 months outlast the month Stripe billed
        (NOW + 10 * DAY, PERIOD_END, PERIOD_END),  # the period runs past the discount: the later wins
        (None, PERIOD_END, PERIOD_END),  # no end on the discount: the period end
        (NOW - DAY, PERIOD_END, PERIOD_END),
    ],
)
def test_first_3_months_keeps_to_the_later_of_discount_end_and_period_end(discount_end, period_end, expected):
    discount = _discount(_amount_off(FIRST_3_MONTHS, 2999, duration='repeating'), end=discount_end)
    assert kept(_sub(current_period_end=period_end, discount=discount), ZERO) == expected
    assert kept(_sub(current_period_end=period_end), {**ZERO, 'discount': discount}) == expected


def test_first_3_months_window_stays_open_to_the_discount_end():
    discount = _discount(_amount_off(FIRST_3_MONTHS, 2999, duration='repeating'), end=NOW + 60 * DAY)
    assert cancel_grace.latest_end(_sub(current_period_end=NOW - DAY, discount=discount)) == NOW + 60 * DAY


def test_first_3_months_over_and_renewed_is_rule_6():
    assert kept(_sub(), PAID) == PERIOD_END


# --- rule 3c: Support's extensions and older grants (shopify_order, no marker), to the trial end -------------


TWO_YEARS = NOW + 700 * DAY


@pytest.mark.parametrize('invoice', [ZERO, None, {'id': 'in_1', 'status': 'void', 'total': 26991, 'amount_paid': 0}])
def test_extension_keeps_to_the_trial_end_whatever_the_invoice(invoice):
    assert kept(_sub(EXTENSION, trial_end=TWO_YEARS, current_period_end=TWO_YEARS), invoice) == TWO_YEARS


def test_extension_keeps_the_later_paid_through_date():
    paid_later = _sub(EXTENSION, trial_end=NOW + 30 * DAY, current_period_end=NOW + 300 * DAY)
    assert kept(paid_later, PAID) == NOW + 300 * DAY
    # A refund of the app payment drops only the paid-through part.
    assert kept(paid_later, PAID, refunded=True) == NOW + 30 * DAY


def test_extension_trial_end_later_than_paid_through_wins():
    assert kept(_sub(EXTENSION, trial_end=TWO_YEARS, current_period_end=PERIOD_END), PAID) == TWO_YEARS


def test_extension_with_both_dates_over_ends_now():
    assert kept(_sub(EXTENSION, trial_end=NOW - DAY, current_period_end=NOW - 1), PAID) is None


def test_extension_beats_rule_5():
    assert kept(_sub(EXTENSION, trial_end=TWO_YEARS, discount=CREATOR), ZERO) == TWO_YEARS


def test_code_year_beats_an_extension_on_the_same_subscription():
    both = _sub(EXTENSION, trial_end=NOW + 30 * DAY, current_period_end=NOW + 30 * DAY, discount=CODE_YEAR_DISCOUNT)
    assert kept(both, ZERO) == YEAR_END


# --- rule 4: an ordinary trial, to the trial end --------------------------------------------------------------


def test_ordinary_trial_keeps_to_the_trial_end():
    assert kept(_trial(), ZERO) == TRIAL_END


def test_trial_with_a_partial_discount_is_still_ordinary():
    assert kept(_trial(discount=HALF_OFF), ZERO) == TRIAL_END


def test_support_agent_cancel_now_shape_keeps_the_trial():
    # DELETE /v1/subscriptions/{id} with only cancellation_details: no proration invoice, so the latest invoice is
    # still the $0 subscription_create trial invoice (live: 28 of 29 such cancels since Nov 23 read Pro to trial end).
    invoice = {**ZERO, 'billing_reason': 'subscription_create', 'subtotal': 0}
    canceled = _trial(metadata={'sub_type': 'unlimited'}, cancellation_details={'reason': 'cancellation_requested'})
    assert kept(canceled, invoice) == TRIAL_END


# --- rule 5: any other $0 latest invoice ends now -------------------------------------------------------------


@pytest.mark.parametrize(
    'sub',
    [
        _trial(discount=CREATOR),  # a 100%-off code during a trial
        _sub(discount=CREATOR),
        _sub(discount=_discount(_coupon('free_forever', duration='forever'))),
        _sub(),  # a $0 period with no trial and no code on the subscription
        _sub(trial_end=NOW - DAY),  # trial already over before the cancel
    ],
)
def test_other_zero_invoice_ends_now(sub):
    assert kept(sub, ZERO) is None
    assert kept.refund_reads == 0


def test_100_percent_code_named_only_on_the_invoice_ends_a_trial_now():
    assert kept(_trial(), {**ZERO, 'discount': CREATOR}) is None


# --- rule 6: a paid invoice above $0, unchanged -------------------------------------------------------------


def test_paid_invoice_keeps_to_the_period_end():
    assert kept(_sub(), PAID) == PERIOD_END
    assert kept.refund_reads == 1


@pytest.mark.parametrize('status', ['open', 'void', 'uncollectible', 'draft'])
def test_unpaid_invoice_ends_now(status):
    assert kept(_sub(), {**PAID, 'status': status, 'amount_paid': 0}) is None
    assert kept.refund_reads == 0


def test_refund_of_the_time_left_ends_now():
    assert kept(_sub(), PAID, refunded=True) is None


def test_no_invoice_ends_now():
    assert kept(_sub(), None) is None


def test_invoice_settled_from_credit_balance_counts_as_paid():
    assert kept(_sub(), {'status': 'paid', 'total': 2999, 'amount_paid': 0}) == PERIOD_END


def test_period_already_over_reads_no_refund():
    assert kept(_sub(current_period_end=NOW - 1), PAID) is None
    assert kept.refund_reads == 0


def test_invoice_without_amounts_reads_as_paid():
    # Older fixtures and payloads with no amount keep today's paid-through grace.
    assert kept(_sub(), {'id': 'in_1', 'status': 'paid'}) == PERIOD_END
    assert cancel_grace._charged_nothing(_sub(), {'status': 'paid'}) is False
    assert cancel_grace._charged_nothing(_sub(), {'amount_paid': 0}) is True
    assert cancel_grace._charged_nothing(_sub(), {'total': 0, 'amount_paid': 0}) is True
    assert cancel_grace._charged_nothing(_sub(), None) is False


CREDIT = {'id': 'in_1', 'status': 'paid', 'total': -16000, 'amount_paid': 0, 'amount_due': 0}


@pytest.mark.parametrize('billing_reason', ['subscription_update', 'manual', None])
def test_credit_invoice_is_not_a_free_period(billing_reason):
    # A downgrade bills at once (``payment.py`` plan change): the latest invoice is a credit for paid time.
    assert kept(_sub(), {**CREDIT, 'billing_reason': billing_reason}) == PERIOD_END


def test_plan_change_invoice_of_zero_is_rule_6():
    swap = {**ZERO, 'billing_reason': 'subscription_update'}
    assert kept(_sub(), swap) == PERIOD_END
    assert kept(_sub(), {**swap, 'status': 'open'}) is None
    # A plan swap inside a trial still ends at the trial end.
    assert kept(_trial(), swap) == TRIAL_END


def test_plan_change_under_a_100_percent_code_is_still_rule_5():
    swap = {**ZERO, 'billing_reason': 'subscription_update'}
    assert kept(_sub(discount=CREATOR), swap) is None
    assert kept(_trial(), {**swap, 'discount': CREATOR}) is None


# --- Support's addition: a marker plan that reaches its own end ---------------------------------------------


def _switched_on(status, **fields):
    # Support's new grants: marker + manual_redemption + shopify_order + prepaid_days, cancel_at = trial_end.
    end = NOW + 30 * DAY
    sub = _sub(
        {**MARKER, 'manual_redemption': 'intercom-1', 'shopify_order': '#1001', 'prepaid_days': '30'},
        status=status,
        trial_end=end,
        current_period_end=end,
        cancel_at=end,
        cancel_at_period_end=False,
        ended_at=None,
        canceled_at=None,
    )
    sub.update(fields)
    return sub


def test_running_marker_plan_reads_pro_to_its_end():
    row = project_subscription(_switched_on('trialing'), PlanType.unlimited_v2, {})
    assert row.plan == PlanType.unlimited_v2
    assert row.current_period_end == NOW + 30 * DAY
    assert row.prepaid is True


def test_marker_plan_ending_at_its_own_end_ends_then_not_before():
    end = NOW + 30 * DAY
    natural = _switched_on('canceled', ended_at=end, canceled_at=end)
    # Delivered at the end (or later): nothing left to keep, the plan ends normally.
    assert cancel_grace.latest_end(natural) == end
    assert cancel_grace.kept_until(natural, ZERO, end, lambda: False) is None
    assert cancel_grace.kept_until(natural, ZERO, end + 5, lambda: False) is None


def test_marker_plan_canceled_early_ends_now():
    early = _switched_on('canceled', ended_at=NOW - 60, canceled_at=NOW - 60)
    assert cancel_grace.kept_until(early, ZERO, NOW, lambda: False) is None
