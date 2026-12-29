"""Exercise real FastAPI handlers and access decisions with a synthetic owner and payment state."""

from copy import deepcopy
from datetime import datetime

import pytest

from database import users
from database.users import get_user_valid_subscription
from models.stripe_subscription_write import HANDOVER_FIELD
from models.users import PlanType
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument
from tests.unit.fixtures.stripe_handover import BINDING, HANDOVER, UID, _event, owner
from tests.unit.test_stripe_entitlement_handover import _begin_hold
from tests.unit.test_stripe_missing_customer import store
from tests.unit.test_subscription_ingestion_characterization import NOW, _post_webhook, _schedule_event, lane


@pytest.fixture
def rollback(owner, monkeypatch):
    def update(doc, data):
        assert doc.path == ('users', UID)
        assert list(data) == ['subscription']
        owner.row.update(deepcopy(data))

    monkeypatch.setattr(StrictFirestoreDocument, 'update', update, raising=False)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(owner.now, tz)

    monkeypatch.setattr(users, 'datetime', Clock)

    def effective():
        return get_user_valid_subscription(UID, provision=False, include_promotions=False)

    owner.effective = effective
    return owner


@pytest.mark.parametrize('binding', [False, True])
@pytest.mark.parametrize('duration', [1900, 172800])
@pytest.mark.parametrize('switch', ['off', 'excluded', 'unset'])
def test_rollback_alone_and_queued_redelivery(rollback, binding, duration, switch):
    rollback.checkout_store.rows[BINDING]['enabled'] = binding
    checks = _begin_hold(rollback, duration)
    term = min(NOW + duration, rollback.now + 86400)
    before = deepcopy(rollback.row)
    assert rollback.effective().plan == PlanType.plus and rollback.effective().current_period_end == term
    if switch == 'off':
        rollback.checkout_store.rows[HANDOVER]['disabled'] = True
    if switch == 'excluded':
        rollback.checkout_store.rows[HANDOVER] = {'enabled': True, 'percent': 0}
    if switch == 'unset':
        del rollback.checkout_store.rows[HANDOVER]
    assert rollback.effective().plan == PlanType.plus
    rollback.now += 40
    assert rollback.retry() == 200
    assert rollback.row == before
    for check in checks:
        if check['due'] < term:
            rollback.now = check['due']
            assert rollback.retry(check=check) == 200
            assert rollback.row == before and rollback.effective().plan == PlanType.plus
    rollback.now = term - 1
    assert rollback.effective().plan == PlanType.plus and rollback.effective().current_period_end == term
    rollback.now = term + 1
    assert rollback.retry(check=checks[-1]) == 200
    assert rollback.row == before and rollback.effective().plan == PlanType.basic


@pytest.mark.parametrize('binding', [False, True])
@pytest.mark.parametrize('delivery', ['retry-same-id', 'retry-new-id', 'late-old', 'completed', 'canceled'])
@pytest.mark.parametrize('ledger', [False, True])
def test_valid_hold_survives_webhook_after_stop(rollback, monkeypatch, binding, delivery, ledger):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', str(ledger).lower())
    rollback.checkout_store.rows[BINDING]['enabled'] = binding
    _begin_hold(rollback)
    term = rollback.effective().current_period_end
    assert term == rollback.now + 86400 and rollback.effective().plan == PlanType.plus
    rollback.checkout_store.rows[HANDOVER]['disabled'] = True
    rollback.now += 3601
    assert rollback.retry() == 200 and rollback.effective().plan == PlanType.plus
    if delivery in ('completed', 'canceled'):
        rollback.event = _schedule_event(delivery)
        rollback.event['data']['object'].update(subscription='sub-a', customer='cus-a')
        rollback.event.update(created=NOW, id='evt-schedule')
    elif delivery == 'late-old':
        rollback.event = _event('update-a', created=NOW - 1)
    else:
        rollback.event = _event('delete-a')
        if delivery == 'retry-new-id':
            rollback.event.update(id='evt-redelivery')
    result = _post_webhook()
    assert result.status_code == 200
    assert rollback.effective().plan == PlanType.plus and rollback.effective().current_period_end == term, (
        result.status_code,
        rollback.effective().plan,
        rollback.effective().current_period_end,
        term,
    )


@pytest.mark.parametrize('binding', [False, True])
@pytest.mark.parametrize('status', ['canceled', 'unpaid', 'past_due'])
def test_rollback_still_honors_revocation(rollback, binding, status):
    rollback.checkout_store.rows[BINDING]['enabled'] = binding
    _begin_hold(rollback)
    rollback.checkout_store.rows[HANDOVER]['disabled'] = True
    prior_jobs = deepcopy((rollback.checks, rollback.jobs))
    rollback.event = _event('renew-b', created=rollback.now + 1)
    rollback.event.update(id='evt-new-negative')
    rollback.event['data']['object']['status'] = status
    if status == 'canceled':
        rollback.event['type'] = 'customer.subscription.deleted'
    assert _post_webhook().status_code == 200
    assert rollback.effective().plan == PlanType.basic
    assert rollback.row[HANDOVER_FIELD]['candidates'][0]['paid_until'] == 0
    assert (rollback.checks, rollback.jobs) == prior_jobs


@pytest.mark.parametrize('change', ['account', 'customer', 'term', 'plan', 'expired'])
def test_rollback_cannot_transfer_or_extend_an_old_hold(rollback, change):
    _begin_hold(rollback)
    rollback.checkout_store.rows[HANDOVER]['disabled'] = True
    state = rollback.row[HANDOVER_FIELD]
    if change == 'account':
        state['candidates'][0]['owner'] = 'different'
    elif change == 'customer':
        state['bound_customer'] = 'different'
    elif change == 'term':
        state['hold']['until'] -= 1
    elif change == 'plan':
        state['candidates'][0]['plan'] = 'unlimited_v2'
    elif change == 'expired':
        rollback.now = state['hold']['until'] + 1
    assert rollback.send('delete-a') == 200
    assert rollback.effective().plan == PlanType.basic
