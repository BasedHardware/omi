"""Support's immediate-cancel rule (Dec 13 2026): until when a canceled-now subscription keeps its plan.

Shapes follow live Stripe (API 2024-04-10 events, 2024-11-20 SDK reads): a subscription's ``discount`` carries its
coupon object; the older Shopify year coupon is ``once``, so after the first invoice only that invoice names it.
"""

from datetime import datetime, timezone

import pytest

from utils import cancel_grace, cancel_grace_reads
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


# --- rule 3b: a Shopify term redeemed as a coupon --------------------------------------------------------------


def test_old_year_coupon_on_the_first_invoice_keeps_the_paid_period():
    year = _sub(current_period_end=NOW + 300 * DAY)
    assert kept(year, {**ZERO, 'discount': OLD_YEAR}) == NOW + 300 * DAY
    assert kept(year, {**ZERO, 'discounts': [OLD_YEAR]}) == NOW + 300 * DAY


def test_old_year_coupon_still_on_a_trialing_subscription_keeps_its_date():
    assert kept(_trial(discount=OLD_YEAR), ZERO) == TRIAL_END


def test_old_year_renewed_with_a_card_is_rule_6():
    assert kept(_sub(), PAID) == PERIOD_END
    assert kept(_sub(), PAID, refunded=True) is None


def utc(*parts):
    return int(datetime(*parts, tzinfo=timezone.utc).timestamp())


# NOW is 2030-03-17 17:46 UTC. Support's dates (Dec 13 2026): the calendar months the shop sold, from the trial end.
MONTH_1, MONTHS_3, YEAR = '31HHBoYp', 'B5XN4vco', ('7Yu36kA7', 'OJTiG8hS')
SHOP_COUPONS = (MONTH_1, MONTHS_3, *YEAR)
CUSTOM_CENTS = {MONTH_1: 2999, MONTHS_3: 2999, '7Yu36kA7': 27000, 'OJTiG8hS': 20000}


def _shop(coupon_id, start=None):
    coupon = _coupon(coupon_id, percent_off=None, amount_off=CUSTOM_CENTS[coupon_id])
    return {**_discount(coupon), 'start': start}


def _shop_sub(coupon_id, *, start, trial_end=None, period_end, on_invoice=False, interval='month', **fields):
    """A Shopify-term subscription cancelled now. A once coupon still in its trial sits on the subscription; after the
    trial only its $0 invoice names it. The repeating 3-month coupon stays on the subscription."""
    discount = _shop(coupon_id, start)
    sub = _sub(
        start_date=start,
        trial_end=trial_end,
        current_period_end=period_end,
        discount=None if on_invoice else discount,
        items={'data': [{'price': {'id': 'price_pro', 'recurring': {'interval': interval}}}]},
        **fields,
    )
    return sub, {**ZERO, 'discount': discount if on_invoice else None}


IN_TRIAL_END = utc(2030, 3, 31, 12)  # a 7-day trial ending on a month's last day
IN_TRIAL_START = utc(2030, 3, 24, 12)


@pytest.mark.parametrize(
    'coupon_id,expected',
    [
        (MONTH_1, utc(2030, 4, 30, 12)),  # + 1 calendar month: Mar 31 -> Apr 30
        (MONTHS_3, utc(2030, 6, 30, 12)),
        ('7Yu36kA7', utc(2031, 3, 31, 12)),  # + 1 year, not the trial end Stripe reports as the period end
        ('OJTiG8hS', utc(2031, 3, 31, 12)),
    ],
)
@pytest.mark.parametrize('interval', ['month', 'year'])
def test_shop_term_cancelled_in_its_trial_runs_from_the_trial_end(coupon_id, expected, interval):
    sub, invoice = _shop_sub(
        coupon_id, start=IN_TRIAL_START, trial_end=IN_TRIAL_END, period_end=IN_TRIAL_END, interval=interval
    )
    assert kept(sub, invoice) == expected
    assert cancel_grace.latest_end(sub) == expected  # a late event still finds the window open


SHOP_MONTH = 'omi_shopify_pro_month_20261217'
SHOP_QUARTER = 'omi_shopify_pro_3month_20261217'
LATE_MONTH = 'omi_late_ship_month_20261217'


def _repeating(coupon_id):
    months = 3 if coupon_id == SHOP_QUARTER else 1
    return _discount(_coupon(coupon_id, duration='repeating', duration_in_months=months))


@pytest.mark.parametrize('currency', ['usd', 'gbp', 'eur', 'jpy'])
@pytest.mark.parametrize(
    'coupon_id,expected',
    [(SHOP_MONTH, utc(2030, 4, 30, 12)), (SHOP_QUARTER, utc(2030, 6, 30, 12)), (LATE_MONTH, utc(2030, 4, 30, 12))],
)
def test_repeating_months_follow_the_trial(currency, coupon_id, expected):
    discount = _repeating(coupon_id)
    sub = _sub(currency=currency, trial_end=IN_TRIAL_END, current_period_end=IN_TRIAL_END, discount=discount)
    invoice = {**ZERO, 'currency': currency, 'discount': discount}
    assert kept(sub, invoice) == expected
    assert cancel_grace.latest_end(sub) == expected
    ran_out = {**sub, 'ended_at': IN_TRIAL_END}
    assert cancel_grace.kept_until(ran_out, invoice, IN_TRIAL_END, lambda: False) == expected
    assert kept({**sub, 'metadata': MARKER}, invoice) is None


@pytest.mark.parametrize('coupon_id,expected', [(SHOP_MONTH, utc(2030, 4, 7)), (SHOP_QUARTER, utc(2030, 6, 7))])
def test_repeating_shop_term_without_trial_is_fixed_at_redemption(coupon_id, expected):
    start = utc(2030, 3, 7)
    discount = {**_repeating(coupon_id), 'start': start, 'end': expected}
    sub = _sub(start_date=start, current_period_start=start, current_period_end=utc(2030, 4, 7), discount=discount)
    invoice = {**ZERO, 'discount': discount}
    assert kept(sub, invoice) == expected
    assert cancel_grace.kept_until(sub, invoice, expected, lambda: False) is None
    later = {**sub, 'current_period_start': utc(2030, 6, 7), 'current_period_end': utc(2030, 7, 7)}
    assert kept(later, invoice) == expected
    assert kept(later, PAID) == utc(2030, 7, 7)
    assert kept(later, PAID, refunded=True) == expected


@pytest.mark.parametrize('delay,end_month', [(0, 4), (5, 4), (60, 4), (61, 5), (600, 5), (3600, 5), (DAY, 5)])
def test_signup_grace_is_bounded_by_the_window_from_subscription_start(delay, end_month):
    start = utc(2030, 3, 10, 12)
    sub = _sub(
        start_date=start,
        current_period_start=start,
        current_period_end=utc(2030, 4, 10, 12),
        discount={**_repeating(SHOP_MONTH), 'start': start + delay},
    )
    expected = utc(2030, end_month, 10, 12)
    invoice = ZERO if end_month == 4 else PAID
    assert cancel_grace.kept_until(sub, invoice, start + 2 * DAY, lambda: False) == expected
    assert cancel_grace.latest_end(sub) == expected


@pytest.mark.parametrize('coupon_id,last_month', [(SHOP_MONTH, 5), (SHOP_QUARTER, 7)])
@pytest.mark.parametrize('has_anchor', [True, False])
def test_shop_code_redeemed_mid_period_keeps_the_last_discounted_renewal(coupon_id, last_month, has_anchor):
    start, end = utc(2030, 3, 10), utc(2030, last_month, 10)
    discount = {**_repeating(coupon_id), 'start': utc(2030, 3, 20), 'end': utc(2030, last_month - 1, 20)}
    for month, day in [(3, 25), (4, 10), (4, 15), (4, 25), (last_month - 1, 25)]:
        canceled = utc(2030, month, day)
        period = 3 if canceled <= utc(2030, 4, 10) else month
        sub = _sub(
            start_date=start,
            billing_cycle_anchor=start if has_anchor else None,
            current_period_start=utc(2030, period, 10),
            current_period_end=utc(2030, period + 1, 10),
            canceled_at=canceled,
            ended_at=canceled,
            discount=discount if canceled < discount['end'] else None,
        )
        invoice = PAID if period == 3 else _on_a_line(discount)
        for now in (canceled, end - 1):
            assert cancel_grace.kept_until(sub, invoice, now, lambda: False) == end
        assert cancel_grace.kept_until(sub, invoice, end, lambda: False) is None
        assert cancel_grace.kept_until({**sub, 'metadata': MARKER}, invoice, canceled, lambda: False) is None
        if sub['discount'] and period > 3:
            assert cancel_grace.kept_until(sub, ZERO, canceled, lambda: False) == end


def test_subscription_alone_proves_a_shop_month_after_a_zero_renewal():
    discount = {**_repeating(SHOP_MONTH), 'start': utc(2030, 3, 20), 'end': utc(2030, 4, 20)}
    sub = _sub(current_period_start=utc(2030, 4, 10), current_period_end=utc(2030, 5, 10), discount=discount)
    assert cancel_grace.kept_until(sub, ZERO, utc(2030, 4, 15), lambda: False) == utc(2030, 5, 10)


@pytest.mark.parametrize('has_anchor', [True, False])
def test_deleted_quarter_without_end_keeps_the_same_term_across_short_months(has_anchor):
    start = utc(2030, 1, 31, 12)
    discount = {**_repeating(SHOP_QUARTER), 'start': utc(2030, 3, 1), 'deleted': True}
    del discount['end']
    end = utc(2030, 6, 30, 12)
    for month in (2, 3, 4, 5):
        sub = _sub(
            start_date=start,
            billing_cycle_anchor=start if has_anchor else None,
            current_period_start=cancel_grace._add_months(start, month - 1),
            current_period_end=cancel_grace._add_months(start, month),
        )
        assert cancel_grace.kept_until(sub, _on_a_line(discount), utc(2030, month + 1, 2), lambda: False) == end


@pytest.mark.parametrize('coupon_id,end_month', [(SHOP_MONTH, 3), (SHOP_QUARTER, 5)])
@pytest.mark.parametrize('has_anchor', [True, False])
def test_february_renewal_preserves_the_original_billing_day(coupon_id, end_month, has_anchor):
    start = utc(2030, 1, 31, 12)
    expected = utc(2030, end_month, 31, 12)
    sub = _sub(
        start_date=start,
        billing_cycle_anchor=start if has_anchor else None,
        current_period_start=start,
        current_period_end=utc(2030, 2, 28, 12),
        discount={**_repeating(coupon_id), 'start': utc(2030, 2, 5)},
    )
    assert cancel_grace.kept_until(sub, PAID, utc(2030, 2, 6), lambda: False) == expected
    assert cancel_grace.latest_end(sub) == expected


@pytest.mark.parametrize('coupon_id,months', [(SHOP_MONTH, 1), (SHOP_QUARTER, 3)])
def test_repeating_shop_grace_is_bounded_by_the_window_and_the_months_sold(coupon_id, months):
    for day in (1, 28, 29, 30, 31):
        start = utc(2032, 1, day, 12)
        boundary = cancel_grace._add_months(start, 1)
        for redeemed in (start, start + 1, boundary - 1, boundary):
            shop = {**_repeating(coupon_id), 'start': redeemed}
            at_signup = redeemed <= start + 60
            term = cancel_grace._add_months(start, months if at_signup else months + 1)
            for late in (False, True):
                limit = cancel_grace._add_months(term, int(late))
                for period in range(months + 1):
                    sub = _sub(
                        start_date=start,
                        current_period_start=cancel_grace._add_months(start, period),
                        current_period_end=cancel_grace._add_months(start, period + 1),
                        discounts=[shop, _repeating(LATE_MONTH)] if late else [shop],
                    )
                    invoice = PAID if period == 0 and not at_signup else ZERO
                    for now in (redeemed, term - 1, limit):
                        result = cancel_grace.kept_until(sub, invoice, now, lambda: False)
                        if result is not None:
                            assert result <= cancel_grace.latest_end(sub)
                            assert result <= limit


def test_waiting_month_after_quarter_runs_from_the_term_even_when_the_paid_period_ended():
    sub = _sub(
        current_period_start=utc(2030, 3, 10),
        current_period_end=utc(2030, 4, 10),
        discounts=[{**_repeating(SHOP_QUARTER), 'start': utc(2030, 3, 20)}, _repeating(LATE_MONTH)],
    )
    end = utc(2030, 8, 10)
    assert cancel_grace.latest_end(sub) == end
    assert cancel_grace.kept_until(sub, PAID, end - 1, lambda: False) == end


def test_waiting_month_after_invoice_only_quarter_keeps_the_window_open_on_replay():
    shop = {**_repeating(SHOP_QUARTER), 'start': utc(2030, 3, 20)}
    sub = _sub(
        start_date=utc(2030, 3, 10),
        current_period_start=utc(2030, 4, 10),
        current_period_end=utc(2030, 5, 10),
        discount=_repeating(LATE_MONTH),
        latest_invoice=_on_a_line(shop),
    )
    end = utc(2030, 8, 10)
    assert cancel_grace.latest_end(sub) == end
    for now in (utc(2030, 4, 15), utc(2030, 7, 25)):
        assert cancel_grace_reads.grace_end(sub, now) == end


@pytest.mark.parametrize('offset', [0, DAY])
def test_repeating_shop_discount_cannot_cover_a_renewal_starting_at_or_after_expiry(offset):
    expiry = utc(2030, 4, 24, 12)
    discount = {**_repeating(SHOP_MONTH), 'start': IN_TRIAL_START, 'end': expiry}
    sub = _sub(
        trial_end=IN_TRIAL_END,
        current_period_start=expiry + offset,
        current_period_end=utc(2030, 5, 24, 12) + offset,
        ended_at=expiry + 2 * DAY,
        canceled_at=expiry + 2 * DAY,
    )
    invoice = {**ZERO, 'discount': discount}
    # The trial shifts the shop promise to Apr 30, but cannot shift Stripe's Apr 24 discount expiry.
    assert cancel_grace.kept_until(sub, invoice, expiry + 2 * DAY, lambda: False) == utc(2030, 4, 30, 12)
    assert cancel_grace.kept_until(sub, invoice, utc(2030, 5, 1), lambda: False) is None


@pytest.mark.parametrize(
    'returned,expected', [(100, utc(2030, 5, 10)), (2000, utc(2030, 4, 20)), (3000, utc(2030, 4, 20))]
)
def test_repeating_shop_term_survives_a_card_refund_but_only_paid_time_can_extend_it(returned, expected):
    discount = {**_repeating(SHOP_MONTH), 'start': utc(2030, 3, 20), 'end': utc(2030, 4, 20)}
    canceled = utc(2030, 3, 25)
    sub = _sub(
        current_period_start=utc(2030, 3, 10),
        current_period_end=utc(2030, 4, 10),
        ended_at=canceled,
        canceled_at=canceled,
        discount=discount,
    )
    invoice = {**PAID, 'total': 3000, 'amount_paid': 3000, 'charge': {'amount_refunded': returned}}
    for now in (canceled, utc(2030, 4, 15)):
        assert cancel_grace_reads.grace_end(sub, now, invoice) == expected


def test_refund_of_a_later_period_cannot_move_the_shop_anchor():
    discount = {**_repeating(SHOP_MONTH), 'start': utc(2030, 3, 1), 'end': utc(2030, 4, 1)}
    sub = _sub(
        current_period_start=utc(2030, 3, 10),
        current_period_end=utc(2030, 4, 10),
        discount=discount,
    )
    assert kept(sub, PAID, refunded=True) == utc(2030, 4, 10)


def test_repeating_late_month_waits_for_a_paid_period_but_is_never_added_twice():
    discount = _repeating(LATE_MONTH)
    end = utc(2030, 3, 31, 6)
    sub = _sub(discount=discount, current_period_end=end)
    assert kept(sub, PAID) == utc(2030, 4, 30, 6)
    assert kept(sub, PAID, refunded=True) is None
    assert kept(sub, {**PAID, 'status': 'open'}) is None
    assert kept(sub, {**PAID, 'discount': discount}) == end
    for trial_end in (None, NOW - 10 * DAY):
        in_use = {**sub, 'trial_end': trial_end}
        invoice = _on_a_line(discount)
        assert kept(in_use, invoice) == end
        assert cancel_grace.kept_until(in_use, invoice, end, lambda: False) is None
        assert kept({**in_use, 'discount': None}, invoice) == end


def test_first_month_after_the_trial_keeps_the_period_stripe_billed_at_zero():
    trial_end = utc(2030, 2, 28, 12)
    sub, invoice = _shop_sub(
        MONTH_1, start=utc(2030, 2, 21, 12), trial_end=trial_end, period_end=utc(2030, 3, 28, 12), on_invoice=True
    )
    assert kept(sub, invoice) == utc(2030, 3, 28, 12)
    assert kept(sub, {**invoice, 'status': 'void'}) == utc(2030, 3, 28, 12)  # whatever the invoice's status
    # A period end later than the shop's month (the anchor moved): the period Stripe billed at $0 runs to its end.
    moved, invoice = _shop_sub(
        MONTH_1, start=utc(2030, 2, 21, 12), trial_end=trial_end, period_end=utc(2030, 4, 2, 12), on_invoice=True
    )
    assert kept(moved, invoice) == utc(2030, 4, 2, 12)


def test_first_month_without_a_trial_keeps_the_period_end():
    sub, invoice = _shop_sub(MONTH_1, start=utc(2030, 3, 10, 8), period_end=utc(2030, 4, 10, 8), on_invoice=True)
    assert kept(sub, invoice) == utc(2030, 4, 10, 8)


def test_first_month_on_a_yearly_plan_after_the_trial_is_rule_6_with_the_shop_month_as_a_floor():
    trial_end = utc(2030, 3, 1, 12)
    sub, _ = _shop_sub(MONTH_1, start=utc(2030, 2, 22, 12), trial_end=trial_end, period_end=utc(2031, 3, 1, 12))
    charged = {**PAID, 'discount': _shop(MONTH_1)}  # Stripe billed the year less the shop's month
    sub['discount'] = None
    assert kept(sub, charged) == utc(2031, 3, 1, 12)
    assert kept(sub, charged, refunded=True) == utc(2030, 4, 1, 12)  # never earlier than the month the shop sold


def test_three_months_after_the_trial_run_from_the_trial_end_not_the_discount_end():
    sub, invoice = _shop_sub(
        MONTHS_3, start=utc(2030, 2, 21, 12), trial_end=utc(2030, 2, 28, 12), period_end=utc(2030, 3, 28, 12)
    )
    sub['discount']['end'] = utc(2030, 5, 21, 12)  # Stripe counts the 3 months from the start, a week early
    assert kept(sub, invoice) == utc(2030, 5, 28, 12)
    assert cancel_grace.latest_end(sub) == utc(2030, 5, 28, 12)


def test_three_months_without_a_trial_run_from_the_start_month_end_clamped():
    sub, invoice = _shop_sub(MONTHS_3, start=utc(2030, 1, 31, 9), period_end=utc(2030, 3, 31, 9))
    assert kept(sub, invoice) == utc(2030, 4, 30, 9)  # Jan 31 + 3 calendar months


def test_three_months_with_no_code_start_run_from_the_subscription_start():
    sub, invoice = _shop_sub(MONTHS_3, start=utc(2030, 2, 10, 9), period_end=utc(2030, 4, 10, 9))
    sub['discount']['start'] = None
    assert kept(sub, invoice) == utc(2030, 5, 10, 9)


def test_three_months_added_after_the_start_run_from_when_the_code_was_added():
    sub, invoice = _shop_sub(MONTHS_3, start=utc(2029, 12, 1), period_end=utc(2030, 3, 25))
    sub['discount']['start'] = utc(2030, 1, 25)
    assert kept(sub, invoice) == utc(2030, 4, 25)  # never earlier than Support's start + 3 months (Mar 1, past)


def test_three_months_over_and_paying_monthly_is_rule_6():
    # Month 5: Stripe dropped the discount and charges the plan.
    sub, _ = _shop_sub(MONTHS_3, start=utc(2029, 11, 10), period_end=utc(2030, 4, 10))
    sub['discount'] = None
    assert kept(sub, PAID) == utc(2030, 4, 10)
    assert kept(sub, PAID, refunded=True) is None
    # A shop date already past never shortens what rule 6 keeps.
    sub['discount'] = _shop(MONTHS_3, utc(2029, 11, 10))
    assert kept(sub, PAID) == utc(2030, 4, 10)
    assert kept(sub, PAID, refunded=True) is None


@pytest.mark.parametrize('coupon_id', YEAR)
def test_shop_year_after_the_trial_or_without_one_keeps_the_period_end(coupon_id):
    trial, invoice = _shop_sub(
        coupon_id, start=utc(2029, 6, 1), trial_end=utc(2029, 6, 8), period_end=utc(2030, 6, 8), on_invoice=True
    )
    assert kept(trial, invoice) == utc(2030, 6, 8)
    plain, invoice = _shop_sub(coupon_id, start=utc(2029, 6, 1), period_end=utc(2030, 6, 1), on_invoice=True)
    assert kept(plain, invoice) == utc(2030, 6, 1)


@pytest.mark.parametrize('coupon_id', SHOP_COUPONS)
def test_marker_ends_a_shop_term_now(coupon_id):
    sub, invoice = _shop_sub(
        coupon_id, start=IN_TRIAL_START, trial_end=IN_TRIAL_END, period_end=IN_TRIAL_END, metadata=MARKER
    )
    assert kept(sub, invoice) is None


# --- rule 3d: the late-shipping free month (once, $29.99 off the next invoice) ----------------------------------

FREE_MONTH = {**_discount(_coupon('J772qq1M', percent_off=None, amount_off=2999, duration='once')), 'start': None}


def test_free_month_in_use_keeps_the_period_it_made_free():
    sub = _sub(current_period_end=utc(2030, 4, 2, 9))
    assert kept(sub, {**ZERO, 'billing_reason': 'subscription_cycle', 'discount': FREE_MONTH}) == utc(2030, 4, 2, 9)


def test_free_month_waiting_in_a_trial_runs_a_month_past_the_trial_end():
    # Live shape: on the subscription and on its $0 trial invoice.
    sub = _sub(trial_end=IN_TRIAL_END, current_period_end=IN_TRIAL_END, discount=FREE_MONTH)
    assert kept(sub, {**ZERO, 'discount': FREE_MONTH}) == utc(2030, 4, 30, 12)
    assert cancel_grace.latest_end(sub) == utc(2030, 4, 30, 12)


def test_free_month_waiting_in_a_paid_period_adds_a_month_to_it():
    sub = _sub(current_period_end=utc(2030, 3, 31, 6), discount=FREE_MONTH)
    assert kept(sub, PAID) == utc(2030, 4, 30, 6)


@pytest.mark.parametrize('status', ['open', 'void', 'uncollectible'])
def test_free_month_waiting_behind_an_unpaid_period_ends_now(status):
    sub = _sub(current_period_end=NOW + 300 * DAY, discount=FREE_MONTH)
    assert kept(sub, {**PAID, 'status': status, 'amount_paid': 0}) is None


def test_free_month_waiting_behind_a_refunded_period_ends_now():
    sub = _sub(current_period_end=NOW + 300 * DAY, discount=FREE_MONTH)
    assert kept(sub, PAID, refunded=True) is None
    assert kept.refund_reads == 1


def test_free_month_waiting_behind_a_free_code_ends_now():
    assert kept(_sub(discount=CREATOR, discounts=[FREE_MONTH]), ZERO) is None


def test_free_month_is_the_same_when_the_trial_runs_out():
    # A portal cancel at period end: Stripe ends it at the trial end (or a moment later) with only the $0 invoice.
    sub = _sub(trial_end=IN_TRIAL_END, current_period_end=IN_TRIAL_END, discount=FREE_MONTH)
    for late in (0, 30):
        ran_out = {**sub, 'ended_at': IN_TRIAL_END + late, 'canceled_at': IN_TRIAL_START}
        for now in (IN_TRIAL_END + late, IN_TRIAL_END + 9 * DAY):  # on time, and an event that lands days later
            assert cancel_grace.kept_until(ran_out, ZERO, now, lambda: False) == utc(2030, 4, 30, 12)


def test_free_month_is_the_same_when_a_paid_period_runs_out():
    period_end, month_end = utc(2030, 3, 31, 6), utc(2030, 4, 30, 6)
    cut = _sub(current_period_end=period_end, discount=FREE_MONTH)
    assert kept(cut, PAID) == month_end
    ran_out = {**cut, 'ended_at': period_end, 'canceled_at': NOW}
    for sub in (cut, {**ran_out, 'ended_at': period_end + 30}, ran_out):
        for now in (period_end + 30, period_end + 9 * DAY, month_end - 1):  # any later event gives the same date
            assert cancel_grace.kept_until(sub, PAID, now, lambda: False) == month_end
            assert cancel_grace.kept_until(sub, PAID, now, lambda: True) is None
            assert cancel_grace.kept_until(sub, {**PAID, 'status': 'open'}, now, lambda: False) is None
        assert cancel_grace.kept_until(sub, PAID, month_end, lambda: False) is None
    assert cancel_grace.latest_end(ran_out) == month_end
    free_code = {**ran_out, 'discount': CREATOR, 'discounts': [FREE_MONTH]}
    assert cancel_grace.kept_until(free_code, ZERO, period_end, lambda: False) is None


def test_free_month_in_use_ends_with_its_month():
    month_end = utc(2030, 4, 2, 9)
    in_use = _sub(current_period_end=month_end)  # a once code leaves the subscription when an invoice takes it
    invoice = {**ZERO, 'billing_reason': 'subscription_cycle', 'discount': FREE_MONTH}
    assert kept(in_use, invoice) == month_end
    assert cancel_grace.latest_end(in_use) == month_end
    assert cancel_grace.kept_until({**in_use, 'ended_at': month_end}, invoice, month_end, lambda: False) is None


@pytest.mark.parametrize('trial_end', [None, utc(2030, 2, 28, 12)])
def test_free_month_waiting_in_the_shops_first_month_adds_a_month_to_it(trial_end):
    # The included month was paid in the shop: a paid period, though Stripe billed $0 for it.
    month_end, with_month = utc(2030, 3, 28, 12), utc(2030, 4, 28, 12)
    sub, invoice = _shop_sub(
        MONTH_1, start=utc(2030, 2, 28, 12), trial_end=trial_end, period_end=month_end, on_invoice=True
    )
    assert kept(sub, invoice) == month_end
    sub['discount'] = FREE_MONTH
    assert kept(sub, invoice) == with_month
    assert cancel_grace.latest_end(sub) == with_month
    ran_out = {**sub, 'ended_at': month_end, 'canceled_at': NOW}
    for now in (month_end, month_end + 9 * DAY):
        assert cancel_grace.kept_until(ran_out, invoice, now, lambda: False) == with_month
    assert cancel_grace.kept_until(ran_out, invoice, with_month, lambda: False) is None


@pytest.mark.parametrize('late', [FREE_MONTH, _repeating(LATE_MONTH)])
@pytest.mark.parametrize('period_end_cancel', [False, True])
def test_late_month_waiting_after_a_repeating_shop_month_is_kept_once(late, period_end_cancel):
    shop = {**_repeating(SHOP_MONTH), 'start': IN_TRIAL_START, 'end': utc(2030, 4, 24, 12)}
    invoice = {**ZERO, 'discount': shop}
    canceled = utc(2030, 4, 27, 12)
    period_end, expected = utc(2030, 4, 30, 12), utc(2030, 5, 30, 12)
    ended = period_end if period_end_cancel else canceled
    sub = _sub(
        trial_end=IN_TRIAL_END,
        current_period_start=IN_TRIAL_END,
        current_period_end=period_end,
        discount={**late, 'id': 'di_late', 'start': utc(2030, 4, 26, 12)},
        canceled_at=canceled,
        ended_at=ended,
    )
    assert cancel_grace.latest_end(sub) == expected
    for now in (ended, period_end + 9 * DAY, expected - 1):
        assert cancel_grace.kept_until(sub, invoice, now, lambda: False) == expected
    assert cancel_grace.kept_until(sub, invoice, expected, lambda: False) is None
    assert cancel_grace.kept_until({**sub, 'metadata': MARKER}, invoice, ended, lambda: False) is None


def test_free_month_waiting_behind_a_failed_charge_after_the_shops_month_ends_now():
    sub, invoice = _shop_sub(
        MONTH_1, start=utc(2030, 2, 10, 12), trial_end=None, period_end=utc(2030, 4, 10, 12), on_invoice=True
    )
    sub['discount'] = FREE_MONTH
    assert kept(sub, {**PAID, 'status': 'open', 'amount_paid': 0}) is None


def test_free_month_waiting_on_an_extension_that_runs_out():
    # 3c: Support's extension ends at its trial end, or at a later paid-through date; the month is added to either.
    end, with_month = utc(2030, 3, 31, 6), utc(2030, 4, 30, 6)
    in_trial = _sub(EXTENSION, trial_end=end, current_period_end=end, discount=FREE_MONTH)
    paid = _sub(EXTENSION, trial_end=NOW - 30 * DAY, current_period_end=end, discount=FREE_MONTH)
    for sub, invoice in ((in_trial, ZERO), (paid, PAID)):
        assert kept(sub, invoice) == with_month
        for now in (end, end + 9 * DAY):
            ran_out = {**sub, 'ended_at': end, 'canceled_at': NOW}
            assert cancel_grace.kept_until(ran_out, invoice, now, lambda: False) == with_month
    assert cancel_grace.kept_until({**paid, 'ended_at': end}, PAID, end, lambda: True) is None


def test_free_month_used_on_an_older_invoice_is_rule_6():
    assert kept(_sub(), PAID) == PERIOD_END  # neither the subscription nor its latest invoice names it any more
    assert kept(_sub(), PAID, refunded=True) is None


def test_free_month_taken_off_a_charged_yearly_invoice_is_rule_6():
    yearly = _sub(current_period_end=NOW + 300 * DAY)
    charged = {**PAID, 'billing_reason': 'subscription_cycle', 'discount': FREE_MONTH}
    assert kept(yearly, charged) == NOW + 300 * DAY
    assert kept(yearly, charged, refunded=True) is None


def test_shop_coupon_in_the_newer_api_discount_shape_is_read():
    # Newer Stripe API versions put the coupon under ``source``, as an id or as the coupon object.
    for coupon in ('31HHBoYp', {'id': '31HHBoYp', 'amount_off': 2999}):
        newer = {'id': 'di_1', 'source': {'type': 'coupon', 'coupon': coupon}, 'start': None}
        in_trial = _sub(trial_end=IN_TRIAL_END, current_period_end=IN_TRIAL_END, discounts=[newer])
        assert kept(in_trial, ZERO) == utc(2030, 4, 30, 12)
        after = _sub(current_period_end=utc(2030, 4, 2, 9))
        assert kept(after, {**ZERO, 'billing_reason': 'subscription_cycle', 'discounts': [newer]}) == utc(2030, 4, 2, 9)


def test_marker_ends_a_free_month_now():
    sub = _sub(MARKER, trial_end=IN_TRIAL_END, current_period_end=IN_TRIAL_END, discount=FREE_MONTH)
    assert kept(sub, {**ZERO, 'discount': FREE_MONTH}) is None
    assert kept(_sub(MARKER), {**ZERO, 'discount': FREE_MONTH}) is None


def _on_a_line(discount):
    return {**ZERO, 'discount': None, 'discounts': [], 'lines': {'data': [{'id': 'il_1', 'discounts': [discount]}]}}


def test_shop_coupon_on_an_invoice_line_keeps_the_paid_period():
    sub, _ = _shop_sub('OJTiG8hS', start=utc(2029, 6, 1), period_end=utc(2030, 6, 1))
    sub['discount'] = None
    assert kept(sub, _on_a_line(_shop('OJTiG8hS'))) == utc(2030, 6, 1)
    # Unexpanded, a line names only the discount's id: no coupon, so the read must expand line discounts.
    assert kept(sub, _on_a_line('di_1')) is None


def test_100_percent_code_on_an_invoice_line_ends_a_trial_now():
    assert kept(_trial(), _on_a_line(CREATOR)) is None


def test_calendar_months_stop_at_the_months_end():
    assert cancel_grace._add_months(utc(2031, 1, 31, 5), 1) == utc(2031, 2, 28, 5)
    assert cancel_grace._add_months(utc(2032, 1, 31, 5), 1) == utc(2032, 2, 29, 5)
    assert cancel_grace._add_months(utc(2032, 2, 29), 12) == utc(2033, 2, 28)
    assert cancel_grace._add_months(utc(2030, 11, 30), 3) == utc(2031, 2, 28)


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


@pytest.mark.parametrize('coupon_id', ['PchpQw20', *SHOP_COUPONS, 'J772qq1M'])
def test_code_year_beats_a_shop_term_coupon_on_the_same_subscription(coupon_id):
    other = {'PchpQw20': OLD_YEAR, 'J772qq1M': FREE_MONTH}.get(coupon_id) or _shop(coupon_id)
    assert kept(_trial(discount=CODE_YEAR_DISCOUNT), {**ZERO, 'discount': other}) == YEAR_END


def test_old_year_coupon_beats_an_extension_on_the_same_subscription():
    # Live shape (2 subscriptions): the old Shopify year with shopify_order metadata, no trial, $0 paid first invoice.
    # 3c alone would end it now: no trial end, and a $0 invoice paid for nothing.
    year = _sub(EXTENSION, start_date=NOW - 35 * DAY, current_period_end=NOW + 330 * DAY)
    assert kept(year, {**ZERO, 'billing_reason': 'subscription_create', 'discount': OLD_YEAR}) == NOW + 330 * DAY


@pytest.mark.parametrize('coupon_id', [*SHOP_COUPONS, 'J772qq1M'])
def test_shop_term_beats_an_extension_after_its_trial(coupon_id):
    # 3c alone would end these now: the trial is over and the $0 invoice paid for nothing. ``prepaid_days`` means the
    # trial was the shop term, so no months are added after it; B5XN4vco keeps the $0 period it is still paying for.
    discount = FREE_MONTH if coupon_id == 'J772qq1M' else _shop(coupon_id)
    trial_end = NOW - 10 * DAY
    period_end = cancel_grace._add_months(trial_end, 12 if coupon_id in YEAR else 1)
    sub = _sub(EXTENSION, start_date=trial_end - 7 * DAY, trial_end=trial_end, current_period_end=period_end)
    assert kept(sub, {**ZERO, 'billing_reason': 'subscription_cycle', 'discount': discount}) == period_end


def test_prepaid_days_trial_is_the_shop_term_itself():
    # Live shape (3 yearly subscriptions): the 90-day trial Support set is the three months the shop sold.
    trial_end = NOW + 75 * DAY
    sub, invoice = _shop_sub(MONTHS_3, start=NOW - 15 * DAY, trial_end=trial_end, period_end=trial_end, interval='year')
    without_days = {**sub, 'metadata': {'uid': 'uid_1', 'shopify_order': '#1001'}}
    sub['metadata'] = {**without_days['metadata'], 'prepaid_days': '90'}
    assert kept(sub, invoice) == trial_end
    assert cancel_grace.latest_end(sub) == trial_end
    ran_out = {'ended_at': trial_end, 'canceled_at': NOW}
    assert cancel_grace.kept_until({**sub, **ran_out}, invoice, trial_end, lambda: False) is None
    # The same trial without ``prepaid_days`` is an ordinary one: the months follow it.
    assert kept(without_days, invoice) == cancel_grace._add_months(trial_end, 3)


def test_prepaid_days_without_a_trial_adds_the_months_from_the_start():
    start = utc(2030, 3, 1, 12)
    sub, invoice = _shop_sub(MONTHS_3, start=start, period_end=utc(2030, 4, 1, 12))
    sub['metadata'] = {'uid': 'uid_1', 'prepaid_days': '90'}
    assert kept(sub, invoice) == utc(2030, 6, 1, 12)


def test_shop_code_added_after_a_prepaid_days_trial_adds_no_months():
    # Left as it is, no live case: the tag says the trial was the term; only the $0 period is kept.
    trial_end, period_end = utc(2030, 3, 10, 12), utc(2030, 4, 10, 12)
    sub, invoice = _shop_sub(MONTHS_3, start=utc(2030, 3, 12, 12), trial_end=trial_end, period_end=period_end)
    sub['metadata'] = {'uid': 'uid_1', 'prepaid_days': '30'}
    assert kept(sub, invoice) == period_end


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
