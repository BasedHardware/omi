"""Stripe schedule updates must stay bound to the subscription they modify."""

import pytest
import stripe

from models.users import PlanType, Subscription
from routers import payment
from tests.unit.test_subscription_ingestion_characterization import (
    EVENTS,
    NOW,
    _post_webhook,
    _schedule_event,
    event,
    lane,
)


@pytest.fixture(params=['completed', 'canceled'])
def scheduled(lane, request):
    lane.checkout_store.rows['ops_kill_switches', 'stripe_binding_guard'] = {'enabled': True, 'percent': 100}
    lane.event = _schedule_event(request.param)
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current', current_period_end=NOW)
    lane.stripe_obj = event(EVENTS[1], 'active', PlanType.unlimited_v2)['data']['object']
    return lane


@pytest.mark.parametrize('end', [NOW + 365 * 86400, NOW, None])
@pytest.mark.parametrize('live_status', ['active', 'canceled'])
def test_late_schedule_does_not_shorten_a_different_plan(scheduled, end, live_status):
    scheduled.current = Subscription(plan=PlanType.operator, stripe_subscription_id='sub-year', current_period_end=end)
    scheduled.stripe_obj['status'] = live_status
    previous = scheduled.current.model_copy(deep=True)
    assert _post_webhook().status_code == 200
    assert scheduled.current == previous
    assert scheduled.calls == []


def test_same_subscription_can_still_switch_at_renewal(scheduled):
    assert _post_webhook().status_code == 200
    assert scheduled.current.stripe_subscription_id == 'sub-current'
    assert scheduled.current.plan == PlanType.unlimited_v2
    assert scheduled.current.current_period_end == NOW + 100
    assert [name for name, _ in scheduled.calls][:2] == ['write', 'credits']


def test_checkout_wins_during_lookup_and_retry_skips_obsolete_schedule(scheduled, monkeypatch):
    newer = Subscription(plan=PlanType.operator, stripe_subscription_id='sub-new', current_period_end=NOW + 500)

    def retrieve(subscription_id):
        scheduled.current = newer
        return stripe.Subscription.construct_from(scheduled.stripe_obj, 'fixture')

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve)
    assert _post_webhook().status_code == 503
    assert _post_webhook().status_code == 200
    assert scheduled.current == newer
    assert scheduled.calls == []


@pytest.mark.parametrize('outcome,code', [('deleting', 200), ('changed', 503)])
def test_schedule_commit_checks_customer_and_deletion_before_effects(scheduled, monkeypatch, outcome, code):
    def write(uid, payload, *, stripe_write):
        assert stripe_write.previous == scheduled.current
        assert stripe_write.previous_customer == 'cus-fixture'
        assert stripe_write.customer is None
        return outcome

    monkeypatch.setattr(
        payment.users_db,
        'get_existing_user_subscription_and_fields',
        lambda uid, fields: (scheduled.current, {'stripe_customer_id': 'cus-fixture'}),
    )
    monkeypatch.setattr(payment.users_db, 'update_user_subscription', write)
    assert _post_webhook().status_code == code
    assert scheduled.calls == []
    assert scheduled.current.plan == PlanType.plus


@pytest.mark.parametrize(
    'patch',
    [
        {'metadata': {'uid': 'other'}},
        {'metadata': {'uid': 'fixture-user', 'app_id': 'marketplace'}},
        {'id': 'sub-other'},
        {'customer': 'cus-other'},
    ],
)
def test_schedule_checks_live_snapshot_owner(scheduled, monkeypatch, patch):
    monkeypatch.setattr(
        payment.users_db,
        'get_existing_user_subscription_and_fields',
        lambda uid, fields: (scheduled.current, {'stripe_customer_id': 'cus-fixture'}),
    )
    scheduled.stripe_obj.update(patch)
    assert _post_webhook().status_code == 200
    assert scheduled.calls == []


@pytest.mark.parametrize('stored_id', [None, 'sub-current'])
def test_live_play_plan_blocks_even_its_previous_stripe_schedule(scheduled, monkeypatch, stored_id):
    scheduled.current = Subscription(
        provider='play', plan=PlanType.unlimited_v2, stripe_subscription_id=stored_id, current_period_end=NOW + 300
    )
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda sid: pytest.fail('Play has precedence'))
    assert _post_webhook().status_code == 200
    assert scheduled.current.provider == 'play'
    assert scheduled.calls == []


@pytest.mark.parametrize('case', ['kept_active_schedule', 'schedule_mismatch', 'legitimate', 'off'])
def test_schedule_counter_only_records_a_guard_refusal(scheduled, case):
    from utils.observability.billing_ledger import SCHEDULE_DECISIONS

    def counts():
        return {
            sample.labels['result']: sample.value
            for metric in SCHEDULE_DECISIONS.collect()
            for sample in metric.samples
            if sample.name == 'omi_stripe_schedule_guard_total'
        }

    if case == 'schedule_mismatch':
        scheduled.stripe_obj['metadata']['uid'] = 'different'
    elif case != 'legitimate':
        scheduled.current = scheduled.current.model_copy(update={'stripe_subscription_id': 'sub-paid'})
    if case == 'off':
        scheduled.checkout_store.rows['ops_kill_switches', 'stripe_binding_guard']['disabled'] = True

    before = counts()
    assert set(before) == {'kept_active_schedule', 'schedule_mismatch'}
    assert _post_webhook().status_code == 200
    assert counts() == {key: value + int(case == key) for key, value in before.items()}
    assert bool(scheduled.calls) == (case in ('legitimate', 'off'))
