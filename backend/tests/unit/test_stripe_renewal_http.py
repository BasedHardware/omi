"""Exercise the signed webhook, renewal task and subscription and cancellation endpoints offline."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import stripe
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import Client
from google.cloud.firestore_v1._helpers import encode_dict
from google.cloud.firestore_v1.types import BatchGetDocumentsResponse, Document

from config.plan_catalog import resolve_subscription_entitlements
from database import stripe_checkout, stripe_renewal as receipts, users
from database.firestore_read_scope import request_read_budget
from database.firestore_retry import FIRESTORE_NO_RETRY
from models.users import PlanType
from routers import payment, users as user_routes
from tests.unit.fixtures.stripe_renewal import (
    END,
    MONTH,
    PROOF,
    SID,
    UID,
    WAKE,
    effective,
    enroll,
    env,
    invoice,
    live,
    post_event,
    wake,
)
from utils import screen_vector_entitlements, stripe_renewal as renewal, subscription


def _app(monkeypatch):
    app = FastAPI()
    app.include_router(payment.router)
    app.add_api_route('/v1/users/me/subscription', user_routes.get_user_subscription_endpoint)
    app.dependency_overrides[user_routes.auth.get_current_user_uid_no_byok_validation] = lambda: UID
    monkeypatch.setattr(users, 'is_byok_active', lambda *a, **kw: False)
    monkeypatch.setattr(user_routes, 'is_marketplace_reviewer', lambda uid: False)
    monkeypatch.setattr(user_routes, 'get_monthly_usage_for_subscription', lambda *a: {'transcription_seconds': 1})
    monkeypatch.setattr(user_routes, 'get_paid_plan_definitions', lambda: [])
    monkeypatch.setattr(user_routes, 'should_hide_subscription_ui', lambda *a: False)
    monkeypatch.setattr(
        user_routes,
        'get_phone_call_quota_snapshot',
        lambda uid: SimpleNamespace(to_client_dict=lambda: dict(has_access=True, is_paid=True)),
    )
    monkeypatch.setattr(
        subscription.user_usage_db,
        'get_monthly_chat_usage',
        lambda *a, **kw: dict(questions=1, cost_usd=0, reset_at=None),
    )
    monkeypatch.setattr(user_routes, 'attach_subscription_batch_held_audio', AsyncMock())
    monkeypatch.setattr(user_routes.auto_monthly, 'monthly_move', lambda uid: None)
    return app


def test_real_signed_webhook_oidc_task_get_and_usage(env, monkeypatch):
    app = _app(monkeypatch)
    before = deepcopy(env.user)
    with TestClient(app) as client:
        assert post_event(client, 'invoice.paid', invoice(live()), signed=False).status_code == 400
        assert not env.tasks
        for kind in ('invoice.paid', 'invoice.payment_succeeded'):
            assert post_event(client, kind, invoice(live())).status_code == 200
        assert len(env.tasks) == 1
        when, payload = next(iter(env.tasks.values()))
        assert when == END
        assert client.post(WAKE, json=payload).status_code == 403
        app.dependency_overrides[renewal.verify_task] = lambda: 0
        env.now = END
        assert effective().plan == PlanType.basic
        env.provider.side_effect = stripe.APIConnectionError('private')
        env.provider.reset_mock()
        for _ in range(2):
            assert client.post(WAKE, json=payload).status_code == 200
            response = client.get(
                '/v1/users/me/subscription',
                headers={'X-App-Platform': 'ios', 'X-App-Version': '99.1.0', 'X-Omi-Plan-Identity': '2'},
            )
            assert response.status_code == 200, response.text
            data = response.json()['subscription']
            assert data['plan'] == 'plus' and data['current_period_end'] == END
            assert '_renewal_access_until' not in data
        assert subscription.get_chat_quota_snapshot(UID)['plan'] == PlanType.plus
        assert resolve_subscription_entitlements(effective())['plan_id'] == 'plus'
        assert resolve_subscription_entitlements(dict(data, _renewal_access_until=END + 50))['plan_id'] == 'basic'
        assert not screen_vector_entitlements.needs_billed_identity(effective(), force_refresh=True)
        assert env.user == before and env.provider.call_count == 1
        assert post_event(client, 'invoice.payment_failed', {'subscription': SID}).status_code == 200
        assert effective().plan == PlanType.basic


def test_cancel_intent_during_stripe_failure_ends_only_temporary_access(env, monkeypatch):
    enroll(env)
    wake(env)
    before = deepcopy(env.user)
    monkeypatch.setattr(stripe.Subscription, 'retrieve', Mock(side_effect=stripe.APIConnectionError('lost')))
    app = FastAPI()
    app.include_router(payment.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: UID
    with TestClient(app) as client:
        assert client.delete('/v1/payments/subscription').status_code == 500
    assert effective().plan == PlanType.basic
    assert env.user == before


def test_signed_payment_during_outage_waits_for_live_charge_and_retries(env):
    enroll(env)
    wake(env)
    app = FastAPI()
    app.include_router(payment.router)
    with TestClient(app) as client:
        response = post_event(client, 'invoice.paid', invoice(live(END)))
    assert response.status_code == 503
    assert effective().plan == PlanType.plus
    assert effective().current_period_end == END
    assert env.db.rows[PROOF]['period']['end'] == END
    env.provider.side_effect = None
    env.provider.return_value = live(END)
    assert wake(env, 120)
    assert effective().current_period_end == END + MONTH


def test_webhook_retry_after_ambiguous_task_create_reuses_the_name(env, monkeypatch):
    schedule = renewal.cloud_tasks.enqueue_named_task

    def ambiguous(*args, **kwargs):
        if schedule(*args, **kwargs):
            raise TimeoutError
        return False

    app = FastAPI()
    app.include_router(payment.router)
    with TestClient(app) as client:
        monkeypatch.setattr(renewal.cloud_tasks, 'enqueue_named_task', ambiguous)
        assert post_event(client, 'invoice.paid', invoice(live())).status_code == 503
        assert post_event(client, 'invoice.paid', invoice(live())).status_code == 200
    assert len(env.tasks) == 1
    assert not env.db.rows[PROOF].get('failed_at')


def test_failed_stop_during_paid_webhook_returns_503(env, monkeypatch):
    enroll(env)
    wake(env)
    env.provider.side_effect = None
    env.provider.return_value = dict(live(END), status='past_due')
    app = FastAPI()
    app.include_router(payment.router)
    with TestClient(app) as client:
        with monkeypatch.context() as patch:
            patch.setattr(receipts, 'revoke', Mock(side_effect=TimeoutError))
            assert post_event(client, 'invoice.paid', invoice(live(END))).status_code == 503
        assert post_event(client, 'invoice.paid', invoice(live(END))).status_code == 200
        assert effective().plan == PlanType.basic


@pytest.mark.parametrize(
    'stall',
    [
        'switch',
        'begin',
        'receipt',
        'user',
        'commit',
        'none',
        'access_begin',
        'access_user',
        'access_commit',
        'access_none',
    ],
)
def test_optional_receipt_rpc_deadline_keeps_paid_repair_in_same_get(env, monkeypatch, stall):
    enroll(env)
    standalone = stall.startswith('access_')
    stall = stall.removeprefix('access_')
    if standalone:
        assert wake(env)
    db = Client(project='renewal-fixture', credentials=AnonymousCredentials())
    attempts = []
    repaired = []
    commits = []
    probes = []

    def rpc(stage, kwargs):
        if stage == stall:
            attempts.append(kwargs)
            # A slow commit can use up the local window before the SDK asks to roll back.
            budget = request_read_budget.get()
            if stage == 'commit' and budget is not None:
                budget.mark_exhausted('deadline')
            raise DeadlineExceeded('local receipt deadline')

    def get(request, **kwargs):
        (name,) = request['documents']
        collection, key = name.split('/')[-2:]
        stage = {'ops_kill_switches': 'switch', receipts.COLLECTION: 'receipt', 'users': 'user'}.get(collection)
        rpc(stage, kwargs)
        if (collection, key) not in env.db.rows:
            return iter([BatchGetDocumentsResponse(missing=name)])
        data = env.db.rows[collection, key]
        return iter([BatchGetDocumentsResponse(found=Document(name=name, fields=encode_dict(data)))])

    def begin(**kwargs):
        rpc('begin', kwargs)
        return SimpleNamespace(transaction=b'renewal-test')

    def commit(**kwargs):
        rpc('commit', kwargs)
        commits.append(len(kwargs['request']['writes']))
        return SimpleNamespace(write_results=[], commit_time=None)

    api = SimpleNamespace(batch_get_documents=get, begin_transaction=begin, commit=commit, rollback=Mock())
    monkeypatch.setattr(db, '_firestore_api_internal', api)
    for module in (receipts, stripe_checkout):
        monkeypatch.setattr(module, 'get_data_plane_firestore_client', lambda: db)

    active = live(END)
    active['latest_invoice'].update(status='draft', paid=False, charge=None, amount_paid=0, amount_remaining=100)

    def repair(*args, **kwargs):
        budget = request_read_budget.get()
        budget.check()
        repaired.append(args[-1])
        return SimpleNamespace(to_dict=lambda: active)

    def save(uid, row, customer):
        env.user['subscription'] = row.model_dump()

    def retrieve(sid):
        probes.append((sid, request_read_budget.get().route))
        return active

    env.provider.side_effect = retrieve
    monkeypatch.setattr(subscription, 'stripe_read', repair)
    monkeypatch.setattr(subscription, '_persist_reconciled_subscription', save)
    if standalone:
        assert request_read_budget.get() is None
        assert effective().plan == (PlanType.plus if stall == 'none' else PlanType.basic)
        assert request_read_budget.get() is None and not repaired
    else:
        with TestClient(_app(monkeypatch)) as client:
            response = client.get(
                '/v1/users/me/subscription',
                headers={'X-App-Platform': 'ios', 'X-App-Version': '99.1.0', 'X-Omi-Plan-Identity': '2'},
            )
        assert response.status_code == 200, response.text
        assert repaired == [SID]
        assert response.json()['subscription']['current_period_end'] == END + MONTH
        assert response.json()['subscription']['plan'] == 'plus'
    if standalone and stall == 'none':
        assert commits == [0] and not probes
    elif stall == 'none':
        assert commits[0] == 1 and probes == [(SID, 'user_subscription')]
    else:
        assert attempts and not probes
    if stall in ('receipt', 'user', 'commit'):
        assert api.rollback.call_count == len(attempts)
        for call in api.rollback.call_args_list:
            assert call.kwargs['request']['transaction'] == b'renewal-test'
            assert 0 < call.kwargs['timeout'] <= 0.25 and call.kwargs['retry'] is None
    assert all(0 < kw['timeout'] <= 1 and kw['retry'] in (None, FIRESTORE_NO_RETRY) for kw in attempts)
