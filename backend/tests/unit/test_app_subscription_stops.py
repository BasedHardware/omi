"""Subscriptions end with an app that is taken away, and go on, billed once, when it is back in time."""

import copy
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
import stripe  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from google.cloud.firestore_v1 import DELETE_FIELD  # noqa: E402

import database.app_subscription_stops as stops_db  # noqa: E402
import database.apps as apps_db  # noqa: E402
import routers.app_subscriptions as app_subscriptions  # noqa: E402
import utils.app_subscription_stops as stops  # noqa: E402
import utils.stripe as stripe_utils  # noqa: E402
from utils.other import endpoints as auth  # noqa: E402

DAY = timedelta(days=1)
UID = 'payer'
STOPPED = {'cancel_at_period_end': True, 'metadata': {stops.STOP_MARK: '1'}}
GOES_ON = {'cancel_at_period_end': False, 'metadata': {stops.STOP_MARK: ''}}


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
        return Snapshot(self, self.store.docs.get(self.key), self.store.version)

    def set(self, data):
        self.store.docs[self.key] = copy.deepcopy(data)
        self.store.version += 1

    def update(self, data, option=None):
        merged = {**self.store.docs[self.key], **data}
        self.store.docs[self.key] = {k: v for k, v in merged.items() if v is not DELETE_FIELD}
        self.store.version += 1

    def delete(self):
        self.store.docs.pop(self.key, None)


class Writer:
    """A batch or a transaction: writes land together, or not at all when the commit fails."""

    def __init__(self, store):
        self.store, self.writes, self.wrote = store, [], False

    def _add(self, *write):
        self.wrote = True
        self.writes.append(write)

    def set(self, ref, data):
        self._add(ref.set, data)

    def update(self, ref, data, option=None):
        self._add(ref.update, data)

    def delete(self, ref):
        self._add(ref.delete)

    def commit(self):
        if self.store.commit_error:
            raise self.store.commit_error
        for write, *args in self.writes:
            write(*args)


class Store:
    def __init__(self):
        self.docs, self.version, self.commit_error = {}, 1, None

    def collection(self, name):
        return SimpleNamespace(document=lambda doc_id: Ref(self, name, doc_id))

    def batch(self):
        return Writer(self)

    transaction = batch

    def write_option(self, last_update_time=None):
        return last_update_time

    def order(self, app_id='app'):
        return self.docs.get((stops_db.COLLECTION, app_id))


class FakeStripe:
    def __init__(self):
        self.subs, self.down, self.refuse, self.writes = {}, False, set(), []

    def add(self, sub_id, app_id='app', uid=UID, status='active', created=None, price='price', **extra):
        self.subs[sub_id] = {
            'id': sub_id,
            'status': status,
            'created': int((created or datetime.now(timezone.utc)).timestamp()) - 5,
            'customer': 'customer_' + sub_id,
            'metadata': {'app_id': app_id, 'uid': uid} if app_id else {},
            'cancel_at_period_end': False,
            'current_period_end': 1900000000,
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

    def _page(self, rows):
        if self.down:
            raise stripe.APIConnectionError('down')
        return SimpleNamespace(auto_paging_iter=lambda: iter(copy.deepcopy(rows)))

    def search(self, query, limit=None):
        field, value = query.split(':', 1)
        name = field.split("'")[1]
        return self._page([s for s in self.subs.values() if s['metadata'].get(name) == value.strip("'")])

    def list(self, price, limit=None):
        live = [s for s in self.subs.values() if s['status'] != 'canceled']
        return self._page([s for s in live if s['items']['data'][0]['price']['id'] == price])

    def modify(self, sub_id, **params):
        if self.down or sub_id in self.refuse:
            raise stripe.APIConnectionError('down')
        self.writes.append((sub_id, copy.deepcopy(params)))
        metadata = {**self.subs[sub_id]['metadata'], **params.pop('metadata', {})}
        self.subs[sub_id].update(params, metadata={k: v for k, v in metadata.items() if v})
        return copy.deepcopy(self.subs[sub_id])

    def cancel(self, sub_id, **params):
        self.writes.append((sub_id, {'ended_now': True, **params}))
        self.subs[sub_id]['status'] = 'canceled'
        return copy.deepcopy(self.subs[sub_id])

    def ending(self):
        return {i for i, s in self.subs.items() if s['cancel_at_period_end'] or s['status'] == 'canceled'}


@pytest.fixture
def world(monkeypatch):
    store, fake = Store(), FakeStripe()
    for module in (stops_db, apps_db):
        monkeypatch.setattr(module, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(apps_db, 'transactional', lambda fn: lambda tx: (fn(tx), tx.commit())[0])
    monkeypatch.setattr(apps_db, 'is_creator_deletion_blocked_for_write', lambda *a, **k: False)
    monkeypatch.setattr(
        stops_db,
        'due_orders',
        lambda now, limit=50: [
            {**copy.deepcopy(d), 'app_id': key[1]}
            for key, d in store.docs.items()
            if key[0] == stops_db.COLLECTION and d.get('next_try_at') and d['next_try_at'] <= now
        ],
    )
    monkeypatch.setattr(apps_db, 'get_app_by_id_db', lambda app_id: store.docs.get(('plugins_data', app_id)))
    monkeypatch.setattr(stops, 'get_app_by_id_db', lambda app_id: store.docs.get(('plugins_data', app_id)))
    monkeypatch.setattr(app_subscriptions, 'get_app_by_id_db', lambda app_id: store.docs.get(('plugins_data', app_id)))
    monkeypatch.setattr(stripe_utils.stripe, 'api_key', 'sk_test_x')
    for name in ('search', 'list', 'modify', 'cancel'):
        monkeypatch.setattr(stripe.Subscription, name, getattr(fake, name))
    monkeypatch.setattr(stripe.Price, 'list', lambda product, limit=None: fake._page([{'id': 'price'}, {'id': 'old'}]))
    monkeypatch.setattr(stripe.Product, 'retrieve', lambda product: {'name': 'Sleep Coach Monthly Plan'})
    store.docs[('plugins_data', 'app')] = {
        'uid': 'creator',
        'name': 'Sleep Coach',
        'approved': True,
        'status': 'approved',
        'private': False,
        'payment_product_id': 'product',
    }
    return SimpleNamespace(store=store, stripe=fake, app=lambda: store.docs[('plugins_data', 'app')])


def later(**delta):
    return datetime.now(timezone.utc) + timedelta(seconds=1, **delta)


def test_a_rejected_app_stops_charging_at_the_paid_period(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_old_price', price='old')
    world.stripe.add('sub_other_app', app_id='other')
    assert apps_db.change_app_approval_status('app', False)
    assert world.stripe.writes == []  # the reviewer never waits for Stripe
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.writes == [
        ('sub_1', STOPPED),
        ('sub_old_price', STOPPED),
    ]
    world.stripe.add('sub_open_checkout')  # its first payment landed after the first pass
    assert stops.run_due(later(days=1)) == {'stopped': 1}
    assert world.stripe.ending() == {'sub_1', 'sub_old_price', 'sub_open_checkout'}
    assert 'next_try_at' not in world.store.order()
    assert stops.run_due(later(days=30)) == {}


def test_the_versioned_review_orders_the_stop_with_the_decision(world, monkeypatch):
    version = apps_db.DatetimeWithNanoseconds.from_rfc3339('2026-12-01T00:00:00.5Z').rfc3339()
    monkeypatch.setattr(world.store, 'version', apps_db.DatetimeWithNanoseconds.from_rfc3339(version))
    world.app().update(status='under-review', approved=False)
    monkeypatch.setattr(Ref, 'update', lambda self, data, option=None: self.store.docs[self.key].update(data))
    monkeypatch.setattr(Ref, 'set', lambda self, data: self.store.docs.__setitem__(self.key, data))
    world.store.commit_error = apps_db.FailedPrecondition('changed')
    assert apps_db.apply_versioned_app_review('app', 'creator', False, version) is None
    assert world.store.order() is None and world.app()['status'] == 'under-review'
    world.store.commit_error = None
    assert apps_db.apply_versioned_app_review('app', 'creator', False, version) == 'Sleep Coach'
    assert world.store.order()['reason'] == 'rejected'


def test_a_failed_payment_ends_at_once_without_a_final_bill(world):
    world.stripe.add('sub_1', status='past_due')
    apps_db.change_app_approval_status('app', False)
    stops.run_due(later())
    assert world.stripe.writes == [('sub_1', {'ended_now': True, 'invoice_now': False, 'prorate': False})]


def test_rejecting_again_changes_nothing(world):
    world.stripe.add('sub_1')
    apps_db.change_app_approval_status('app', False)
    first = world.store.order()
    apps_db.change_app_approval_status('app', False)
    assert world.store.order() == first
    stops.run_due(later())
    stops.run_due(later(days=1))
    assert len(world.stripe.writes) == 1


def test_an_app_rejected_before_this_existed_is_left_alone(world):
    world.app().update(status='rejected', approved=False)
    world.stripe.add('sub_1')
    apps_db.change_app_approval_status('app', False)
    assert world.store.order() is None and stops.run_due(later()) == {}


def test_an_app_back_before_the_period_ends_goes_on_without_a_second_bill(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_stranger', uid='other payer')
    apps_db.change_app_approval_status('app', False)
    stops.run_due(later())
    stops.run_due(later(days=1))
    assert 'next_try_at' not in world.store.order()  # the stop is long done when the app comes back
    world.stripe.writes.clear()
    apps_db.change_app_approval_status('app', True)
    assert stops.run_due(later()) == {'recheck': 1}
    # The only change is the end that is taken back: no new subscription, price, period or invoice.
    assert world.stripe.writes == [('sub_1', GOES_ON), ('sub_stranger', GOES_ON)]
    assert stops.run_due(later(days=1)) == {'offered_again': 1}
    assert len(world.stripe.writes) == 2 and world.stripe.ending() == set()


def test_an_app_back_before_the_first_pass_stops_nobody(world):
    world.stripe.add('sub_1')
    apps_db.change_app_approval_status('app', False)
    world.stripe.down = True
    assert stops.run_due(later()) == {'failed': 1}
    apps_db.change_app_approval_status('app', True)
    world.stripe.down = False
    stops.run_due(later())
    stops.run_due(later(days=1))
    assert world.stripe.writes == []


def test_a_persons_own_cancellation_is_never_taken_back(world):
    world.stripe.add('sub_own_cancel', cancel_at_period_end=True)
    world.stripe.add('sub_later', uid='other payer')
    apps_db.change_app_approval_status('app', False)
    stops.run_due(later())
    apps_db.change_app_approval_status('app', True)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_own_cancel'}
    world.stripe.subs['sub_later']['cancel_at_period_end'] = True  # the person cancels once the app is back
    stops.run_due(later(days=1))
    assert world.stripe.ending() == {'sub_own_cancel', 'sub_later'}


def test_nobody_runs_two_subscriptions_after_the_return(world):
    world.stripe.add('sub_old')
    world.stripe.add('sub_double_1', uid='double', current_period_end=1900000001)
    world.stripe.add('sub_double_2', uid='double', current_period_end=1900000002)
    apps_db.change_app_approval_status('app', False)
    stops.run_due(later())
    apps_db.change_app_approval_status('app', True)
    world.stripe.add('sub_new')  # the same person bought again before the pass
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_old', 'sub_double_1'}


def test_what_has_ended_stays_ended(world):
    world.stripe.add('sub_failed_payment', status='past_due')
    world.stripe.add('sub_period_over', uid='other payer')
    apps_db.change_app_approval_status('app', False)
    stops.run_due(later())
    world.stripe.subs['sub_period_over']['status'] = 'canceled'
    world.stripe.writes.clear()
    apps_db.change_app_approval_status('app', True)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.writes == []


def test_a_refused_return_is_retried(world):
    world.stripe.add('sub_1')
    apps_db.change_app_approval_status('app', False)
    stops.run_due(later())
    apps_db.change_app_approval_status('app', True)
    world.stripe.refuse = {'sub_1'}
    assert stops.run_due(later()) == {'failed': 1}
    world.stripe.refuse = set()
    assert stops.run_due(later(minutes=6)) == {'recheck': 1}
    assert world.stripe.ending() == set()


def test_a_stop_pass_still_running_at_the_return_cannot_close_the_order(world):
    world.stripe.add('sub_1')
    apps_db.change_app_approval_status('app', False)
    running = {**world.store.order(), 'app_id': 'app'}
    apps_db.change_app_approval_status('app', True)
    stops_db.finish(running, 'stopped', later())
    assert world.store.order()['next_try_at']


def test_an_edit_under_review_after_the_return_stops_nobody(world):
    world.stripe.add('sub_1')
    apps_db.change_app_approval_status('app', False)
    stops.run_due(later())
    apps_db.change_app_approval_status('app', True)
    stops.run_due(later())
    world.app().update(status='under-review', approved=False)
    assert stops.run_due(later(days=1)) == {'not_offered': 1}
    assert world.stripe.ending() == set()


def test_a_second_rejection_after_an_approval_covers_the_new_buyers(world):
    apps_db.change_app_approval_status('app', False)
    apps_db.change_app_approval_status('app', True)
    world.stripe.add('sub_after')
    apps_db.change_app_approval_status('app', False)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_after'}


def test_stripe_down_is_retried_and_visible(world, caplog):
    world.stripe.add('sub_1')
    apps_db.change_app_approval_status('app', False)
    world.stripe.down = True
    assert stops.run_due(later()) == {'failed': 1}
    order = world.store.order()
    assert order['attempts'] == 1 and order['last_error'] == 'APIConnectionError'
    assert any(r.levelname == 'ERROR' and 'app subscription stop failed' in r.message for r in caplog.records)
    assert stops.run_due(later()) == {}  # not before the pause is over
    assert stops.run_due(later(minutes=6)) == {'failed': 1}
    world.stripe.down = False
    assert stops.run_due(later(minutes=30)) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'} and world.store.order()['last_error'] is None


def test_one_refused_subscription_keeps_the_order_open_and_the_others_end(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_2')
    world.stripe.refuse = {'sub_1'}
    apps_db.change_app_approval_status('app', False)
    assert stops.run_due(later(days=2)) == {'failed': 1}
    assert world.stripe.ending() == {'sub_2'} and world.store.order()['next_try_at']
    world.stripe.refuse = set()
    assert stops.run_due(later(days=3)) == {'stopped': 1}
    assert world.stripe.ending() == {'sub_1', 'sub_2'}


def test_only_subscriptions_labelled_with_this_app_end(world):
    # An owner can never end someone else's billing by naming their product.
    world.stripe.add('sub_plan', app_id=None)
    world.stripe.add('sub_other', app_id='other')
    apps_db.change_app_approval_status('app', False)
    stops.run_due(later(days=1))
    assert world.stripe.writes == []


def test_a_deleted_app_stops_and_a_free_app_writes_no_order(world):
    world.stripe.add('sub_1')
    apps_db.delete_app_from_db('app', dict(world.app()))
    assert ('plugins_data', 'app') not in world.store.docs
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}
    world.store.docs[('plugins_data', 'free')] = {'uid': 'creator', 'status': 'approved', 'approved': True}
    apps_db.change_app_approval_status('free', False)
    apps_db.delete_app_from_db('free', {'uid': 'creator'})
    assert world.store.order('free') is None


def test_an_app_that_goes_with_its_creators_account_stops(world):
    world.stripe.add('sub_1')
    stops_db.order_deleted('app', world.app(), firestore_client=world.store)
    stops_db.order_deleted('free', {'uid': 'creator'}, firestore_client=world.store)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'} and world.store.order('free') is None


def test_a_hidden_app_stops_after_a_week_unless_it_is_back(world):
    world.stripe.add('sub_1')
    stops_db.order_unpublished('app', world.app())
    world.app()['private'] = True
    assert stops.run_due(later(days=6)) == {}
    world.app()['private'] = False
    assert stops.run_due(later(days=7)) == {'recheck': 1}
    assert stops.run_due(later(days=8)) == {'offered_again': 1}
    assert world.stripe.writes == []
    stops_db.order_unpublished('app', world.app())
    world.app()['private'] = True
    assert stops.run_due(later(days=7)) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_an_owner_who_shows_the_app_again_gets_the_subscriptions_back(world):
    world.stripe.add('sub_1')
    stops_db.order_unpublished('app', world.app())
    world.app()['private'] = True
    stops.run_due(later(days=7))
    before = {**world.app(), 'private': True}
    apps_db.order_subscriptions_back('app', before)  # still hidden: nothing is taken back
    assert not world.store.order()['reoffered_at']
    world.app()['private'] = False
    apps_db.order_subscriptions_back('app', before)
    stops.run_due(later())
    assert world.stripe.ending() == set()


def test_approving_an_app_that_stays_hidden_takes_nothing_back(world):
    world.stripe.add('sub_1')
    apps_db.change_app_approval_status('app', False)
    world.app()['private'] = True
    apps_db.change_app_approval_status('app', True)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_hiding_a_rejected_app_does_not_delay_its_stop(world):
    apps_db.change_app_approval_status('app', False)
    order = world.store.order()
    stops_db.order_unpublished('app', world.app())
    assert world.store.order() == order


@pytest.fixture
def client(world):
    app = FastAPI()
    app.include_router(app_subscriptions.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: UID
    return TestClient(app)


def test_a_payer_sees_a_subscription_of_a_rejected_and_of_a_deleted_app(world, client):
    world.stripe.add('sub_1')
    world.stripe.add('sub_twice', cancel_at_period_end=True)
    world.stripe.add('sub_gone', app_id='gone', status='past_due')
    world.stripe.add('sub_ended', app_id='ended', status='canceled')
    world.stripe.add('sub_stranger', uid='someone else')
    world.app().update(status='rejected', approved=False)
    rows = client.get('/v1/app-subscriptions').json()['subscriptions']
    assert [(r['app_id'], r['name'], r['amount'], r['ends']) for r in rows] == [
        ('app', 'Sleep Coach', 200, False),
        ('gone', 'Sleep Coach', 100, False),
    ]


def test_a_failed_read_is_never_an_empty_list(world, client):
    world.stripe.down = True
    assert client.get('/v1/app-subscriptions').status_code == 503
