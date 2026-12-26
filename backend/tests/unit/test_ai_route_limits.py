"""Exercise first-party AI routes with their real auth wrappers and Redis limit logic."""

from collections import Counter
from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import RedisError

from database import redis_db
from routers import apps, desktop_realtime, integrations, knowledge_graph
from utils import rate_limit_config
from utils.llm import app_generator, connector_synthesis
from utils.other import endpoints as auth


@pytest.fixture
def providers(monkeypatch):
    for module in (apps, desktop_realtime, integrations, knowledge_graph):
        monkeypatch.setattr(module, 'generated_compute_configured', lambda: False)
    monkeypatch.setattr(apps, 'require_generated_compute', Mock())
    monkeypatch.setattr(apps, 'enforce_chat_quota', Mock())
    monkeypatch.setattr(apps, 'track_usage', lambda *_: nullcontext())
    monkeypatch.setattr(desktop_realtime, 'enforce_desktop_chat_quota', Mock())
    monkeypatch.setattr(desktop_realtime, '_persist_session', AsyncMock())
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    monkeypatch.setenv('GEMINI_API_KEY', 'test-key')
    mint = AsyncMock(return_value=({'value': 'test-token', 'name': 'test-token'}, None))
    monkeypatch.setattr(desktop_realtime, '_post_json', mint)
    synthesize = Mock(return_value=connector_synthesis.ConnectorSynthesis(memories=[], tasks=[]))
    monkeypatch.setattr(connector_synthesis, 'synthesize_connector_items', synthesize)
    graph = Mock()
    graph.extraction_to_client_graph.return_value = {'nodes': [], 'edges': []}
    monkeypatch.setattr(knowledge_graph, '_knowledge_graph_llm_module', lambda: graph)
    generate = AsyncMock(
        return_value=app_generator.GeneratedAppData(
            name='Notes', description='Notes', category='other', capabilities=[]
        )
    )
    monkeypatch.setattr(app_generator, 'generate_app_from_prompt', generate)
    description = Mock(return_value='Notes')
    emoji = Mock(return_value={'description': 'Notes', 'emoji': '📝'})
    monkeypatch.setattr(apps, 'generate_description', description)
    monkeypatch.setattr(apps, 'generate_description_and_emoji', emoji)
    return {
        'realtime:session': mint,
        'connectors:synthesize': synthesize,
        'knowledge_graph:extract': graph.extract_kg_from_text,
        'apps:generate': generate,
        'apps:generate_description': description,
        'apps:generate_description_emoji': emoji,
    }


@pytest.fixture
def counts():
    return Counter()


@pytest.fixture
def client(monkeypatch, counts):
    def increment(*, keys, args, **kwargs):
        assert args == [3600]
        counts[keys[0]] += 1
        return counts[keys[0]], 123

    monkeypatch.setattr(redis_db, '_RATE_LIMIT_LUA', increment)
    monkeypatch.setattr(rate_limit_config, 'RATE_LIMIT_BOOST', 100)
    monkeypatch.setattr(auth, 'RATE_LIMIT_SHADOW', False)
    app = FastAPI()
    for module in (apps, desktop_realtime, integrations, knowledge_graph):
        app.include_router(module.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'first'
    with TestClient(app) as http:
        yield http


@pytest.mark.parametrize(
    'route,body,policy,limit',
    [
        ('/v2/realtime/session', {'provider': 'openai'}, 'realtime:session', 360),
        ('/v1/connectors/synthesize', {'source': 'gmail', 'items': ['item']}, 'connectors:synthesize', 30),
        ('/v1/knowledge-graph/extract', {'text': 'notes', 'user_name': 'Test'}, 'knowledge_graph:extract', 30),
        ('/v1/app/generate', {'prompt': 'Summarize my notes'}, 'apps:generate', 30),
        (
            '/v1/app/generate-description',
            {'name': 'Notes', 'description': 'Summaries'},
            'apps:generate_description',
            30,
        ),
        (
            '/v1/app/generate-description-emoji',
            {'name': 'Notes', 'prompt': 'Summaries'},
            'apps:generate_description_emoji',
            30,
        ),
    ],
)
def test_per_account_limit_precedes_provider_even_with_boost(client, providers, counts, route, body, policy, limit):
    provider = providers[policy]
    assert client.post(route, json=body).status_code == 200
    key = f'rl:{policy}:first'
    assert counts[key] == 1
    # Advance the Redis counter to the last available slot in this window.
    counts[key] = limit - 1
    assert client.post(route, json=body).status_code == 200
    assert provider.call_count == 2
    # A provider switch shares the session budget.
    blocked = client.post(route, json={'provider': 'gemini'} if policy == 'realtime:session' else body)
    assert blocked.status_code == 429
    assert blocked.headers['retry-after'] == '123'
    assert blocked.headers['x-ratelimit-limit'] == str(limit)
    assert provider.call_count == 2
    client.app.dependency_overrides[auth.get_current_user_uid] = lambda: 'second'
    assert client.post(route, json=body).status_code == 200
    assert provider.call_count == 3


def test_realtime_refuses_to_mint_when_the_limiter_is_unavailable(client, providers, monkeypatch):
    monkeypatch.setattr(redis_db, '_RATE_LIMIT_LUA', Mock(side_effect=RedisError()))
    assert client.post('/v2/realtime/session', json={'provider': 'openai'}).status_code == 503
    providers['realtime:session'].assert_not_called()


@pytest.mark.parametrize(
    'suffix,field,policy',
    [
        ('generate-description', 'description', 'apps:generate_description'),
        ('generate-description-emoji', 'prompt', 'apps:generate_description_emoji'),
    ],
)
def test_description_inputs_are_bounded_before_generation(client, providers, suffix, field, policy):
    route = f'/v1/app/{suffix}'
    for body in ({'name': 'a' * 513, field: 'notes'}, {'name': 'Notes', field: 'x' * 16_001}):
        assert client.post(route, json=body).status_code == 422
    providers[policy].assert_not_called()
