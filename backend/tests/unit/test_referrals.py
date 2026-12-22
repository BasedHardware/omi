from contextlib import nullcontext
from types import SimpleNamespace
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from config import pro_referral as program
from database import referrals as store, users
from routers import referrals as route
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import app_integrations, referrals
from database.conversation_effect_fence import ConversationEffectSource

SPEECH = ConversationEffectSource('first', None, None)
LINK = '/v1/users/me/referral'
CLAIM = LINK + '/claim'


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-' * 5)
    monkeypatch.setenv('PRO_REFERRAL_QA_UIDS', 'alice,bob')
    monkeypatch.setenv('REFERRAL_PUBLIC_BASE_URL', 'https://omi.me')
    db = StrictFirestore({('users', 'alice'): {'name': 'Test'}, ('users', 'bob'): {}}, require_begun=True)
    db.rows['users', 'bob', 'conversations', 'first'] = {'status': 'completed'}
    monkeypatch.setattr(store, 'get_customer_firestore_client', lambda: db)
    monkeypatch.setattr(store, 'writing', lambda *args: nullcontext())
    events = []
    monkeypatch.setattr(referrals, 'emit_product_event', lambda **kwargs: events.append(kwargs))
    account = SimpleNamespace(
        disabled=False,
        provider_data=['google.com'],
        email_verified=True,
        phone_number=None,
        user_metadata=SimpleNamespace(creation_timestamp=int(time.time() * 1000) - 3000),
    )
    monkeypatch.setattr(route.firebase_admin.auth, 'get_user', lambda uid: account)
    app = FastAPI()
    app.include_router(route.router)
    ctx = SimpleNamespace(uid='alice', account=account, db=db, events=events)
    app.dependency_overrides[route.auth.get_current_user_uid] = lambda: ctx.uid
    with TestClient(app) as client:
        ctx.client = client
        yield ctx


def test_app_web_share_one_ledger(env):
    link = env.client.get(LINK).json()['referral_url']
    assert link == 'https://h.omi.me/r/' + referrals.signed_code('alice')
    code = link.split('/')[-1]
    redirect = env.client.get('/r/' + code, follow_redirects=False)
    assert redirect.status_code == 302
    assert redirect.headers['location'] == 'https://app.omi.me/login?referral_code=' + code
    assert 'set-cookie' not in redirect.headers
    env.uid = 'bob'
    del env.db.rows['users', 'bob']
    assert env.client.post(CLAIM, json={'code': code}).json() == {'claimed': True, 'trial_days': 30}
    assert not env.client.post(CLAIM, json={'code': code}).json()['claimed']
    assert 'subscription_promo' not in env.db.rows['users', 'alice']
    assert env.db.rows['users', 'bob']['subscription_promo']['plan'] == 'unlimited_v2'
    referrals.reconcile('bob', completed_speech=SPEECH)
    referrals.reconcile('bob', completed_speech=SPEECH)
    assert len(env.db.rows['users', 'alice']['referral_rewards']) == 1
    assert [event['event'] for event in env.events] == [
        'Referral Link Opened',
        'Referral Claimed',
        'Referral Pro Granted',
        'Referral Pro Granted',
    ]
    assert [event['properties'].get('role') for event in env.events] == [None, None, 'friend', 'inviter']
    assert all(set(event['properties']) <= {'program', 'role', 'days'} for event in env.events)


def test_disabled_and_invalid_pair_do_no_io(monkeypatch, env):
    code = referrals.signed_code('bob')
    for pair in ('', 'bob', 'bob,bob', 'alice,bob,third', 'bob,*', 'third,fourth'):
        monkeypatch.setenv('PRO_REFERRAL_QA_UIDS', pair)
        assert env.client.get(LINK).status_code == 404
        assert env.client.post(CLAIM, json={'code': code}).status_code == 404
        assert referrals.resolve(code) is None
        assert not referrals.apply('alice', completed_speech=SPEECH)
    assert not env.db.transactions and not env.events


def test_legacy_and_tampered_codes(env):
    # Fixed vector from the retired ref1 HMAC domain with the synthetic test secret.
    code = 'ref1.Ym9i.5Fx-jZXMTlNxSCU6kwDL5cGwCpRVAXMFG1j9KmcG9AA'
    assert referrals.resolve(code) == 'bob'
    for bad in [code + 'x', code[:-1] + '!', code.replace('Ym9i', 'Ym9j'), 'ref1.☃.bad', 'ref1.' + 'a' * 600]:
        assert referrals.resolve(bad) is None
        assert env.client.post(CLAIM, json={'code': bad}).status_code == 404
    assert not env.db.transactions


@pytest.mark.parametrize(
    'change',
    [
        {'disabled': True},
        {'email_verified': False},
        {'provider_data': []},
        {'user_metadata': SimpleNamespace(creation_timestamp=None)},
        {'user_metadata': SimpleNamespace(creation_timestamp=(time.time() - 86401) * 1000)},
        {'user_metadata': SimpleNamespace(creation_timestamp=(time.time() + 3600) * 1000)},
    ],
)
def test_reject_non_signup(env, change):
    vars(env.account).update(change)
    result = env.client.post(CLAIM, json={'code': referrals.signed_code('bob')})
    assert result.json() == {'claimed': False, 'trial_days': 0}
    assert not env.db.transactions


def test_self_legacy_reciprocal_and_deleting(env):
    assert not referrals.apply('bob', inviter='bob')
    env.db.rows['users', 'bob']['referral'] = {'program': 'omi_pro_month_v1', 'referrer_uid': 'alice'}
    assert not referrals.apply('bob', inviter='alice')
    assert not referrals.apply('alice', inviter='bob')
    env.db.rows['users', 'bob'].clear()
    env.db.rows['account_deletions', 'alice'] = {'wipe_status': 'pending'}
    assert not referrals.apply('bob', inviter='alice')
    assert not env.events


def test_speech_before_claim_and_rolling_cap(env):
    now = int(time.time())
    env.db.rows['users', 'alice']['referral_rewards'] = [now - 3, now - 2, now - 1]
    referrals.apply('bob', completed_speech=SPEECH)
    assert referrals.apply('bob', inviter='alice')
    assert env.db.rows['users', 'bob']['referral']['outcome'] == 'capped'
    assert 'subscription_promo' not in env.db.rows['users', 'alice']
    env.db.rows['users', 'alice']['referral_rewards'] = [now - program.MONTH, now - 2, now - 1]
    referrals.apply('bob', completed_speech=SPEECH)
    assert 'subscription_promo' not in env.db.rows['users', 'alice']


def test_expired_cap_slot_and_delayed_claim(env):
    now = int(time.time())
    env.db.rows['users', 'alice']['referral_rewards'] = [now - program.MONTH, now - 2, now - 1]
    referrals.apply('bob', completed_speech=SPEECH)
    assert referrals.apply('bob', inviter='alice')
    assert len(env.db.rows['users', 'alice']['referral_rewards']) == 3
    assert env.db.rows['users', 'bob']['referral']['outcome'] == 'earned'


def test_both_earned_while_paid_and_redeemed_once(env):
    paid = {'plan': 'plus', 'current_period_end': int(time.time()) + 10000000}
    for member in ('bob', 'alice'):
        env.db.rows['users', member]['subscription'] = paid
    assert referrals.apply('bob', inviter='alice')
    referrals.apply('bob', completed_speech=SPEECH)
    assert [e['event'] for e in env.events] == ['Referral Claimed']
    for member in ('bob', 'alice'):
        data = env.db.rows['users', member]
        assert data['subscription'] == paid and 'subscription_promo' not in data
        data['subscription'] = {'plan': 'basic'}
        referrals.reconcile(member)
        referrals.reconcile(member)
        promo = data['subscription_promo']
        assert promo['expires_at'] - promo['granted_at'] == 30 * 86400
    assert [e['properties'].get('role') for e in env.events] == [None, 'friend', 'inviter']


def test_commercial_write_pauses_in_same_transaction(env, monkeypatch):
    monkeypatch.setattr(users, 'db', env.db)
    monkeypatch.setattr(users, 'first_week_enabled', lambda: False)
    monkeypatch.setattr(users, 'invalidate_subscription', lambda uid: None)
    assert referrals.apply('bob', inviter='alice')
    paid = {'plan': 'plus', 'current_period_end': int(time.time()) + 10000000, 'stripe_subscription_id': 'sub'}
    users.update_user_subscription('bob', paid)
    data = env.db.rows['users', 'bob']
    assert data['subscription'] == paid
    assert data['subscription_promo']['status'] == 'paused'
    assert 0 < data['referral_credit']['seconds'] <= program.MONTH


def speech():
    return SimpleNamespace(
        id='first',
        sync_content_revision=None,
        finalization_owner_epoch=None,
        content_kind=None,
        external_data=None,
        discarded=False,
        is_locked=False,
        status='completed',
        source='phone',
        recording=False,
        home_hidden=False,
        summary_retryable=False,
        kind='conversation',
        transcript_segments=[SimpleNamespace(start=0, end=3, text='hello')],
    )


def test_speech_filter():
    row = speech()
    assert referrals.qualifying_speech(row)
    for field, value in [
        ('recording', True),
        ('status', 'processing'),
        ('home_hidden', True),
        ('source', 'workflow'),
        ('source', 'onboarding'),
        ('kind', 'media'),
        ('content_kind', 'media'),
        ('external_data', {'text': 'import'}),
        ('transcript_segments', []),
        ('transcript_segments', [SimpleNamespace(start=0, end=1, text=' ')]),
    ]:
        assert not referrals.qualifying_speech(SimpleNamespace(**{**vars(row), field: value}))


async def test_durable_delivery_validates_source_before_reward(env, monkeypatch):
    monkeypatch.setattr(app_integrations, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(app_integrations, 'get_available_apps', lambda uid: [])
    assert referrals.apply('bob', inviter='alice')
    row = speech()
    await app_integrations.trigger_external_integrations('bob', row)
    source = env.db.rows['users', 'bob', 'conversations', 'first']
    for stale in ({'deleted': True}, {'discarded': True}, {'sync_content_revision': 3}):
        source.update(stale)
        await app_integrations.trigger_external_integrations('bob', row, idempotency_key='first', require_delivery=True)
        source.clear()
    assert 'referral_rewards' not in env.db.rows['users', 'alice']
    source.update(status='completed')
    for key in ('first', 'v3-created:first'):
        await app_integrations.trigger_external_integrations('bob', row, idempotency_key=key, require_delivery=True)
    assert len(env.db.rows['users', 'alice']['referral_rewards']) == 1
