"""Cancel-flow stay offer: 50% off 3 monthly invoices, once per Stripe customer."""

import copy
import os
import threading
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

import routers.retention_offer as router  # noqa: E402
from utils import cancel_flow_offer, offer_redemption, omi_flags  # noqa: E402
import utils.retention_offer as ro  # noqa: E402


def _sub(**over):
    sub = {
        'id': 'sub_1',
        'customer': 'cus_1',
        'status': 'active',
        'schedule': None,
        'discount': None,
        'discounts': [],
        'items': {
            'data': [
                {'quantity': 1, 'price': {'unit_amount': 2999, 'currency': 'usd', 'recurring': {'interval': 'month'}}}
            ]
        },
    }
    sub.update(over)
    return sub


def _customer(used=False):
    return {'id': 'cus_1', 'metadata': {offer_redemption.STAY_CLAIM: 'sub_old'} if used else {}}


def test_monthly_paid_subscription_is_eligible_with_half_price():
    offer = ro.evaluate(_sub(), _customer())
    assert offer.eligible
    assert (offer.regular_amount, offer.discounted_amount, offer.currency) == (2999, 1499, 'usd')
    assert (offer.percent_off, offer.duration_months) == (50, 3)


@pytest.mark.parametrize(
    'sub,customer,reason',
    [
        (None, _customer(), 'no_subscription'),
        (_sub(status='trialing'), _customer(), 'status'),
        (_sub(status='canceled'), _customer(), 'status'),
        (_sub(schedule='sub_sched_1'), _customer(), 'scheduled_change'),
        (_sub(discounts=['di_1']), _customer(), 'already_discounted'),
        (_sub(), _customer(used=True), 'already_used'),
        (
            _sub(
                items={
                    'data': [{'price': {'unit_amount': 26991, 'currency': 'usd', 'recurring': {'interval': 'year'}}}]
                }
            ),
            _customer(),
            'not_monthly',
        ),
        (
            _sub(
                items={'data': [{'price': {'unit_amount': 0, 'currency': 'usd', 'recurring': {'interval': 'month'}}}]}
            ),
            _customer(),
            'free_price',
        ),
    ],
)
def test_ineligible_cases(sub, customer, reason):
    offer = ro.evaluate(sub, customer)
    assert not offer.eligible and offer.reason == reason


def test_lookup_failure_hides_the_offer(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('stripe down')

    monkeypatch.setattr(ro.stripe.Subscription, 'retrieve', boom)
    assert ro.get_offer('sub_1').reason == 'unavailable'
    assert ro.get_offer(None).reason == 'no_subscription'


class _FakeStripe:
    """Shared in-memory Stripe + Redis for accept(): subscriptions, customers, coupons, lock keys."""

    def __init__(self, monkeypatch, subs, used_by=None):
        self.subs = {s['id']: s for s in subs}
        self.customers = {
            'cus_1': {
                'object': 'customer',
                'id': 'cus_1',
                'metadata': {offer_redemption.STAY_CLAIM: used_by} if used_by else {},
            }
        }
        self.coupons = {}
        self.locks = {}
        self.idempotency = {}
        self.lock_guard = threading.Lock()
        self.calls = []
        self.fail_customer_modify = False
        self.before_customer_read = None
        self.cached_errors = {}  # idempotency key -> Stripe error replayed for the key's lifetime
        self.fail_once = {}  # 'cus' | 'sub' -> 'before' (write lost) | 'after' (write landed, response lost)
        monkeypatch.setattr(ro.stripe.Subscription, 'retrieve', self.sub_retrieve)
        monkeypatch.setattr(ro.stripe.Subscription, 'modify', self.sub_modify)
        monkeypatch.setattr(ro.stripe.Customer, 'retrieve', self.cus_retrieve)
        monkeypatch.setattr(ro.stripe.Customer, 'modify', self.cus_modify)
        monkeypatch.setattr(ro.stripe.Coupon, 'retrieve', self.coupon_retrieve)
        monkeypatch.setattr(ro.stripe.Coupon, 'create', lambda **kw: self.coupons.setdefault(kw['id'], kw))
        monkeypatch.setattr(offer_redemption, 'acquire_lock', self.acquire)
        monkeypatch.setattr(offer_redemption, 'release_lock', self.release)
        monkeypatch.setattr(offer_redemption, 'hold_lock', self.hold)
        self.before_write = None
        self.before_sub_modify = None  # runs once at the start of the next subscription write

    def acquire(self, cid):
        with self.lock_guard:
            if cid in self.locks:
                return None
            token = uuid.uuid4().hex
            self.locks[cid] = token
            return token

    def release(self, cid, token):
        with self.lock_guard:
            if self.locks.get(cid) == token:
                del self.locks[cid]

    def hold(self, cid, token):
        if self.before_write:
            hook, self.before_write = self.before_write, None
            hook()
        with self.lock_guard:
            if self.locks.get(cid) != token:
                raise ValueError('lease_lost')

    def expire_lease(self, cid):
        with self.lock_guard:
            self.locks.pop(cid, None)

    def _idempotent(self, kw):
        key = kw.get('idempotency_key')
        if not key:
            return False
        params = {k: v for k, v in kw.items() if k != 'idempotency_key'}
        if key in self.idempotency:
            if self.idempotency[key] != params:
                raise ro.stripe.IdempotencyError(
                    'Keys for idempotent requests can only be used with the same parameters'
                )
            return True
        self.idempotency[key] = params
        return False

    def _maybe_fail(self, kind, kw, write):
        key = kw.get('idempotency_key')
        if key in self.cached_errors:
            raise self.cached_errors[key]
        mode = self.fail_once.pop(kind, None)
        if not mode:
            return False
        if mode == 'after':
            write()
        error = ro.stripe.APIError('stripe 500')
        if key:
            self.cached_errors[key] = error
        raise error

    def sub_retrieve(self, sid, **kw):
        return copy.deepcopy(self.subs[sid])

    def sub_modify(self, sid, **kw):
        if self.before_sub_modify:
            hook, self.before_sub_modify = self.before_sub_modify, None
            hook()
        self.calls.append(('sub', sid, kw))
        self._maybe_fail('sub', kw, lambda: self._apply_sub(sid, kw))
        if self._idempotent(kw):
            return
        self._apply_sub(sid, kw)

    def _apply_sub(self, sid, kw):
        sub = self.subs[sid]
        if 'metadata' in kw:
            sub.setdefault('metadata', {}).update(kw['metadata'])
        if 'discounts' in kw:
            sub['discounts'] = [{'id': 'di_' + sid, 'source': {'coupon': {'id': kw['discounts'][0]['coupon']}}}]
        if 'cancel_at_period_end' in kw:
            sub['cancel_at_period_end'] = kw['cancel_at_period_end']
            sub['cancel_at'] = None  # Stripe drops a fixed end too

    def cus_retrieve(self, cid, **kw):
        if self.before_customer_read:
            self.before_customer_read()
        return copy.deepcopy(self.customers[cid])

    def cus_modify(self, cid, **kw):
        self.calls.append(('cus', cid, kw))
        if self.fail_customer_modify:
            raise RuntimeError('stripe 500')
        self._maybe_fail('cus', kw, lambda: self.customers[cid]['metadata'].update(kw['metadata']))
        if self._idempotent(kw):
            return
        self.customers[cid]['metadata'].update(kw['metadata'])

    def coupon_retrieve(self, cid):
        if cid not in self.coupons:
            raise ro.stripe.InvalidRequestError('No such coupon', 'id')
        return self.coupons[cid]

    def discounted(self):
        return sorted(sid for sid, s in self.subs.items() if s.get('discounts'))


def test_accept_claims_customer_then_discounts_and_clears_cancel(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub(cancel_at_period_end=True)])

    offer = ro.accept('sub_1')

    assert offer.eligible
    assert [c[0] for c in fake.calls] == ['cus', 'sub']  # claim before discount
    assert fake.customers['cus_1']['metadata'][offer_redemption.STAY_CLAIM] == 'sub_1'
    assert fake.subs['sub_1']['cancel_at_period_end'] is False and fake.discounted() == ['sub_1']
    assert fake.calls[1][2]['idempotency_key'] == 'retention-apply-sub_1'  # fixed per subscription
    assert fake.coupons[ro.COUPON_ID]['percent_off'] == 50 and fake.locks == {}


def _at(*date):
    return int(datetime(*date, 9, 30, tzinfo=timezone.utc).timestamp())


@pytest.mark.parametrize(
    'start,anchor,cancel_at,eligible',
    [
        (_at(2027, 1, 10), _at(2026, 10, 10), _at(2027, 1, 20), False),
        (_at(2027, 1, 10), _at(2026, 10, 10), _at(2027, 2, 9), False),
        (_at(2027, 1, 10), _at(2026, 10, 10), _at(2027, 2, 10), True),  # an ordinary cancel at the month's end
        (_at(2026, 12, 10), _at(2026, 10, 10), _at(2027, 1, 10), True),
        (_at(2027, 2, 28), _at(2026, 12, 31), _at(2027, 3, 30), False),  # a month anchored on the 31st
        (_at(2027, 2, 28), _at(2026, 12, 31), _at(2027, 3, 31), True),
        (_at(2027, 1, 10), _at(2026, 10, 10), _at(2027, 5, 20), False),  # after the paid month
        (_at(2027, 1, 10), _at(2026, 10, 10), None, True),
        (None, None, _at(2027, 1, 20), False),  # the paid month is unknown: keep the end
    ],
)
def test_a_fixed_end_survives_the_stay_offer(monkeypatch, start, anchor, cancel_at, eligible):
    # Stripe reports the earlier end as current_period_end too.
    sub = _sub(
        cancel_at=cancel_at,
        cancel_at_period_end=False,
        current_period_start=start,
        current_period_end=cancel_at,
        billing_cycle_anchor=anchor,
    )
    fake = _FakeStripe(monkeypatch, [sub])

    assert ro.get_offer('sub_1').eligible is eligible
    if eligible:
        ro.accept('sub_1')
        assert fake.subs['sub_1']['cancel_at'] is None and fake.discounted() == ['sub_1']
        return
    with pytest.raises(ValueError, match='fixed_end'):
        ro.accept('sub_1')
    assert fake.calls == [] and fake.subs['sub_1']['cancel_at'] == cancel_at  # no claim, no write


@pytest.mark.parametrize('status', ['trialing', 'active'])
@pytest.mark.parametrize('cancel_at', [_at(2027, 1, 20), _at(2027, 5, 20), _at(2027, 12, 10)])
def test_a_prepaid_year_with_a_fixed_end_is_never_offered_the_stay_discount(monkeypatch, status, cancel_at):
    year = {'coupon': {'id': 'omi_shopify_pro_year_20261102'}, 'end': _at(2027, 12, 10)}
    sub = _sub(status=status, discount=year, discounts=['di_1'], cancel_at=cancel_at, cancel_at_period_end=False)
    fake = _FakeStripe(monkeypatch, [sub])

    assert not ro.get_offer('sub_1').eligible
    with pytest.raises(ValueError):
        ro.accept('sub_1')
    assert fake.calls == [] and fake.subs['sub_1']['cancel_at'] == cancel_at


def test_a_period_end_cancellation_can_still_take_the_offer_without_proration(monkeypatch):
    start, end = _at(2027, 1, 10), _at(2027, 2, 10)
    fake = _FakeStripe(
        monkeypatch,
        [_sub(cancel_at_period_end=True, cancel_at=end, current_period_start=start, billing_cycle_anchor=start)],
    )

    assert ro.accept('sub_1').discounted_amount == 1499
    assert fake.calls[1][2]['proration_behavior'] == 'none'


def test_second_subscription_of_same_customer_is_refused(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub(), _sub(id='sub_2')])
    ro.accept('sub_1')
    with pytest.raises(ValueError, match='already_used'):
        ro.accept('sub_2')
    assert fake.discounted() == ['sub_1']


def test_concurrent_redemptions_for_one_customer_discount_only_one(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub(), _sub(id='sub_2')])
    both_started = threading.Barrier(2, timeout=5)
    results = {}

    def run(sid):
        try:
            both_started.wait()
            results[sid] = ro.accept(sid).reason
        except ValueError as exc:
            results[sid] = str(exc)

    threads = [threading.Thread(target=run, args=(sid,)) for sid in ('sub_1', 'sub_2')]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(fake.discounted()) == 1
    winner = fake.discounted()[0]
    loser = 'sub_2' if winner == 'sub_1' else 'sub_1'
    assert results[winner] == 'eligible' and results[loser] in ('in_progress', 'already_used')
    # A later retry by the loser is still refused, and the winner's retry does not reapply.
    with pytest.raises(ValueError, match='already_used'):
        ro.accept(loser)
    assert ro.accept(winner).reason == 'already_applied'
    assert len(fake.discounted()) == 1


def test_lock_held_by_another_worker_refuses_without_writes(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub()])
    fake.locks['cus_1'] = 'other-worker'
    with pytest.raises(ValueError, match='in_progress'):
        ro.accept('sub_1')
    assert fake.calls == []


def test_retry_after_discount_failure_finishes_the_same_claim(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub()])
    real_modify = fake.sub_modify

    def discount_fails(sid, **kw):
        raise RuntimeError('stripe 500')

    monkeypatch.setattr(ro.stripe.Subscription, 'modify', discount_fails)
    with pytest.raises(RuntimeError):
        ro.accept('sub_1')
    assert fake.customers['cus_1']['metadata'][offer_redemption.STAY_CLAIM] == 'sub_1' and fake.discounted() == []
    assert fake.locks == {}

    monkeypatch.setattr(ro.stripe.Subscription, 'modify', real_modify)
    assert ro.accept('sub_1').eligible and fake.discounted() == ['sub_1']
    assert ro.get_offer('sub_1').reason == 'already_used'


def test_retry_after_claim_write_failure_recovers(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub()])
    fake.fail_customer_modify = True
    with pytest.raises(RuntimeError):
        ro.accept('sub_1')
    assert fake.discounted() == [] and fake.locks == {}

    fake.fail_customer_modify = False
    assert ro.accept('sub_1').eligible and fake.discounted() == ['sub_1']


def test_retry_after_lost_success_response_is_a_no_op(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub()])
    ro.accept('sub_1')
    fake.calls.clear()
    assert ro.accept('sub_1').reason == 'already_applied'
    assert fake.calls == []


def test_discounted_without_claim_reconciles_the_claim(monkeypatch):
    applied = _sub(discounts=[{'id': 'di_1', 'source': {'coupon': {'id': ro.COUPON_ID}}}], cancel_at_period_end=True)
    fake = _FakeStripe(monkeypatch, [applied])
    assert ro.accept('sub_1').reason == 'already_applied'
    assert fake.customers['cus_1']['metadata'][offer_redemption.STAY_CLAIM] == 'sub_1'
    assert fake.subs['sub_1']['cancel_at_period_end'] is True  # reconciling never undoes a cancellation
    assert fake.subs['sub_1']['metadata'][offer_redemption.STAY_APPLIED] == '1'

    # The coupon expires later: no second redemption.
    fake.subs['sub_1']['discounts'] = []
    fake.calls.clear()
    assert ro.get_offer('sub_1').reason == 'already_used'
    with pytest.raises(ValueError, match='already_used'):
        ro.accept('sub_1')
    assert fake.calls == [] and fake.discounted() == []


def test_claimed_by_another_subscription_is_refused_without_writes(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub()], used_by='sub_old')
    with pytest.raises(ValueError, match='already_used'):
        ro.accept('sub_1')
    assert fake.calls == []


def test_offer_never_returns_after_the_discount_ends(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub()])
    ro.accept('sub_1')
    # Three months later Stripe removes the expired discount; the claim is this same subscription.
    fake.subs['sub_1']['discounts'] = []
    fake.subs['sub_1']['cancel_at_period_end'] = True
    assert ro.get_offer('sub_1').reason == 'already_used'
    fake.calls.clear()
    with pytest.raises(ValueError, match='already_used'):
        ro.accept('sub_1')
    assert fake.calls == []


def test_worker_that_outlives_its_lease_cannot_claim_a_second_subscription(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub(), _sub(id='sub_2')])
    slow = {}

    def slow_read():
        # Worker A has read the unclaimed customer, then stalls past its lease while B redeems.
        if 'done' not in slow:
            slow['done'] = True
            fake.before_customer_read = None
            fake.expire_lease('cus_1')
            slow['b'] = ro.accept('sub_2').reason

    fake.before_customer_read = slow_read
    with pytest.raises(ValueError, match='already_used'):
        ro.accept('sub_1')  # A's claim hits the per-customer idempotency key with other params

    assert slow['b'] == 'eligible'
    assert fake.discounted() == ['sub_2']
    assert fake.customers['cus_1']['metadata'][offer_redemption.STAY_CLAIM] == 'sub_2'


def test_release_only_deletes_the_owners_lease(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub()])
    token = fake.acquire('cus_1')
    fake.expire_lease('cus_1')
    other = fake.acquire('cus_1')
    fake.release('cus_1', token)
    assert fake.locks == {'cus_1': other}


def test_real_lease_helpers_use_owner_token(monkeypatch):
    calls = []

    class FakeRedis:
        def set(self, key, value, ex, nx):
            calls.append(('set', key, value, ex, nx))
            return True

        def eval(self, script, n, key, token):
            calls.append(('eval', key, token, 'ARGV[1]' in script))

    import database.redis_db as redis_db

    monkeypatch.setattr(redis_db, 'r', FakeRedis())
    token = offer_redemption.acquire_lock('cus_1')
    offer_redemption.release_lock('cus_1', token)
    assert calls[0][1:] == ('retention_offer:cus_1', token, offer_redemption.LOCK_TTL_SECONDS, True)
    assert calls[1] == ('eval', 'retention_offer:cus_1', token, True)


def test_apply_cached_500_keeps_the_claim_and_never_retries_blind(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub()])
    fake.fail_once['sub'] = 'before'
    with pytest.raises(ValueError, match='unavailable'):
        ro.accept('sub_1')
    assert fake.customers['cus_1']['metadata'][offer_redemption.STAY_CLAIM] == 'sub_1' and fake.discounted() == []
    # The fixed per-subscription key replays the cached 500: nothing is applied blind.
    with pytest.raises(ValueError, match='unavailable'):
        ro.accept('sub_1')
    assert fake.discounted() == [] and fake.locks == {}
    # Once the cached result expires the same claim finishes, with one discount.
    fake.cached_errors.clear()
    fake.idempotency.clear()
    assert ro.accept('sub_1').eligible
    assert fake.discounted() == ['sub_1'] and len(fake.subs['sub_1']['discounts']) == 1


def test_apply_landed_but_response_lost_counts_as_success(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub()])
    fake.fail_once['sub'] = 'after'
    assert ro.accept('sub_1').eligible  # the re-read shows the discount landed
    assert ro.accept('sub_1').reason == 'already_applied'
    assert len(fake.subs['sub_1']['discounts']) == 1


def test_claim_landed_but_response_lost_continues_to_discount(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub()])
    fake.fail_once['cus'] = 'after'
    assert ro.accept('sub_1').eligible
    assert fake.discounted() == ['sub_1']


def test_claim_cached_500_leaves_nothing_redeemed_and_never_retries_blind(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub(), _sub(id='sub_2')])
    fake.fail_once['cus'] = 'before'
    with pytest.raises(ValueError, match='unavailable'):
        ro.accept('sub_1')
    # The same per-customer key replays the cached 500: still unclaimed, still undiscounted.
    with pytest.raises(ValueError, match='unavailable'):
        ro.accept('sub_1')
    # Another subscription cannot slip through on the same key.
    with pytest.raises(ValueError, match='already_used|unavailable'):
        ro.accept('sub_2')
    assert fake.discounted() == [] and not fake.customers['cus_1']['metadata'].get(offer_redemption.STAY_CLAIM)
    assert fake.locks == {}


def test_request_paused_after_its_first_read_sees_the_other_redemption(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub(cancel_at_period_end=True)])
    real_acquire = fake.acquire
    state = {}

    def acquire_after_b_finishes(cid):
        # A has done its unlocked subscription read; B redeems end to end and releases.
        if 'b' not in state:
            state['b'] = 'running'
            monkeypatch.setattr(offer_redemption, 'acquire_lock', real_acquire)
            state['b'] = ro.accept('sub_1').reason
        return real_acquire(cid)

    monkeypatch.setattr(offer_redemption, 'acquire_lock', acquire_after_b_finishes)
    assert ro.accept('sub_1').reason == 'already_applied'  # request A
    assert state['b'] == 'eligible'
    assert sum(1 for c in fake.calls if c[0] == 'sub' and 'discounts' in c[2]) == 1
    assert len(fake.subs['sub_1']['discounts']) == 1


def test_worker_that_outlives_its_lease_after_reading_writes_nothing(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub(cancel_at_period_end=True)])
    state = {}

    def a_stalls_past_its_lease():
        # A has done its in-lease reads; its lease expires and B redeems the same subscription.
        fake.expire_lease('cus_1')
        state['b'] = ro.accept('sub_1').reason
        # The customer cancels again after taking the offer.
        fake.subs['sub_1']['cancel_at_period_end'] = True

    fake.before_write = a_stalls_past_its_lease
    with pytest.raises(ValueError, match='lease_lost'):
        ro.accept('sub_1')  # request A

    assert state['b'] == 'eligible'
    assert sum(1 for c in fake.calls if c[0] == 'sub' and 'discounts' in c[2]) == 1
    assert fake.subs['sub_1']['cancel_at_period_end'] is True  # no stale write undid the new cancel


def test_real_hold_renews_only_for_the_owner(monkeypatch):
    calls = []

    class FakeRedis:
        def __init__(self, owner):
            self.owner = owner

        def eval(self, script, n, key, token, ttl):
            calls.append((key, token, ttl, 'expire' in script))
            return 1 if token == self.owner else 0

    import database.redis_db as redis_db

    monkeypatch.setattr(redis_db, 'r', FakeRedis('tok'))
    offer_redemption.hold_lock('cus_1', 'tok')
    with pytest.raises(ValueError, match='lease_lost'):
        offer_redemption.hold_lock('cus_1', 'stale')
    assert calls[0] == ('retention_offer:cus_1', 'tok', offer_redemption.LOCK_TTL_SECONDS, True)


def test_worker_resuming_after_its_lease_mid_write_replays_instead_of_reapplying(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub(cancel_at_period_end=True)])
    state = {}

    def a_pauses_inside_its_write():
        # A passed its lease check and is about to send the discount; it stalls past the lease.
        fake.expire_lease('cus_1')
        state['b'] = ro.accept('sub_1').reason  # B redeems the same subscription
        fake.subs['sub_1']['cancel_at_period_end'] = True  # then the reader cancels again

    fake.before_sub_modify = a_pauses_inside_its_write
    ro.accept('sub_1')  # request A resumes and sends its stale write

    assert state['b'] == 'eligible'
    applied = [c for c in fake.calls if c[0] == 'sub' and 'discounts' in c[2]]
    assert len({c[2]['idempotency_key'] for c in applied}) == 1  # Stripe replays A's request
    assert len(fake.subs['sub_1']['discounts']) == 1
    assert fake.subs['sub_1']['cancel_at_period_end'] is True  # the new cancellation survives


def test_repeat_request_after_a_later_cancellation_keeps_it_cancelled(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub(cancel_at_period_end=True)])
    assert ro.accept('sub_1').eligible
    fake.subs['sub_1']['cancel_at_period_end'] = True  # the reader cancels after taking the offer
    assert ro.accept('sub_1').reason == 'already_applied'
    assert fake.subs['sub_1']['cancel_at_period_end'] is True


def test_endpoint_repeat_after_cancel_keeps_stripe_and_firestore_cancelled(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub(cancel_at_period_end=True)])
    stored = {'stripe_subscription_id': 'sub_1', 'cancel_at_period_end': True}

    class _Sub:
        def __init__(self):
            self.stripe_subscription_id = stored['stripe_subscription_id']
            self.cancel_at_period_end = stored['cancel_at_period_end']

        def model_dump(self):
            return {
                'stripe_subscription_id': self.stripe_subscription_id,
                'cancel_at_period_end': self.cancel_at_period_end,
            }

    monkeypatch.setattr(router.users_db, 'get_user_subscription', lambda uid: _Sub())
    monkeypatch.setattr(router.users_db, 'update_user_subscription', lambda uid, data: stored.update(data))

    assert router.accept_retention_offer_endpoint(uid='uid').eligible
    assert fake.subs['sub_1']['cancel_at_period_end'] is False
    assert stored['cancel_at_period_end'] is True  # the endpoint never writes it; the webhook syncs
    stored['cancel_at_period_end'] = False  # Stripe's customer.subscription.updated webhook

    # The reader cancels again: Stripe and Firestore both record it.
    fake.subs['sub_1']['cancel_at_period_end'] = True
    stored['cancel_at_period_end'] = True

    router.accept_retention_offer_endpoint(uid='uid')  # repeated acceptance
    assert fake.subs['sub_1']['cancel_at_period_end'] is True
    assert stored['cancel_at_period_end'] is True


def test_endpoint_stale_acceptance_resuming_mid_write_keeps_both_stores_cancelled(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_sub(cancel_at_period_end=True)])
    stored = {'stripe_subscription_id': 'sub_1', 'cancel_at_period_end': True}
    writes = []

    class _Sub:
        def __init__(self):
            self.stripe_subscription_id = stored['stripe_subscription_id']
            self.cancel_at_period_end = stored['cancel_at_period_end']

        def model_dump(self):
            return {
                'stripe_subscription_id': self.stripe_subscription_id,
                'cancel_at_period_end': self.cancel_at_period_end,
            }

    def update(uid, data):
        writes.append(dict(data))
        stored.update(data)

    monkeypatch.setattr(router.users_db, 'get_user_subscription', lambda uid: _Sub())
    monkeypatch.setattr(router.users_db, 'update_user_subscription', update)
    state = {}

    def a_pauses_before_its_write():
        fake.expire_lease('cus_1')
        state['b'] = router.accept_retention_offer_endpoint(uid='uid').eligible  # B redeems
        # The reader cancels again; Stripe and Firestore both record it.
        fake.subs['sub_1']['cancel_at_period_end'] = True
        stored['cancel_at_period_end'] = True
        writes.clear()

    fake.before_sub_modify = a_pauses_before_its_write
    router.accept_retention_offer_endpoint(uid='uid')  # request A resumes with its stale snapshot

    assert state['b'] is True
    assert fake.subs['sub_1']['cancel_at_period_end'] is True
    assert stored['cancel_at_period_end'] is True
    assert writes == []  # A never rewrote the record from its earlier snapshot
    assert len(fake.subs['sub_1']['discounts']) == 1


def _once_prepaid_sub(**over):
    # A "first month included" (once) prepaid plan after its first invoice: no discount left,
    # cancel_at set at the term end, and the redeem marker on the subscription.
    return _sub(
        discounts=[],
        cancel_at=1_900_000_000,
        cancel_at_period_end=False,
        metadata={'uid': 'u1', 'prepaid_code_redemption': '1'},
        **over,
    )


def test_a_prepaid_subscription_is_never_offered_the_stay_discount():
    offer = ro.evaluate(_once_prepaid_sub(), _customer())
    assert not offer.eligible and offer.reason == 'prepaid'
    # Only the exact marker counts; an ordinary subscription stays eligible.
    assert ro.evaluate(_sub(metadata={'prepaid_code_redemption': '0'}), _customer()).eligible


def test_accepting_the_stay_offer_on_a_prepaid_subscription_changes_nothing(monkeypatch):
    fake = _FakeStripe(monkeypatch, [_once_prepaid_sub()])
    with pytest.raises(ValueError, match='prepaid'):
        ro.accept('sub_1')
    assert fake.calls == []  # no claim, no discount, cancel_at untouched
    assert fake.subs['sub_1']['cancel_at'] == 1_900_000_000


@pytest.mark.parametrize(
    'customer_metadata,sub_metadata',
    [
        ({offer_redemption.CANCEL_CLAIM: 'sub_1'}, {}),
        ({offer_redemption.CANCEL_CLAIM: 'sub_old'}, {}),
        ({}, {offer_redemption.CANCEL_APPLIED: 'trial_extension'}),
    ],
)
def test_cancel_offer_blocks_display_and_accept_of_stay_offer(monkeypatch, customer_metadata, sub_metadata):
    fake = _FakeStripe(monkeypatch, [_sub(metadata=sub_metadata, cancel_at_period_end=True)])
    fake.customers['cus_1']['metadata'] = customer_metadata
    monkeypatch.setattr(
        router.users_db, 'get_user_subscription', lambda uid: SimpleNamespace(stripe_subscription_id='sub_1')
    )
    assert router.get_retention_offer_endpoint(uid='uid').eligible is False
    with pytest.raises(router.HTTPException) as err:
        router.accept_retention_offer_endpoint(uid='uid')
    assert err.value.status_code == 409 and 'already_used' in err.value.detail
    assert fake.calls == [] and fake.coupons == {}
    assert fake.subs['sub_1']['cancel_at_period_end']


def test_stay_coupon_reconciliation_cannot_claim_over_pending_cancel_offer(monkeypatch):
    sub = _sub(discounts=[{'coupon': {'id': ro.COUPON_ID}}])
    fake = _FakeStripe(monkeypatch, [sub])
    fake.customers['cus_1']['metadata'][offer_redemption.CANCEL_CLAIM] = 'sub_1'
    with pytest.raises(ValueError, match='already_used'):
        ro.accept('sub_1')
    assert fake.calls == []


def test_contending_offers_share_lease_and_stripe_claim_after_expiry(monkeypatch):
    monkeypatch.setattr(cancel_flow_offer.time, 'time', lambda: 1_800_000_000)
    trial = _sub(id='sub_trial', status='trialing', trial_end=1_800_432_000, currency='usd')
    trial['items']['data'][0]['price']['id'] = 'price_month'
    fake = _FakeStripe(monkeypatch, [_sub(), trial])
    monkeypatch.setattr(cancel_flow_offer, '_plan_prices', lambda: ('price_month', 'price_year'))
    monkeypatch.setattr(cancel_flow_offer, 'arm_for', lambda uid: cancel_flow_offer.OFFER)
    monkeypatch.setattr(
        ro.stripe.Charge,
        'list',
        lambda **kw: ro.stripe.ListObject.construct_from({'object': 'list', 'data': [], 'has_more': False}, None),
    )
    rule = omi_flags.Resolved(enabled=True, payload='{"exclusive_with":[]}')

    def only_this_rule(key, uid):
        return rule if key == cancel_flow_offer.OFFER_FLAG_KEY else None

    def take_cancel_offer():
        return cancel_flow_offer.accept('uid', 'sub_trial', 'other', only_this_rule, dict)

    def delayed_stay_claim(cid, **params):
        with pytest.raises(ValueError, match='in_progress'):
            take_cancel_offer()
        fake.expire_lease(cid)
        monkeypatch.setattr(ro.stripe.Customer, 'modify', fake.cus_modify)
        assert take_cancel_offer().offer == cancel_flow_offer.TRIAL_EXTENSION
        return fake.cus_modify(cid, **params)

    monkeypatch.setattr(ro.stripe.Customer, 'modify', delayed_stay_claim)
    with pytest.raises(ValueError, match='already_used'):
        ro.accept('sub_1')
    assert fake.customers['cus_1']['metadata'] == {offer_redemption.CANCEL_CLAIM: 'sub_trial'}
    assert fake.discounted() == []
    assert [sid for kind, sid, _ in fake.calls if kind == 'sub'] == ['sub_trial']
