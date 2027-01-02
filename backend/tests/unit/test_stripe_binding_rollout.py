"""Exercise the Stripe binding switch, retry receipts and direct prepaid trial conversions."""

import pytest

from config.refactor_modes import uid_digest
from database import promotion_redemptions, stripe_event_ledger, stripe_checkout
from models.users import PlanType, Subscription
from routers import payment
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_subscription_ingestion_characterization import (
    EVENTS,
    NOW,
    _checkout_event,
    _post_webhook,
    event,
    lane,
)
from utils.stripe_uid_heal import stripe_binding_guard

UID = 'fixture-user'
SWITCH = ('ops_kill_switches', 'stripe_binding_guard')


@pytest.fixture
def guard_db(lane):
    lane.checkout_store.rows[SWITCH] = {'enabled': True, 'percent': 100}
    return lane.checkout_store


def test_live_switch_off_and_targeted_cohorts(guard_db, monkeypatch):
    rule = guard_db.rows.pop(SWITCH)
    assert not stripe_binding_guard(UID)
    guard_db.rows[SWITCH] = rule
    rule.update(qa_uid_sha256s=[uid_digest(UID)], percent=0)
    assert stripe_binding_guard(UID) and not stripe_binding_guard('other')
    rule['percent'] = 10
    cohort = [stripe_binding_guard(str(i)) for i in range(100)]
    assert any(cohort) and not all(cohort)
    assert cohort == [stripe_binding_guard(str(i)) for i in range(100)]
    rule['percent'] = 100
    assert stripe_binding_guard('other')
    rule['disabled'] = True
    assert not stripe_binding_guard(UID) and not stripe_binding_guard('other')

    def unavailable():
        raise TimeoutError()

    monkeypatch.setattr(stripe_checkout, 'get_data_plane_firestore_client', unavailable)
    assert not stripe_binding_guard(UID)


@pytest.mark.parametrize(
    'bad',
    [
        {'enabled': False},
        {'enabled': 1},
        {'percent': 11},
        {'percent': True},
        {'qa_uid_sha256s': ['bad']},
        {'qa_uid_sha256s': 'bad'},
        {'disabled': 'false'},
    ],
)
def test_off_for_invalid_switch(guard_db, bad):
    guard_db.rows[SWITCH].update(bad)
    assert not stripe_binding_guard(UID)


def test_off_keeps_the_prior_cancel_path_without_stripe_search_or_retry(lane, guard_db, monkeypatch):
    guard_db.rows[SWITCH]['enabled'] = False

    def unexpected(*args, **kwargs):
        pytest.fail('guard ran when off')

    monkeypatch.setattr(payment.stripe.Subscription, 'search', unexpected)
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current', current_period_end=NOW + 60)
    lane.event = event(EVENTS[2], 'canceled')
    lane.event['data']['object']['current_period_end'] = NOW - 1
    assert _post_webhook().status_code == 200
    assert lane.current.plan == PlanType.basic


def test_settling_returns_failed_receipt_then_acknowledges_one_retry(lane, guard_db, monkeypatch):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    db = StrictFirestore()
    monkeypatch.setattr(stripe_event_ledger, '_client', lambda client: db)
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current', current_period_end=NOW + 60)
    lane.event = event(EVENTS[2], 'canceled')
    lane.event['data']['object']['current_period_end'] = NOW - 1
    assert _post_webhook().status_code == 503

    def receipt():
        return next(data for key, data in db.rows.items() if key[0] == stripe_event_ledger.EVENT_COLLECTION)

    assert receipt()['outcome'] == 'failed' and not lane.calls
    monkeypatch.setattr(payment.time, 'time', lambda: NOW + 301)
    assert _post_webhook().status_code == 200
    assert receipt()['outcome'] == 'acknowledged' and receipt()['attempt'] == 2
    assert lane.current.plan == PlanType.basic
    before = list(lane.calls)
    assert _post_webhook().status_code == 200
    assert lane.calls == before


@pytest.mark.parametrize('kind', EVENTS[:2])
@pytest.mark.parametrize(
    'case',
    [
        'creating',
        'stored',
        'another_owner',
        'another_customer',
        'another_trial',
        'another_plan',
        'refunded',
        'no_claim',
    ],
)
def test_prepaid_code_over_a_trial_needs_the_matching_claim_and_live_term(lane, guard_db, monkeypatch, kind, case):
    trial = dict(id='sub-trial', customer='cus-fixture', trial_end=NOW + 86400)
    lane.current = Subscription(
        plan=PlanType.unlimited_v2, stripe_subscription_id=trial['id'], current_period_end=trial['trial_end']
    )
    monkeypatch.setattr(
        payment.users_db,
        'get_existing_user_subscription_and_fields',
        lambda uid, fields: (lane.current, {'stripe_customer_id': 'cus-fixture'}),
    )
    end = NOW + 90 * 86400
    claim = dict(uid=UID, kind='prepaid_no_card', overlapping_trial=trial, ends_at=end, subscription_id='sub-code')
    lane.event = event(kind, 'active', PlanType.unlimited_v2, sub_id='sub-code')
    obj = lane.event['data']['object']
    obj['metadata'].update(prepaid_code_redemption='1', redeemed_promotion_code_id='promo-test')
    obj.update(cancel_at=end, cancel_at_period_end=False)
    lane.stripe_obj = dict(obj)
    if case == 'creating':
        claim['subscription_id'] = ''
    elif case == 'another_owner':
        claim['uid'] = 'other'
    elif case == 'another_customer':
        trial['customer'] = 'cus-foreign'
    elif case == 'another_trial':
        trial['id'] = 'sub-foreign'
    elif case == 'another_plan':
        claim['subscription_id'] = 'sub-foreign'
    elif case == 'refunded':
        lane.stripe_obj['status'] = 'canceled'
    elif case == 'no_claim':
        claim.clear()
    monkeypatch.setattr(promotion_redemptions, 'get', lambda promo: claim if promo == 'promo-test' else None)
    assert _post_webhook().status_code == 200
    if case in ('stored', 'creating'):
        assert lane.current.stripe_subscription_id == 'sub-code'
        assert lane.current.prepaid and lane.current.current_period_end == end
        assert [k for k, _ in lane.calls].count('write') == 1
        assert 'stripe_cancel' not in dict(lane.calls)
        lane.event = event(EVENTS[1], 'trialing', sub_id='sub-trial')
        assert _post_webhook().status_code == 200
        assert lane.current.stripe_subscription_id == 'sub-code'
        assert [k for k, _ in lane.calls].count('write') == 1
    else:
        assert lane.current.stripe_subscription_id == 'sub-trial' and not lane.calls


@pytest.mark.parametrize('mode', ['off', 'serve'])
def test_intentional_checkout_then_same_id_edit_remain_authoritative(lane, guard_db, monkeypatch, mode):
    guard_db.rows[SWITCH]['enabled'] = mode == 'serve'
    lane.current = Subscription(
        plan=PlanType.plus, stripe_subscription_id='sub-year', current_period_end=NOW + 365 * 86400
    )
    lane.event = event(EVENTS[0], 'active', PlanType.plus)
    lane.stripe_obj = lane.event['data']['object']
    if mode == 'serve':
        assert _post_webhook().status_code == 200 and not lane.calls
    lane.event = _checkout_event()
    assert _post_webhook().status_code == 200
    assert lane.current.stripe_subscription_id == 'sub-current'
    assert [name for name, _ in lane.calls].count('notification') == 1
    lane.event = event(EVENTS[1], 'active', PlanType.unlimited_v2)
    lane.stripe_obj = lane.event['data']['object']
    assert _post_webhook().status_code == 200
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.cancel_at_period_end


def test_unrelated_schedule_still_gets_the_prepaid_year_check(lane, guard_db, monkeypatch):
    checked = []
    monkeypatch.setattr(payment.stripe_utils, 'keep_prepaid_year', lambda sid: checked.append(sid))
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-other', current_period_end=NOW + 86400)
    lane.event = event(EVENTS[1], 'active')
    lane.event['data']['object'].update(schedule='sched-portal')
    assert _post_webhook().status_code == 200
    assert checked == ['sub-current']
    assert lane.current.stripe_subscription_id == 'sub-other' and not lane.calls


def test_no_unverified_direct_replacement_when_paid_plan_is_live(lane, guard_db, monkeypatch):
    observed = []
    monkeypatch.setattr(
        payment, 'record_subscription_event', lambda **kwargs: observed.append(kwargs['stripe_event_type'])
    )
    lane.current = Subscription(
        plan=PlanType.plus, stripe_subscription_id='sub-year', current_period_end=NOW + 365 * 86400
    )
    lane.event = event(EVENTS[0], 'active', PlanType.unlimited_v2)
    assert _post_webhook().status_code == 200
    assert observed == [EVENTS[0]]
    assert lane.current.stripe_subscription_id == 'sub-year' and not lane.calls


@pytest.mark.parametrize('old_id', [None, 'sub-old'])
def test_play_refusal_precedes_stale_guard_even_with_a_leftover_stripe_id(lane, guard_db, monkeypatch, old_id):
    lane.event = event(EVENTS[0], 'active')
    lane.current = Subscription(
        provider='play', plan=PlanType.unlimited_v2, stripe_subscription_id=old_id, current_period_end=NOW + 300
    )
    refused = []

    async def refuse(uid, subscription_id, snapshot):
        refused.append((uid, subscription_id))

    monkeypatch.setattr(payment.play_stripe_guard, 'refuse_stripe_for_play_subscriber', refuse)
    assert _post_webhook().status_code == 200
    assert refused == [(UID, 'sub-current')]
    assert lane.calls == []


@pytest.mark.parametrize('mode', ['qa', 'canary', 'all', 'legacy', 'unknown', 'unavailable'])
def test_binding_read_distinguishes_disabled_from_unavailable(lane, monkeypatch, mode):
    from utils import stripe_uid_heal

    recorded = []

    def rollout(uid, document):
        if mode == 'unavailable':
            raise TimeoutError('offline')
        return mode

    monkeypatch.setattr(stripe_checkout, 'rollout', rollout)
    monkeypatch.setattr(stripe_uid_heal, 'record_fallback', lambda **kw: recorded.append(kw['reason']))
    expected = 'verified' if mode in ('qa', 'canary', 'all') else 'unavailable' if mode == 'unavailable' else 'legacy'
    assert stripe_uid_heal.stripe_binding_guard_state(UID) == expected
    assert stripe_binding_guard(UID) == (expected == 'verified')
    if mode == 'unavailable':
        assert recorded == ['unavailable', 'unavailable']
        lane.event = event(EVENTS[1], 'active')
        assert _post_webhook().status_code == 503
        assert lane.calls == []
    else:
        assert not recorded
