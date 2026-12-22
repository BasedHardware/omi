"""One stream carries both steps after an End, on the wakes the builder already publishes."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from config import reliability_experiments
from tests.unit.test_reliability_experiment_fast_end_feedback import EXPERIMENT, stored, waiter  # noqa: F401
from utils.conversations.v3 import finish_push, summary_wake

LIVE = stored(v3_derived=True, tile_state='live')
TITLED = stored(v3_derived=True, tile_state='writing', structured={'title': 'Garden'})
DONE = {**TITLED, 'tile_state': 'done'}


def parse(frame):
    if frame.startswith(':'):
        return 'heartbeat', None
    event, data = frame.rstrip('\n').split('\n')
    return event.removeprefix('event: '), json.loads(data.removeprefix('data: '))


def stream(waiter, **options):
    async def body():
        return json.dumps(waiter.state['row'])

    options = {'disconnected': waiter.connected, **options}
    disconnected = options.pop('disconnected')
    return finish_push.events('u', 'c', options.pop('read', waiter.read), body, disconnected, **options)


def wake(waiter, row, cid='c'):
    waiter.state['row'] = row
    waiter.sub.messages.put_nowait({'type': 'message', 'data': cid})


@pytest.mark.asyncio
async def test_both_steps_arrive_on_one_subscription(waiter):
    waiter.state['row'] = LIVE
    frames = stream(waiter, recheck=60)
    first = asyncio.create_task(anext(frames))
    await asyncio.wait_for(waiter.sub.listening.wait(), 2)
    assert not first.done()
    wake(waiter, TITLED)
    event, body = parse(await asyncio.wait_for(first, 2))
    assert event == 'outline' and body['structured']['title'] == 'Garden'
    wake(waiter, DONE)
    event, body = parse(await asyncio.wait_for(anext(frames), 2))
    assert event == 'summary' and body['tile_state'] == 'done'
    with pytest.raises(StopAsyncIteration):
        await anext(frames)
    assert waiter.log.count('closed') == 1
    assert waiter.log[0].startswith('subscribe') and waiter.log[1] == 'read'


@pytest.mark.asyncio
async def test_a_settled_conversation_answers_once_and_closes(waiter):
    waiter.state['row'] = DONE
    assert [parse(frame)[0] async for frame in stream(waiter)] == ['summary']


@pytest.mark.asyncio
async def test_a_failed_summary_is_an_answer(waiter):
    waiter.state['row'] = {**TITLED, 'tile_state': 'failed'}
    events = [parse(frame) async for frame in stream(waiter)]
    assert [event for event, _ in events] == ['summary'] and events[0][1]['tile_state'] == 'failed'


@pytest.mark.asyncio
async def test_a_title_that_lands_after_the_row_left_live_is_sent_and_a_repeat_is_not(waiter):
    waiter.state['row'] = {**TITLED, 'structured': {}}
    frames = stream(waiter, recheck=60)
    assert parse(await anext(frames))[1]['structured'] == {}
    following = asyncio.create_task(anext(frames))
    wake(waiter, waiter.state['row'])  # a wake that changed nothing the client can see
    await asyncio.sleep(0.05)
    wake(waiter, DONE, cid='another')
    await asyncio.sleep(0.05)
    assert not following.done()
    wake(waiter, TITLED)
    assert parse(await asyncio.wait_for(following, 2))[1]['structured']['title'] == 'Garden'
    await frames.aclose()


@pytest.mark.asyncio
async def test_a_lost_wake_costs_one_reread(waiter):
    waiter.state['row'] = LIVE
    frames = stream(waiter, recheck=0)
    first = asyncio.create_task(anext(frames))
    await asyncio.wait_for(waiter.sub.listening.wait(), 2)
    waiter.state['row'] = DONE
    assert parse(await asyncio.wait_for(first, 3))[0] == 'summary'


@pytest.mark.asyncio
async def test_running_out_says_so(waiter):
    waiter.state['row'] = LIVE
    assert [parse(frame) async for frame in stream(waiter, seconds=0.05)] == [('end', {'reason': 'timeout'})]


@pytest.mark.asyncio
async def test_a_client_that_left_gets_nothing_more(waiter):
    async def gone():
        return True

    waiter.state['row'] = LIVE
    assert [frame async for frame in stream(waiter, disconnected=gone)] == []
    assert waiter.log[-1] == 'closed'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'error,reason',
    [(HTTPException(404), 'gone'), (HTTPException(402), 'refused'), (RuntimeError('store down'), 'error')],
)
async def test_a_read_that_fails_ends_the_stream_with_its_reason(waiter, error, reason):
    async def fails():
        raise error

    assert [parse(frame) async for frame in stream(waiter, read=fails)] == [('end', {'reason': reason})]
    assert waiter.log[-1] == 'closed'


# --- the route ---


@pytest.fixture
def client(monkeypatch):
    from routers import conversations
    from utils.other import endpoints as auth

    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    monkeypatch.delenv('OMI_FINISH_PUSH', raising=False)
    row = {
        **DONE,
        'created_at': '2026-12-22T12:00:00Z',
        'started_at': None,
        'finished_at': None,
        'structured': {'title': 'Garden', 'overview': 'line one\nline two'},
    }
    rows = {'c': row}

    def valid(uid, cid, **kwargs):
        if cid not in rows:
            raise HTTPException(404, 'Conversation not found')
        return rows[cid]

    async def no_redis():
        raise ConnectionError('redis down')

    async def warm(uid):
        return None

    from database import redis_db

    monkeypatch.setattr(redis_db, 'get_async_redis_client', no_redis)
    monkeypatch.setattr(reliability_experiments, 'warm', warm)
    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', valid)
    monkeypatch.setattr(conversations, 'get_conversation_by_id', lambda cid, *a: valid('u', cid))
    app = FastAPI()
    app.include_router(conversations.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'u'
    return TestClient(app)


PATH = '/v1/conversations/c/summary/wait'
SSE = {'Accept': 'text/event-stream'}


def test_the_stream_carries_the_body_the_held_request_answers_with(client):
    held = client.get(PATH)
    pushed = client.get(PATH, headers=SSE)
    assert held.headers['content-type'].startswith('application/json')
    assert pushed.headers['content-type'].startswith('text/event-stream')
    assert pushed.headers['cache-control'] == 'no-store'
    assert parse(pushed.text) == ('summary', held.json())


def test_a_missing_conversation_keeps_its_status_code(client):
    assert client.get('/v1/conversations/missing/summary/wait', headers=SSE).status_code == 404


def test_off_answers_json_to_every_client(client, monkeypatch):
    monkeypatch.setenv('OMI_FINISH_PUSH', 'off')
    assert client.get(PATH, headers=SSE).headers['content-type'].startswith('application/json')


def test_an_account_outside_the_experiment_has_no_path(client, monkeypatch):
    monkeypatch.setattr(summary_wake, 'enabled', lambda uid: False)
    assert client.get(PATH, headers=SSE).status_code == 404


def test_only_an_explicit_accept_asks_for_the_stream():
    for accept, asked in ((None, False), ('*/*', False), ('application/json', False), ('Text/Event-Stream', True)):
        headers = {} if accept is None else {'accept': accept}
        assert finish_push.requested(SimpleNamespace(headers=headers)) is asked
