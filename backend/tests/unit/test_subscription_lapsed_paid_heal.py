"""A paid plan whose stored period passed must heal from Stripe like a Basic one.

A Neo subscriber paid every month through Sept 17, yet read as Free in October:
`get_user_valid_subscription` treats a lapsed stored period as Basic, but the
read-time Stripe heal only ran for records stored as `basic`, so a missed
renewal webhook never repaired.
"""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from models.users import PlanType, Subscription, SubscriptionStatus
from utils import subscription as subscription_utils

NOW = int(datetime.now(timezone.utc).timestamp())


def _stored(plan: PlanType, period_end: int | None) -> Subscription:
    return Subscription(
        plan=plan,
        status=SubscriptionStatus.active,
        current_period_end=period_end,
        stripe_subscription_id='sub_neo',
    )


def _heal(monkeypatch, stored: Subscription, stripe_active: Subscription | None, elsewhere=None):
    writes = []
    lookups = []
    monkeypatch.setattr(subscription_utils.stripe_uid_heal, 'claim', lambda uid: True)
    monkeypatch.setattr(subscription_utils, '_find_active_paid_subscription_by_uid', lambda uid: elsewhere)

    monkeypatch.setattr(subscription_utils.users_db, 'get_stripe_customer_id', lambda uid: 'cus_fixture')
    monkeypatch.setattr(
        subscription_utils,
        '_find_active_paid_subscription_for_customer',
        lambda uid, customer_id: lookups.append(uid) or stripe_active,
    )

    def save(uid, data, *, stripe_write):
        assert stripe_write.previous is stored and stripe_write.previous_customer == 'cus_fixture'
        if stripe_write.customer:
            writes.append(stripe_write.customer)
        writes.append((uid, data))
        return 'applied'

    monkeypatch.setattr(subscription_utils.users_db, 'update_user_subscription', save)
    monkeypatch.setattr(subscription_utils.stripe.Subscription, 'retrieve', lambda sub_id: None)
    result = asyncio.run(subscription_utils.reconcile_basic_plan_with_stripe('uid-1', stored))
    return result, writes, lookups


def test_lapsed_paid_period_heals_from_the_active_stripe_subscription(monkeypatch):
    renewed = _stored(PlanType.unlimited, NOW + 30 * 86400)
    result, writes, _ = _heal(monkeypatch, _stored(PlanType.unlimited, NOW - 86400), renewed)

    assert result is renewed
    assert writes == [('uid-1', renewed.model_dump())]


def test_current_paid_period_never_calls_stripe(monkeypatch):
    stored = _stored(PlanType.unlimited, NOW + 86400)
    result, writes, lookups = _heal(monkeypatch, stored, _stored(PlanType.unlimited, NOW + 30 * 86400))

    assert result is stored
    assert writes == [] and lookups == []


def test_lapsed_paid_with_nothing_active_in_stripe_is_left_alone(monkeypatch):
    stored = _stored(PlanType.unlimited, NOW - 86400)
    result, writes, lookups = _heal(monkeypatch, stored, None)

    assert result is stored
    assert writes == [] and lookups == ['uid-1']


def test_lapsed_paid_heals_from_stripe_subscription_id_directly(monkeypatch):
    stored = _stored(PlanType.unlimited, NOW - 86400)
    writes = []
    saved_customer = []

    class FakeStripeSub:
        def to_dict(self):
            return {
                'id': 'sub_neo',
                'metadata': {'uid': 'uid-neo'},
                'status': 'active',
                'current_period_end': NOW + 30 * 86400,
                'current_period_start': NOW - 86400,
                'items': {'data': [{'price': {'id': 'price_1RrxXL1F8wnoWYvwIddzR902'}}]},
                'customer': 'cus_neo_vip',
            }

    monkeypatch.setattr(subscription_utils.stripe.Subscription, 'retrieve', lambda sub_id: FakeStripeSub())

    def save(uid, data, *, stripe_write):
        assert stripe_write.previous is stored and stripe_write.previous_customer == 'cus_fixture'
        saved_customer.append((uid, stripe_write.customer))
        writes.append((uid, data))
        return 'applied'

    monkeypatch.setattr(subscription_utils.users_db, 'update_user_subscription', save)
    # Ensure fallback customer listing is never needed
    monkeypatch.setattr(subscription_utils.users_db, 'get_stripe_customer_id', lambda uid: 'cus_fixture')
    monkeypatch.setattr(
        subscription_utils,
        '_find_active_paid_subscription_for_customer',
        lambda uid, customer_id: None,
    )

    result = asyncio.run(subscription_utils.reconcile_basic_plan_with_stripe('uid-neo', stored))
    assert result.current_period_end == NOW + 30 * 86400
    assert result.plan == PlanType.unlimited
    assert result.status == SubscriptionStatus.active
    assert len(writes) == 1
    assert saved_customer == [('uid-neo', 'cus_neo_vip')]


def test_lapsed_paid_stripe_retrieve_fails_falls_back_to_customer_search(monkeypatch):
    stored = _stored(PlanType.unlimited, NOW - 86400)
    renewed = _stored(PlanType.unlimited, NOW + 30 * 86400)
    writes = []
    lookups = []

    def mock_retrieve(sub_id):
        raise RuntimeError("Stripe API down")

    monkeypatch.setattr(subscription_utils.stripe.Subscription, 'retrieve', mock_retrieve)
    monkeypatch.setattr(subscription_utils.users_db, 'get_stripe_customer_id', lambda uid: 'cus_fixture')
    monkeypatch.setattr(
        subscription_utils,
        '_find_active_paid_subscription_for_customer',
        lambda uid, customer_id: lookups.append(uid) or renewed,
    )
    monkeypatch.setattr(
        subscription_utils.users_db,
        'update_user_subscription',
        lambda uid, data, *, stripe_write: writes.append((uid, data)) or 'applied',
    )

    result = asyncio.run(subscription_utils.reconcile_basic_plan_with_stripe('uid-fallback', stored))
    assert result is renewed
    assert lookups == ['uid-fallback']
    assert writes == [('uid-fallback', renewed.model_dump())]


def test_lapsed_paid_canceled_in_stripe_falls_back_to_customer_search(monkeypatch):
    stored = _stored(PlanType.unlimited, NOW - 86400)
    writes = []
    lookups = []

    class FakeCanceledSub:
        def to_dict(self):
            return {
                'status': 'canceled',
                'current_period_end': NOW + 30 * 86400,
                'items': {'data': [{'price': {'id': 'price_1RrxXL1F8wnoWYvwIddzR902'}}]},
                'customer': 'cus_neo_canceled',
            }

    monkeypatch.setattr(subscription_utils.stripe.Subscription, 'retrieve', lambda sub_id: FakeCanceledSub())
    monkeypatch.setattr(subscription_utils.users_db, 'get_stripe_customer_id', lambda uid: 'cus_fixture')
    monkeypatch.setattr(
        subscription_utils,
        '_find_active_paid_subscription_for_customer',
        lambda uid, customer_id: lookups.append(uid) or None,
    )
    monkeypatch.setattr(
        subscription_utils.users_db,
        'update_user_subscription',
        lambda uid, data, *, stripe_write: writes.append((uid, data)) or 'applied',
    )

    result = asyncio.run(subscription_utils.reconcile_basic_plan_with_stripe('uid-canceled', stored))
    assert result is stored
    assert lookups == ['uid-canceled']
    assert writes == []


class _StripeSub:
    def __init__(self, **fields):
        self.fields = fields

    def to_dict(self):
        return self.fields

    def get(self, key, default=None):
        return self.fields.get(key, default)


def _live(sub_id='sub_elsewhere', customer='cus_second', uid='uid-1', status='active', app_id=None):
    metadata = {'uid': uid, **({'app_id': app_id} if app_id else {})}
    return _StripeSub(
        id=sub_id,
        status=status,
        customer=customer,
        metadata=metadata,
        current_period_end=NOW + 300 * 86400,
        current_period_start=NOW - 65 * 86400,
        items={'data': [{'price': {'id': 'price_1RrxXL1F8wnoWYvwIddzR902'}}]},
    )


def test_owner_paying_on_a_second_customer_heals_and_adopts_that_customer(monkeypatch):
    """#27876: the stored customer has nothing active, the owner pays on another one."""
    stored = Subscription(plan=PlanType.basic, stripe_subscription_id='sub_old_canceled')
    elsewhere = (_stored(PlanType.unlimited, NOW + 300 * 86400), 'cus_second')
    result, writes, lookups = _heal(monkeypatch, stored, None, elsewhere)

    assert result is elsewhere[0]
    assert writes == ['cus_second', ('uid-1', elsewhere[0].model_dump())]
    assert lookups == ['uid-1']


@pytest.mark.parametrize('status', ['active', 'trialing'])
def test_uid_search_projects_the_paid_subscription_and_its_customer(monkeypatch, status):
    monkeypatch.setattr(
        subscription_utils.stripe_uid_heal,
        'search_active',
        lambda uid: [_live('sub_other_owner', uid='someone-else'), _live(status=status)],
    )
    monkeypatch.setattr(subscription_utils.stripe.Subscription, 'retrieve', lambda sid: _live(status=status))
    subscription, customer = subscription_utils._find_active_paid_subscription_by_uid('uid-1')
    assert (subscription.stripe_subscription_id, customer) == ('sub_elsewhere', 'cus_second')
    assert subscription.plan != PlanType.basic and subscription.status == SubscriptionStatus.active


def test_search_keeps_live_omi_plans_only_and_reads_a_full_page(monkeypatch):
    """#27914 review: trialing counts, creator-app purchases share metadata.uid and must not crowd it out."""
    heal = subscription_utils.stripe_uid_heal
    calls = []
    found = [
        _live('sub_app', app_id='app-1'),
        _live('sub_ended', status='canceled'),
        _live('sub_trial', status='trialing'),
        _live('sub_paid'),
    ]

    def search(legacy, service, operation, **params):
        calls.append((service, operation, params))
        return SimpleNamespace(data=found)

    monkeypatch.setattr(heal, 'stripe_read', search)
    assert [sub.get('id') for sub in heal.search_active('uid-1')] == ['sub_trial', 'sub_paid']
    assert calls == [('subscriptions', 'search', {'query': "metadata['uid']:'uid-1'", 'limit': 100})]


def test_heal_claims_before_searching_and_a_failed_search_changes_nothing(monkeypatch):
    stored = Subscription(plan=PlanType.basic, stripe_subscription_id='sub_old_canceled')
    searches = []
    monkeypatch.setattr(subscription_utils.users_db, 'get_stripe_customer_id', lambda uid: 'cus_fixture')
    monkeypatch.setattr(subscription_utils, '_find_active_paid_subscription_for_customer', lambda uid, cus: None)
    monkeypatch.setattr(subscription_utils.stripe.Subscription, 'retrieve', lambda sub_id: None)
    monkeypatch.setattr(subscription_utils.stripe_uid_heal, 'claim', lambda uid: False)
    monkeypatch.setattr(subscription_utils.stripe_uid_heal, 'search_active', lambda uid: searches.append(uid) or [])
    assert asyncio.run(subscription_utils.reconcile_basic_plan_with_stripe('uid-1', stored)) is stored
    assert searches == []

    def down(uid):
        raise subscription_utils.stripe.error.APIConnectionError('down')

    monkeypatch.setattr(subscription_utils.stripe_uid_heal, 'search_active', down)
    assert subscription_utils._find_active_paid_subscription_by_uid('uid-1') is None


class _Redis:
    def __init__(self, error=None):
        self.keys = {}
        self.error = error

    def set(self, key, value, nx=False, ex=None):
        if self.error:
            raise self.error
        if nx and key in self.keys:
            return None
        self.keys[key] = (value, ex)
        return True


def test_claim_allows_one_search_per_owner_per_day_and_honours_the_kill_switch(monkeypatch):
    heal = subscription_utils.stripe_uid_heal
    redis = _Redis()
    monkeypatch.setattr(heal.redis_db, 'request_deadline_redis_client', lambda: redis)
    monkeypatch.delenv(heal.GUARD, raising=False)
    assert heal.claim('uid-1') is True
    assert heal.claim('uid-1') is False
    assert redis.keys['billing:uid_heal:uid-1'][1] == heal.INTERVAL_SECONDS
    monkeypatch.setenv(heal.GUARD, 'false')
    assert heal.claim('uid-2') is False and 'billing:uid_heal:uid-2' not in redis.keys


def test_claim_skips_the_search_when_redis_is_down(monkeypatch):
    heal = subscription_utils.stripe_uid_heal
    fallbacks = []
    monkeypatch.delenv(heal.GUARD, raising=False)
    monkeypatch.setattr(heal.redis_db, 'request_deadline_redis_client', lambda: _Redis(error=ConnectionError('down')))
    monkeypatch.setattr(heal, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs['to_mode']))
    assert heal.claim('uid-1') is False
    assert fallbacks == ['skip_search']


def test_search_query_escapes_the_uid():
    assert subscription_utils.stripe_uid_heal.query("a'b") == "metadata['uid']:'a\\'b'"


def test_claim_uses_the_bounded_client_inside_the_billing_scope(monkeypatch):
    """#27914 review F2: inside read_billing_db's bounded scope the claim must use the 1s-bounded client."""
    heal = subscription_utils.stripe_uid_heal
    bounded, shared = _Redis(), _Redis()
    monkeypatch.delenv(heal.GUARD, raising=False)
    monkeypatch.setattr(heal.redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', bounded)
    monkeypatch.setattr(heal.redis_db, 'r', shared)
    with heal.redis_db.bounded_redis():
        assert heal.claim('uid-1') is True
    assert 'billing:uid_heal:uid-1' in bounded.keys and not shared.keys
