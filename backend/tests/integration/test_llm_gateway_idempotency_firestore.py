"""Exercise gateway replicas through the HTTP contract and a real Firestore transaction."""

import asyncio
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
from threading import Barrier, BoundedSemaphore, Event, Thread
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from httpx import ASGITransport, AsyncClient

from database import _client as firestore_clients, account_deletion_marker
from llm_gateway.gateway import idempotency, idempotency_store
from llm_gateway.gateway.accounting import build_accounting_event
from llm_gateway.gateway.executor import ProviderRegistry
from llm_gateway.gateway.providers import FakeChatCompletionProvider, ProviderFailure, fake_success_response
from llm_gateway.gateway.schemas import FailureClass, ProviderRef, RetryPolicy
from llm_gateway.main import app
from llm_gateway.routers import dependencies, openai_compatible
from utils.llm.idempotency_request import NOTES_DAILY_USAGE_GATEWAY, NOTES_DAILY_USAGE_HEADER

pytestmark = pytest.mark.integration
POST = '/v1/chat/completions/operations'
BODY = {'model': 'omi:auto:conv-structure', 'messages': [{'role': 'user', 'content': 'synthetic prompt'}]}


@pytest.fixture
def db(monkeypatch) -> Iterator[firestore.Client]:
    endpoint = os.getenv('FIRESTORE_EMULATOR_HOST')
    if not endpoint:
        pytest.skip('requires Firestore emulator')
    assert urlsplit('http://' + endpoint).hostname in {'127.0.0.1', 'localhost', '::1'}
    client = firestore.Client(project='based-hardware', credentials=AnonymousCredentials())
    monkeypatch.setenv(idempotency_store.DATA_PLANE_ENV, client.project)
    monkeypatch.setattr(
        firestore_clients, 'get_pinned_data_plane_firestore_client', {client.project: client}.__getitem__
    )
    monkeypatch.setenv('OMI_LLM_GATEWAY_SERVICE_TOKEN', 'test-gateway-service-token')
    monkeypatch.delenv('LLM_GATEWAY_IDEMPOTENCY_ENABLED', raising=False)
    monkeypatch.setenv(idempotency.ENVIRONMENT_SETTING, 'prod')
    yield client
    client.close()


@pytest.fixture
def headers():
    return {
        'Authorization': 'Bearer test-gateway-service-token',
        'X-Omi-Service-Caller': 'backend',
        'X-Omi-User-Uid': f'test-{uuid4()}',
        'Idempotency-Key': str(uuid4()),
    }


def lookup(headers):
    return f'{POST}/{headers["Idempotency-Key"]}'


def use_providers(monkeypatch, provider, fallback=None):
    monkeypatch.setitem(
        app.dependency_overrides,
        dependencies.get_provider_registry,
        lambda: ProviderRegistry({'openai': provider, 'openrouter': fallback or FakeChatCompletionProvider()}),
    )


def docs(db, headers, collection):
    return db.collection('users').document(headers['X-Omi-User-Uid']).collection(collection)


def metered_success(provider_ref, **kwargs):
    return fake_success_response(provider_ref, **kwargs) | {
        'usage': {'prompt_tokens': 20, 'completion_tokens': 5, 'total_tokens': 25}
    }


@pytest.mark.parametrize('hold_on', [False, True], ids=['direct', 'quiet-hold'])
def test_f6_workerd_handback_keeps_one_dispatch_and_rollup(db, headers, monkeypatch, hold_on):
    """Interrupt real Go submission after gateway settlement and resume in Python."""
    import uvicorn
    from database import conversations as conversations_db, llm_usage
    from database.llm_gateway_accounting import USER_DAYS_COLLECTION, _hashed_uid
    from utils.conversations import interrupted_notes
    from utils.conversations.summary_delivery import PROCESS_CONTEXT
    from utils.enrichment import callback
    from utils.enrichment.retry_reason import FirstSummaryCallbackPending
    from utils.llm import conversation_processing
    from utils.llm.conversation_prompt_context import ConversationPromptPrefix
    from utils.llm.finalization_notes_operation import notes_input_revision, notes_v2_operation_id
    from utils.llm.usage_tracker import Features, track_usage
    from utils.rollout import go_finalization_admission as rollout
    from utils.sync import go_finalization, processing_hold

    pg = urlsplit(os.getenv('TEST_DATABASE_URL', ''))
    if pg.hostname != '127.0.0.1' or pg.scheme != 'postgres' or pg.query != 'sslmode=disable':
        pytest.skip('requires isolated local Postgres with the Firestore emulator')
    uid = headers['X-Omi-User-Uid']
    monkeypatch.setattr(llm_usage, 'db', db)
    project = f'demo-sync-replay-{uuid4().hex[:8]}'
    source = firestore.Client(project=project, credentials=AnonymousCredentials())
    monkeypatch.setattr(interrupted_notes, 'get_data_plane_firestore_client', lambda: source)
    monkeypatch.setattr(conversations_db, 'db', source)
    monkeypatch.setattr(conversations_db, 'get_firestore_client', lambda: source)
    monkeypatch.setattr(conversations_db, 'stop_quiet_check_for_conversation', lambda *args, **kwargs: None)
    monkeypatch.setenv('SYNC_PROCESSING_HOLD_ENABLED', 'true' if hold_on else 'false')
    monkeypatch.setattr(go_finalization, '_control_endpoint', lambda: ('https://worker.example.invalid', 'fixture'))
    byok_lookups = []

    def is_byok_active(owner):
        byok_lookups.append(owner)
        return False

    monkeypatch.setattr(go_finalization.users_db, 'is_byok_active', is_byok_active)
    monkeypatch.setattr(rollout, '_switch', rollout._Switch(lambda: {'percents': {rollout.RAMP_NAME: 100}}))
    monkeypatch.setattr(
        rollout.policy, 'in_rollout_cohort', lambda owner, cohort, **_: owner == uid and cohort == rollout.COHORT
    )
    assert not go_finalization.select_new_source('outside-fixture-allowlist')
    assert go_finalization.select_new_source(uid)
    now = datetime.now(timezone.utc)
    start = now - timedelta(minutes=1)
    incoming = {
        'id': 'capture',
        'source': 'omi',
        'status': 'completed',
        'created_at': start,
        'started_at': start,
        'finished_at': now,
        'data_protection_level': 'standard',
        'transcript_segments': [
            {
                'id': 'first',
                'start': 0.0,
                'end': 20.0,
                'speaker_id': 0,
                'is_user': True,
                'text': 'I will write the implementation plan this afternoon and send it to the team for review tomorrow.',
            }
        ],
    }
    assigned, created, _ = conversations_db.assign_sync_conversation(
        uid,
        incoming,
        firestore_client=source,
        can_pin_go_source=go_finalization.new_source_byok_check(uid),
        defer_index=lambda *args: None,
    )
    assert created
    row = source.collection('users').document(uid).collection('conversations').document(assigned['id'])
    if hold_on:
        assert not byok_lookups
        original = row.get().to_dict()
        hold = original[processing_hold.FIELD]
        source_snapshot = processing_hold.content_snapshot(conversations_db.get_conversation(uid, row.id))
        assert hold[processing_hold.GO_CANDIDATE] and 'finalization_engine' not in original
        requests = []
        admissions = []

        def post(_origin, _audience, body):
            # Observe both writes together at the HTTP boundary. The real Go
            # handler below binds this same persisted pin.
            pending = row.get().to_dict()
            assert (pending['finalization_engine'], pending['finalization_owner_epoch']) == ('pending', 1)
            assert pending[processing_hold.FIELD]['held'] is False
            assert pending[processing_hold.FIELD]['pending_since'] is None
            assert pending[processing_hold.FIELD][processing_hold.GO_PENDING_FULL_SNAPSHOT] == source_snapshot
            assert 'full_snapshot' not in pending[processing_hold.FIELD]
            requests.append(body)
            return 200

        quiet_at = hold['last_content_at'] + processing_hold.quiet_seconds()
        clock = [quiet_at - 1]
        context = {'sync_hold': True, 'first_pending_at': hold['pending_since']}
        with monkeypatch.context() as entered:
            entered.setattr(callback, 'time', SimpleNamespace(time=lambda: clock[0]))
            entered.setattr(callback.capture_end_db, 'proven', lambda *args: False)
            entered.setattr(go_finalization, '_post', post)
            entered.setattr(go_finalization, 'record_admission', lambda *args: admissions.append(args))
            token = PROCESS_CONTEXT.set(context)
            try:
                assert callback.enrich_conversation(uid, row.id, 'en') is None
                assert context['defer_reason'] == 'quiet_wait' and not requests and not admissions
                assert not byok_lookups
                assert row.get().to_dict() == original
                clock[0] = quiet_at
                with pytest.raises(FirstSummaryCallbackPending):
                    callback.enrich_conversation(uid, row.id, 'en')
            finally:
                PROCESS_CONTEXT.reset(token)
        assert requests == [dict(owner=uid, conversation=row.id, pending_epoch=1, source_revision=1)]
        assert admissions == [('go', 'admitted')]
    else:
        assert assigned['finalization_engine'] == 'pending'
    assert byok_lookups == [uid]

    provider_ref = ProviderRef(provider='openai', model='fixture-notes')
    provider = FakeChatCompletionProvider(
        [
            metered_success(
                provider_ref,
                content=json.dumps(
                    {'title': 'Original Plan', 'overview': 'Original overview', 'emoji': '📝', 'category': 'work'}
                ),
            ),
            metered_success(
                provider_ref,
                content=json.dumps(
                    {'title': 'Updated Plan', 'overview': 'Updated overview', 'emoji': '📝', 'category': 'work'}
                ),
            ),
        ]
    )
    use_providers(monkeypatch, provider)
    monkeypatch.setenv('OMI_SHAPED_AGENT_MODE', 'on')
    monkeypatch.setenv('OMI_LLM_GATEWAY_FEATURE_MODE', 'gateway')
    monkeypatch.setenv('NOTES_PACKET_V2_MODE', 'off')
    monkeypatch.setenv('NO_PROXY', '*')
    monkeypatch.setenv('no_proxy', '*')
    rollup = db.collection(USER_DAYS_COLLECTION).document(f'{now.date()}_{_hashed_uid(uid)}')
    daily = docs(db, headers, 'llm_usage').document(now.date().isoformat())

    def counts():
        notes = daily.get().get('conv_structure')
        return len(provider.calls), rollup.get().get('attempts'), sum(model['call_count'] for model in notes.values())

    def recover(revision):
        snapshot = row.get().to_dict()
        assert snapshot['sync_content_revision'] == revision and snapshot['finalization_engine'] == 'python'
        with interrupted_notes.resume_interrupted_notes(uid, row.id, snapshot):
            with notes_input_revision(revision), track_usage(uid, Features.CONVERSATION_STRUCTURE):
                notes = conversation_processing.get_conversation_notes(
                    ConversationPromptPrefix(
                        conversation_id=row.id, context=f'FULL TRANSCRIPT\nEvidence for revision {revision}'
                    ),
                    uid=uid,
                    started_at=start,
                    language_code='en',
                    tz='UTC',
                    task_intelligence_capture=False,
                )
            assert conversations_db.persist_processing_result_with_lifecycle(
                uid,
                {
                    'id': row.id,
                    'status': 'completed',
                    'sync_content_revision': revision,
                    'structured': notes.model_dump(),
                },
            )
        return notes

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
        monkeypatch.setenv('OMI_LLM_GATEWAY_URL', origin)
        server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error'))
        thread = Thread(target=server.run, kwargs={'sockets': [listener]})
        thread.start()
        try:
            result = subprocess.run(
                ['go', 'test', '-race', '-count=1', '-run', '^TestInterruptedNotesHandbackReplay$', './cmd/workerd'],
                cwd=Path(__file__).resolve().parents[3] / 'backend-go',
                env={
                    **os.environ,
                    'OMI_F6_HANDOFF_FIXTURE': json.dumps(
                        {'Project': project, 'Origin': origin, 'Key': '0' * 64, 'Owner': uid, 'Conversation': row.id}
                    ),
                },
                text=True,
                capture_output=True,
                timeout=180,
                check=False,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            assert counts() == (1, 1, 1)
            snapshot = row.get().to_dict()
            marker = snapshot['go_finalization_custody']['interrupted_notes_receipt']
            assert marker['operation_id'] == notes_v2_operation_id(snapshot['finalization_job_id'], 1)
            if hold_on:
                assert 'full_snapshot' not in snapshot[processing_hold.FIELD]
                assert snapshot[processing_hold.FIELD][processing_hold.GO_PENDING_FULL_SNAPSHOT] == source_snapshot
            assert recover(1).overview == 'Original overview'
            assert row.get().get('go_finalization_custody.interrupted_notes_receipt.reconciled') is True
            assert counts() == (1, 1, 1)
            row.update({'sync_content_revision': 2})
            assert recover(2).overview == 'Updated overview'
            assert counts() == (2, 2, 2)
            assert recover(2).overview == 'Updated overview'
            assert counts() == (2, 2, 2)
        finally:
            server.should_exit = True
            thread.join(timeout=15)
            source.close()
            assert not thread.is_alive()


def test_replay_and_lookup_use_one_dispatch_across_clients(db, headers, monkeypatch):
    entered, release = Event(), Event()
    traces = []

    class HeldProvider(FakeChatCompletionProvider):
        async def create_chat_completion(self, request, **kwargs):
            entered.set()
            assert await asyncio.to_thread(release.wait, 12)
            return await super().create_chat_completion(request, **kwargs)

    provider = HeldProvider()
    use_providers(monkeypatch, provider)
    monkeypatch.setattr(openai_compatible, 'schedule_attempt_trace', lambda ctx, trace: traces.append((ctx, trace)))

    with TestClient(app) as client, TestClient(app) as other, ThreadPoolExecutor() as workers:
        first = workers.submit(client.post, POST, json=BODY, headers=headers)
        try:
            assert entered.wait(10)
            pending = other.post(POST, json=BODY, headers=headers)
            assert pending.status_code == 409
            assert pending.json()['error']['code'] == 'idempotency_pending'
            assert pending.headers['Retry-After'] == '2'
            assert other.get(lookup(headers), headers=headers).json()['error']['code'] == 'idempotency_pending'
            conflict = other.post(POST, json={**BODY, 'temperature': 0.7}, headers=headers)
            assert conflict.json()['error']['code'] == 'idempotency_conflict'
        finally:
            release.set()
        committed = first.result(timeout=10)
        assert committed.status_code == 200
        assert committed.headers['X-Omi-Idempotency-Key'] == headers['Idempotency-Key']
        replay = other.post(POST, json=dict(reversed(list(BODY.items()))), headers=headers)
        assert replay.content == committed.content
        assert other.get(lookup(headers), headers=headers).content == committed.content
        assert other.get(lookup(headers), headers={**headers, 'X-Omi-User-Uid': 'other-test-user'}).status_code == 404
        assert other.get(lookup(headers)).status_code == 401
        changed_credential = other.post(POST, json=BODY, headers={**headers, 'X-Omi-Byok-Openai-Key': 'test-key'})
        assert changed_credential.json()['error']['code'] == 'idempotency_conflict'

    assert len(provider.calls) == 1
    assert len(traces) == 1
    context, trace = traces[0]
    assert context.request_id == headers['Idempotency-Key'] and len(trace.attempts) == 1
    claims = list(docs(db, headers, idempotency_store.CLAIMS).stream())
    results = list(docs(db, headers, idempotency_store.RESULTS).stream())
    assert context.idempotency_scope == claims[0].id == results[0].id
    row = build_accounting_event(context, trace.attempts[0]).as_dict()
    assert row['idempotency_environment'] == 'prod'
    assert row['idempotency_scope'] == claims[0].id
    claim = claims[0].to_dict()
    assert claim['environment'] == 'prod'
    result = results[0].to_dict()
    assert set(claim) == {
        'state',
        'fingerprint',
        'key_version',
        'environment',
        'claim_token',
        'started_at',
        'expires_at',
        'result_expires_at',
    }
    assert claim['expires_at'] - claim['started_at'] == timedelta(days=30)
    assert result['expires_at'] == claim['result_expires_at']
    assert timedelta(hours=24) <= result['expires_at'] - claim['started_at'] < timedelta(hours=24, minutes=1)
    assert committed.content not in result['sealed']


def test_dev_and_prod_isolate_operations_in_shared_customer_project(db, headers, monkeypatch):
    model = ProviderRef(provider='openai', model='test-model')
    provider = FakeChatCompletionProvider([fake_success_response(model, content=env) for env in ('dev', 'prod')])
    use_providers(monkeypatch, provider)
    headers = {**headers, 'X-Omi-Tenant-Id': 'shared-test-tenant'}

    with TestClient(app) as dev, TestClient(app) as prod:
        monkeypatch.setenv(idempotency.ENVIRONMENT_SETTING, 'dev')
        dev_result = dev.post(POST, json=BODY, headers=headers)
        assert dev_result.status_code == 200
        assert dev_result.json()['choices'][0]['message']['content'] == 'dev'

        monkeypatch.setenv(idempotency.ENVIRONMENT_SETTING, 'prod')
        assert prod.get(lookup(headers), headers=headers).status_code == 404
        prod_result = prod.post(POST, json=BODY, headers=headers)
        assert prod_result.status_code == 200
        assert prod_result.json()['choices'][0]['message']['content'] == 'prod'
        assert prod.get(lookup(headers), headers=headers).content == prod_result.content
        assert prod.post(POST, json=BODY, headers=headers).content == prod_result.content

        monkeypatch.setenv(idempotency.ENVIRONMENT_SETTING, 'dev')
        assert dev.get(lookup(headers), headers=headers).content == dev_result.content
        assert dev.post(POST, json=BODY, headers=headers).content == dev_result.content

    assert len(provider.calls) == 2
    claims = {doc.get('environment'): doc.id for doc in docs(db, headers, idempotency_store.CLAIMS).stream()}
    results = {doc.get('environment'): doc.id for doc in docs(db, headers, idempotency_store.RESULTS).stream()}
    assert claims == results
    assert set(claims) == {'dev', 'prod'}
    assert claims['dev'] != claims['prod']


@pytest.mark.parametrize('collection', [idempotency_store.CLAIMS, idempotency_store.RESULTS])
def test_replay_and_lookup_reject_wrong_environment_records(db, headers, monkeypatch, collection):
    provider = FakeChatCompletionProvider()
    use_providers(monkeypatch, provider)

    with TestClient(app) as client:
        assert client.post(POST, json=BODY, headers=headers).status_code == 200
        (record,) = docs(db, headers, collection).stream()
        record.reference.update({'environment': 'dev'})
        for response in (client.get(lookup(headers), headers=headers), client.post(POST, json=BODY, headers=headers)):
            assert response.status_code == 503
            assert response.json()['error']['code'] == 'idempotency_store_unavailable'
    assert len(provider.calls) == 1


def test_settlement_rejects_a_claim_from_another_environment(db, headers):
    operation = idempotency_store.Operation(headers['X-Omi-User-Uid'], uuid4().hex, 'prod')
    store = idempotency_store.Store(operation, client=db)
    assert store.claim_or_replay(b'test-request') is None
    store.claim.update({'environment': 'dev'})

    with pytest.raises(idempotency_store.IdempotencyError, match='idempotency_store_unavailable'):
        store.finish(idempotency_store.StoredResponse(200, b'{}'))
    assert store.claim.get().get('state') == 'pending'
    assert not store.result.get().exists


def test_provider_timeout_and_result_expiry_keep_the_claim(db, headers, monkeypatch):
    provider = FakeChatCompletionProvider([ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT)])
    fallback = FakeChatCompletionProvider()
    use_providers(monkeypatch, provider, fallback)
    resolve = openai_compatible.resolve_chat_completion_route

    def resolve_with_retries(*args):
        route = resolve(*args)
        retry = RetryPolicy(max_attempts=3)
        return replace(
            route,
            active_route=route.active_route.model_copy(update={'retry': retry}),
            last_known_good_route=route.last_known_good_route.model_copy(update={'retry': retry}),
        )

    monkeypatch.setattr(openai_compatible, 'resolve_chat_completion_route', resolve_with_retries)

    with TestClient(app) as client:
        initial = client.post(POST, json=BODY, headers=headers)
        assert initial.status_code == 502
        for response in (client.post(POST, json=BODY, headers=headers), client.get(lookup(headers), headers=headers)):
            assert response.status_code == 409
            assert response.json()['error']['code'] == 'idempotency_indeterminate'
        assert len(provider.calls) == 1
        assert fallback.calls == []

        (claim,) = docs(db, headers, idempotency_store.CLAIMS).stream()
        claim.reference.update(
            {'state': 'pending', 'started_at': datetime.now(timezone.utc) - idempotency_store.PENDING_WINDOW}
        )
        assert client.post(POST, json=BODY, headers=headers).json()['error']['code'] == 'idempotency_indeterminate'
        assert len(provider.calls) == 1

        fresh = {**headers, 'Idempotency-Key': str(uuid4())}
        assert client.post(POST, json=BODY, headers=fresh).status_code == 200
        for snapshot in docs(db, headers, idempotency_store.RESULTS).stream():
            docs(db, headers, idempotency_store.CLAIMS).document(snapshot.id).update(
                {'result_expires_at': datetime.now(timezone.utc) - timedelta(seconds=1)}
            )
            snapshot.reference.delete()
        assert client.get(lookup(fresh), headers=fresh).status_code == 410
        assert client.post(POST, json=BODY, headers=fresh).status_code == 410
        assert len(provider.calls) == 2


def test_failed_commit_and_account_deletion_fail_closed(db, headers, monkeypatch):
    provider = FakeChatCompletionProvider()
    use_providers(monkeypatch, provider)

    def fail_after_commit(store, *args):
        finish(store, *args)
        raise RuntimeError('synthetic lost commit acknowledgement')

    finish = idempotency_store.Store.finish
    monkeypatch.setattr(idempotency_store.Store, 'finish', fail_after_commit)
    with TestClient(app) as client:
        first = client.post(POST, json=BODY, headers=headers)
        assert first.status_code == 503
        committed = client.get(lookup(headers), headers=headers)
        assert committed.status_code == 200
        assert client.post(POST, json=BODY, headers=headers).content == committed.content
        assert len(provider.calls) == 1

        account_deletion_marker.account_deletion_document(headers['X-Omi-User-Uid'], firestore_client=db).set(
            {'wipe_status': 'pending_deletion'}
        )
        assert client.get(lookup(headers), headers=headers).status_code == 403
        assert client.post(POST, json=BODY, headers=headers).status_code == 403
        fresh = {**headers, 'Idempotency-Key': str(uuid4())}
        assert client.post(POST, json=BODY, headers=fresh).status_code == 403
        assert len(provider.calls) == 1


def test_oversized_result_is_never_returned_or_dispatched_again(db, headers, monkeypatch):
    provider = FakeChatCompletionProvider()
    use_providers(monkeypatch, provider)
    monkeypatch.setattr(idempotency_store, 'MAX_RESULT_BYTES', 16)
    with TestClient(app) as client:
        first = client.post(POST, json=BODY, headers=headers)
        assert first.json()['error']['code'] == 'idempotency_indeterminate'
        assert client.post(POST, json=BODY, headers=headers).content == first.content
        assert len(provider.calls) == 1
        assert list(docs(db, headers, idempotency_store.RESULTS).stream()) == []


def test_deletion_started_during_dispatch_prevents_settlement(db, headers, monkeypatch):
    class DeletingProvider(FakeChatCompletionProvider):
        async def create_chat_completion(self, request, **kwargs):
            response = await super().create_chat_completion(request, **kwargs)
            account_deletion_marker.account_deletion_document(headers['X-Omi-User-Uid'], firestore_client=db).set(
                {'wipe_status': 'pending_deletion'}
            )
            return response

    provider = DeletingProvider()
    use_providers(monkeypatch, provider)
    with TestClient(app) as client:
        assert client.post(POST, json=BODY, headers=headers).status_code == 403
        assert client.get(lookup(headers), headers=headers).status_code == 403
        assert len(provider.calls) == 1
        assert list(docs(db, headers, idempotency_store.RESULTS).stream()) == []


def test_claim_expiry_does_not_renew_or_allow_a_stale_settlement(db, headers):
    operation = idempotency_store.Operation(headers['X-Omi-User-Uid'], uuid4().hex, 'local')
    original = idempotency_store.Store(operation, client=db)
    canonical = b'test-request'
    response = idempotency_store.StoredResponse(200, b'{}')
    assert original.claim_or_replay(canonical) is None
    expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    original.claim.update({'expires_at': expires_at})
    replacement = idempotency_store.Store(operation, client=db)

    for invoke in (
        lambda: replacement.claim_or_replay(canonical),
        replacement.lookup,
        lambda: original.finish(response),
    ):
        with pytest.raises(idempotency_store.IdempotencyError, match='idempotency_expired'):
            invoke()
    assert original.claim.get().to_dict()['expires_at'] == expires_at

    # The emulator does not run the Firestore TTL sweeper. Model its deletion.
    original.claim.delete()
    assert replacement.claim_or_replay(canonical) is None
    with pytest.raises(idempotency_store.IdempotencyError, match='idempotency_indeterminate'):
        original.finish(response)
    replacement.finish(response)
    assert replacement.lookup() == response


def test_concurrent_fresh_claims_have_one_winner(db, headers):
    operation = idempotency_store.Operation(headers['X-Omi-User-Uid'], uuid4().hex, 'local')
    stores = [idempotency_store.Store(operation, client=db) for _ in range(2)]
    start = Barrier(2, timeout=10)

    def compete(store):
        start.wait()
        try:
            assert store.claim_or_replay(b'same-request') is None
        except idempotency_store.IdempotencyError as exc:
            assert exc.status == 409
            return exc.code
        return 'claimed'

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(compete, store) for store in stores]
        assert sorted(future.result(timeout=20) for future in futures) == ['claimed', 'idempotency_pending']


@pytest.mark.parametrize('marker', [{'X-Omi-Llm-Feature': 'proactivity_v2_memory'}, {'X-Omi-Proactivity-Item': ''}])
@pytest.mark.parametrize('marked_first', [False, True])
def test_proactivity_is_rejected_before_claim_or_replay(db, headers, monkeypatch, marker, marked_first):
    provider = FakeChatCompletionProvider()
    use_providers(monkeypatch, provider)
    with TestClient(app) as client:
        if not marked_first:
            assert client.post(POST, json=BODY, headers=headers).status_code == 200
        rejected = client.post(POST, json=BODY, headers={**headers, **marker})
        assert rejected.status_code == 400
        assert rejected.json()['error']['code'] == 'idempotency_proactivity_unsupported'
        if marked_first:
            assert list(docs(db, headers, idempotency_store.CLAIMS).stream()) == []
            assert not provider.calls
            assert client.post(POST, json={**BODY, 'stream': False}, headers=headers).status_code == 200
        assert len(provider.calls) == 1


def test_rotation_preserves_replay_across_mixed_replicas(db, headers, monkeypatch):
    provider = FakeChatCompletionProvider()
    use_providers(monkeypatch, provider)
    old_secret, new_secret = 'old-test-secret-' * 3, 'new-test-secret-' * 3
    active, secondary = idempotency_store.ACTIVE_SECRET_ENV, idempotency_store.SECONDARY_SECRET_ENV
    monkeypatch.delenv(active, raising=False)
    monkeypatch.setenv('ENCRYPTION_SECRET', old_secret)
    monkeypatch.setenv(secondary, new_secret)
    with TestClient(app) as client:
        old_result = client.post(POST, json=BODY, headers=headers)
        assert old_result.status_code == 200
        (old_claim,) = docs(db, headers, idempotency_store.CLAIMS).stream()

        monkeypatch.setenv(active, new_secret)
        monkeypatch.setenv(secondary, old_secret)
        assert client.post(POST, json=BODY, headers=headers).content == old_result.content
        assert client.get(lookup(headers), headers=headers).content == old_result.content
        assert client.post(POST, json={**BODY, 'temperature': 0.8}, headers=headers).status_code == 409
        fresh = {**headers, 'Idempotency-Key': str(uuid4())}
        new_result = client.post(POST, json=BODY, headers=fresh)
        assert new_result.status_code == 200
        versions = {doc.get('key_version') for doc in docs(db, headers, idempotency_store.CLAIMS).stream()}
        assert old_claim.get('key_version') in versions and len(versions) == 2

        monkeypatch.delenv(active)
        monkeypatch.setenv(secondary, new_secret)
        assert client.post(POST, json=BODY, headers=fresh).content == new_result.content
        assert client.get(lookup(fresh), headers=fresh).content == new_result.content
        monkeypatch.delenv(secondary)
        assert client.post(POST, json=BODY, headers=fresh).status_code == 503
        assert client.get(lookup(fresh), headers=fresh).status_code == 503
        assert len(provider.calls) == 2


def test_inflight_completion_settles_when_claim_and_lookup_pool_is_full(db, headers, monkeypatch):
    entered, provider_release, storage_release = Event(), Event(), Event()

    class HeldProvider(FakeChatCompletionProvider):
        async def create_chat_completion(self, request, **kwargs):
            entered.set()
            assert await asyncio.to_thread(provider_release.wait, 15)
            return await super().create_chat_completion(request, **kwargs)

    provider = HeldProvider()
    use_providers(monkeypatch, provider)
    with TestClient(app) as client, TestClient(app) as other, ThreadPoolExecutor(max_workers=1) as caller:
        request = caller.submit(client.post, POST, json=BODY, headers=headers)
        try:
            assert entered.wait(10)
            pool = idempotency.gateway_idempotency_executor
            occupied = [pool.submit(storage_release.wait, 20) for _ in range(16)]
            try:
                assert other.get(lookup(headers), headers=headers).json()['error']['code'] == 'idempotency_store_busy'
                provider_release.set()
                committed = request.result(timeout=10)
                assert committed.status_code == 200
                assert committed.headers['X-Omi-Idempotency-Key'] == headers['Idempotency-Key']
            finally:
                storage_release.set()
                for worker in occupied:
                    assert worker.result(timeout=2)
        finally:
            provider_release.set()
        assert other.post(POST, json=BODY, headers=headers).content == committed.content
        assert other.get(lookup(headers), headers=headers).content == committed.content
    assert len(provider.calls) == 1


def test_schema_property_order_conflicts_but_envelope_order_replays(db, headers, monkeypatch):
    provider = FakeChatCompletionProvider()
    use_providers(monkeypatch, provider)
    inner = {'a': {'type': 'string'}, 'b': {'type': 'boolean'}}
    nested = {'type': 'object', 'properties': inner, 'required': ['a', 'b'], 'additionalProperties': False}
    properties = {'first': {'type': 'string'}, 'second': nested}
    schema = {
        'type': 'object',
        'properties': properties,
        'required': ['first', 'second'],
        'additionalProperties': False,
    }

    def payload(definition):
        return {
            **BODY,
            'model': 'omi:auto:chat-structured',
            'response_format': {
                'type': 'json_schema',
                'json_schema': {'name': 'ordered_pair', 'strict': True, 'schema': definition},
            },
        }

    with TestClient(app) as client:
        committed = client.post(POST, json=payload(schema), headers=headers)
        assert committed.status_code == 200
        reordered_envelope = dict(reversed(list(payload(dict(reversed(list(schema.items())))).items())))
        assert client.post(POST, json=reordered_envelope, headers=headers).content == committed.content
        changed = payload({**schema, 'properties': dict(reversed(list(properties.items())))})
        conflict = client.post(POST, json=changed, headers=headers)
        assert conflict.status_code == 409
        assert conflict.json()['error']['code'] == 'idempotency_conflict'
        changed_nested = payload(
            {
                **schema,
                'properties': {**properties, 'second': {**nested, 'properties': dict(reversed(list(inner.items())))}},
            }
        )
        assert client.post(POST, json=changed_nested, headers=headers).json()['error']['code'] == 'idempotency_conflict'
    assert len(provider.calls) == 1


def test_canceled_post_keeps_queued_settlement_and_recovers_paid_result(db, headers, monkeypatch):
    provider = FakeChatCompletionProvider()
    use_providers(monkeypatch, provider)
    permits = BoundedSemaphore(1)
    monkeypatch.setattr(idempotency, '_settlement_slots', permits)

    async def exercise():
        submitted = asyncio.Event()
        pending = Future()
        queued_work = None

        def hold_before_start(fn, *args):
            nonlocal queued_work
            assert queued_work is None
            queued_work = (fn, args)
            submitted.set()
            return pending

        def run_worker():
            assert queued_work is not None
            assert pending.set_running_or_notify_cancel(), 'HTTP cancellation discarded the queued settlement'
            fn, args = queued_work
            pending.set_result(fn(*args))

        monkeypatch.setattr(idempotency.gateway_settlement_executor, 'submit', hold_before_start)
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://testserver') as client:
            post = asyncio.create_task(client.post(POST, json=BODY, headers=headers))
            try:
                await asyncio.wait_for(submitted.wait(), timeout=10)
                assert not pending.running()
                assert len(provider.calls) == 1
            finally:
                post.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await post
            await asyncio.sleep(0)
            assert not pending.cancelled()
            assert not permits.acquire(blocking=False)
            await asyncio.wait_for(asyncio.to_thread(run_worker), timeout=10)
            assert permits.acquire(blocking=False), 'settlement did not return its permit'
            permits.release()

            recovered = await client.get(lookup(headers), headers=headers)
            assert recovered.status_code == 200
            assert recovered.headers['X-Omi-Idempotency-Key'] == headers['Idempotency-Key']
            assert recovered.json()['choices'][0]['message']['content']
            replay = await client.post(POST, json=BODY, headers=headers)
            assert replay.status_code == 200
            assert replay.content == recovered.content
            assert len(provider.calls) == 1

    asyncio.run(exercise())


class WorkerCrash(BaseException):
    """Terminate the delivery before its notes checkpoint can be written."""


@pytest.mark.parametrize('failure', ['worker_crash', 'lost_response'])
async def test_v2_finalization_redelivery_and_admission_rollback(db, headers, monkeypatch, failure):
    from database import conversation_finalization_jobs as jobs
    from fastapi import FastAPI
    from routers import conversation_finalization as worker
    from utils.conversations import demand_processing
    from utils.conversations.finalizer import ConversationFinalizationDisposition
    from database.conversation_finalization_schema import FINALIZATION_JOBS_COLLECTION
    from database.llm_gateway_accounting import ATTEMPTS_COLLECTION, USER_DAYS_COLLECTION, _hashed_uid
    from utils.llm.idempotency_request import NOTES_V2_ROUTE
    from utils.llm.finalization_notes_operation import (
        notes_input_revision,
        notes_v2_operation_id,
        route_notes_operation,
        verify_notes_receipt,
    )

    uid = headers['X-Omi-User-Uid']
    headers.pop('Idempotency-Key')
    provider = FakeChatCompletionProvider()
    use_providers(monkeypatch, provider)
    user = db.collection('users').document(uid)
    row = user.collection('conversations').document('capture')
    row.set({'status': 'in_progress', 'sync_content_revision': 1, 'has_content': True})
    monkeypatch.setenv('CONVERSATION_NOTES_AGENT_ENABLED', 'off')
    monkeypatch.setenv('LISTEN_FINALIZATION_NOTES_V2_ADMISSION', 'on')
    intent = jobs.create_or_get_finalization_intent(
        uid,
        row.id,
        requires_byok=False,
        finalization_admission=lambda _: {'terminal': False, 'accepted': True, 'fanout_key': 'fixture'},
        firestore_client=db,
    )
    job_id = intent['job_id']
    job = db.collection(FINALIZATION_JOBS_COLLECTION).document(job_id)
    assert job.get().get('notes_gateway_protocol') == 2
    operations = []
    toss_response = failure == 'lost_response'

    class GatewayTransport(ASGITransport):
        async def handle_async_request(self, request):
            operations.append((request.url.path, request.headers['Idempotency-Key']))
            response = await super().handle_async_request(request)
            if toss_response and len(operations) == 1:
                assert response.status_code == 200
                await response.aclose()
                raise TimeoutError('gateway response lost after settlement')
            return response

    async def checkpoint_boundary(_uid, _cid, *, dispatch_generation, lease_epoch, **kwargs):
        snapshot = row.get().to_dict()
        revision = snapshot['sync_content_revision']
        async with AsyncClient(
            transport=GatewayTransport(app=app),
            base_url='http://gateway.local',
            event_hooks={'request': [route_notes_operation], 'response': [verify_notes_receipt]},
        ) as client:
            changed_body = {**BODY, 'messages': [{'role': 'user', 'content': f'synthetic revision {revision}'}]}
            with notes_input_revision(revision):
                response = await client.post('/v1/chat/completions', json=changed_body, headers=headers)
            assert response.status_code == 200, response.text
        if failure == 'worker_crash' and len(operations) == 1:
            raise WorkerCrash()
        row.update({'notes_llm_output_hash': f'checkpoint-{revision}'})
        assert jobs.mark_finalization_retryable(job_id, dispatch_generation, lease_epoch, firestore_client=db)
        return ConversationFinalizationDisposition.deferred

    monkeypatch.setattr(jobs, '_client', lambda client=None: client or db)
    monkeypatch.setattr(demand_processing, 'admit', lambda *args, **kwargs: True)
    monkeypatch.setattr(worker, 'try_acquire_job_run_lock', lambda *_: 'local-test-lock')
    monkeypatch.setattr(worker, 'release_job_run_lock', lambda *_: None)
    monkeypatch.setattr(worker, 'should_skip_background_account_mutation', lambda *_: False)
    monkeypatch.setattr(worker, 'account_deletion_blocks_user_work', lambda *_: False)
    monkeypatch.setattr(worker, 'finalize_persisted_conversation', checkpoint_boundary)
    worker_app = FastAPI()
    worker_app.include_router(worker.router)
    worker_app.dependency_overrides[worker.verify_listen_finalization_cloud_tasks_oidc] = lambda: 0

    async def deliver(generation):
        async with AsyncClient(transport=ASGITransport(app=worker_app), base_url='http://worker.local') as client:
            return await client.post(
                '/v1/conversation-finalization-jobs/run',
                json={'job_id': job_id, 'dispatch_generation': generation},
            )

    if failure == 'worker_crash':
        with pytest.raises(WorkerCrash):
            await deliver(1)
        assert job.get().get('status') == 'leased'
        job.update({'lease_expires_at': datetime.now(timezone.utc) - timedelta(seconds=1)})
    else:
        lost = await deliver(1)
        assert lost.status_code == 500 and lost.json()['status'] == 'retry'
        assert job.get().get('status') == 'queued'
    assert 'notes_llm_output_hash' not in row.get().to_dict()
    assert len(provider.calls) == 1
    rollup = db.collection(USER_DAYS_COLLECTION).document(f'{datetime.now(timezone.utc).date()}_{_hashed_uid(uid)}')
    assert rollup.get().get('attempts') == 1
    keyed = db.collection(ATTEMPTS_COLLECTION).where(filter=firestore.FieldFilter('keyed_notes_owner', '==', uid))
    assert [doc.get('state') for doc in keyed.stream()] == ['committed']
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://gateway.local') as gateway:
        key = operations[0][1]
        receipt = await gateway.get(f'{NOTES_V2_ROUTE}/{key}', headers=headers)
        assert receipt.status_code == 200
        assert receipt.headers['X-Omi-Idempotency-Key'] == key
    assert len(provider.calls) == rollup.get().get('attempts') == 1

    # Roll back admission and redeliver the already pinned job.
    monkeypatch.setenv('LISTEN_FINALIZATION_NOTES_V2_ADMISSION', 'off')
    recovered = await deliver(1)
    assert recovered.status_code == 200 and recovered.json()['status'] == 'deferred'
    assert job.get().get('lease_epoch') == 2
    assert len(provider.calls) == rollup.get().get('attempts') == 1
    assert operations[:2] == [operations[0]] * 2
    assert operations[0] == (NOTES_V2_ROUTE, notes_v2_operation_id(job_id, 1))

    # Simulate a later dispatch generation with updated input and the same job pin.
    replay = jobs.claim_finalization_replay(job_id, stale_after=timedelta(0), firestore_client=db)
    assert replay['dispatch_generation'] == 2 and replay['created']
    row.update({'sync_content_revision': 2})
    changed = await deliver(2)
    assert changed.status_code == 200 and changed.json()['status'] == 'deferred'
    assert operations[2][0] == NOTES_V2_ROUTE and operations[2][1] != operations[0][1]
    assert len(provider.calls) == rollup.get().get('attempts') == 2
    assert job.get().get('notes_gateway_protocol') == 2
    monkeypatch.setenv('LISTEN_FINALIZATION_NOTES_V2_ADMISSION', 'on')
    monkeypatch.setenv('CONVERSATION_NOTES_AGENT_ENABLED', 'on')
    next_capture = user.collection('conversations').document('agent-enabled')
    next_capture.set({'status': 'in_progress', 'has_content': True})
    next_job = jobs.create_or_get_finalization_intent(
        uid,
        next_capture.id,
        requires_byok=False,
        finalization_admission=lambda _: {'terminal': False, 'accepted': True, 'fanout_key': 'fixture'},
        firestore_client=db,
    )
    assert 'notes_gateway_protocol' not in jobs.get_finalization_job(next_job['job_id'], firestore_client=db)


@pytest.mark.parametrize('sweep_first', [False, True])
def test_v2_deletion_marker_prevents_result_and_rollup(db, headers, monkeypatch, sweep_first):
    from database.llm_gateway_accounting import ATTEMPTS_COLLECTION, USER_DAYS_COLLECTION, _hashed_uid
    from database.user_data_deletion import purge_keyed_notes_attempts
    from utils.llm.idempotency_request import NOTES_V2_ROUTE

    uid = headers['X-Omi-User-Uid']
    headers[NOTES_DAILY_USAGE_HEADER] = NOTES_DAILY_USAGE_GATEWAY

    class DeleteAfterProvider(FakeChatCompletionProvider):
        async def create_chat_completion(self, request, **kwargs):
            response = await super().create_chat_completion(request, **kwargs)
            marker = account_deletion_marker.account_deletion_document(uid, firestore_client=db)
            await asyncio.to_thread(marker.set, {'wipe_status': 'running'})
            if sweep_first:
                await asyncio.to_thread(purge_keyed_notes_attempts, uid, db)
            return response

    provider = DeleteAfterProvider([metered_success(ProviderRef(provider='openai', model='fixture-notes'))])
    use_providers(monkeypatch, provider)
    with TestClient(app) as client:
        first = client.post(NOTES_V2_ROUTE, json=BODY, headers=headers)
        second = client.post(NOTES_V2_ROUTE, json=BODY, headers=headers)
    assert len(provider.calls) == 1
    assert first.status_code == second.status_code == 403
    assert first.json()['error']['code'] == 'idempotency_owner_unavailable'
    rows = list(
        db.collection(ATTEMPTS_COLLECTION).where(filter=firestore.FieldFilter('keyed_notes_owner', '==', uid)).stream()
    )
    if sweep_first:
        assert not rows
    else:
        assert len(rows) == 1 and rows[0].get('state') == 'pending'
        assert 'keyed_notes_result' not in rows[0].to_dict()
        purge_keyed_notes_attempts(uid, db)
        assert not rows[0].reference.get().exists
    rollup = db.collection(USER_DAYS_COLLECTION).document(f'{datetime.now(timezone.utc).date()}_{_hashed_uid(uid)}')
    assert not rollup.get().exists
    assert not list(docs(db, headers, 'llm_usage').stream())


@pytest.mark.parametrize('project_daily_usage', [False, True], ids=['legacy', 'gateway-daily-usage'])
def test_v2_measures_firestore_cost_and_committed_post_collision(db, headers, monkeypatch, project_daily_usage):
    from collections import Counter
    from utils.llm.idempotency_request import NOTES_V2_ROUTE

    provider = FakeChatCompletionProvider([metered_success(ProviderRef(provider='openai', model='fixture-notes'))])
    use_providers(monkeypatch, provider)
    db.collection('users').document(headers['X-Omi-User-Uid']).set({'subscription': {'plan': 'pro'}})
    if project_daily_usage:
        headers[NOTES_DAILY_USAGE_HEADER] = NOTES_DAILY_USAGE_GATEWAY
    operations = Counter()
    api = db._firestore_api
    read = api.batch_get_documents
    commit = api.commit

    def observe_reads(request, *args, **kwargs):
        operations['reads'] += len(request['documents'])
        return read(request, *args, **kwargs)

    def observe_commit(request, *args, **kwargs):
        result = commit(request, *args, **kwargs)
        operations['writes'] += len(request['writes'])
        return result

    monkeypatch.setattr(api, 'batch_get_documents', observe_reads)
    monkeypatch.setattr(api, 'commit', observe_commit)
    replays = idempotency.V2_POST_OUTCOMES.labels('prod', 'replay')
    dispatches = idempotency.V2_POST_OUTCOMES.labels('prod', 'provider_dispatch')
    metrics_before = replays._value.get(), dispatches._value.get()
    with TestClient(app) as client:
        original = client.post(NOTES_V2_ROUTE, json=BODY, headers=headers)
        assert original.status_code == 200
        assert operations == {'reads': 3, 'writes': 4 if project_daily_usage else 3}
        operations.clear()
        replay_headers = {**headers, NOTES_DAILY_USAGE_HEADER: NOTES_DAILY_USAGE_GATEWAY}
        result = client.post(NOTES_V2_ROUTE, json=BODY, headers=replay_headers)
        assert result.status_code == 200 and result.content == original.content
        assert operations == {'reads': 3, 'writes': 0}
        assert (
            original.headers.get(NOTES_DAILY_USAGE_HEADER)
            == result.headers.get(NOTES_DAILY_USAGE_HEADER)
            == (NOTES_DAILY_USAGE_GATEWAY if project_daily_usage else None)
        )
        changed = client.post(NOTES_V2_ROUTE, json={**BODY, 'temperature': 0.7}, headers=headers)
        assert changed.status_code == 409 and changed.json()['error']['code'] == 'idempotency_conflict'
    assert len(provider.calls) == 1
    assert (replays._value.get(), dispatches._value.get()) == (metrics_before[0] + 1, metrics_before[1] + 1)
    daily = list(docs(db, headers, 'llm_usage').stream())
    if project_daily_usage:
        [usage] = daily
        notes = {'omi:auto:conv-structure': {'call_count': 1, 'input_tokens': 20, 'output_tokens': 5}}
        assert usage.get('conv_structure') == usage.get('plan_usage.architect.conv_structure') == notes
        assert usage.get('plan_usage.architect._metadata') == {
            'cost_status_counts': {'missing': 1},
            'last_cost_status': 'missing',
            'cost_exclusions': {'provider_cost_not_recorded': 1},
        }
    else:
        assert not daily


async def test_v2_provider_cancellation_settles_an_indeterminate_attempt(db, headers, monkeypatch):
    from database.llm_gateway_accounting import ATTEMPTS_COLLECTION, USER_DAYS_COLLECTION, _hashed_uid
    from llm_gateway.gateway.notes_operation_store import NotesOperationStore
    from utils.llm.idempotency_request import NOTES_V2_ROUTE

    entered = asyncio.Event()
    settled = Event()
    calls = []

    class WaitingProvider(FakeChatCompletionProvider):
        async def create_chat_completion(self, request, **kwargs):
            calls.append(1)
            entered.set()
            await asyncio.Future()

    use_providers(monkeypatch, WaitingProvider())
    finish = NotesOperationStore.finish

    def observe_finish(store, response, event):
        finish(store, response, event)
        settled.set()

    monkeypatch.setattr(NotesOperationStore, 'finish', observe_finish)
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://testserver') as client:
        post = asyncio.create_task(client.post(NOTES_V2_ROUTE, json=BODY, headers=headers))
        await asyncio.wait_for(entered.wait(), timeout=10)
        post.cancel()
        with pytest.raises(asyncio.CancelledError):
            await post
        assert await asyncio.to_thread(settled.wait, 10)

        retry = await client.post(NOTES_V2_ROUTE, json=BODY, headers=headers)
        assert retry.status_code == 409
        assert retry.json()['error']['code'] == 'idempotency_indeterminate'
    uid = headers['X-Omi-User-Uid']
    [attempt] = (
        db.collection(ATTEMPTS_COLLECTION).where(filter=firestore.FieldFilter('keyed_notes_owner', '==', uid)).stream()
    )
    assert attempt.get('state') == 'indeterminate'
    assert 'keyed_notes_result' not in attempt.to_dict()
    rollup = db.collection(USER_DAYS_COLLECTION).document(f'{datetime.now(timezone.utc).date()}_{_hashed_uid(uid)}')
    assert len(calls) == rollup.get().get('attempts') == 1


def test_paid_notes_receipt_replays_once_and_is_erased_with_account(db, headers, monkeypatch):
    from database import user_data_deletion
    from database._client import delete_collection_recursive
    from database.llm_gateway_accounting import ATTEMPTS_COLLECTION
    from utils.llm.idempotency_request import NOTES_V2_ROUTE

    uid = headers['X-Omi-User-Uid']
    headers[NOTES_DAILY_USAGE_HEADER] = NOTES_DAILY_USAGE_GATEWAY
    user = db.collection('users').document(uid)
    user.set({'data_protection_level': 'standard'})
    conversation = user.collection('conversations').document('paid-notes')
    conversation.set({'status': 'completed'})
    provider = FakeChatCompletionProvider([metered_success(ProviderRef(provider='openai', model='fixture-notes'))])
    use_providers(monkeypatch, provider)
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: db)
    monkeypatch.setattr(user_data_deletion, 'search_apps_db', lambda _uid, my_apps: [])
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda *_args, **_kwargs: None)
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda _uid: None)
    attempts = db.collection(ATTEMPTS_COLLECTION).where(filter=firestore.FieldFilter('keyed_notes_owner', '==', uid))
    receipt_url = f'{NOTES_V2_ROUTE}/{headers["Idempotency-Key"]}'

    with TestClient(app) as gateway:
        first = gateway.post(NOTES_V2_ROUTE, json=BODY, headers=headers)
        replay = gateway.post(NOTES_V2_ROUTE, json=BODY, headers=headers)
        receipt = gateway.get(receipt_url, headers=headers)
        assert first.status_code == replay.status_code == receipt.status_code == 200
        assert first.json() == replay.json()
        assert receipt.headers['X-Omi-Idempotency-Key'] == headers['Idempotency-Key']
        assert len(provider.calls) == 1
        assert len(list(docs(db, headers, 'llm_usage').stream())) == 1
        [attempt] = attempts.stream()
        assert attempt.get('state') == 'committed'

        marker = account_deletion_marker.account_deletion_document(uid, firestore_client=db)
        marker.set({'wipe_status': 'running'})
        assert user_data_deletion.purge_user_subtree(uid, db, delete_collection_recursive)['status'] == 'ok'
        marker.update({'wipe_status': 'completed'})

        assert gateway.post(NOTES_V2_ROUTE, json=BODY, headers=headers).status_code == 403
        assert gateway.get(receipt_url, headers=headers).status_code == 403

    assert len(provider.calls) == 1
    assert not user.get().exists and not conversation.get().exists
    assert not list(docs(db, headers, 'llm_usage').stream())
    assert not attempt.reference.get().exists and not list(attempts.stream())


def test_v2_physical_expiry_is_dormant_and_preserves_the_attempt_fence(db, headers, monkeypatch):
    from database.llm_gateway_accounting import ATTEMPTS_COLLECTION
    from llm_gateway.gateway.notes_result_sweep import ACTIVATION_ENV, sweep_expired_notes_results
    from llm_gateway.gateway.notes_operation_store import CLEANUP_AT_FIELD, SEALED_RESULT_FIELD
    from utils.llm.idempotency_request import NOTES_V2_ROUTE

    provider = FakeChatCompletionProvider()
    use_providers(monkeypatch, provider)
    with TestClient(app) as http:
        original = http.post(NOTES_V2_ROUTE, json=BODY, headers=headers)
        assert original.status_code == 200
        other_headers = {**headers, 'Idempotency-Key': str(uuid4())}
        assert http.post(NOTES_V2_ROUTE, json=BODY, headers=other_headers).status_code == 200

        rows = list(
            db.collection(ATTEMPTS_COLLECTION)
            .where(filter=firestore.FieldFilter('keyed_notes_owner', '==', headers['X-Omi-User-Uid']))
            .stream()
        )
        caller = idempotency.ServiceCaller(name='backend', user_uid=headers['X-Omi-User-Uid'])
        expired_op = idempotency_store.Operation.for_caller(caller, headers['Idempotency-Key'], 'prod')
        expired = next(row for row in rows if row.id == f'notes_v2_{expired_op.document_id}')
        fresh = next(row for row in rows if row.id != expired.id)
        before = expired.to_dict()
        yesterday = datetime.now(timezone.utc) - timedelta(days=1)
        expired.reference.update({'result_expires_at': yesterday, CLEANUP_AT_FIELD: yesterday})
        monkeypatch.delenv(ACTIVATION_ENV, raising=False)
        assert sweep_expired_notes_results(client=db) == 0
        assert SEALED_RESULT_FIELD in expired.reference.get().to_dict()
        monkeypatch.setenv(ACTIVATION_ENV, 'on')
        assert sweep_expired_notes_results(client=db) >= 1
        after = expired.reference.get().to_dict()
        assert SEALED_RESULT_FIELD not in after and CLEANUP_AT_FIELD not in after
        assert after['state'] == before['state'] == 'committed'
        assert after['fingerprint'] == before['fingerprint']
        assert SEALED_RESULT_FIELD in fresh.reference.get().to_dict()
        assert http.post(NOTES_V2_ROUTE, json=BODY, headers=headers).status_code == 410
    assert len(provider.calls) == 2
