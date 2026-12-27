"""An old schedule must not replace another subscription's paid period."""

from copy import deepcopy

import pytest
import stripe

from database import stripe_event_ledger, users
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION
from database.users import get_existing_user_subscription_and_fields, update_user_subscription
from models.users import PlanType, Subscription
from tests.unit.test_stripe_missing_customer import USER, store
from tests.unit.test_subscription_ingestion_characterization import (
    EVENTS,
    NOW,
    _post_webhook,
    _schedule_event,
    event,
    lane,
)


@pytest.fixture(params=['completed', 'canceled'])
def ending(lane, request, monkeypatch):
    monkeypatch.setattr(stripe_event_ledger, '_client', lambda client: lane.checkout_store)
    lane.event = _schedule_event(request.param)
    lane.event.update(id='evt-old', created=NOW - 500)
    lane.stripe_obj = event(EVENTS[1], 'canceled')['data']['object']
    lane.stripe_obj.update(current_period_start=NOW - 1000, current_period_end=NOW - 500)
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current', current_period_end=NOW - 500)
    return lane


def _replacement():
    return Subscription(plan=PlanType.unlimited_v2, stripe_subscription_id='sub-new', current_period_end=NOW + 1000)


@pytest.mark.parametrize('binding', [False, True])
@pytest.mark.parametrize('ledger', [False, True])
@pytest.mark.parametrize('delivery', ['same', 'distinct', 'late'])
def test_delayed_schedule_keeps_the_paid_replacement(ending, monkeypatch, binding, ledger, delivery):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', str(ledger).lower())
    ending.checkout_store.rows['ops_kill_switches', 'stripe_binding_guard'] = {'enabled': binding, 'percent': 100}
    if delivery != 'late':
        assert _post_webhook().status_code == 200
        assert ending.current.plan == PlanType.basic
    if delivery == 'distinct':
        ending.event['id'] = 'evt-redelivery'
    ending.current = _replacement()
    ending.calls.clear()
    assert _post_webhook().status_code == 200
    assert ending.current == _replacement()
    assert ending.calls == []


def test_concurrent_checkout_wins_even_after_schedule_read(ending, monkeypatch):
    def checkout(subscription_id):
        ending.current = _replacement()
        return stripe.Subscription.construct_from(ending.stripe_obj, 'fixture')

    monkeypatch.setattr(stripe.Subscription, 'retrieve', checkout)
    assert _post_webhook().status_code == 503
    assert _post_webhook().status_code == 200
    assert ending.current == _replacement()
    assert ending.calls == []


@pytest.mark.parametrize('provider', [None, 'play'])
def test_local_expiry_is_not_evidence_another_plan_did_not_renew(ending, monkeypatch, provider):
    # B renewed, but its update may still be undelivered. A has no authority to resolve B.
    ending.current = _replacement().model_copy(update={'current_period_end': NOW - 1, 'provider': provider})
    original = ending.current.model_copy(deep=True)
    monkeypatch.setattr(stripe.Subscription, 'retrieve', lambda sid: pytest.fail('unrelated schedule'))
    assert _post_webhook().status_code == 200
    assert ending.current == original and ending.calls == []


@pytest.mark.parametrize('ledger', [False, True])
@pytest.mark.parametrize('failure', ['offline', 'missing', 'other-owner', 'other-id', 'unknown-status', 'no-end'])
def test_uncertain_schedule_retries_and_preserves_access(ending, monkeypatch, ledger, failure):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', str(ledger).lower())
    ending.current.current_period_end = NOW + 500
    original = ending.current.model_copy(deep=True)

    def retrieve(subscription_id):
        if failure == 'offline':
            raise stripe.APIConnectionError('unavailable')
        if failure == 'missing':
            raise stripe.InvalidRequestError('missing', 'id', code='resource_missing')
        patch = {
            'other-owner': {'metadata': {'uid': 'other'}},
            'other-id': {'id': 'other'},
            'unknown-status': {'status': 'unknown'},
            'no-end': {'current_period_end': None},
        }[failure]
        return stripe.Subscription.construct_from({**ending.stripe_obj, **patch}, 'fixture')

    with monkeypatch.context() as outage:
        outage.setattr(stripe.Subscription, 'retrieve', retrieve)
        assert _post_webhook().status_code == 503
    assert ending.current == original and ending.calls == []
    assert _post_webhook().status_code == 200
    assert ending.current.plan == PlanType.basic


@pytest.mark.parametrize('provider,stored_id', [(None, None), ('play', None), ('play', 'sub-current')])
def test_schedule_preserves_organization_grant_and_play(ending, monkeypatch, provider, stored_id):
    row = dict(plan='unlimited', current_period_end=NOW + 1000)
    if provider is None:
        # Organization grants store a PaymentIntent under subscription_id, without a Stripe subscription.
        row['subscription_id'] = 'pi_fixture_company_payment'
    else:
        row.update(provider=provider, stripe_subscription_id=stored_id)
    ending.current = Subscription.model_validate(row)
    original = ending.current.model_copy(deep=True)
    monkeypatch.setattr(stripe.Subscription, 'retrieve', lambda sid: pytest.fail('unrelated schedule'))
    assert _post_webhook().status_code == 200
    assert ending.current == original and ending.calls == []


@pytest.mark.parametrize('refunded', [False, True])
def test_own_early_cancel_keeps_only_time_still_paid_for(ending, refunded):
    ending.current.current_period_end = NOW + 1000
    ending.stripe_obj.update(
        current_period_end=NOW + 1000,
        ended_at=NOW - 10,
        cancel_at_period_end=False,
        latest_invoice={'status': 'paid', 'amount_paid': 1000, 'charge': {'amount_refunded': 1000 if refunded else 0}},
    )
    assert _post_webhook().status_code == 200
    assert ending.current.plan == (PlanType.basic if refunded else PlanType.plus)
    if not refunded:
        assert ending.current.current_period_end == NOW + 1000
        assert ending.current.cancel_at_period_end


@pytest.mark.parametrize('kind', ['released', 'updated'])
def test_releasing_schedule_does_not_end_a_plan(lane, kind):
    lane.event = _schedule_event('released')
    lane.event.update(type='subscription_schedule.' + kind, id='evt-release', created=NOW)
    lane.event['data']['object'].update(subscription=None, released_subscription='sub-old')
    lane.current = _replacement()
    assert _post_webhook().status_code == 200
    assert lane.current == _replacement() and lane.calls == []


def test_unresolved_paid_price_retries_instead_of_downgrading(ending):
    ending.current.current_period_end = NOW + 1000
    ending.stripe_obj.update(current_period_end=NOW + 1000, ended_at=NOW - 10, items={'data': []})
    assert _post_webhook().status_code == 503
    assert ending.current.plan == PlanType.plus
    assert ending.calls == []


@pytest.mark.parametrize('case,code', [('legacy', 200), ('customer', 503), ('changed', 503), ('delete', 200)])
def test_schedule_rechecks_current_customer_and_deletion_during_save(ending, store, monkeypatch, case, code):
    monkeypatch.setattr(users, 'get_existing_user_subscription_and_fields', get_existing_user_subscription_and_fields)
    monkeypatch.setattr(users, 'update_user_subscription', update_user_subscription)
    row = store.rows[USER]
    row.update(subscription=ending.current.model_dump(), stripe_customer_id='cus-fixture')
    original = deepcopy(row['subscription'])

    def retrieve(subscription_id):
        if case == 'legacy':
            ending.stripe_obj['metadata'] = {}
        if case == 'customer':
            ending.stripe_obj['customer'] = 'cus-wrong'
        if case == 'changed':
            row['stripe_customer_id'] = 'cus-new'
        if case == 'delete':
            store.rows[ACCOUNT_DELETION_COLLECTION, USER[1]] = {'wipe_status': 'pending'}
        return stripe.Subscription.construct_from(ending.stripe_obj, 'fixture')

    monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    assert _post_webhook().status_code == code
    if case == 'legacy':
        assert store.rows[USER]['subscription']['plan'] == PlanType.basic
        assert [name for name, _ in ending.calls] == ['credits']
    else:
        assert store.rows[USER]['subscription'] == original
        assert ending.calls == []
