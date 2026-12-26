"""Subscriptions end with an app that is taken away, and go on, billed once, when it is back in time."""

import asyncio
import copy
import json
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
import stripe  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from google.api_core.exceptions import FailedPrecondition, NotFound  # noqa: E402
from google.cloud.firestore_v1 import DELETE_FIELD  # noqa: E402

import database.app_subscription_stops as stops_db  # noqa: E402
import database.apps as apps_db  # noqa: E402
import routers.app_subscriptions as app_subscriptions  # noqa: E402
import routers.apps as apps_routes  # noqa: E402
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


class Row(dict):
    id = property(lambda self: self['id'])


class FakeStripe:
    """Keeps state like Stripe does. ``before[name]`` runs once right before that call reads or writes."""

    def __init__(self):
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
            'cancellation_details': {'comment': None, 'feedback': None, 'reason': None},
            'current_period_end': PERIOD_END,
            'latest_invoice': {'status': invoice, 'payment_intent': {'status': 'succeeded'}},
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

    def list(self, price, limit=None):
        self._call('list')
        live = [s for s in self.subs.values() if s['status'] != 'canceled']
        return self._page([s for s in live if s['items']['data'][0]['price']['id'] == price])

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

    def modify(self, sub_id, expand=None, **params):
        self._call('modify', sub_id)
        sub = self.subs[sub_id]
        if sub['status'] == 'canceled':
            raise stripe.InvalidRequestError('A canceled subscription can only update its metadata', 'id')
        self.writes.append((sub_id, copy.deepcopy(params)))
        metadata = {**sub['metadata'], **params.pop('metadata', {})}
        sub.update(params, metadata={k: v for k, v in metadata.items() if v != ''})
        if 'cancel_at_period_end' in params:
            sub['cancel_at'] = sub['current_period_end'] if params['cancel_at_period_end'] else None
        return self._seen(sub_id, expand)

    def cancel(self, sub_id, expand=None, **params):
        self._call('cancel', sub_id)
        if self.subs[sub_id]['status'] == 'canceled':
            raise missing()
        self.writes.append((sub_id, {'ended_now': True, **params}))
        self.subs[sub_id]['status'] = 'canceled'
        return self._seen(sub_id, expand)

    def ending(self):
        return {i for i, s in self.subs.items() if s['cancel_at'] or s['status'] == 'canceled'}

    def list_links(self, active, limit=None):
        self._call('list_links')
        return self._page([link for link in self.links.values() if link['active'] == active])

    def retrieve_link(self, link_id):
        self._call('retrieve_link')
        return copy.deepcopy(self.links[link_id])

    def modify_link(self, link_id, active, metadata):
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
    monkeypatch.setattr(stripe.Price, 'list', fake.prices)
    monkeypatch.setattr(stripe.PaymentLink, 'list', fake.list_links)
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


# --- the app goes away ---


def test_a_rejected_app_stops_charging_at_the_paid_period(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_old_price', price='old')
    world.stripe.add('sub_other_app', app_id='other')
    reject(world)
    assert world.stripe.writes == []  # the reviewer never waits for Stripe
    asked_at = world.store.order()['requested_at']
    assert stops.run_due(asked_at + timedelta(minutes=1)) == {}  # a cancel request under way can finish first
    assert stops.run_due(later()) == {'recheck': 1}
    stopped = {'cancel_at_period_end': True, 'metadata': {'ended_with_app': f'{int(asked_at.timestamp())}:rejected'}}
    assert world.stripe.writes == [('sub_1', stopped), ('sub_old_price', stopped)]
    world.stripe.add('sub_open_checkout')  # opened before the first pass, paid for after it
    assert stops.run_due(later(hours=24)) == {}
    assert stops.run_due(later(hours=25)) == {'stopped': 1}
    assert world.stripe.ending() == {'sub_1', 'sub_old_price', 'sub_open_checkout'}
    assert 'next_try_at' not in world.store.order()
    assert stops.run_due(later(days=30)) == {}


def test_the_second_look_is_a_day_after_the_first_clean_pass(world):
    reject(world)
    assert stops.run_due(later(days=5)) == {'recheck': 1}  # Stripe could not be reached for five days
    assert stops.run_due(later(days=5, hours=24)) == {}
    assert stops.run_due(later(days=5, hours=26)) == {'stopped': 1}


def test_the_versioned_review_orders_the_stop_with_the_decision(world, monkeypatch):
    monkeypatch.setattr(apps_db.DatetimeWithNanoseconds, 'from_rfc3339', lambda text: int(text))
    world.app().update(status='under-review', approved=False)
    world.store.versions[('plugins_data', 'app')] = 7
    writes = []
    real = Writer.update

    def update(self, ref, data, option=None):
        writes.append((ref.id, option))
        real(self, ref, data, option)

    monkeypatch.setattr(Writer, 'update', update)
    reviewed = apps_db.apply_versioned_app_review

    class Version(int):
        def rfc3339(self):
            return str(int(self))

    original_get = Ref.get
    monkeypatch.setattr(
        Ref,
        'get',
        lambda self, *a, **k: (lambda s: (setattr(s, 'update_time', Version(s.update_time)), s)[1])(
            original_get(self, *a, **k)
        ),
    )
    assert reviewed('app', 'creator', False, '6') is None
    assert world.store.order() is None and world.app()['status'] == 'under-review'
    assert reviewed('app', 'creator', False, '7') == 'Sleep Coach'
    assert world.store.order()['reason'] == 'rejected' and world.app()['status'] == 'rejected'
    assert writes == [('app', 7)]  # both land together, and only on the version that was reviewed


def test_a_failed_payment_ends_at_once_without_a_final_bill(world):
    world.stripe.add('sub_past_due', status='past_due', invoice='open')
    world.stripe.add('sub_unpaid', status='unpaid', invoice='draft')
    reject(world)
    stops.run_due(later())
    comment = f"ended_with_app={int(world.store.order()['requested_at'].timestamp())}:rejected"
    ended = {'ended_now': True, 'invoice_now': False, 'prorate': False, 'cancellation_details': {'comment': comment}}
    assert world.stripe.writes == [('sub_past_due', ended), ('sub_unpaid', ended)]


@pytest.mark.parametrize('state', [{'status': 'active'}, {'status': 'past_due'}])
def test_a_month_paid_during_the_pass_is_kept(world, state):
    """Stripe's own retry collects the month after the list was read; the status may even lag behind the invoice."""
    world.stripe.add('sub_1', status='past_due', invoice='open')
    reject(world)
    paid = {**state, 'latest_invoice': {'status': 'paid', 'payment_intent': {'status': 'succeeded'}}}
    world.stripe.before['retrieve'] = lambda: world.sub().update(paid)
    stops.run_due(later())
    assert world.sub()['status'] != 'canceled' and world.sub()['cancel_at'] == PERIOD_END


def test_a_payment_the_bank_is_still_answering_is_waited_for(world):
    world.stripe.add('sub_1', status='past_due', invoice='open')
    world.sub()['latest_invoice']['payment_intent']['status'] = 'processing'
    reject(world)
    assert stops.run_due(later()) == {'failed': 1}
    assert world.stripe.writes == []


def test_a_month_paid_in_the_very_moment_of_the_end_calls_a_person(world, caplog):
    world.stripe.add('sub_1', status='past_due', invoice='open')
    reject(world)
    world.stripe.before['cancel'] = lambda: world.sub()['latest_invoice'].update(status='paid')
    stops.run_due(later())
    assert world.store.order()['changes'] == {'ended_now_but_paid': 1}
    assert any(r.levelname == 'ERROR' and 'needs a person: sub_1' in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize('end', [PERIOD_END - 1000, PERIOD_END + 10**7])
@pytest.mark.parametrize('status', ['active', 'past_due'])
def test_an_end_date_that_is_already_set_is_never_moved(world, end, status):
    world.stripe.add('sub_1', cancel_at=end, status=status, invoice='open')
    reject(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    approve(world)
    stops.run_due(later())
    assert world.stripe.writes == [] and world.sub()['cancel_at'] == end


def test_an_end_date_set_during_the_pass_is_not_moved_either(world):
    world.stripe.add('sub_1')
    reject(world)
    world.stripe.before['retrieve'] = lambda: world.sub().update(cancel_at=PERIOD_END - 5)
    stops.run_due(later())
    assert world.stripe.writes == []


def test_a_subscription_that_ends_during_the_pass_is_done(world):
    world.stripe.add('sub_gone')
    world.stripe.add('sub_ended', uid='other payer')
    reject(world)
    world.stripe.before['retrieve'] = lambda: world.stripe.subs.pop('sub_gone')
    world.stripe.before['modify'] = lambda: world.sub('sub_ended').update(status='canceled')
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.writes == []


def test_a_product_stripe_does_not_know_still_stops_the_labelled_payers(world):
    world.stripe.add('sub_1')
    world.stripe.unknown_product = True
    reject(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_the_price_list_finds_what_the_search_does_not_know_yet(world):
    world.stripe.add('sub_1')
    world.stripe.search_blind = True
    reject(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_the_label_finds_every_payer_of_a_product_the_app_no_longer_names(world):
    for number in range(3):
        world.stripe.add(f'sub_{number}', price='of another product')
    reject(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_0', 'sub_1', 'sub_2'}


def test_an_app_sold_by_its_link_alone_and_with_a_quote_in_its_id(world):
    world.store.docs[('plugins_data', "it's")] = {'status': 'approved', 'approved': True, 'payment_link_id': 'link'}
    world.stripe.add('sub_1', app_id="it's")
    apps_db.change_app_approval_status("it's", False)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_only_subscriptions_labelled_with_this_app_end_and_the_others_are_counted(world, caplog):
    # An owner can never end someone else's billing by naming their product.
    world.stripe.add('sub_unlabelled', app_id=None)
    world.stripe.add('sub_unlabelled_ending', app_id=None, cancel_at=PERIOD_END)
    world.stripe.add('sub_other', app_id='other')
    reject(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert world.stripe.writes == []
    assert world.store.order()['unlabelled'] == 1 and world.store.order()['outcome'] == 'stopped'
    assert any('without a label go on app_id=app count=1' in r.getMessage() for r in caplog.records)


def test_what_was_ended_and_why_stays_on_record(world, caplog):
    caplog.set_level('INFO')
    world.stripe.add('sub_1')
    world.stripe.add('sub_2', status='past_due', invoice='open')
    reject(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert world.store.order()['changes'] == {'stopped': 1, 'ended_now': 1}
    assert world.sub()['metadata']['ended_with_app'].endswith(':rejected')
    logged = [r.getMessage() for r in caplog.records]
    assert 'app subscription stopped app_id=app reason=rejected: sub_1' in logged
    assert 'app subscription ended_now app_id=app reason=rejected: sub_2' in logged


def test_rejecting_again_changes_nothing(world):
    world.stripe.add('sub_1')
    reject(world)
    first = copy.deepcopy(world.store.order())
    reject(world)
    assert world.store.order() == first


def test_an_app_rejected_before_this_existed_is_left_alone(world):
    world.app().update(status='rejected', approved=False)
    world.stripe.add('sub_1')
    reject(world)
    stops_db.order_new_link('app')
    assert world.store.order() is None and stops.run_due(later()) == {}


def test_hiding_an_app_rejected_before_this_existed_stops_nobody(world):
    world.app().update(status='rejected', approved=False)
    world.stripe.add('sub_1')
    hide(world)
    assert world.store.order() is None


def test_a_rejected_app_sent_in_again_still_stops(world):
    world.stripe.add('sub_1')
    reject(world)
    world.app().update(status='under-review')
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_a_deleted_app_stops_and_a_free_app_writes_no_order(world):
    world.stripe.add('sub_1')
    apps_db.delete_app_from_db('app', dict(world.app()))
    assert ('plugins_data', 'app') not in world.store.docs
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}
    world.store.docs[('plugins_data', 'free')] = {'uid': 'creator', 'status': 'approved', 'approved': True}
    stops_db.order_unpublished('free', world.store.docs[('plugins_data', 'free')])
    apps_db.change_app_approval_status('free', False)
    apps_db.delete_app_from_db('free', {'uid': 'creator'})
    assert world.store.order('free') is None


def test_a_record_kept_after_its_creators_account_is_gone_stops_too(world):
    """The kept record still says approved and public."""
    world.stripe.add('sub_1')
    stops_db.order_deleted('app', world.app(), firestore_client=world.store)
    stops_db.order_deleted('free', {'uid': 'creator'}, firestore_client=world.store)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'} and world.store.order('free') is None


# --- a removed app is not sold ---


def test_a_saved_payment_link_does_not_sell_a_removed_app(world):
    world.app()['payment_link_id'] = 'link_now'
    world.stripe.link('link_now')
    world.stripe.link('link_earlier_price')
    world.stripe.link('link_other_app', app_id='other')
    world.stripe.link('link_off_by_hand', active=False)
    reject(world)
    stops.run_due(later())
    assert world.stripe.on() == {'link_other_app'}
    approve(world)
    stops.run_due(later())
    assert world.stripe.on() == {'link_other_app', 'link_now'}
    world.stripe.links['link_now']['active'] = False  # by hand
    stops.run_due(later(days=2))
    assert world.stripe.on() == {'link_other_app'}


def test_links_go_off_before_the_payers_are_read(world):
    world.stripe.link('link_now')
    reject(world)
    world.stripe.before['prices'] = lambda: seen.append(world.stripe.on())
    seen = []
    stops.run_due(later())
    assert seen == [set()]


def test_a_price_edit_of_a_removed_app_does_not_put_it_on_sale(world, monkeypatch):
    reject(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    world.app().update(name='Sleep Coach', payment_link_id='link_new')
    monkeypatch.setattr(apps_utils, '_safe_build_app', lambda data: SimpleNamespace(**{'id': 'app', **data}))
    monkeypatch.setattr(apps_utils, 'get_stripe_connect_account_id', lambda uid: 'acct')
    monkeypatch.setattr(apps_utils, 'update_app_in_db', lambda fields: world.stripe.link('link_new'))
    made = SimpleNamespace(id='new', url='https://example.test')
    for name in ('create_app_monthly_recurring_price', 'create_app_payment_link'):
        monkeypatch.setattr(apps_utils.stripe, name, lambda *a: made)
    apps_utils.upsert_app_payment_link('app', True, 2, 'monthly_recurring', 'creator', previous_price=1)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.on() == set()


def test_a_price_edit_does_not_bring_a_waiting_order_forward(world):
    hide(world)
    due = world.store.order()['next_try_at']
    stops_db.order_new_link('app')
    assert world.store.order()['next_try_at'] == due


# --- hidden by its owner ---


def test_a_hidden_app_stops_after_a_week_unless_it_is_back(world):
    world.stripe.add('sub_1')
    hide(world)
    assert stops.run_due(later(days=6, hours=23)) == {}
    world.app()['private'] = False
    assert stops.run_due(later(days=7)) == {'recheck': 1}
    assert stops.run_due(later(days=9)) == {'offered_again': 1}
    assert world.stripe.writes == []
    hide(world)
    assert stops.run_due(later(days=7)) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_an_app_shown_again_that_waits_for_review_loses_nobody(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_failed', uid='other payer', status='past_due', invoice='open')
    hide(world)
    show(world, approved=False, status='under-review')
    assert stops.run_due(later(days=7)) == {'in_review': 1}
    assert world.stripe.writes == [] and 'next_try_at' not in world.store.order()
    reject(world)  # the review can still say no
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1', 'sub_failed'}


def test_an_app_hidden_while_it_is_in_review_stops_after_a_week(world):
    world.stripe.add('sub_1')
    world.app().update(approved=False, status='under-review')
    hide(world)
    assert stops.run_due(later(days=7)) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_hiding_an_app_that_is_hidden_already_writes_no_order(world):
    world.app()['private'] = True
    stops_db.order_unpublished('app', world.app())
    assert world.store.order() is None


def test_hiding_does_not_put_off_a_rejection_that_is_still_open(world):
    reject(world)
    order = copy.deepcopy(world.store.order())
    stops_db.order_unpublished('app', world.app())
    assert world.store.order() == order
    world.app().update(status='under-review')  # sent in again by its owner, and then hidden
    stops_db.order_unpublished('app', world.app())
    assert world.store.order() == order


def test_rejected_approved_hidden_and_shown_ends_with_everybody_going_on(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_2', uid='other payer')
    reject(world)
    world.stripe.refuse = {'sub_2'}
    assert stops.run_due(later()) == {'failed': 1}
    approve(world)
    hide(world)
    show(world)
    world.stripe.refuse = set()
    stops.run_due(later())
    assert world.stripe.ending() == set() and world.sub()['metadata'].get('ended_with_app') is None


def test_an_app_approved_and_hidden_at_once_stops_after_a_week(world):
    world.stripe.add('sub_1')
    reject(world)
    approve(world)
    hide(world)
    assert stops.run_due(later(days=1)) == {}
    assert stops.run_due(later(days=7)) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def _quiet_routes(world, monkeypatch):
    monkeypatch.setattr(apps_routes, 'get_available_app_by_id', lambda app_id, uid: dict(world.app()))
    for name in ('invalidate_approved_apps_cache', 'invalidate_popular_apps_cache', 'delete_app_cache_by_id'):
        monkeypatch.setattr(apps_routes, name, lambda *a: None)

    def write(fields):
        world.app().update({k: v for k, v in fields.items() if k != 'updated_at'})

    monkeypatch.setattr(apps_routes, 'update_app_in_db', write)
    monkeypatch.setattr(apps_routes, 'update_app_visibility_in_db', lambda app_id, private: write({'private': private}))
    monkeypatch.setattr(apps_routes, 'upsert_app_payment_link', lambda *a, **k: None)


def _by_switch(private):
    apps_routes.change_app_visibility('app', private, 'creator')


def _by_edit(private):
    apps_routes.update_app('app', app_data=json.dumps({'private': private}), file=None, uid='creator')


@pytest.mark.parametrize('popular', [False, True])
@pytest.mark.parametrize('change', [_by_switch, _by_edit])
def test_both_ways_to_hide_an_app_order_the_stop_and_showing_takes_it_back(world, monkeypatch, change, popular):
    _quiet_routes(world, monkeypatch)
    world.app().update(is_popular=popular, category='health', author='A', description='d', image='i', capabilities=[])
    world.stripe.add('sub_1')
    change(False)  # it is public already: nothing to order
    assert world.store.order() is None
    change(True)
    assert world.store.order()['reason'] == 'unpublished' and world.app()['private'] is True
    stops.run_due(later(days=7))
    assert world.stripe.ending() == {'sub_1'}
    change(False)
    assert world.store.order()['reoffered_at']
    stops.run_due(later())
    assert world.stripe.ending() == set()


def test_an_edit_that_says_nothing_about_visibility_orders_nothing(world, monkeypatch):
    _quiet_routes(world, monkeypatch)
    world.app().update(category='health', author='A', description='d', image='i', capabilities=[])
    apps_routes.update_app('app', app_data=json.dumps({'description': 'new'}), file=None, uid='creator')
    assert world.app()['description'] == 'new' and world.store.order() is None


# --- the app comes back ---


def test_an_app_back_before_the_period_ends_goes_on_without_a_second_bill(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_stranger', uid='other payer')
    before = copy.deepcopy(world.stripe.subs)
    reject(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert 'next_try_at' not in world.store.order()  # the stop is long done when the app comes back
    world.stripe.writes.clear()
    approve(world)
    assert stops.run_due(later()) == {'recheck': 1}
    back = {
        'metadata': {
            'ended_with_app': '',
            'went_on_with_app': str(int(world.store.order()['requested_at'].timestamp())),
        }
    }
    # The only change is the end that is taken back: no new subscription, price, period or invoice.
    assert world.stripe.writes == [
        ('sub_1', {'cancel_at_period_end': False}),
        ('sub_1', back),
        ('sub_stranger', {'cancel_at_period_end': False}),
        ('sub_stranger', back),
    ]
    for sub_id, was in before.items():
        assert {**world.sub(sub_id), 'metadata': was['metadata']} == was
    assert stops.run_due(later(days=2)) == {'offered_again': 1}
    assert len(world.stripe.writes) == 4 and world.store.order()['changes'] == {'went_on': 2}


def test_an_app_back_before_the_first_pass_stops_nobody(world):
    world.stripe.add('sub_1')
    reject(world)
    world.stripe.down = True
    assert stops.run_due(later()) == {'failed': 1}
    approve(world)
    world.stripe.down = False
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert world.stripe.writes == []


def test_a_persons_own_cancellation_is_never_taken_back(world):
    world.stripe.add('sub_own_cancel', cancel_at_period_end=True, cancel_at=PERIOD_END)
    world.stripe.add('sub_later', uid='other payer')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_own_cancel'}
    world.sub('sub_later')['cancel_at'] = PERIOD_END  # the person cancels once the app is back
    stops.run_due(later(days=2))
    assert world.stripe.ending() == {'sub_own_cancel', 'sub_later'}


@pytest.fixture
def client(world, monkeypatch):
    app = FastAPI()
    app.include_router(app_subscriptions.router)
    app.include_router(payment_routes.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: UID
    limited = []
    monkeypatch.setattr(auth, '_enforce_rate_limit', lambda uid, policy, **k: limited.append((uid, policy)))
    monkeypatch.setattr(apps_utils, 'get_user_app_subscription_customer_id', lambda *a: None)
    monkeypatch.setattr(apps_utils.stripe, 'find_app_subscription_by_metadata', lambda *a: None)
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


@pytest.mark.parametrize('ask', [_cancel, _open_app_page, _open_list])
def test_we_stopped_it_and_the_person_said_no_so_the_return_charges_nobody(world, client, ask):
    """The cancel request finds that the subscription ends already and writes nothing to Stripe."""
    world.stripe.add('sub_1')
    world.stripe.add('sub_silent', uid='other payer')
    reject(world)
    stops.run_due(later())
    before = len(world.stripe.writes)
    ask(client)
    assert len(world.stripe.writes) == before
    approve(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert world.stripe.ending() == {'sub_1'}
    assert world.store.order()['changes'] == {'went_on': 1, 'left_stopped': 1}


def test_the_no_still_counts_after_another_round(world, client):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    _cancel(client)
    for _ in range(2):
        approve(world)
        reject(world)
        stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_a_no_from_an_earlier_round_does_not_end_a_later_purchase(world, client):
    world.stripe.add('sub_1')
    world.store.docs[('users', UID)]['app_subscription_asked_at'] = {'app': datetime.now(timezone.utc) - DAY}
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == set()


def test_a_cancel_request_during_the_return_wins(world, client):
    """It reads "already ending" and so writes nothing, just before our change lets the subscription go on."""
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.before['modify'] = lambda: _cancel(client)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}
    stops.run_due(later(days=2))
    assert world.stripe.ending() == {'sub_1'}


def test_a_cancel_request_during_the_stop_is_not_taken_for_ours(world, client):
    world.stripe.add('sub_1')
    reject(world)
    world.stripe.before['modify'] = lambda: _cancel(client)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_a_return_that_died_half_way_is_finished_and_never_against_a_no(world, client):
    world.stripe.add('sub_1')
    world.stripe.add('sub_2', uid='other payer')
    reject(world)
    stops.run_due(later())
    approve(world)
    for sub_id in ('sub_1', 'sub_2'):  # both go on, and the process died before the mark was taken off
        world.sub(sub_id).update(cancel_at=None, cancel_at_period_end=False)
    apps_db.record_app_subscription_ask(UID, 'app')
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}
    assert 'ended_with_app' not in world.sub('sub_2')['metadata']


@pytest.mark.parametrize(
    'change',
    [
        lambda world: world.sub()['metadata'].pop('uid'),
        lambda world: world.sub()['metadata'].update(ended_with_app='1x:rejected'),
        lambda world: world.sub()['metadata'].pop('ended_with_app'),  # what Support does for a person who wrote
        lambda world: world.sub()['cancellation_details'].update(comment='asked support to cancel'),
        lambda world: world.sub()['cancellation_details'].update(feedback='too_expensive'),
        lambda world: world.sub().update(cancel_at_period_end=False),  # an end date somebody else set
        lambda world: world.store.docs.pop(('users', UID)),
    ],
)
def test_whoever_cannot_be_told_apart_from_a_no_stays_stopped(world, change):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    change(world)
    approve(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_a_cancel_request_that_cannot_be_recorded_is_refused(world, client, monkeypatch):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())

    def down(*args):
        raise RuntimeError('Firestore is down')

    monkeypatch.setattr(apps_utils, 'record_app_subscription_ask', down)
    monkeypatch.setattr(stops, 'record_app_subscription_ask', down)
    assert client.delete('/v1/apps/app/subscription').status_code == 500
    assert client.get('/v1/app-subscriptions').status_code == 500


def test_a_record_that_cannot_be_read_takes_nothing_back(world, monkeypatch):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)

    def down(*args):
        raise RuntimeError('Firestore is down')

    monkeypatch.setattr(stops, 'asked_about_app_subscription', down)
    assert stops.run_due(later()) == {'failed': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_a_cancel_request_without_a_user_record_still_works(world, client):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    world.store.docs.pop(('users', UID))
    monkey = pytest.MonkeyPatch()
    monkey.setattr(payment_routes.apps_db, 'get_paid_app_subscription_ids', lambda *a: [])
    _cancel(client)
    monkey.undo()


def test_seeing_the_list_after_everything_ended_is_no_answer(world, client):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    world.sub()['status'] = 'canceled'
    assert client.get('/v1/app-subscriptions').json() == {'subscriptions': []}
    assert world.store.docs[('users', UID)] == {}


def test_looking_at_an_app_that_was_never_away_records_nothing(world, client):
    world.stripe.add('sub_1')
    _open_app_page(client)
    client.get('/v1/app-subscriptions')
    assert world.store.docs[('users', UID)] == {}


def test_nobody_runs_two_subscriptions_after_the_return(world):
    world.store.docs[('users', 'double')] = {}
    world.stripe.add('sub_old')
    world.stripe.add('sub_double_1', uid='double', current_period_end=PERIOD_END + 1)
    world.stripe.add('sub_double_2', uid='double', current_period_end=PERIOD_END + 2)
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.add('sub_new')  # the same person bought again before the pass
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_old', 'sub_double_1'}


def test_a_person_who_ended_one_of_two_gets_none_back(world):
    world.stripe.add('sub_own_cancel', cancel_at=PERIOD_END, cancel_at_period_end=True)
    world.stripe.add('sub_ours')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_own_cancel', 'sub_ours'}


def test_an_earlier_subscription_that_ended_long_ago_is_no_obstacle(world):
    world.stripe.add('sub_years_ago', status='canceled')
    world.stripe.add('sub_ours')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.sub('sub_ours')['cancel_at'] is None


def test_a_subscription_somebody_else_just_let_go_on_is_left_alone(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    writes = len(world.stripe.writes)

    def went_on():
        world.sub().update(cancel_at=None, cancel_at_period_end=False)
        world.sub()['metadata'].pop('ended_with_app')

    world.stripe.before['retrieve'] = went_on
    assert stops.run_due(later()) == {'recheck': 1}
    assert len(world.stripe.writes) == writes


def test_what_has_ended_stays_ended(world):
    world.stripe.add('sub_failed_payment', status='past_due', invoice='open')
    world.stripe.add('sub_period_over', uid='other payer')
    world.stripe.add('sub_failed_since', uid='creator')
    world.store.docs[('users', 'creator')] = {}
    reject(world)
    stops.run_due(later())
    world.sub('sub_period_over')['status'] = 'canceled'
    world.sub('sub_failed_since')['status'] = 'past_due'
    world.stripe.writes.clear()
    approve(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.writes == []


def test_a_period_that_ends_during_the_return_closes_the_order_cleanly(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.before['modify'] = lambda: world.sub().update(status='canceled')
    assert stops.run_due(later()) == {'recheck': 1}
    assert stops.run_due(later(days=2)) == {'offered_again': 1}
    assert world.sub()['status'] == 'canceled'


def test_a_refused_return_is_retried(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.refuse = {'sub_1'}
    assert stops.run_due(later()) == {'failed': 1}
    world.stripe.refuse = set()
    assert stops.run_due(later(minutes=6)) == {'recheck': 1}
    assert world.stripe.ending() == set()


def test_an_edit_under_review_after_the_return_stops_nobody(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    world.app().update(status='under-review', approved=False)
    assert stops.run_due(later(days=2)) == {'in_review': 1}
    assert world.stripe.ending() == set()


def test_a_second_rejection_covers_those_taken_back_and_the_new_buyers(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    world.stripe.add('sub_after', uid='other payer')
    reject(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1', 'sub_after'}
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == set()


def test_approving_an_app_that_stays_hidden_takes_nothing_back(world):
    world.stripe.add('sub_1')
    reject(world)
    world.app()['private'] = True
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_an_app_that_is_still_away_gets_nothing_back(world):
    reject(world)
    apps_db.order_subscriptions_back('app', world.app())
    world.app().update(approved=True, private=True)
    apps_db.order_subscriptions_back('app', world.app())
    assert world.store.order()['reoffered_at'] is None


# --- one process, retries, time ---


def test_two_processes_at_the_same_moment_do_the_work_once(world, monkeypatch):
    world.stripe.add('sub_1', status='past_due', invoice='open')
    world.stripe.add('sub_2', uid='other payer')
    reject(world)
    real, second = stops_db.due_orders, []

    def both_read_first(now):
        orders = real(now)
        monkeypatch.setattr(stops_db, 'due_orders', lambda _: copy.deepcopy(orders))
        second.append(stops.run_due(now))
        return orders

    monkeypatch.setattr(stops_db, 'due_orders', both_read_first)
    assert stops.run_due(later()) == {}
    assert second == [{'recheck': 1}]
    assert [sub_id for sub_id, _ in world.stripe.writes] == ['sub_1', 'sub_2']
    assert world.store.order()['last_error'] is None


def test_an_order_is_kept_from_the_others_while_it_is_carried_out(world):
    world.stripe.add('sub_1')
    reject(world)
    now, inside = later(), []
    world.stripe.before['prices'] = lambda: inside.append(stops.run_due(now + timedelta(minutes=5)))
    stops.run_due(now)
    assert inside == [{}]


def test_an_order_left_by_a_process_that_died_is_taken_up_again(world):
    world.stripe.add('sub_1')
    reject(world)
    assert stops_db.claim(stops_db.due_orders(later())[0], later())
    assert stops.run_due(later(minutes=9)) == {}
    assert stops.run_due(later(minutes=10)) == {'recheck': 1}


def test_a_newer_decision_stops_the_pass_that_is_running(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_2', uid='other payer')
    reject(world)
    world.stripe.before['modify'] = lambda: approve(world)
    assert stops.run_due(later()) == {'replaced': 1}
    assert world.stripe.ending() == {'sub_1'}  # its call was already on the way
    assert world.store.order()['reoffered_at'] and world.store.order()['next_try_at']
    stops.run_due(later())
    assert world.stripe.ending() == set()


@pytest.mark.parametrize('write', [stops_db.finish, lambda order, fields, now: stops_db.try_again(order, fields)])
def test_a_pass_never_writes_over_a_newer_order(world, monkeypatch, write):
    reject(world)
    running = {**world.store.order(), 'app_id': 'app'}
    approve(world)
    newer = copy.deepcopy(world.store.order())
    write(running, {'next_try_at': later(days=9)}, later())
    assert world.store.order() == newer
    # The same, when the newer order lands between the read and the write.
    running = {**world.store.order(), 'app_id': 'app'}
    real = Ref.update

    def update(self, data, option=None):
        monkeypatch.setattr(Ref, 'update', real)
        approve(world)
        real(self, data, option)

    monkeypatch.setattr(Ref, 'update', update)
    write(running, {'next_try_at': later(days=9)}, later())
    assert world.store.order()['next_try_at'] < later()


def test_a_long_pass_gives_its_thread_back_and_goes_on_later(world, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(stops.time, 'monotonic', lambda: clock[0])
    for number in range(3):
        world.stripe.add(f'sub_{number}')
    world.store.docs[('plugins_data', 'second')] = {**world.app()}
    reject(world)
    apps_db.change_app_approval_status('second', False)
    real = world.stripe.modify

    def slow(sub_id, **params):
        clock[0] += stops.PASS_SECONDS
        return real(sub_id, **params)

    monkeypatch.setattr(stripe.Subscription, 'modify', slow)
    assert stops.run_due(later()) == {'out_of_time': 1}
    assert len(world.stripe.ending()) == 1 and world.store.order()['changes'] == {'stopped': 1}
    assert world.store.order()['attempts'] == 0
    for _ in range(4):
        stops.run_due(later())
    assert len(world.stripe.ending()) == 3 and world.store.order()['changes'] == {'stopped': 3}


def test_a_slow_read_never_keeps_a_pass_from_getting_anywhere(world, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(stops.time, 'monotonic', lambda: clock[0])
    world.stripe.add('sub_1')
    world.stripe.add('sub_2')
    reject(world)
    for ending in (1, 2):
        world.stripe.before['prices'] = lambda: clock.__setitem__(0, clock[0] + 2 * stops.PASS_SECONDS)
        stops.run_due(later())
        assert len(world.stripe.ending()) == ending


def test_stripe_down_is_retried_with_growing_pauses_and_visible(world, monkeypatch, caplog):
    counted = []
    monkeypatch.setattr(stops, 'record_fallback', lambda **fields: counted.append(fields['component']))
    world.stripe.add('sub_1')
    reject(world)
    world.stripe.down = True
    now, pauses = later(), []
    for _ in range(9):
        assert stops.run_due(now) == {'failed': 1}
        pauses.append((world.store.order()['next_try_at'] - now) / timedelta(minutes=1))
        assert stops.run_due(now) == {}  # not before the pause is over
        now = world.store.order()['next_try_at']
    assert pauses == [5, 10, 20, 40, 80, 160, 320, 360, 360]
    assert world.store.order()['last_error'] == 'APIConnectionError'
    assert any(r.levelname == 'ERROR' and 'app subscription stop failed' in r.message for r in caplog.records)
    assert counted == ['app_subscription_stop'] * 9
    world.stripe.down = False
    assert stops.run_due(now) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}
    assert world.store.order()['last_error'] is None and world.store.order()['attempts'] == 0


def test_a_missing_stripe_key_is_an_error_not_a_quiet_pass(world, monkeypatch, caplog):
    monkeypatch.setattr(stripe_utils.stripe, 'api_key', None)
    assert stops.run_due(later()) == {}  # nothing is due: nothing to complain about
    reject(world)
    assert stops.run_due(later()) == {'failed': 1}
    assert world.store.order()['last_error'] == 'AuthenticationError'
    assert any(r.levelname == 'ERROR' for r in caplog.records)


def test_one_refused_subscription_keeps_the_order_open_and_the_others_end(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_2')
    world.stripe.refuse = {'sub_1'}
    reject(world)
    assert stops.run_due(later(days=2)) == {'failed': 1}
    assert world.stripe.ending() == {'sub_2'} and world.store.order()['changes'] == {'stopped': 1}
    world.stripe.refuse = set()
    assert stops.run_due(later(days=3)) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1', 'sub_2'} and world.store.order()['changes'] == {'stopped': 2}


@pytest.mark.parametrize('status', ['active', 'past_due'])
def test_an_answer_that_does_not_confirm_the_end_counts_as_failed(world, monkeypatch, status):
    world.stripe.add('sub_1', status=status, invoice='open')
    reject(world)
    unchanged = copy.deepcopy(world.sub())
    monkeypatch.setattr(stripe.Subscription, 'modify', lambda *a, **k: unchanged)
    monkeypatch.setattr(stripe.Subscription, 'cancel', lambda *a, **k: unchanged)
    assert stops.run_due(later()) == {'failed': 1}


def test_an_answer_that_does_not_confirm_the_return_counts_as_failed(world, monkeypatch):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    unchanged = copy.deepcopy(world.sub())
    monkeypatch.setattr(stripe.Subscription, 'modify', lambda *a, **k: unchanged)
    assert stops.run_due(later()) == {'failed': 1}


def test_a_failure_that_cannot_be_recorded_does_not_hold_up_the_other_apps(world, monkeypatch):
    world.store.docs[('plugins_data', 'second')] = {**world.app(), 'payment_product_id': None, 'payment_link_id': 'l'}
    world.stripe.add('sub_1', app_id='second')
    reject(world)
    apps_db.change_app_approval_status('second', False)
    world.stripe.before['prices'] = lambda: (_ for _ in ()).throw(RuntimeError('odd'))
    real = stops_db.try_again
    monkeypatch.setattr(
        stops_db,
        'try_again',
        lambda order, fields: (
            (_ for _ in ()).throw(RuntimeError()) if order['app_id'] == 'app' else real(order, fields)
        ),
    )
    assert stops.run_due(later()) == {'failed': 1, 'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_the_timer_outlives_a_failed_pass(monkeypatch):
    passes = []

    async def run_blocking(executor, work, now):
        assert work is stops.run_due
        passes.append(now)
        if len(passes) == 3:
            raise asyncio.CancelledError
        raise RuntimeError('no thread')

    monkeypatch.setattr(stops, 'run_blocking', run_blocking)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(stops.run_forever(0))
    assert len(passes) == 3


# --- the list a payer sees ---


def test_a_payer_sees_a_subscription_of_a_rejected_and_of_a_deleted_app(world, client):
    world.stripe.add('sub_1')
    world.stripe.add('sub_twice', cancel_at=PERIOD_END + 50, cancel_at_period_end=True)
    world.stripe.add('sub_gone', app_id='gone', status='past_due')
    world.sub('sub_gone')['items']['data'][0]['quantity'] = 3
    world.stripe.add('sub_ended', app_id='ended', status='canceled')
    world.stripe.add('sub_stranger', uid='someone else')
    world.stripe.add('sub_plan', app_id=None)
    world.app().update(status='rejected', approved=False)
    rows = client.get('/v1/app-subscriptions').json()['subscriptions']
    assert [(r['app_id'], r['name'], r['amount'], r['ends'], r['current_period_end']) for r in rows] == [
        ('app', 'Sleep Coach', 200, False, PERIOD_END + 50),
        ('gone', 'Sleep Coach', 300, False, PERIOD_END),
    ]
    assert client.limited == [(UID, 'payments:app_subscriptions')]


def test_an_end_date_of_its_own_shows_as_ending_on_that_day(world, client):
    world.stripe.add('sub_1', cancel_at=PERIOD_END - 1000)
    row = client.get('/v1/app-subscriptions').json()['subscriptions'][0]
    assert row['ends'] is True and row['current_period_end'] == PERIOD_END - 1000


def test_a_payer_without_a_label_in_stripe_is_found_by_the_receipt(world, client):
    world.stripe.add('sub_1', uid=None)
    world.stripe.add('sub_not_theirs', uid='someone else')
    world.stripe.add('sub_of_another_app', app_id='other', uid=None)
    receipts = ['sub_1', 'sub_not_theirs', 'sub_of_another_app', 'sub_unknown_to_stripe', None]
    world.store.docs[('users', UID)]['paid_app_subscription_ids'] = {'app': receipts}
    rows = client.get('/v1/app-subscriptions').json()['subscriptions']
    assert [(r['app_id'], r['amount']) for r in rows] == [('app', 100)]


def test_the_list_shows_the_state_after_it_recorded_the_visit(world, client):
    """The app returns while the list is read: the person sees that the subscription goes on."""
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    world.stripe.before['retrieve'] = lambda: world.sub().update(cancel_at=None, cancel_at_period_end=False)
    assert client.get('/v1/app-subscriptions').json()['subscriptions'][0]['ends'] is False


def test_a_failed_read_or_a_missing_key_is_never_an_empty_list(world, client, monkeypatch):
    world.stripe.down = True
    assert client.get('/v1/app-subscriptions').status_code == 503
    world.stripe.down = False
    monkeypatch.setattr(stripe_utils.stripe, 'api_key', None)
    assert client.get('/v1/app-subscriptions').status_code == 503
