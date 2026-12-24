from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
import time

import pytest
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient

from config import pro_referral as program
from database import referrals as store
from routers import referrals as route
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreCollection,
    StrictFirestoreSnapshot,
)
from services.users import data_export
from utils import app_integrations, referrals

FIRST = ('users', 'bob', 'conversations', 'first')
LINK = '/v1/users/me/referral'
CLAIM = LINK + '/claim'


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-' * 5)
    monkeypatch.setenv('PRO_REFERRAL_QA_UIDS', 'alice,bob')
    monkeypatch.setenv('REFERRAL_PUBLIC_BASE_URL', 'https://omi.me')
    db = StrictFirestore({('users', 'alice'): {'name': 'Test'}, ('users', 'bob'): {}}, require_begun=True)
    db.rows[FIRST] = speech()
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', datetime.now(timezone.utc), raising=False)
    queries = []

    class Query:
        def order_by(self, field, direction):
            assert (field, direction) == ('created_at', 'DESCENDING')
            return self

        def limit(self, count):
            self.count = count
            return self

        def stream(self, timeout, retry):
            queries.append('speech')
            assert timeout == 2 and retry is None
            doc = StrictFirestoreSnapshot(db.rows[FIRST])
            doc.id = 'first'
            return [*ctx.newer, doc][: self.count]

    def where(collection, *, filter):
        assert collection._path == FIRST[:-1]
        assert (filter.field_path, filter.op_string, filter.value) == ('status', '==', 'completed')
        return Query()

    monkeypatch.setattr(StrictFirestoreCollection, 'where', where)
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
    ctx = SimpleNamespace(uid='alice', account=account, db=db, events=events, queries=queries, newer=[])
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
    referrals.apply('alice')
    referrals.apply('alice')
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
        assert not referrals.apply('alice')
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
    assert referrals.apply('bob', inviter='alice')
    referrals.apply('alice')
    assert env.db.rows['users', 'bob']['referral']['outcome'] == 'capped'
    assert 'subscription_promo' not in env.db.rows['users', 'alice']
    env.db.rows['users', 'alice']['referral_rewards'] = [now - program.MONTH, now - 2, now - 1]
    referrals.apply('alice')
    assert 'subscription_promo' not in env.db.rows['users', 'alice']


def test_expired_cap_slot_and_delayed_claim(env):
    now = int(time.time())
    env.db.rows['users', 'alice']['referral_rewards'] = [now - program.MONTH, now - 2, now - 1]
    assert referrals.apply('bob', inviter='alice')
    referrals.apply('alice')
    assert len(env.db.rows['users', 'alice']['referral_rewards']) == 3
    assert env.db.rows['users', 'bob']['referral']['outcome'] == 'earned'


def test_both_earned_while_paid_and_redeemed_once(env):
    paid = {'plan': 'plus', 'current_period_end': int(time.time()) + 10000000}
    for member in ('bob', 'alice'):
        env.db.rows['users', member]['subscription'] = paid
    assert referrals.apply('bob', inviter='alice')
    referrals.apply('alice')
    assert [e['event'] for e in env.events] == ['Referral Claimed']
    for member in ('bob', 'alice'):
        data = env.db.rows['users', member]
        assert data['subscription'] == paid and 'subscription_promo' not in data
        data['subscription'] = {'plan': 'basic'}
        referrals.apply(member)
        referrals.apply(member)
        promo = data['subscription_promo']
        assert promo['expires_at'] - promo['granted_at'] == 30 * 86400
    assert [e['properties'].get('role') for e in env.events] == [None, 'friend', 'inviter']


def speech():
    return dict(status='completed', source='phone', transcript_segments=[dict(start=0, end=3, text='hello')])


def test_speech_filter():
    row = speech()
    assert store.qualifying_speech('bob', row)
    for field, value in [
        ('recording', True),
        ('status', 'processing'),
        ('home_hidden', True),
        ('source', 'workflow'),
        ('source', 'onboarding'),
        ('kind', 'media'),
        ('content_kind', 'media'),
        ('external_data', {'text': 'import'}),
        ('discarded', True),
        ('is_locked', True),
        ('summary_retryable', True),
        ('processing_tier', 'historical'),
        ('deleted', True),
        ('transcript_segments', []),
        ('transcript_segments', [dict(start=0, end=1, text=' ')]),
    ]:
        assert not store.qualifying_speech('bob', {**row, field: value})


def test_off_matches_absent_routes_before_auth_or_body(monkeypatch, env):
    monkeypatch.delenv('PRO_REFERRAL_QA_UIDS')
    assert env.client.app.openapi()['paths'] == {}
    env.client.app.dependency_overrides[route.auth.get_current_user_uid] = lambda: pytest.fail('resolved auth')
    for method, path, body in [('GET', LINK, ''), ('POST', CLAIM, '{}'), ('POST', CLAIM, '{')]:
        response = env.client.request(method, path, content=body, headers={'content-type': 'application/json'})
        assert response.status_code == 404 and response.json() == {'detail': 'Not Found'}
    old = RedirectResponse('https://app.omi.me/login', status_code=302)
    for code in ('hardware', referrals.signed_code('bob')):
        response = env.client.get('/r/' + code, follow_redirects=False)
        assert response.status_code == old.status_code and response.content == old.body
        assert response.headers == old.headers
    assert not env.db.transactions and not env.events


@pytest.mark.parametrize('reason', ['disabled', 'unverified', 'anonymous', 'missing', 'deleting', 'no_profile'])
def test_inviter_eligibility_at_claim_and_award(env, monkeypatch, reason):
    def lookup(uid):
        if uid == 'bob':
            return env.account
        if reason == 'missing':
            raise route.firebase_admin.auth.UserNotFoundError('gone')
        return SimpleNamespace(
            disabled=reason == 'disabled',
            provider_data=[] if reason == 'anonymous' else ['google'],
            email_verified=reason != 'unverified',
            phone_number=None,
        )

    def block(patch):
        patch.setattr(route.firebase_admin.auth, 'get_user', lookup)
        if reason == 'deleting':
            patch.setitem(env.db.rows, ('account_deletions', 'alice'), {'wipe_status': 'pending'})
        if reason == 'no_profile':
            patch.delitem(env.db.rows, ('users', 'alice'))

    env.uid = 'bob'
    body = {'code': referrals.signed_code('alice')}
    with monkeypatch.context() as invalid:
        block(invalid)
        assert env.client.post(CLAIM, json=body).json() == {'claimed': False, 'trial_days': 0}
    assert env.client.post(CLAIM, json=body).json()['claimed']
    block(monkeypatch)
    referrals.apply('alice')
    bob = env.db.rows['users', 'bob']
    assert 'outcome' not in bob['referral']
    assert 'referral_rewards' not in env.db.rows.get(('users', 'alice'), {})
    assert 'alice' not in str(bob)
    monkeypatch.setattr(data_export, 'get_user_profile', lambda uid: bob)
    chunks = data_export._iter_user_data_export_from_spool('bob', None)
    assert next(chunks) == '{\n'
    assert 'alice' not in next(chunks)


def test_rotated_pair_cannot_reassign_award_and_reciprocal_is_blocked(env, monkeypatch):
    assert referrals.apply('bob', inviter='alice')
    assert not referrals.apply('alice', inviter='bob')
    monkeypatch.setenv('PRO_REFERRAL_QA_UIDS', 'bob,carol')
    env.db.rows['users', 'carol'] = {}
    referrals.apply('carol')
    assert 'referral_rewards' not in env.db.rows['users', 'carol']


@pytest.mark.parametrize('engine', ['python', 'go'])
def test_refresh_checks_only_pending_award_once(env, engine):
    env.db.rows[FIRST].update(
        source='desktop',
        finalization_engine=engine,
        finalization_owner_epoch=1,
        external_data={
            'from_segments_client_session_id': 'session',
            'capture_evidence': {},
            'calendar_meeting_context': {},
        },
    )
    assert env.client.get(LINK).status_code == 200
    assert referrals.apply('bob', inviter='alice')
    referrals.apply('bob')
    assert not env.queries
    assert env.client.get(LINK).status_code == 200
    referrals.apply('alice')
    assert env.queries == ['speech']
    assert len(env.db.rows['users', 'alice']['referral_rewards']) == 1


@pytest.mark.parametrize('failure', ['firebase', 'query', 'transaction'])
async def test_outage_does_not_block_finalization_or_refresh_and_is_retried(env, monkeypatch, failure):
    assert referrals.apply('bob', inviter='alice')
    calls = []
    monkeypatch.setattr(app_integrations, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(app_integrations, 'get_available_apps', lambda uid: calls.append(uid) or [])
    monkeypatch.setattr(referrals, 'record_fallback', lambda **kwargs: None)

    def fail(*args, **kwargs):
        raise TimeoutError

    with monkeypatch.context() as outage:
        if failure == 'firebase':
            outage.setattr(route.firebase_admin.auth, 'get_user', fail)
        elif failure == 'query':
            outage.setattr(StrictFirestoreCollection, 'where', fail)
        else:
            outage.setattr(store, 'run_transactional', fail)
        row = SimpleNamespace(**speech(), id='first', discarded=False, is_locked=False, external_data=None)
        for key in ('first', 'v3-created:first'):
            await app_integrations.trigger_external_integrations(
                'bob', row, idempotency_key=key, require_delivery=True, last_delivery_attempt=True
            )
        assert calls == ['bob', 'bob']
        assert env.client.get(LINK).status_code == 200
        assert 'referral_rewards' not in env.db.rows['users', 'alice']
    await referrals.reconcile('alice')
    assert len(env.db.rows['users', 'alice']['referral_rewards']) == 1


def test_speech_change_before_commit_and_deleting_friend_are_fenced(env, monkeypatch):
    assert referrals.apply('bob', inviter='alice')
    source = store.recent_speech('bob')
    monkeypatch.setattr(store, 'recent_speech', lambda uid: source)
    for key, value in [('deleted', True), ('sync_content_revision', 2), ('discarded', True)]:
        env.db.rows[FIRST][key] = value
        referrals.apply('alice')
        del env.db.rows[FIRST][key]
        assert 'referral_rewards' not in env.db.rows['users', 'alice']
    env.db.rows['account_deletions', 'bob'] = {'wipe_status': 'pending'}
    referrals.apply('alice')
    assert 'referral_rewards' not in env.db.rows['users', 'alice']


def test_unreadable_transcript_skipped_before_valid_speech(env, caplog):
    assert referrals.apply('bob', inviter='alice')
    broken = StrictFirestoreSnapshot(
        {**speech(), 'transcript_segments': b'private-unreadable', 'transcript_segments_compressed': True}
    )
    broken.id = 'broken'
    env.newer.append(broken)
    assert referrals.apply('alice')
    assert env.db.rows['users', 'bob']['referral']['outcome'] == 'earned'
    assert 'private-unreadable' not in caplog.text


@pytest.mark.parametrize('capped', [False, True])
def test_pair_rotation_preserves_other_pending_award(env, monkeypatch, capped):
    assert referrals.apply('bob', inviter='alice')
    monkeypatch.setenv('PRO_REFERRAL_QA_UIDS', 'alice,carol')
    env.db.rows['users', 'carol'] = {}
    assert referrals.apply('carol', inviter='alice')
    monkeypatch.setenv('PRO_REFERRAL_QA_UIDS', 'alice,bob')
    assert store.has_pending('alice', 'bob') and store.has_pending('alice', 'carol')
    if capped:
        env.db.rows['users', 'alice']['referral_rewards'] = [int(time.time())] * 3
    referrals.apply('alice')
    assert env.db.rows['users', 'bob']['referral']['outcome'] == ('capped' if capped else 'earned')
    assert not store.has_pending('alice', 'bob') and store.has_pending('alice', 'carol')
    assert 'outcome' not in env.db.rows['users', 'carol']['referral']


@pytest.mark.parametrize('body', ['{}', '{'])
def test_outsider_claim_hidden_before_validation(env, body):
    env.uid = 'outsider'
    headers = {'content-type': 'application/json'}
    assert env.client.post(CLAIM, content=body, headers=headers).status_code == 404
    env.uid = 'alice'
    assert env.client.post(CLAIM, content=body, headers=headers).status_code == 422
    assert not env.db.transactions and not env.events


def test_enabled_invalid_redirect_preserves_legacy_headers(env):
    old = RedirectResponse('https://app.omi.me/login', status_code=302)
    response = env.client.get('/r/hardware', follow_redirects=False)
    assert response.status_code == old.status_code and response.headers == old.headers
    valid = env.client.get('/r/' + referrals.signed_code('bob'), follow_redirects=False)
    assert valid.headers['cache-control'] == 'no-store'


def test_signup_at_exactly_one_day_is_too_old(env, monkeypatch):
    monkeypatch.setattr(route, 'time', SimpleNamespace(time=lambda: 1900000000))
    env.account.user_metadata.creation_timestamp = (1900000000 - 86400) * 1000
    body = {'code': referrals.signed_code('bob')}
    assert not env.client.post(CLAIM, json=body).json()['claimed']
    env.account.user_metadata.creation_timestamp += 1
    assert env.client.post(CLAIM, json=body).json()['claimed']


def test_eight_newer_hidden_conversations_do_not_mask_first_speech(env):
    assert referrals.apply('bob', inviter='alice')
    env.newer = [StrictFirestoreSnapshot({**speech(), 'home_hidden': True}) for _ in range(8)]
    assert referrals.apply('alice')
    assert env.db.rows['users', 'bob']['referral']['outcome'] == 'earned'
