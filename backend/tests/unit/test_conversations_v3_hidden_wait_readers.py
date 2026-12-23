"""Experiment ``hidden_silence_planning`` (SCA-10535): who counts as hidden, and which readers ask for the plan."""

from types import SimpleNamespace

import fakeredis
import fakeredis.aioredis

from config import reliability_experiments
from routers import conversations as conversation_routes
from routers.listen import demand_routing
from utils.conversations.v3 import hidden_wait
from utils.stt import demand_presence

FLAG = reliability_experiments.HIDDEN_SILENCE_PLANNING_FLAG_KEY


async def test_the_listen_report_that_the_transcript_is_visible_asks_for_the_plan(monkeypatch):
    client = fakeredis.aioredis.FakeRedis()
    monkeypatch.setattr(demand_presence, '_client', client)
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv(reliability_experiments.ENV, FLAG)
    asked, spawned = [], []
    monkeypatch.setattr(demand_routing.v3_triggers, 'hidden_requested', asked.append)
    host = SimpleNamespace(request=SimpleNamespace(uid='u'), spawn=lambda coro, name: spawned.append(coro))
    routing = demand_routing.LiveDemandRouting(SimpleNamespace(host=host), eligible=False)
    for state in ('hidden', 'visible', 'visible', 'hidden', 'visible'):
        routing.policy.state = state
        await routing.publish()
        while spawned:
            await spawned.pop()
    assert asked == ['u', 'u']  # once per change to visible, never per heartbeat
    monkeypatch.delenv(reliability_experiments.ENV)
    routing.policy.state = 'hidden'
    await routing.publish()
    routing.policy.state = 'visible'
    await routing.publish()
    assert not spawned
    await client.aclose()


async def test_one_visible_session_of_two_and_a_stale_one_are_not_hidden(monkeypatch):
    server = fakeredis.FakeServer()
    client = fakeredis.aioredis.FakeRedis(server=server)
    monkeypatch.setattr(demand_presence, '_client', client)
    monkeypatch.setattr(demand_presence, 'create_bounded_redis_client', lambda _: fakeredis.FakeRedis(server=server))
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('REDIS_DB_HOST', 'fake')
    monkeypatch.setenv(reliability_experiments.ENV, FLAG)
    await demand_presence.update_presence('u', 'phone', 'hidden')
    assert hidden_wait.hidden('u')
    await demand_presence.update_presence('u', 'tablet', 'visible')
    assert not hidden_wait.hidden('u')
    await demand_presence.update_presence('u', 'tablet', 'hidden')
    assert hidden_wait.hidden('u')
    await client.hset(demand_presence._key('u'), 'tablet', 'hidden:1')
    assert not hidden_wait.hidden('u')
    await client.aclose()


def test_home_live_and_an_open_detail_ask_only_with_the_switch_on(monkeypatch):
    asked = []
    monkeypatch.setattr(
        conversation_routes, 'submit_with_context', lambda pool, fn, uid: asked.append((fn.__name__, uid))
    )
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    conversation_routes._show_hidden_speech('u')
    assert not asked
    monkeypatch.setenv(reliability_experiments.ENV, FLAG)
    conversation_routes._show_hidden_speech('u')
    assert asked == [('hidden_requested', 'u')]


def test_the_live_route_asks(monkeypatch):
    asked = []
    monkeypatch.setattr(conversation_routes, '_show_hidden_speech', asked.append)
    monkeypatch.setattr(conversation_routes.v3_client_capability, 'note_capable', lambda uid: None)
    monkeypatch.setattr(conversation_routes, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setattr(conversation_routes, 'v3_intake_held_out', lambda uid: False)
    monkeypatch.setattr(conversation_routes.conversations_v3_live, 'live_window_lookup', lambda *a, **k: (None, True))
    assert conversation_routes.get_live_conversation(uid='u', channel=None) == {'v3': True, 'conversation': None}
    assert asked == ['u']
