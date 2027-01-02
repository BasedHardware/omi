"""Cancel-flow offer test: trial and yearly cancellers, by reason, once per Stripe customer."""

import copy
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

import routers.retention_offer as router  # noqa: E402
import utils.cancel_flow_offer as cfo  # noqa: E402
from utils import offer_redemption  # noqa: E402
from utils import omi_flags  # noqa: E402

NOW = 1_800_000_000
DAY = 86400
MONTHLY = {'id': 'price_m', 'unit_amount': 2999, 'currency': 'usd', 'recurring': {'interval': 'month'}}
YEARLY = {'id': 'price_y', 'unit_amount': 26991, 'currency': 'usd', 'recurring': {'interval': 'year'}, 'active': True}
COUPON = {'id': cfo.COUPON_ID, 'amount_off': 7091, 'currency': 'usd', 'duration': 'once', 'valid': True}


@pytest.fixture(autouse=True)
def _plan(monkeypatch):
    monkeypatch.setattr(cfo, '_plan_prices', lambda: ('price_m', 'price_y'))


def _sub(group='monthly_trial', **over):
    price = MONTHLY if group == 'monthly_trial' else YEARLY
    trialing = group != 'paid_yearly'
    sub = {
        'id': 'sub_1',
        'customer': 'cus_1',
        'status': 'trialing' if trialing else 'active',
        'trial_end': NOW + 5 * DAY if trialing else NOW - 300 * DAY,
        'current_period_end': NOW + 5 * DAY if trialing else NOW + 60 * DAY,
        'currency': 'usd',
        'schedule': None,
        'discount': None,
        'discounts': [],
        'cancel_at_period_end': False,
        'metadata': {},
        'items': {'data': [{'id': 'si_1', 'quantity': 1, 'price': copy.deepcopy(price)}]},
    }
    sub.update(over)
    return sub


def _customer(**metadata):
    return {'object': 'customer', 'id': 'cus_1', 'metadata': metadata}


def _evaluate(sub, customer=None, reason='too_expensive', charges=(), coupon=COUPON, yearly=YEARLY):
    return cfo.evaluate(
        sub,
        customer or _customer(),
        reason,
        charges=lambda **kw: _charge_page([_charge(**row) for row in charges]),
        coupon=lambda: coupon,
        yearly_price=lambda _id: yearly,
        now=NOW,
    )


@pytest.mark.parametrize('rule, why', [('active', 'auto_monthly'), ('inactive', 'auto_monthly'), (None, 'eligible')])
def test_a_subscription_the_server_moved_to_monthly_gets_no_cancel_offer_while_that_test_exists(monkeypatch, rule, why):
    """yearly-decline-step-down: its moved accounts are never also in cancel-flow-offer."""
    from utils import auto_monthly_rule, omi_flags

    rules = {
        auto_monthly_rule.TEST_FLAG_KEY: omi_flags.FlagRule(
            key=auto_monthly_rule.TEST_FLAG_KEY, active=rule == 'active'
        )
    }
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(version=1, rules=rules if rule else {}))

    terms, reason = _evaluate(_sub('monthly_trial', metadata={auto_monthly_rule.MOVED_KEY: '1'}))

    assert reason == why and (terms is None) == (why != 'eligible')


def test_monthly_trial_too_expensive_switches_to_yearly_at_199_billed_at_trial_end():
    terms, why = _evaluate(_sub('monthly_trial'))
    assert why == 'eligible'
    assert terms.offer == cfo.SWITCH_TO_YEARLY
    assert (terms.first_year_amount, terms.monthly_equivalent_amount, terms.renewal_amount) == (19900, 1658, 26991)
    assert terms.charge_date == NOW + 5 * DAY
    assert terms.yearly_price_id == 'price_y'


def test_yearly_trial_too_expensive_keeps_its_plan_at_199():
    terms, _ = _evaluate(_sub('yearly_trial'))
    assert terms.offer == cfo.FIRST_YEAR and terms.charge_date == NOW + 5 * DAY


def test_paid_yearly_too_expensive_renews_at_199_on_its_renewal_date():
    terms, _ = _evaluate(_sub('paid_yearly'))
    assert terms.offer == cfo.FIRST_YEAR and terms.group == 'paid_yearly'
    assert terms.charge_date == NOW + 60 * DAY


@pytest.mark.parametrize('group', ['monthly_trial', 'yearly_trial'])
@pytest.mark.parametrize('reason', ['not_using_enough', 'other', None])
def test_trial_other_reasons_get_14_more_days(group, reason):
    terms, _ = _evaluate(_sub(group), reason=reason)
    assert terms.offer == cfo.TRIAL_EXTENSION
    assert terms.trial_end == NOW + 5 * DAY + 14 * DAY and terms.extension_days == 14


@pytest.mark.parametrize(
    'sub,customer,charges,reason',
    [
        (_sub('monthly_trial', status='active', trial_end=NOW - DAY), None, (), 'not_offered'),  # paid monthly
        (_sub(metadata={'prepaid_code_redemption': '1'}), None, (), 'prepaid'),
        (_sub(metadata={offer_redemption.CANCEL_APPLIED: 'trial_extension'}), None, (), 'already_used'),
        (_sub(metadata={offer_redemption.STAY_APPLIED: '1'}), None, (), 'already_used'),
        (_sub(), _customer(**{offer_redemption.CANCEL_CLAIM: 'sub_old'}), (), 'already_used'),
        (
            _sub(),
            _customer(**{offer_redemption.CANCEL_CLAIM: 'sub_1', offer_redemption.PAID_RENEWAL_CLAIM: 'quote'}),
            (),
            'already_used',
        ),
        (_sub(), _customer(**{offer_redemption.STAY_CLAIM: 'sub_old'}), (), 'already_used'),
        (_sub(), None, ({'amount_refunded': 2999},), 'refund'),
        (_sub(), None, ({'amount_refunded': 0, 'disputed': True},), 'refund'),
        (_sub(discounts=['di_1']), None, (), 'already_discounted'),
        (_sub(cancel_at_period_end=True), None, (), 'cancel_scheduled'),
        (_sub(schedule='sub_sched_1'), None, (), 'scheduled_change'),
        (_sub(currency='eur'), None, (), 'currency'),
        (_sub(collection_method='send_invoice'), None, (), 'collection_method'),
        (_sub(items={'data': [{'id': 'si_1', 'quantity': 2, 'price': MONTHLY}]}), None, (), 'items'),
        (
            _sub(items={'data': [{'id': 'si_1', 'quantity': 1, 'price': {**MONTHLY, 'id': 'price_other'}}]}),
            None,
            (),
            'not_offered',
        ),
    ],
)
def test_ineligible_cases(sub, customer, charges, reason):
    terms, why = _evaluate(sub, customer, charges=charges)
    assert terms is None and why == reason


def test_paid_yearly_other_reason_is_out_before_any_refund_lookup():
    def charges(**kw):
        raise AssertionError('no Stripe read for a reader outside the test')

    terms, why = cfo.evaluate(
        _sub('paid_yearly'), _customer(), 'other', charges=charges, coupon=lambda: COUPON, yearly_price=None, now=NOW
    )
    assert (terms, why) == (None, 'no_offer')


@pytest.mark.parametrize(
    'coupon,yearly',
    [
        (None, YEARLY),
        ({**COUPON, 'valid': False}, YEARLY),
        ({**COUPON, 'amount_off': 5000}, YEARLY),
        ({**COUPON, 'duration': 'forever'}, YEARLY),
        ({**COUPON, 'currency': 'eur'}, YEARLY),
        (COUPON, {**YEARLY, 'unit_amount': 29999}),
        (COUPON, {**YEARLY, 'active': False}),
    ],
)
def test_the_199_offer_refuses_when_coupon_or_price_moved(coupon, yearly):
    # A yearly price other than US$269.91, or a coupon other than US$70.91 off once: $199 would be false.
    terms, why = _evaluate(_sub('monthly_trial'), coupon=coupon, yearly=yearly)
    assert terms is None and why in ('offer_unconfigured', 'no_yearly_price')


def _rule(enabled=True, payload='{"exclusive_with": ["test-1-trial-yearly-only"]}'):
    return omi_flags.Resolved(enabled=enabled, payload=payload)


def _resolver(rules):
    return lambda key, uid: rules.get(key)


def _eligible_terms():
    return _evaluate(_sub())


def test_absent_inactive_rule_enrolls_nobody_and_reads_no_stripe():
    def terms():
        raise AssertionError('no Stripe read when nobody is enrolled')

    assert cfo.decide('u1', 'other', resolve=_resolver({}), terms=terms, paywall_tests=dict).reason == 'not_enrolled'
    off = {cfo.OFFER_FLAG_KEY: _rule(enabled=False)}
    assert cfo.decide('u1', 'other', resolve=_resolver(off), terms=terms, paywall_tests=dict).reason == 'not_enrolled'


@pytest.mark.parametrize('payload', [None, '', 'not json', '{}', '{"exclusive_with": "x"}', '{"exclusive_with": [""]}'])
def test_payload_without_exclusions_enrolls_nobody(payload):
    rules = {cfo.OFFER_FLAG_KEY: _rule(payload=payload)}
    assert (
        cfo.decide('u1', 'other', resolve=_resolver(rules), terms=_eligible_terms, paywall_tests=dict).reason
        == 'payload_invalid'
    )


def test_reader_in_test_1_is_left_out():
    rules = {cfo.OFFER_FLAG_KEY: _rule(), 'test-1-trial-yearly-only': _rule(payload=None)}
    assert (
        cfo.decide('u1', 'other', resolve=_resolver(rules), terms=_eligible_terms, paywall_tests=dict).reason
        == 'other_experiment'
    )


def test_arm_is_half_each_and_independent_of_rollout():
    arms = [cfo.arm_for(f'uid-{i}') for i in range(4000)]
    assert 0.46 < arms.count(cfo.OFFER) / len(arms) < 0.54
    rules = {cfo.OFFER_FLAG_KEY: _rule()}
    for i in range(50):
        decision = cfo.decide(f'uid-{i}', 'other', resolve=_resolver(rules), terms=_eligible_terms, paywall_tests=dict)
        assert decision.arm == cfo.arm_for(f'uid-{i}') and decision.terms is not None


def test_control_and_offer_see_the_same_readers():
    rules = {cfo.OFFER_FLAG_KEY: _rule()}
    out = cfo.decide('u1', 'other', resolve=_resolver(rules), terms=lambda: (None, 'refund'), paywall_tests=dict)
    assert out.arm is None and out.reason == 'refund'


def test_apply_params_never_charge_now():
    sub = _sub('monthly_trial')
    switch = cfo.apply_params(sub, _evaluate(sub)[0])
    assert switch['items'] == [{'id': 'si_1', 'price': 'price_y'}]
    assert switch['trial_end'] == sub['trial_end'] and switch['proration_behavior'] == 'none'
    assert switch['discounts'] == [{'coupon': cfo.COUPON_ID}]
    assert switch['payment_behavior'] == 'error_if_incomplete'
    first_year = cfo.apply_params(_sub('paid_yearly'), _evaluate(_sub('paid_yearly'))[0])
    assert first_year['discounts'] == [{'coupon': cfo.COUPON_ID}] and 'items' not in first_year
    extension = cfo.apply_params(sub, _evaluate(sub, reason='other')[0])
    assert extension['trial_end'] == sub['trial_end'] + 14 * DAY and extension['proration_behavior'] == 'none'
    for params in (switch, first_year, extension):
        assert params['metadata'][offer_redemption.CANCEL_APPLIED] in cfo.OFFERS


def _charge(id='ch_1', **changes):
    return {
        'object': 'charge',
        'id': id,
        'customer': 'cus_1',
        'amount_refunded': 0,
        'refunded': False,
        'disputed': False,
        **changes,
    }


def _charge_page(charges, *, has_more=False):
    return cfo.stripe.ListObject.construct_from(
        {'object': 'list', 'data': list(charges), 'has_more': has_more}, key=None
    )


class _FakeStripe:
    def __init__(self, monkeypatch, sub, customer_metadata=None, charges=()):
        self.subs = {sub['id']: copy.deepcopy(sub)}
        self.customer = _customer(**(customer_metadata or {}))
        self.charges = [_charge(**row) for row in charges]
        self.sub_writes = []
        self.claims = []
        self.lock_free = True
        self.keys = {}
        monkeypatch.setattr(cfo.stripe.Subscription, 'retrieve', self.sub_retrieve)
        monkeypatch.setattr(cfo.stripe.Subscription, 'modify', self.sub_modify)
        monkeypatch.setattr(cfo.stripe.Customer, 'retrieve', lambda _id: copy.deepcopy(self.customer))
        monkeypatch.setattr(cfo.stripe.Customer, 'modify', self.cus_modify)
        monkeypatch.setattr(cfo.stripe.Charge, 'list', lambda **kw: _charge_page(self.charges))
        monkeypatch.setattr(cfo.stripe.Coupon, 'retrieve', lambda _id: dict(COUPON))
        monkeypatch.setattr(cfo.stripe.Price, 'retrieve', lambda _id: dict(YEARLY))
        monkeypatch.setattr(offer_redemption, 'acquire_lock', lambda c: 'tok' if self.lock_free else None)
        monkeypatch.setattr(offer_redemption, 'release_lock', lambda c, t: None)
        monkeypatch.setattr(offer_redemption, 'hold_lock', lambda c, t: None)
        monkeypatch.setattr(cfo.time, 'time', lambda: NOW)

    def sub_retrieve(self, sub_id, expand=None):
        return copy.deepcopy(self.subs[sub_id])

    def sub_modify(self, sub_id, idempotency_key=None, **params):
        if idempotency_key in self.keys:
            assert self.keys[idempotency_key] == params
            return copy.deepcopy(self.subs[sub_id])
        self.keys[idempotency_key] = params
        self.sub_writes.append(params)
        sub = self.subs[sub_id]
        sub['metadata'] = {**sub.get('metadata', {}), **params.get('metadata', {})}
        if 'cancel_at_period_end' in params:
            sub['cancel_at_period_end'] = params['cancel_at_period_end']
        if 'items' in params:
            sub['items']['data'][0]['price'] = YEARLY
        if 'discounts' in params:
            sub['discounts'] = ['di_x']
        if 'trial_end' in params:
            sub['trial_end'] = params['trial_end']
        return copy.deepcopy(sub)

    def cus_modify(self, cus_id, metadata=None, idempotency_key=None):
        self.claims.append(metadata)
        self.customer['metadata'].update(metadata)
        return copy.deepcopy(self.customer)


def _offer_uid():
    return next(f'uid-{i}' for i in range(100) if cfo.arm_for(f'uid-{i}') == cfo.OFFER)


EXTEND_ON = _resolver({cfo.EXTEND_FLAG_KEY: omi_flags.Resolved(enabled=True, payload=None)})


def _extend_uid(arm):
    return next(f'uid-{i}' for i in range(200) if cfo.extend_arm_for(f'uid-{i}') == arm)


def _trial_of(days, group='yearly_trial', **over):
    return _sub(group, trial_start=NOW + 5 * DAY - days * DAY, **over)


@pytest.mark.parametrize('group,amount', [('monthly_trial', 2999), ('yearly_trial', 26991)])
@pytest.mark.parametrize('days,offer,total', [(7, 'trial_to_30', 30), (30, 'trial_to_45', 45)])
@pytest.mark.parametrize('reason', ['too_expensive', 'other', None])
def test_extension_counts_from_the_trial_start_for_every_reason(monkeypatch, group, amount, days, offer, total, reason):
    sub = _trial_of(days, group)
    fake = _FakeStripe(monkeypatch, sub)
    uid = _extend_uid(cfo.EXTEND_OFFER)
    terms = cfo.accept(uid, 'sub_1', reason, EXTEND_ON, dict)
    end = sub['trial_start'] + total * DAY
    assert (terms.offer, terms.trial_end, terms.charge_date) == (offer, end, end)
    assert terms.renewal_amount == amount and terms.extension_days == total - days
    assert fake.sub_writes == [
        {
            'metadata': {offer_redemption.CANCEL_APPLIED: offer},
            'trial_end': end,
            'proration_behavior': 'none',
        }
    ]
    # A retry changes nothing, and a second trip through the flow offers nothing.
    assert cfo.accept(uid, 'sub_1', reason, EXTEND_ON, dict).offer == offer
    assert len(fake.sub_writes) == 1
    assert cfo.terms_for('sub_1', reason, True) == (None, 'already_used')


@pytest.mark.parametrize(
    'sub,why',
    [
        (_trial_of(14), 'no_offer'),
        (_sub('yearly_trial'), 'no_offer'),  # no trial_start
        (_sub('paid_yearly', trial_start=NOW - 307 * DAY), 'no_offer'),
        (_trial_of(7, cancel_at_period_end=True), 'cancel_scheduled'),
        (_trial_of(7, discounts=['di_1']), 'already_discounted'),
    ],
)
def test_extension_refuses_without_a_write(monkeypatch, sub, why):
    fake = _FakeStripe(monkeypatch, sub)
    with pytest.raises(ValueError, match=why):
        cfo.accept(_extend_uid(cfo.EXTEND_OFFER), 'sub_1', 'other', EXTEND_ON, dict)
    assert fake.sub_writes == fake.claims == []


def test_extension_holds_out_a_tenth_and_control_cannot_take_it(monkeypatch):
    arms = [cfo.extend_arm_for(f'uid-{i}') for i in range(4000)]
    assert 0.08 < arms.count(cfo.EXTEND_CONTROL) / len(arms) < 0.12
    fake = _FakeStripe(monkeypatch, _trial_of(7))
    with pytest.raises(ValueError, match='control'):
        cfo.accept(_extend_uid(cfo.EXTEND_CONTROL), 'sub_1', 'other', EXTEND_ON, dict)
    assert fake.sub_writes == []


def test_extension_answer_uses_arm_names_older_apps_ignore(monkeypatch):
    _FakeStripe(monkeypatch, _trial_of(7))
    monkeypatch.setattr(router.users_db, 'get_user_subscription', lambda uid: _User())
    monkeypatch.setattr(router.omi_flags, 'resolve', EXTEND_ON)
    for arm in (cfo.EXTEND_OFFER, cfo.EXTEND_CONTROL):
        answer = router.get_cancel_flow_offer_endpoint(reason='other', uid=_extend_uid(arm))
        assert (answer.experiment, answer.arm) == (cfo.EXTEND_FLAG_KEY, arm) and arm not in cfo.ARMS
        assert (answer.offer == 'trial_to_30') == (arm == cfo.EXTEND_OFFER)
        assert (answer.renewal_amount is not None) == (arm == cfo.EXTEND_OFFER)
    taken = router.accept_cancel_flow_offer_endpoint(
        router.CancelFlowOfferRequest(reason='other'), uid=_extend_uid(cfo.EXTEND_OFFER)
    )
    assert (taken.experiment, taken.arm) == (cfo.EXTEND_FLAG_KEY, cfo.EXTEND_OFFER)


def _control_uid():
    return next(f'uid-{i}' for i in range(100) if cfo.arm_for(f'uid-{i}') == cfo.CONTROL)


ON = _resolver({cfo.OFFER_FLAG_KEY: _rule()})


def test_accept_claims_then_applies_once(monkeypatch):
    fake = _FakeStripe(monkeypatch, _sub('yearly_trial'))
    terms = cfo.accept(_offer_uid(), 'sub_1', 'too_expensive', ON, dict)
    assert terms.offer == cfo.FIRST_YEAR
    assert fake.claims == [{offer_redemption.CANCEL_CLAIM: 'sub_1'}]
    assert len(fake.sub_writes) == 1 and fake.sub_writes[0]['discounts'] == [{'coupon': cfo.COUPON_ID}]
    # A retry after a lost response finds its own write and changes nothing.
    assert cfo.accept(_offer_uid(), 'sub_1', 'too_expensive', ON, dict).offer == cfo.FIRST_YEAR
    assert len(fake.sub_writes) == 1


def test_trial_extension_is_never_applied_twice(monkeypatch):
    fake = _FakeStripe(monkeypatch, _sub('monthly_trial'))
    cfo.accept(_offer_uid(), 'sub_1', 'other', ON, dict)
    assert fake.subs['sub_1']['trial_end'] == NOW + 19 * DAY
    assert cfo.accept(_offer_uid(), 'sub_1', 'other', ON, dict).offer == cfo.TRIAL_EXTENSION
    assert fake.subs['sub_1']['trial_end'] == NOW + 19 * DAY and len(fake.sub_writes) == 1


@pytest.mark.parametrize(
    'uid,rules,customer_metadata,charges,reason',
    [
        (_control_uid(), {cfo.OFFER_FLAG_KEY: _rule()}, None, (), 'control'),  # control arm: nothing to take
        (_offer_uid(), {}, None, (), 'not_enrolled'),
        (_offer_uid(), {cfo.OFFER_FLAG_KEY: _rule()}, {offer_redemption.CANCEL_CLAIM: 'sub_old'}, (), 'already_used'),
        (_offer_uid(), {cfo.OFFER_FLAG_KEY: _rule()}, {offer_redemption.STAY_CLAIM: 'sub_old'}, (), 'already_used'),
        (_offer_uid(), {cfo.OFFER_FLAG_KEY: _rule()}, None, ({'amount_refunded': 100},), 'refund'),
    ],
)
def test_accept_refuses_without_any_write(monkeypatch, uid, rules, customer_metadata, charges, reason):
    fake = _FakeStripe(monkeypatch, _sub('monthly_trial'), customer_metadata, charges)
    with pytest.raises(ValueError, match=reason):
        cfo.accept(uid, 'sub_1', 'too_expensive', _resolver(rules), dict)
    assert fake.sub_writes == [] and fake.claims == []


def test_lock_held_by_another_worker_refuses(monkeypatch):
    fake = _FakeStripe(monkeypatch, _sub('monthly_trial'))
    fake.lock_free = False
    with pytest.raises(ValueError, match='in_progress'):
        cfo.accept(_offer_uid(), 'sub_1', 'other', ON, dict)
    assert fake.sub_writes == []


def test_failed_write_whose_result_landed_counts_as_success(monkeypatch):
    fake = _FakeStripe(monkeypatch, _sub('paid_yearly'))
    real = fake.sub_modify

    def lost(sub_id, idempotency_key=None, **params):
        real(sub_id, idempotency_key=idempotency_key, **params)
        raise cfo.stripe.APIConnectionError('lost')

    monkeypatch.setattr(cfo.stripe.Subscription, 'modify', lost)
    assert cfo.accept(_offer_uid(), 'sub_1', 'too_expensive', ON, dict).offer == cfo.FIRST_YEAR


def test_failed_write_that_did_not_land_is_an_error(monkeypatch):
    fake = _FakeStripe(monkeypatch, _sub('paid_yearly'))

    def refused(sub_id, idempotency_key=None, **params):
        raise cfo.stripe.CardError('declined', None, 'card_declined')

    monkeypatch.setattr(cfo.stripe.Subscription, 'modify', refused)
    with pytest.raises(ValueError, match='unavailable'):
        cfo.accept(_offer_uid(), 'sub_1', 'too_expensive', ON, dict)
    assert fake.subs['sub_1']['metadata'] == {}


class _User:
    stripe_subscription_id = 'sub_1'


def test_get_endpoint_returns_terms_only_to_the_offer_arm(monkeypatch):
    _FakeStripe(monkeypatch, _sub('monthly_trial'))
    monkeypatch.setattr(router.users_db, 'get_user_subscription', lambda uid: _User())
    monkeypatch.setattr(router.omi_flags, 'resolve', ON)
    monkeypatch.setattr(router.users_db, 'get_onboarding_paywall_test_arms', lambda uid: {})
    offer = router.get_cancel_flow_offer_endpoint(reason='too_expensive', uid=_offer_uid())
    assert offer.arm == 'offer' and offer.offer == cfo.SWITCH_TO_YEARLY
    assert (offer.monthly_equivalent_amount, offer.first_year_amount, offer.renewal_amount) == (1658, 19900, 26991)
    control = router.get_cancel_flow_offer_endpoint(reason='too_expensive', uid=_control_uid())
    assert control.arm == 'control' and control.offer is None and control.first_year_amount is None


def test_get_endpoint_keeps_a_stripe_failure_out_of_the_test(monkeypatch):
    def boom(*a, **k):
        raise cfo.stripe.APIConnectionError('down')

    monkeypatch.setattr(cfo.stripe.Subscription, 'retrieve', boom)
    monkeypatch.setattr(router.users_db, 'get_user_subscription', lambda uid: _User())
    monkeypatch.setattr(router.omi_flags, 'resolve', ON)
    monkeypatch.setattr(router.users_db, 'get_onboarding_paywall_test_arms', lambda uid: {})
    response = router.get_cancel_flow_offer_endpoint(reason='other', uid=_offer_uid())
    assert response.arm is None


def test_post_endpoint_maps_refusals_to_409(monkeypatch):
    _FakeStripe(monkeypatch, _sub('monthly_trial'))
    monkeypatch.setattr(router.users_db, 'get_user_subscription', lambda uid: _User())
    monkeypatch.setattr(router.omi_flags, 'resolve', ON)
    monkeypatch.setattr(router.users_db, 'get_onboarding_paywall_test_arms', lambda uid: {})
    with pytest.raises(router.HTTPException) as err:
        router.accept_cancel_flow_offer_endpoint(router.CancelFlowOfferRequest(reason='other'), uid=_control_uid())
    assert err.value.status_code == 409
    ok = router.accept_cancel_flow_offer_endpoint(router.CancelFlowOfferRequest(reason='other'), uid=_offer_uid())
    assert ok.offer == cfo.TRIAL_EXTENSION
    again = router.accept_cancel_flow_offer_endpoint(router.CancelFlowOfferRequest(reason='other'), uid=_offer_uid())
    assert again.arm == 'offer'


@pytest.mark.parametrize('arm', ['yearly_only', 'control'])
def test_a_reader_assigned_in_test_1_is_never_in_this_test(arm):
    def terms():
        raise AssertionError('no Stripe read for a test 1 reader')

    stored = {'trial_terms': {'arm': arm, 'assigned_at': 'x'}, 'placement': {'arm': 'signup'}}
    decision = cfo.decide('u1', 'too_expensive', resolve=ON, terms=terms, paywall_tests=lambda: stored)
    assert decision.arm is None and decision.reason == 'other_experiment'


@pytest.mark.parametrize('stored', [None, {}, {'placement': {'arm': 'signup'}}, {'trial_terms': 'yearly_only'}, []])
def test_absent_or_malformed_test_1_field_is_not_an_arm(stored):
    decision = cfo.decide('u1', 'other', resolve=ON, terms=_eligible_terms, paywall_tests=lambda: stored)
    assert decision.arm in cfo.ARMS


def test_no_offer_ever_moves_a_trial_onto_the_monthly_price():
    # Test 1's yearly_only arm sells monthly without free days: nothing here may put a trial on monthly.
    for group in ('monthly_trial', 'yearly_trial', 'paid_yearly'):
        for reason in ('too_expensive', 'other'):
            sub = _sub(group)
            terms, _ = _evaluate(sub, reason=reason)
            if terms is None:
                continue
            params = cfo.apply_params(sub, terms)
            assert all(item['price'] != 'price_m' for item in params.get('items', []))


def test_accept_refuses_a_test_1_reader_without_writes(monkeypatch):
    fake = _FakeStripe(monkeypatch, _sub('yearly_trial'))
    stored = {'trial_terms': {'arm': 'yearly_only'}}
    with pytest.raises(ValueError, match='other_experiment'):
        cfo.accept(_offer_uid(), 'sub_1', 'other', ON, lambda: stored)
    assert fake.sub_writes == [] and fake.claims == []


@pytest.mark.parametrize(
    'older_charge', [{'amount_refunded': 1}, {'disputed': True}, {}], ids=['refund', 'dispute', 'clean']
)
def test_older_charge_checked_on_display_and_accept(monkeypatch, older_charge):
    fake = _FakeStripe(monkeypatch, _sub())
    cursors = []

    def list_charges(*, customer, limit, starting_after=None):
        assert (customer, limit) == ('cus_1', 100)
        if starting_after is None:
            return _charge_page([_charge(f'ch_{i}') for i in range(100)], has_more=True)
        cursors.append(starting_after)
        return _charge_page([_charge('ch_100', **older_charge)])

    monkeypatch.setattr(cfo.stripe.Charge, 'list', list_charges)
    if older_charge:
        assert cfo.terms_for('sub_1', 'other') == (None, 'refund')
        with pytest.raises(ValueError, match='refund'):
            cfo.accept(_offer_uid(), 'sub_1', 'other', ON, dict)
        assert fake.claims == [] and fake.sub_writes == []
    else:
        assert cfo.terms_for('sub_1', 'other')[1] == 'eligible'
        assert cfo.accept(_offer_uid(), 'sub_1', 'other', ON, dict).offer == cfo.TRIAL_EXTENSION
    assert cursors == ['ch_99', 'ch_99']


def test_charge_page_failure_prevents_redemption(monkeypatch):
    fake = _FakeStripe(monkeypatch, _sub())

    def list_charges(**kw):
        if 'starting_after' in kw:
            raise cfo.stripe.APIConnectionError('next page unavailable')
        return _charge_page([_charge()], has_more=True)

    monkeypatch.setattr(cfo.stripe.Charge, 'list', list_charges)
    assert cfo.terms_for('sub_1', 'other') == (None, 'unavailable')
    with pytest.raises(cfo.stripe.APIConnectionError):
        cfo.accept(_offer_uid(), 'sub_1', 'other', ON, dict)
    assert fake.claims == [] and fake.sub_writes == []


@pytest.fixture
def client(monkeypatch):
    import routers.payment as payment

    app = FastAPI()
    app.include_router(router.router)
    app.include_router(payment.router)
    app.dependency_overrides[router.auth.get_current_user_uid] = _offer_uid
    monkeypatch.setattr(
        router.users_db, 'get_user_subscription', lambda uid, **kw: payment.Subscription(stripe_subscription_id='sub_1')
    )
    monkeypatch.setattr(router.users_db, 'get_onboarding_paywall_test_arms', lambda uid: {})
    monkeypatch.setattr(router.omi_flags, 'resolve', ON)
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: None)
    monkeypatch.setattr(payment.stripe_utils, 'plan_cancellation_ids', lambda uid, customers: (set(), True))
    monkeypatch.setattr(router.users_db, 'stripe_renewal_state', lambda uid: {'revision': 'initial'})
    monkeypatch.setattr(router.users_db, 'set_stripe_renewal_state', lambda *a, **kw: True)
    with TestClient(app) as http:
        yield http


FLOW = '/v1/payments/cancel-flow-offer'
STAY = '/v1/payments/retention-offer'
CANCEL = '/v1/payments/subscription'


@pytest.mark.parametrize(
    'group,reason,offer',
    [
        ('monthly_trial', 'other', cfo.TRIAL_EXTENSION),
        ('monthly_trial', 'too_expensive', cfo.SWITCH_TO_YEARLY),
        ('paid_yearly', 'too_expensive', cfo.FIRST_YEAR),
    ],
)
def test_http_retries_acknowledge_only_the_applied_offer(client, monkeypatch, group, reason, offer):
    fake = _FakeStripe(monkeypatch, _sub(group))
    assert client.get(FLOW, params={'reason': reason}).json()['offer'] == offer
    first = client.post(FLOW, json={'reason': reason})
    assert first.status_code == 200 and first.json()['offer'] == offer
    changed = 'too_expensive' if reason == 'other' else 'other'
    assert client.post(FLOW, json={'reason': changed}).status_code == 409
    replay = client.post(FLOW, json={'reason': reason})
    assert replay.status_code == 200 and replay.json()['offer'] == offer
    assert len(fake.sub_writes) == len(fake.claims) == 1
    assert fake.subs['sub_1']['metadata'][offer_redemption.CANCEL_APPLIED] == offer


@pytest.mark.parametrize(
    'ref,customer',
    [
        (None, _customer()),
        ('cus_1', None),
        ('cus_1', {'object': 'customer', 'id': 'cus_1', 'deleted': True}),
        ('cus_1', {**_customer(), 'id': 'cus_other'}),
        ('cus_1', {**_customer(), 'metadata': None}),
        ('cus_1', {**_customer(), 'object': 'account'}),
    ],
)
@pytest.mark.parametrize('path', [FLOW, STAY])
def test_http_both_offers_require_live_matching_customer(client, monkeypatch, ref, customer, path):
    sub = _sub(customer=ref)
    if path == STAY:
        sub.update(status='active', trial_end=None)
    fake = _FakeStripe(monkeypatch, sub)
    fake.customer = customer
    response = client.get(path)
    assert response.status_code == 200
    if path == FLOW:
        assert response.json() == {'experiment': cfo.OFFER_FLAG_KEY}
    else:
        assert response.json()['eligible'] is False
    assert client.post(path, json={}).status_code == 409
    assert fake.sub_writes == fake.claims == []


@pytest.mark.parametrize(
    'last_page',
    [
        {'object': 'list', 'data': []},  # missing has_more
        {'object': 'list', 'has_more': False},  # missing data
        {'object': 'list', 'data': [], 'has_more': True},
        {'object': 'list', 'data': [], 'has_more': False},  # previous page promised another charge
        {'object': 'list', 'data': [], 'has_more': 'false'},
        _charge_page([_charge('ch_first')], has_more=True),  # cursor does not advance
        _charge_page([_charge(' ')]),
        _charge_page([_charge(object='refund')]),
        _charge_page([_charge(customer='cus_other')]),
        _charge_page([_charge(amount_refunded=-1)]),
        _charge_page([_charge(amount_refunded=False)]),
        _charge_page([_charge(refunded='false')]),
        _charge_page([_charge(disputed=None)]),
        _charge_page([{'id': 'ch_missing_fields'}]),
    ],
)
def test_http_incomplete_charge_history_blocks_only_the_experiment(client, monkeypatch, last_page):
    fake = _FakeStripe(monkeypatch, _sub())

    def list_charges(*, customer, limit, starting_after=None):
        assert (customer, limit) == ('cus_1', 100)
        if starting_after is None:
            return _charge_page([_charge('ch_first')], has_more=True)
        assert starting_after == 'ch_first'
        return last_page

    monkeypatch.setattr(cfo.stripe.Charge, 'list', list_charges)
    assert client.get(FLOW).json() == {'experiment': cfo.OFFER_FLAG_KEY}
    assert client.post(FLOW, json={}).status_code == 409
    assert fake.sub_writes == fake.claims == []
    assert client.delete(CANCEL).status_code == 200
    assert fake.subs['sub_1']['cancel_at_period_end'] is True
