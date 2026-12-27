"""Pushd app integration authorization, ownership races and accepted-worker lifetime."""

import asyncio
import concurrent.futures
import threading
from types import SimpleNamespace

import fakeredis
import pytest
from fastapi import HTTPException
from starlette.requests import Request

import database.chat as chat_db
import database.pushd_app_integration_claims as claims
import routers.pushd_app_integrations as pushd_route
import utils.app_integrations as app_integrations
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore


@pytest.fixture
def claim_redis(monkeypatch):
    redis = fakeredis.FakeRedis()
    now = [1_000_000]
    monkeypatch.setattr(claims.redis_db, 'r', redis)
    monkeypatch.setattr(claims, '_now_ms', lambda: now[0])
    monkeypatch.setattr(claims, 'account_deletion_blocks_user_work', lambda _uid, fresh: not fresh)
    return redis, now


def test_retry_reclaims_only_outstanding_destinations(claim_redis):
    first = claims.claim('uid-1', 'request-1').claim
    assert claims.begin_effect(first, 'sent')
    assert claims.finish_effect(first, 'sent')
    assert not claims.finish_effect(first, 'sent', unsent=True)
    assert claims.begin_effect(first, 'pending')
    assert claims.finish_effect(first, 'pending', unsent=True)
    assert claims.release_request(first)
    second = claims.claim('uid-1', 'request-1').claim
    assert second.token != first.token
    assert not claims.begin_effect(second, 'sent')
    assert claims.begin_effect(second, 'pending')
    assert not claims.release_request(first)


def test_competing_claim_and_takeover_preserve_started_effects(claim_redis):
    _redis, now = claim_redis
    first = claims.claim('uid-1', 'request-1')
    competing = claims.claim('uid-1', 'request-1')

    assert first.claim is not None
    assert competing.duplicate
    assert claims.begin_effect(first.claim, 'app:app-1:proactive_fcm')

    now[0] += claims.LEASE_SECONDS * 1000 + 1
    takeover = claims.claim('uid-1', 'request-1')
    assert takeover.claim is not None
    assert takeover.claim.token != first.claim.token
    assert not claims.begin_effect(takeover.claim, 'app:app-1:proactive_fcm')
    with pytest.raises(claims.AppIntegrationOwnershipLost):
        claims.check_live(first.claim)
    assert not claims.finish_request(first.claim)


def test_deletion_recheck_fails_closed_before_effect_start(claim_redis, monkeypatch):
    first = claims.claim('uid-1', 'request-deleted')
    assert first.claim is not None
    monkeypatch.setattr(claims, 'account_deletion_blocks_user_work', lambda _uid, fresh: True)

    with pytest.raises(claims.AppIntegrationAccountBlocked):
        claims.begin_effect(first.claim, 'app:app-1:proactive_fcm')


def test_durable_owner_epoch_fences_takeover_and_deletion(claim_redis, monkeypatch):
    _redis, _now = claim_redis
    database = StrictFirestore()
    monkeypatch.setattr(claims, 'get_data_plane_firestore_client', lambda: database)
    first = claims.register_durable_owner(claims.Claim('uid-durable', 'request-1', 'token-1'))
    second = claims.register_durable_owner(claims.Claim('uid-durable', 'request-1', 'token-2'))

    assert first.epoch == 1
    assert second.epoch == 2
    with pytest.raises(claims.AppIntegrationOwnershipLost):
        claims.assert_transaction_owner(database.transaction(), database, first)

    database.rows[('account_deletions', 'uid-durable')] = {'wipe_status': 'pending_deletion'}
    with pytest.raises(claims.AppIntegrationAccountBlocked):
        claims.assert_transaction_owner(database.transaction(), database, second)


def test_app_message_and_session_link_share_durable_fence(claim_redis, monkeypatch):
    _redis, _now = claim_redis
    database = StrictFirestore()
    monkeypatch.setattr(claims, 'get_data_plane_firestore_client', lambda: database)
    monkeypatch.setattr(chat_db, 'get_data_plane_firestore_client', lambda: database)
    monkeypatch.setattr(chat_db, 'check_live', lambda _claim: None)
    monkeypatch.setattr(chat_db, 'get_chat_session', lambda *_args, **_kwargs: {'id': 'session-1'})
    monkeypatch.setattr(chat_db.encryption, 'encrypt', lambda value, _uid: value)
    database.rows[('users', 'uid-write')] = {'data_protection_level': 'standard'}
    database.rows[('users', 'uid-write', 'chat_sessions', 'session-1')] = {'id': 'session-1', 'message_ids': []}
    owner = claims.register_durable_owner(claims.Claim('uid-write', 'request-write', 'token-1'))

    message = chat_db.add_app_message(
        'message',
        'app-1',
        'uid-write',
        request_id=owner.request_id,
        owner_token=owner.token,
        owner_epoch=owner.epoch,
    )

    assert database.rows[('users', 'uid-write', 'messages', message.id)]['text'] == 'message'
    assert database.rows[('users', 'uid-write', 'chat_sessions', 'session-1')]['message_ids'] == [message.id]


def test_late_old_token_cannot_reach_durable_or_redis_sink(claim_redis, monkeypatch):
    redis, now = claim_redis
    subscriber = redis.pubsub()
    subscriber.subscribe('proactive_message:listen')
    subscriber.get_message(timeout=0.5)
    first = claims.claim('uid-1', 'request-write')
    assert first.claim is not None
    assert claims.begin_effect(first.claim, 'app:app-1:chat_message')
    now[0] += claims.LEASE_SECONDS * 1000 + 1
    takeover = claims.claim('uid-1', 'request-write')
    assert takeover.claim is not None

    called = []
    monkeypatch.setattr(chat_db, 'get_chat_session', lambda *_args, **_kwargs: called.append('session'))
    with pytest.raises(claims.AppIntegrationOwnershipLost):
        chat_db.add_app_message(
            'message', 'app-1', 'uid-1', request_id='request-write', owner_token=first.claim.token, owner_epoch=1
        )
    assert called == []
    with pytest.raises(claims.AppIntegrationOwnershipLost):
        claims.publish_proactive_message(first.claim, 'app-1', 'App', 'message', None)
    assert subscriber.get_message(timeout=0.5) is None
    subscriber.close()


def test_processor_checks_token_before_llm_fcm_and_counters(monkeypatch):
    class Owner:
        def check_sync(self):
            return None

        def begin_sync(self, effect_id):
            assert effect_id == 'app:app-1:proactive_processor'
            return False

    app = SimpleNamespace(
        id='app-1',
        name='App',
        has_capability=lambda capability: capability == 'proactive_notification',
        filter_proactive_notification_scopes=lambda params: [],
    )
    monkeypatch.setattr(app_integrations, 'generated_compute_allowed', lambda *_args: True)
    monkeypatch.setattr(app_integrations, '_hit_proactive_notification_rate_limits', lambda *_args: False)
    monkeypatch.setattr(app_integrations, '_proactive_daily_cap_reached', lambda *_args: False)
    monkeypatch.setattr(app_integrations, 'get_llm', lambda *_args: pytest.fail('LLM must be fenced'))
    monkeypatch.setattr(app_integrations, 'send_app_notification', lambda *_args: pytest.fail('FCM must be fenced'))
    monkeypatch.setattr(
        app_integrations, 'incr_daily_notification_count', lambda *_args: pytest.fail('counter must be fenced')
    )

    assert (
        app_integrations._process_proactive_notification(
            'uid-1', app, {'prompt': 'A sufficiently long prompt'}, Owner()
        )
        is None
    )


def test_request_owner_caches_deletion_read_but_rechecks_redis_token(monkeypatch):
    calls = {'deletion': 0, 'token': 0}
    monkeypatch.setattr(claims, 'check_live', lambda _claim: calls.__setitem__('deletion', calls['deletion'] + 1))
    monkeypatch.setattr(
        claims,
        'check_token_live',
        lambda _claim: calls.__setitem__('token', calls['token'] + 1),
    )
    owner = pushd_route.RequestOwner(claims.Claim('uid-1', 'request-cache', 'token-1'))

    owner.check_sync()
    owner.check_sync()

    assert calls == {'deletion': 1, 'token': 1}


@pytest.mark.asyncio
async def test_request_owner_reuses_deletion_check_for_sync_and_async_effect_starts(claim_redis, monkeypatch):
    _redis, _now = claim_redis
    deletion_reads = 0
    original_deletion_check = claims.account_deletion_blocks_user_work

    def count_deletion_reads(uid, *, fresh):
        nonlocal deletion_reads
        deletion_reads += 1
        return original_deletion_check(uid, fresh=fresh)

    monkeypatch.setattr(claims, 'account_deletion_blocks_user_work', count_deletion_reads)
    claimed = claims.claim('uid-effect-cache', 'request-effect-cache')
    assert claimed.claim is not None
    owner = pushd_route.RequestOwner(claimed.claim)

    assert owner.begin_sync('effect:sync-1')
    assert owner.begin_sync('effect:sync-2')
    assert await owner.begin('effect:async-1')
    assert await owner.begin('effect:async-2')
    assert deletion_reads == 1


@pytest.mark.parametrize('failure', ['deletion_marker', 'ownership'])
def test_request_owner_effect_start_fails_closed_before_redis_effect(claim_redis, monkeypatch, failure):
    redis, now = claim_redis
    claimed = claims.claim('uid-effect-fence', f'request-effect-{failure}')
    assert claimed.claim is not None
    owner = pushd_route.RequestOwner(claimed.claim)
    effect_starts = []
    original_begin_effect = claims.begin_effect

    def observe_begin_effect(*args, **kwargs):
        effect_starts.append(args[1])
        return original_begin_effect(*args, **kwargs)

    monkeypatch.setattr(claims, 'begin_effect', observe_begin_effect)
    if failure == 'deletion_marker':

        def unavailable(_uid, *, fresh):
            raise RuntimeError('deletion marker unavailable')

        monkeypatch.setattr(claims, 'account_deletion_blocks_user_work', unavailable)
        expected = claims.AppIntegrationAccountBlocked
    else:
        now[0] += claims.LEASE_SECONDS * 1000 + 1
        expected = claims.AppIntegrationOwnershipLost

    with pytest.raises(expected):
        owner.begin_sync('effect:rejected')

    row = redis.hgetall(claims._key(claimed.claim.uid, claimed.claim.request_id))
    assert not any(key.startswith(b'effect:') for key in row)
    assert effect_starts == []


def test_deletion_after_webhook_stops_processor_before_generated_effects(monkeypatch):
    class Owner:
        def check_sync(self):
            raise claims.AppIntegrationAccountBlocked('account deletion blocks app integration work')

    app = SimpleNamespace(id='app-1', name='App')
    monkeypatch.setattr(
        app_integrations,
        'generated_compute_allowed',
        lambda *_args: pytest.fail('generated compute must not start for a deleting account'),
    )
    monkeypatch.setattr(
        app_integrations,
        'get_llm',
        lambda *_args: pytest.fail('LLM must not start for a deleting account'),
    )
    with pytest.raises(claims.AppIntegrationAccountBlocked):
        app_integrations._process_proactive_notification(
            'uid-1', app, {'prompt': 'a sufficiently long prompt'}, Owner()
        )


def test_disabled_route_fails_closed_and_caller_identity_isolated(monkeypatch):
    monkeypatch.setenv('PUSHD_APP_INTEGRATIONS_ENABLED', 'true')
    monkeypatch.setenv('PUSHD_APP_INTEGRATIONS_AUDIENCE', 'pushd-audience')
    monkeypatch.setenv('PUSHD_APP_INTEGRATIONS_INVOKER_SA', 'pushd@app.iam.gserviceaccount.com')
    monkeypatch.setenv('PUSHD_APP_INTEGRATIONS_AUTHORIZATION_APPROVED', 'true')
    monkeypatch.setenv('PUSHD_APP_INTEGRATIONS_HEADROOM_APPROVED', 'true')
    monkeypatch.setenv('PUSHD_APP_INTEGRATIONS_RETENTION_APPROVED', 'true')
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'legacy@app.iam.gserviceaccount.com')
    monkeypatch.setenv('SPEAKER_LEARNING_TASKS_INVOKER_SA', 'speaker@app.iam.gserviceaccount.com')
    seen = {}

    def verify(request, *, audience, invoker_sa, log_failure):
        seen.update(audience=audience, invoker_sa=invoker_sa, log_failure=log_failure)
        assert request.headers.get('authorization') == 'Bearer pushd-token'
        return 0

    monkeypatch.setattr(pushd_route, 'verify_configured_cloud_tasks_oidc', verify)
    scope = {'type': 'http', 'method': 'POST', 'path': '/', 'headers': [(b'authorization', b'Bearer pushd-token')]}
    request = Request(scope, receive=lambda: None)
    pushd_route._authorize_pushd_app_integrations(request)
    assert seen == {
        'audience': 'pushd-audience',
        'invoker_sa': 'pushd@app.iam.gserviceaccount.com',
        'log_failure': False,
    }

    monkeypatch.setenv('PUSHD_APP_INTEGRATIONS_INVOKER_SA', 'legacy@app.iam.gserviceaccount.com')
    with pytest.raises(HTTPException) as rejected:
        pushd_route._authorize_pushd_app_integrations(request)
    assert rejected.value.status_code == 503

    monkeypatch.setenv('PUSHD_APP_INTEGRATIONS_INVOKER_SA', 'speaker@app.iam.gserviceaccount.com')
    with pytest.raises(HTTPException) as rejected:
        pushd_route._authorize_pushd_app_integrations(request)
    assert rejected.value.status_code == 503


def test_deletion_between_delivery_and_revalidation_stops_before_catalogue(monkeypatch):
    monkeypatch.setattr(pushd_route, 'account_deletion_blocks_user_work', lambda _uid, fresh: fresh)
    monkeypatch.setattr(
        'utils.apps.get_available_apps', lambda *_args, **_kwargs: pytest.fail('catalogue read after deletion')
    )

    with pytest.raises(HTTPException) as rejected:
        pushd_route._revalidate_before_claim('uid-deleting')
    assert rejected.value.status_code == 410
    assert rejected.value.detail == 'account_blocked'


@pytest.mark.asyncio
async def test_late_executor_keeps_slot_until_real_completion_and_discards_result(monkeypatch):
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    entered = threading.Event()
    release = threading.Event()
    writes = []
    started = asyncio.Event()
    original_slots = pushd_route._slots
    pushd_route._slots = threading.BoundedSemaphore(1)
    assert pushd_route._slots.acquire(blocking=False)
    monkeypatch.setattr(claims, 'check_live', lambda _claim: None)
    monkeypatch.setattr(claims, 'check_token_live', lambda _claim: None)
    monkeypatch.setattr(claims, 'refresh', lambda _claim: False)
    monkeypatch.setattr(claims, 'finish_request', lambda *_args, **_kwargs: True)

    async def direct(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(pushd_route, 'run_blocking', direct)

    async def delayed_integrations(_uid, _segments, _conversation_id, **kwargs):
        owner = kwargs['ownership']
        loop = asyncio.get_running_loop()

        def non_cancellable_executor():
            entered.set()
            release.wait(timeout=5)
            return 'late-result'

        future = loop.run_in_executor(executor, non_cancellable_executor)
        started.set()
        result = await asyncio.shield(future)
        await owner.check()
        writes.append(result)

    monkeypatch.setattr(pushd_route, 'trigger_realtime_integrations', delayed_integrations)
    monkeypatch.setattr(pushd_route.claims, 'LEASE_SECONDS', 0)
    owner = pushd_route.RequestOwner(claims.Claim('uid-1', 'late', 'token-1'))
    payload = pushd_route.RealtimeIntegrationsRequest(request_id='late', uid='uid-1', segments=[{'text': 'x'}])
    worker = asyncio.create_task(pushd_route._run_accepted(owner, payload))

    async def wait_for_worker():
        await asyncio.shield(worker)

    waiter = asyncio.create_task(wait_for_worker())
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        assert await asyncio.to_thread(entered.wait, 1)
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert not worker.done()
        assert not pushd_route._slots.acquire(blocking=False)
        release.set()
        await asyncio.wait_for(worker, timeout=2)
        assert writes == []
        assert pushd_route._slots.acquire(blocking=False)
        pushd_route._slots.release()
    finally:
        release.set()
        if not worker.done():
            await worker
        executor.shutdown(wait=True)
        pushd_route._slots = original_slots


@pytest.mark.asyncio
async def test_route_returns_accepted_while_worker_retains_slot(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()
    workers = []
    original_slots = pushd_route._slots
    pushd_route._slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(pushd_route, '_revalidate_before_claim', lambda _uid: None)
    monkeypatch.setattr(
        pushd_route.claims,
        'claim',
        lambda uid, request_id: claims.ClaimResult(claims.Claim(uid, request_id, 'token-1'), False),
    )
    monkeypatch.setattr(
        pushd_route.claims,
        'register_durable_owner',
        lambda claim: claims.Claim(claim.uid, claim.request_id, claim.token, 1),
    )
    monkeypatch.setattr(pushd_route.claims, 'check_live', lambda _claim: None)
    monkeypatch.setattr(pushd_route.claims, 'finish_request', lambda *_args, **_kwargs: True)

    async def direct(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(pushd_route, 'run_blocking', direct)

    def start(coro, **_kwargs):
        task = asyncio.create_task(coro)
        workers.append(task)
        return task

    monkeypatch.setattr(pushd_route, 'start_background_task', start)

    async def held_integrations(*_args, **_kwargs):
        started.set()
        await release.wait()

    monkeypatch.setattr(pushd_route, 'trigger_realtime_integrations', held_integrations)
    raw = b'{"request_id":"request-1","uid":"uid-1","segments":[]}'
    receives = iter(({'type': 'http.request', 'body': raw, 'more_body': False},))

    async def receive():
        return next(receives)

    request = Request(
        {'type': 'http', 'method': 'POST', 'path': '/', 'headers': [(b'content-type', b'application/json')]},
        receive=receive,
    )
    try:
        result = await asyncio.wait_for(pushd_route.run_realtime_integrations(request), timeout=0.5)
        assert result == {'outcome': 'accepted'}
        await asyncio.wait_for(started.wait(), timeout=0.5)
        assert not pushd_route._slots.acquire(blocking=False)
    finally:
        release.set()
        await asyncio.gather(*workers, return_exceptions=True)
        pushd_route._slots = original_slots


@pytest.mark.asyncio
@pytest.mark.parametrize('blocked_phase', ['claim', 'registration'])
async def test_cancelled_handler_keeps_slot_until_blocked_admission_settles(monkeypatch, blocked_phase):
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    entered_executor = threading.Event()
    release_executor = threading.Event()
    worker_started = asyncio.Event()
    release_worker = asyncio.Event()
    background_tasks = []
    finish_calls = []
    claim_calls = []
    registration_calls = []
    original_slots = pushd_route._slots
    pushd_route._slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(pushd_route, '_revalidate_before_claim', lambda _uid: None)
    monkeypatch.setattr(pushd_route, 'db_executor', executor)

    def block_if_selected(phase):
        if blocked_phase == phase:
            entered_executor.set()
            if not release_executor.wait(timeout=5):
                raise TimeoutError('test executor release was not signaled')

    def blocking_claim(uid, request_id):
        claim_calls.append(request_id)
        block_if_selected('claim')
        return claims.ClaimResult(claims.Claim(uid, request_id, 'token-1'), False)

    monkeypatch.setattr(claims, 'claim', blocking_claim)

    def blocking_registration(claim):
        registration_calls.append(claim.request_id)
        block_if_selected('registration')
        return claims.Claim(claim.uid, claim.request_id, claim.token, 1)

    monkeypatch.setattr(claims, 'register_durable_owner', blocking_registration)
    monkeypatch.setattr(claims, 'check_live', lambda _claim: None)
    monkeypatch.setattr(claims, 'check_token_live', lambda _claim: None)
    monkeypatch.setattr(claims, 'refresh', lambda _claim: False)
    monkeypatch.setattr(
        claims,
        'finish_request',
        lambda *_args, **kwargs: finish_calls.append(kwargs.get('failed', False)) or True,
    )

    def track_background(coro, *, name, **_kwargs):
        task = asyncio.create_task(coro, name=name)
        background_tasks.append(task)
        return task

    monkeypatch.setattr(pushd_route, 'start_background_task', track_background)

    async def held_integrations(*_args, **_kwargs):
        worker_started.set()
        await release_worker.wait()

    monkeypatch.setattr(pushd_route, 'trigger_realtime_integrations', held_integrations)

    raw = b'{"request_id":"request-1","uid":"uid-1","segments":[]}'
    receives = iter(({'type': 'http.request', 'body': raw, 'more_body': False},))

    async def receive():
        return next(receives)

    request = Request(
        {'type': 'http', 'method': 'POST', 'path': '/', 'headers': [(b'content-type', b'application/json')]},
        receive=receive,
    )
    task = asyncio.create_task(pushd_route.run_realtime_integrations(request))
    try:
        assert await asyncio.to_thread(entered_executor.wait, 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not pushd_route._slots.acquire(blocking=False)

        admission = background_tasks[0]
        release_executor.set()
        assert await asyncio.wait_for(admission, timeout=2) == {'outcome': 'accepted'}
        await asyncio.wait_for(worker_started.wait(), timeout=2)
        assert not pushd_route._slots.acquire(blocking=False)

        worker = background_tasks[1]
        release_worker.set()
        await asyncio.wait_for(worker, timeout=2)
        assert claim_calls == ['request-1']
        assert registration_calls == ['request-1']
        assert finish_calls == [False]
        assert pushd_route._slots.acquire(blocking=False)
        pushd_route._slots.release()
    finally:
        release_executor.set()
        release_worker.set()
        for background_task in background_tasks:
            if not background_task.done():
                background_task.cancel()
        await asyncio.gather(*background_tasks, return_exceptions=True)
        executor.shutdown(wait=True)
        pushd_route._slots = original_slots


@pytest.mark.parametrize('integration', [False, True])
def test_source_refusal_inside_message_transaction_also_stops_session_link(monkeypatch, integration):
    database = StrictFirestore()
    monkeypatch.setattr(chat_db, 'get_data_plane_firestore_client', lambda: database)
    monkeypatch.setattr(chat_db, 'get_chat_session', lambda *a, **kw: {'id': 'session'})
    monkeypatch.setattr(chat_db.encryption, 'encrypt', lambda value, _uid: value)
    database.rows[('users', 'owner')] = {'data_protection_level': 'standard'}
    session = ('users', 'owner', 'chat_sessions', 'session')
    database.rows[session] = {'id': 'session', 'message_ids': []}
    checked = []

    def refused(tx, client):
        checked.append((tx, client))
        return False

    if integration:
        from utils.conversations import transcript_delivery

        monkeypatch.setattr(transcript_delivery, 'owner_present_in', lambda tx, client, uid: refused(tx, client))
        assert chat_db.add_integration_chat_message('synthetic', 'app', 'owner') is None
    else:
        assert chat_db.add_app_message('synthetic', 'app', 'owner', 'card', source_fence=refused) is None
    assert len(checked) == 1 and checked[0][1] is database
    assert database.rows[session]['message_ids'] == []
    assert not any('messages' in key for key in database.rows)


@pytest.mark.parametrize('realtime', [False, True])
def test_active_deletion_inside_app_message_transaction_skips_reply_and_link(monkeypatch, realtime):
    from utils.conversations import transcript_delivery

    database = StrictFirestore()
    monkeypatch.setattr(chat_db, 'get_data_plane_firestore_client', lambda: database)
    monkeypatch.setattr(chat_db, 'get_chat_session', lambda *a, **kw: {'id': 'session'})
    monkeypatch.setattr(chat_db.encryption, 'encrypt', lambda value, _uid: value)
    database.rows[('users', 'owner')] = {'data_protection_level': 'standard'}
    database.rows[('account_deletions', 'owner')] = {'wipe_status': 'pending_deletion'}
    session = ('users', 'owner', 'chat_sessions', 'session')
    database.rows[session] = {'id': 'session', 'message_ids': []}

    def current(tx, client):
        return transcript_delivery.visible_in(tx, client, 'owner', 'card', None, realtime)

    assert chat_db.add_app_message('synthetic', 'app', 'owner', 'card', source_fence=current) is None
    assert database.rows[session]['message_ids'] == []
    assert not any('messages' in key for key in database.rows)
