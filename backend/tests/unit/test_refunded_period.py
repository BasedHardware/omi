"""Which refunds count as a full refund of a subscription's period (#26365)."""

from types import SimpleNamespace

import pytest
import stripe

from utils import refunded_period

PERIOD_END = 1_900_000_100
AMOUNT = 26991
SUB = {'id': 'sub-fixture', 'status': 'canceled', 'current_period_end': PERIOD_END}


def _invoice(refunded=0, *, amount=AMOUNT, paid=AMOUNT, period_end=PERIOD_END, charge=True):
    return {
        'id': 'in-fixture',
        'status': 'paid',
        'amount_paid': paid,
        'subscription': 'sub-fixture',
        'lines': {'data': [{'period': {'start': PERIOD_END - 200, 'end': period_end}}]},
        'charge': {'id': 'ch-fixture', 'amount': amount, 'amount_refunded': refunded} if charge else None,
    }


@pytest.fixture
def invoices(monkeypatch):
    listed = SimpleNamespace(data=[], calls=[])

    def list_invoices(**kwargs):
        listed.calls.append(kwargs)
        return listed

    monkeypatch.setattr(stripe.Invoice, 'list', list_invoices)
    return listed


@pytest.mark.parametrize(
    'charge,expected',
    [
        ({'amount': AMOUNT, 'amount_refunded': AMOUNT}, True),
        ({'amount': AMOUNT, 'amount_refunded': AMOUNT - 1}, False),
        ({'amount': AMOUNT, 'amount_refunded': 0}, False),
        ({'amount': 0, 'amount_refunded': 0}, False),
        ({'amount': AMOUNT}, False),
        ({'amount': AMOUNT, 'amount_refunded': True}, False),
        ('ch-unexpanded', False),
        (None, False),
    ],
)
def test_only_a_positive_charge_refunded_in_full_counts(charge, expected):
    assert refunded_period.charge_fully_refunded(charge) is expected


@pytest.mark.parametrize(
    'data,expected',
    [
        ([_invoice(AMOUNT)], True),
        ([_invoice(AMOUNT), _invoice(AMOUNT)], True),
        # Partial, and one of two payments for the period left unrefunded.
        ([_invoice(AMOUNT - 1)], False),
        ([_invoice(AMOUNT), _invoice(0)], False),
        # Nothing was charged for the period: a free invoice, or one paid without a card charge.
        ([], False),
        ([_invoice(0, amount=0, paid=0)], False),
        ([_invoice(charge=False)], False),
        # A refunded invoice of an earlier period says nothing about this one.
        ([_invoice(AMOUNT, period_end=PERIOD_END - 500)], False),
        ([_invoice(AMOUNT, period_end=PERIOD_END - 500), _invoice(AMOUNT)], True),
        ([_invoice(AMOUNT, period_end=PERIOD_END - 500), _invoice(0)], False),
    ],
)
def test_period_is_refunded_only_when_every_payment_for_it_went_back(invoices, data, expected):
    invoices.data = data
    assert refunded_period.period_fully_refunded(SUB) is expected
    assert invoices.calls == [
        {'subscription': 'sub-fixture', 'status': 'paid', 'limit': 100, 'expand': ['data.charge']}
    ]


@pytest.mark.parametrize('sub', [{'id': 'sub-fixture'}, {'current_period_end': PERIOD_END}, {}])
def test_snapshot_without_an_id_or_period_end_is_never_refunded_and_reads_nothing(invoices, sub):
    assert refunded_period.period_fully_refunded(sub) is False
    assert invoices.calls == []


def test_kill_switch_reads_nothing_and_never_reports_a_refund(invoices, monkeypatch):
    monkeypatch.setenv(refunded_period.GUARD, 'false')
    invoices.data = [_invoice(AMOUNT)]
    assert refunded_period.guard_enabled() is False
    assert refunded_period.period_fully_refunded(SUB) is False
    assert invoices.calls == []


def test_invoice_read_failure_raises(monkeypatch):
    def unavailable(**kwargs):
        raise stripe.error.APIConnectionError('fixture outage')

    monkeypatch.setattr(stripe.Invoice, 'list', unavailable)
    with pytest.raises(stripe.error.APIConnectionError):
        refunded_period.period_fully_refunded(SUB)


def _charge(refunded=AMOUNT, invoice=None):
    return {'id': 'ch-fixture', 'amount': AMOUNT, 'amount_refunded': refunded, 'invoice': invoice}


@pytest.mark.parametrize(
    'charge,expected',
    [
        (_charge(invoice={'id': 'in-fixture', 'subscription': 'sub-fixture'}), 'sub-fixture'),
        (_charge(invoice={'id': 'in-fixture', 'subscription': {'id': 'sub-fixture'}}), 'sub-fixture'),
        # Stripe holds less than the event claimed, a one-off charge, and an invoice outside a subscription.
        (_charge(AMOUNT - 1, invoice={'id': 'in-fixture', 'subscription': 'sub-fixture'}), None),
        (_charge(invoice=None), None),
        (_charge(invoice='in-unexpanded'), None),
        (_charge(invoice={'id': 'in-fixture', 'subscription': None}), None),
    ],
)
def test_refunded_charge_resolves_to_its_subscription_from_the_live_charge(monkeypatch, charge, expected):
    reads = []

    def retrieve(charge_id, **kwargs):
        reads.append((charge_id, kwargs))
        return charge

    monkeypatch.setattr(stripe.Charge, 'retrieve', retrieve)
    assert refunded_period.refunded_subscription_id('ch-fixture') == expected
    assert reads == [('ch-fixture', {'expand': ['invoice']})]


def test_missing_charge_is_no_subscription_and_other_read_failures_raise(monkeypatch):
    def missing(charge_id, **kwargs):
        raise stripe.error.InvalidRequestError('No such charge', 'id', code='resource_missing')

    monkeypatch.setattr(stripe.Charge, 'retrieve', missing)
    assert refunded_period.refunded_subscription_id('ch-gone') is None

    def unavailable(charge_id, **kwargs):
        raise stripe.error.APIConnectionError('fixture outage')

    monkeypatch.setattr(stripe.Charge, 'retrieve', unavailable)
    with pytest.raises(stripe.error.APIConnectionError):
        refunded_period.refunded_subscription_id('ch-fixture')
