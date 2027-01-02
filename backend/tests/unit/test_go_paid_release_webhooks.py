"""Every purchase path that stores a paid plan owes one Go release, and none of them waits on workerd."""

import pytest

from database import users as users_db
from models.users import PlanType, Subscription
from routers import payment
from tests.unit.test_go_paid_release import FREE, Account
from tests.unit.test_play_billing import TOKEN, UID, _verify, env, resource  # noqa: F401 - env is a fixture
from tests.unit.test_subscription_ingestion_characterization import (  # noqa: F401 - lane is a fixture
    EVENTS,
    _checkout_event,
    _post_webhook,
    event,
    lane,
    run,
)
from utils.batch_pipeline import go_session
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable

save_plan = users_db.update_user_subscription


@pytest.fixture
def account(lane, monkeypatch):
    """The webhook lane with the real plan save on one users document, and workerd down."""
    stored = Account(monkeypatch, dict(FREE), 'fixture-user')
    stored.user.update(lane.checkout_store.rows[('users', 'fixture-user')])
    lane.current = Subscription.model_validate(stored.user['subscription'])
    monkeypatch.setattr(users_db, 'get_stripe_customer_id', lambda uid: stored.user.get('stripe_customer_id'))
    monkeypatch.setattr(
        users_db,
        'get_existing_user_subscription_and_fields',
        lambda uid, fields: (lane.current, {'stripe_customer_id': stored.user.get('stripe_customer_id')}),
    )

    def write(uid, payload, **kwargs):
        stored.user.update(lane.checkout_store.rows[('users', 'fixture-user')])
        outcome = save_plan(uid, payload, **kwargs)
        # Replay from the persisted commercial fields. Computed limits are not stored.
        lane.current = Subscription.model_validate(stored.user['subscription'])
        return outcome

    def down(uid, key, **kwargs):
        stored.asked.append(uid)
        raise GoAdmissionUnavailable('down')

    stored.asked = []
    monkeypatch.setattr(payment.users_db, 'update_user_subscription', write)
    monkeypatch.setattr(go_session, 'release_paid_held', down)
    return stored


def start_trial(lane):
    lane.event = event('customer.subscription.created', 'trialing', PlanType.unlimited_v2)
    assert run(lane) == {'status': 'success'}


def check_out(lane):
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    lane.event = _checkout_event()
    response = _post_webhook()
    assert response.status_code == 200 and response.json()['status'] == 'success'


def change_plan(lane):
    updated = event(EVENTS[1], 'active', PlanType.unlimited_v2)['data']['object']
    previous = lane.current
    assert payment._store_modified_subscription('fixture-user', 'price_unlimited_v2', previous, updated)


@pytest.mark.parametrize('buy', [start_trial, check_out, change_plan])
def test_a_purchase_succeeds_with_workerd_down_and_owes_one_release(lane, account, buy):
    buy(lane)
    buy(lane)  # Stripe delivers again
    assert [intent['uid'] for intent in account.intents] == ['fixture-user']
    assert account.user['subscription']['plan'] == lane.current.plan
    assert account.asked == []  # the reconciler asks workerd later, never the purchase


@pytest.mark.parametrize('buy', [start_trial, check_out, change_plan])
def test_a_failure_after_the_save_keeps_the_one_release(lane, account, monkeypatch, buy):
    def signal_down(*args):
        raise RuntimeError('signal store down')

    signal = payment.set_credits_invalidation_signal
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', signal_down)
    with pytest.raises((RuntimeError, AssertionError)):  # checkout answers 500, the others raise
        buy(lane)
    assert len(account.intents) == 1
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', signal)
    buy(lane)
    assert len(account.intents) == 1


def test_a_play_purchase_owes_one_release(env, monkeypatch):
    stored = Account(monkeypatch, dict(FREE), UID)
    monkeypatch.setattr(env.users, 'update_user_subscription', save_plan)
    env.publisher.resources[TOKEN] = resource()
    _verify()
    _verify()
    assert [intent['uid'] for intent in stored.intents] == [UID]
