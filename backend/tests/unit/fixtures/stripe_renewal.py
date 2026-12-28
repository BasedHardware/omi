"""Synthetic, signed renewal deliveries and strict in-memory storage shared by HTTP and worker exercises."""

import asyncio
import hashlib
import hmac
import json
import time
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import stripe

from config import stripe_renewal as policy
from database import stripe_checkout, stripe_renewal as receipts, users
from routers import payment
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import stripe_renewal as renewal, subscription

UID, SID, CUSTOMER, PRICE = 'fixture-owner', 'sub_fixture', 'cus_fixture', 'price_fixture'
END = int(time.time()) - 5
MONTH = 30 * 86400
USER = ('users', UID)
SWITCH = ('ops_kill_switches', policy.SWITCH)
PROOF = (receipts.COLLECTION, policy.digest(SID))
WAKE = '/v2/internal/stripe/renewal'
SECRET = 'synthetic-test-only'


def live(start=END - MONTH, duration=MONTH):
    number = str(start)
    price = dict(id=PRICE, recurring={'interval': 'month'})
    charge = dict(
        id='ch_' + number,
        invoice='in_' + number,
        customer=CUSTOMER,
        status='succeeded',
        paid=True,
        captured=True,
        amount_captured=100,
        refunded=False,
        amount_refunded=0,
        disputed=False,
    )
    line = dict(
        price=price,
        amount=100,
        subscription=SID,
        type='subscription',
        proration=False,
        period=dict(start=start, end=start + duration),
    )
    invoice = dict(
        id=charge['invoice'],
        customer=CUSTOMER,
        subscription=SID,
        billing_reason='subscription_cycle',
        subscription_details=dict(metadata=dict(uid=UID)),
        collection_method='charge_automatically',
        status='paid',
        paid=True,
        paid_out_of_band=False,
        amount_paid=100,
        amount_due=100,
        amount_remaining=0,
        post_payment_credit_notes_amount=0,
        lines=dict(has_more=False, data=[line]),
        charge=charge,
    )
    return dict(
        id=SID,
        customer=CUSTOMER,
        status='active',
        metadata=dict(uid=UID),
        cancel_at_period_end=False,
        collection_method='charge_automatically',
        current_period_start=start,
        current_period_end=start + duration,
        items=dict(has_more=False, data=[dict(price=price, quantity=1)]),
        latest_invoice=invoice,
    )


def invoice(sub):
    result = deepcopy(sub['latest_invoice'])
    result['charge'] = result['charge']['id']
    return result


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv('STRIPE_RENEWAL_TASKS_QUEUE', 'synthetic')
    monkeypatch.setenv('STRIPE_RENEWAL_TASKS_HANDLER_URL', 'https://example.invalid' + WAKE)
    monkeypatch.setenv('STRIPE_PLUS_MONTHLY_PRICE_ID', PRICE)
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'false')
    monkeypatch.setenv('BILLING_RENEWAL_OBSERVATIONS_ENABLED', 'false')
    row = dict(
        plan='plus',
        status='active',
        stripe_subscription_id=SID,
        current_period_start=END - MONTH,
        current_period_end=END,
        cancel_at_period_end=False,
    )
    db = StrictFirestore(
        {USER: dict(stripe_customer_id=CUSTOMER, subscription=row), SWITCH: dict(enabled=True, percent=100)},
        require_begun=True,
    )
    e = SimpleNamespace(
        now=END - 10, db=db, user=db.rows[USER], tasks={}, enqueue_delay=0, provider=Mock(return_value=live())
    )
    clock = SimpleNamespace(time=lambda: e.now)
    monkeypatch.setattr(renewal, 'time', clock)
    monkeypatch.setattr(receipts, 'time', clock)
    for module in (stripe_checkout, receipts):
        monkeypatch.setattr(module, 'get_data_plane_firestore_client', lambda: db)
    monkeypatch.setattr(users, 'db', db)
    monkeypatch.setattr(users, 'lever_enabled', lambda *a: False)
    monkeypatch.setattr(receipts, 'writing', lambda *a: nullcontext())
    monkeypatch.setattr(renewal, '_retrieve', e.provider)
    monkeypatch.setattr(payment.stripe_utils, 'endpoint_secret', SECRET)
    monkeypatch.setattr(payment.superwall_revenue, 'wants', lambda event: False)
    monkeypatch.setattr(payment.auto_monthly_runner, 'rule_active', lambda: False)
    monkeypatch.setattr(
        subscription,
        '_find_active_paid_subscription_for_customer',
        lambda *a: pytest.fail('customer search during renewal check'),
    )
    monkeypatch.setattr(stripe.Subscription, 'retrieve', lambda *a, **kw: pytest.fail('unexpected second read'))

    def schedule(queue, url, name, payload, *, audience, schedule_at, timeout):
        assert queue == 'synthetic' and audience == url and timeout == 1
        assert not any(value in name for value in (UID, SID, CUSTOMER))
        created = name not in e.tasks
        e.tasks.setdefault(name, (schedule_at, payload))
        e.now += e.enqueue_delay
        return created

    monkeypatch.setattr(renewal.cloud_tasks, 'enqueue_named_task', schedule)
    return e


def post_event(client, kind, obj, *, signed=True):
    timestamp = int(time.time())
    raw = json.dumps(dict(type=kind, id='evt_fixture', created=timestamp, data=dict(object=obj)))
    signature = (
        hmac.new(SECRET.encode(), f'{timestamp}.{raw}'.encode(), hashlib.sha256).hexdigest() if signed else 'bad'
    )
    return client.post('/v1/stripe/webhook', content=raw, headers={'stripe-signature': f't={timestamp},v1={signature}'})


def enroll(e):
    asyncio.run(renewal.invoice_subscription(invoice(live()), SID))
    assert PROOF in e.db.rows
    e.provider.reset_mock()
    e.provider.side_effect = stripe.APIConnectionError('sensitive')
    e.now = END


def wake(e, offset=0):
    e.now = END + offset
    return asyncio.run(renewal.reconcile(UID, SID, END, due=e.now))


def effective():
    return users.get_user_valid_subscription(UID, provision=False)
