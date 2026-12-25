"""A first card purchase reaches the plan on app open when its webhook is late, lost or overtaken.

The guard, the fenced plan write, the app-open repair and the webhook handler are real. Stripe, Firestore and Redis
are in memory.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from itertools import permutations
import time
from types import SimpleNamespace

from google.cloud import firestore
import pytest
import stripe

from config.plan_catalog import RECOGNIZED_STRIPE_PRICE_PLAN_TYPES
from database import checkout_intents, fsr_read_cache, stripe_checkout, users as users_db
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION
from database.firestore_read_scope import request_read_budget
from models.users import PlanType
from routers import payment
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from utils import billing_reads, checkout_guard, stripe_uid_heal, subscription
from utils.observability import billing_webhook
from utils.other.list_budget import ListReadBudget

UID = 'fixture-user'
USER = ('users', UID)
PRICE = next(k for k, v in RECOGNIZED_STRIPE_PRICE_PLAN_TYPES.items() if v == PlanType.unlimited_v2)
START = int(time.time()) - 60
END = START + 30 * 86400


class Died(BaseException):
    """The worker stopped. Not an Exception, so no handler can turn it into a result."""


def _obj(kind, data):
    return kind.construct_from(deepcopy(data), 'fixture')


def _elsewhere(step):
    """Another worker runs this step to its end."""
    with ThreadPoolExecutor(max_workers=1) as worker:
        worker.submit(step).result()


class World:
    def __init__(self):
        self.rows = StrictFirestore({USER: {'subscription': {'plan': 'basic', 'status': 'active'}}})
        self.rows.project, self.rows._database = 'demo', 'test'
        self.keys, self.now = {}, 0
        self.sessions, self.sub, self.charge = {}, None, None
        self.events, self.reads, self.outage = [], [], None
        self.before_write = self.before_recheck = None
        self.searchable = False
        self.boundaries, self.die_at = 0, None
        self.trial = False

    @property
    def user(self):
        return self.rows.rows[USER]

    @property
    def plan(self):
        return self.user['subscription']['plan']

    def boundary(self):
        self.boundaries += 1
        if self.boundaries == self.die_at:
            raise Died

    # Stripe
    def create_session(self, idempotency_key, **params):
        sid = f'cs_{len(self.sessions) + 1}'
        self.sessions[sid] = dict(
            id=sid,
            object='checkout.session',
            status='open',
            payment_status='unpaid',
            mode=params['mode'],
            client_reference_id=params['client_reference_id'],
            metadata=params['metadata'],
            customer=params.get('customer'),
            subscription=None,
            invoice=None,
            url='https://checkout.stripe.test',
            expires_at=int(time.time()) + 86400,
        )
        return _obj(stripe.checkout.Session, self.sessions[sid])

    def _invoice(self):
        paid = 0 if self.trial else 2999
        return dict(
            id='in_1',
            object='invoice',
            status='paid',
            total=paid,
            amount_paid=paid,
            subscription='sub_1',
            charge=deepcopy(self.charge),
        )

    def read_session(self, sid, expand=None):
        self.read(f'session:{sid}')
        data = deepcopy(self.sessions[sid])
        if data['subscription']:
            assert expand == ['invoice.charge', 'subscription.latest_invoice.charge']
            data['invoice'] = self._invoice()
            data['subscription'] = {**deepcopy(self.sub), 'latest_invoice': self._invoice()}
        return _obj(stripe.checkout.Session, data)

    def read_subscription(self, sid, expand=None):
        self.read(f'subscription:{sid}')
        if self.before_recheck:
            step, self.before_recheck = self.before_recheck, None
            step()
        invoice = {'latest_invoice': self._invoice()} if expand == ['latest_invoice.charge'] else {}
        return _obj(stripe.Subscription, {**self.sub, **invoice})

    def list_subscriptions(self, customer, status, limit):
        self.read('list')
        live = self.sub and self.sub['customer'] == customer and status in ('all', self.sub['status'])
        return SimpleNamespace(data=[_obj(stripe.Subscription, self.sub)] if live else [])

    def search_subscriptions(self, **_):
        self.read('search')
        return SimpleNamespace(data=[_obj(stripe.Subscription, self.sub)] if self.searchable else [])

    def read(self, name):
        self.boundary()
        if self.outage:
            raise self.outage
        self.reads.append(name)

    # Redis
    def set(self, key, value, nx=False, ex=None):
        self.boundary()
        if nx and self.keys.get(key, 0) > self.now:
            return None
        self.keys[key] = self.now + ex
        return True

    # People and Stripe act
    def checkout(self, customer=None):
        params = dict(
            mode='subscription',
            client_reference_id=UID,
            line_items=[{'price': PRICE, 'quantity': 1}],
            metadata={'uid': UID},
            subscription_data={'metadata': {'uid': UID}},
            **({'customer': customer} if customer else {}),
        )
        return checkout_guard.create(UID, params).id

    def happened(self, kind, obj, **previous):
        self.events.append(
            dict(
                id=f'evt_{len(self.events)}',
                type=kind,
                created=START - 600,
                data=dict(object=deepcopy(obj), **previous),
            )
        )

    def pay(self, sid='cs_1'):
        session = self.sessions[sid]
        self.charge = None if self.trial else dict(id='ch_1', amount_refunded=0, disputed=False)
        self.sub = dict(
            id='sub_1',
            object='subscription',
            status='trialing' if self.trial else 'active',
            customer=session['customer'] or 'cus_buyer',
            metadata={'uid': UID},
            created=START,
            items={'data': [{'price': {'id': PRICE, 'currency': 'usd', 'unit_amount': 2999}}]},
            current_period_start=START,
            current_period_end=END,
            trial_start=START if self.trial else None,
            trial_end=END if self.trial else None,
            cancel_at_period_end=False,
            latest_invoice='in_1',
        )
        session.update(
            status='complete',
            payment_status='no_payment_required' if self.trial else 'paid',
            customer=self.sub['customer'],
            subscription='sub_1',
            invoice='in_1',
        )
        self.happened('customer.subscription.created', self.sub)
        self.happened('checkout.session.completed', session)

    def cancel(self):
        if self.sub and self.sub['status'] != 'canceled':
            self.sub.update(status='canceled', canceled_at=int(time.time()), ended_at=int(time.time()))
            self.happened('customer.subscription.deleted', self.sub)

    def refund(self):
        if self.charge and not self.charge['amount_refunded']:
            self.charge['amount_refunded'] = 2999
            self.happened('charge.refunded', dict(self.charge, invoice='in_1'))

    def webhook(self):
        while self.events:
            asyncio.run(payment._handle_stripe_event(_obj(stripe.Event, self.events[0])))
            self.events.pop(0)

    def open(self):
        self.now += 61
        return self.open_again()

    def open_again(self):
        async def screen():
            token = request_read_budget.set(ListReadBudget(deadline_monotonic=time.monotonic() + 20))
            try:
                stored = users_db.get_user_subscription(UID)
                await subscription.reconcile_basic_plan_with_stripe(UID, stored)
                request_read_budget.get().check()  # the rest of the screen still has its time
            finally:
                request_read_budget.reset(token)

        asyncio.run(screen())
        return self.plan


@pytest.fixture(params=[True, False], ids=['binding', 'no-binding'])
def world(request, monkeypatch):
    world = World()
    world.rows.rows['ops_kill_switches', 'stripe_binding_guard'] = {'enabled': request.param, 'percent': 100}
    for module in (users_db, checkout_intents, stripe_checkout):
        for getter in ('get_firestore_client', 'get_data_plane_firestore_client'):
            monkeypatch.setattr(module, getter, lambda: world.rows, raising=False)
    monkeypatch.delenv(stripe_uid_heal.GUARD, raising=False)

    transact = users_db.run_transactional

    def commit(client, body, **kwargs):
        world.boundary()
        if world.before_write:
            hook, world.before_write = world.before_write, None
            _elsewhere(hook)
        result = transact(client, body, **kwargs)
        world.boundary()
        return result

    def update(document, patch):
        world.boundary()
        row = world.rows.rows[document.path]
        for key, value in patch.items():
            gone = value.values if isinstance(value, firestore.ArrayRemove) else None
            row[key] = value if gone is None else [kept for kept in row.get(key) or [] if kept not in gone]
        world.boundary()

    async def run_blocking(executor, function, *args, **kwargs):
        return function(*args, **kwargs)

    async def nothing(*args, **kwargs):
        return None

    def refuse(*args, **kwargs):
        pytest.fail('the repair must only read Stripe')

    for resource, verbs in {
        stripe.checkout.Session: dict(create=world.create_session, retrieve=world.read_session, expire=refuse),
        stripe.Subscription: dict(
            retrieve=world.read_subscription,
            list=world.list_subscriptions,
            search=world.search_subscriptions,
            modify=lambda sid, **_: _obj(stripe.Subscription, world.sub),
            cancel=refuse,
            create=refuse,
        ),
        stripe.Customer: dict(create=refuse),
        stripe.Refund: dict(create=refuse),
        stripe.Invoice: dict(retrieve=lambda sid, **_: _obj(stripe.Invoice, world._invoice())),
    }.items():
        for verb, fake in verbs.items():
            monkeypatch.setattr(resource, verb, fake)

    def params_as_kwargs(function):
        return lambda *args, params=None: function(*args, **(params or {}))

    client = SimpleNamespace(
        checkout=SimpleNamespace(sessions=SimpleNamespace(retrieve=params_as_kwargs(world.read_session))),
        subscriptions=SimpleNamespace(
            retrieve=params_as_kwargs(world.read_subscription),
            list=params_as_kwargs(world.list_subscriptions),
            search=params_as_kwargs(world.search_subscriptions),
        ),
    )

    def signal(*args, **kwargs):
        return None

    process_edge = {
        users_db: dict(
            db=world.rows,
            first_week_enabled=lambda: True,
            run_transactional=commit,
            get_user_profile=lambda uid: {'uid': uid},
            get_user_subscription_promo=signal,
        ),
        fsr_read_cache: dict(_eval=signal),
        checkout_intents: dict(rollout=lambda uid: 'legacy'),
        stripe_uid_heal.redis_db: dict(request_deadline_redis_client=lambda: world),
        billing_reads: dict(run_blocking=run_blocking, _stripe_client=lambda timeout, key: (client, TimeoutError)),
        stripe: dict(api_key='sk_test_fixture'),
        payment: dict(
            run_blocking=run_blocking,
            account_deletion_blocks_user_work=lambda uid: False,
            record_subscription_event=signal,
            funded_processing_enabled=lambda uid: False,
            set_credits_invalidation_signal=signal,
            clear_fair_use_on_upgrade=signal,
            _record_trial_decline_owner_state=nothing,
            _schedule_payment_recovery_notification=nothing,
            send_subscription_paid_personalized_notification=nothing,
        ),
        payment.play_subscriptions_db: dict(get_user_fields=lambda uid: {}),
        billing_webhook: dict(schedule_billing_webhook_events=nothing),
        payment.conversations_db: dict(unlock_all_conversations=signal),
        payment.memories_db: dict(unlock_all_memories=signal),
        payment.action_items_db: dict(unlock_all_action_items=signal),
        StrictFirestoreDocument: dict(update=update),
    }
    for owner, fakes in process_edge.items():
        for name, fake in fakes.items():
            monkeypatch.setattr(owner, name, fake, raising=owner is not StrictFirestoreDocument)
    return world


def _reserve(world):
    """What the guard leaves behind: a reserved customer and the published session."""
    world.sessions['cs_1']['customer'] = 'cus_reserved'
    world.user['stripe_checkout_intent'] = dict(
        seed='s', customer='cus_reserved', billing_customer=None, session='cs_1', expires_at=END
    )


def _facts(world):
    keys = ('stripe_customer_id', 'paid_since', 'first_week_trialing')
    stored = world.user['subscription']
    row = {k: stored.get(k) for k in ('plan', 'stripe_subscription_id', 'current_period_end', 'cancel_at_period_end')}
    return {**row, **{k: world.user.get(k) for k in keys}}


@pytest.mark.parametrize('guarded', [True, False])
@pytest.mark.parametrize('trial', [True, False])
def test_paid_checkout_with_no_webhook_is_granted_on_app_open(world, guarded, trial):
    world.trial = trial
    world.checkout()
    if guarded:
        _reserve(world)
    assert world.open() == 'basic'
    world.pay()
    assert world.open() == PlanType.unlimited_v2.value
    assert world.user['stripe_customer_id'] == ('cus_reserved' if guarded else 'cus_buyer')
    assert world.reads == ['session:cs_1'] * 2
    world.open()
    assert world.reads == ['session:cs_1'] * 2


@pytest.mark.parametrize('trial', [True, False])
def test_repair_records_the_same_payment_facts_as_the_webhook(world, trial):
    world.trial = trial
    world.checkout()
    clean = deepcopy(world.user)
    world.pay()
    late = deepcopy(world.events)

    world.webhook()
    by_webhook = _facts(world)
    world.open()
    assert _facts(world) == by_webhook

    world.rows.rows[USER] = clean
    assert world.open() == PlanType.unlimited_v2.value
    assert _facts(world) == by_webhook
    assert by_webhook['paid_since'] == (None if trial else START)
    assert by_webhook['first_week_trialing'] is trial
    world.events = late
    world.webhook()
    assert _facts(world) == by_webhook


def test_first_week_starts_when_a_repaired_trial_is_charged(world):
    world.trial = True
    world.checkout()
    world.pay()
    world.events.clear()
    world.open()
    world.sub.update(status='active', current_period_start=END, current_period_end=END + 30 * 86400)
    world.happened('customer.subscription.updated', world.sub, previous_attributes={'status': 'trialing'})
    world.webhook()
    assert world.user['paid_since'] == END
    assert world.user['first_week_trialing'] is False


def test_repair_after_an_unpaid_first_event_keeps_the_first_week(world):
    """Stripe can announce the subscription as incomplete first. The open then starts from its stored id."""
    world.checkout()
    world.pay()
    late = world.events
    world.events = []
    world.happened('customer.subscription.created', {**world.sub, 'status': 'incomplete'})
    world.webhook()
    assert world.plan == 'basic'
    assert world.open() == PlanType.unlimited_v2.value
    assert world.user['paid_since'] == START
    world.events = late
    world.webhook()
    assert world.user['paid_since'] == START


def test_repair_after_half_a_webhook_keeps_the_first_week(world):
    """The worker stopped after linking the customer, before storing the plan."""
    world.checkout()
    world.pay()
    world.user['stripe_customer_id'] = 'cus_buyer'
    assert world.open() == PlanType.unlimited_v2.value
    assert world.reads == ['list', 'subscription:sub_1']
    world.webhook()
    assert world.user['paid_since'] == START


def test_a_new_trial_is_found_on_the_linked_customer_after_the_daily_search_is_spent(world):
    """Listing the customer's active subscriptions alone misses a trial, and nothing else looks again that day."""
    world.trial = True
    world.checkout()
    world.pay()
    late = world.events
    world.events = []
    world.user['stripe_customer_id'] = 'cus_buyer'
    assert stripe_uid_heal.claim(UID)
    assert world.open() == PlanType.unlimited_v2.value
    assert world.reads == ['list', 'subscription:sub_1']
    # The trial is not the first paid day.
    assert world.user.get('paid_since') is None
    assert world.user['first_week_trialing'] is True
    by_repair = _facts(world)
    world.events = late
    world.webhook()
    assert _facts(world) == by_repair


def _subscribe_again(world):
    return payment.create_checkout_session_endpoint(
        payment.CreateCheckoutRequest(price_id=PRICE), uid=UID, x_app_platform=None, x_storefront_region=None
    )


@pytest.mark.parametrize('canceled', [True, False])
def test_a_trial_blocks_a_second_checkout_and_its_renewal_stays_as_chosen(world, monkeypatch, canceled):
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', PRICE)
    world.trial = True
    world.checkout()
    world.pay()
    world.user['stripe_customer_id'] = 'cus_buyer'
    world.sub['cancel_at_period_end'] = canceled
    with pytest.raises(payment.HTTPException) as refused:
        _subscribe_again(world)
    assert refused.value.detail == 'User already has an active subscription (pending sync)'
    assert len(world.sessions) == 1
    assert world.sub['cancel_at_period_end'] is canceled


@pytest.mark.parametrize('paid', ['cs_1', 'cs_2', 'cs_3'])
def test_a_payment_through_any_open_link_is_found(world, paid):
    for _ in range(3):
        world.checkout()
    world.pay(paid)
    assert world.open() == PlanType.unlimited_v2.value
    assert world.user['stripe_customer_id'] == 'cus_buyer'


@pytest.mark.parametrize('oldest', ['open', 'paid', 'unknown'])
def test_the_list_of_links_is_short_and_never_drops_a_payable_one(world, monkeypatch, oldest):
    limit = checkout_intents.MAX_OPEN_CHECKOUTS
    for _ in range(limit):
        world.checkout()
    expired = []

    def expire(sid):
        expired.append(sid)
        if oldest == 'open':
            world.sessions[sid]['status'] = 'expired'
            return _obj(stripe.checkout.Session, world.sessions[sid])
        raise stripe.APIConnectionError('x') if oldest == 'unknown' else stripe.InvalidRequestError('x', 'id')

    monkeypatch.setattr(stripe.checkout.Session, 'expire', expire)
    monkeypatch.setattr(
        stripe.checkout.Session, 'retrieve', lambda sid, expand: _obj(stripe.checkout.Session, world.sessions[sid])
    )
    if oldest == 'paid':
        world.pay('cs_1')
    before = list(world.user['stripe_open_checkouts'])
    if oldest == 'open':
        world.checkout()
        assert world.user['stripe_open_checkouts'] == [*before[1:], f'cs_{limit + 1}']
    else:
        refusal = checkout_guard.AlreadySubscribed if oldest == 'paid' else checkout_intents.AccountChanged
        with pytest.raises(refusal):
            world.checkout()
        assert world.user['stripe_open_checkouts'] == before
    assert expired == ['cs_1']


def _on_route(world, route):
    """An account whose purchase this app-open repair, and no other, can find."""
    world.checkout()
    world.pay()
    world.user.pop('stripe_open_checkouts', None)
    if route == 'stored-id':
        world.user['subscription']['stripe_subscription_id'] = 'sub_1'
    world.user['stripe_customer_id'] = 'cus_old' if route == 'search' else 'cus_buyer'
    world.searchable = route == 'search'


ROUTES = ['stored-id', 'customer', 'search']


@pytest.mark.parametrize('route', ROUTES)
@pytest.mark.parametrize('returned', ['refunded', 'disputed', 'no'])
@pytest.mark.parametrize('when', ['before', 'before the last read'])
def test_no_repair_gives_access_back_after_the_money_went_back(world, route, returned, when):
    _on_route(world, route)

    def give_back():
        if returned == 'refunded':
            world.refund()
        world.charge['disputed'] = returned == 'disputed'

    if when == 'before':
        give_back()
    else:
        world.before_recheck = give_back
    for _ in range(3):
        assert world.open() == ('unlimited_v2' if returned == 'no' else 'basic')
    assert world.before_recheck is None


@pytest.mark.parametrize('route', ROUTES)
def test_no_repair_overwrites_an_end_that_lands_before_its_write(world, route):
    _on_route(world, route)

    def end():
        world.refund()
        world.cancel()
        world.webhook()
        world.seen = deepcopy(world.user)

    world.before_write = end
    world.open()
    assert world.user == world.seen
    assert world.plan == 'basic'


@pytest.mark.parametrize('ended', ['canceled', 'refunded', 'disputed', 'credited'])
def test_ended_purchase_is_never_granted_and_never_asked_again(world, monkeypatch, ended):
    world.checkout()
    world.pay()
    if ended == 'canceled':
        world.cancel()
    elif ended == 'refunded':
        world.refund()
    elif ended == 'disputed':
        world.charge['disputed'] = True
    else:
        invoice = world._invoice
        monkeypatch.setattr(world, '_invoice', lambda: {**invoice(), 'post_payment_credit_notes_amount': 2999})
    for _ in range(3):
        assert world.open() == 'basic'
    assert world.reads == ['session:cs_1']
    assert 'stripe_customer_id' not in world.user


def test_goodwill_refund_keeps_a_running_plan(world):
    world.checkout()
    world.pay()
    world.charge['amount_refunded'] = 500
    assert world.open() == PlanType.unlimited_v2.value


@pytest.mark.parametrize(
    'wrong',
    ['session-uid', 'session-meta', 'app', 'mode', 'reserved', 'sub-uid', 'sub-app', 'sub-customer', 'price', 'period']
    + ['past_due', 'incomplete', 'unpaid'],
)
def test_unproven_session_is_not_granted_and_waits_a_day(world, wrong):
    world.checkout()
    _reserve(world)
    world.pay()
    session, sub = world.sessions['cs_1'], world.sub
    if wrong == 'session-uid':
        session['client_reference_id'] = 'other'
    elif wrong == 'session-meta':
        session['metadata'] = {'uid': 'other'}
    elif wrong == 'app':
        session['metadata'] = {'uid': UID, 'app_id': 'shop'}
    elif wrong == 'mode':
        session['mode'] = 'payment'
    elif wrong == 'reserved':
        session['customer'] = sub['customer'] = 'cus_other'
    elif wrong == 'sub-uid':
        sub['metadata'] = {}
    elif wrong == 'sub-app':
        sub['metadata'] = {'uid': UID, 'app_id': 'shop'}
    elif wrong == 'sub-customer':
        sub['customer'] = 'cus_other'
    elif wrong == 'price':
        sub['items'] = {'data': [{'price': {'id': 'price_unknown'}}]}
    elif wrong == 'period':
        sub['current_period_end'] = START
    elif wrong == 'unpaid':
        session['payment_status'] = 'unpaid'
    else:
        sub['status'] = wrong
    for _ in range(3):
        assert world.open() == 'basic'
    assert world.reads.count('session:cs_1') <= 1
    world.now += 86400
    world.open()
    assert world.reads.count('session:cs_1') <= 2


def test_calls_are_limited(world):
    world.open()
    assert world.reads == []  # never started a checkout
    world.checkout()
    for _ in range(3):
        world.open_again()
    assert len(world.reads) == 1  # one a minute
    world.open()
    assert len(world.reads) == 2
    world.sessions['cs_1']['status'] = 'expired'
    for _ in range(3):
        world.open()
    assert len(world.reads) == 3  # none once expired
    world.checkout()
    world.pay('cs_2')
    assert world.open_again() == PlanType.unlimited_v2.value  # the next checkout is its own question


@pytest.mark.parametrize('error', [stripe.APIConnectionError('x'), stripe.AuthenticationError('x'), 'slow', 'redis'])
def test_failed_lookup_leaves_the_screen_alone(world, monkeypatch, error):
    world.checkout()
    world.pay()
    if error == 'slow':

        async def hang(executor, function, *args, **kwargs):
            if executor is billing_reads.stripe_executor:
                await asyncio.sleep(30)
            return function(*args, **kwargs)

        monkeypatch.setattr(subscription.checkout_repair, 'BUDGET_SECONDS', 0.05)
        monkeypatch.setattr(billing_reads, 'run_blocking', hang)
    elif error == 'redis':
        monkeypatch.setattr(stripe_uid_heal.redis_db, 'request_deadline_redis_client', lambda: None)
    else:
        world.outage = error
    assert world.open() == 'basic'
    if isinstance(error, Exception):
        world.outage = None
        assert world.open() == PlanType.unlimited_v2.value


@pytest.mark.parametrize('newer', ['linked', 'canceled', 'refunded', 'replaced', 'settled', 'deleted', 'opened'])
def test_newer_state_between_read_and_write_wins(world, newer):
    world.checkout()
    world.pay()

    def arrive():
        if newer == 'linked':
            world.webhook()
        elif newer == 'canceled':
            world.cancel()
            world.webhook()
        elif newer == 'refunded':
            world.refund()
            world.cancel()
            world.webhook()
        elif newer == 'replaced':
            world.user['stripe_customer_id'] = 'cus_new'
            world.user['subscription'] = {
                'plan': PlanType.unlimited.value,
                'status': 'active',
                'stripe_subscription_id': 'sub_new',
                'current_period_end': END,
            }
        elif newer == 'settled':
            stripe_checkout.close_session(UID, 'cs_1')
        elif newer == 'deleted':
            world.rows.rows[ACCOUNT_DELETION_COLLECTION, UID] = {'wipe_status': 'pending'}
        else:
            world.now += 61
            world.open_again()
        world.seen = deepcopy(world.user)

    world.before_write = arrive
    world.open()
    assert world.user == world.seen
    if newer == 'refunded':
        assert world.plan == 'basic'


def _distinct_orders():
    """All 360 orders, less those that only move a step that does nothing: before the payment there is nothing to
    deliver, cancel or refund, and a second open finds what the first one found."""
    for order in sorted(set(permutations(('pay', 'webhook', 'cancel', 'refund', 'open', 'open')))):
        paid = order.index('pay')
        yield (*(['open'] if 'open' in order[:paid] else []), *order[paid:])


ORDERS = sorted(set(_distinct_orders()))
PARTS = 40  # each test stays under the unit timing guard


def _play(world, order, die_at=None):
    """Run the steps. The worker dies once, at the given boundary, and Stripe delivers that webhook again later."""
    world.boundaries, world.die_at = 0, die_at
    for step in order:
        before = world.plan
        try:
            getattr(world, step)()
            survived = True
        except Died:
            survived = False
        if step != 'open':
            continue
        returned = bool(world.charge and world.charge['amount_refunded'])
        live = bool(world.sub) and world.sub['status'] == 'active' and not returned
        if before == 'basic' and world.plan != 'basic':
            assert live, (order, die_at)
        if live and survived:
            assert world.plan == PlanType.unlimited_v2.value, (order, die_at)
    world.die_at, stops = None, world.boundaries
    world.webhook()
    world.open()
    return _facts(world), stops


@pytest.mark.parametrize('part', range(PARTS))
def test_every_order_with_a_worker_stop_at_every_boundary(world, part):
    fresh = deepcopy(world.rows.rows)

    def reset():
        world.rows.rows.clear()
        world.rows.rows.update(deepcopy(fresh))
        world.keys, world.sessions, world.sub, world.charge, world.events = {}, {}, None, None, []
        world.die_at = None
        world.checkout()
        world.checkout()  # a second link; the payment goes through the first

    for order in ORDERS[part::PARTS]:
        reset()
        # A purchase cancelled before its webhook landed has no first paid day in the webhook-only run, while an open that
        # saw it running recorded one. There the plan must agree; everywhere else every fact must.
        facts = ['plan'] if 'cancel' in order[order.index('pay') :] else None
        reference, _ = _play(world, [step for step in order if step != 'open'])
        reset()
        _, stops = _play(world, order)
        # 0: nobody dies. An open before the payment writes nothing, so a stop there is a missed lookup, no more.
        for die_at in range(stops + 1 if order[0] == 'pay' else 1):
            reset()
            result, _ = _play(world, order, die_at)
            for fact in facts or reference:
                assert result[fact] == reference[fact], (order, die_at, fact)
