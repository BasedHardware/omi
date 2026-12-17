"""Shopify prepaid Omi Pro grants (SCA-9589): HMAC webhooks, kill-switch modes, multi-unit orders,
claim email idempotency, 1-tap token claim, verified-email auto-claim and refund revocation."""

import asyncio
import base64
import hashlib
import hmac
import json
import os
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from fastapi import HTTPException  # noqa: E402
from google.api_core.exceptions import AlreadyExists  # noqa: E402

from config import shopify_prepaid_grant as grant_config  # noqa: E402
from config.subscription_promo import normalize_subscription_promo  # noqa: E402
from database import shopify_prepaid_grants as grants_db  # noqa: E402
from models.users import PlanType  # noqa: E402
from routers import shopify_prepaid as route  # noqa: E402
from tests.unit.fixtures.strict_firestore_transaction import (  # noqa: E402
    StrictFirestore,
    StrictFirestoreCollection,
    StrictFirestoreDocument,
    StrictFirestoreSnapshot,
)
from utils import shopify_prepaid_grants as grants  # noqa: E402

SECRET = 'shpss_test_secret'
UID = 'buyer-uid'
OTHER = 'other-uid'
EMAIL = 'Buyer@Example.com '
NOW = datetime.now(timezone.utc)


class _EqualityQuery:
    def __init__(self, database, path, field, value):
        self._database, self._path, self._field, self._value = database, path, field, value
        self._limit = None

    def limit(self, count):
        self._limit = count
        return self

    def stream(self):
        rows = []
        for path, data in sorted(self._database.rows.items()):
            if path[:-1] == self._path and data.get(self._field) == self._value:
                snapshot = StrictFirestoreSnapshot(data)
                snapshot.id = path[-1]
                rows.append(snapshot)
        return iter(rows[: self._limit])


class _GrantDocument(StrictFirestoreDocument):
    def create(self, data):
        if self.path in self._database.rows:
            raise AlreadyExists('exists')
        super().create(data)

    def set(self, data):
        self._database.rows[self.path] = deepcopy(data)

    def update(self, patch):
        self._database.rows[self.path].update(deepcopy(patch))


class _GrantCollection(StrictFirestoreCollection):
    def document(self, name):
        return _GrantDocument(self._database, (*self._path, name))

    def where(self, *args, filter=None):
        assert filter.op_string == '==', 'single-field equality only (no composite index)'
        return _EqualityQuery(self._database, self._path, filter.field_path, filter.value)


class GrantStore(StrictFirestore):
    """StrictFirestore (read-before-write transactions) plus single-field equality queries on grants."""

    def collection(self, name):
        if name == grants_db.COLLECTION:
            return _GrantCollection(self, (name,))
        return super().collection(name)

    def grants(self):
        return {path[-1]: data for path, data in self.rows.items() if path[0] == grants_db.COLLECTION}


@pytest.fixture
def env(monkeypatch):
    store = GrantStore({('users', UID): {'subscription': {'plan': 'basic', 'status': 'active'}}})
    emails, credits, unlocks = [], [], []
    monkeypatch.setattr(grants_db, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(grants_db, 'writing', lambda family, uid: nullcontext())
    monkeypatch.setattr(grants_db, 'claim_auto_check_slot', lambda uid: True)
    monkeypatch.setattr(grants, 'set_credits_invalidation_signal', credits.append)
    for module in (grants.conversations_db, grants.memories_db, grants.action_items_db):
        for name in ('unlock_all_conversations', 'unlock_all_memories', 'unlock_all_action_items'):
            if hasattr(module, name):
                monkeypatch.setattr(module, name, lambda uid, name=name: unlocks.append((name, uid)))

    def post(url, json=None, headers=None, timeout=None):
        emails.append({'url': url, 'json': json, 'headers': headers})
        return SimpleNamespace(status_code=200, text='{}')

    monkeypatch.setattr(grants.httpx, 'post', post)
    monkeypatch.setenv('RESEND_API_KEY', 're_test')
    monkeypatch.setenv(grant_config.SECRET_ENV, SECRET)
    monkeypatch.setenv(grant_config.ENV, 'pilot')
    users = {UID: {'email': EMAIL.strip(), 'email_verified': True}}
    monkeypatch.setattr(grants, 'get_user_from_uid', lambda uid: users.get(uid))
    return SimpleNamespace(store=store, emails=emails, credits=credits, unlocks=unlocks, users=users)


def sign(body: bytes, secret: str = SECRET) -> str:
    return base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()


def order(*items, order_id=5550001, email=EMAIL):
    return {'id': order_id, 'name': '#1042', 'email': email, 'line_items': list(items)}


def item(sku, line_id, quantity=1):
    return {'id': line_id, 'sku': sku, 'quantity': quantity}


def paid(payload):
    body = json.dumps(payload).encode()
    return grants.process_orders_paid(body, sign(body))


def refunded(payload):
    body = json.dumps(payload).encode()
    return grants.process_orders_refunded(body, sign(body))


def token_from(email):
    html = email['json']['html']
    return html.split('token=', 1)[1].split('"', 1)[0]


# --- switch ---------------------------------------------------------------------------------------


def test_mode_defaults_off_and_unknown_is_off():
    assert grant_config.mode({}) == 'off'
    assert grant_config.mode({grant_config.ENV: 'ON '}) == 'on'
    assert grant_config.mode({grant_config.ENV: 'yes'}) == 'off'
    assert grant_config.eligible_skus('off') == frozenset()


def test_off_reads_nothing(monkeypatch, env):
    monkeypatch.setenv(grant_config.ENV, 'off')
    monkeypatch.setattr(grants_db, 'get_firestore_client', lambda: pytest.fail('off must not read Firestore'))
    assert paid(order(item('omi-q4-free-month', 1))) == {'status': 'disabled'}
    assert grants.process_orders_refunded(b'{}', None) == {'status': 'disabled'}
    assert grants.auto_claim_for_user(UID) is False
    assert env.emails == []


# --- HMAC -----------------------------------------------------------------------------------------


def test_hmac_valid_invalid_missing(env):
    body = json.dumps(order(item('omi-q4-free-month', 1))).encode()
    assert grant_config.verify_hmac(body, sign(body), SECRET)
    for header in (None, '', sign(body, 'wrong'), sign(body + b' ')):
        with pytest.raises(grants.WebhookError) as error:
            grants.process_orders_paid(body, header)
        assert error.value.status_code == 401
    assert env.store.grants() == {}


def test_secret_unset_is_503_when_not_off(monkeypatch, env):
    monkeypatch.delenv(grant_config.SECRET_ENV)
    body = json.dumps(order(item('omi-q4-free-month', 1))).encode()
    with pytest.raises(grants.WebhookError) as error:
        grants.process_orders_paid(body, sign(body))
    assert error.value.status_code == 503


# --- orders/paid ----------------------------------------------------------------------------------


def test_shadow_records_without_email_or_claim(monkeypatch, env):
    monkeypatch.setenv(grant_config.ENV, 'shadow')
    assert paid(order(item('omi-q4-free-month', 1))) == {'status': 'recorded', 'grants': 1}
    [(grant_id, grant)] = env.store.grants().items()
    assert grant['shadow'] is True and grant['mode'] == 'shadow' and grant['status'] == 'unclaimed'
    assert env.emails == []
    assert grants.auto_claim_for_user(UID) is False  # logs the match only
    assert env.store.grants()[grant_id]['status'] == 'unclaimed'
    assert 'subscription_promo' not in env.store.rows[('users', UID)]


def test_pilot_multi_unit_order_grants_each_unit_and_emails_once_each(env):
    result = paid(
        order(
            item('omi-q4-free-month', 11, quantity=2),
            item('omi-q4-free-month-2', 12),
            item('omi-necklace', 13),
        )
    )
    assert result == {'status': 'recorded', 'grants': 3}
    stored = env.store.grants()
    assert sorted(stored) == ['5550001_11_1', '5550001_11_2', '5550001_12_1']
    for grant in stored.values():
        assert grant['plan'] == 'unlimited_v2' and grant['days'] == 30 and grant['order_id'] == '5550001'
        assert grant['email_hash'] == hashlib.sha256(b'buyer@example.com').hexdigest()
        assert grant['email_status'] == 'sent' and grant['shadow'] is False
    keys = sorted(email['headers']['Idempotency-Key'] for email in env.emails)
    assert keys == ['shopify-grant-5550001_11_1', 'shopify-grant-5550001_11_2', 'shopify-grant-5550001_12_1']
    raw_tokens = [token_from(email) for email in env.emails]
    hashes = {grant['claim_token_hash'] for grant in stored.values()}
    assert {hashlib.sha256(t.encode()).hexdigest() for t in raw_tokens} == hashes
    dump = repr(env.store.rows)
    assert not any(t in dump for t in raw_tokens), 'raw claim token must never be stored'
    assert all(e['json']['html'].count('https://h.omi.me/claim-pro?token=') == 1 for e in env.emails)


def test_retried_webhook_creates_and_emails_nothing_new(env):
    payload = order(item('omi-q4-free-month', 11))
    paid(payload)
    first = deepcopy(env.store.grants())
    assert paid(payload) == {'status': 'recorded', 'grants': 0}
    assert env.store.grants() == first
    assert len(env.emails) == 1


def test_shadow_record_goes_live_on_redelivery(monkeypatch, env):
    monkeypatch.setenv(grant_config.ENV, 'shadow')
    payload = order(item('omi-q4-free-month', 11))
    paid(payload)
    monkeypatch.setenv(grant_config.ENV, 'pilot')
    assert paid(payload) == {'status': 'recorded', 'grants': 1}
    [grant] = env.store.grants().values()
    assert grant['shadow'] is False and len(env.emails) == 1


def test_pilot_ignores_non_pilot_skus_and_on_includes_them(monkeypatch, env):
    monkeypatch.setitem(grant_config.SKU_GRANTS, 'omi-other-month', ('unlimited_v2', 30))
    assert paid(order(item('omi-other-month', 1))) == {'status': 'ignored'}
    assert paid(order(item('omi-pro-1st-year', 2))) == {'status': 'ignored'}
    monkeypatch.setenv(grant_config.ENV, 'on')
    assert paid(order(item('omi-other-month', 1))) == {'status': 'recorded', 'grants': 1}
    assert 'omi-pro-1st-year' not in grant_config.SKU_GRANTS


def test_email_failure_keeps_grant_and_marks_it(monkeypatch, env):
    monkeypatch.setattr(grants.httpx, 'post', lambda *a, **k: SimpleNamespace(status_code=500, text='boom'))
    paid(order(item('omi-q4-free-month', 1)))
    [grant] = env.store.grants().values()
    assert grant['status'] == 'unclaimed' and grant['email_status'] == 'failed'


# --- 1-tap token claim ----------------------------------------------------------------------------


def _one_grant(env):
    paid(order(item('omi-q4-free-month', 1)))
    return token_from(env.emails[-1]), next(iter(env.store.grants()))


def test_token_claim_success_and_same_user_retry(env):
    token, grant_id = _one_grant(env)
    result = grants.claim_with_token(UID, token)
    assert result['status'] == 'claimed' and result['plan'] == 'Omi Pro' and result['months'] == 1
    assert abs(result['ends_at'] - (NOW + timedelta(days=30)).timestamp()) < 120
    grant = env.store.grants()[grant_id]
    assert grant['status'] == 'claimed' and grant['claimed_by_uid'] == UID and grant['claim_method'] == 'token'
    promo = env.store.rows[('users', UID)]['subscription_promo']
    assert promo['source'] == 'shopify_prepaid_grant' and promo['shopify_grant_id'] == grant_id
    assert promo['shopify_order_id'] == '5550001'
    assert normalize_subscription_promo(promo)['plan'] == 'unlimited_v2'
    assert env.credits == [UID] and len(env.unlocks) == 3
    assert grants.claim_with_token(UID, token) == result
    assert env.store.transactions and all(not t.deletes for t in env.store.transactions)


def test_token_claim_other_user_is_already_claimed(env):
    token, _ = _one_grant(env)
    grants.claim_with_token(UID, token)
    with pytest.raises(grants.ClaimError) as error:
        grants.claim_with_token(OTHER, token)
    assert (error.value.status_code, error.value.reason) == (409, 'already_claimed')


def test_token_claim_refuses_live_paid_plan(env):
    token, grant_id = _one_grant(env)
    future = int((NOW + timedelta(days=10)).timestamp())
    env.store.rows[('users', UID)]['subscription'] = {
        'plan': 'unlimited',
        'status': 'active',
        'current_period_end': future,
    }
    with pytest.raises(grants.ClaimError) as error:
        grants.claim_with_token(UID, token)
    assert (error.value.status_code, error.value.reason) == (409, 'has_plan')
    assert env.store.grants()[grant_id]['status'] == 'unclaimed'


def test_token_claim_refuses_unexpired_promo(env):
    token, _ = _one_grant(env)
    env.store.rows[('users', UID)]['subscription_promo'] = {
        'plan': 'unlimited_v2',
        'status': 'active',
        'expires_at': NOW + timedelta(days=5),
    }
    with pytest.raises(grants.ClaimError) as error:
        grants.claim_with_token(UID, token)
    assert error.value.reason == 'has_plan'


def test_token_claim_revoked_and_invalid(env):
    token, grant_id = _one_grant(env)
    refunded(order(item('omi-q4-free-month', 1)))
    with pytest.raises(grants.ClaimError) as error:
        grants.claim_with_token(UID, token)
    assert (error.value.status_code, error.value.reason) == (409, 'grant_revoked')
    with pytest.raises(grants.ClaimError) as error:
        grants.claim_with_token(UID, 'not-a-real-token')
    assert (error.value.status_code, error.value.reason) == (400, 'invalid_token')


@pytest.mark.parametrize('mode_value', ['off', 'shadow'])
def test_claim_route_is_404_unless_live(monkeypatch, env, mode_value):
    monkeypatch.setenv(grant_config.ENV, mode_value)
    monkeypatch.setattr(route.auth, 'check_rate_limit_inline', lambda *a: pytest.fail('no rate-limit read'))
    with pytest.raises(HTTPException) as error:
        route.claim_shopify_grant_endpoint(route.ShopifyGrantClaimRequest(token='x' * 32), uid=UID)
    assert (error.value.status_code, error.value.detail) == (404, 'Not Found')


def test_claim_route_maps_reasons_and_rate_limits(monkeypatch, env):
    calls = []
    monkeypatch.setattr(route.auth, 'check_rate_limit_inline', lambda key, policy: calls.append((key, policy)))
    with pytest.raises(HTTPException) as error:
        route.claim_shopify_grant_endpoint(route.ShopifyGrantClaimRequest(token='x' * 32), uid=UID)
    assert (error.value.status_code, error.value.detail) == (400, 'invalid_token')
    token, _ = _one_grant(env)
    body = route.claim_shopify_grant_endpoint(route.ShopifyGrantClaimRequest(token=token), uid=UID)
    assert body['status'] == 'claimed'
    assert calls == [(UID, 'payments:shopify_grant_claim')] * 2


# --- webhook routes -------------------------------------------------------------------------------


class _Request:
    def __init__(self, body):
        self._body = body

    async def body(self):
        return self._body


def test_webhook_route_off_skips_body_and_signature(monkeypatch, env):
    monkeypatch.setenv(grant_config.ENV, 'off')
    result = asyncio.run(route.shopify_orders_paid_webhook(_Request(b'not json'), None))
    assert result == {'status': 'disabled'}


def test_webhook_route_rejects_bad_signature_with_401(env):
    with pytest.raises(HTTPException) as error:
        asyncio.run(route.shopify_orders_paid_webhook(_Request(b'{"id": 1}'), 'bad'))
    assert error.value.status_code == 401


def test_webhook_route_records_grant(env):
    body = json.dumps(order(item('omi-q4-free-month', 1))).encode()
    result = asyncio.run(route.shopify_orders_paid_webhook(_Request(body), sign(body)))
    assert result == {'status': 'recorded', 'grants': 1}


# --- orders/refunded ------------------------------------------------------------------------------


def test_refund_revokes_unclaimed_grant(env):
    paid(order(item('omi-q4-free-month', 1)))
    assert refunded({'id': 5550001}) == {'status': 'revoked', 'grants': 1}
    [grant] = env.store.grants().values()
    assert grant['status'] == 'revoked'
    assert refunded({'order_id': 5550001}) == {'status': 'ignored', 'grants': 0}


def test_refund_revokes_claimed_promo_immediately(env):
    token, grant_id = _one_grant(env)
    grants.claim_with_token(UID, token)
    env.credits.clear()
    refunded({'id': 5550001})
    promo = env.store.rows[('users', UID)]['subscription_promo']
    assert promo['status'] == 'revoked' and promo['shopify_grant_id'] == grant_id
    assert normalize_subscription_promo(promo) is None
    assert env.store.grants()[grant_id]['status'] == 'revoked'
    assert env.credits == [UID]


def test_refund_never_touches_an_unrelated_plan_or_promo(env):
    token, grant_id = _one_grant(env)
    grants.claim_with_token(UID, token)
    paid_plan = {'plan': 'unlimited', 'status': 'active', 'current_period_end': 4102444800}
    other_promo = {'plan': 'plus', 'status': 'active', 'expires_at': NOW + timedelta(days=90), 'source': 'makuake'}
    env.store.rows[('users', UID)]['subscription'] = dict(paid_plan)
    env.store.rows[('users', UID)]['subscription_promo'] = dict(other_promo)
    env.credits.clear()
    refunded({'id': 5550001})
    assert env.store.rows[('users', UID)]['subscription'] == paid_plan
    assert env.store.rows[('users', UID)]['subscription_promo'] == other_promo
    assert env.store.grants()[grant_id]['status'] == 'revoked'
    assert env.credits == []


def test_partial_accessory_refund_preserves_free_month_while_hardware_refund_revokes(env):
    paid(order(item('omi', 10), item('watchband', 11), item('omi-q4-free-month', 12)))
    assert refunded(
        {'order_id': 5550001, 'refund_line_items': [{'line_item_id': 11, 'line_item': {'id': 11, 'sku': 'watchband'}}]}
    ) == {
        'status': 'ignored',
        'grants': 0,
    }
    [grant] = env.store.grants().values()
    assert grant['status'] == 'unclaimed'
    assert refunded(
        {'order_id': 5550001, 'refund_line_items': [{'line_item_id': 10, 'line_item': {'id': 10, 'sku': 'omi'}}]}
    ) == {
        'status': 'revoked',
        'grants': 1,
    }
    [grant] = env.store.grants().values()
    assert grant['status'] == 'revoked'


# --- verified-email auto-claim --------------------------------------------------------------------


def test_auto_claim_claims_oldest_matching_grant(env):
    paid(order(item('omi-q4-free-month', 1), order_id=2))
    paid(order(item('omi-q4-free-month', 1), order_id=1))
    stored = env.store.grants()
    stored['1_1_1']['created_at'] = NOW - timedelta(days=1)
    assert grants.auto_claim_for_user(UID) is True
    stored = env.store.grants()
    assert stored['1_1_1']['status'] == 'claimed' and stored['1_1_1']['claim_method'] == 'auto_email'
    assert stored['2_1_1']['status'] == 'unclaimed'
    assert env.store.rows[('users', UID)]['subscription_promo']['shopify_grant_id'] == '1_1_1'
    assert grants.auto_claim_for_user(UID) is False  # now has a plan: the second unit stays a gift


def test_auto_claim_skips_unverified_or_unknown_email(env):
    paid(order(item('omi-q4-free-month', 1)))
    env.users[UID]['email_verified'] = False
    assert grants.auto_claim_for_user(UID) is False
    assert grants.auto_claim_for_user('nobody') is False
    env.users[UID] = {'email': 'someone-else@example.com', 'email_verified': True}
    assert grants.auto_claim_for_user(UID) is False
    assert next(iter(env.store.grants().values()))['status'] == 'unclaimed'


def test_auto_claim_throttle_skips_lookup(monkeypatch, env):
    monkeypatch.setattr(grants_db, 'claim_auto_check_slot', lambda uid: False)
    monkeypatch.setattr(grants, 'get_user_from_uid', lambda uid: pytest.fail('throttled: no auth lookup'))
    assert grants.auto_claim_for_user(UID) is False


def _subscription_response(plan):
    return SimpleNamespace(subscription=SimpleNamespace(plan=plan))


def test_subscription_hook_off_or_paid_does_nothing(monkeypatch, env):
    from routers import users

    monkeypatch.setattr(users.shopify_prepaid_grants, 'auto_claim_for_user', lambda uid: pytest.fail('no lookup'))
    monkeypatch.setenv(grant_config.ENV, 'off')
    assert asyncio.run(users._auto_claim_shopify_grant(UID, _subscription_response(PlanType.basic))) is False
    monkeypatch.setenv(grant_config.ENV, 'pilot')
    assert asyncio.run(users._auto_claim_shopify_grant(UID, _subscription_response(PlanType.unlimited))) is False


def test_subscription_hook_fails_open(monkeypatch, env):
    from routers import users

    def boom(uid):
        raise RuntimeError('firestore down')

    monkeypatch.setattr(users.shopify_prepaid_grants, 'auto_claim_for_user', boom)
    assert asyncio.run(users._auto_claim_shopify_grant(UID, _subscription_response(PlanType.basic))) is False


def test_subscription_hook_claims_and_unlocks(monkeypatch, env):
    from routers import users

    paid(order(item('omi-q4-free-month', 1)))

    async def run():
        claimed = await users._auto_claim_shopify_grant(UID, _subscription_response(PlanType.basic))
        await asyncio.sleep(0.05)
        for _ in range(50):
            if env.unlocks:
                break
            await asyncio.sleep(0.02)
        return claimed

    assert asyncio.run(run()) is True
    assert env.store.rows[('users', UID)]['subscription_promo']['status'] == 'active'
    assert len(env.unlocks) == 3
