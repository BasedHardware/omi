"""Stale Stripe deliveries and cross-customer adoption."""

from types import SimpleNamespace

import pytest
import stripe

from database import users as users_db
from models.users import PlanType, Subscription
from routers import payment
from tests.unit.test_subscription_ingestion_characterization import EVENTS, NOW, _post_webhook, event, lane
from utils import stripe_uid_heal, subscription

UID = 'fixture-user'
OLD = 'sub-old'
CURRENT = 'sub-current'


def _snapshot(sid, customer, status='active', plan=PlanType.unlimited_v2):
    obj = event(EVENTS[1], status, plan, sub_id=sid)['data']['object']
    obj.update(customer=customer, cancel_at_period_end=False, current_period_end=NOW + 30 * 86400)
    return obj


def _paid():
    return Subscription(
        plan=PlanType.unlimited_v2, stripe_subscription_id=CURRENT, current_period_end=NOW + 365 * 86400
    )


@pytest.fixture(autouse=True)
def binding_guard(lane):
    lane.checkout_store.rows['ops_kill_switches', 'stripe_binding_guard'] = {'enabled': True, 'percent': 100}


@pytest.mark.parametrize('sequence', ['U', 'UU', 'UD', 'UUDD', 'DU', 'RD', 'CU'])
@pytest.mark.parametrize('same_customer', [True, False])
def test_late_month_never_replaces_the_active_year(lane, monkeypatch, sequence, same_customer):
    lane.current = _paid()
    before = lane.current.model_dump()
    monkeypatch.setattr(users_db, 'stripe_renewal_state', lambda uid: pytest.fail('stale renewal'))
    for i, op in enumerate(sequence):
        kind = {'D': EVENTS[2], 'C': EVENTS[0]}.get(op, EVENTS[1])
        status = 'canceled' if op == 'D' else ('trialing' if op == 'C' else 'active')
        lane.event = event(kind, status, PlanType.plus, sub_id=OLD, created=NOW - i)
        obj = lane.event['data']['object']
        obj.update(customer='cus-current' if same_customer else 'cus-old', cancel_at_period_end=op == 'U')
        lane.event['data']['previous_attributes'] = {'cancel_at_period_end': op != 'U'}
        assert _post_webhook().status_code == 200
        assert lane.current.model_dump() == before
        assert lane.calls == []


def _end_current(lane):
    lane.current = _paid()
    lane.event = event(EVENTS[2], 'canceled', PlanType.unlimited_v2)
    lane.event['data']['object']['current_period_end'] = NOW - 1


@pytest.mark.parametrize('status', ['active', 'trialing'])
def test_end_adopts_verified_other_customer_after_search_lag(lane, monkeypatch, status):
    _end_current(lane)
    snapshot = _snapshot(OLD, 'cus-other', status, PlanType.plus)
    hits = [
        dict(snapshot, id='sub-market', metadata={'uid': UID, 'app_id': 'market'}),
        dict(snapshot, id='sub-foreign', metadata={'uid': 'other'}),
        dict(snapshot, id=CURRENT),
        dict(snapshot, id='sub-obsolete'),
    ]
    pages = [
        SimpleNamespace(data=[]),
        SimpleNamespace(has_more=True, next_page='next', data=hits),
        SimpleNamespace(data=[snapshot]),
    ]

    def search(query, limit, page=None):
        assert (page == 'next') == (len(pages) == 1)
        assert query == stripe_uid_heal.query(UID)
        return pages.pop(0)

    def retrieve(sid):
        assert sid in (OLD, 'sub-obsolete')
        raw = snapshot if sid == OLD else dict(snapshot, id=sid, status='canceled')
        return stripe.Subscription.construct_from(raw, 'fixture')

    monkeypatch.setattr(stripe.Subscription, 'search', search)
    monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    assert _post_webhook().status_code == 503
    assert lane.current == _paid() and not lane.calls
    assert _post_webhook().status_code == 200
    assert lane.current.stripe_subscription_id == OLD
    assert lane.current.plan == PlanType.plus
    assert lane.current.current_period_end == snapshot['current_period_end']
    assert lane.calls[0] == ('customer', (UID, 'cus-other'))
    assert lane.calls[1][1][1]['_first_week_payment_status'] == status
    assert 'telemetry' not in dict(lane.calls)


@pytest.mark.parametrize('mode', ['empty', 'outage', 'foreign', 'wrong-customer', 'marketplace', 'expired'])
def test_empty_or_untrusted_search_does_not_extend_a_cancel_forever(lane, monkeypatch, mode):
    _end_current(lane)
    hit = _snapshot(OLD, 'cus-other')

    def search(**kwargs):
        if mode == 'outage':
            raise stripe.APIConnectionError('offline')
        return SimpleNamespace(data=[] if mode == 'empty' else [hit])

    def retrieve(sid):
        fields = {
            'foreign': dict(metadata={'uid': 'someone-else'}),
            'wrong-customer': dict(customer='cus-foreign'),
            'marketplace': dict(metadata={'uid': UID, 'app_id': 'shop'}),
            'expired': dict(current_period_end=NOW - 1),
        }
        return stripe.Subscription.construct_from(dict(hit, **fields[mode]), 'fixture')

    monkeypatch.setattr(stripe.Subscription, 'search', search)
    monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    monkeypatch.setattr(payment.time, 'time', lambda: NOW + 299)
    assert _post_webhook().status_code == 503
    assert lane.current == _paid() and lane.calls == []
    monkeypatch.setattr(payment.time, 'time', lambda: NOW + 300)
    assert _post_webhook().status_code == 200
    assert lane.current.plan == PlanType.basic
    assert 'customer' not in dict(lane.calls)


def test_checkout_winning_during_search_prevents_stale_write_and_unlocks(lane, monkeypatch):
    _end_current(lane)
    winner = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-winner', current_period_end=NOW + 86400)

    def search(**kwargs):
        lane.current = winner
        return SimpleNamespace(data=[])

    lane.event['created'] = NOW - 301
    monkeypatch.setattr(stripe.Subscription, 'search', search)
    assert _post_webhook().status_code == 503
    assert lane.current is winner and lane.calls == []
    assert _post_webhook().status_code == 200
    assert lane.current is winner and lane.calls == []


@pytest.mark.parametrize('order', [('A', 'B'), ('B', 'A')])
def test_scheduled_ends_never_remove_the_final_81_seconds(lane, monkeypatch, order):
    ends = {'A': NOW, 'B': NOW + 56, 'C': NOW + 81}
    lane.current = Subscription(
        plan=PlanType.unlimited_v2,
        stripe_subscription_id='sub-C',
        current_period_end=ends['C'],
        cancel_at_period_end=True,
    )
    before = lane.current.model_dump()
    clock = [NOW - 60]
    monkeypatch.setattr(payment.time, 'time', lambda: clock[0])
    for scheduled, sequence in ((True, order), (False, ('A', 'B', 'C'))):
        for key in sequence:
            if not scheduled:
                clock[0] = ends[key] + 1
            lane.event = event(
                EVENTS[1] if scheduled else EVENTS[2],
                'active' if scheduled else 'canceled',
                PlanType.unlimited_v2,
                sub_id='sub-' + key,
                created=clock[0],
            )
            lane.event['data']['object'].update(
                customer='cus-' + key, current_period_end=ends[key], cancel_at_period_end=True
            )
            if scheduled:
                lane.event['data']['previous_attributes'] = {'cancel_at_period_end': False}
            if key != 'C':
                assert _post_webhook().status_code == 200
                assert lane.current.model_dump() == before and not lane.calls
                assert clock[0] < lane.current.current_period_end
    assert _post_webhook().status_code == 503
    assert lane.current.current_period_end == ends['C'] < clock[0]
    clock[0] += 300
    assert _post_webhook().status_code == 200
    assert lane.current.plan == PlanType.basic
    assert 'customer' not in dict(lane.calls)


def test_clock_skew_does_not_skip_search_settling(lane):
    _end_current(lane)
    lane.event['created'] = NOW + 1
    assert _post_webhook().status_code == 503
    assert not lane.calls


def test_unavailable_hit_does_not_hide_a_live_subscription(lane, monkeypatch):
    _end_current(lane)
    lane.event['created'] = NOW - 301
    snapshot = _snapshot(OLD, 'cus-other')

    def retrieve(sid):
        if sid == 'sub-gone':
            raise stripe.InvalidRequestError('not found', 'id', code='resource_missing')
        return stripe.Subscription.construct_from(snapshot, 'fixture')

    monkeypatch.setattr(
        stripe.Subscription, 'search', lambda **kwargs: SimpleNamespace(data=[dict(snapshot, id='sub-gone'), snapshot])
    )
    monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    assert _post_webhook().status_code == 200
    assert lane.current.stripe_subscription_id == OLD
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.calls[0] == ('customer', (UID, 'cus-other'))


@pytest.mark.parametrize('candidate', ['valid', 'marketplace', 'wrong_customer', 'foreign'])
def test_customer_list_cannot_mask_a_valid_replacement(lane, monkeypatch, candidate):
    _end_current(lane)
    local = _snapshot('sub-local', 'cus-current')
    if candidate == 'marketplace':
        local['metadata']['app_id'] = 'creator'
    elif candidate == 'wrong_customer':
        local['customer'] = 'cus-unrelated'
    elif candidate == 'foreign':
        local['metadata']['uid'] = 'other'
    elsewhere = _snapshot('sub-valid', 'cus-other')

    def listing(*, customer, status, limit):
        assert customer == 'cus-current' and status in ('active', 'trialing')
        return SimpleNamespace(data=[stripe.Subscription.construct_from(local, 'fixture')])

    monkeypatch.setattr(
        users_db,
        'get_existing_user_subscription_and_fields',
        lambda uid, fields: (lane.current, {'stripe_customer_id': 'cus-current'}),
    )
    monkeypatch.setattr(subscription, 'get_plan_type_from_price_id', payment.get_plan_type_from_price_id)
    monkeypatch.setattr(stripe.Subscription, 'list', listing)
    monkeypatch.setattr(stripe.Subscription, 'search', lambda **kwargs: SimpleNamespace(data=[elsewhere]))
    lane.stripe_obj = elsewhere
    assert _post_webhook().status_code == 200
    assert lane.current.stripe_subscription_id == ('sub-local' if candidate == 'valid' else 'sub-valid')
