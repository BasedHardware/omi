"""Shopify prepaid Omi Pro grants (SCA-9589): HMAC webhooks, kill-switch modes, multi-unit orders,
claim email idempotency, 1-tap token claim, verified-email auto-claim and refund revocation."""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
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


_REAL_AUTO_CHECK_SLOT = grants_db.claim_auto_check_slot


def test_auto_check_throttle_fails_closed_when_redis_errors(monkeypatch):
    class Down:
        def set(self, *args, **kwargs):
            raise ConnectionError('redis down')

    monkeypatch.setattr(grants_db.redis_db, 'request_deadline_redis_client', lambda: Down())
    assert _REAL_AUTO_CHECK_SLOT(UID) is False


@pytest.fixture
def env(monkeypatch):
    store = GrantStore({('users', UID): {'subscription': {'plan': 'basic', 'status': 'active'}}})
    emails, credits, unlocks = [], [], []
    resend = SimpleNamespace(status_code=200)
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
        return SimpleNamespace(status_code=resend.status_code, text='{}')

    monkeypatch.setattr(grants.httpx, 'post', post)
    monkeypatch.setenv(grant_config.RESEND_KEY_ENV, 're_test')
    monkeypatch.delenv('RESEND_API_KEY', raising=False)
    monkeypatch.setenv(grant_config.SECRET_ENV, SECRET)
    monkeypatch.setenv(grant_config.ENV, 'pilot')
    users = {UID: {'email': EMAIL.strip(), 'email_verified': True}}
    monkeypatch.setattr(grants, 'get_user_from_uid', lambda uid: users.get(uid))
    return SimpleNamespace(store=store, emails=emails, credits=credits, unlocks=unlocks, users=users, resend=resend)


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


TOKEN_RE = re.compile(r'OMS-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}')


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
    assert asyncio.run(grants.auto_claim_for_user(UID)) is False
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
    from utils.executors import in_db_worker

    lookups = []
    monkeypatch.setattr(grants_db, 'claim_auto_check_slot', lambda uid: lookups.append(in_db_worker()) or True)
    assert asyncio.run(grants.auto_claim_for_user(UID)) is False  # logs the match only
    assert lookups == [True]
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
    keys = sorted(email['headers']['Idempotency-Key'].rsplit('-', 1)[0] for email in env.emails)
    assert keys == ['shopify-grant-5550001_11_1', 'shopify-grant-5550001_11_2', 'shopify-grant-5550001_12_1']
    raw_tokens = [token_from(email) for email in env.emails]
    assert all(TOKEN_RE.fullmatch(t) for t in raw_tokens)
    assert all(f'Enter code: <strong>{t}</strong>' in e['json']['html'] for t, e in zip(raw_tokens, env.emails))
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
    env.resend.status_code = 500
    payload = order(item('omi-q4-free-month', 1))
    with pytest.raises(grants.WebhookError) as error:
        paid(payload)
    assert error.value.status_code == 502  # Shopify redelivers
    [grant] = env.store.grants().values()
    assert grant['status'] == 'unclaimed' and grant['email_status'] == 'failed'
    lost_token = token_from(env.emails[0])

    # Redelivery mints a fresh token, overwrites the hash and sends again.
    env.resend.status_code = 200
    assert paid(payload) == {'status': 'recorded', 'grants': 0}
    [(grant_id, grant)] = env.store.grants().items()
    assert grant['email_status'] == 'sent' and len(env.emails) == 2
    fresh_token = token_from(env.emails[1])
    assert fresh_token != lost_token
    assert grant['claim_token_hash'] == hashlib.sha256(fresh_token.encode()).hexdigest()
    with pytest.raises(grants.ClaimError):
        grants.claim_with_token(UID, lost_token)
    assert grants.claim_with_token(UID, fresh_token)['status'] == 'claimed'


def test_overlapping_deliveries_never_mark_a_dead_token_sent(monkeypatch, env):
    payload = order(item('omi-q4-free-month', 1))
    real_send = grants.send_claim_email
    sends = []

    def send(grant_id, to_email, raw_token, **kwargs):
        sends.append(raw_token)
        if len(sends) == 1:
            # Delivery 1's send is in flight; delivery 2 rotates to token B and its send fails.
            env.resend.status_code = 500
            with pytest.raises(grants.WebhookError):
                paid(payload)
            env.resend.status_code = 200
        return real_send(grant_id, to_email, raw_token, **kwargs)

    monkeypatch.setattr(grants, 'send_claim_email', send)
    with pytest.raises(grants.WebhookError) as error:
        paid(payload)
    assert error.value.status_code == 502  # delivery 1's email carried a token B already replaced
    token_a, token_b = sends
    [(grant_id, grant)] = env.store.grants().items()
    assert grant['claim_token_hash'] == grant_config.token_hash(token_b)
    assert grant['email_status'] == 'failed'
    with pytest.raises(grants.ClaimError):
        grants.claim_with_token(UID, token_a)

    # The next redelivery rotates again and mails a token the grant stores.
    assert paid(payload) == {'status': 'recorded', 'grants': 0}
    token_c = sends[-1]
    grant = env.store.grants()[grant_id]
    assert grant['email_status'] == 'sent'
    assert grant['claim_token_hash'] == grant_config.token_hash(token_c)
    for stale in (token_a, token_b):
        with pytest.raises(grants.ClaimError):
            grants.claim_with_token(UID, stale)
    assert grants.claim_with_token(UID, token_c)['status'] == 'claimed'


def test_redelivery_never_rotates_a_claimed_grant(monkeypatch, env):
    env.resend.status_code = 500
    payload = order(item('omi-q4-free-month', 1))
    with pytest.raises(grants.WebhookError):
        paid(payload)
    [grant_id] = env.store.grants()
    assert asyncio.run(grants.auto_claim_for_user(UID)) is True
    before = deepcopy(env.store.grants()[grant_id])
    assert paid(payload) == {'status': 'recorded', 'grants': 0}
    assert env.store.grants()[grant_id] == before


# --- 1-tap token claim ----------------------------------------------------------------------------


def _one_grant(env):
    paid(order(item('omi-q4-free-month', 1)))
    return token_from(env.emails[-1]), next(iter(env.store.grants()))


def test_typed_code_claims_like_the_link(env):
    token, grant_id = _one_grant(env)
    typed = '  ' + token.lower().replace('-', ' - ', 1) + ' \n'
    assert grants.claim_with_token(UID, typed)['status'] == 'claimed'
    assert env.store.grants()[grant_id]['status'] == 'claimed'


def test_claim_token_has_60_random_bits():
    tokens = {grant_config.new_claim_token() for _ in range(200)}
    assert len(tokens) == 200 and all(TOKEN_RE.fullmatch(t) for t in tokens)
    assert len(grant_config.TOKEN_ALPHABET) ** (grant_config.TOKEN_GROUPS * grant_config.TOKEN_GROUP_LENGTH) >= 2**60


def test_token_claim_success_and_same_user_retry(env):
    token, grant_id = _one_grant(env)
    claimed_at = datetime.now(timezone.utc)
    result = grants.claim_with_token(UID, token)
    assert result['status'] == 'claimed' and result['plan'] == 'Omi Pro' and result['months'] == 1
    assert abs(result['ends_at'] - (claimed_at + timedelta(days=30)).timestamp()) < 120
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


@pytest.mark.parametrize('period_end', [None, 0, int(NOW.timestamp()) - 60])
def test_paid_row_without_an_open_period_is_not_a_live_plan(env, period_end):
    subscription = {'plan': 'unlimited', 'status': 'active'}
    if period_end is not None:
        subscription['current_period_end'] = period_end
    assert grant_config.has_live_paid_plan(subscription, None, NOW) is False
    future = dict(subscription, current_period_end=int(NOW.timestamp()) + 3600)
    assert grant_config.has_live_paid_plan(future, None, NOW) is True
    promo = {'plan': 'unlimited_v2', 'status': 'active', 'expires_at': NOW + timedelta(days=5), 'source': 'x'}
    assert grant_config.has_live_paid_plan(subscription, promo, NOW) is True
    token, grant_id = _one_grant(env)
    env.store.rows[('users', UID)]['subscription'] = subscription
    assert grants.claim_with_token(UID, token)['status'] == 'claimed'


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
    refunded(dict(order(item('omi-q4-free-month', 1)), financial_status='refunded'))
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
    assert refunded({'id': 5550001, 'financial_status': 'refunded'}) == {'status': 'revoked', 'grants': 1}
    [grant] = env.store.grants().values()
    assert grant['status'] == 'revoked'
    assert refunded({'order_id': 5550001}) == {'status': 'ignored', 'grants': 0}


def test_refund_revokes_claimed_promo_immediately(env):
    token, grant_id = _one_grant(env)
    grants.claim_with_token(UID, token)
    env.credits.clear()
    refunded({'id': 5550001, 'cancelled_at': '2026-12-17T00:00:00Z'})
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
    refunded({'id': 5550001, 'financial_status': 'refunded'})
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


def test_device_refund_preserves_separately_paid_two_year_plan_until_plan_refund(env):
    device = item('omi', 10)
    plan = dict(item(None, 12), variant_id=68684239995172)
    # Seed the paid line as stored by the variant catalog, independent of the rollout mode.
    grant_id = '5550001_12_1'
    grants_db.create_grant(
        grant_id,
        {
            'order_id': '5550001',
            'sku': f"shopify-variant:{plan['variant_id']}",
            'days': 730,
            'status': 'unclaimed',
        },
    )
    assert grants_db.claim_grant(grant_id, UID, method='token')[0] == 'claimed'

    assert refunded({'id': 901, 'order_id': 5550001, 'refund_line_items': [{'line_item': device}]}) == {
        'status': 'ignored',
        'grants': 0,
    }
    assert env.store.grants()[grant_id]['status'] == 'claimed'
    assert env.store.rows[('users', UID)]['subscription_promo']['status'] == 'active'

    assert refunded({'id': 902, 'order_id': 5550001, 'refund_line_items': [{'line_item': plan}]}) == {
        'status': 'revoked',
        'grants': 1,
    }
    assert env.store.grants()[grant_id]['status'] == 'revoked'
    assert env.store.rows[('users', UID)]['subscription_promo']['status'] == 'revoked'


@pytest.mark.parametrize('quantity', [1, 2])
def test_refund_matches_exact_line_with_shared_sku(env, quantity):
    sku = 'omi-q4-free-month'
    paid(order(item(sku, 100), item(sku, 200, quantity)))
    grants.claim_with_token(UID, token_from(env.emails[0]))
    entry = {'line_item_id': 200, 'quantity': quantity, 'line_item': {'sku': sku}}
    body = json.dumps({'id': 901, 'order_id': 5550001, 'refund_line_items': [entry]}).encode()
    result = asyncio.run(route.shopify_orders_refunded_webhook(_Request(body), sign(body)))
    assert result == {'status': 'revoked', 'grants': quantity}
    rows = env.store.grants()
    assert rows['5550001_100_1']['status'] == 'claimed'
    assert env.store.rows[('users', UID)]['subscription_promo']['status'] == 'active'
    for unit in range(1, quantity + 1):
        assert rows[f'5550001_200_{unit}']['revoked_by_refund'] == '901'


def test_partial_refunds_match_nested_line_on_replay_and_out_of_order_delivery(env):
    sku = 'omi-q4-free-month'
    paid(order(item(sku, 100), item(sku, 200, 3)))
    earlier = {'id': 901, 'order_id': 5550001, 'refund_line_items': [{'line_item': item(sku, 200)}]}
    later = dict(earlier, id=902)
    assert refunded(later)['grants'] == 1
    assert refunded({'id': 5550001, 'refunds': [earlier, later]})['grants'] == 1
    assert refunded(earlier)['grants'] == 0
    assert refunded(later)['grants'] == 0
    assert {key: row.get('revoked_by_refund') for key, row in env.store.grants().items()} == {
        '5550001_100_1': None,
        '5550001_200_1': '902',
        '5550001_200_2': '901',
        '5550001_200_3': None,
    }


def test_refund_uses_sku_only_when_line_id_is_missing(env):
    sku = 'omi-q4-free-month'
    paid(order(item(sku, 100)))
    entry = {'line_item': {'sku': sku}}
    unmatched = dict(entry, line_item_id=200)
    assert refunded({'id': 901, 'order_id': 5550001, 'refund_line_items': [unmatched]})['grants'] == 0
    assert refunded({'id': 902, 'order_id': 5550001, 'refund_line_items': [entry]})['grants'] == 1


def test_refund_matches_only_unambiguous_legacy_grant(env):
    sku = 'omi-q4-free-month'
    row = {'order_id': '5550001', 'sku': sku, 'status': 'unclaimed'}
    grants_db.create_grant('legacy', row)
    payload = {'id': 901, 'order_id': 5550001, 'refund_line_items': [{'line_item': item(sku, 200)}]}
    assert refunded(payload)['grants'] == 1
    grants_db.create_grant('another', row)
    assert refunded(dict(payload, id=902))['grants'] == 0


def test_partial_refund_revokes_only_the_refunded_units_unclaimed_first(env):
    paid(order(item('omi-q4-free-month', 12, quantity=3)))
    token = token_from(env.emails[0])
    grants.claim_with_token(UID, token)  # unit 1 claimed
    one_unit = {
        'id': 901,
        'order_id': 5550001,
        'refund_line_items': [{'line_item_id': 12, 'quantity': 1, 'line_item': {'id': 12, 'sku': 'omi-q4-free-month'}}],
    }
    assert refunded(one_unit) == {'status': 'revoked', 'grants': 1}
    statuses = {g: grant['status'] for g, grant in env.store.grants().items()}
    assert statuses == {'5550001_12_1': 'claimed', '5550001_12_2': 'revoked', '5550001_12_3': 'unclaimed'}
    assert refunded(one_unit) == {'status': 'ignored', 'grants': 0}  # redelivered refund: same unit
    assert env.store.grants()['5550001_12_3']['status'] == 'unclaimed'
    second = dict(one_unit, id=902)
    assert refunded(second) == {'status': 'revoked', 'grants': 1}
    assert env.store.grants()['5550001_12_3']['status'] == 'revoked'
    assert env.store.rows[('users', UID)]['subscription_promo']['status'] == 'active'


@pytest.mark.parametrize('refund_line_items', [[], None])
def test_shipping_only_refund_keeps_every_grant(env, refund_line_items):
    paid(order(item('omi', 10), item('omi-q4-free-month', 12, quantity=2)))
    payload = {'id': 903, 'order_id': 5550001, 'refund_line_items': refund_line_items}
    if refund_line_items is None:
        del payload['refund_line_items']
    assert refunded(payload) == {'status': 'ignored', 'grants': 0}
    assert {grant['status'] for grant in env.store.grants().values()} == {'unclaimed'}
    assert refunded({'id': 5550001, 'financial_status': 'partially_refunded', 'refunds': []})['grants'] == 0
    assert refunded({'id': 5550001, 'financial_status': 'voided'}) == {'status': 'revoked', 'grants': 2}


# --- verified-email auto-claim --------------------------------------------------------------------


def test_auto_claim_claims_oldest_matching_grant(env):
    paid(order(item('omi-q4-free-month', 1), order_id=2))
    paid(order(item('omi-q4-free-month', 1), order_id=1))
    stored = env.store.grants()
    stored['1_1_1']['created_at'] = NOW - timedelta(days=1)
    assert asyncio.run(grants.auto_claim_for_user(UID)) is True
    stored = env.store.grants()
    assert stored['1_1_1']['status'] == 'claimed' and stored['1_1_1']['claim_method'] == 'auto_email'
    assert stored['2_1_1']['status'] == 'unclaimed'
    assert env.store.rows[('users', UID)]['subscription_promo']['shopify_grant_id'] == '1_1_1'
    assert asyncio.run(grants.auto_claim_for_user(UID)) is False  # now has a plan: the second unit stays a gift


def test_auto_claim_skips_unverified_or_unknown_email(env):
    paid(order(item('omi-q4-free-month', 1)))
    env.users[UID]['email_verified'] = False
    assert asyncio.run(grants.auto_claim_for_user(UID)) is False
    assert asyncio.run(grants.auto_claim_for_user('nobody')) is False
    env.users[UID] = {'email': 'someone-else@example.com', 'email_verified': True}
    assert asyncio.run(grants.auto_claim_for_user(UID)) is False
    assert next(iter(env.store.grants().values()))['status'] == 'unclaimed'


def test_auto_claim_throttle_skips_lookup(monkeypatch, env):
    monkeypatch.setattr(grants_db, 'claim_auto_check_slot', lambda uid: False)
    monkeypatch.setattr(grants, 'get_user_from_uid', lambda uid: pytest.fail('throttled: no auth lookup'))
    assert asyncio.run(grants.auto_claim_for_user(UID)) is False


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

    # Awaited inside the request: the unlock is done when the hook returns.
    assert asyncio.run(users._auto_claim_shopify_grant(UID, _subscription_response(PlanType.basic))) is True
    assert env.store.rows[('users', UID)]['subscription_promo']['status'] == 'active'
    assert len(env.unlocks) == 3


@pytest.mark.parametrize(
    ('line_item', 'expected_days', 'expected_months', 'expected_subject', 'expected_phrase'),
    [
        (
            {'id': 21, 'sku': None, 'variant_id': 67584125600036, 'quantity': 1},
            30,
            1,
            'Your month of Omi Pro',
            'It includes one month of Omi Pro.',
        ),
        (
            {'id': 22, 'sku': '', 'variant_id': 67584125632804, 'quantity': 1},
            30,
            1,
            'Your month of Omi Pro',
            'It includes one month of Omi Pro.',
        ),
        (
            {'id': 23, 'sku': None, 'variant_id': 68201365242148, 'quantity': 1},
            90,
            3,
            'Your 3 months of Omi Pro',
            'It includes 3 months of Omi Pro.',
        ),
        (
            {'id': 24, 'sku': None, 'variant_id': 67584125567268, 'quantity': 1},
            365,
            12,
            'Your 1 year of Omi Pro',
            'It includes 1 year of Omi Pro.',
        ),
        (
            {'id': 25, 'sku': None, 'variant_id': 51271670366500, 'quantity': 1},
            365,
            12,
            'Your 1 year of Omi Pro',
            'It includes 1 year of Omi Pro.',
        ),
        (
            {'id': 26, 'sku': 'omi-gift-bundle', 'variant_id': 67587229024548, 'quantity': 1},
            365,
            12,
            'Your 1 year of Omi Pro',
            'It includes 1 year of Omi Pro.',
        ),
        (
            {'id': 27, 'sku': None, 'variant_id': 68684239995172, 'quantity': 1},
            730,
            24,
            'Your 2 years of Omi Pro',
            'It includes 2 years of Omi Pro.',
        ),
    ],
)
def test_expanded_shopify_promo_tiers_gated_to_on_and_shadow_and_duration_aware(
    monkeypatch, env, line_item, expected_days, expected_months, expected_subject, expected_phrase
):
    payload = order(line_item)

    # Pilot mode strictly ignores non-pilot paid/bundle tiers so Sky Pilot stays unaffected.
    monkeypatch.setenv(grant_config.ENV, 'pilot')
    assert paid(payload) == {'status': 'ignored'}
    assert env.store.grants() == {}
    assert env.emails == []

    # Shadow mode records telemetry grants with exact days, sends no email, and blocks claims.
    monkeypatch.setenv(grant_config.ENV, 'shadow')
    assert paid(payload) == {'status': 'recorded', 'grants': 1}
    [shadow_grant] = env.store.grants().values()
    assert shadow_grant['shadow'] is True and shadow_grant['days'] == expected_days
    assert env.emails == []

    # Full 'on' mode activates the tier with duration-aware email copy and exact claim term.
    monkeypatch.setenv(grant_config.ENV, 'on')
    assert paid(payload) == {'status': 'recorded', 'grants': 1}
    [live_grant] = env.store.grants().values()
    assert live_grant['shadow'] is False and live_grant['days'] == expected_days
    assert len(env.emails) == 1
    assert env.emails[0]['json']['subject'] == expected_subject
    assert expected_phrase in env.emails[0]['json']['html']
    assert 'free month' not in env.emails[0]['json']['html'].lower()

    raw_token = token_from(env.emails[0])
    result = grants.claim_with_token(UID, raw_token)
    assert result['status'] == 'claimed' and result['months'] == expected_months
    promo = env.store.rows[('users', UID)]['subscription_promo']
    assert promo['status'] == 'active'
    assert promo['expires_at'] - promo['granted_at'] == timedelta(days=expected_days)


def test_partial_refund_revokes_sku_less_variant_grant_by_variant_id(monkeypatch, env):
    monkeypatch.setenv(grant_config.ENV, 'on')
    paid(order({'id': 31, 'sku': None, 'variant_id': 68201365242148, 'quantity': 1}, order_id=901))
    assert asyncio.run(grants.auto_claim_for_user(UID)) is True
    assert env.store.rows[('users', UID)]['subscription_promo']['status'] == 'active'

    refund_payload = {
        'id': 501,
        'order_id': 901,
        'refund_line_items': [{'quantity': 1, 'line_item': {'sku': None, 'variant_id': 68201365242148}}],
    }
    unmatched = dict(refund_payload['refund_line_items'][0], line_item_id=32)
    assert refunded(dict(refund_payload, id=500, refund_line_items=[unmatched]))['grants'] == 0
    assert refunded(refund_payload) == {'status': 'revoked', 'grants': 1}
    assert env.store.rows[('users', UID)]['subscription_promo']['status'] == 'revoked'


def test_expanded_tier_claim_never_clobbers_active_stripe_subscription(monkeypatch, env):
    monkeypatch.setenv(grant_config.ENV, 'on')
    paid(order({'id': 41, 'sku': None, 'variant_id': 67584125567268, 'quantity': 1}, order_id=902))
    raw_token = token_from(env.emails[0])
    env.store.rows[('users', UID)]['subscription'] = {
        'plan': 'unlimited_v2',
        'status': 'active',
        'stripe_subscription_id': 'sub_live_schedule',
        'current_period_end': int((datetime.now(timezone.utc) + timedelta(days=30)).timestamp()),
    }
    with pytest.raises(grants.ClaimError) as error:
        grants.claim_with_token(UID, raw_token)
    assert (error.value.status_code, error.value.reason) == (409, 'has_plan')
    assert 'subscription_promo' not in env.store.rows[('users', UID)]
