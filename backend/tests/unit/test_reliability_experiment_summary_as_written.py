"""Experiment ``summary_as_written``: the summary a builder task is writing reaches an open stream request.

Off (the default) the builder's notes call returns whole, nothing is written to Redis and a stream request
that meets the builder's lease is refused with 409, which the ordinary v3 suites assert. On, the pass of a
conversation its user ended streams its sections to a feed, and the stream route follows that feed: the
sections as they are generated, then the ordinary ``done`` frame once the summary is stored.
"""

import asyncio
import base64
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import fakeredis
import pytest
from fastapi import HTTPException

from config import reliability_experiments
from database import conversations_v3_processing as writers
from database import redis_db
from utils.conversations import lifecycle, process_conversation as process
from utils.conversations.v3 import metrics, models, policy, service, summary, summary_feed, summary_wake

EXPERIMENT = 'summary_as_written'
AT = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
FRAMES = summary._FRAMES  # pyright: ignore[reportPrivateUsage]


def row(**extra):
    return {
        'id': 'w',
        'v3_derived': True,
        'manual_end': True,
        'kind': 'conversation',
        'created_at': AT,
        'started_at': AT,
        'finished_at': AT,
        'structured': {},
        'transcript_segments': [{'text': 'word ' * 400, 'start': 0, 'end': 10, 'is_user': False}],
        **extra,
    }


@pytest.fixture
def redis(monkeypatch):
    """One fake Redis server behind the pass's blocking client and the route's async client."""
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    server = fakeredis.FakeServer()
    blocking = fakeredis.FakeRedis(server=server, decode_responses=True)
    aio = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)

    async def get_async():
        return aio

    monkeypatch.setattr(redis_db, 'r', blocking)
    monkeypatch.setattr(redis_db, 'get_async_redis_client', get_async)
    return blocking


@pytest.fixture(autouse=True)
def quick_beat(monkeypatch):
    # A follower with nothing new waits one beat for a wake; the tests keep that to a few milliseconds.
    monkeypatch.setattr(summary_feed, 'BEAT_SECONDS', 0.01)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)


@pytest.fixture
def off(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)


def entries(redis, cid='w', uid='u'):
    return redis.lrange(summary_feed.key(uid, cid), 0, -1)


def decoded(frame):
    assert frame.startswith('done: ')
    return json.loads(base64.b64decode(frame[len('done: ') :].strip()))


async def collect(generator, limit=200):
    frames = []
    async for frame in generator:
        frames.append(frame)
        assert len(frames) < limit
    return frames


def content(frames):
    """Frames without the heartbeats a follower sends while nothing new is generated."""
    return [frame for frame in frames if not frame.startswith(':')]


def test_registered():
    assert EXPERIMENT in reliability_experiments.EXPERIMENTS
    assert reliability_experiments.SUMMARY_AS_WRITTEN_FLAG_KEY == EXPERIMENT


# --- The builder's side: which pass has a feed, and what it writes ---


def test_off_no_pass_has_a_feed_and_nothing_is_written(off, redis):
    with summary_feed.open('u', row(), 'token') as feed:
        assert feed is None
    assert redis.keys('*') == []


@pytest.mark.parametrize(
    'change',
    [{'manual_end': False}, {'kind': 'media'}, {'backfilled': True}, {'v3_derived': False}],
)
def test_on_only_a_conversation_its_user_ended_has_a_feed(on, redis, change):
    with summary_feed.open('u', row(**change), 'token') as feed:
        assert feed is None
    assert redis.keys('*') == []


def test_on_a_pass_writes_its_begin_before_anything_else_and_its_end_when_it_leaves(on, redis):
    with summary_feed.open('u', row(), 'token') as feed:
        assert entries(redis) == ['g:token']
        feed.emit('## One\n\nfirst')
        feed.emit('## Two\n\nsecond')
        feed.stored()
        feed.emit('## Late\n\nafter the stored write')
        assert entries(redis) == ['g:token', 's:## One\n\nfirst', 's:## Two\n\nsecond', 'e:stored']
    assert entries(redis)[-1] == 'e:stored'
    assert 0 < redis.ttl(summary_feed.key('u', 'w')) <= summary_feed.FEED_SECONDS


def test_on_a_pass_that_stored_nothing_says_so(on, redis):
    with pytest.raises(RuntimeError):
        with summary_feed.open('u', row(), 'token') as feed:
            feed.emit('## One\n\nfirst')
            raise RuntimeError('model failed')
    assert entries(redis) == ['g:token', 's:## One\n\nfirst', 'e:failed']


def test_on_a_native_manual_row_keeps_its_text_until_it_is_stored(on, redis):
    with summary_feed.open('u', row(**{policy.NATIVE_MANUAL_BINDING: {'recording_id': 'r'}}), 'token') as feed:
        assert feed is not None and feed.sections_wanted is False


def test_a_redis_fault_never_reaches_the_pass(on, monkeypatch):
    class Broken:
        def __getattr__(self, name):
            raise ConnectionError('redis down')

    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    monkeypatch.setattr(redis_db, 'r', Broken())
    with summary_feed.open('u', row(), 'token') as feed:
        feed.emit('## One\n\nfirst')
        feed.stored()


def test_one_redis_fault_silences_the_rest_of_the_pass(on, monkeypatch):
    calls = []

    class Slow:
        def llen(self, name):
            return 0

        def pipeline(self):
            calls.append('pipeline')
            raise TimeoutError('redis slow')

    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    monkeypatch.setattr(redis_db, 'r', Slow())
    with summary_feed.open('u', row(), 'token') as feed:
        feed.emit('## One\n\nfirst')
        feed.emit('## Two\n\nsecond')
        feed.stored()
    assert calls == ['pipeline']


@pytest.mark.parametrize('change', [{'deleted': True}, {'is_locked': True}])
def test_on_a_deleted_or_locked_row_has_no_feed(on, redis, change):
    with summary_feed.open('u', row(**change), 'token') as feed:
        assert feed is None
    assert redis.keys('*') == []


def test_a_long_lived_feed_starts_a_fresh_list(on, redis):
    redis.rpush(summary_feed.key('u', 'w'), *['s:old'] * (summary_feed.FEED_MAX_ENTRIES + 1))
    with summary_feed.open('u', row(), 'token'):
        assert entries(redis) == ['g:token']


@pytest.fixture
def passes(monkeypatch):
    """Run service._process with the notes call stubbed; record how the notes mode was entered."""
    seen = SimpleNamespace(modes=[], order=[])
    monkeypatch.setattr(writers, 'begin_processing', lambda *a, **kw: True)
    monkeypatch.setattr(writers, 'settle_processing', lambda *a, **kw: seen.order.append('settled'))
    monkeypatch.setattr(lifecycle, 'complete', lambda *a: pytest.fail('skipped notes'))
    monkeypatch.setattr(summary_wake, 'publish', lambda *a: None)
    real_mode = models.notes_mode

    def notes_mode(uid, **kw):
        seen.modes.append(kw)
        return real_mode(uid, **kw)

    def notes(uid, language, conversation, **kw):
        emit = seen.modes[-1].get('emit')
        if emit is not None:
            emit('## One\n\nfirst')
            emit('## Two\n\nsecond')
        seen.order.append('summary stored')
        kw['persistence_observer'](True)
        seen.order.append('derived effects')
        return SimpleNamespace(status='completed', structured=SimpleNamespace(title='T'))

    monkeypatch.setattr(models, 'notes_mode', notes_mode)
    monkeypatch.setattr(process, 'process_conversation', notes)
    return seen


def test_off_the_pass_calls_the_model_as_before(off, redis, passes):
    service._process('u', row(), 'token')  # pyright: ignore[reportPrivateUsage]
    assert passes.modes == [{'backfilled': False, 'background_lease': None}]
    assert passes.order == ['summary stored', 'derived effects', 'settled']
    assert redis.keys('*') == []


def test_on_the_pass_streams_its_sections_and_marks_the_stored_write(on, redis, passes):
    service._process('u', row(), 'token')  # pyright: ignore[reportPrivateUsage]
    assert set(passes.modes[0]) == {'backfilled', 'background_lease', 'emit'}
    assert passes.order == ['summary stored', 'derived effects', 'settled']
    assert entries(redis) == ['g:token', 's:## One\n\nfirst', 's:## Two\n\nsecond', 'e:stored']


def test_on_an_automatic_conversation_keeps_the_whole_model_call(on, redis, passes):
    service._process('u', row(manual_end=False), 'token')  # pyright: ignore[reportPrivateUsage]
    assert 'emit' not in passes.modes[0]
    assert redis.keys('*') == []


def test_on_a_pass_that_fails_ends_its_feed(on, redis, passes, monkeypatch):
    def failing(uid, language, conversation, **kw):
        passes.modes[-1]['emit']('## One\n\nfirst')
        raise RuntimeError('model failed')

    monkeypatch.setattr(process, 'process_conversation', failing)
    with pytest.raises(RuntimeError, match='model failed'):
        service._process('u', row(), 'token')  # pyright: ignore[reportPrivateUsage]
    assert entries(redis) == ['g:token', 's:## One\n\nfirst', 'e:failed']


# --- The route's side: what a stream request gets in place of 409 ---


def writing(**extra):
    return {**{'id': 'w', 'v3_derived': True, 'tile_state': 'writing', 'status': 'processing'}, **extra}


def stored_row(**extra):
    return writing(
        **{
            'status': 'completed',
            'v3_process_pending': True,
            'summary_output_present': True,
            'structured': {'title': 'T', 'overview': 'O'},
            **extra,
        }
    )


class Reader:
    def __init__(self, *rows):
        self.rows, self.reads = list(rows), 0

    async def __call__(self):
        self.reads += 1
        current = self.rows[0] if len(self.rows) == 1 else self.rows.pop(0)
        if isinstance(current, Exception):
            raise current
        return dict(current)


@pytest.mark.parametrize(
    'state, expected',
    [
        (writing(v3_process_pending=True), False),
        (writing(v3_process_pending=True, summary_output_present=True), False),  # a rewrite: the old text
        (stored_row(), True),
        (stored_row(v3_process_pending=False), False),
        (stored_row(v3_derived=False), False),
    ],
)
def test_text_stored_is_the_stored_write_of_the_pass_in_flight(state, expected):
    assert summary_feed.text_stored(state) is expected


@pytest.mark.asyncio
async def test_nothing_to_follow_leaves_the_refusal_in_place(redis):
    assert await summary_feed.following('u', writing(v3_process_pending=True), Reader(writing()), FRAMES) is None
    assert await summary_feed.following('u', {'id': 'w'}, Reader(writing()), FRAMES) is None


@pytest.mark.asyncio
async def test_a_summary_already_stored_answers_done_at_once_without_a_feed(redis):
    reader = Reader(stored_row())
    frames = await collect(await summary_feed.following('u', stored_row(), reader, FRAMES))
    assert len(frames) == 1 and decoded(frames[0])['structured'] == {'title': 'T', 'overview': 'O'}
    assert reader.reads == 0


@pytest.mark.asyncio
async def test_a_follower_gets_the_sections_as_they_are_written_then_done(on, redis):
    reader = Reader(stored_row())
    with summary_feed.open('u', row(), 'token') as feed:
        feed.emit('## One\n\nfirst')
        follower = await summary_feed.following('u', writing(v3_process_pending=True), reader, FRAMES)
        got = []
        received = asyncio.Queue()

        async def follow():
            async for frame in follower:
                got.append(frame)
                if frame.startswith('data: '):
                    received.put_nowait(frame)

        task = asyncio.create_task(follow())
        await asyncio.wait_for(received.get(), 2)
        assert content(got) == ['data: ## One__CRLF____CRLF__first\n\n']
        feed.emit('## Two\n\nsecond')
        await asyncio.wait_for(received.get(), 2)
        assert content(got)[1:] == ['data: ## Two__CRLF____CRLF__second\n\n']
        assert reader.reads == 0
        feed.stored()
        await asyncio.wait_for(task, 2)
    assert decoded(got[-1])['structured'] == {'title': 'T', 'overview': 'O'}
    assert reader.reads == 1
    assert len(content(got)) == 3


@pytest.mark.asyncio
async def test_a_late_follower_reads_what_was_written_before_it_came(on, redis):
    with summary_feed.open('u', row(), 'token') as feed:
        feed.emit('## One\n\nfirst')
        feed.emit('## Two\n\nsecond')
        feed.stored()
    frames = content(await collect(await summary_feed.following('u', writing(), Reader(stored_row()), FRAMES)))
    assert [frame[:12] for frame in frames] == ['data: ## One', 'data: ## Two', 'done: eyJzdH']


@pytest.mark.asyncio
async def test_a_follower_starts_at_the_newest_pass(on, redis):
    with summary_feed.open('u', row(), 'first') as feed:
        feed.emit('## Old\n\nreplaced')
        feed.stored()
    with summary_feed.open('u', row(), 'second') as feed:
        feed.emit('## New\n\nrewrite')
        feed.stored()
    frames = content(await collect(await summary_feed.following('u', writing(), Reader(stored_row()), FRAMES)))
    assert [frame[:12] for frame in frames] == ['data: ## New', 'done: eyJzdH']


@pytest.mark.asyncio
async def test_identical_sections_are_each_delivered_once(on, redis):
    with summary_feed.open('u', row(), 'token') as feed:
        feed.emit('## One\n\nfirst')
        feed.emit('## One\n\nfirst')
        feed.stored()
    frames = content(await collect(await summary_feed.following('u', writing(), Reader(stored_row()), FRAMES)))
    assert len(frames) == 3 and frames[0] == frames[1] and frames[2].startswith('done: ')


@pytest.mark.asyncio
async def test_a_failed_pass_keeps_the_follower_for_the_next_one_without_its_text(on, redis):
    reader = Reader(writing(v3_process_pending=True), stored_row())
    with pytest.raises(RuntimeError):
        with summary_feed.open('u', row(), 'first') as feed:
            feed.emit('## One\n\nfirst')
            raise RuntimeError('model failed')
    follower = await summary_feed.following('u', writing(v3_process_pending=True), reader, FRAMES)
    got = []
    first = asyncio.Event()

    async def follow():
        async for frame in follower:
            got.append(frame)
            if frame.startswith('data: '):
                first.set()

    task = asyncio.create_task(follow())
    await asyncio.wait_for(first.wait(), 2)
    assert content(got) == ['data: ## One__CRLF____CRLF__first\n\n'] and not task.done()
    with summary_feed.open('u', row(), 'second') as feed:
        feed.emit('## Other\n\nsecond pass')
        feed.stored()
    await asyncio.wait_for(task, 2)
    assert [frame[:12] for frame in content(got)] == ['data: ## One', 'done: eyJzdH']


@pytest.mark.asyncio
async def test_a_failed_pass_on_a_row_that_owes_nothing_more_ends_the_stream(on, redis):
    with pytest.raises(RuntimeError):
        with summary_feed.open('u', row(), 'token'):
            raise RuntimeError('failed for good')
    settled = writing(tile_state='failed', v3_process_pending=False)
    frames = content(await collect(await summary_feed.following('u', writing(), Reader(settled), FRAMES)))
    assert len(frames) == 1 and frames[0].startswith('done: ')


@pytest.mark.asyncio
@pytest.mark.slow
async def test_a_follower_rereads_the_row_when_the_feed_loses_its_end(on, redis, monkeypatch):
    redis.rpush(summary_feed.key('u', 'w'), 'g:token', 's:## One\n\nfirst')
    reader = Reader(stored_row())
    follower = summary_feed._follow(  # pyright: ignore[reportPrivateUsage]
        'u', 'w', await redis_db.get_async_redis_client(), reader, FRAMES, seconds=5, recheck=0.05
    )
    frames = content(await collect(follower))
    assert [frame[:12] for frame in frames] == ['data: ## One', 'done: eyJzdH']


@pytest.mark.asyncio
@pytest.mark.slow
async def test_a_follow_that_runs_out_tells_the_client_to_poll(on, redis):
    redis.rpush(summary_feed.key('u', 'w'), 'g:token')
    reader = Reader(writing(v3_process_pending=True))
    follower = summary_feed._follow(  # pyright: ignore[reportPrivateUsage]
        'u', 'w', await redis_db.get_async_redis_client(), reader, FRAMES, seconds=0.05, recheck=60
    )
    frames = content(await collect(follower))
    # The frame the app reads as "another writer holds the summary": it polls and keeps what it has shown.
    assert frames == ['error: {"detail":"summary_in_progress"}\n\n']


@pytest.mark.asyncio
async def test_a_row_that_can_no_longer_be_read_ends_the_stream(on, redis):
    with summary_feed.open('u', row(), 'token') as feed:
        feed.stored()
    reader = Reader(HTTPException(404, 'Conversation not found'))
    frames = content(await collect(await summary_feed.following('u', writing(), reader, FRAMES)))
    assert frames == ['error: {"detail":"Summary unavailable; poll conversation detail"}\n\n']


@pytest.mark.asyncio
@pytest.mark.slow
async def test_a_follower_sends_heartbeats_while_nothing_is_generated(on, redis, monkeypatch):
    redis.rpush(summary_feed.key('u', 'w'), 'g:token')
    reader = Reader(writing(v3_process_pending=True))
    follower = summary_feed._follow(  # pyright: ignore[reportPrivateUsage]
        'u', 'w', await redis_db.get_async_redis_client(), reader, FRAMES, seconds=0.06, recheck=60
    )
    frames = await collect(follower)
    assert ': heartbeat\n\n' in frames


@pytest.mark.asyncio
async def test_follows_are_counted_by_how_they_ended(on, redis):
    with summary_feed.open('u', row(), 'token') as feed:
        feed.emit('## One\n\nfirst')
        feed.stored()
    counter = metrics.SUMMARY_FOLLOWS.labels('stored')
    before = counter._value.get()
    await collect(await summary_feed.following('u', writing(), Reader(stored_row()), FRAMES))
    assert counter._value.get() == before + 1


# --- The stream route: 409 stands unless there is a writer to follow ---


def conflict():
    return HTTPException(409, 'summary_in_progress')


@pytest.mark.asyncio
async def test_off_the_refusal_stands(off, redis, monkeypatch):
    redis.rpush(summary_feed.key('u', 'w'), 'g:token', 'e:stored')
    assert await summary.follow_writer('u', writing(), conflict(), lambda uid, cid: stored_row()) is None


@pytest.mark.asyncio
async def test_on_another_refusal_is_not_followed(on, redis):
    for refused in (HTTPException(404, 'live_recap_unavailable'), HTTPException(409, 'other')):
        assert await summary.follow_writer('u', writing(), refused, lambda uid, cid: stored_row()) is None


@pytest.mark.asyncio
async def test_on_the_route_follows_the_writer_instead_of_refusing(on, redis, monkeypatch):
    from routers import conversations

    with summary_feed.open('u', row(), 'token') as feed:
        feed.emit('## One\n\nfirst')
        feed.stored()

    async def run(_executor, fn, *args):
        return fn(*args)

    async def refuse(*a, **kw):
        raise conflict()

    reads = []

    def read(uid, cid, **kw):
        reads.append((uid, cid))
        return writing(v3_process_pending=True) if len(reads) == 1 else stored_row()

    monkeypatch.setattr(conversations, 'run_blocking', run)
    monkeypatch.setattr(summary, 'run_blocking', run)
    monkeypatch.setattr(summary.leases, 'require_current', lambda *args: None)
    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', read)
    monkeypatch.setattr(conversations, 'require_generated_compute', lambda *a, **kw: None)
    monkeypatch.setattr(conversations.v3_summary, 'prepare', refuse)
    monkeypatch.setattr(conversations.v3_summary, 'needs_open_reconcile', lambda row: False)
    response = await conversations.conversation_summary_stream('w', 'u', SimpleNamespace(headers={}))
    assert response.media_type == 'text/event-stream'
    frames = content([frame async for frame in response.body_iterator])
    assert [frame[:12] for frame in frames] == ['data: ## One', 'done: eyJzdH']
    assert reads == [('u', 'w'), ('u', 'w')]


@pytest.mark.asyncio
async def test_off_the_route_refuses_as_before(off, redis, monkeypatch):
    from routers import conversations

    redis.rpush(summary_feed.key('u', 'w'), 'g:token', 'e:stored')

    async def run(_executor, fn, *args):
        return fn(*args)

    async def refuse(*a, **kw):
        raise conflict()

    monkeypatch.setattr(conversations, 'run_blocking', run)
    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', lambda uid, cid, **kw: writing())
    monkeypatch.setattr(conversations, 'require_generated_compute', lambda *a, **kw: None)
    monkeypatch.setattr(conversations.v3_summary, 'prepare', refuse)
    monkeypatch.setattr(conversations.v3_summary, 'needs_open_reconcile', lambda row: False)
    with pytest.raises(HTTPException) as refused:
        await conversations.conversation_summary_stream('w', 'u', SimpleNamespace(headers={}))
    assert refused.value.status_code == 409 and refused.value.detail == 'summary_in_progress'


@pytest.mark.asyncio
@pytest.mark.parametrize('transient', [False, True])
async def test_unverified_generation_cannot_publish_stale_text(on, redis, monkeypatch, transient):
    from google.api_core.exceptions import ServiceUnavailable

    redis.rpush(summary_feed.key('u', 'w'), 'g:old', 's:obsolete', 'e:stored')

    def lost(*args):
        if transient:
            raise ServiceUnavailable('simulated outage')
        raise summary.Conflict('lease_lost')

    monkeypatch.setattr(summary.leases, 'require_current', lost)
    assert (
        await summary.follow_writer('u', writing(v3_process_pending=True), conflict(), lambda *a: stored_row()) is None
    )


@pytest.mark.asyncio
async def test_transient_database_error_remains_retryable(on, redis):
    with summary_feed.open('u', row(), 'token') as feed:
        feed.stored()
    errors = metrics.SUMMARY_FOLLOWS.labels('stream_error')
    before = errors._value.get()
    stream = await summary_feed.following('u', writing(), Reader(RuntimeError('transient')), FRAMES)
    with pytest.raises(RuntimeError, match='transient'):
        await collect(stream)
    assert errors._value.get() == before + 1


@pytest.mark.asyncio
async def test_feed_open_outage_is_counted_as_a_fallback(monkeypatch):
    async def offline():
        raise ConnectionError('synthetic outage')

    monkeypatch.setattr(redis_db, 'get_async_redis_client', offline)
    errors = metrics.SUMMARY_FOLLOWS.labels('redis_error_at_open')
    before = errors._value.get()
    assert await summary_feed.following('u', writing(v3_process_pending=True), Reader(stored_row()), FRAMES) is None
    assert errors._value.get() == before + 1
