"""F6: every Stripe path that stores a paid plan hands the owner to the Go release after the write."""

import pytest

from models.users import PlanType, Subscription
from routers import payment
from tests.unit.test_subscription_ingestion_characterization import (  # noqa: F401 - lane is a fixture
    EVENTS,
    NOW,
    _checkout_event,
    _post_webhook,
    event,
    lane,
    run,
)
from utils.batch_pipeline import go_paid_release


@pytest.fixture
def releases(lane, monkeypatch):
    seen = []

    def after_paid_save(uid, source, previous, current):
        lane.calls.append(('paid_release', ()))
        seen.append((uid, source, previous, current))

    monkeypatch.setattr(payment.go_paid_release, 'after_paid_save', after_paid_save)
    return seen


def test_a_trial_start_is_handed_over_after_the_paid_plan_is_written(lane, releases):
    lane.event = event('customer.subscription.created', 'trialing', PlanType.unlimited_v2)
    assert run(lane) == {'status': 'success'}
    [(uid, source, previous, current)] = releases
    assert (uid, source, previous) == ('fixture-user', 'subscription:evt-fixture', None)
    assert current == lane.current and current.plan == PlanType.unlimited_v2
    names = [name for name, _ in lane.calls]
    assert names.index('write') < names.index('paid_release')
    assert go_paid_release.became_paid(previous, current, NOW)


def test_a_renewal_of_a_paid_owner_is_handed_over_and_found_already_paid(lane, releases):
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current', current_period_end=NOW + 50)
    lane.event = event(EVENTS[1], 'active')
    assert run(lane) == {'status': 'success'}
    [(_, _, previous, current)] = releases
    assert previous.plan == PlanType.plus
    assert not go_paid_release.became_paid(previous, current, NOW)


def test_a_completed_checkout_is_handed_over_with_the_stored_plan(lane, releases):
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    lane.event = _checkout_event()
    response = _post_webhook()
    assert response.status_code == 200 and response.json()['status'] == 'success'
    checkout = [r for r in releases if r[1] == 'checkout:cs-fixture']
    assert len(checkout) == 1
    _, _, previous, current = checkout[0]
    assert previous is None and current.plan == PlanType.plus
    names = [name for name, _ in lane.calls]
    assert names.index('write') < names.index('paid_release')


def test_a_release_that_cannot_be_queued_never_fails_the_webhook(lane, monkeypatch):
    fallbacks = []
    monkeypatch.setattr(go_paid_release, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_paid_release, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs))

    def broken(*args, **kwargs):
        raise RuntimeError('executor shut down')

    monkeypatch.setattr(go_paid_release, 'submit_with_context', broken)
    monkeypatch.setattr(go_paid_release.store, 'arm', lambda *args, **kwargs: None)
    lane.event = event('customer.subscription.created', 'trialing', PlanType.unlimited_v2)
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.unlimited_v2
    assert [f['outcome'] for f in fallbacks] == ['degraded']


def test_an_immediate_plan_change_is_handed_over_after_the_write(lane, releases):
    previous = Subscription(plan=PlanType.basic, stripe_subscription_id='sub-current')
    updated = event(EVENTS[1], 'active', PlanType.unlimited_v2)['data']['object']
    stored = payment._store_modified_subscription('fixture-user', 'price_unlimited_v2', previous, updated)
    [(uid, source, before, after)] = releases
    assert (uid, before, after) == ('fixture-user', previous, stored)
    assert source == f'plan-change:sub-current:price_unlimited_v2:{NOW + 100}'
    names = [name for name, _ in lane.calls]
    assert names.index('write') < names.index('paid_release')
