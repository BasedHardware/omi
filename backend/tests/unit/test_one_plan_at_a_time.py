"""One person, four ways to get a plan: a card checkout, a prepaid code, a tapped free month, an automatic one.

Between paying at Stripe and our webhook the account shows no plan and no Stripe customer. Whatever the order, and with
two at once, nobody ends with two plans and nothing is used up by a refusal. Stripe, Firestore and Redis are fakes.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import timedelta
from itertools import permutations
from threading import Event
from types import SimpleNamespace

import pytest
import stripe
from fastapi import HTTPException

from models.users import PlanType, Subscription
from routers import payment
from tests.unit.test_prepaid_code_redemption import BUNDLE, DAY, MONTHLY, NOW, promo, world  # noqa: F401
from tests.unit.test_prepaid_trial import trial  # noqa: F401
from tests.unit.fixtures.subscription_mutation import subscription_locks  # noqa: F401
from tests.unit.test_shopify_prepaid_grants import UID, _one_grant, env  # noqa: F401
from utils import subscription_mutation
from utils import prepaid_code_redemption as codes
from utils import shopify_prepaid_grants as grants

CODE = 'OMI-TRYBE-ABCD1234'
HAS_PLAN, TRY_AGAIN = 'has_plan', 'try_again'
WAYS = ('checkout', 'code', 'month', 'auto')
PENDING = ['incomplete', 'past_due', 'unpaid', 'paused', 'something_new']


class Stopped(BaseException):
    """The process died here."""


class Person:
    def __init__(self, world, env):
        self.world, self.stripe, self.store = world, world.stripe, env.store
        self.token, self.grant_id = _one_grant(env)
        self.links, self.paid = 0, False

    @property
    def row(self):
        return self.store.rows['users', UID]

    def checkout(self):
        request = payment.CreateCheckoutRequest(price_id=MONTHLY['id'])
        try:
            payment.create_checkout_session_endpoint(request, uid=UID, x_app_platform='ios', x_storefront_region=None)
        except HTTPException as error:
            return {400: HAS_PLAN, 503: TRY_AGAIN}[error.status_code]
        return 'ok'

    def code(self):
        return self._use(codes.redeem_prepaid_code, CODE)

    def month(self):
        return self._use(grants.claim_with_token, self.token)

    def _use(self, redeem, secret):
        try:
            redeem(UID, secret)
        except (codes.PrepaidCodeError, grants.ClaimError) as error:
            return error.reason
        return 'ok'

    def auto(self):
        try:
            return 'ok' if asyncio.run(grants.auto_claim_for_user(UID)) else HAS_PLAN
        except subscription_mutation.Unavailable:
            return TRY_AGAIN

    def link(self, _uid=None, _price=None, _key=None, **_options):
        """What creating a card checkout leaves at Stripe and on the account."""
        self.links += 1
        customer = self.row.get('stripe_customer_id')
        session = dict(id=f'cs_{self.links}', mode='subscription', client_reference_id=UID, customer=customer)
        session.update(metadata={'uid': UID}, status='open', expires_at=NOW + DAY)
        self.stripe.sessions[session['id']] = session
        if not customer:
            self.row['stripe_open_checkouts'] = [*self.row.get('stripe_open_checkouts', []), session['id']]
        return SimpleNamespace(id=session['id'], url='https://checkout.stripe.test')

    def pay(self, link=None, status='active'):
        session = self.stripe.sessions.get(link or f'cs_{self.links}')
        if not session or session['status'] != 'open':
            return
        customer = session['customer'] or 'cus_card'
        bought = {'id': 'sub_card', 'customer': customer, 'status': status, 'metadata': {'uid': UID}}
        session.update(status='complete', payment_status='paid', customer=customer, subscription=bought)
        self.stripe.existing.append(bought)
        self.paid = True

    def webhook(self):
        if self.paid:
            plan = Subscription(plan='unlimited_v2', current_period_end=NOW + DAY, stripe_subscription_id='sub_card')
            self.row.update(stripe_customer_id='cus_card', subscription=plan.model_dump())

    @property
    def claimed(self):
        return self.store.grants()[self.grant_id]['status'] == 'claimed'

    def plans(self):
        return int(self.paid) + len(self.stripe.created) + int(self.claimed)

    def nothing_used(self):
        assert self.stripe.created == [] and self.world.ledger.docs == {} and not self.claimed
        assert self.stripe.promos[0]['times_redeemed'] == 0 and 'subscription_promo' not in self.row


@pytest.fixture
def person(world, env, monkeypatch):
    someone = Person(world, env)
    world.stripe.promos = [promo(BUNDLE)]
    users = codes.users_db

    def read(uid, fields):
        stored = someone.row.get('subscription')
        return Subscription(**stored) if stored else None, {name: someone.row.get(name) for name in fields}

    monkeypatch.setattr(users, 'get_existing_user_subscription_and_fields', read)
    monkeypatch.setattr(users, 'get_stripe_customer_id', lambda uid: someone.row.get('stripe_customer_id'))
    monkeypatch.setattr(users, 'get_user_subscription', lambda uid, **kwargs: read(uid, ())[0])
    monkeypatch.setattr(users, 'set_stripe_customer_id', lambda uid, cid: someone.row.update(stripe_customer_id=cid))
    monkeypatch.setattr(subscription_mutation, 'trial_overlap_enabled', lambda uid: False)
    monkeypatch.setattr(payment.subscription_utils, 'stripe', world.stripe)
    for owner, name in (
        (payment.subscription_utils, 'play_admission_refusal'),
        (payment.subscription_utils, 'new_buyer_single_plan_violation'),
        (payment, '_try_reactivate_subscription'),
        (payment, '_new_buyer_checkout_currency'),
        (payment, 'play_client_refusal'),
        (payment.superwall_revenue, 'checkout_metadata'),
    ):
        monkeypatch.setattr(owner, name, lambda *args: None)
    monkeypatch.setattr(payment, 'is_purchasable_price_id', lambda price: True)
    monkeypatch.setattr(payment.stripe_utils, 'create_subscription_checkout_session', someone.link)
    return someone


# paid by card, webhook still on its way
@pytest.mark.parametrize('way', WAYS)
@pytest.mark.parametrize('status', ['active', 'trialing'])
@pytest.mark.parametrize('overlap', [False, True])
def test_someone_who_just_paid_is_refused_and_loses_nothing(person, monkeypatch, way, status, overlap):
    monkeypatch.setattr(subscription_mutation, 'trial_overlap_enabled', lambda uid: overlap)
    assert person.checkout() == 'ok'
    person.pay(status=status)
    assert getattr(person, way)() == HAS_PLAN
    person.nothing_used()
    assert person.links == 1


@pytest.mark.parametrize('way', WAYS)
def test_a_payment_through_an_older_link_is_found(person, way):
    assert person.checkout() == person.checkout() == 'ok'  # an open checkout does not stop a new one
    person.stripe.sessions['cs_2']['status'] = 'expired'
    person.pay('cs_1')
    assert getattr(person, way)() == HAS_PLAN
    person.nothing_used()


@pytest.mark.parametrize('way', WAYS)
@pytest.mark.parametrize('status', PENDING)
@pytest.mark.parametrize('linked', [False, True])
def test_a_plan_that_may_still_collect_holds_the_others_back(person, way, status, linked):
    person.checkout()
    person.pay(status=status)
    if linked:
        person.row['stripe_customer_id'] = 'cus_card'
    assert getattr(person, way)() == (HAS_PLAN if linked else TRY_AGAIN)
    person.nothing_used()


# a checkout nobody paid
@pytest.mark.parametrize('way', WAYS[1:])
@pytest.mark.parametrize('returning', [False, True])
def test_an_open_checkout_is_never_closed_and_the_others_wait_for_it(person, way, returning):
    if returning:
        person.row['stripe_customer_id'] = 'cus_card'
    person.checkout()
    assert getattr(person, way)() == TRY_AGAIN
    person.nothing_used()
    assert person.stripe.sessions['cs_1']['status'] == 'open'
    person.stripe.sessions['cs_1']['status'] = 'expired'
    assert getattr(person, way)() == 'ok'


@pytest.mark.parametrize('way', WAYS)
@pytest.mark.parametrize('end', ['canceled', 'incomplete_expired', 'expired', 'gone', 'not theirs', 'app'])
def test_a_checkout_that_is_over_or_is_no_plan_stands_in_nobodys_way(person, way, end):
    person.checkout()
    changes = {
        'expired': {'status': 'expired'},
        'not theirs': {'client_reference_id': 'someone-else'},
        'app': {'metadata': {'uid': UID, 'app_id': 'app'}},
    }
    person.stripe.sessions['cs_1'].update(changes.get(end, {}))
    if end == 'gone':
        person.stripe.sessions.clear()
    elif end not in changes:
        person.pay(status=end)
    assert getattr(person, way)() == 'ok'


# a free month and a code count as plans
@pytest.mark.parametrize('first', ['month', 'auto'])
@pytest.mark.parametrize('then', ['checkout', 'code'])
@pytest.mark.parametrize('overlap', [False, True])
def test_a_live_free_month_is_a_plan_until_it_ends(person, monkeypatch, first, then, overlap):
    monkeypatch.setattr(subscription_mutation, 'trial_overlap_enabled', lambda uid: overlap)
    assert getattr(person, first)() == 'ok'
    assert getattr(person, then)() == HAS_PLAN
    assert person.links == 0 and person.world.ledger.docs == {}
    month = person.row['subscription_promo']
    month['granted_at'] -= timedelta(days=60)
    month['expires_at'] -= timedelta(days=60)
    assert getattr(person, then)() == 'ok'


def test_a_partner_grant_still_lets_its_owner_buy(person):
    person.month()
    person.row['subscription_promo']['source'] = 'partner'
    assert person.checkout() == 'ok'


@pytest.mark.parametrize('way', ['checkout', 'month', 'auto'])
def test_a_used_code_is_a_plan_before_its_webhook(person, way):
    assert person.code() == 'ok'
    assert getattr(person, way)() == HAS_PLAN
    assert person.plans() == 1 and person.links == 0


@pytest.mark.parametrize('way', WAYS)
def test_a_marketplace_apps_subscription_blocks_nobody(person, way):
    person.row['stripe_customer_id'] = 'cus_card'
    metadata = {'uid': UID, 'app_id': 'app'}
    person.stripe.existing = [{'id': 'sub_app', 'customer': 'cus_card', 'status': 'active', 'metadata': metadata}]
    assert getattr(person, way)() == 'ok'


# a trial is let through only while it is that same trial
@pytest.fixture
def on_trial(trial, person, monkeypatch):
    monkeypatch.setattr(subscription_mutation, 'trial_overlap_enabled', lambda uid: True)
    trial.live['metadata']['uid'] = UID
    person.checkout()
    person.stripe.sessions['cs_1'].update(status='complete', customer='cus_owner', subscription=trial.live)
    person.row.update(stripe_customer_id='cus_owner', subscription=trial.row.model_dump())
    person.trial = trial.live
    return person


@pytest.mark.parametrize('way', WAYS[1:])
def test_the_same_trial_is_let_through(on_trial, way):
    assert getattr(on_trial, way)() == 'ok'
    assert on_trial.trial['cancel_at'] == on_trial.trial['trial_end']


@pytest.mark.parametrize('way', WAYS)
def test_with_the_overlap_switch_off_a_trial_is_a_plan(on_trial, monkeypatch, way):
    monkeypatch.setattr(subscription_mutation, 'trial_overlap_enabled', lambda uid: False)
    # Its own webhook has not landed: only Stripe knows the trial.
    on_trial.row['subscription'] = Subscription(plan=PlanType.basic).model_dump()
    assert getattr(on_trial, way)() == HAS_PLAN
    on_trial.nothing_used()


@pytest.mark.parametrize('way', WAYS[1:])
def test_a_trial_that_turned_into_a_paid_plan_during_the_check_is_not(on_trial, monkeypatch, way):
    real = on_trial.world.ledger.claim if way == 'code' else on_trial.stripe.checkout.Session.list
    target = (codes.redemptions_db, 'claim') if way == 'code' else (on_trial.stripe.checkout.Session, 'list')

    def converts(*args, **kwargs):
        on_trial.trial.update(status='active')
        return real(*args, **kwargs)

    monkeypatch.setattr(*target, converts)
    assert getattr(on_trial, way)() == HAS_PLAN
    on_trial.nothing_used()
    assert 'cancel_at' not in on_trial.trial


# Stripe is slow, down or refuses
@pytest.mark.parametrize(
    'way,call',
    # A checkout's other two lookups are main's own and have their tests in the checkout suites.
    [('checkout', 'retrieve')] + [(way, call) for way in WAYS[1:] for call in ('retrieve', 'list', 'subscriptions')],
)
@pytest.mark.parametrize(
    'error',
    [stripe.APIConnectionError('timed out'), stripe.APIError('down', http_status=500), stripe.RateLimitError('429')],
    ids=['slow', 'down', '429'],
)
def test_without_an_answer_from_stripe_nothing_is_used(person, monkeypatch, way, call, error):
    if call != 'retrieve':
        person.row['stripe_customer_id'] = 'cus_card'
    person.row['stripe_open_checkouts'] = ['cs_old']

    def fail(*args, **kwargs):
        raise error

    with monkeypatch.context() as outage:
        target = person.stripe.Subscription if call == 'subscriptions' else person.stripe.checkout.Session
        outage.setattr(target, 'list' if call == 'subscriptions' else call, fail)
        try:
            assert getattr(person, way)() == TRY_AGAIN
        except stripe.StripeError as seen:  # both routes answer this one with "try again"
            assert seen is error and call == 'subscriptions' and way in ('code', 'auto')
        person.nothing_used()
        assert person.links == 0
    assert getattr(person, way)() == 'ok'


# how much Stripe is asked
@pytest.mark.parametrize('way,links,customer,calls', [
    *[(way, 0, None, []) for way in WAYS],
    ('month', 5, None, ['session'] * 5),  # the most that is remembered
    ('code', 1, None, ['session']),
    ('month', 1, None, ['session']),
    ('code', 0, 'cus_card', ['open sessions', 'subscriptions']),  # the last one is today's
    ('month', 0, 'cus_card', ['open sessions', 'subscriptions']),
    ('code', 1, 'cus_card', ['session', 'open sessions', 'subscriptions']),
    ('checkout', 1, None, ['session']),
])  # fmt: skip
def test_what_a_check_asks_stripe(person, way, links, customer, calls):
    for _ in range(links):
        person.link()
        person.stripe.sessions[f'cs_{person.links}']['status'] = 'expired'
    person.row['stripe_customer_id'] = customer
    assert getattr(person, way)() == 'ok'
    assert person.stripe.calls == calls


# two at the same time
@pytest.mark.parametrize('second', WAYS)
@pytest.mark.parametrize('first', WAYS)
def test_two_at_once_leave_one_plan(person, monkeypatch, first, second):
    """The first is stopped right before it writes; the second starts there and may not slip past it."""
    writing, go_on = Event(), Event()
    target = {
        'checkout': (payment.stripe_utils, 'create_subscription_checkout_session'),
        'code': (person.stripe.Subscription, 'create'),
    }.get(first, (grants.grants_db, 'claim_grant'))
    write = getattr(*target)

    def paused(*args, **kwargs):
        if not writing.is_set():
            writing.set()
            assert go_on.wait(timeout=5)
        return write(*args, **kwargs)

    monkeypatch.setattr(*target, paused)
    if second == 'checkout':
        monkeypatch.setattr(payment, 'CHECKOUT_LOCK_WAIT_SECONDS', 0.05)
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(getattr(person, first))
        assert writing.wait(timeout=5)
        try:
            assert getattr(person, second)() == TRY_AGAIN
        finally:
            go_on.set()
        assert running.result(timeout=5) == 'ok'
    person.pay()
    getattr(person, second)()
    assert person.plans() == 1


def test_a_second_tap_on_buy_waits_for_the_first(person):
    held = subscription_mutation.claim_lock(UID)
    held.__enter__()
    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(person.checkout)
        with pytest.raises(TimeoutError):
            waiting.result(timeout=0.1)
        held.__exit__(None, None, None)
        assert waiting.result(timeout=5) == 'ok'


@pytest.mark.parametrize('way', WAYS)
def test_without_the_lock_nothing_starts(person, monkeypatch, way):
    monkeypatch.setattr(subscription_mutation.redis_db, 'request_deadline_redis_client', None)
    assert getattr(person, way)() == TRY_AGAIN
    person.nothing_used()
    assert person.links == 0 and person.stripe.calls == []


# every order, stopping at every write
STEPS = ('checkout', 'pay', 'webhook', 'code', 'month')
ORDERS = [order for order in permutations(STEPS) if [s for s in order if s in STEPS[:3]] == list(STEPS[:3])]
STOPS = {
    'none': None,
    'before code claim': ('code', codes.redemptions_db, 'claim', False),
    'before create': ('code', None, 'create', False),
    'after create': ('code', None, 'create', True),
    'before receipt': ('code', codes.redemptions_db, 'set_subscription', False),
    'before month': ('month', grants.grants_db, 'claim_grant', False),
    'after month': ('month', grants.grants_db, 'claim_grant', True),
    'after checkout': ('checkout', payment.stripe_utils, 'create_subscription_checkout_session', True),
}


@pytest.mark.parametrize('stop', STOPS)
@pytest.mark.parametrize('order', ORDERS, ids='-'.join)
def test_every_order_leaves_exactly_one_plan(person, monkeypatch, order, stop):
    at, target, name, late = STOPS[stop] or (None, None, None, None)
    target = target or person.stripe.Subscription

    for step in (*order, 'code', 'month'):
        with monkeypatch.context() as broken, suppress(Stopped):
            if step == at:
                at, real = None, getattr(target, name)

                def die(*args, **kwargs):
                    if late:
                        real(*args, **kwargs)
                    raise Stopped

                broken.setattr(target, name, die)
            getattr(person, step)()
        assert person.plans() <= 1
        assert person.stripe.promos[0]['times_redeemed'] == len(person.stripe.created)
    assert person.plans() == 1  # and nobody ends with nothing
