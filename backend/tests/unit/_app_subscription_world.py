"""Fake Stripe and Firestore for the tests about subscriptions of an app that is taken away."""

import copy
import os
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import fakeredis  # noqa: E402
import pytest  # noqa: E402
import stripe  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from google.api_core.exceptions import FailedPrecondition, NotFound  # noqa: E402
from google.cloud.firestore_v1 import DELETE_FIELD  # noqa: E402

import database.app_subscription_stops as stops_db  # noqa: E402
import database.apps as apps_db  # noqa: E402
import database.redis_db as redis_db  # noqa: E402
import routers.app_subscriptions as app_subscriptions  # noqa: E402
import routers.payment as payment_routes  # noqa: E402
import utils.app_subscription_stops as stops  # noqa: E402
import utils.apps as apps_utils  # noqa: E402
import utils.stripe as stripe_utils  # noqa: E402
from utils.other import endpoints as auth  # noqa: E402

DAY = timedelta(days=1)
UID = 'payer'
PERIOD_END = 1900000000


class Snapshot:
    def __init__(self, ref, data, update_time):
        self.id, self._data, self.exists, self.update_time = ref.id, copy.deepcopy(data), data is not None, update_time

    def to_dict(self):
        return copy.deepcopy(self._data)


class Ref:
    def __init__(self, store, collection, doc_id):
        self.store, self.key, self.id = store, (collection, doc_id), doc_id

    def get(self, field_paths=None, transaction=None):
        assert not (transaction and transaction.wrote), 'read after write'
        return Snapshot(self, self.store.docs.get(self.key), self.store.versions[self.key])

    def set(self, data):
        self.store.docs[self.key] = copy.deepcopy(data)
        self.store.versions[self.key] += 1

    def check(self, option):
        if self.key not in self.store.docs:
            raise NotFound('missing')
        if option is not None and option != self.store.versions[self.key]:
            raise FailedPrecondition('changed')

    def update(self, data, option=None):
        self.check(option)
        doc = self.store.docs[self.key]
        for field, value in copy.deepcopy(data).items():
            *parents, name = field.split('.')
            target = doc
            for parent in parents:
                target = target.setdefault(parent, {})
            if value is DELETE_FIELD:
                target.pop(name, None)
            else:
                target[name] = value
        self.store.versions[self.key] += 1

    def delete(self):
        self.store.docs.pop(self.key, None)


class Query:
    def __init__(self, store, collection):
        self.store, self.name, self.filters, self.order, self.most = store, collection, [], None, None

    def document(self, doc_id):
        assert doc_id, 'the real library would make up an id'
        return Ref(self.store, self.name, doc_id)

    def where(self, filter):
        assert filter.op_string == '<='
        self.filters.append((filter.field_path, filter.value))
        return self

    def order_by(self, field):
        self.order = field
        return self

    def limit(self, most):
        self.most = most
        return self

    def stream(self):
        rows = [Ref(self.store, *key).get() for key in list(self.store.docs) if key[0] == self.name]
        for field, value in self.filters:
            rows = [r for r in rows if r.to_dict().get(field) is not None and r.to_dict()[field] <= value]
        return iter(sorted((r for r in rows), key=lambda r: r.to_dict()[self.order])[: self.most])


class Writer:
    """A batch or a transaction: writes land together, or not at all when a condition fails."""

    def __init__(self, store):
        self.store, self.writes, self.checks, self.wrote = store, [], [], False

    def _add(self, *write):
        self.wrote = True
        self.writes.append(write)

    def set(self, ref, data):
        self._add(ref.set, data)

    def update(self, ref, data, option=None):
        self.checks.append((ref, option))
        self._add(ref.update, data)

    def delete(self, ref):
        self._add(ref.delete)

    def commit(self):
        for ref, option in self.checks:
            ref.check(option)
        for write, *args in self.writes:
            write(*args)


class Store:
    def __init__(self):
        self.docs, self.versions = {}, defaultdict(lambda: 1)

    def collection(self, name):
        return Query(self, name)

    def batch(self):
        return Writer(self)

    transaction = batch

    def write_option(self, last_update_time=None):
        return last_update_time

    def order(self, app_id='app'):
        return self.docs.get((stops_db.COLLECTION, app_id))


def missing(what='subscription'):
    return stripe.InvalidRequestError(f'No such {what}', 'id', code='resource_missing', http_status=404)


def paid(**charge):
    """A collected invoice."""
    return {
        'status': 'paid',
        'attempted': True,
        'payment_intent': {'status': 'succeeded'},
        'charge': {'amount_refunded': 0, 'disputed': False, **charge},
    }


class Row(dict):
    id = property(lambda self: self['id'])

    def to_dict(self):
        return dict(self)


class FakeStripe:
    """Keeps state like Stripe does. ``before[name]`` runs once right before that call reads or writes."""

    def __init__(self):
        self.updates = []
        self.subs, self.links, self.writes, self.before = {}, {}, [], {}
        self.down, self.refuse, self.unknown_product, self.search_blind = False, set(), False, False

    def add(self, sub_id, app_id='app', uid=UID, status='active', price='price', invoice='paid', **extra):
        labels = {'app_id': app_id, 'uid': uid}
        self.subs[sub_id] = {
            'id': sub_id,
            'status': status,
            'customer': 'customer_' + sub_id,
            'metadata': {k: v for k, v in labels.items() if v},
            'cancel_at_period_end': False,
            'cancel_at': None,
            'canceled_at': None,
            'cancellation_details': {'comment': None, 'feedback': None, 'reason': None},
            'current_period_end': PERIOD_END,
            'latest_invoice': {**paid(), 'status': invoice},
            'earlier_invoices': [],
            'items': {
                'data': [
                    {
                        'quantity': 1,
                        'price': {
                            'id': price,
                            'product': 'product',
                            'unit_amount': 100,
                            'currency': 'usd',
                            'recurring': {'interval': 'month'},
                        },
                    }
                ]
            },
            **extra,
        }

    def link(self, link_id, app_id='app', active=True):
        self.links[link_id] = {'id': link_id, 'active': active, 'metadata': {'app_id': app_id}}

    def on(self):
        return {i for i, link in self.links.items() if link['active']}

    def _call(self, name, sub_id=None):
        if self.down or sub_id in self.refuse:
            raise stripe.APIConnectionError('down')
        if name in self.before:
            self.before.pop(name)()

    def _page(self, rows):
        rows = [Row(copy.deepcopy(row)) for row in rows]
        return SimpleNamespace(data=rows[:1], auto_paging_iter=lambda: iter(rows))

    def search(self, query, limit=None):
        self._call('search')
        rows = list(self.subs.values())
        for clause in query.split(' AND '):
            field, value = clause.split(':', 1)
            assert value[0] == value[-1] == "'" and "'" not in value[1:-1].replace("\\'", ''), 'the query is broken'
            wanted = value[1:-1].replace("\\'", "'")
            rows = [s for s in rows if s['metadata'].get(field.split("'")[1]) == wanted]
        return self._page([] if self.search_blind else rows)

    def list(self, price=None, customer=None, limit=None, status=None):
        self._call('list')
        rows = [
            s for s in self.subs.values() if status == 'all' or s['status'] == (status or s['status']) != 'canceled'
        ]
        rows = [s for s in rows if price in (None, s['items']['data'][0]['price']['id'])]
        return self._page([s for s in rows if customer in (None, s.get('customer'))])

    def prices(self, product, limit=None):
        self._call('prices')
        if self.unknown_product:
            raise missing('product')
        return self._page([{'id': 'price'}, {'id': 'old'}])

    def _seen(self, sub_id, expand):
        seen = copy.deepcopy(self.subs[sub_id])
        if not any(field.startswith('latest_invoice') for field in expand or []):
            seen['latest_invoice'] = 'in_id_only'
        return seen

    def retrieve(self, sub_id, expand=None):
        self._call('retrieve', sub_id)
        if sub_id not in self.subs:
            raise missing()
        return self._seen(sub_id, expand)

    def events(self, type, created, limit):
        assert type == 'customer.subscription.updated'
        self._call('events')
        return self._page([event for event in self.updates if event['created'] == created])

    def modify(self, sub_id, expand=None, idempotency_key=None, **params):
        self._call('modify', sub_id)
        sub = self.subs[sub_id]
        if sub['status'] == 'canceled':
            raise stripe.InvalidRequestError('A canceled subscription can only update its metadata', 'id')
        self.writes.append((sub_id, copy.deepcopy(params)))
        was_ending = sub['cancel_at_period_end']
        metadata = {**sub['metadata'], **params.pop('metadata', {})}
        sub.update(params, metadata={k: v for k, v in metadata.items() if v != ''})
        if 'cancel_at_period_end' in params:
            sub['cancel_at'] = sub['current_period_end'] if params['cancel_at_period_end'] else None
        created = int(time.time()) + len(self.updates)
        sub['canceled_at'] = created if sub['cancel_at'] else None
        previous = {'cancel_at_period_end': was_ending} if was_ending != sub['cancel_at_period_end'] else {}
        self.updates.append(
            {
                'created': created,
                'request': {'idempotency_key': idempotency_key},
                'data': {'object': copy.deepcopy(sub), 'previous_attributes': previous},
            }
        )
        return self._seen(sub_id, expand)

    def cancel(self, sub_id, expand=None, **params):
        self._call('cancel', sub_id)
        if self.subs[sub_id]['status'] == 'canceled':
            raise missing()
        self.writes.append((sub_id, {'ended_now': True, **params}))
        self.subs[sub_id]['status'] = 'canceled'
        return self._seen(sub_id, expand)

    def invoices(self, subscription, limit=None, expand=None):
        self._call('invoices', subscription)
        sub = self.subs[subscription]
        rows = copy.deepcopy([i for i in (sub['latest_invoice'], *sub['earlier_invoices']) if i])
        if 'data.charge' not in (expand or []):
            rows = [{**row, 'charge': 'only_its_id'} for row in rows]
        return self._page(rows)

    def ending(self):
        return {i for i, s in self.subs.items() if s['cancel_at'] or s['status'] == 'canceled'}

    def list_links(self, active, limit=None):
        self._call('list_links')
        return self._page([link for link in self.links.values() if link['active'] == active])

    def retrieve_link(self, link_id):
        self._call('retrieve_link')
        if link_id not in self.links:
            raise missing('payment link')
        return copy.deepcopy(self.links[link_id])

    def modify_link(self, link_id, active, metadata):
        self._call('modify_link', link_id)
        labels = {**self.links[link_id]['metadata'], **metadata}
        self.links[link_id].update(active=active, metadata={k: v for k, v in labels.items() if v != ''})


@pytest.fixture
def world(monkeypatch):
    store, fake = Store(), FakeStripe()
    for module in (stops_db, apps_db):
        monkeypatch.setattr(module, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(apps_db, 'transactional', lambda fn: lambda tx: (fn(tx), tx.commit())[0])
    monkeypatch.setattr(apps_db, 'is_creator_deletion_blocked_for_write', lambda *a, **k: False)
    for module in (apps_db, stops, app_subscriptions, apps_utils):
        monkeypatch.setattr(module, 'get_app_by_id_db', lambda app_id: store.docs.get(('plugins_data', app_id)))
    monkeypatch.setattr(stripe_utils.stripe, 'api_key', 'sk_test_x')
    for name in ('search', 'list', 'retrieve', 'modify', 'cancel'):
        monkeypatch.setattr(stripe.Subscription, name, getattr(fake, name))
    for resource, listing in (
        (stripe.Invoice, fake.invoices),
        (stripe.Event, fake.events),
        (stripe.Price, fake.prices),
        (stripe.PaymentLink, fake.list_links),
    ):
        monkeypatch.setattr(resource, 'list', listing)
    monkeypatch.setattr(stripe.PaymentLink, 'retrieve', fake.retrieve_link)
    monkeypatch.setattr(stripe.PaymentLink, 'modify', fake.modify_link)
    monkeypatch.setattr(stripe.Product, 'retrieve', lambda product: {'name': 'Sleep Coach Monthly Plan'})
    store.docs[('users', UID)] = {}
    store.docs[('users', 'other payer')] = {}
    store.docs[('plugins_data', 'app')] = {
        'id': 'app',
        'uid': 'creator',
        'name': 'Sleep Coach',
        'approved': True,
        'status': 'approved',
        'private': False,
        'payment_product_id': 'product',
    }
    return SimpleNamespace(
        store=store,
        stripe=fake,
        app=lambda: store.docs[('plugins_data', 'app')],
        sub=lambda sub_id='sub_1': fake.subs[sub_id],
    )


def later(**delta):
    """After the short wait of an order."""
    return datetime.now(timezone.utc) + stops_db.SETTLE + timedelta(seconds=1, **delta)


def lose_answer(world, monkeypatch, name):
    """Stripe carries the next such call out, but its answer never arrives."""
    real, calls = getattr(world.stripe, name), []

    def call(*args, **kwargs):
        answer = real(*args, **kwargs)
        calls.append(1)
        if len(calls) == 1:
            raise stripe.APIConnectionError('no answer')
        return answer

    monkeypatch.setattr(stripe.Subscription, name, call)


def reject(world):
    assert apps_db.change_app_approval_status('app', False)


def approve(world):
    assert apps_db.change_app_approval_status('app', True)


def hide(world):
    stops_db.order_unpublished('app', world.app())
    world.app()['private'] = True


def show(world, **changes):
    before = dict(world.app())
    world.app().update(private=False, **changes)
    apps_db.order_subscriptions_back('app', before)


@pytest.fixture
def client(world, monkeypatch):
    app = FastAPI()
    app.include_router(app_subscriptions.router)
    app.include_router(payment_routes.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: UID
    limited = []
    monkeypatch.setattr(auth, '_enforce_rate_limit', lambda uid, policy, **k: limited.append((uid, policy)))
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeStrictRedis())
    test_client = TestClient(app, raise_server_exceptions=False)
    test_client.limited = limited
    return test_client


def _cancel(client):
    answer = client.delete('/v1/apps/app/subscription')
    assert answer.status_code == 200 and answer.json()['cancel_at_period_end'] is True


def _open_app_page(client):
    assert client.get('/v1/apps/app/subscription').status_code == 200


def _open_list(client):
    assert client.get('/v1/app-subscriptions').json()['subscriptions'][0]['ends'] is True
