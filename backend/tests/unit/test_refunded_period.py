"""utils.refunded_period: when a refund of an early-canceled period ends the paid-through grace."""

import pytest
import stripe

from utils import refunded_period

DAY = 86400
NOW = 1_900_000_000
START, END = NOW - 30 * DAY, NOW + 335 * DAY  # a yearly period, canceled 30 days in
PAID = 26991


def _sub(status='canceled', ended_at=NOW, **extra):
    return {
        'status': status,
        'current_period_start': START,
        'current_period_end': END,
        'ended_at': ended_at,
        'canceled_at': ended_at,
        **extra,
    }


def _invoice(amount_paid=PAID, charge=None, credit_notes=0):
    return {'amount_paid': amount_paid, 'charge': charge, 'post_payment_credit_notes_amount': credit_notes}


@pytest.mark.parametrize(
    'sub,early',
    [
        (_sub(), True),
        (_sub(ended_at=None, canceled_at=NOW), True),  # older payloads: canceled_at only
        (_sub(ended_at=END), False),  # a period-end cancel ends with the period
        (_sub(status='active'), False),
        (_sub(ended_at=None), False),
        ({'status': 'canceled', 'ended_at': NOW}, False),
    ],
)
def test_ended_early(sub, early):
    assert refunded_period.ended_early(sub) is early


# 335 of 365 days were left at the cancel; one day of slack absorbs rounding.
UNUSED_LESS_A_DAY = -(-PAID * (END - NOW - DAY) // (END - START))


@pytest.mark.parametrize(
    'returned,covers',
    [
        (0, False),
        (7091, False),  # a price correction smaller than the unused time: the rest is still paid for
        (UNUSED_LESS_A_DAY - 1, False),
        (UNUSED_LESS_A_DAY, True),
        (PAID * (END - NOW) // (END - START), True),  # Stripe's prorated refund at the cancel
        (PAID, True),  # full refund
    ],
)
def test_returned_covers_unused(returned, covers):
    assert refunded_period.returned_covers_unused(_sub(), PAID, returned) is covers


def test_last_day_needs_some_money_back_and_a_bad_period_needs_all_of_it():
    last_day = _sub(ended_at=END - DAY // 2)
    assert refunded_period.returned_covers_unused(last_day, PAID, 0) is False
    assert refunded_period.returned_covers_unused(last_day, PAID, 1) is True
    no_start = _sub(current_period_start=None)
    assert refunded_period.returned_covers_unused(no_start, PAID, PAID - 1) is False
    assert refunded_period.returned_covers_unused(no_start, PAID, PAID) is True


def test_zero_invoice_and_running_plan_never_read_stripe(monkeypatch):
    monkeypatch.setattr(stripe.Charge, 'retrieve', lambda *_: pytest.fail('no charge read expected'))
    assert refunded_period.period_refunded(_sub(), _invoice(amount_paid=0, charge='ch-x')) is False
    assert refunded_period.period_refunded(_sub(ended_at=END), _invoice(amount_paid=0, charge='ch-x')) is False
    assert refunded_period.period_refunded(_sub(status='active'), _invoice(charge='ch-x')) is False


@pytest.mark.parametrize('returned,refunded', [(0, False), (7091, False), (PAID - 1, False), (PAID, True)])
def test_period_that_ran_to_its_end_is_refunded_only_in_full(returned, refunded):
    ran_out = _sub(ended_at=END)
    assert refunded_period.period_refunded(ran_out, _invoice(charge={'amount_refunded': returned})) is refunded
    assert refunded_period.period_refunded(ran_out, _invoice(credit_notes=returned)) is refunded


def test_charge_refund_is_read_by_id(monkeypatch):
    reads = []

    def retrieve(charge_id):
        reads.append(charge_id)
        return stripe.Charge.construct_from({'id': charge_id, 'amount_refunded': PAID}, 'fixture')

    monkeypatch.setattr(stripe.Charge, 'retrieve', retrieve)
    assert refunded_period.period_refunded(_sub(), _invoice(charge='ch-year')) is True
    assert reads == ['ch-year']


def test_refunding_credit_note_is_not_counted_twice():
    # A 15,000 credit note that refunds the charge shows on both sides: 15,000 back, not 30,000.
    both = _invoice(charge={'amount_refunded': 15000}, credit_notes=15000)
    assert refunded_period.period_refunded(_sub(), both) is False
    # A credit note to the customer's balance with no charge refund still counts.
    assert refunded_period.period_refunded(_sub(), _invoice(charge={'amount_refunded': 0}, credit_notes=PAID)) is True


def test_invoice_without_a_charge_uses_credit_notes():
    assert refunded_period.period_refunded(_sub(), _invoice(charge=None, credit_notes=PAID)) is True
    assert refunded_period.period_refunded(_sub(), _invoice(charge=None)) is False


def test_charge_read_failure_raises(monkeypatch):
    def retrieve(_charge_id):
        raise stripe.error.APIConnectionError('fixture outage')

    monkeypatch.setattr(stripe.Charge, 'retrieve', retrieve)
    with pytest.raises(stripe.error.APIConnectionError):
        refunded_period.period_refunded(_sub(), _invoice(charge='ch-year'))
