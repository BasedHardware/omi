"""Agent labels for MCP telemetry stay bounded and match the app's key names."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from config.mcp_agents import MCP_AGENTS, agent_for_key_name, agent_for_oauth_client, bounded_agent
from database import redis_db
from utils import mcp_key_telemetry as analytics


@pytest.mark.parametrize(
    ('name', 'agent'),
    [
        ('Muse (Omi app)', 'muse'),
        ('Grok Bot (Omi app)', 'grok_bot'),
        ('OpenClaw (Omi app)', 'openclaw'),
        ('  comet (Omi app) ', 'perplexity'),
        ('Agent (Omi app)', 'custom'),
        ('My laptop agent (Omi app)', 'custom'),
        ('Muse', 'manual_key'),
        ('Claude Desktop key', 'manual_key'),
        ('', 'manual_key'),
        (None, 'manual_key'),
    ],
)
def test_key_names_map_to_bounded_agents(name, agent):
    assert agent_for_key_name(name) == agent
    assert agent in MCP_AGENTS


@pytest.mark.parametrize(
    ('client_id', 'agent'),
    [
        ('omi-chatgpt-prod', 'chatgpt'),
        ('omi-claude-prod', 'claude'),
        ('meta-muse', 'muse'),
        ('https://claude.ai/oauth/claude-code-client-metadata', 'claude_code'),
        ('https://chatgpt.com/oauth/codex/client.json', 'codex'),
        ('https://chatgpt.com/oauth/client.json', 'chatgpt'),
        ('https://claude.ai/oauth/some-other-client', 'claude'),
        ('https://claude.ai.evil.example/meta.json', 'other_oauth'),
        ('some-registered-client', 'other_oauth'),
        (None, 'unknown'),
    ],
)
def test_oauth_clients_map_to_bounded_agents(client_id, agent):
    assert agent_for_oauth_client(client_id) == agent
    assert agent in MCP_AGENTS


def test_bounded_agent_rejects_free_text():
    assert bounded_agent('muse') == 'muse'
    assert bounded_agent('Dana\'s laptop') == 'unknown'
    assert bounded_agent(None) == 'unknown'


def test_first_use_properties_only_for_first_use():
    created = datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc)
    now = created + timedelta(hours=26, minutes=10)
    props = analytics.mcp_key_first_used_properties(
        {'first_use': True, 'agent': 'muse', 'key_created_at': created, 'user_id': 'u'}, now=now
    )
    assert props == {'agent': 'muse', 'hours_since_created': 26, 'source_platform': 'mcp'}
    assert analytics.mcp_key_first_used_properties({'first_use': False, 'agent': 'muse'}) is None
    assert analytics.mcp_key_first_used_properties({'agent': 'muse'}) is None
    unknown_age = analytics.mcp_key_first_used_properties({'first_use': True, 'agent': 'bogus'})
    assert unknown_age == {'agent': 'unknown', 'hours_since_created': -1, 'source_platform': 'mcp'}


def test_first_use_is_queued_off_the_request_path(monkeypatch):
    queued = []
    monkeypatch.setattr(analytics, 'submit_with_context', lambda executor, fn, **kw: queued.append((fn, kw)))
    analytics.schedule_mcp_key_first_used({'first_use': True, 'agent': 'grok_bot', 'user_id': 'u1'})
    analytics.schedule_mcp_key_first_used({'first_use': False, 'agent': 'grok_bot', 'user_id': 'u1'})
    analytics.schedule_mcp_key_first_used(None)
    assert len(queued) == 1
    fn, kwargs = queued[0]
    assert fn is analytics.emit_product_event
    assert kwargs['uid'] == 'u1' and kwargs['event'] == 'MCP Key First Used'
    assert kwargs['properties']['agent'] == 'grok_bot'


def test_key_created_event_carries_only_the_agent_label(monkeypatch):
    capture = Mock(return_value=True)
    monkeypatch.setattr(analytics, 'emit_product_event', capture)
    analytics.emit_mcp_key_created(uid='u1', key_name="Dana's laptop (Omi app)")
    assert capture.call_args.kwargs == {
        'uid': 'u1',
        'event': 'MCP Key Created',
        'properties': {'agent': 'custom', 'source_platform': 'mcp'},
    }


class _SetNxRedis:
    def __init__(self):
        self.keys = {}

    def set(self, key, value, ex=None, nx=False):
        if nx and key in self.keys:
            return None
        self.keys[key] = (value, ex)
        return True


class _DownRedis:
    def set(self, *_args, **_kwargs):
        raise ConnectionError('redis down')


def test_first_use_claim_is_once_per_key_and_fails_open(monkeypatch):
    client = _SetNxRedis()
    monkeypatch.setattr(redis_db, 'r', client)
    assert redis_db.claim_mcp_key_first_use('k1') is True
    assert redis_db.claim_mcp_key_first_use('k1') is False
    assert redis_db.claim_mcp_key_first_use('k2') is True
    assert client.keys['mcp:key:first_use:k1'][1] == 7 * 24 * 60 * 60
    monkeypatch.setattr(redis_db, 'r', _DownRedis())
    assert redis_db.claim_mcp_key_first_use('k3') is True
