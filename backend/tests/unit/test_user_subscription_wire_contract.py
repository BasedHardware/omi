from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from google.api_core.exceptions import DeadlineExceeded
from database.firestore_read_scope import budget_firestore_rpc, request_read_budget
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument
from tests.unit.test_referrals import env  # noqa: F401
from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401

from pydantic import ValidationError

from config.plan_catalog import PLAN_TYPE_VALUES
from models.users import HeldAudioSummary, PlanType, Subscription, UserSubscriptionResponse
from routers.payment import PaymentSubscriptionResponse


def _response(plan: PlanType) -> UserSubscriptionResponse:
    return UserSubscriptionResponse(
        subscription=Subscription(plan=plan),
        transcription_seconds_used=0,
        transcription_seconds_limit=0,
        words_transcribed_used=0,
        words_transcribed_limit=0,
        insights_gained_used=0,
        insights_gained_limit=0,
    )


@pytest.mark.parametrize("plan", list(PlanType))
def test_subscription_response_accepts_every_catalog_plan_value(plan: PlanType):
    response = _response(plan)

    assert response.subscription.plan is plan


@pytest.mark.parametrize("plan", ["unknown", "invalid"])
def test_subscription_response_rejects_values_outside_catalog(plan: str):
    with pytest.raises(ValidationError):
        _response(plan)


def test_flag_off_subscription_json_omits_held_audio():
    payload = _response(PlanType.basic).model_dump(mode='json')
    assert 'held_audio' not in payload


def test_held_audio_is_present_when_the_server_sets_it():
    response = _response(PlanType.basic)
    response.held_audio = HeldAudioSummary(seconds=12, reset_at=1, retain_live=True, count=3)
    payload = response.model_dump(mode='json')
    assert payload['held_audio']['seconds'] == 12
    assert payload['held_audio']['count'] == 3


def test_subscription_schema_uses_the_catalog_enum():
    schema = Subscription.model_json_schema()

    assert schema['properties']['plan']['$ref'] == '#/$defs/PlanType'
    assert 'enum' not in schema['properties']['plan']
    assert set(schema['$defs']['PlanType']['enum']) == set(PLAN_TYPE_VALUES)


@pytest.mark.parametrize('plan', ['plus', 'unlimited_v2'])
def test_payment_response_already_accepts_catalog_ids(plan):
    assert PaymentSubscriptionResponse(plan=plan).model_dump()['plan'] == plan


def test_export_publishes_capable_catalog_schema_and_preserves_checked_legacy_response():
    import copy
    from fastapi import FastAPI
    from scripts import export_openapi, check_app_client_openapi_compatibility
    from config.plan_catalog import LEGACY_WIRE_PLAN_VALUES

    app = FastAPI()
    app.add_api_route('/v1/users/me/subscription', lambda: None, response_model=UserSubscriptionResponse)
    schema = app.openapi()
    base = copy.deepcopy(schema)
    base['components']['schemas']['Subscription']['properties']['plan']['enum'] = list(LEGACY_WIRE_PLAN_VALUES)
    export_openapi._publish_negotiated_plan_identity(schema)
    components = schema['components']['schemas']
    assert components['Subscription']['properties']['plan']['enum'] == list(LEGACY_WIRE_PLAN_VALUES)
    assert 'enum' not in components['PlanIdentitySubscription']['properties']['plan']
    assert set(components['PlanType']['enum']) == set(PLAN_TYPE_VALUES)
    operation = schema['paths']['/v1/users/me/subscription']['get']
    assert operation['responses']['200']['content']['application/json']['schema']['$ref'].endswith(
        '/UserSubscriptionResponse'
    )
    assert operation['x-omi-plan-identity-response']['schema']['$ref'].endswith('/PlanIdentityUserSubscriptionResponse')
    assert check_app_client_openapi_compatibility.compare_specs(base, schema) == []
    # The default released response is still fully checked, not exempted.
    components['Subscription']['properties']['plan']['enum'].append('plus')
    assert check_app_client_openapi_compatibility.compare_specs(base, schema)


@pytest.fixture
def subscription_http_route():
    # Router/bootstrap setup is separate from the request serialization under test.
    from routers import users

    return users


@pytest.mark.parametrize('flag', ['false', 'true'])
def test_actual_subscription_http_serialization_preserves_other_nulls(monkeypatch, flag, subscription_http_route):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    route = subscription_http_route
    from utils.sync import held_audio_summary
    from utils import funded_processing
    from database import processing_backlog as backlog_store

    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', flag)
    monkeypatch.setattr(route, '_user_subscription_response', AsyncMock(return_value=_response(PlanType.basic)))
    monkeypatch.setattr(route.users_db, 'get_user_valid_subscription', lambda *a, **k: None)
    allowance = SimpleNamespace(
        managed=True,
        remaining_seconds=None,
        limit_seconds=None,
        as_dict=lambda: {'mode': 'managed', 'remaining_seconds': None, 'reason': 'available'},
    )
    monkeypatch.setattr(route, 'resolve_transcription_allowance', lambda *a, **kw: allowance)
    monkeypatch.setattr(funded_processing, 'allowance', lambda *a, **kw: allowance)
    monkeypatch.setattr(backlog_store, 'read', lambda uid: {})
    monkeypatch.setattr(route, 'fresh_cache_reads', lambda *a: nullcontext())
    monkeypatch.setattr(held_audio_summary, '_load_summary', lambda uid: {'version': 2, 'seconds': 12, 'count': 1})
    monkeypatch.setattr(held_audio_summary, '_load_rows', lambda uid: [{'id': 'a', 'started_at': 20, 'seconds': 12}])
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.auth.get_current_user_uid_no_byok_validation] = lambda: 'synthetic'
    with TestClient(app) as client:
        response = client.get('/v1/users/me/subscription')
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['phone_call_quota'] is None  # Do not globally exclude nulls.
    if flag == 'true':
        assert payload['held_audio']['state'] == 'recovering'
        assert payload['held_audio']['seconds'] == 12
        assert payload['processing_backlog']['state'] == 'waiting_choice'
    else:
        assert 'held_audio' not in payload


@pytest.mark.parametrize(
    'plan,price,expected',
    [
        ('basic', None, False),
        ('plus', 'price_ladder_fixture', False),
        ('operator', 'price_ladder_fixture', True),
        ('plus', 'price_legacy_fixture', True),
    ],
)
def test_subscription_capability_uses_real_price_version_not_byok_display_plan(
    monkeypatch, subscription_http_route, plan, price, expected
):
    from contextlib import nullcontext
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    route = subscription_http_route
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
    monkeypatch.setenv('LADDER_V1_BUDGET_ENFORCEMENT_ENABLED', 'false')
    tier = 'PRO' if plan == 'operator' else 'PLUS'
    monkeypatch.setenv(f'LADDER_V1_{tier}_MONTH_PRICE_ID', 'price_ladder_fixture')
    raw = {'plan': plan, 'current_price_id': price, 'current_period_end': datetime.now(timezone.utc).timestamp() + 3600}
    monkeypatch.setattr(route.users_db, 'get_user_valid_subscription', lambda *a, **k: raw)
    # A BYOK response displays unlimited. Capability must still come from raw subscription.
    monkeypatch.setattr(route, '_user_subscription_response', AsyncMock(return_value=_response(PlanType.unlimited)))
    allowance = SimpleNamespace(
        managed=False,
        remaining_seconds=0,
        limit_seconds=18000,
        as_dict=lambda: {'mode': 'on_device', 'remaining_seconds': 0, 'reason': 'allowance_unavailable'},
    )
    monkeypatch.setattr(route, 'resolve_transcription_allowance', lambda *a, **kw: allowance)
    monkeypatch.setattr(route, 'fresh_cache_reads', lambda *a: nullcontext())
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.auth.get_current_user_uid_no_byok_validation] = lambda: 'synthetic'
    with TestClient(app) as client:
        response = client.get('/v1/users/me/subscription')
    assert response.status_code == 200, response.text
    assert response.json()['cloud_screen_vectors'] is expected
    assert response.json()['transcription_allowance']['reason'] == 'allowance_unavailable'


@pytest.mark.parametrize('failure', ['read', 'resolve'])
def test_optional_screen_capability_outage_preserves_subscription_http(monkeypatch, subscription_http_route, failure):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import Mock
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    route = subscription_http_route
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
    monkeypatch.setenv('LADDER_V1_BUDGET_ENFORCEMENT_ENABLED', 'false')
    monkeypatch.setattr(route, '_user_subscription_response', AsyncMock(return_value=_response(PlanType.unlimited)))
    monkeypatch.setattr(route.users_db, 'get_user_valid_subscription', Mock(return_value={'plan': 'basic'}))
    target = route.users_db if failure == 'read' else route.screen_vector_entitlements
    name = 'get_user_valid_subscription' if failure == 'read' else 'resolve_subscription'
    monkeypatch.setattr(target, name, Mock(side_effect=RuntimeError('authority unavailable')))
    fallback = Mock()
    monkeypatch.setattr(route, 'record_fallback', fallback)
    allowance = SimpleNamespace(
        remaining_seconds=0,
        limit_seconds=18000,
        as_dict=lambda: {'mode': 'on_device', 'remaining_seconds': 0, 'reason': 'allowance_unavailable'},
    )
    monkeypatch.setattr(route, 'resolve_transcription_allowance', lambda *a, **kw: allowance)
    monkeypatch.setattr(route, 'fresh_cache_reads', lambda *a: nullcontext())
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.auth.get_current_user_uid_no_byok_validation] = lambda: 'synthetic'
    with TestClient(app) as client:
        response = client.get('/v1/users/me/subscription')
    assert response.status_code == 200, response.text
    assert 'cloud_screen_vectors' not in response.json()
    assert response.json()['subscription']['plan'] == 'unlimited'
    fallback.assert_called_once_with(
        component='firestore_read',
        from_mode='subscription_capability',
        to_mode='unknown',
        reason='unavailable',
        outcome='degraded',
        log=route.logger,
    )


def test_pending_read_deadline_preserves_subscription_refresh_budget(env, monkeypatch, subscription_http_route):
    user_routes = subscription_http_route
    env.client.app.include_router(user_routes.router)
    env.client.app.dependency_overrides[user_routes.auth.get_current_user_uid_no_byok_validation] = lambda: env.uid
    budget = user_routes.billing_read_budget(None, 'user_subscription')
    monkeypatch.setattr(user_routes, 'billing_read_budget', lambda *args: budget)
    monkeypatch.setattr(user_routes.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.delenv('MARKETPLACE_APP_REVIEWERS', raising=False)
    monkeypatch.setattr(user_routes, 'get_user_subscription', lambda uid: Subscription())
    monkeypatch.setattr(user_routes, 'reconcile_basic_plan_with_stripe', AsyncMock())
    monkeypatch.setattr(user_routes, 'get_user_valid_subscription', lambda uid: Subscription())
    monkeypatch.setattr(user_routes, '_read_subscription_usage', lambda *args: {'words_transcribed': 42})
    monkeypatch.setattr(user_routes, 'get_paid_plan_definitions', lambda: [])
    monkeypatch.setattr(user_routes, 'should_hide_subscription_ui', lambda *args: False)
    monkeypatch.setattr(user_routes, '_never_subscribed', lambda uid: True)
    phone = SimpleNamespace(to_client_dict=lambda: {'has_access': False, 'is_paid': False})
    monkeypatch.setattr(user_routes, 'get_phone_call_quota_snapshot', lambda uid: phone)
    chat = dict(limit=10, used=1, unit='questions', allowed=True, reset_at=None)
    monkeypatch.setattr(user_routes, 'get_chat_quota_snapshot', lambda uid, platform: chat)
    monkeypatch.setenv(user_routes.shopify_grant_config.ENV, 'off')
    monkeypatch.setattr(user_routes, '_attach_subscription_allowance', lambda *args: None)
    monkeypatch.setattr(user_routes, '_subscription_screen_vectors', AsyncMock(return_value=False))
    monkeypatch.setattr(user_routes, 'attach_subscription_batch_held_audio', AsyncMock())
    seen = []

    @budget_firestore_rpc
    def deadline(ref, *, field_paths, timeout, retry):
        seen.append((field_paths, request_read_budget.get(), timeout))
        raise DeadlineExceeded('pending read')

    monkeypatch.setattr(StrictFirestoreDocument, 'get', deadline)
    response = env.client.get('/v1/users/me/subscription')
    assert response.status_code == 200
    assert response.json()['subscription']['plan'] == 'basic' and response.json()['words_transcribed_used'] == 42
    assert len(seen) == 1
    fields, isolated, timeout = seen[0]
    assert fields == ['referral_pending'] and 0 < timeout <= 2
    assert isolated is not budget and isolated.exhaustion_reason == 'deadline'
    assert not budget.truncated and budget.docs_scanned == 0
