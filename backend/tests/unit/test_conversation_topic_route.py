"""Return-only conversation topic uses the managed conv_structure feature."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute

from database import users as users_db
from routers import conversations as conversations_router
from tests.unit.fixtures.byok_quota_errors import (
    gateway_quota_exhausted,
    gateway_rate_limited,
    openrouter_credits_exhausted,
)
from tests.unit.fixtures.gemini_errors import GEMINI_FREE_TIER_UNAVAILABLE, gemini_permission_denied
from utils.byok import set_byok_uid, set_validated_byok_keys
from utils.llm import byok_errors
from utils.llm import conversation_topic as conversation_topic_llm
from utils.llm.conversation_topic import ConversationTopic
from utils.llm.gateway_error_contract import (
    BYOK_INVALID_KEY_ERROR_DETAIL,
    BYOK_QUOTA_ERROR_DETAIL,
    BYOK_RATE_LIMIT_ERROR_DETAIL,
)

UID = 'uid-conversation-topic'


async def test_generate_topic_returns_without_persisting(monkeypatch):
    calls: dict[str, object] = {}

    def fake_generate(uid, transcript, *, conversation_language=None):
        calls['uid'] = uid
        calls['transcript'] = transcript
        calls['conversation_language'] = conversation_language
        return ConversationTopic(emoji='🎧', title='Weekly standup')

    monkeypatch.setattr(conversation_topic_llm, 'generate_conversation_topic', fake_generate)

    response = await conversations_router.generate_conversation_topic_endpoint(
        conversations_router.ConversationTopicRequest(transcript='we discussed the sprint', conversation_language='ja'),
        uid=UID,
    )

    assert response.emoji == '🎧'
    assert response.title == 'Weekly standup'
    assert calls['uid'] == UID
    assert calls['transcript'] == 'we discussed the sprint'
    assert calls['conversation_language'] == 'ja'


async def test_generate_topic_fails_closed_when_generation_returns_none(monkeypatch):
    monkeypatch.setattr(conversation_topic_llm, 'generate_conversation_topic', lambda *a, **k: None)

    with pytest.raises(HTTPException) as exc:
        await conversations_router.generate_conversation_topic_endpoint(
            conversations_router.ConversationTopicRequest(transcript='anything'),
            uid=UID,
        )
    assert exc.value.status_code == 502


@pytest.mark.parametrize('byok', [True, False], ids=['byok', 'server-paid'])
@pytest.mark.parametrize(
    ('provider', 'error_factory', 'detail', 'reason', 'private_text'),
    [
        ('gemini', gemini_permission_denied, BYOK_INVALID_KEY_ERROR_DETAIL, 'permission', GEMINI_FREE_TIER_UNAVAILABLE),
        ('openrouter', openrouter_credits_exhausted, BYOK_QUOTA_ERROR_DETAIL, 'quota', 'Private billing details'),
        (
            'openrouter',
            lambda: openrouter_credits_exhausted(429),
            BYOK_QUOTA_ERROR_DETAIL,
            None,
            'Private billing details',
        ),
        ('openai', gateway_rate_limited, BYOK_RATE_LIMIT_ERROR_DETAIL, None, 'Private billing details'),
        ('openai', gateway_quota_exhausted, BYOK_QUOTA_ERROR_DETAIL, None, 'Private billing details'),
    ],
)
async def test_topic_provider_failure(monkeypatch, caplog, byok, provider, error_factory, detail, reason, private_text):
    error = error_factory()
    key = f'test-{provider}-key'
    gateway = provider == 'openai'
    if gateway:
        monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
        monkeypatch.setenv('OMI_LLM_GATEWAY_FEATURE_MODE', 'gateway')
        monkeypatch.setenv('OMI_LLM_GATEWAY_URL', 'https://gateway.test')
    path = '/v1/conversations/topic'
    app = FastAPI()
    app.include_router(conversations_router.router)
    route = next(route for route in app.routes if isinstance(route, APIRoute) and route.path == path)

    async def authenticated_user():
        set_validated_byok_keys({provider: key} if byok else {}, UID)
        try:
            yield UID
        finally:
            set_validated_byok_keys({}, UID)
            set_byok_uid(None)

    app.dependency_overrides[route.dependant.dependencies[0].call] = authenticated_user
    monkeypatch.setattr(users_db, 'get_user_language_preference', lambda _: None)
    notifications = []
    monkeypatch.setattr(byok_errors, '_send_byok_llm_error_notification', lambda *args: notifications.append(args))

    requests = []

    def reject(_client, request, **kwargs):
        header = 'X-Omi-Byok-openai-Key' if gateway else 'authorization'
        requests.append((request.url.host, request.headers.get(header)))
        return httpx.Response(error.status_code, json=error.body, request=request, headers={'retry-after-ms': '1'})

    if byok:
        monkeypatch.setattr(httpx.Client, 'send', reject)
    else:

        def reject_paid(_prompt, *, config):
            raise error

        monkeypatch.setattr(conversation_topic_llm, 'get_llm', lambda _: SimpleNamespace(invoke=reject_paid))

    with caplog.at_level(logging.WARNING):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            response = await client.post(
                path,
                json={
                    'transcript': 'We discussed the migration plan and confirmed owners, timing, and risks for the Friday launch.'
                },
            )

    if byok:
        assert response.status_code == 429
        # The SDK may retry a direct 429. Every attempt must use the same BYOK credential.
        expected_request = (error.request.url.host, key if gateway else f'Bearer {key}')
        assert set(requests) == {expected_request}
        if gateway or error.status_code != 429:
            assert len(requests) == 1
        assert response.json() == {'detail': detail}
        assert notifications == ([(UID, provider, reason)] if reason else [])
        assert not any(record.levelno >= logging.ERROR for record in caplog.records)
        # Provider selection emits its own telemetry before the provider responds.
        records = [record for record in caplog.records if not record.getMessage().startswith('omi_fallback_event ')]
        assert len(records) == 1
        assert records[0].levelno == logging.WARNING
        assert records[0].exc_info is None
        assert (
            f"byok=true failure_class={detail['code']} provider={'gateway' if gateway else provider} route=conversation_topic"
            in records[0].getMessage()
        )
        assert private_text not in caplog.text
        assert key not in caplog.text
    else:
        assert response.status_code == 502
        assert response.json() == {'detail': 'conversation_topic_failed'}
        assert any(record.levelno == logging.ERROR for record in caplog.records)
