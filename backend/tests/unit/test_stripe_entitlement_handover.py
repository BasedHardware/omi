"""Drive verified events through the HTTP handler and real subscription transaction with fake providers."""

from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
import pytest
import stripe

from config.refactor_modes import uid_digest
from database import stripe_checkout, stripe_event_ledger, users as users_db
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION
from database.users import (
    get_existing_user_subscription,
    get_existing_user_subscription_and_fields,
    get_user_valid_subscription,
    update_user_subscription,
)
from models.stripe_subscription_write import HANDOVER_FIELD
from models.users import PlanType, Subscription
from routers import payment
from utils import cloud_tasks, stripe_handover_retry
from utils.observability import billing_ledger
from tests.unit.test_stripe_missing_customer import store
from tests.unit.test_subscription_ingestion_characterization import EVENTS, NOW, _post_webhook, event, lane

UID = 'fixture-user'
USER = ('users', UID)
BINDING = ('ops_kill_switches', 'stripe_binding_guard')
HANDOVER = ('ops_kill_switches', 'stripe_entitlement_handover')


def _event(name, *, created=NOW):
    ending = name == 'delete-a'
    incoming = name == 'renew-b'
    result = event(
        EVENTS[2] if ending else EVENTS[1],
        'canceled' if ending else 'active',
        PlanType.unlimited_v2 if incoming else PlanType.plus,
        sub_id='sub-b' if incoming else 'sub-a',
        created=created,
    )
    result['id'] = 'evt-' + name
    result['data']['object'].update(
        customer='cus-b' if incoming else 'cus-a',
        current_period_end=NOW - 1 if ending else NOW + (86400 if incoming else 100),
        cancel_at_period_end=not incoming,
    )
    return result


@pytest.fixture
def owner(lane, store, monkeypatch):
    lane.checkout_store = store
    store.rows[BINDING] = {'enabled': True, 'percent': 100}
    store.rows[HANDOVER] = {'enabled': True, 'qa_uid_sha256s': [uid_digest(UID)]}
    row = store.rows[USER]
    row.update(
        stripe_customer_id='cus-a',
        subscription=Subscription(
            plan=PlanType.plus, stripe_subscription_id='sub-a', cancel_at_period_end=True, current_period_end=NOW + 100
        ).model_dump(),
    )
    monkeypatch.setattr(
        users_db, 'get_existing_user_subscription_and_fields', get_existing_user_subscription_and_fields
    )
    monkeypatch.setattr(users_db, 'update_user_subscription', update_user_subscription)
    monkeypatch.setattr(users_db, 'get_existing_user_subscription', get_existing_user_subscription)
    monkeypatch.setattr(stripe_event_ledger, '_client', lambda client: store)
    lane.now = NOW
    monkeypatch.setattr(payment.time, 'time', lambda: lane.now)
    lane.live = {sid: _event(name)['data']['object'] for sid, name in [('sub-a', 'update-a'), ('sub-b', 'renew-b')]}
    lane.reads = []
    lane.listed = []
    lane.customers = {}
    lane.row = row
    lane.jobs = {}
    monkeypatch.setattr(stripe.Customer, 'retrieve', lambda cid: dict(id=cid, metadata={'uid': UID}))
    lane.receipts = {}
    monkeypatch.setenv('SUPERWALL_FIRST_REPORT_TASKS_QUEUE', 'fixture-queue')
    monkeypatch.setenv(
        'SUPERWALL_FIRST_REPORT_HANDLER_URL', 'https://billing.invalid/v2/internal/superwall/first-report'
    )
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'fixture-invoker')

    def enqueue(queue, url, task_id, payload, *, audience, schedule_at, timeout):
        assert queue == 'fixture-queue' and url == audience == 'https://billing.invalid' + stripe_handover_retry.PATH
        assert UID not in task_id and 'sub-a' not in task_id
        assert schedule_at > lane.now and timeout > 0
        lane.jobs.setdefault(task_id, payload)
        lane.receipts[payload['event']] = deepcopy(lane.event)

    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', enqueue)
    monkeypatch.setattr(
        stripe.Event, 'retrieve', lambda eid: SimpleNamespace(to_dict_recursive=lambda: deepcopy(lane.receipts[eid]))
    )

    def retry(*, auth=True):
        app = FastAPI()
        app.include_router(payment.router)
        if auth:
            app.dependency_overrides[stripe_handover_retry.verify_task] = lambda: 0
        return TestClient(app).post(stripe_handover_retry.PATH, json=next(iter(lane.jobs.values()))).status_code

    lane.retry = retry

    def subscriptions(*, customer, status, limit):
        lane.listed.append(customer)
        rows = lane.customers.get(customer, [])
        if rows is None:
            raise stripe.APIConnectionError('offline')
        return SimpleNamespace(data=rows)

    def retrieve(sid):
        lane.reads.append(sid)
        return stripe.Subscription.construct_from(deepcopy(lane.live[sid]), 'fixture')

    def send(name, *, created=NOW):
        lane.event = _event(name, created=created)
        return _post_webhook().status_code

    lane.send = send
    monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    monkeypatch.setattr(stripe.Subscription, 'list', subscriptions)
    return lane


def _assert_b(owner):
    sub = owner.row['subscription']
    assert (owner.row['stripe_customer_id'], sub['stripe_subscription_id']) == ('cus-b', 'sub-b')
    assert sub['plan'] == PlanType.unlimited_v2
    assert sub['current_period_end'] == owner.live['sub-b']['current_period_end']
    assert not sub['cancel_at_period_end']
    assert not owner.row.get(HANDOVER_FIELD)


@pytest.mark.parametrize('changed_id', [False, True])
def test_empty_search_after_real_expiry_keeps_verified_paid_access(owner, changed_id):
    # The real access reader uses UTC datetime, independently of the webhook's test clock.
    now = int(datetime.now(timezone.utc).timestamp())
    end_a, end_b = now - 600, now + 86400
    owner.now = end_a - 60
    owner.row['subscription']['current_period_end'] = end_a
    owner.event = _event('renew-b', created=owner.now)
    renewal = owner.event['data']['object']
    renewal.update(current_period_start=owner.now, current_period_end=end_b)
    owner.live['sub-b'] = deepcopy(renewal)
    assert _post_webhook().status_code == 200
    assert owner.row['stripe_customer_id'] == 'cus-a'

    owner.now = now
    assert get_user_valid_subscription(UID, provision=False).plan == PlanType.basic
    sid = 'sub-reissued' if changed_id else 'sub-b'
    if changed_id:
        owner.live['sub-b']['status'] = 'canceled'
        owner.live[sid] = dict(renewal, id=sid)
    owner.customers['cus-b'] = [dict(renewal, id=sid, current_period_end=end_b + 600)]
    owner.event = _event('delete-a', created=end_a)
    owner.event['data']['object'].update(current_period_start=end_a - 86400, current_period_end=end_a)
    assert _post_webhook().status_code == 200
    assert owner.listed == ['cus-a', 'cus-b']
    assert owner.reads == ['sub-b', sid]
    effective = get_user_valid_subscription(UID, provision=False)
    assert effective.plan == PlanType.unlimited_v2
    assert effective.current_period_end == end_b
    assert effective.stripe_subscription_id == sid and owner.row['stripe_customer_id'] == 'cus-b'


@pytest.mark.parametrize('customer', ['cus-a', 'cus-b'])
def test_incomplete_customer_checks_retry_past_search_deadline_without_extending_a_term(owner, customer):
    if customer == 'cus-b':
        assert owner.send('renew-b') == 200
        owner.live['sub-b']['status'] = 'canceled'
    before = deepcopy(owner.row)
    owner.customers[customer] = None
    assert owner.send('delete-a', created=NOW - 600) == 503
    assert owner.row == before and not owner.calls
    owner.customers[customer] = []
    assert owner.send('delete-a', created=NOW - 600) == 200
    assert owner.row['subscription']['plan'] == PlanType.basic


def test_bad_customer_list_does_not_hide_a_verified_renewal(owner):
    assert owner.send('renew-b') == 200
    owner.customers['cus-a'] = None
    owner.customers['cus-b'] = [dict(owner.live['sub-b'], id='sub-moved')]
    owner.live['sub-moved'] = dict(owner.live['sub-b'], id='sub-moved', metadata={'uid': 'someone-else'})
    assert owner.send('delete-a', created=NOW - 600) == 200
    _assert_b(owner)


@pytest.mark.parametrize('offset', [-60, 0, 60], ids=['ends-before-renewal', 'simultaneous', 'ends-after-renewal'])
@pytest.mark.parametrize('reversed_order', [False, True], ids=['renew-first', 'delete-first'])
@pytest.mark.parametrize('legacy', [False, True])
def test_two_customer_renewal_timeline(owner, monkeypatch, offset, reversed_order, legacy):
    """Signed timestamps describe the billing timeline, independent of HTTP delivery order."""
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    owner.checkout_store.rows[BINDING]['enabled'] = legacy
    end_a = NOW + offset
    owner.row['subscription']['current_period_end'] = end_a
    renew = _event('renew-b', created=NOW)
    renew['data']['object']['current_period_start'] = NOW
    renew['data']['previous_attributes'] = {'current_period_end': NOW}
    owner.live['sub-b'] = deepcopy(renew['data']['object'])
    late = _event('update-a', created=NOW - 90)
    delete = _event('delete-a', created=end_a)
    for delivery in (late, delete):
        delivery['data']['object']['current_period_end'] = end_a
    owner.now = NOW - 100
    deliveries = (delete, late, renew) if reversed_order else (renew, late, delete)
    for delivery in deliveries:
        owner.now = max(owner.now, delivery['created'])
        owner.live['sub-a'] = (delete if owner.now >= end_a else late)['data']['object']
        owner.event = delivery
        if delivery is delete and reversed_order:
            # Search is still empty. The original receipt stays retryable.
            assert _post_webhook().status_code == 503
            assert not owner.calls
            continue
        assert _post_webhook().status_code == 200
        state = deepcopy(owner.row), list(owner.calls)
        assert _post_webhook().status_code == 200
        assert (owner.row, owner.calls) == state
        if owner.now < end_a:
            assert owner.row['stripe_customer_id'] == 'cus-a'
            assert owner.row['subscription']['current_period_end'] == end_a
    owner.now += 600
    owner.event = delete
    assert _post_webhook().status_code == 200
    _assert_b(owner)
    assert owner.row['subscription']['current_period_start'] == NOW
    assert 'stripe_cancel' not in dict(owner.calls)


@pytest.mark.parametrize('ledger', [True, False])
@pytest.mark.parametrize('first_week', [True, False])
def test_renew_then_late_update_then_delete_with_empty_search(owner, monkeypatch, ledger, first_week):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', str(ledger).lower())
    monkeypatch.setattr(users_db, 'first_week_enabled', lambda: first_week)
    before = deepcopy(owner.row)
    assert owner.send('renew-b') == owner.send('renew-b') == 200
    assert owner.row['subscription'] == before['subscription'] and owner.row['stripe_customer_id'] == 'cus-a'
    assert not owner.calls
    assert owner.reads == ['sub-b']
    assert owner.row[HANDOVER_FIELD] == dict(
        bound_id='sub-a',
        bound_customer='cus-a',
        candidates=[dict(id='sub-b', customer='cus-b', created=NOW, owner=uid_digest(UID), paid_until=NOW + 86400)],
    )
    assert owner.send('update-a', created=NOW - 10) == 200
    assert owner.row['subscription']['stripe_subscription_id'] == 'sub-a'
    owner.calls.clear()
    owner.live['sub-b']['current_period_end'] += 120
    owner.live['sub-a'] = _event('delete-a')['data']['object']
    owner.now += 600
    assert owner.send('delete-a') == owner.send('delete-a') == 200
    _assert_b(owner)
    assert owner.reads.count('sub-b') == 2
    assert [name for name, _ in owner.calls] == ['conversations', 'memories', 'actions', 'credits', 'fair_use']
    if ledger:
        assert owner.send('renew-b') == 200
    assert owner.send('update-a', created=NOW - 10) == 200
    _assert_b(owner)
    assert len(owner.calls) == 5


@pytest.mark.parametrize('settling', [True, False])
def test_delete_before_renewal(owner, settling):
    assert owner.send('delete-a', created=NOW if settling else NOW - 301) == (503 if settling else 200)
    assert owner.row['subscription']['plan'] == (PlanType.plus if settling else PlanType.basic)
    assert owner.send('renew-b') == 200
    if settling:
        assert owner.row['stripe_customer_id'] == 'cus-a'
        assert owner.send('delete-a') == 200
    _assert_b(owner)


@pytest.mark.parametrize('order', ['before', 'after'])
@pytest.mark.parametrize(
    'invalid',
    [
        {'metadata': {}},
        {'metadata': {'uid': 'somebody-else'}},
        {'metadata': {'uid': UID, 'app_id': 'creator'}},
        {'customer': 'cus-changed'},
        {'id': 'sub-other'},
        {'status': 'canceled'},
        {'status': 'trialing'},
        {'status': 'past_due'},
        {'current_period_start': NOW + 1},
        {'current_period_end': NOW},
        {'current_period_end': None},
        {'items': {'data': []}},
        {'items': {'data': [{'price': {'id': 'price_unknown'}}]}},
        {'items': {'data': [{'price': {'id': 'price_basic'}}]}},
    ],
)
def test_live_proof_is_required_in_both_orders(owner, invalid, order):
    if order == 'before':
        assert owner.send('renew-b') == 200
    else:
        assert owner.send('delete-a', created=NOW - 301) == 200
    owner.live['sub-b'].update(invalid)
    assert (owner.send('delete-a', created=NOW - 301) if order == 'before' else owner.send('renew-b')) == 200
    assert owner.row['stripe_customer_id'] == 'cus-a'
    assert owner.row['subscription']['plan'] == PlanType.basic
    assert 'conversations' not in dict(owner.calls)


def test_search_cannot_rebind_a_rejected_hint_to_another_customer(owner, monkeypatch):
    assert owner.send('renew-b') == 200
    owner.live['sub-b']['customer'] = 'cus-changed'
    monkeypatch.setattr(stripe.Subscription, 'search', lambda **kw: SimpleNamespace(data=[owner.live['sub-b']]))
    assert owner.send('delete-a', created=NOW - 301) == 200
    assert owner.row['subscription']['plan'] == PlanType.basic
    assert owner.row['stripe_customer_id'] == 'cus-a'


def test_expiration_while_waiting_to_commit_never_unlocks_content(owner, monkeypatch):
    assert owner.send('renew-b') == 200
    before = deepcopy(owner.row)

    def delayed(*args, **kwargs):
        owner.now = owner.live['sub-b']['current_period_end']
        return update_user_subscription(*args, **kwargs)

    monkeypatch.setattr(users_db, 'update_user_subscription', delayed)
    assert owner.send('delete-a') == 503
    assert owner.row == before and not owner.calls
    assert owner.send('delete-a') == 200
    assert owner.row['subscription']['plan'] == PlanType.basic
    assert 'conversations' not in dict(owner.calls)


def test_disabling_opt_in_does_not_consume_a_saved_hint(owner):
    assert owner.send('renew-b') == 200
    owner.checkout_store.rows[HANDOVER]['disabled'] = True
    assert owner.send('delete-a', created=NOW - 301) == 200
    assert owner.reads == ['sub-b']
    assert owner.row['subscription']['plan'] == PlanType.basic
    assert owner.row['stripe_customer_id'] == 'cus-a'


@pytest.mark.parametrize('failure', ['timeout', 'outage'])
def test_known_candidate_read_failure_is_retryable_even_after_search_deadline(owner, monkeypatch, failure):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    assert owner.send('renew-b') == 200
    before = deepcopy(owner.row)

    def unavailable(sid):
        raise TimeoutError() if failure == 'timeout' else stripe.APIConnectionError('offline')

    with monkeypatch.context() as patch:
        patch.setattr(stripe.Subscription, 'retrieve', unavailable)
        assert owner.send('delete-a', created=NOW - 301) == 503
    assert owner.row['subscription']['plan'] == before['subscription']['plan'] and not owner.calls
    assert owner.row['subscription']['current_period_end'] == NOW + 3600
    assert len(owner.jobs) == 1
    assert owner.send('delete-a', created=NOW - 301) == 200
    _assert_b(owner)


@pytest.mark.parametrize('race', ['customer', 'checkout', 'deletion', 'hint'])
@pytest.mark.parametrize('remembering', [True, False])
def test_transaction_rechecks_binding_and_deletion_before_effects(owner, monkeypatch, race, remembering):
    if not remembering:
        assert owner.send('renew-b') == 200
    original = stripe.Subscription.retrieve

    def retrieve(sid):
        if race == 'customer':
            owner.row['stripe_customer_id'] = 'cus-new'
        elif race == 'checkout':
            owner.row['subscription']['stripe_subscription_id'] = 'sub-winner'
        elif race == 'deletion':
            owner.checkout_store.rows[ACCOUNT_DELETION_COLLECTION, UID] = {'wipe_status': 'pending'}
        else:
            owner.row[HANDOVER_FIELD] = {'id': 'sub-winner'}
        return original(sid)

    monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    assert owner.send('renew-b' if remembering else 'delete-a') == (200 if race == 'deletion' else 503)
    assert owner.row['subscription']['plan'] == PlanType.plus
    assert owner.row['stripe_customer_id'] == ('cus-new' if race == 'customer' else 'cus-a')
    assert not owner.calls


def test_renewal_arriving_during_empty_search_forces_retry(owner, monkeypatch):
    original = owner.send

    def search(**kwargs):
        with monkeypatch.context() as patch:
            patch.setattr(owner, 'event', None)
            assert original('renew-b') == 200
        return SimpleNamespace(data=[])

    monkeypatch.setattr(stripe.Subscription, 'search', search)
    assert owner.send('delete-a', created=NOW - 301) == 503
    assert not owner.calls and owner.row['stripe_customer_id'] == 'cus-a'
    assert owner.send('delete-a', created=NOW - 301) == 200
    _assert_b(owner)


@pytest.mark.parametrize('setting', ['missing', 'disabled', 'invalid', 'unselected', 'unavailable'])
def test_binding_guard_alone_still_ignores_other_active_subscription(owner, monkeypatch, setting):
    rules = owner.checkout_store.rows
    if setting == 'missing':
        del rules[HANDOVER]
    elif setting == 'disabled':
        rules[HANDOVER]['disabled'] = True
    elif setting == 'invalid':
        rules[HANDOVER]['percent'] = True
    elif setting == 'unselected':
        rules[HANDOVER]['qa_uid_sha256s'] = [uid_digest('different')]
    else:
        original = stripe_checkout.rollout

        def rollout(uid, document):
            if document == HANDOVER[1]:
                raise TimeoutError()
            return original(uid, document)

        monkeypatch.setattr(stripe_checkout, 'rollout', rollout)
    before = deepcopy(owner.row)
    assert owner.send('renew-b') == 200
    assert owner.row == before and not owner.reads and not owner.calls
    assert owner.send('delete-a', created=NOW - 301) == 200
    assert owner.row['subscription']['plan'] == PlanType.basic


@pytest.mark.parametrize('legacy', [False, True])
def test_own_switch_checks_all_known_customers_after_five_minutes(owner, legacy):
    owner.checkout_store.rows[BINDING]['enabled'] = legacy
    assert owner.send('renew-b') == 200
    owner.event = _event('renew-b', created=NOW + 1)
    owner.event['id'] = 'evt-renew-c'
    incoming = owner.event['data']['object']
    incoming.update(id='sub-c', customer='cus-c')
    owner.live['sub-c'] = deepcopy(incoming)
    assert _post_webhook().status_code == 200
    owner.live['sub-c']['status'] = 'canceled'
    owner.live['sub-b']['status'] = 'canceled'
    owner.live['sub-new'] = dict(owner.live['sub-b'], id='sub-new', status='active')
    owner.customers['cus-b'] = [owner.live['sub-new']]
    owner.now += 600
    assert owner.send('delete-a') == 200
    assert 'cus-b' in owner.listed
    assert owner.row['subscription']['stripe_subscription_id'] == 'sub-new'
    assert owner.row['stripe_customer_id'] == 'cus-b'


@pytest.mark.parametrize('legacy', [False, True])
def test_protected_retry_alone_reconciles_expired_owner_and_cannot_slide_hold(owner, monkeypatch, legacy):
    owner.checkout_store.rows[BINDING]['enabled'] = legacy
    now = int(datetime.now(timezone.utc).timestamp())
    end_a = now - 600
    owner.now = end_a - 10
    owner.row['subscription']['current_period_end'] = end_a
    owner.event = _event('renew-b', created=owner.now)
    obj = owner.event['data']['object']
    obj.update(current_period_start=owner.now, current_period_end=now + 1800)
    owner.live['sub-b'] = deepcopy(obj)
    assert _post_webhook().status_code == 200
    owner.now = now
    owner.event = _event('delete-a', created=end_a)
    owner.live['sub-a'] = owner.event['data']['object']
    owner.customers['cus-b'] = None
    original = stripe.Subscription.retrieve

    def offline(sid):
        if sid == 'sub-b':
            raise stripe.APIConnectionError('fixture')
        return original(sid)

    with monkeypatch.context() as patch:
        patch.setattr(stripe.Subscription, 'retrieve', offline)
        assert _post_webhook().status_code == 503
        effective = get_user_valid_subscription(UID, provision=False)
        assert effective.plan == PlanType.plus and effective.current_period_end == now + 1800
        assert effective.stripe_subscription_id == 'sub-a'
        owner.now += 120
        assert _post_webhook().status_code == 503
        assert len(owner.jobs) == 1 and not owner.calls
        assert owner.retry(auth=False) == 403
        assert owner.retry() == 503
        assert len(owner.jobs) == 1
        assert owner.row['subscription']['current_period_end'] == now + 1800
    owner.customers['cus-b'] = []
    assert owner.retry() == 200
    _assert_b(owner)
    assert get_user_valid_subscription(UID, provision=False).plan == PlanType.unlimited_v2
    state = deepcopy(owner.row), list(owner.calls)
    assert owner.retry() == 200
    assert (owner.row, owner.calls) == state


def test_enqueue_failure_is_replayable_and_ledger_never_acknowledges_basic(owner, monkeypatch):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    owner.customers['cus-a'] = None
    owner.live['sub-a'] = _event('delete-a')['data']['object']
    with monkeypatch.context() as patch:
        patch.setattr(cloud_tasks, 'enqueue_named_task', lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
        assert owner.send('delete-a', created=NOW - 600) == 503
        assert not owner.jobs
    assert owner.send('delete-a', created=NOW - 600) == 503
    assert len(owner.jobs) == 1 and owner.row['subscription']['plan'] == PlanType.plus
    owner.customers['cus-a'] = []
    assert owner.retry() == 200
    assert owner.row['subscription']['plan'] == PlanType.basic


@pytest.mark.parametrize('change', ['rule', 'customer', 'plan', 'renewed', 'deletion', 'owner', 'event', 'period'])
def test_retry_refuses_stale_or_ambiguous_work(owner, change):
    owner.customers['cus-a'] = None
    owner.live['sub-a'] = _event('delete-a')['data']['object']
    assert owner.send('delete-a', created=NOW - 600) == 503
    owner.customers['cus-a'] = []
    if change == 'rule':
        owner.checkout_store.rows[HANDOVER]['disabled'] = True
    elif change == 'customer':
        owner.row['stripe_customer_id'] = 'cus-new'
    elif change == 'plan':
        owner.row['subscription']['stripe_subscription_id'] = 'sub-new'
    elif change == 'renewed':
        owner.live['sub-a']['status'] = 'active'
    elif change == 'deletion':
        owner.deletion_blocked = True
    elif change == 'owner':
        owner.live['sub-a']['metadata'] = {'uid': 'other'}
    elif change == 'event':
        owner.receipts['evt-delete-a']['data']['object']['metadata'] = {}
    else:
        owner.row['subscription']['current_period_end'] += 100
    before = deepcopy(owner.row)
    assert owner.retry() == 200
    assert owner.row == before and not owner.calls and 'deletion_cancel' not in dict(owner.calls)


def test_negative_search_never_bypasses_incomplete_second_customer_list(owner):
    assert owner.send('renew-b') == 200
    owner.live['sub-b']['status'] = 'canceled'
    owner.live['sub-a'] = _event('delete-a')['data']['object']
    owner.customers['cus-b'] = None
    owner.now += 600
    assert owner.send('delete-a') == 503
    assert owner.row['subscription']['current_period_end'] == NOW + 100
    owner.customers['cus-b'] = []
    assert owner.retry() == 200
    assert owner.row['subscription']['plan'] == PlanType.basic


def test_metrics_have_closed_labels_and_count_once_per_decision(owner):
    def value(outcome):
        return REGISTRY.get_sample_value('omi_stripe_handover_total', {'source': 'webhook', 'outcome': outcome})

    before = {outcome: value(outcome) for outcome in billing_ledger.HANDOVER_OUTCOMES}
    count = REGISTRY.get_sample_value('omi_stripe_handover_seconds_count', {'source': 'webhook'})
    assert owner.send('renew-b') == 200
    assert owner.send('delete-a', created=NOW - 600) == 200
    assert {key: value(key) - old for key, old in before.items() if value(key) != old} == {
        'remembered': 1,
        'adopted': 1,
    }
    assert REGISTRY.get_sample_value('omi_stripe_handover_seconds_count', {'source': 'webhook'}) == count + 2
    with pytest.raises(ValueError):
        billing_ledger.record_handover('webhook', UID, 0)


@pytest.mark.parametrize('legacy', [False, True])
def test_disabled_does_not_queue_or_apply_handover(owner, legacy):
    owner.checkout_store.rows[BINDING]['enabled'] = legacy
    del owner.checkout_store.rows[HANDOVER]
    assert owner.send('renew-b') == 200
    assert owner.row['subscription']['stripe_subscription_id'] == ('sub-a' if legacy else 'sub-b')
    assert dict(owner.calls).get('customer') == (None if legacy else (UID, 'cus-b'))
    assert not owner.jobs and not owner.row.get(HANDOVER_FIELD)


@pytest.mark.parametrize('invalid', [{'id': 'different'}, {'deleted': True}, {'metadata': {'uid': 'another'}}])
def test_live_customer_must_agree_with_the_subscription(owner, invalid, monkeypatch):
    assert owner.send('renew-b') == 200
    monkeypatch.setattr(stripe.Customer, 'retrieve', lambda cid: {**dict(id=cid), **invalid})
    owner.customers['cus-b'] = [owner.live['sub-b']]
    assert owner.send('delete-a', created=NOW - 600) == 200
    assert owner.row['subscription']['plan'] == PlanType.basic
    assert not owner.jobs


def test_unverified_renewal_during_outage_cannot_extend_access_and_can_recover_via_task(owner, monkeypatch):
    original = owner.row['subscription']['current_period_end']
    with monkeypatch.context() as patch:
        patch.setattr(stripe.Subscription, 'retrieve', lambda sid: (_ for _ in ()).throw(TimeoutError()))
        assert owner.send('renew-b') == 503
        owner.now += 600
        assert owner.send('delete-a') == 503
        assert len(owner.jobs) == 2
        assert owner.row['subscription']['current_period_end'] == original
        assert not owner.row[HANDOVER_FIELD].get('hold')
    assert owner.retry() == 200
    _assert_b(owner)


@pytest.mark.parametrize('mode', ['unpaid', 'revoked', 'timeout', 'duplicate'])
def test_hold_requires_unrevoked_payment_and_never_moves_forward(owner, monkeypatch, mode):
    if mode == 'unpaid':
        owner.live['sub-b']['latest_invoice']['status'] = 'open'
    assert owner.send('renew-b') == 200
    if mode == 'revoked':
        owner.event = _event('renew-b', created=NOW + 10)
        owner.event.update(id='evt-delete-b', type=EVENTS[2])
        owner.event['data']['object']['status'] = 'canceled'
        assert _post_webhook().status_code == 200
    owner.now = NOW + 600
    monkeypatch.setattr(stripe.Subscription, 'retrieve', lambda sid: (_ for _ in ()).throw(TimeoutError()))
    assert owner.send('delete-a') == 503
    end = owner.row['subscription']['current_period_end']
    assert end == (NOW + 100 if mode in ('unpaid', 'revoked') else NOW + 4200)
    owner.now += 3700 if mode == 'timeout' else 120
    assert owner.send('delete-a') == 503
    assert owner.row['subscription']['current_period_end'] <= end
    assert len(owner.jobs) == 1


def test_late_update_does_not_undo_hold_or_invalidate_queued_recovery(owner, monkeypatch):
    assert owner.send('renew-b') == 200
    owner.now += 600
    owner.live['sub-a'] = _event('delete-a')['data']['object']
    with monkeypatch.context() as patch:
        patch.setattr(stripe.Subscription, 'retrieve', lambda sid: (_ for _ in ()).throw(TimeoutError()))
        assert owner.send('delete-a') == 503
        snapshot = deepcopy(owner.row)
        assert owner.send('update-a', created=NOW - 1) == 200
        assert owner.row == snapshot
    assert owner.retry() == 200
    _assert_b(owner)


def test_task_does_not_write_if_disabled_during_provider_reads(owner, monkeypatch):
    assert owner.send('renew-b') == 200
    owner.live['sub-a'] = _event('delete-a')['data']['object']
    with monkeypatch.context() as patch:
        patch.setattr(stripe.Subscription, 'retrieve', lambda sid: (_ for _ in ()).throw(TimeoutError()))
        assert owner.send('delete-a', created=NOW - 600) == 503
    before = deepcopy(owner.row)

    def disable(cid):
        owner.checkout_store.rows[HANDOVER]['disabled'] = True
        return dict(id=cid)

    monkeypatch.setattr(stripe.Customer, 'retrieve', disable)
    assert owner.retry() == 200
    assert owner.row == before and not owner.calls
