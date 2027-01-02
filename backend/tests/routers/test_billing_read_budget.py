"""Exercise the request deadline through both billing GETs, with offline providers."""

import asyncio
import json
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event, current_thread
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import requests
import stripe
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import Client
from google.cloud.firestore_v1.types import BatchGetDocumentsResponse, Document, RunQueryResponse, Value

from database import redis_db, stripe_checkout
from database.firestore_read_scope import request_read_budget
from database.firestore_retry import FIRESTORE_NO_RETRY
from routers import payment, users
from utils import billing_reads, local_currency, stripe_uid_heal, subscription
from utils.other.list_budget import ListReadBudgetExhausted
from utils.other.timeout import TimeoutMiddleware
from utils.transcription_allowance import TranscriptionAllowance

SUBSCRIPTION = '/v1/users/me/subscription'
PLANS = '/v1/payments/available-plans'


# Request setup for these GETs can cost ~0.25s CPU on a loaded CI runner, so a
# short read budget races the clock: the route's deadline expires before the
# first Firestore RPC and returns the right 503 with zero SDK calls. The
# outcome tests below assert which outcome the route picks, never how fast it
# got there, so they run on a wide budget. Only the wall tests use a short one.
BILLING_BUDGET_SECONDS = 8.0
BILLING_GET_WALL_SECONDS = 10.0
# Short enough to reach the internal deadline during a stalled read, wide
# enough that request setup cannot consume it first.
STALL_BUDGET_SECONDS = 2.5
STALL_GET_WALL_SECONDS = 4.0


def _billing_client(monkeypatch, *, get_wall: float, budget_seconds: float):
    """Build both billing GETs under one request budget and a matching GET wall."""
    monkeypatch.setenv('HTTP_GET_TIMEOUT', str(get_wall))
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', str(budget_seconds))
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', 'price_month')
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', 'price_year')
    monkeypatch.setenv('NEW_BUYER_SINGLE_PLAN_ENABLED', 'true')
    monkeypatch.setenv('MARKETPLACE_APP_REVIEWERS', '')
    monkeypatch.setattr(users, 'funded_processing_enabled', lambda _: False)
    monkeypatch.setattr(users, 'should_hide_subscription_ui', lambda *_: False)
    monkeypatch.setattr(users, 'reconcile_basic_plan_with_stripe', AsyncMock(return_value=None))
    monkeypatch.setattr(users.play_subscriptions_db, 'is_play_customer', lambda _: False)
    monkeypatch.setattr(
        users,
        'get_phone_call_quota_snapshot',
        lambda _: SimpleNamespace(to_client_dict=lambda: {'has_access': False, 'is_paid': False}),
    )
    monkeypatch.setattr(
        users,
        'get_chat_quota_snapshot',
        lambda *_, **__: {
            'used': 2,
            'limit': 50,
            'unit': 'questions',
            'allowed': True,
            'reset_at': None,
        },
    )
    monkeypatch.setattr(
        users,
        'resolve_transcription_allowance',
        lambda *_, **__: TranscriptionAllowance('managed', 1790, 'plan_within_allowance', limit_seconds=1800),
    )
    monkeypatch.setattr(
        users,
        'get_generic_cache',
        lambda key: {
            'id': key.split(':')[1],
            'unit_amount': 2999,
            'currency': 'usd',
            'recurring': {'interval': 'month' if key.endswith('_month') else 'year'},
        },
    )
    db = Client(project='billing-fixture', credentials=AnonymousCredentials())
    api = SimpleNamespace(batch_get_documents=Mock(), run_query=Mock())
    monkeypatch.setattr(db, '_firestore_api_internal', api)
    monkeypatch.setattr(users.users_db, 'db', db)
    monkeypatch.setattr(users.users_db, 'get_data_plane_firestore_client', lambda: db)
    monkeypatch.setattr(
        users,
        'get_monthly_usage_for_subscription',
        lambda uid: {
            'transcription_seconds': sum(row.to_dict()['seconds'] for row in db.collection('fixture_usage').stream()),
        },
    )

    def batch_get(request, **_kwargs):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        return iter(
            [
                BatchGetDocumentsResponse(
                    found=Document(
                        name=name,
                        fields={
                            'subscription': Value(
                                map_value={
                                    'fields': {
                                        'plan': Value(string_value='basic'),
                                        'status': Value(string_value='active'),
                                    }
                                }
                            )
                        },
                        create_time=now,
                        update_time=now,
                    ),
                    read_time=now,
                )
                for name in request['documents']
            ]
        )

    api.batch_get_documents.side_effect = batch_get
    api.run_query.side_effect = lambda request, **_: iter(
        [
            RunQueryResponse(
                document=Document(
                    name=request['parent'] + '/fixture_usage/hour', fields={'seconds': Value(integer_value=10)}
                )
            )
        ]
    )
    app = FastAPI()
    app.include_router(users.router)
    app.include_router(payment.router)
    app.add_middleware(TimeoutMiddleware, methods_timeout={'GET': get_wall})
    app.dependency_overrides[users.auth.get_current_user_uid_no_byok_validation] = lambda: 'fixture'
    return TestClient(app), api


@pytest.fixture
def billing(monkeypatch):
    return _billing_client(monkeypatch, get_wall=BILLING_GET_WALL_SECONDS, budget_seconds=BILLING_BUDGET_SECONDS)


@pytest.fixture
def stall_billing(monkeypatch):
    return _billing_client(monkeypatch, get_wall=STALL_GET_WALL_SECONDS, budget_seconds=STALL_BUDGET_SECONDS)


@pytest.mark.parametrize('path', [SUBSCRIPTION, PLANS])
def test_firestore_deadline_is_typed_and_retryable(billing, path):
    client, api = billing
    api.batch_get_documents.side_effect = DeadlineExceeded('fixture')
    response = client.get(path)
    assert response.status_code == 503
    assert response.headers['retry-after'] == '1'
    assert response.json() == {'detail': {'error': 'billing_read_budget_exhausted', 'retryable': True}}
    assert api.batch_get_documents.call_count == 1
    assert api.batch_get_documents.call_args.kwargs['retry'] is FIRESTORE_NO_RETRY
    assert 0 < api.batch_get_documents.call_args.kwargs['timeout'] <= BILLING_BUDGET_SECONDS


def test_handler_returns_inside_wall_if_sdk_does_not_return_in_time(stall_billing):
    client, api = stall_billing
    release = Event()
    entered = Event()

    def stall(**kwargs):
        entered.set()
        release.wait(4)
        return iter([])

    api.batch_get_documents.side_effect = stall
    started = time.monotonic()
    try:
        response = client.get(SUBSCRIPTION)
        assert entered.is_set()
        assert time.monotonic() - started < STALL_GET_WALL_SECONDS - 0.5
        assert response.status_code == 503
        assert response.headers['retry-after'] == '1'
    finally:
        release.set()


@pytest.mark.parametrize('path', [SUBSCRIPTION, PLANS])
async def test_stalled_stripe_leaves_database_worker_free(billing, monkeypatch, path):
    client, _ = billing
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '2')
    monkeypatch.setattr(stripe, 'api_key', 'sk_test_fixture')
    monkeypatch.setattr(users, 'get_generic_cache', lambda _: None)
    entered = Event()
    release = Event()
    stripe_threads = []

    def stall(self, method, url, **kwargs):
        stripe_threads.append(current_thread().name)
        entered.set()
        release.wait(4)
        raise requests.exceptions.ReadTimeout('fixture')

    monkeypatch.setattr(requests.Session, 'request', stall)
    with ThreadPoolExecutor(max_workers=1) as database_pool:
        monkeypatch.setattr(billing_reads, 'db_executor', database_pool)
        response_task = asyncio.create_task(asyncio.to_thread(client.get, path))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            db_thread = await asyncio.wait_for(
                billing_reads.read_billing_db(lambda: current_thread().name), timeout=0.5
            )
            assert db_thread != stripe_threads[0]
            assert stripe_threads[0].startswith('stripe')
            response = await asyncio.wait_for(response_task, timeout=3)
            assert response.status_code == 503
            assert response.headers['retry-after'] == '1'
            assert response.json() == {'detail': {'error': 'billing_read_budget_exhausted', 'retryable': True}}
        finally:
            release.set()


def test_subscription_success_and_every_rpc_uses_the_same_remaining_budget(billing, monkeypatch):
    client, api = billing
    calls = []

    def record(original):
        def rpc(*args, **kwargs):
            budget = request_read_budget.get()
            calls.append((budget, kwargs.get('timeout'), kwargs.get('retry')))
            return original(*args, **kwargs)

        return rpc

    api.batch_get_documents.side_effect = record(api.batch_get_documents.side_effect)
    api.run_query.side_effect = record(api.run_query.side_effect)
    response = client.get(SUBSCRIPTION)
    assert response.status_code == 200
    assert api.batch_get_documents.call_count >= 4  # BYOK, subscription, and buyer reads.
    assert api.run_query.call_count == 1
    budgets, timeouts, retries = zip(*calls)
    assert all(budget is budgets[0] for budget in budgets)
    assert all(retry is FIRESTORE_NO_RETRY for retry in retries)
    assert BILLING_BUDGET_SECONDS >= timeouts[0] > timeouts[-1] > 0
    assert budgets[0].docs_scanned == len(calls)
    expected = Path(__file__).with_name('fixtures').joinpath('subscription_before_read_budget.json').read_bytes()
    assert response.content == expected.rstrip(b'\n')
    body = response.json()
    assert body['subscription']['plan'] == 'basic'
    assert body['transcription_seconds_used'] == 10
    assert [price['id'] for price in body['available_plans'][0]['prices']] == ['price_month', 'price_year']


@pytest.mark.parametrize('guard_timeout', [False, True])
def test_binding_guard_keeps_legacy_response_and_primary_read_budget(billing, monkeypatch, guard_timeout):
    client, api = billing
    monkeypatch.setattr(users, 'reconcile_basic_plan_with_stripe', subscription.reconcile_basic_plan_with_stripe)
    monkeypatch.setattr(stripe_checkout, 'get_data_plane_firestore_client', lambda: users.users_db.db)
    fallback = Mock()
    monkeypatch.setattr(stripe_uid_heal, 'record_fallback', fallback)
    original = api.batch_get_documents.side_effect
    guard_calls = []
    primary_budgets = []

    def batch_get(request, **kwargs):
        if request['documents'][0].endswith('/ops_kill_switches/stripe_binding_guard'):
            guard_calls.append((kwargs['timeout'], kwargs['retry'], len(primary_budgets)))
            if guard_timeout:
                raise DeadlineExceeded('binding guard')
        else:
            primary_budgets.append(request_read_budget.get())
        return original(request, **kwargs)

    api.batch_get_documents.side_effect = batch_get
    response = client.get(SUBSCRIPTION)
    assert response.status_code == 200, response.text
    expected = Path(__file__).with_name('fixtures').joinpath('subscription_before_read_budget.json').read_bytes()
    assert response.content == expected.rstrip(b'\n')
    [(timeout, retry, before_guard)] = guard_calls
    assert timeout == 0.25 and retry is None
    assert 0 < before_guard < len(primary_budgets)
    budget = primary_budgets[0]
    assert all(b is budget for b in primary_budgets)
    assert not budget.truncated
    assert budget.docs_scanned == len(primary_budgets) + api.run_query.call_count
    if guard_timeout:
        fallback.assert_called_once()
        assert fallback.call_args.kwargs['to_mode'] == 'unavailable'
        assert fallback.call_args.kwargs['outcome'] == 'degraded'
    else:
        fallback.assert_not_called()


def test_local_currency_timeout_keeps_the_original_prices(billing, monkeypatch):
    client, api = billing
    previous = api.batch_get_documents.side_effect

    def with_customer(request, **kwargs):
        return (
            BatchGetDocumentsResponse(
                found=Document(
                    name=row.found.name,
                    fields={
                        **row.found.fields,
                        'stripe_customer_id': Value(string_value='cus_fixture'),
                    },
                ),
                read_time=row.read_time,
            )
            for row in previous(request, **kwargs)
        )

    api.batch_get_documents.side_effect = with_customer
    monkeypatch.setattr(stripe, 'api_key', 'sk_test_fixture')
    monkeypatch.setattr(local_currency, 'offer_for', lambda *_: local_currency.DEFAULT)
    with monkeypatch.context() as no_offer:
        no_offer.setattr(local_currency, '_read_cached_options', lambda price_id: {'id': price_id})
        baseline = client.get(SUBSCRIPTION)
    assert baseline.status_code == 200
    monkeypatch.setattr(redis_db, 'get_generic_cache', lambda *_: None)
    monkeypatch.setattr(redis_db, 'set_generic_cache', lambda *_, **__: None)
    sent = []

    def stripe_http(self, method, url, **kwargs):
        sent.append((url, kwargs['timeout']))
        if '/customers/' in url:
            raise requests.exceptions.ReadTimeout('fixture')
        result = requests.Response()
        result.status_code = 200
        result._content = json.dumps(
            {
                'id': url.split('?')[0].rsplit('/', 1)[-1],
                'object': 'price',
                'currency': 'usd',
                'currency_options': {'gbp': {'unit_amount': 1999}},
            }
        ).encode()
        return result

    monkeypatch.setattr(requests.Session, 'request', stripe_http)
    response = client.get(SUBSCRIPTION)
    assert response.status_code == 200
    assert response.content == baseline.content
    assert [url.split('?')[0].rsplit('/', 1)[-1] for url, _ in sent] == ['price_month', 'price_year', 'cus_fixture']
    assert all(0 < sum(timeout) <= BILLING_BUDGET_SECONDS for _, timeout in sent)
    assert 'currency_options' in sent[0][0]


def test_screen_vector_deadline_keeps_plan_and_allowance(billing, monkeypatch):
    client, _ = billing

    def slow_capability(*_args, **_kwargs):
        budget = request_read_budget.get()
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline')

    monkeypatch.setattr(users.screen_vector_entitlements, 'resolve_subscription', slow_capability)
    response = client.get(SUBSCRIPTION)
    assert response.status_code == 200
    body = response.json()
    assert 'cloud_screen_vectors' not in body
    assert body['subscription']['plan'] == 'basic'
    assert body['transcription_allowance']['remaining_seconds'] == 1790


def test_document_budget_does_not_return_partial_usage(billing, monkeypatch):
    client, api = billing
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '4')
    original = api.run_query.side_effect
    api.run_query.side_effect = lambda **kwargs: iter(list(original(**kwargs)) * 2)
    response = client.get(SUBSCRIPTION)
    assert response.status_code == 503
    assert api.run_query.call_count == 1
    assert api.batch_get_documents.call_count == 3


@pytest.mark.parametrize('covered', [True, False])
def test_pairing_window_end_comes_from_the_row_already_read(billing, monkeypatch, covered):
    from tests.unit.cloud_admission_enrollment import enroll_percent

    client, api = billing
    baseline = client.get(SUBSCRIPTION)
    reads = api.batch_get_documents.call_count
    assert 'pairing_cloud_window_ends_at' not in baseline.json()['transcription_allowance']
    original = api.batch_get_documents.side_effect

    def with_pairing(*args, **kwargs):
        for result in original(*args, **kwargs):
            result.found.fields['first_device_paired_at'] = Value(
                timestamp_value=datetime(2026, 12, 1, tzinfo=timezone.utc)
            )
            yield result

    api.batch_get_documents.side_effect = with_pairing
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true' if covered else 'false')
    enroll_percent(monkeypatch, 100)
    api.batch_get_documents.reset_mock()
    response = client.get(SUBSCRIPTION)
    assert response.status_code == 200, response.text
    assert api.batch_get_documents.call_count == reads
    allowance = response.json()['transcription_allowance']
    if covered:
        assert allowance['pairing_cloud_window_ends_at'] == int(datetime(2026, 12, 8, tzinfo=timezone.utc).timestamp())
    else:
        assert 'pairing_cloud_window_ends_at' not in allowance
