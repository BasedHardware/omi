"""The summary a builder task is writing, followed by a stream request, on a real database (experiment
``summary_as_written``), against the baseline.

Two synthetic accounts hold the same conversation its user ended, summary owed. For each, the real summary
stage runs (``service.summarise``: the summary lease, the claim of the pass, the early done write of
``fast_end_feedback``, the settle), and while it runs the real stream route is asked for the summary at
three moments: after the model wrote its first section, after the summary is stored with the pass still
running its derived effects, and after the pass ended. One account runs the baseline, the other has the
experiment on. The baseline is refused (409) at the first two moments; the experiment's account gets the
sections as they are written and the stored summary. After the pass both accounts hold the same document.

Stubbed: the notes pipeline (``process_conversation``; the stand-in emits two sections through the notes
mode the pass set up, stores the summary the way the pipeline's fenced write leaves the row, and waits
where the test tells it to) and Redis (one in-process fake server behind the blocking and the async
client). Every Firestore read, transaction and write is real.

Run: firebase emulators:exec --only firestore --project demo-summary-as-written \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-summary-as-written ENCRYPTION_SECRET=<32 characters or more> \\
      .venv/bin/python -m pytest -s tests/integration/test_summary_as_written_firestore.py"
"""

import asyncio
import base64
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import uuid4

import fakeredis
import pytest
from fastapi import HTTPException
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from config import reliability_experiments
from database import _client, redis_db
from database import conversations_v3 as store
from database import conversations_v3_leases as leases
from routers import conversations as routes
from utils.conversations import process_conversation as process
from utils.conversations.v3 import handoff, models, service, summary_feed
from utils.home_feed.projection import VERSION

pytestmark = pytest.mark.integration

BASELINE = 'fast_end_feedback'
EXPERIMENT = BASELINE + ',summary_as_written'
CID = 'ended'
SECTIONS = ('## Plan\n\nThey agreed on the trip.', '## Next\n\nOne of them books the hotel.')
STRUCTURED = {
    'title': 'Trip plan',
    'overview': 'They agreed on the trip and who books the hotel.',
    'emoji': '🧳',
    'category': 'other',
    'sections': [
        {'heading': 'Plan', 'body_markdown': 'They agreed on the trip.'},
        {'heading': 'Next', 'body_markdown': 'One of them books the hotel.'},
    ],
}
WAIT = 20
# Random values the Home feed's commit hook stamps on every write: they differ between any two commits.
RANDOM_STAMPS = frozenset({VERSION, 'home_source_version', 'generation', 'policy_epoch'})
TIMES = frozenset({'transcript_segments', 'created_at', 'started_at', 'finished_at', 'v3_manual_cut_at'})


@pytest.fixture
def db(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if urlparse(f'//{host}').hostname not in {'localhost', '127.0.0.1', '::1'}:
        pytest.skip('requires a loopback Firestore emulator')
    client = firestore.Client(project='demo-summary-as-written', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    server = fakeredis.FakeServer()
    aio = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)

    async def get_async():
        return aio

    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis(server=server, decode_responses=True))
    monkeypatch.setattr(redis_db, 'get_async_redis_client', get_async)
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    yield client
    client.close()


def ended_conversation(client, uid, *, user_ended=True):
    """A conversation that ended a few seconds ago (by its user's End unless told otherwise), committed by the
    builder with its summary owed."""
    ended = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=5)
    started = ended - timedelta(minutes=2)
    row = {
        'id': CID,
        'v3_derived': True,
        'v3_recording_ids': ['recording'],
        **({'manual_end': True, 'v3_manual_cut_at': ended} if user_ended else {}),
        'kind': 'conversation',
        'source': 'omi',
        'language': 'en',
        'status': 'processing',
        'tile_state': 'writing',
        'v3_process_pending': True,
        'home_hidden': False,
        'discarded': False,
        'data_protection_level': 'standard',
        'created_at': started,
        'started_at': started,
        'finished_at': ended,
        'structured': {'title': '', 'overview': '', 'emoji': '🧠', 'category': 'other'},
        'transcript_segments': [
            {
                'id': f's{index}',
                'text': 'Synthetic line about the plan for the trip and who books the hotel ' * 3,
                'speaker': f'SPEAKER_0{index % 2}',
                'speaker_id': index % 2,
                'is_user': index % 2 == 0,
                'start': float(index * 8),
                'end': float(index * 8 + 6),
            }
            for index in range(12)
        ],
        'sync_content_revision': 1,
    }
    store.user_conversations(client, uid).document(CID).set(row)


class Notes:
    """Stands in for the notes pipeline: two sections, the stored write, then derived effects, each gated."""

    def __init__(self, client):
        self.client = client
        self.first_section = threading.Event()
        self.write_rest = threading.Event()
        self.stored = threading.Event()
        self.finish = threading.Event()
        self.streamed = {}

    def __call__(self, uid, language, conversation, **kwargs):
        mode = models._notes_mode.get()  # pyright: ignore[reportPrivateUsage]
        emit = mode[2] if mode is not None else None
        self.streamed[uid] = emit is not None
        if emit is not None:
            emit(SECTIONS[0])
        self.first_section.set()
        assert self.write_rest.wait(WAIT)
        if emit is not None:
            emit(SECTIONS[1])
        store.user_conversations(self.client, uid).document(conversation.id).update(
            {'structured': STRUCTURED, 'status': 'completed', 'summary_output_present': True}
        )
        kwargs['persistence_observer'](True)
        self.stored.set()
        assert self.finish.wait(WAIT)
        return SimpleNamespace(status='completed', structured=SimpleNamespace(title=STRUCTURED['title']))


async def ask_stream(uid):
    """One stream request as the route answers it: ``(409, detail)`` or the frames up to the end."""
    try:
        response = await routes.conversation_summary_stream(CID, uid, SimpleNamespace(headers={}))
    except HTTPException as refused:
        return refused.status_code, refused.detail
    frames = [frame async for frame in response.body_iterator if not frame.startswith(':')]
    return 200, frames


def done_structured(frame):
    assert frame.startswith('done: ')
    return json.loads(base64.b64decode(frame[len('done: ') :].strip()))['structured']


async def run_account(client, uid, monkeypatch, experiments, *, user_ended=True):
    monkeypatch.setenv(reliability_experiments.ENV, experiments)
    monkeypatch.setattr(routes, 'require_generated_compute', lambda *a, **kw: None)
    notes = Notes(client)
    monkeypatch.setattr(process, 'process_conversation', notes)
    ended_conversation(client, uid, user_ended=user_ended)
    seen = {}

    lane = {'lane': handoff.USER} if user_ended else {}
    pass_task = asyncio.create_task(service.summarise(uid, CID, **lane))
    assert await asyncio.to_thread(notes.first_section.wait, WAIT)
    # 1. The model has written its first section; nothing is stored.
    follower = asyncio.create_task(ask_stream(uid))
    await asyncio.sleep(1.5)
    seen['while_writing_done_early'] = follower.done()
    notes.write_rest.set()
    assert await asyncio.to_thread(notes.stored.wait, WAIT)
    seen['while_writing'] = await asyncio.wait_for(follower, WAIT)
    # 2. The summary is stored; the pass still holds the lease for its derived effects.
    row = store.user_conversations(client, uid).document(CID).get().to_dict()
    seen['state_after_text'] = (row['tile_state'], row['v3_process_pending'])
    seen['lease_held_after_text'] = leases.held(uid, 'summary-' + CID, firestore_client=client)
    seen['after_text'] = await asyncio.wait_for(ask_stream(uid), WAIT)
    notes.finish.set()
    seen['outcome'] = await asyncio.wait_for(pass_task, WAIT)
    # 3. The pass ended.
    seen['after_pass'] = await asyncio.wait_for(ask_stream(uid), WAIT)
    seen['streamed'] = notes.streamed[uid]
    seen['feed'] = redis_db.r.lrange(summary_feed.key(uid, CID), 0, -1)
    final = store.user_conversations(client, uid).document(CID).get().to_dict()
    seen['final'] = {
        key: value
        for key, value in final.items()
        if key not in TIMES and key not in RANDOM_STAMPS and not isinstance(value, datetime)
    }
    return seen


@pytest.mark.asyncio
async def test_a_stream_request_follows_the_builder_pass_and_the_stored_row_is_the_baseline_row(db, monkeypatch):
    off = await run_account(db, 'synthetic-off-' + uuid4().hex, monkeypatch, BASELINE)
    on = await run_account(db, 'synthetic-on-' + uuid4().hex, monkeypatch, EXPERIMENT)

    # Baseline: the model call returns whole, nothing is written to Redis, and a stream request is refused
    # for as long as the pass holds the conversation's summary lease, stored text or not.
    assert off['streamed'] is False and off['feed'] == []
    assert off['while_writing'] == (409, 'summary_in_progress')
    assert off['after_text'] == (409, 'summary_in_progress')

    # Experiment: the request is held, gets each section as it is written, and ends with the stored summary.
    assert on['streamed'] is True
    assert on['while_writing_done_early'] is False
    status, frames = on['while_writing']
    assert status == 200
    assert frames[:2] == [
        'data: ' + SECTIONS[0].replace('\n', '__CRLF__') + '\n\n',
        'data: ' + SECTIONS[1].replace('\n', '__CRLF__') + '\n\n',
    ]
    assert len(frames) == 3 and done_structured(frames[2])['overview'] == STRUCTURED['overview']
    # With the text stored and the pass still running, a new request gets the same text again and done.
    status, frames = on['after_text']
    assert status == 200 and len(frames) == 3 and done_structured(frames[-1])['title'] == STRUCTURED['title']
    assert on['feed'][0].startswith('g:') and on['feed'][1:] == ['s:' + SECTIONS[0], 's:' + SECTIONS[1], 'e:stored']

    # In both accounts: the row shows done once the text is stored (fast_end_feedback), the pass still owes
    # its settle and still holds the lease, the pass ends the same way, and a request after it is served.
    for seen in (off, on):
        assert seen['state_after_text'] == ('done', True)
        assert seen['lease_held_after_text'] is True
        assert seen['outcome'] == 'done'
        status, frames = seen['after_pass']
        assert status == 200 and done_structured(frames[-1])['title'] == STRUCTURED['title']
    assert on['final'] == off['final']
    assert off['final']['tile_state'] == 'done' and off['final']['v3_process_pending'] is False


@pytest.mark.asyncio
async def test_a_conversation_nobody_ended_is_not_streamed_but_its_stored_summary_is_served(db, monkeypatch):
    """An automatic conversation keeps the whole model call and has no feed. Its stored text is still served
    while the pass runs its derived effects, where the baseline refuses."""
    off = await run_account(db, 'synthetic-auto-off-' + uuid4().hex, monkeypatch, BASELINE, user_ended=False)
    on = await run_account(db, 'synthetic-auto-on-' + uuid4().hex, monkeypatch, EXPERIMENT, user_ended=False)
    for seen in (off, on):
        assert seen['streamed'] is False and seen['feed'] == []
        assert seen['while_writing'] == (409, 'summary_in_progress')
        assert seen['state_after_text'] == ('done', True) and seen['lease_held_after_text'] is True
        assert seen['outcome'] == 'done'
    assert off['after_text'] == (409, 'summary_in_progress')
    status, frames = on['after_text']
    assert status == 200 and len(frames) == 1 and done_structured(frames[0])['title'] == STRUCTURED['title']
    assert on['final'] == off['final']
