"""Synthetic Stripe and Cloud Tasks providers for the real webhook, retry route and Firestore transaction."""

from copy import deepcopy
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
import stripe

from config.refactor_modes import uid_digest
from database import stripe_event_ledger, users as users_db
from database.users import (
    get_existing_user_subscription,
    get_existing_user_subscription_and_fields,
    update_user_subscription,
)
from models.users import PlanType, Subscription
from routers import payment
from utils import cloud_tasks, stripe_handover_retry
from tests.unit.test_subscription_ingestion_characterization import EVENTS, NOW, _post_webhook, event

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
    if incoming:
        result['data']['object']['latest_invoice'].update(
            subscription='sub-b',
            customer='cus-b',
            currency='jpy',
            amount_paid=2999,
            amount_remaining=0,
            paid=True,
            charge={
                'id': 'ch-test',
                'customer': 'cus-b',
                'paid': True,
                'currency': 'jpy',
                'amount_captured': 2999,
                'invoice': 'in-fixture',
                'captured': True,
                'refunded': False,
                'disputed': False,
                'amount_refunded': 0,
            },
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
    lane.read_timeout = False
    lane.listed = []
    lane.customers = {}
    lane.row = row
    lane.jobs = {}
    lane.checks = {}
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
        if task_id.startswith('stripe-hold-'):
            assert schedule_at >= payload['due']
            lane.checks.setdefault(task_id, payload)
            return
        lane.jobs.setdefault(task_id, payload)
        lane.receipts[payload['event']] = deepcopy(lane.event)

    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', enqueue)
    monkeypatch.setattr(
        stripe.Event, 'retrieve', lambda eid: SimpleNamespace(to_dict_recursive=lambda: deepcopy(lane.receipts[eid]))
    )

    def retry(*, auth=True, check=None):
        app = FastAPI()
        app.include_router(payment.router)
        if auth:
            app.dependency_overrides[stripe_handover_retry.verify_task] = lambda: 0
        return (
            TestClient(app).post(stripe_handover_retry.PATH, json=check or next(iter(lane.jobs.values()))).status_code
        )

    lane.retry = retry

    def subscriptions(*, customer, status, limit):
        lane.listed.append(customer)
        rows = lane.customers.get(customer, [])
        if rows is None:
            raise stripe.APIConnectionError('offline')
        return SimpleNamespace(data=rows)

    def retrieve(sid):
        lane.reads.append(sid)
        if lane.read_timeout:
            raise TimeoutError()
        return stripe.Subscription.construct_from(deepcopy(lane.live[sid]), 'fixture')

    def send(name, *, created=NOW):
        lane.event = _event(name, created=created)
        return _post_webhook().status_code

    lane.send = send
    monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    monkeypatch.setattr(stripe.Subscription, 'list', subscriptions)
    return lane
