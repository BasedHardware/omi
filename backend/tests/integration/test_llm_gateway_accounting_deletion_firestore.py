"""Gateway accounting custody using synthetic events on loopback Firestore."""

import asyncio
import hashlib
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers, types
import pytest

from database import llm_gateway_accounting as ledger
from utils.llm import managed_spend_ledger
from llm_gateway.gateway import accounting_sink
from llm_gateway.gateway.accounting import AccountingContext, AttemptTrace, ProviderResponseMetadata, ProviderUsage
from testing.replay_harness.env import emulator_endpoint

pytestmark = pytest.mark.integration


@pytest.fixture
def client():
    try:
        emulator_endpoint()
    except RuntimeError:
        pytest.skip('loopback Firestore emulator required')
    db = firestore.Client(project=f'demo-accounting-{uuid4().hex[:12]}', credentials=AnonymousCredentials())
    try:
        yield db
    finally:
        db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('idempotency_scope', [None, 'global'], ids=['unkeyed', 'keyed'])
async def test_deletion_after_provider_response_refuses_deferred_accounting(client, monkeypatch, idempotency_scope):
    uid = 'synthetic-owner'
    marker = client.document(f'account_deletions/{uid}')
    trace = AttemptTrace()
    trace.record(
        provider='openai',
        configured_model='gpt-5.4-nano',
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=0,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(usage=ProviderUsage(prompt_tokens=10, uncached_input_tokens=10)),
    )
    context = AccountingContext.create(
        request_id='synthetic-request',
        caller='backend',
        user_uid=uid,
        feature='chat',
        api_surface='openai.chat_completions',
        payer='omi',
    )
    context = replace(
        context,
        idempotency_scope=idempotency_scope,
        idempotency_environment='dev' if idempotency_scope else None,
    )
    started, release = asyncio.Event(), asyncio.Event()
    deliveries, reads = [], []
    run_blocking = accounting_sink.run_blocking
    original_get = firestore.DocumentReference.get

    async def pause_write(*args, **kwargs):
        started.set()
        await release.wait()
        return await run_blocking(*args, **kwargs)

    def observe_get(ref, *args, **kwargs):
        if ref.path == marker.path:
            reads.append(kwargs.get('transaction'))
        return original_get(ref, *args, **kwargs)

    monkeypatch.setenv(accounting_sink.ACCOUNTING_ENABLED_ENV_VAR, 'true')
    monkeypatch.setenv(accounting_sink.ACCOUNTING_WRITE_TIMEOUT_SECONDS_ENV_VAR, '10')
    monkeypatch.setattr(accounting_sink, 'run_blocking', pause_write)
    monkeypatch.setattr(firestore.DocumentReference, 'get', observe_get)
    monkeypatch.setattr(ledger, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(
        accounting_sink, 'observe_accounting_event', lambda _event, *, delivery: deliveries.append(delivery)
    )

    accounting_sink.schedule_attempt_trace(context, trace)
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        await asyncio.to_thread(marker.set, {'wipe_status': 'pending_deletion'})
    finally:
        release.set()
        await accounting_sink.drain_accounting_persistence_tasks()

    assert deliveries == ['account_deleted']
    assert len(reads) == 1 and reads[0] is not None
    assert list(client.collection(ledger.ATTEMPTS_COLLECTION).stream()) == []
    assert list(client.collection(ledger.USER_DAYS_COLLECTION).stream()) == []


def test_managed_spend_writer_refuses_deleted_account(client, monkeypatch):
    uid = 'synthetic-managed-owner'
    client.document(f'account_deletions/{uid}').set({'wipe_status': 'pending_deletion'})
    monkeypatch.setattr('database._client.get_customer_firestore_client', lambda: client)
    attempt = managed_spend_ledger.ManagedAttempt(
        request_id='synthetic-managed-request',
        caller='desktop_proxy',
        user_uid=uid,
        feature='desktop_chat',
        api_surface='gemini_generateContent',
        payer='omi',
        provider='gemini',
        configured_model='gemini-2.5-flash',
        outcome='success',
    )

    with pytest.raises(ledger.GatewayAccountingAccountDeleted):
        managed_spend_ledger.record_managed_attempt(attempt)

    assert list(client.collection(ledger.ATTEMPTS_COLLECTION).stream()) == []
    assert list(client.collection(ledger.USER_DAYS_COLLECTION).stream()) == []


@pytest.mark.parametrize('status', [None, 'cancelled', 'billing_failed'])
def test_allowed_unkeyed_encoding_matches_legacy_bytes(client, status, monkeypatch):
    frozen = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)

    class Clock:
        @staticmethod
        def now(tz):
            return frozen.astimezone(tz)

    monkeypatch.setattr(ledger, 'datetime', Clock)
    monkeypatch.delenv(ledger.ATTEMPTS_TTL_ENV, raising=False)
    uid = 'synthetic-owner'
    event = {
        'attempt_id': 'fixture:1',
        'date': '2026-11-26',
        'user_uid': uid,
        'app_platform': 'ios',
        'provider': 'openai',
        'feature': 'chat',
        'payer': 'omi',
        'cost_status': 'estimated',
        'estimated_cost_micro_usd': '100',
    }
    attempt = client.document(f'{ledger.ATTEMPTS_COLLECTION}/fixture:1')
    uid_hash = hashlib.sha256(uid.encode()).hexdigest()[:16]
    rollup = client.document(f'{ledger.USER_DAYS_COLLECTION}/2026-11-26_{uid_hash}')

    def encoded_rows():
        return tuple(
            types.Document.pb(types.Document(fields=_helpers.encode_dict(ref.get().to_dict()))).SerializeToString(
                deterministic=True
            )
            for ref in (attempt, rollup)
        )

    assert ledger.record_llm_gateway_attempt(event, firestore_client=client)
    assert attempt.get().get(ledger.ATTEMPTS_TTL_FIELD) == frozen + ledger.ATTEMPTS_TTL
    expected = encoded_rows()
    attempt.delete()
    rollup.delete()
    if status is not None:
        client.document(f'account_deletions/{uid}').set({'wipe_status': status})

    assert ledger.record_llm_gateway_attempt(event, firestore_client=client, fence_account_deletion=True)
    assert not ledger.record_llm_gateway_attempt(event, firestore_client=client, fence_account_deletion=True)
    assert encoded_rows() == expected
