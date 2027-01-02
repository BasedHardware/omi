"""Return-only connector synthesis route uses the managed memories feature."""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from routers import integrations as integrations_router
from tests.unit.test_connector_synthesis_helper import (
    byok_rate_limit_error,
    openrouter_byok,
    openrouter_credit_error,
    openrouter_guardrail_error,
    patch_llm_raising,
    patch_llm_response,
)
from utils.llm import byok_errors
from utils.llm.clients import _LLMErrorCallback
from utils.llm.connector_synthesis import ConnectorSynthesis, SynthesizedTask
from utils.llm.gateway_error_contract import BYOK_QUOTA_ERROR_DETAIL, BYOK_ROUTE_UNAVAILABLE_ERROR_DETAIL

UID = 'uid-connector-synthesis'


@pytest.fixture(autouse=True)
def _allow_rate_limit(monkeypatch):
    monkeypatch.setattr(integrations_router.auth, 'check_rate_limit', lambda *args: (True, 1, 0))


def _http_client() -> TestClient:
    """Drive the real route: mounted router, auth and Redis rate limiting stubbed."""
    app = FastAPI()
    app.include_router(integrations_router.router)
    app.dependency_overrides[integrations_router.auth.get_current_user_uid] = lambda: UID
    return TestClient(app)


async def test_synthesize_connector_data_returns_without_persisting(monkeypatch):
    calls: dict[str, object] = {}

    def fake_synthesize(uid, source, items, **kwargs):
        calls['uid'] = uid
        calls['source'] = source
        calls['items'] = items
        calls['kwargs'] = kwargs
        return ConnectorSynthesis(
            memories=['Runs a weekly standup'],
            tasks=[SynthesizedTask(description='Prep the Q3 demo', priority='high', due_at='2026-08-11T09:00:00Z')],
            profile='Engineering manager.',
        )

    import utils.llm.connector_synthesis as connector_synthesis

    monkeypatch.setattr(connector_synthesis, 'synthesize_connector_items', fake_synthesize)

    response = await integrations_router.synthesize_connector_data(
        integrations_router.ConnectorSynthesisRequest(
            source='calendar',
            items=['[2026-08-11T09:00:00Z] Q3 demo'],
            existing_memories=['Lives in NYC'],
        ),
        uid=UID,
    )

    assert response.memories == ['Runs a weekly standup']
    assert response.tasks[0].description == 'Prep the Q3 demo'
    assert response.tasks[0].priority == 'high'
    assert response.profile == 'Engineering manager.'
    assert calls['uid'] == UID
    assert calls['source'] == 'calendar'
    assert calls['items'] == ['[2026-08-11T09:00:00Z] Q3 demo']
    assert calls['kwargs']['existing_memories'] == ['Lives in NYC']


async def test_synthesize_connector_data_fails_closed_when_synthesis_returns_none(monkeypatch):
    import utils.llm.connector_synthesis as connector_synthesis

    monkeypatch.setattr(connector_synthesis, 'synthesize_connector_items', lambda *a, **k: None)

    with pytest.raises(HTTPException) as exc:
        await integrations_router.synthesize_connector_data(
            integrations_router.ConnectorSynthesisRequest(source='notes', items=['Bought a piano']),
            uid=UID,
        )
    assert exc.value.status_code == 502


def test_synthesize_connector_data_surfaces_byok_rate_limit_as_429(monkeypatch):
    """A rate-limited BYOK key is a typed, retryable class — not a generic 502.

    Only the provider client is stubbed: the request runs through the real route, the
    real ``synthesize_connector_items`` and the real executor hop, which is where the
    production 502 was manufactured.
    """
    patch_llm_raising(monkeypatch, byok_rate_limit_error())

    response = _http_client().post('/v1/connectors/synthesize', json={'source': 'gmail', 'items': ['From: a']})

    assert response.status_code == 429
    detail = response.json()['detail']
    assert detail['code'] == 'byok_rate_limit'
    assert (
        detail['message'] == 'The configured provider account is rate limited. Please retry later or check its limits.'
    )
    # The provider error body never reaches the client.
    assert 'gateway.test' not in response.text


@pytest.mark.parametrize(
    'make_error, code, detail, markers',
    [
        (
            openrouter_credit_error,
            'byok_quota',
            BYOK_QUOTA_ERROR_DETAIL,
            ('Insufficient credits', 'openrouter_credits'),
        ),
        (
            openrouter_guardrail_error,
            'byok_route_unavailable',
            BYOK_ROUTE_UNAVAILABLE_ERROR_DETAIL,
            ('Model blocked', 'model-ignored-by-guardrail'),
        ),
    ],
)
def test_openrouter_byok_returns_429_with_one_safe_warning(monkeypatch, caplog, make_error, code, detail, markers):
    monkeypatch.setattr(byok_errors, '_send_byok_llm_error_notification', lambda *args: None)
    callback = _LLMErrorCallback('openrouter', feature='memories')
    patch_llm_raising(monkeypatch, make_error(), callback=callback)

    with openrouter_byok(UID):
        response = _http_client().post('/v1/connectors/synthesize', json={'source': 'gmail', 'items': ['From: a']})

    assert response.status_code == 429
    assert response.json()['detail'] == detail
    assert response.json()['detail']['code'] == code
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert f'failure_class={code}' in caplog.text
    assert not caplog.records[0].exc_info
    for marker in markers:
        assert marker not in caplog.text
        assert marker not in response.text


@pytest.mark.parametrize('make_error', [openrouter_credit_error, openrouter_guardrail_error])
def test_server_paid_openrouter_error_still_logs_error_and_returns_502(monkeypatch, caplog, make_error):
    patch_llm_raising(monkeypatch, make_error())

    response = _http_client().post('/v1/connectors/synthesize', json={'source': 'gmail', 'items': ['From: a']})

    assert response.status_code == 502
    assert response.json()['detail'] == 'connector_synthesis_failed'
    assert any(record.levelno == logging.ERROR for record in caplog.records)


def test_synthesize_connector_data_keeps_502_for_unparseable_output(monkeypatch):
    patch_llm_response(monkeypatch, 'not json at all')

    response = _http_client().post('/v1/connectors/synthesize', json={'source': 'notes', 'items': ['Bought a piano']})

    assert response.status_code == 502
    assert response.json()['detail'] == 'connector_synthesis_failed'
