# LIFECYCLE: permanent
"""Nothing about the display stream of an open live page shortens the recording or outlives its account.

The session around it is real apart from the network, the archive's storage and the phone; see
``tests/support/live_page_session.py``.
"""

import asyncio
import time

import pytest

from routers.listen import watched_stream as module
from tests.support.live_page_session import HIDDEN, VISIBLE, LivePageSession, ProviderConnection, frame
from utils.stt import soniox


@pytest.fixture
async def make(monkeypatch):
    monkeypatch.setattr(module, 'RETRY_SECONDS', 0.0)
    built = []

    def new(**options):
        built.append(LivePageSession(monkeypatch, **options))
        return built[-1]

    yield new
    for session in built:
        await session.finish()


def say_word(session, text='synthetic'):
    session.watched._words([{'text': text, 'start': 0.0, 'end': 0.5, 'speaker': 'SPEAKER_00'}])


def block(session):
    session.host.request.owner_persistence_blocked.set()


# --- the recording never waits for the display ---------------------------------------------------------------


@pytest.mark.parametrize('display', ['page hidden', 'fast reopen', 'slow reopen'])
async def test_a_server_restart_archives_every_frame_that_had_arrived(make, display):
    session = await make().start(visible=display != 'page hidden')
    if display == 'slow reopen':
        session.connect_released.clear()
    session.say(1, 2)
    assert await session.until(lambda: len(session.archived) == 2)
    await session.restart_drain()
    session.beat.set()
    await session.ended()
    assert session.archived == [frame(1), frame(2)]
    session.connect_released.set()
    assert await session.until(lambda: all(connection.closed for connection in session.connections))


async def test_a_provider_that_never_takes_the_settings_does_not_hold_the_recording(make, monkeypatch):
    monkeypatch.setattr(module, 'DIAL_TIMEOUT_SECONDS', 0.5)
    session = await make().start()

    def stuck():
        connection = ProviderConnection()
        connection.write_released.clear()
        return connection

    session.next_connection = stuck
    session.say(1, 2, 3)
    assert await session.until(lambda: len(session.archived) == 3)
    stuck_connection = session.connections[-1]
    session.next_connection = ProviderConnection
    assert await session.until(lambda: stuck_connection.closed)  # The wait is bounded, and the stream is given up.
    session.say(4)
    assert await session.until(
        lambda: session.connections[-1] is not stuck_connection and session.connections[-1].audio
    )
    assert len(session.archived) == 4 and not session.stopped


async def test_a_full_display_buffer_drops_the_oldest_audio_and_archives_all_of_it(make):
    session = await make().start()
    session.connect_released.clear()
    session.host.request.sample_rate = 160  # Eight seconds are sixteen of these frames.
    session.say(*range(1, 61))
    assert await session.until(lambda: len(session.archived) == 60)
    assert session.watched.pending_bytes <= 8 * 160 * 2
    session.connect_released.set()
    assert await session.until(lambda: not session.watched.pending and len(session.connections) == 2)
    await session.until(lambda: len(session.connections[-1].audio) >= 9)
    assert session.connections[-1].audio[0] == frame(1)  # Already handed to the reopening stream.
    assert session.connections[-1].audio[-1] == frame(60)
    assert len(session.connections[-1].audio) < 60


@pytest.mark.parametrize('broken', ['close', 'check'])
async def test_a_fault_in_the_display_stream_does_not_end_the_recording(make, monkeypatch, broken):
    session = await make().start(idle=False)
    attempts = []

    def fail(*args, **kwargs):
        attempts.append(1)
        raise OSError('synthetic')

    if broken == 'close':
        monkeypatch.setattr(module, 'abort_replay_socket', fail)
        module.observe_client_state(session.receiver, HIDDEN)
    else:
        monkeypatch.setattr(session.watched, '_meter', fail)
    assert await session.until(lambda: len(attempts) >= 2)  # A failed close is tried once more.
    session.say(1)
    assert await session.until(lambda: session.archived == [frame(1)])
    assert not session.stopped
    monkeypatch.undo()


@pytest.mark.parametrize('waiting', [False, True], ids=['as the connection comes up', 'during the reopen'])
async def test_a_cancelled_receiver_ends(make, waiting):
    session = await make(check_every=30).start()
    session.connect_released.clear()
    if not waiting:
        session.before_connect_returns = lambda: asyncio.get_running_loop().call_soon(session.receive.cancel)
    session.say(1)
    assert await session.until(session.connecting.is_set)
    if waiting:
        session.receive.cancel()
    else:
        session.connect_released.set()
    assert await session.until(session.receive.done)
    session.say(2)
    await session.ended()
    assert session.archived == [frame(1)] and session.host.state.active is False


# --- a blocked account -----------------------------------------------------------------------------------------


async def test_a_block_during_the_reopen_sends_no_audio(make):
    session = await make(check_every=30).start()
    session.connect_released.clear()
    session.say(1, 2)
    assert await session.until(session.connecting.is_set)
    socket = session.watched.socket
    block(session)
    # At once, with the connection still coming up and the once-a-second check far away.
    assert await session.until(lambda: session.watched.socket is None and socket._reopen_task.done())
    session.connect_released.set()
    session.say(3)
    assert await session.until(lambda: len(session.archived) == 3)
    assert await session.until(lambda: session.watched.pump is None and not session.watched.retiring)
    assert not any(connection.audio for connection in session.connections[1:])
    assert not session.watched.pending and not session.stopped


async def test_a_block_reaches_audio_that_waits_behind_a_slow_write(make):
    session = await make(check_every=30).start(idle=False)
    connection = session.connections[0]
    connection.write_released.clear()
    session.say(1, 2, 3)
    assert await session.until(lambda: len(session.archived) == 3 and not session.watched.pending)
    assert connection.audio == [frame(1)]
    # The write ends just before the block: only a check at the next write can stop what follows it.
    connection.write_released.set()
    block(session)
    assert await session.until(lambda: connection.closed)
    assert connection.audio == [frame(1)]


async def test_a_block_during_the_first_connect_sends_nothing(make, monkeypatch):
    session = make(check_every=30)
    session.connect_released.clear()
    start = asyncio.create_task(session.start(idle=False))
    assert await session.until(session.connecting.is_set)
    block(session)
    assert await session.until(session.watched.opening.done)  # Before the connection came up.
    session.connect_released.set()
    await asyncio.gather(start, return_exceptions=True)
    session.say(1)
    assert await session.until(lambda: session.archived == [frame(1)])
    assert session.watched.socket is None
    assert not any(connection.writing.is_set() for connection in session.connections)


async def test_a_block_as_the_first_connection_comes_up_sends_not_even_the_settings(make):
    session = make(check_every=30)
    session.before_connect_returns = lambda: block(session)
    await asyncio.gather(session.start(idle=False), return_exceptions=True)
    connection = session.connections[0]
    assert await session.until(lambda: connection.closed)
    assert not connection.writing.is_set() and session.watched.socket is None


async def test_a_stream_that_may_not_send_is_not_even_connected(make):
    session = make()
    with pytest.raises(soniox.SonioxSendRefused):
        await soniox._open_soniox({'sample_rate': 16000, 'api_key': 'synthetic'}, 'url', None, 0, lambda: False)
    assert not session.connecting.is_set()


@pytest.mark.parametrize('watching', [True, False], ids=['stopped at once', 'only the check at the write'])
async def test_a_block_reaches_a_line_that_waits_for_the_phones_writer(make, watching):
    session = await make(check_every=30).start(idle=False)
    session.say(1)
    assert await session.until(lambda: session.connections[0].audio)
    session.phone_write_released.clear()
    ping = asyncio.create_task(session.host.request.websocket.send_text('ping'))
    assert await session.until(lambda: session.to_phone[-1].get('text') == 'ping')
    say_word(session)
    await asyncio.sleep(0.01)  # The line is past the sender's own check and waits for the writer.
    assert not session.watched.sender.done()
    if watching:
        session.watched._words([{'text': 'more', 'start': 0.6, 'end': 0.9, 'speaker': 'SPEAKER_01'}])
        block(session)
        assert await session.until(session.watched.sender.done)  # Without waiting for the phone.
        assert not session.watched.dirty
        session.phone_write_released.set()
    else:
        session.watched.block_watch.cancel()
        block(session)
        session.phone_write_released.set()
    await ping
    assert await session.until(session.watched.sender.done)
    assert session.lines() == []


async def test_an_account_that_is_not_blocked_gets_its_line(make):
    session = await make().start(idle=False)
    session.say(1)
    assert await session.until(lambda: session.connections[0].audio)
    say_word(session)
    assert await session.until(lambda: session.lines() == ['synthetic'])
    assert 'omi.send_allowed' not in session.to_phone[-1]


# --- closing ----------------------------------------------------------------------------------------------------


async def test_an_interrupted_clean_up_still_closes_the_provider_connection(make, monkeypatch):
    session = await make().start(idle=False)
    session.say(1)
    connection = session.connections[0]
    assert await session.until(lambda: connection.audio)
    abort, entered, go_on = module.abort_replay_socket, asyncio.Event(), asyncio.Event()

    async def slow(socket, timeout):
        entered.set()
        await go_on.wait()
        await abort(socket, timeout=timeout)

    monkeypatch.setattr(module, 'abort_replay_socket', slow)
    module.observe_client_state(session.receiver, HIDDEN)
    await asyncio.wait_for(entered.wait(), 20)
    session.hang_up()
    await session.ended()
    assert not connection.closed and session.watched.retiring  # Still owned after the session has gone.
    go_on.set()
    assert await session.until(lambda: connection.closed)
    assert await session.until(lambda: not session.watched.retiring)


async def test_closing_the_stream_ourselves_never_uses_up_its_retries(make):
    session = await make().start()
    for number in range(module.MAX_FAILURES + 1):
        session.connecting.clear()
        session.connect_released.clear()
        session.say(number + 1)
        assert await session.until(session.connecting.is_set)
        session.watched.reported_at -= module.STALE_REPORT_SECONDS + 1
        assert await session.until(lambda: session.watched.socket is None and not session.watched.retiring)
        assert session.watched.failures == 0
        session.connect_released.set()
        module.observe_client_state(session.receiver, VISIBLE)
        assert await session.until(lambda: session.watched.socket is not None)
        await session.go_idle()
    assert len(session.archived) == module.MAX_FAILURES + 1


async def test_a_new_stream_does_not_wait_for_the_send_of_the_old_one(make, monkeypatch):
    session = await make().start(idle=False)
    stuck = asyncio.Event()
    send = session.watched._send

    async def held(socket, pcm, captured_at):
        if socket is first:
            await stuck.wait()
        return await send(socket, pcm, captured_at)

    first = session.watched.socket
    monkeypatch.setattr(session.watched, '_send', held)
    session.say(1)
    assert await session.until(lambda: session.watched.pump is not None)
    module.observe_client_state(session.receiver, HIDDEN)
    module.observe_client_state(session.receiver, VISIBLE)
    session.say(2)
    assert await session.until(lambda: len(session.connections) == 2 and session.connections[1].audio == [frame(2)])
    stuck.set()


async def test_a_reopen_the_provider_refuses_does_use_up_a_retry(make):
    session = await make().start()

    def refuse():
        raise OSError('synthetic refusal')

    session.before_connect_returns = refuse
    session.say(1)
    assert await session.until(lambda: session.watched.failures == 1)
    assert session.archived == [frame(1)]


async def test_a_reopen_cancelled_by_someone_else_is_a_failure_and_keeps_its_audio(make, monkeypatch):
    monkeypatch.setattr(module, 'RETRY_SECONDS', 60.0)  # No new stream takes the audio before it is looked at.
    session = await make().start()
    session.connect_released.clear()
    session.say(1, 2)
    assert await session.until(session.connecting.is_set)
    session.watched.socket._reopen_task.cancel()
    assert await session.until(lambda: session.watched.failures == 1)
    assert [pcm for pcm, _ in session.watched.pending] == [frame(1), frame(2)]


async def test_cancelling_the_send_task_itself_ends_it_and_is_no_failure(make):
    session = await make(check_every=30).start()
    session.connect_released.clear()
    session.say(1)
    assert await session.until(session.connecting.is_set)
    pump = session.watched.pump
    pump.cancel()
    assert await session.until(pump.done)
    assert pump.cancelled() and session.watched.failures == 0


async def test_a_provider_found_dead_leaves_the_held_audio_to_the_next_stream(make):
    session = await make(check_every=30).start(idle=False)
    session.watched.socket._dead = True
    session.say(1)
    assert await session.until(lambda: session.watched.failures == 1)
    session.say(2)
    assert await session.until(lambda: len(session.connections) == 2 and len(session.connections[1].audio) == 2)
    assert session.connections[1].audio == [frame(1), frame(2)]


async def test_a_connect_that_fails_after_the_page_was_closed_is_no_failure(make):
    session = await make().start(visible=False)
    session.connect_released.clear()

    def refuse():
        raise OSError('synthetic refusal')

    session.before_connect_returns = refuse
    module.observe_client_state(session.receiver, VISIBLE)
    assert await session.until(session.connecting.is_set)
    module.observe_client_state(session.receiver, HIDDEN)
    session.connect_released.set()
    await session.watched.opening
    assert session.watched.failures == 0


async def test_a_refused_write_closes_the_stream_without_blaming_the_provider(make):
    session = await make(check_every=30).start(idle=False)
    transport = session.watched.socket._transport
    transport.may_send = lambda: False
    session.say(1)
    assert await session.until(transport._send_task.done)
    assert transport._closed and not transport._dead and session.connections[0].audio == []


async def test_a_page_closed_while_the_conversation_is_looked_up_opens_nothing(make, monkeypatch):
    session = await make().start(visible=False)
    looking, found = asyncio.Event(), asyncio.Event()

    async def origin(conversation_id):
        looking.set()
        await found.wait()

    monkeypatch.setattr(session.watched, '_conversation_origin', origin)
    module.observe_client_state(session.receiver, VISIBLE)
    await asyncio.wait_for(looking.wait(), 20)
    module.observe_client_state(session.receiver, HIDDEN)
    found.set()
    await session.watched.opening
    assert session.connections == []


async def test_words_that_arrive_once_the_page_report_is_too_old_are_dropped(make):
    session = await make(check_every=30).start(idle=False)
    session.say(1)
    assert await session.until(lambda: session.connections[0].audio)
    deliver = session.watched.socket._callback
    session.watched.reported_at -= module.STALE_REPORT_SECONDS + 1
    deliver([{'text': 'late', 'start': 0.0, 'end': 0.5, 'speaker': 'SPEAKER_00'}])
    await asyncio.sleep(0.01)
    assert session.watched.sender is None and session.lines() == []
    session.watched.reported_at = time.monotonic()
    deliver([{'text': 'in time', 'start': 0.0, 'end': 0.5, 'speaker': 'SPEAKER_00'}])
    assert await session.until(lambda: session.lines() == ['in time'])
