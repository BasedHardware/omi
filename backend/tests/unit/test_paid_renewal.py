"""Stripe billing contract for the one-renewal cancel offer."""

import copy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import stripe

from config import plan_catalog
from utils import cancel_flow_offer, retention_offer
from utils import offer_redemption as claims
from utils import paid_renewal as renewal


def _date(month, day, year=2032):
    return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp())


def _get():
    return renewal.quote('owner', 'sub_test')


def _accept(quote_id, enabled=lambda: True):
    return renewal.accept('owner', 'sub_test', quote_id, enabled)


def _billing(monkeypatch, plan='month', regular=2999, amount=100, price_id='price_month'):
    due = _date(2, 29)
    renews = _date(3, 31) if plan == 'month' else _date(2, 28, 2033)
    price = {
        'id': price_id,
        'currency': 'usd',
        'unit_amount': regular,
        'billing_scheme': 'per_unit',
        'recurring': {'interval': plan, 'interval_count': 1, 'usage_type': 'licensed'},
    }
    item = {'id': 'si_test', 'quantity': 1, 'price': price}
    sub = {
        'id': 'sub_test',
        'customer': 'cus_test',
        'metadata': {'uid': 'owner'},
        'currency': 'usd',
        'status': 'active',
        'latest_invoice': 'in_test',
        'billing_cycle_anchor': _date(1, 31) if plan == 'month' else _date(2, 29, 2028),
        'current_period_end': due,
        'items': {'data': [item], 'has_more': False},
        'collection_method': 'charge_automatically',
        'cancel_at': None,
        'cancel_at_period_end': False,
        'automatic_tax': {'enabled': False},
        'default_tax_rates': [],
        'discounts': [],
    }
    customer = {
        'id': 'cus_test',
        'object': 'customer',
        'metadata': {},
        'balance': 0,
        'delinquent': False,
        'discount': None,
    }
    charge = {
        'id': 'ch_test',
        'object': 'charge',
        'customer': 'cus_test',
        'invoice': 'in_test',
        'status': 'succeeded',
        'paid': True,
        'captured': True,
        'amount_captured': regular,
        'currency': 'usd',
        'refunded': False,
        'amount_refunded': 0,
        'disputed': False,
    }
    charges = {'object': 'list', 'data': [charge], 'has_more': False}
    line = {
        'subscription': 'sub_test',
        'subscription_item': 'si_test',
        'type': 'subscription',
        'currency': 'usd',
        'price': price,
        'quantity': 1,
        'amount': regular,
        'proration': False,
        'tax_amounts': [],
        'tax_rates': [],
        'period': {'start': due, 'end': renews},
    }
    invoice = {
        'customer': 'cus_test',
        'subscription': 'sub_test',
        'billing_reason': 'upcoming',
        'currency': 'usd',
        'collection_method': 'charge_automatically',
        'subtotal': regular,
        'total': amount,
        'amount_due': amount,
        'discounts': ['di_test'],
        'total_discount_amounts': [{'discount': 'di_test', 'amount': regular - amount}],
        'lines': {'data': [line], 'has_more': False},
        'tax': None,
        'default_tax_rates': [],
        'total_tax_amounts': [],
        'automatic_tax': {'enabled': False},
        'starting_balance': 0,
        'ending_balance': 0,
    }
    coupon = dict(renewal.coupon_spec(plan, regular), valid=True)
    bill = SimpleNamespace(
        sub=sub,
        customer=customer,
        price=price,
        item=item,
        charge=charge,
        charges=charges,
        line=line,
        invoice=invoice,
        coupon=coupon,
        writes=[],
        previews=[],
        locked=False,
    )

    def preview(**params):
        assert params == {'customer': 'cus_test', 'subscription': 'sub_test', 'discounts': [{'coupon': coupon['id']}]}
        bill.previews.append(bill.locked)
        return invoice

    def acquire(cid):
        assert cid == 'cus_test' and not bill.locked
        bill.locked = True
        return 'token'

    def hold(cid, token):
        assert (cid, token, bill.locked) == ('cus_test', 'token', True)

    def release(cid, token):
        hold(cid, token)
        bill.locked = False

    def claim(cid, *, metadata, idempotency_key):
        assert bill.locked and cid == 'cus_test' and idempotency_key == 'retention-claim-cus_test'
        bill.writes.append('claim')
        customer['metadata'].update(metadata)

    def apply(sid, *, discounts, proration_behavior, metadata, idempotency_key):
        assert bill.locked and sid == 'sub_test' and idempotency_key == 'cancel-flow-offer-apply-sub_test'
        assert discounts == [{'coupon': coupon['id']}] and proration_behavior == 'none'
        bill.writes.append('discount')
        sub['metadata'].update(metadata)
        sub['discounts'] = discounts
        return sub

    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', 'price_month')
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', 'price_year')
    monkeypatch.setattr(renewal, 'time', SimpleNamespace(time=lambda: _date(2, 1)))
    monkeypatch.setattr(stripe.Subscription, 'retrieve', lambda *a, **kw: copy.deepcopy(sub))
    monkeypatch.setattr(stripe.Customer, 'retrieve', lambda *a: copy.deepcopy(customer))
    bill.list_charges = Mock(side_effect=lambda **kw: charges)
    monkeypatch.setattr(stripe.Charge, 'list', bill.list_charges)
    bill.load_coupon = Mock(side_effect=lambda *a: coupon)
    monkeypatch.setattr(stripe.Coupon, 'retrieve', bill.load_coupon)
    monkeypatch.setattr(stripe.Invoice, 'create_preview', preview)
    bill.update_customer = Mock(side_effect=claim)
    monkeypatch.setattr(stripe.Customer, 'modify', bill.update_customer)
    bill.update_sub = Mock(side_effect=apply)
    monkeypatch.setattr(stripe.Subscription, 'modify', bill.update_sub)
    monkeypatch.setattr(claims, 'acquire_lock', acquire)
    bill.renew_lock = Mock(side_effect=hold)
    monkeypatch.setattr(claims, 'hold_lock', bill.renew_lock)
    monkeypatch.setattr(claims, 'release_lock', release)
    bill.claim, bill.apply = claim, apply
    return bill


@pytest.fixture
def bill(monkeypatch):
    return _billing(monkeypatch)


@pytest.mark.parametrize(
    'plan,regular,amount,price_id',
    [('month', 2999, 100, 'price_month'), ('year', 26991, 13495, 'price_year'), ('year', 19900, 9950, 'price_year')],
)
def test_exact_preview_and_receipt_only_retry(monkeypatch, plan, regular, amount, price_id):
    bill = _billing(monkeypatch, plan, regular, amount, price_id)
    q = _get()
    assert (q.plan, q.regular, q.amount, q.today, q.currency) == (plan, regular, amount, 0, 'usd')
    assert q.due == _date(2, 29) and q.renews == bill.line['period']['end']
    assert not bill.writes
    assert _accept(q.quote_id) == q
    assert bill.customer['metadata'] == {claims.CANCEL_CLAIM: 'sub_test', claims.PAID_RENEWAL_CLAIM: q.quote_id}
    assert _get() is None
    bill.sub['cancel_at_period_end'] = True
    assert _accept(q.quote_id) == q and bill.sub['cancel_at_period_end']
    with pytest.raises(ValueError):
        _accept('different')
    with pytest.raises(ValueError):
        renewal.accept('wrong', 'sub_test', q.quote_id, lambda: True)
    assert bill.previews == [False, True] and bill.writes == ['claim', 'discount']
    assert not bill.locked


def test_legacy_annual_pro_keeps_actual_price(monkeypatch):
    retained = next(
        k
        for k, v in plan_catalog.RECOGNIZED_STRIPE_PRICE_PLAN_TYPES.items()
        if v == plan_catalog.PlanType.unlimited_v2 and plan_catalog.RECOGNIZED_STRIPE_PRICE_INTERVALS[k] == 'year'
    )
    bill = _billing(monkeypatch, 'year', 23999, 11999, retained)
    bill.price['active'] = False
    q = _get()
    assert (q.amount, q.regular) == (11999, 23999)
    assert _accept(q.quote_id) == q


@pytest.mark.parametrize(
    'field,changes',
    [
        ('sub', {'status': 'trialing'}),
        ('sub', {'status': 'past_due'}),
        ('sub', {'trial_end': _date(3, 31)}),
        ('sub', {'cancel_at_period_end': True}),
        ('sub', {'cancel_at': _date(2, 29)}),
        ('sub', {'collection_method': 'send_invoice'}),
        ('sub', {'schedule': 'future'}),
        ('sub', {'pending_update': {'items': []}}),
        ('sub', {'pause_collection': {'behavior': 'void'}}),
        ('sub', {'currency': 'eur'}),
        ('sub', {'automatic_tax': {'enabled': True}}),
        ('sub', {'default_tax_rates': ['tx']}),
        ('sub', {'discounts': ['existing']}),
        ('sub', {'discount': {'id': 'existing'}}),
        ('sub', {'metadata': {'uid': 'wrong'}}),
        ('sub', {'metadata': {}}),
        ('sub', {'metadata': {'uid': 'owner', 'app_id': 'app_test'}}),
        ('sub', {'metadata': {'uid': 'owner', 'prepaid_code_redemption': '1'}}),
        ('sub', {'metadata': {'uid': 'owner', 'omi_monthly_switch_auto': '1'}}),
        ('sub', {'metadata': {'uid': 'owner', 'omi_yearly_switch': 'in_app'}}),
        ('sub', {'metadata': {'uid': 'owner', 'omi_yearly_switch_arm': 'first_year_199'}}),
        ('sub', {'metadata': {'uid': 'owner', claims.STAY_APPLIED: '1'}}),
        ('sub', {'metadata': {'uid': 'owner', claims.CANCEL_APPLIED: 'trial_to_30'}}),
        ('customer', {'metadata': {'uid': 'wrong'}}),
        ('customer', {'metadata': {claims.STAY_CLAIM: 'sub_test'}}),
        ('customer', {'metadata': {claims.CANCEL_CLAIM: 'sub_test'}}),
        ('customer', {'metadata': {claims.CANCEL_CLAIM: 'other'}}),
        ('customer', {'metadata': {claims.PAID_RENEWAL_CLAIM: 'bad'}}),
        ('customer', {'balance': -100}),
        ('customer', {'balance': 100}),
        ('customer', {'discount': {'id': 'another'}}),
        ('customer', {'delinquent': True}),
        ('item', {'quantity': 2}),
        ('item', {'discounts': ['another']}),
        ('price', {'id': 'price_unknown'}),
        ('price', {'currency': 'gbp'}),
        ('price', {'unit_amount': 100}),
        ('price', {'recurring': {'interval': 'month', 'usage_type': 'metered', 'interval_count': 1}}),
        ('price', {'recurring': {'interval': 'month', 'usage_type': 'licensed', 'interval_count': 2}}),
        ('price', {'billing_scheme': 'tiered'}),
        ('charge', {'invoice': 'other'}),
        ('charge', {'paid': False}),
        ('charge', {'disputed': True}),
        ('charge', {'amount_captured': 0}),
        ('charge', {'captured': False}),
        ('charge', {'amount_refunded': 1}),
        ('charge', {'refunded': True}),
        ('charges', {'data': []}),
        ('charges', {'has_more': None}),
        ('coupon', {'id': 'other'}),
        ('coupon', {'duration': 'repeating'}),
        ('coupon', {'amount_off': 2900}),
        ('coupon', {'valid': False}),
        ('coupon', {'currency': 'eur'}),
        ('invoice', {'amount_due': 99}),
        ('invoice', {'ending_balance': 1}),
        ('invoice', {'starting_balance': -100}),
        ('invoice', {'tax': 1}),
        ('invoice', {'total_tax_amounts': [{'amount': 1}]}),
        ('invoice', {'discounts': ['di_test', 'other']}),
        ('invoice', {'customer': 'wrong'}),
        ('invoice', {'subscription': 'wrong'}),
        ('line', {'proration': True}),
        ('line', {'quantity': 2}),
        ('line', {'price': {'id': 'price_other'}}),
        ('line', {'period': {'start': _date(2, 29), 'end': _date(3, 28)}}),
        ('line', {'period': {'start': _date(2, 28), 'end': _date(3, 31)}}),
    ],
)
def test_ineligibility_after_preview_never_claims_or_writes(bill, field, changes):
    quote = _get()
    getattr(bill, field).update(changes)
    assert _get() is None
    with pytest.raises(ValueError):
        _accept(quote.quote_id)
    assert not bill.writes and not bill.locked


def test_complete_page_history_required(bill):
    bill.charges['has_more'] = True
    last = dict(bill.charge, id='other_charge', invoice='other_invoice', disputed=True)

    def charges(**params):
        if 'starting_after' not in params:
            return bill.charges
        assert params['starting_after'] == 'ch_test'
        return {'object': 'list', 'data': [last], 'has_more': False}

    bill.list_charges.side_effect = charges
    assert _get() is None and not bill.previews


def test_stale_valid_quote_wrong_owner_and_feature_disabled(bill):
    quote = _get()
    bill.sub['metadata']['uid'] = 'other'
    current = renewal.quote('other', 'sub_test')
    assert current.quote_id != quote.quote_id
    with pytest.raises(ValueError):
        renewal.accept('other', 'sub_test', quote.quote_id, lambda: True)
    bill.sub['metadata']['uid'] = 'owner'
    with pytest.raises(ValueError):
        _accept(quote.quote_id, lambda: False)
    bill.sub['current_period_end'] = _date(3, 31)
    bill.line['period'] = {'start': _date(3, 31), 'end': _date(4, 30)}
    assert _get().quote_id != quote.quote_id
    with pytest.raises(ValueError):
        _accept(quote.quote_id)
    assert not bill.writes


def test_loss_of_lease_prevents_both_writes(bill):
    quote = _get()
    bill.renew_lock.side_effect = ValueError('lease_lost')
    with pytest.raises(ValueError):
        _accept(quote.quote_id)
    assert not bill.writes and not bill.locked


def test_claim_without_discount_resumes_only_the_identical_quote(bill):
    q = _get()
    bill.update_sub.side_effect = stripe.APIConnectionError('no response')
    with pytest.raises(ValueError):
        _accept(q.quote_id)
    bill.update_sub.side_effect = bill.apply
    assert _get() == q
    with pytest.raises(ValueError):
        _accept('changed')
    assert bill.writes == ['claim']
    assert _accept(_get().quote_id) == q
    assert bill.writes == ['claim', 'discount']


def test_claim_racing_cancellation_stops_before_discount(bill):
    q = _get()

    def claim(*args, **kwargs):
        bill.claim(*args, **kwargs)
        bill.sub['cancel_at_period_end'] = True

    bill.update_customer.side_effect = claim
    with pytest.raises(ValueError):
        _accept(q.quote_id)
    assert bill.sub['cancel_at_period_end'] and bill.writes == ['claim']


def test_lost_responses_are_reconciled_by_actual_receipts(bill):
    q = _get()

    def claim(*args, **kwargs):
        bill.claim(*args, **kwargs)
        raise stripe.APIConnectionError('lost claim')

    def apply(*args, **kwargs):
        bill.apply(*args, **kwargs)
        raise stripe.APIConnectionError('lost apply')

    bill.update_customer.side_effect = claim
    bill.update_sub.side_effect = apply
    assert _accept(q.quote_id) == _accept(q.quote_id) == q
    assert bill.writes == ['claim', 'discount']


def test_uncertain_claim_for_a_different_quote_cannot_apply(bill):
    q = _get()

    def claim(*args, **kwargs):
        bill.customer['metadata'] = {claims.CANCEL_CLAIM: 'sub_test', claims.PAID_RENEWAL_CLAIM: 'another'}
        raise stripe.APIConnectionError('lost claim')

    bill.update_customer.side_effect = claim
    with pytest.raises(ValueError):
        _accept(q.quote_id)
    assert _get() is None and not bill.writes


def test_known_non_pro_product_is_refused(bill):
    bill.price['product'] = next(
        key
        for key, value in plan_catalog.RECOGNIZED_STRIPE_PRODUCT_PLAN_TYPES.items()
        if value != plan_catalog.PlanType.unlimited_v2
    )
    assert _get() is None


def test_changed_saved_receipt_does_not_replay(bill):
    quote = _get()
    assert _accept(quote.quote_id) == quote
    receipt = bill.sub['metadata'][renewal._RECEIPT]
    bill.sub['metadata'][renewal._RECEIPT] = receipt.replace('"amount": 100', '"amount": 200')
    with pytest.raises(ValueError):
        _accept(quote.quote_id)
    bill.sub['metadata'][renewal._RECEIPT] = receipt
    bill.sub['metadata']['uid'] = 'transferred'
    with pytest.raises(ValueError):
        renewal.accept('transferred', 'sub_test', quote.quote_id, lambda: True)
    assert bill.writes == ['claim', 'discount']


def test_flag_changed_after_claim_and_pending_item_reject(bill):
    q = _get()
    with pytest.raises(ValueError):
        _accept(q.quote_id, Mock(side_effect=[True, False]))
    assert bill.writes == ['claim'] and _get() == q
    bill.invoice['lines']['data'].append({'type': 'invoiceitem'})
    assert _get() is None
    with pytest.raises(ValueError):
        _accept(q.quote_id)
    assert bill.writes == ['claim']


def test_valid_preview_unavailable_when_coupon_missing(bill):
    q = _get()
    bill.load_coupon.side_effect = stripe.InvalidRequestError('missing', 'coupon')
    assert _get() is None
    with pytest.raises(ValueError):
        _accept(q.quote_id)
    assert not bill.writes


def test_pending_paid_claim_cannot_be_resumed_as_a_different_offer(monkeypatch):
    bill = _billing(monkeypatch, 'year', 26991, 13495, 'price_year')
    q = _get()
    with pytest.raises(ValueError):
        _accept(q.quote_id, Mock(side_effect=[True, False]))
    assert not retention_offer.evaluate(bill.sub, bill.customer).eligible
    monkeypatch.setattr(cancel_flow_offer, '_plan_prices', lambda: ('price_month', 'price_year'))
    no_lookup = Mock(side_effect=AssertionError('prior paid renewal claim must exclude the legacy offer'))
    assert cancel_flow_offer.evaluate(
        bill.sub,
        bill.customer,
        cancel_flow_offer.TOO_EXPENSIVE,
        charges=no_lookup,
        coupon=no_lookup,
        yearly_price=no_lookup,
        now=_date(2, 1),
    ) == (None, 'already_used')
    assert _get() == q and _accept(q.quote_id) == q
    assert bill.writes == ['claim', 'discount']
