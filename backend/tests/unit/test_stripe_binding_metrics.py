"""Check the finite set of Stripe binding decisions through real webhook handling."""

from types import SimpleNamespace

import pytest
import stripe

from models.users import PlanType, Subscription
from tests.unit.test_subscription_ingestion_characterization import EVENTS, NOW, _post_webhook, event, lane
from utils.observability.billing_ledger import BINDING_DECISIONS


def _counts():
    return {
        (s.labels['result'], s.labels['reason']): s.value
        for metric in BINDING_DECISIONS.collect()
        if metric.name == 'omi_stripe_binding_guard'
        for s in metric.samples
        if s.name == 'omi_stripe_binding_guard_total'
    }


@pytest.mark.parametrize(
    'case, code, expected',
    [
        ('stale', 200, ('kept_active', 'none')),
        ('empty', 503, ('retry', 'empty')),
        ('outage', 503, ('retry', 'unavailable')),
        ('checkout', 503, ('retry', 'changed')),
        ('expired', 200, None),
        ('off', 200, None),
    ],
)
def test_guard_metrics_count_only_the_decision_that_was_returned(lane, monkeypatch, case, code, expected):
    lane.checkout_store.rows['ops_kill_switches', 'stripe_binding_guard'] = {'enabled': case != 'off', 'percent': 100}
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current', current_period_end=NOW + 100)
    if case == 'stale':
        lane.event = event(EVENTS[1], 'active', sub_id='sub-old')
    else:
        created = NOW - 301 if case in ('checkout', 'expired') else NOW
        lane.event = event(EVENTS[2], 'canceled', created=created)
        lane.event['data']['object']['current_period_end'] = NOW - 1

    def search(**kwargs):
        if case == 'outage':
            raise stripe.APIConnectionError('offline')
        if case == 'checkout':
            lane.current = lane.current.model_copy(update={'stripe_subscription_id': 'sub-next'})
        return SimpleNamespace(data=[])

    monkeypatch.setattr(stripe.Subscription, 'search', search)
    before = _counts()
    assert set(before) == {('kept_active', 'none'), ('retry', 'empty'), ('retry', 'unavailable'), ('retry', 'changed')}
    assert _post_webhook().status_code == code
    assert _counts() == {key: value + int(key == expected) for key, value in before.items()}
