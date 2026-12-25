"""A prepaid code or free month is never used up by someone who just paid by card.

Between paying at Stripe and our webhook the account shows no plan and no Stripe customer. Every order of open, pay,
webhook, redeem and redeem again runs here, with the process stopping at each step of a redemption.
"""

import asyncio
from datetime import timedelta
from itertools import permutations
from types import SimpleNamespace

import pytest
import stripe

from models.users import PlanType, Subscription
from tests.unit.fixtures.subscription_mutation import subscription_locks  # noqa: F401
from tests.unit.test_checkout_before_webhook import UID as OWNER, buy, buyer, session  # noqa: F401
from tests.unit.test_checkout_first_subscription import checkout  # noqa: F401
from tests.unit.test_prepaid_code_redemption import DAY, NOW, UID, promo, world, BUNDLE  # noqa: F401
from tests.unit.test_shopify_prepaid_grants import UID as BUYER, _one_grant, env  # noqa: F401
from tests.unit.test_prepaid_trial import shopify, trial  # noqa: F401
from utils import billing_reads, checkout_guard
from utils import prepaid_code_redemption as codes
from utils import shopify_prepaid_grants as grants
from utils import subscription_mutation

CODE = 'OMI-TRYBE-ABCD1234'
SECOND = 'OMI-TRYBE-SECOND22'
TRY_AGAIN = 503
HAS_PLAN = 409


class Stopped(BaseException):
    """The process died here."""


class Card:
    """One person's card checkout at Stripe, and what our user document knows about it."""

    def __init__(self, world, uid, *, reference=True, customer='cus_card', save=None):
        self.world, self.uid, self.reference, self.customer = world, uid, reference, customer
        self.save = save or (lambda **fields: vars(world).update(fields))
        self.paid = False

    def open(self, sid='cs_card'):
        self.world.stripe.sessions[sid] = {
            'id': sid,
            'mode': 'subscription',
            'client_reference_id': self.uid,
            'customer': self.customer,
            'metadata': {'uid': self.uid},
            'status': 'open',
            'expires_at': NOW + DAY,
        }
        if self.reference:
            self.save(intent={'session': sid, 'customer': self.customer, 'expires_at': NOW + DAY})

    def pay(self, sid='cs_card', status='active'):
        session = self.world.stripe.sessions[sid]
        if session['status'] != 'open':
            return False
        subscription = {
            'id': 'sub_card',
            'customer': self.customer,
            'status': status,
            'metadata': {'uid': self.uid},
        }
        session.update(status='complete', payment_status='paid', subscription=subscription)
        self.world.stripe.existing.append(subscription)
        self.paid = True
        return True

    def webhook(self):
        if self.paid:
            row = Subscription(
                plan=PlanType.unlimited_v2, current_period_end=NOW + 30 * DAY, stripe_subscription_id='sub_card'
            )
            self.save(customer_id=self.customer, row=row)


@pytest.fixture
def code(world, monkeypatch):
    world.stripe.promos = [promo(BUNDLE), promo(BUNDLE, code=SECOND, id='promo_2')]
    monkeypatch.setattr(subscription_mutation, 'trial_overlap_enabled', lambda uid: False)
    world.stripe.search_lags = True
    return world


@pytest.fixture
def month(code, env):
    """A Shopify free month for BUYER, whose user document is a Firestore row."""
    token, grant_id = _one_grant(env)

    def save(**fields):
        names = {'intent': 'stripe_checkout_intent', 'customer_id': 'stripe_customer_id'}
        for name, value in fields.items():
            value = value.model_dump() if isinstance(value, Subscription) else value
            env.store.rows['users', BUYER][{**names, 'row': 'subscription'}[name]] = value

    return SimpleNamespace(
        world=code,
        env=env,
        token=token,
        card=lambda **kwargs: Card(code, BUYER, save=save, **kwargs),
        grant=lambda: env.store.grants()[grant_id],
        user=lambda: env.store.rows['users', BUYER],
    )


def redeem(code=CODE):
    try:
        return codes.redeem_prepaid_code(UID, code)['status']
    except codes.PrepaidCodeError as error:
        return error.status_code, error.reason


def claim(month):
    try:
        return grants.claim_with_token(BUYER, month.token)['status']
    except grants.ClaimError as error:
        return error.status_code, error.reason


def unused(world):
    assert world.stripe.created == [] and world.ledger.docs == {} and world.stripe.customers == []
    assert all(p['times_redeemed'] == 0 for p in world.stripe.promos)


# ---- paid, webhook still on its way ------------------------------------------------------------


@pytest.mark.parametrize('status', ['active', 'trialing'])
def test_a_code_is_refused_and_kept_when_the_card_was_just_paid(code, status):
    card = Card(code, UID)
    card.open()
    card.pay(status=status)
    before = dict(code.stripe.sessions['cs_card'])
    assert redeem() == (HAS_PLAN, 'has_plan')
    unused(code)
    assert code.stripe.sessions['cs_card'] == before


@pytest.mark.parametrize('auto', [False, True])
@pytest.mark.parametrize('overlap', [False, True])
def test_a_free_month_is_kept_when_the_card_was_just_paid(month, auto, overlap, monkeypatch, subscription_locks):
    monkeypatch.setattr(subscription_mutation, 'trial_overlap_enabled', lambda uid: overlap)
    card = month.card()
    card.open()
    card.pay()
    if auto:
        assert asyncio.run(grants.auto_claim_for_user(BUYER)) is False
    else:
        assert claim(month) == (HAS_PLAN, 'has_plan')
    assert month.grant()['status'] == 'unclaimed' and 'subscription_promo' not in month.user()


def test_a_checkout_without_a_reference_is_found_by_search(code, month):
    """Started while the checkout guard is off. Search is the only trace, and it can lag."""
    Card(code, UID, reference=False).open()
    Card(code, UID, reference=False).pay()
    code.stripe.search_lags = False
    assert redeem() == (HAS_PLAN, 'has_plan')
    unused(code)
    code.stripe.existing[0]['metadata'] = {'uid': BUYER}
    assert claim(month) == (HAS_PLAN, 'has_plan')
    assert month.grant()['status'] == 'unclaimed'


def test_a_returning_customers_new_payment_is_found_without_a_reference(code, month):
    code.customer_id = 'cus_old'
    card = Card(code, UID, reference=False, customer='cus_old')
    card.open()
    card.pay()
    assert redeem() == (HAS_PLAN, 'has_plan')
    unused(code)
    month.user()['stripe_customer_id'] = 'cus_again'
    card = month.card(reference=False, customer='cus_again')
    card.open('cs_again')
    card.pay('cs_again')
    assert claim(month) == (HAS_PLAN, 'has_plan')


@pytest.mark.parametrize('auto', [None, False, True])
def test_a_free_trial_that_may_overlap_is_still_allowed(trial, shopify, auto):  # noqa: F811
    """Its completed checkout is on record too, and must not turn today's allowed overlap into a refusal."""
    paid = {
        'id': 'cs_trial',
        'mode': 'subscription',
        'client_reference_id': UID,
        'customer': 'cus_owner',
        'metadata': {'uid': UID},
        'status': 'complete',
        'subscription': trial.live,
    }
    intent = {'session': 'cs_trial', 'customer': 'cus_owner'}
    trial.stripe.sessions['cs_trial'] = paid
    if auto is None:
        trial.live['metadata']['uid'] = UID
        trial.intent = intent
        assert redeem() == 'redeemed'
        return
    paid.update(client_reference_id=BUYER, metadata={'uid': BUYER})
    rows = grants.grants_db.get_firestore_client().rows
    rows['users', BUYER]['stripe_checkout_intent'] = intent
    if auto:
        assert asyncio.run(grants.auto_claim_for_user(BUYER)) is True
    else:
        assert grants.claim_with_token(BUYER, shopify[0])['status'] == 'claimed'


# ---- a checkout nobody paid ----------------------------------------------------------------------


def test_an_unpaid_checkout_is_closed_so_it_cannot_be_paid_next_to_the_code(code):
    card = Card(code, UID)
    card.open()
    assert redeem() == 'redeemed'
    assert card.pay() is False and len(code.stripe.created) == 1


def test_an_unpaid_checkout_is_closed_for_a_tapped_free_month(month):
    card = month.card()
    card.open()
    assert claim(month) == 'claimed'
    assert card.pay() is False


def test_an_automatic_free_month_leaves_an_open_checkout_alone_and_waits(month, subscription_locks):
    """Nobody tapped anything: the person may be typing their card number."""
    card = month.card()
    card.open()
    with pytest.raises(subscription_mutation.Unavailable):
        asyncio.run(grants.auto_claim_for_user(BUYER))
    assert month.grant()['status'] == 'unclaimed'
    assert month.world.stripe.sessions['cs_card']['status'] == 'open'
    month.world.stripe.sessions['cs_card']['status'] = 'expired'
    assert asyncio.run(grants.auto_claim_for_user(BUYER)) is True


def test_an_invalid_code_or_an_existing_grant_never_closes_a_checkout(code, month):
    card = Card(code, UID)
    card.open()
    assert redeem('NOPE') == (400, 'invalid_code')
    assert code.stripe.sessions['cs_card']['status'] == 'open'
    month.card().open()
    month.user()['subscription_promo'] = {
        'plan': 'unlimited_v2',
        'status': 'active',
        'granted_at': grants.datetime.now(grants.timezone.utc),
        'expires_at': grants.datetime.now(grants.timezone.utc) + timedelta(days=9),
        'source': 'shopify_prepaid_grant',
    }
    assert claim(month) == (HAS_PLAN, 'has_plan')
    assert code.stripe.sessions['cs_card']['status'] == 'open'


def test_payment_that_wins_the_race_with_closing_is_a_plan(code, monkeypatch):
    card = Card(code, UID)
    card.open()
    expire = code.stripe.checkout.Session.expire

    def paid_first(session_id):
        card.pay()
        return expire(session_id)

    monkeypatch.setattr(code.stripe.checkout.Session, 'expire', paid_first)
    assert redeem() == (HAS_PLAN, 'has_plan')
    unused(code)


@pytest.mark.parametrize('status', ['canceled', 'incomplete_expired'])
def test_a_card_plan_that_has_ended_does_not_block(code, month, status):
    for card, use in ((Card(code, UID), redeem), (month.card(), lambda: claim(month))):
        card.open()
        card.pay(status=status)
        assert use() in ('redeemed', 'claimed')


def test_someone_elses_or_an_app_checkout_is_neither_counted_nor_closed(code):
    for change in ({'client_reference_id': 'other'}, {'mode': 'payment'}, {'metadata': {'uid': UID, 'app_id': 'app'}}):
        Card(code, UID).open()
        code.stripe.sessions['cs_card'].update(change)
        user = {'stripe_checkout_intent': code.intent}
        assert checkout_guard.already_bought(UID, user, lambda sub: True, close=True) is False
        assert code.stripe.sessions['cs_card']['status'] == 'open'


def test_the_automatic_check_reads_sessions_with_its_own_time_limit(monkeypatch):
    """A plan read allows only bounded Stripe reads. The installed client serves both session reads that way."""
    limits, asked = [], []
    client = stripe.StripeClient('sk_test_not_real')
    monkeypatch.setattr(stripe, 'api_key', 'sk_test_not_real')
    monkeypatch.setattr(
        billing_reads, '_stripe_client', lambda timeout, key: (limits.append(timeout) or client, TimeoutError)
    )
    for name in ('retrieve', 'list'):
        answer = SimpleNamespace(id='cs', data=[], get=lambda key: None)
        monkeypatch.setattr(
            client.checkout.sessions, name, lambda *args, params, name=name: asked.append((name, args)) or answer
        )
    monkeypatch.setattr(checkout_guard.stripe_uid_heal, 'verified_candidates', lambda uid: iter(()))
    user = {'stripe_checkout_intent': {'session': 'cs', 'customer': 'cus'}}
    monkeypatch.setattr(grants.grants_db, 'get_owner', lambda uid: user)
    assert asyncio.run(grants._has_plan_now(BUYER, None)) is False
    assert asked == [('retrieve', ('cs',)), ('list', ())]
    assert all(0 < limit <= grants.CARD_CHECK_SECONDS for limit in limits)


# ---- Stripe cannot be asked ------------------------------------------------------------------------


def _down(*args, **kwargs):
    raise stripe.APIConnectionError('down')


@pytest.mark.parametrize('call', ['retrieve', 'list', 'expire', 'search'])
def test_when_stripe_cannot_answer_nothing_is_used_and_the_reader_tries_again(code, month, monkeypatch, call):
    from fastapi import HTTPException
    from routers import redeem_code

    monkeypatch.setattr(redeem_code.prepaid_code_config, 'enabled_for', lambda uid: True)
    monkeypatch.setattr(redeem_code.auth, 'check_rate_limit_inline', lambda *args: None)
    Card(code, UID).open()
    target = code.stripe.Subscription if call == 'search' else code.stripe.checkout.Session
    with monkeypatch.context() as outage:
        outage.setattr(target, call, _down)
        with pytest.raises(HTTPException) as error:
            redeem_code.redeem_prepaid_code_endpoint(redeem_code.RedeemCodeRequest(code=CODE), uid=UID)
        assert (error.value.status_code, error.value.detail) == (TRY_AGAIN, 'try_again')
        unused(code)
        month.card().open('cs_month')
        assert claim(month) == (TRY_AGAIN, 'try_again')
        assert month.grant()['status'] == 'unclaimed'
    assert redeem() == 'redeemed' and claim(month) == 'claimed'


def test_a_reference_stripe_no_longer_knows_does_not_block(code, monkeypatch):
    code.intent = {'session': 'cs_gone', 'customer': None}

    def gone(session_id, expand):
        raise stripe.InvalidRequestError('No such session', 'id', code='resource_missing')

    monkeypatch.setattr(code.stripe.checkout.Session, 'retrieve', gone)
    assert redeem() == 'redeemed'


# ---- every order, with a stop at every step ----------------------------------------------------------

STEPS = ('open', 'pay', 'webhook', 'redeem', 'again')
ORDERS = [
    order
    for order in permutations(STEPS)
    if order.index('open') < order.index('pay') < order.index('webhook')
    and order.index('open') < order.index('redeem') < order.index('again')
]
STOPS = [None, 'before_claim', 'after_claim', 'before_create', 'after_create', 'before_receipt']


def _stop(world, where, monkeypatch):
    target, name, late = {
        'before_claim': (codes.redemptions_db, 'claim', False),
        'after_claim': (codes.redemptions_db, 'claim', True),
        'before_create': (world.stripe.Subscription, 'create', False),
        'after_create': (world.stripe.Subscription, 'create', True),
        'before_receipt': (codes.redemptions_db, 'set_subscription', False),
    }[where]
    real = getattr(target, name)

    def die(*args, **kwargs):
        if late:
            real(*args, **kwargs)
        raise Stopped

    monkeypatch.setattr(target, name, die)


@pytest.mark.parametrize('stop', STOPS)
@pytest.mark.parametrize('second', [CODE, SECOND])
@pytest.mark.parametrize('order', ORDERS, ids='-'.join)
def test_code_every_order_leaves_one_plan(code, monkeypatch, order, stop, second):
    card = Card(code, UID)
    for step in order:
        if step == 'redeem' and stop:
            with monkeypatch.context() as broken:
                _stop(code, stop, broken)
                try:
                    redeem()
                except Stopped:
                    pass
        elif step in ('redeem', 'again'):
            redeem(CODE if step == 'redeem' else second)
        else:
            getattr(card, step)()
        # Paid by card and a used code never stand next to each other, at any moment.
        assert not (card.paid and code.stripe.created)
        assert len(code.stripe.created) <= 1
        assert sum(p['times_redeemed'] for p in code.stripe.promos) == len(code.stripe.created)
    assert card.paid or code.stripe.created  # and nobody ends with neither


@pytest.mark.parametrize('stop', [None, 'before', 'after'])
@pytest.mark.parametrize('order', ORDERS, ids='-'.join)
def test_free_month_every_order_leaves_one_plan(month, monkeypatch, order, stop):
    card = month.card()
    commit = grants.grants_db.claim_grant

    def die(*args, **kwargs):
        if stop == 'after':
            commit(*args, **kwargs)
        raise Stopped

    for step in order:
        if step == 'redeem' and stop:
            with monkeypatch.context() as broken:
                broken.setattr(grants.grants_db, 'claim_grant', die)
                try:
                    claim(month)
                except Stopped:
                    pass
        elif step in ('redeem', 'again'):
            claim(month)
        else:
            getattr(card, step)()
        assert not (card.paid and month.grant()['status'] == 'claimed')
    assert card.paid or month.grant()['status'] == 'claimed'


# ---- the reference the real checkout route writes ----------------------------------------------------


@pytest.mark.parametrize('paid', [True, False])
def test_the_checkout_routes_own_reference_answers(buyer, monkeypatch, paid):
    assert buy(buyer).status_code == 200
    subscription = {'id': 'sub_new', 'status': 'active', 'metadata': {'uid': OWNER}}
    session(buyer, **({'status': 'complete', 'subscription': subscription} if paid else {}))
    user = buyer.store.rows['users', OWNER]
    assert not user.get('stripe_customer_id')
    assert checkout_guard.already_bought(OWNER, user, lambda sub: sub['id'] == 'sub_new', close=True) is paid
    assert buyer.expire.call_count == int(not paid)
