import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
import redis

from config.memory_l1_admission import MEMORY_L1_JUDGEMENTS_ENV
from database import _client
from evals.memory_accuracy import gate, gateway
from utils.llm import notes_packet
from utils.memory import l1_trial


@pytest.mark.parametrize('judged', [False, True])
def test_offline_intake_ignores_live_speaker_and_trial_settings(monkeypatch, judged):
    monkeypatch.setenv('NOTES_PACKET_V2_MODE', 'serve')
    monkeypatch.setenv('NOTES_PACKET_V2_MODE_SERVE_PERCENT', '100')
    monkeypatch.setenv('CONVERSATION_LLM_INPUT_DEDUPE_ENABLED', 'true')
    monkeypatch.setenv(MEMORY_L1_JUDGEMENTS_ENV, str(judged))
    forbidden = Mock(side_effect=AssertionError)
    monkeypatch.setattr(notes_packet, 'get_evidence', forbidden)
    monkeypatch.setattr(l1_trial, 'create_bounded_redis_client', forbidden)
    model = Mock()
    model.invoke.return_value = SimpleNamespace(content='{"items":[]}')
    case = {'id': 'offline', 'segments': [{'who': 'me', 'text': 'I will renew my lease in May.', 'seconds': 5}]}
    segments, people = gate.case_segments(case, True)
    with gate.intake(model) as run:
        assert run('offline', 'Owner', 'en', people, segments) == []
    forbidden.assert_not_called()
    model.invoke.assert_called_once()
    assert ('JUDGE EACH ITEM' in model.invoke.call_args.args[0][0]['content']) == judged


@pytest.mark.parametrize('judged', [False, True])
@pytest.mark.parametrize(('seconds', 'kept'), [(2.0, False), (4.5, True)])
def test_residence_replay_needs_evidence_in_both_arms(monkeypatch, judged, seconds, kept):
    monkeypatch.setenv('CONVERSATION_LLM_INPUT_DEDUPE_ENABLED', 'true')
    monkeypatch.setenv(MEMORY_L1_JUDGEMENTS_ENV, str(judged))
    forbidden = Mock(side_effect=AssertionError)
    monkeypatch.setattr(_client, 'get_firestore_client', forbidden)
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', forbidden)
    monkeypatch.setattr(redis.Redis, 'execute_command', forbidden)
    case = next(c for c in json.loads(gate.CASES.read_text()) if c['id'] == 'netherlands-garbled')
    evidence = case['segments'][1]
    evidence['seconds'] = seconds
    segments, people = gate.case_segments(case, True)
    item = {
        'text': 'The user lives in the Netherlands.',
        'about': 'the user',
        'evidence_quotes': [evidence['text']],
        'owner_voice': 'owner',
        'support': 'asserted',
    }
    model = Mock()
    model.invoke.return_value = SimpleNamespace(content=json.dumps({'items': [item]}))
    with gate.intake(model) as run:
        stored = run(case['id'], case['owner'], case['lang'], people, segments)
        assert len(run.proposed()) == 1
        assert run.proposed()[0]['stored'] is kept
        assert bool(stored) is kept
    forbidden.assert_not_called()


def test_gate_keeps_gateway_headers_on_retry(monkeypatch, tmp_path):
    token = tmp_path / 'token'
    token.write_text('synthetic')
    token.chmod(0o600)
    endpoint = gateway.resolve_endpoint('gateway', 'gpt-6-luna', base_url='https://gateway.invalid', token_file=token)
    seen = []

    def post(url, *, headers, json, timeout):
        request = httpx.Request('POST', url, headers=headers, json=json)
        seen.append(request)
        data = {'choices': [{'message': {'content': '{}'}}], 'usage': {'prompt_tokens': 3, 'completion_tokens': 2}}
        return httpx.Response(429 if len(seen) == 1 else 200, request=request, json=data)

    monkeypatch.setattr(gate.httpx, 'post', post)
    budget = gateway.Budget(1, 1, 1)
    client = gate.ReplayChat(endpoint, 'gpt-6-luna', budget, chat=gate.Chat(endpoint, 'gpt-6-luna'))
    client.invoke([{'role': 'user', 'content': 'test'}])
    assert budget.calls == 2 and budget.unpriced_calls == 1
    assert len(seen) == 2
    for request in seen:
        assert request.headers['X-Omi-Service-Caller'] == 'backend'
        assert request.headers['Authorization'] == 'Bearer synthetic'
        assert request.headers['Content-Type'] == 'application/json'


def test_retry_cannot_exceed_the_replay_budget(monkeypatch):
    endpoint = gateway.Endpoint('gateway', 'https://gateway.invalid', 'synthetic', {})
    response = httpx.Response(503, request=httpx.Request('POST', endpoint.base_url))
    post = Mock(return_value=response)
    monkeypatch.setattr(gate.httpx, 'post', post)
    budget = gateway.Budget(0.01, 1, 1)
    client = gate.ReplayChat(endpoint, 'gpt-6-luna', budget, chat=gate.Chat(endpoint, 'gpt-6-luna'))
    with pytest.raises(gateway.BudgetExceeded):
        client.invoke([{'role': 'user', 'content': 'test'}])
    post.assert_called_once()
