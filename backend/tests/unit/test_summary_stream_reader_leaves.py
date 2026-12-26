"""A person who opens a conversation and leaves: the notes land and the writer lease is given back."""

import asyncio
from datetime import datetime, timezone
import threading
from types import SimpleNamespace

from fastapi import HTTPException
import pytest
from starlette.responses import StreamingResponse

from routers import conversations as routes
from utils.conversations.v3 import summary

NOTES = {'title': 'Plan', 'overview': 'Notes', 'sections': []}


@pytest.fixture
def notes(monkeypatch):
    now = datetime.now(timezone.utc)
    row = {'id': 'c', 'finished_at': now, 'structured': {}}
    lane = SimpleNamespace(row=row, held=None, stored=[], started=threading.Event(), finish=threading.Event())

    def acquire(uid, key):
        if lane.held:
            return None
        lane.held = 'token'
        return 'token'

    def release(uid, key, token):
        assert token == lane.held
        lane.held = None

    def write(uid, conversation, emit, emit_title):
        lane.started.set()
        assert lane.finish.wait(10)
        return NOTES

    snapshot = SimpleNamespace(exists=True, to_dict=lambda: row, update_time=now)
    reference = SimpleNamespace(document=lambda cid: SimpleNamespace(get=lambda: snapshot))
    monkeypatch.setattr(summary.store, 'get_firestore_client', lambda: None)
    monkeypatch.setattr(
        summary.media_disclosure, 'read_card', lambda uid, cid, row, **kw: summary.media_disclosure.CardRead(row)
    )
    monkeypatch.setattr(summary.store, 'user_conversations', lambda *args: reference)
    monkeypatch.setattr(summary.store, 'decode_row', lambda uid, snap: dict(row))
    monkeypatch.setattr(summary.leases, 'acquire', acquire)
    monkeypatch.setattr(summary.leases, 'release', release)
    monkeypatch.setattr(
        summary.writers,
        'store_summary',
        lambda uid, cid, token, revision, structured, covers, **kwargs: lane.stored.append((token, structured)),
    )
    monkeypatch.setattr(summary, 'write', write)
    yield lane
    lane.finish.set()


async def _open_and_leave(lane, *, after_first_frame):
    """Serve the stream as uvicorn does (ASGI 2.3) to a client that closes the connection."""
    token = await summary.prepare('u', lane.row)
    response = StreamingResponse(summary.stream('u', lane.row, token=token), media_type='text/event-stream')
    left = asyncio.Event()
    if not after_first_frame:
        left.set()

    async def receive():
        await left.wait()
        return {'type': 'http.disconnect'}

    async def send(message):
        if message['type'] == 'http.response.body' and message.get('body'):
            left.set()

    scope = {'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.3'}, 'method': 'GET', 'headers': []}
    await asyncio.wait_for(response(scope, receive, send), 10)


@pytest.mark.asyncio
@pytest.mark.parametrize('after_first_frame', [False, True], ids=['before the first frame', 'after the reading stage'])
async def test_leaving_the_open_stores_the_notes_and_frees_the_lease(notes, after_first_frame):
    await _open_and_leave(notes, after_first_frame=after_first_frame)
    assert await asyncio.to_thread(notes.started.wait, 5)
    with pytest.raises(HTTPException) as busy:  # One writer at a time still holds while the model works.
        await summary.prepare('u', notes.row)
    assert busy.value.status_code == 409

    notes.finish.set()
    async with asyncio.timeout(5):
        while notes.held:
            await asyncio.sleep(0.01)
    assert notes.stored == [('token', NOTES)]
    assert await summary.prepare('u', notes.row) == 'token'


@pytest.mark.asyncio
async def test_a_failed_promotion_gives_the_lease_back(notes, monkeypatch):
    def broken(uid, conversation):
        raise ConnectionError('store is away')

    row = {**notes.row, 'v3_unopened': True}
    monkeypatch.setattr(routes, '_get_valid_conversation_by_id', lambda *args, **kwargs: row)
    monkeypatch.setattr(routes, 'require_generated_compute', lambda *args: None)
    monkeypatch.setattr(routes.v3_first_open, 'note', lambda *args: None)
    monkeypatch.setattr(routes.v3_unopened, 'promote', broken)
    monkeypatch.setattr(routes.v3_policy, 'needs_open_reconcile', lambda *args, **kwargs: False)
    monkeypatch.setattr(summary.writers, 'acquire_open_summary', summary.leases.acquire)
    request = SimpleNamespace(headers={'X-Omi-Recording-Detail': '1'}, query_params={})
    with pytest.raises(ConnectionError):
        await routes.conversation_summary_stream('c', 'u', request)
    assert notes.held is None
