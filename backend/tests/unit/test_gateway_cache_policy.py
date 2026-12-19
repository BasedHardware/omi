import copy

import pytest

from llm_gateway.gateway.cache_policy import (
    apply_lane_cache_policy,
    lane_cache_policy,
    provider_cache_request,
    split_prefix,
)


def test_lane_defaults():
    assert lane_cache_policy('omi:auto:dream-reasoning') == 'implicit'
    assert lane_cache_policy('omi:auto:dream-verify') == 'implicit'
    assert lane_cache_policy('omi:auto:chat-agent') == 'explicit'
    assert lane_cache_policy('omi:auto:desktop-vertex-gemini-3-8-flash') == 'implicit'
    assert lane_cache_policy('omi:auto:conv-structure') == 'explicit'
    assert lane_cache_policy('omi:auto:conversation-v3-outline') == 'explicit'
    assert lane_cache_policy('omi:auto:session-titles') == 'off'
    assert lane_cache_policy('omi:auto:unknown') == 'implicit'


@pytest.mark.parametrize('suffix', ['summary', 'summary-open'])
def test_summary_cache_policy_marks_only_the_system_prefix(suffix):
    messages = [
        {'role': 'system', 'content': 'static ' * 1500},
        {'role': 'user', 'content': 'synthetic transcript'},
    ]
    request = {'messages': copy.deepcopy(messages)}
    apply_lane_cache_policy(request, lane=f'omi:auto:conversation-v3-{suffix}', provider='openai', model='gpt-6-luna')
    body = provider_cache_request(request, owner='synthetic-owner')
    assert body['prompt_cache_options'] == {'mode': 'explicit', 'ttl': '30m'}
    assert body['messages'] == [
        {
            'role': 'system',
            'content': [
                {
                    'type': 'text',
                    'text': messages[0]['content'],
                    'prompt_cache_breakpoint': {'mode': 'explicit'},
                }
            ],
        },
        messages[1],
    ]
    assert body['prompt_cache_key'] != provider_cache_request(request, owner='other-owner')['prompt_cache_key']


def test_desktop_vertex_cache_policy_is_provider_aware():
    lane = 'omi:auto:desktop-vertex-flash-38'
    assert lane_cache_policy(lane, provider='gemini') == 'implicit'
    assert lane_cache_policy(lane, provider='openai') == 'explicit'

    for provider, expected_mode in [('gemini', 'implicit'), ('openai', 'explicit')]:
        model = 'gpt-6-luna' if provider == 'openai' else 'gemini-3.8-flash'
        request = {
            'messages': [
                {'role': 'system', 'content': 'static ' * 1500},
                {'role': 'user', 'content': 'synthetic request'},
            ]
        }
        apply_lane_cache_policy(request, lane=lane, provider=provider, model=model)

        assert request['_gateway_cache_policy']['mode'] == expected_mode
        if provider == 'openai':
            assert request['prompt_cache_options'] == {'mode': 'explicit', 'ttl': '30m'}
            assert request.get('prompt_cache_key')
            assert request['messages'][0]['content'][0]['prompt_cache_breakpoint'] == {'mode': 'explicit'}
        else:
            assert 'prompt_cache_options' not in request
            assert 'prompt_cache_key' not in request
            assert all(isinstance(message.get('content'), str) for message in request['messages'])


def test_openai_default_prefix_and_owner_isolation():
    request = {
        'messages': [{'role': 'system', 'content': 'static ' * 1500}, {'role': 'user', 'content': 'invented question'}]
    }
    apply_lane_cache_policy(request, lane='omi:auto:conv-structure', provider='openai', model='gpt-6-luna')
    assert request['prompt_cache_options']['mode'] == 'explicit'
    first = provider_cache_request(request, owner='synthetic-owner-a')
    other = provider_cache_request(request, owner='synthetic-owner-b')
    assert first['prompt_cache_key'] != other['prompt_cache_key']
    assert '_gateway_cache_policy' not in first
    assert 'prompt_cache_key' not in provider_cache_request(request, owner=None)


@pytest.mark.parametrize('switch, mode', [(None, 'explicit'), ('on', 'explicit'), ('off', 'implicit')])
def test_outline_explicit_cache_kill_switch(monkeypatch, switch, mode):
    if switch is None:
        monkeypatch.delenv('LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE', raising=False)
    else:
        monkeypatch.setenv('LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE', switch)
    request = {
        'messages': [{'role': 'system', 'content': 'static ' * 1500}, {'role': 'user', 'content': 'invented outline'}]
    }
    apply_lane_cache_policy(request, lane='omi:auto:conversation-v3-outline', provider='openai', model='gpt-6-luna')
    assert request['_gateway_cache_policy']['mode'] == mode
    assert ('prompt_cache_options' in request) is (mode == 'explicit')
    assert ('prompt_cache_key' in request) is (mode == 'explicit')


@pytest.mark.parametrize('compact', [False, True])
def test_outline_explicit_cache_off_strips_caller_explicit_cache_headers(monkeypatch, compact):
    """Negative-effect test (SCA-9967): off produces zero explicit cache writes even when caller premarks."""
    from langchain_core.messages import convert_to_messages
    from langchain_openai.chat_models.base import _convert_message_to_dict

    from utils.conversations.v3 import models, outline

    monkeypatch.setenv('LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE', 'off')
    monkeypatch.setenv('OMI_V3_OUTLINE_COMPACT_REUSE', 'on' if compact else 'off')

    transcript = 'Transcript:\n' + '1. Synthetic conversation line.\n' * 120
    raw_messages = [
        ('system', outline.outline_cache_prefix()),
        ('system', 'prior outline boundary'),
        ('human', transcript),
    ]
    marked_messages, cache_options = models._outline_cache_request('synthetic-owner', raw_messages)
    extra_body = cache_options['extra_body']
    # Confirm the real caller did attach explicit cache headers and at least one breakpoint.
    assert extra_body['prompt_cache_options']['mode'] == 'explicit'
    assert extra_body['prompt_cache_key']

    wire_messages = [_convert_message_to_dict(m) for m in convert_to_messages(marked_messages)]
    request = {
        'model': 'gpt-6-luna',
        'messages': copy.deepcopy(wire_messages),
        'prompt_cache_options': copy.deepcopy(extra_body['prompt_cache_options']),
        'prompt_cache_key': extra_body['prompt_cache_key'],
    }
    apply_lane_cache_policy(
        request,
        lane='omi:auto:conversation-v3-outline',
        provider='openai',
        model='gpt-6-luna',
    )
    body = provider_cache_request(request, owner='synthetic-owner')

    assert request['_gateway_cache_policy']['mode'] == 'implicit'
    assert 'prompt_cache_options' not in request
    assert 'prompt_cache_key' not in request
    assert 'prompt_cache_options' not in body
    assert 'prompt_cache_key' not in body
    for message in body['messages']:
        content = message.get('content')
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    assert 'prompt_cache_breakpoint' not in part
    # Message text and order remain intact.
    assert [m['role'] for m in body['messages']] == [m['role'] for m in wire_messages]
    assert body['messages'][0]['content'][0]['text'] == outline.outline_cache_prefix()
    last_content = body['messages'][-1]['content']
    last_text = ''.join(part['text'] for part in last_content) if isinstance(last_content, list) else last_content
    assert transcript in last_text


def test_marked_part_boundary_preserves_all_text():
    messages = [
        {
            'role': 'user',
            'content': [
                {'type': 'text', 'text': 'stable', 'prompt_cache_breakpoint': {'mode': 'explicit'}},
                {'type': 'text', 'text': 'volatile'},
            ],
        }
    ]
    original = copy.deepcopy(messages)
    prefix, tail = split_prefix(messages)
    assert prefix[0]['content'][0]['text'] == 'stable'
    assert tail[0]['content'][0]['text'] == 'volatile'
    assert messages == original


def test_caller_opt_out_wins():
    request = {
        'messages': [{'role': 'system', 'content': 'static ' * 1500}],
        'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m'},
    }
    apply_lane_cache_policy(request, lane='omi:auto:chat-agent', provider='openai', model='gpt-6-luna')
    assert 'prompt_cache_key' not in request


def test_owner_scope_includes_tenant():
    from types import SimpleNamespace
    from llm_gateway.gateway.cache_policy import cache_owner_scope

    assert cache_owner_scope(SimpleNamespace(user_uid='synthetic-owner', tenant_id='tenant-a')) != cache_owner_scope(
        SimpleNamespace(user_uid='synthetic-owner', tenant_id='tenant-b')
    )
