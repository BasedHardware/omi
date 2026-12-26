"""A returning phone waits for its old connection instead of being refused (SCA-9435)."""

import asyncio
from copy import deepcopy
from datetime import timedelta
import time
from types import SimpleNamespace

import pytest
from fastapi import WebSocketException
from starlette.websockets import WebSocket, WebSocketState

from config import listen_producer_wait as config
from config import listen_reconnect
from database import listen_batch_reconnect as reconnect
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from routers.listen import producer_wait
from routers.listen.receiver import ListenReceiver
from routers.listen.runtime import ListenSessionRuntime
from tests.unit.test_conversation_quiet_finalization import store, NOW, ROW  # noqa: F401
from tests.unit.test_listen_audio_timeline_stack import CONV1, T0, _Stack
from tests.unit.test_listen_batch_reconnect_grace import batch, claim, controller_for, disconnect  # noqa: F401
from utils.observability.listen_producer_wait import WAIT_TOTAL

PRODUCER = listen_reconnect.FIELD


class Phone:
    """The ASGI side of one accepted socket."""

    def __init__(self, agent='Dart/3.12 (dart:io)'):
        self.sent, self.refuse_sends = [], False
        self._queue = asyncio.Queue()
        self.websocket = WebSocket(
            {'type': 'websocket', 'headers': [(b'user-agent', agent.encode())]}, self._queue.get, self._send
        )
        self.websocket.client_state = self.websocket.application_state = WebSocketState.CONNECTED

    async def _send(self, message):
        if self.refuse_sends:
            raise OSError('gone')
        self.sent.append(message)

    def speaks(self, data):
        self._queue.put_nowait({'type': 'websocket.receive', 'bytes': data})

    def leaves(self):
        self.refuse_sends = True
        self._queue.put_nowait({'type': 'websocket.disconnect', 'code': 1006})


class Time:
    """Seconds since NOW, passing only in the wait's pauses. The phone returns at 10; the old sound ended at 1."""

    def __init__(self, **_):
        self.now, self.then = 10.0, {}

    @property
    def time(self):
        return NOW + timedelta(seconds=self.now)

    def at(self, second, action):
        self.then[second] = action
        return self

    async def pause(self, early, seconds):
        until = self.now + max(0, seconds)
        for second in sorted(self.then):
            if second <= until:
                self.now = max(self.now, second)
                result = self.then.pop(second)()
                if asyncio.iscoroutine(result):
                    await result
        self.now = max(self.now, until)
        await asyncio.sleep(0)
        await asyncio.sleep(0)


@pytest.fixture(autouse=True)
def nothing_held(monkeypatch):
    monkeypatch.setattr(producer_wait, '_total_bytes', 0)


@pytest.fixture
def clock(monkeypatch):
    clock = Time()
    real = producer_wait.wait_for_recording
    monkeypatch.setattr(
        producer_wait,
        'wait_for_recording',
        lambda host, claim: real(host, claim, clock=lambda: clock.now, pause=clock.pause),
    )
    monkeypatch.setattr(producer_wait, 'is_draining', lambda: False)
    return clock


def returning(db, clock, token='new', phone=None, version='1.0.612+1789'):
    """A phone's new connection, still being set up."""
    controller = controller_for(db, token)
    controller.host.request.websocket = (phone or Phone()).websocket
    controller.host._receive_scheduled = False
    controller.host.opened_at = clock.time.timestamp()
    controller.host.client_device_context.app_version = version
    controller.clock = lambda: clock.time
    return controller


def holder(db, clock, token='old', left_at=0.0, agent='Dart/3.12 (dart:io)'):
    """The old connection. Its phone sent the last packet at ``left_at``, or still sends if that is None."""
    controller = controller_for(db, token)
    controller.clock = lambda: clock.time
    controller.host.request.websocket = Phone(agent).websocket
    controller.host.receiver.silence = lambda: 0.0 if left_at is None else clock.now - left_at

    async def wait(seconds):
        clock.now += seconds
        return False

    controller.host.wait = wait
    controller.host.state = SimpleNamespace(active=True, close_code=None, last_audio_received_time=None)
    return controller


async def look(controller, db):
    """The holder's five-second check."""
    plan = await controller._lifecycle_plan('old', deepcopy(db.rows[ROW]))
    return await controller._lifecycle_act('old', plan) if plan.action == 'answer' else True


def ended(outcome):
    return WAIT_TOTAL.labels(outcome=outcome)._value.get()


async def refused(controller, db):
    with pytest.raises(WebSocketException) as error:
        await controller._claim_batch_producer('old', deepcopy(db.rows[ROW]))
    assert error.value.code == 1013


@pytest.mark.asyncio
async def test_the_phone_gets_its_recording_once_the_old_connection_releases(batch, clock):
    assert claim(batch, 'old') == 'claimed'
    clock.at(13, lambda: release(batch, clock))
    before = ended('claimed')
    controller = returning(batch, clock)
    assert await controller._claim_batch_producer('old', deepcopy(batch.rows[ROW]))
    assert batch.rows[ROW][PRODUCER]['token'] == 'new' and clock.now == 13.5
    assert ended('claimed') == before + 1 and producer_wait._waiting == 0


@pytest.mark.asyncio
async def test_a_silent_holder_is_asked_and_lets_go(batch, clock):
    assert claim(batch, 'old') == 'claimed'
    old = holder(batch, clock)

    async def checks():
        assert not await look(old, batch)
        assert batch.rows[ROW][PRODUCER]['handover']['answer'] == 'closing'
        assert batch.rows[ROW][PRODUCER]['token'] == 'old'

    # Its last sound takes until second 23 to store; only then does it release.
    clock.at(15, checks).at(23, lambda: release(batch, clock))
    assert await returning(batch, clock)._claim_batch_producer('old', deepcopy(batch.rows[ROW]))
    assert not old.host.state.active and old.host.state.close_code == 1013
    assert clock.now == 23


@pytest.mark.asyncio
async def test_a_phone_that_came_straight_back_is_not_refused_as_still_talking(batch, clock):
    """Its last packet reached the old connection just before it returned, so that one is not silent for long yet."""
    assert claim(batch, 'old') == 'claimed'
    old = holder(batch, clock, left_at=9.9)

    async def checks():
        assert not await look(old, batch)
        assert clock.now == pytest.approx(14.9)
        release(batch, clock, 9.9)

    clock.at(11, checks)
    assert await returning(batch, clock)._claim_batch_producer('old', deepcopy(batch.rows[ROW]))
    assert batch.rows[ROW][PRODUCER]['token'] == 'new' and not old.host.state.active


@pytest.mark.asyncio
async def test_a_holder_that_still_receives_sound_keeps_the_recording(batch, clock):
    assert claim(batch, 'old') == 'claimed'
    old = holder(batch, clock, left_at=None)
    clock.at(11.5, lambda: look(old, batch))
    await refused(returning(batch, clock), batch)
    assert old.host.state.active and batch.rows[ROW][PRODUCER]['token'] == 'old' and clock.now == 16.5
    # The answer describes that moment: a later connection asks again.
    clock.now = 30.0
    clock.at(31, lambda: release(batch, clock))
    assert await returning(batch, clock, 'third')._claim_batch_producer('old', deepcopy(batch.rows[ROW]))


@pytest.mark.asyncio
@pytest.mark.parametrize('left_at', [0.0, 9.9])
async def test_androids_background_socket_never_lets_go(batch, clock, left_at):
    """Closing it would cut both connections, and it keeps no copy of what arrives as it closes."""
    assert claim(batch, 'old') == 'claimed'
    lease = batch.rows[ROW][PRODUCER]['lease_expires_at']
    old = holder(batch, clock, left_at=left_at, agent='okhttp/4.12.0')

    async def checks():
        assert await look(old, batch)
        assert clock.now == 11  # answered without watching for silence first

    clock.at(11, checks)
    before = ended('in_use')
    await refused(returning(batch, clock), batch)
    state = batch.rows[ROW][PRODUCER]
    assert ended('in_use') == before + 1 and state['handover']['answer'] == 'in_use'
    assert old.host.state.active and old.host.state.close_code is None
    assert state['token'] == 'old' and state['phase'] == 'active' and state['lease_expires_at'] == lease


@pytest.mark.asyncio
async def test_sound_that_arrives_while_the_holder_answers_takes_the_answer_back(batch, clock):
    assert claim(batch, 'old') == 'claimed'
    old = holder(batch, clock)
    answers = iter([6.0, 6.0, 0.1])
    old.host.receiver.silence = lambda: next(answers)
    clock.at(15, lambda: look(old, batch))
    await refused(returning(batch, clock), batch)
    assert old.host.state.active and batch.rows[ROW][PRODUCER]['handover']['answer'] == 'in_use'


@pytest.mark.asyncio
@pytest.mark.parametrize('closing,until', [(False, 20), (True, 25)])
async def test_an_unfinished_holder_keeps_its_token_and_whole_lease(batch, clock, closing, until):
    assert claim(batch, 'old') == 'claimed'
    lease = batch.rows[ROW][PRODUCER]['lease_expires_at']
    if closing:
        clock.at(15, lambda: look(holder(batch, clock), batch))
    outcome = 'still_storing' if closing else 'no_answer'
    before = ended(outcome)
    await refused(returning(batch, clock), batch)
    state = batch.rows[ROW][PRODUCER]
    assert state['token'] == 'old' and state['lease_expires_at'] == lease and state['phase'] == 'active'
    assert clock.now == until and ended(outcome) == before + 1
    # Its delayed flush is still accepted.
    from database.server_batch_audio import note_server_batch_audio

    end = NOW.timestamp() + 2
    assert note_server_batch_audio('synthetic', 'old', end - 1, end, producer_token='old', firestore_client=batch)
    assert disconnect(batch, 'old', NOW + timedelta(seconds=until + 1)) == 'held'


def test_a_request_binds_one_holder_lapses_and_is_answered_once(batch):
    assert claim(batch, 'old') == 'claimed'
    ask = lambda token, second: reconnect.claim(
        'synthetic',
        'old',
        'recording-old',
        token=token,
        origin_id='origin',
        source='omi',
        device_id='phone',
        now=NOW + timedelta(seconds=second),
        timeout=1800,
        waiter=config.Waiter(NOW + timedelta(seconds=second)),
        firestore_client=batch,
    )
    answer = lambda token, value, second: reconnect.answer_handover(
        'synthetic', 'old', token, value, now=NOW + timedelta(seconds=second), firestore_client=batch
    )
    assert ask('new', 0) == ask('other', 1) == 'busy'
    assert batch.rows[ROW][PRODUCER]['handover']['by'] == 'new'
    assert not answer('stranger', 'closing', 2)
    assert not answer('old', 'closing', config.REQUEST_SECONDS + 1)
    assert answer('old', 'in_use', 3) and not answer('old', 'closing', 4)
    assert ask('new', 5) == 'in_use'
    assert ask('new', 3 + config.ANSWER_SECONDS + 1) == 'busy'
    assert disconnect(batch, 'old', NOW + timedelta(seconds=15)) == 'held'
    assert ask('new', 16) == 'claimed'
    # The next holder does not inherit a request made to the last one.
    assert config.open_request(batch.rows[ROW][PRODUCER], NOW + timedelta(seconds=16)) is None


@pytest.mark.asyncio
async def test_another_device_never_waits_or_asks(batch, clock):
    assert claim(batch, 'old') == 'claimed'
    controller = returning(batch, clock)
    controller.host.client_device_context.client_device_id = 'other phone'
    assert not await controller._claim_batch_producer('old', deepcopy(batch.rows[ROW]))
    assert clock.now == 10 and 'handover' not in batch.rows[ROW][PRODUCER]


@pytest.mark.asyncio
async def test_two_waiting_connections_leave_one_writer(batch, clock, monkeypatch):
    assert claim(batch, 'old') == 'claimed'
    clock.at(13, lambda: release(batch, clock))
    before = ended('overlap')
    results = await asyncio.gather(
        *(
            returning(batch, clock, token)._claim_batch_producer('old', deepcopy(batch.rows[ROW]))
            for token in ('b', 'c')
        ),
        return_exceptions=True,
    )
    assert sorted(type(r).__name__ for r in results) == ['WebSocketException', 'bool']
    assert batch.rows[ROW][PRODUCER]['token'] == ('b' if results[0] is True else 'c')
    # The loser waited for the old holder. The winner's packets are not covered by that release.
    assert ended('overlap') == before + 1


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['token', 'session', 'undrained', 'expired'])
async def test_only_the_awaited_holders_own_release_vouches_for_the_packets(batch, clock, change):
    assert claim(batch, 'old') == 'claimed'

    def someone_else():
        release(batch, clock)
        state = batch.rows[ROW][PRODUCER]
        if change == 'token':
            state['token'] = 'between'
        elif change == 'session':
            state['recording_session_id'] = 'another'
        elif change == 'undrained':
            state['drained'] = False
        else:
            state.update(phase='active', drained=False, lease_expires_at=clock.time)

    clock.at(13, someone_else)
    before = ended('overlap')
    await refused(returning(batch, clock), batch)
    assert ended('overlap') == before + 1


@pytest.mark.asyncio
async def test_held_packets_need_a_release_in_every_recording_tried(batch, clock):
    """After waiting for one recording, a second one is not taken on trust because it happens to be free."""
    assert claim(batch, 'old') == 'claimed'
    assert release(batch, clock) == 'held'
    controller = returning(batch, clock)
    controller.host.early_packets = object()
    await refused(controller, batch)
    assert batch.rows[ROW][PRODUCER]['token'] == 'old'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'last_packet,stored_end,outcome',
    [
        (9.9, 9.98, 'claimed'),
        # A frame counted into the old recording at 9.98 s, that the new socket could hold too.
        (10.0, 9.98, 'overlap'),
        (9.9, 10.0, 'overlap'),
        (12.0, 12.0, 'overlap'),
        # An old build, or Android's background socket: nothing says what else heard its packets.
        (None, 4.0, 'overlap'),
    ],
)
async def test_a_wait_claims_only_when_no_packet_can_be_on_both_sockets(batch, clock, last_packet, stored_end, outcome):
    assert claim(batch, 'old') == 'claimed'

    def leaves():
        batch.rows[ROW].update(has_content=True, server_batch_audio_end=NOW.timestamp() + stored_end)
        release(batch, clock, last_packet)

    clock.at(13, leaves)
    before = ended(outcome)
    phone = Phone()
    phone.speaks(b'silence')
    phone.speaks(b'silence')
    new = returning(batch, clock, phone=phone)
    if outcome == 'claimed':
        assert await new._claim_batch_producer('old', deepcopy(batch.rows[ROW]))
        assert [(await phone.websocket.receive())['bytes'] for _ in range(2)] == [b'silence'] * 2
    else:
        await refused(new, batch)
        assert batch.rows[ROW][PRODUCER]['token'] == 'old'
    assert ended(outcome) == before + 1


def release(db, clock, last_packet=1.0, *, terminal=False):
    return reconnect.disconnect(
        'synthetic',
        'old',
        'recording-old',
        'old',
        disconnected_at=clock.time,
        now=clock.time,
        timeout=1800,
        last_packet_at=None if last_packet is None else NOW + timedelta(seconds=last_packet),
        terminal=terminal,
        firestore_client=db,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('last_packet', [None, 9.0])
async def test_copies_do_not_reach_the_next_recording_either(batch, clock, last_packet):
    assert claim(batch, 'old') == 'claimed'
    batch.rows[ROW]['has_content'] = True
    clock.at(13, lambda: release(batch, clock, last_packet, terminal=True))
    new = returning(batch, clock)
    if last_packet is None:
        await refused(new, batch)
    else:
        assert not await new._claim_batch_producer('old', deepcopy(batch.rows[ROW]))


@pytest.mark.parametrize('agent,known', [('Dart/3.12 (dart:io)', True), ('okhttp/4.12.0', False), (None, False)])
def test_only_the_apps_own_socket_vouches_for_its_packets(agent, known):
    receiver = object.__new__(ListenReceiver)
    headers = {} if agent is None else {'user-agent': agent}
    receiver.host = SimpleNamespace(request=SimpleNamespace(websocket=SimpleNamespace(headers=headers)))
    receiver._last_packet_wall = NOW.timestamp()
    assert receiver.last_packet_at() == (NOW if known else None)


@pytest.mark.asyncio
@pytest.mark.parametrize('version', ['1.0.577+1520', '1.0.612+1788', '1.0.618', 'unknown', None])
async def test_a_build_that_may_count_sent_sound_as_delivered_never_waits(batch, clock, version):
    assert claim(batch, 'old') == 'claimed'
    await refused(returning(batch, clock, version=version), batch)
    assert clock.now == 10 and 'handover' not in batch.rows[ROW][PRODUCER]


@pytest.mark.asyncio
@pytest.mark.parametrize('ending', ['no_answer', 'in_use', 'overlap'])
async def test_a_phone_refused_after_waiting_was_told_nothing_about_its_sound(batch, clock, ending):
    assert claim(batch, 'old') == 'claimed'
    if ending == 'in_use':
        clock.at(11.5, lambda: look(holder(batch, clock, left_at=None), batch))
    elif ending == 'overlap':
        clock.at(13, lambda: release(batch, clock, None))
    phone = Phone()
    for _ in range(3):
        phone.speaks(b'sound')
    new = returning(batch, clock, phone=phone)
    row = {key: value for key, value in batch.rows[ROW].items() if key != PRODUCER}
    before = ended(ending)
    await refused(new, batch)
    early = new.host.early_packets
    assert ended(ending) == before + 1 and early.pending and producer_wait._total_bytes > 0
    # No confirmation of any kind, and nothing of it in the recording: the phone still owns every packet.
    assert phone.sent == []
    assert {key: value for key, value in batch.rows[ROW].items() if key != PRODUCER} == row
    await early.close()
    assert phone.sent == [] and not early.pending and producer_wait._total_bytes == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('released', [False, True])
async def test_held_sound_crosses_midnight_only_after_the_old_connection_proved_it_let_go(batch, clock, released):
    """At midnight the recording is over, but its old connection still holds it and may have taken those packets."""
    batch.rows[ROW].update(
        started_at=NOW - timedelta(seconds=60),
        server_batch_audio_start=NOW.timestamp() - 60,
        server_batch_audio_end=NOW.timestamp() - 20,
    )
    assert claim(batch, 'old', NOW - timedelta(seconds=30)) == 'claimed'
    clock.now = -5.0
    if released:
        clock.at(0.2, lambda: release(batch, clock, -20))
    phone = Phone()
    phone.speaks(b'sound')
    new = returning(batch, clock, phone=phone)
    documents, before = set(batch.rows), ended('new_recording' if released else 'overlap')
    if released:
        # The caller starts the next recording, and its loop reads the sound once.
        assert not await new._claim_batch_producer('old', deepcopy(batch.rows[ROW]))
        assert (await phone.websocket.receive())['bytes'] == b'sound'
    else:
        await refused(new, batch)
        assert new.host.early_packets.pending
        assert batch.rows[ROW][PRODUCER]['phase'] == 'active'
    assert ended('new_recording' if released else 'overlap') == before + 1
    assert clock.now == 0.5 and batch.rows[ROW][PRODUCER]['token'] == 'old'
    assert phone.sent == [] and set(batch.rows) == documents


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['is_locked', 'finalization_job_id'])
async def test_a_recording_closed_under_an_active_holder_does_not_let_held_sound_through(batch, clock, change):
    assert claim(batch, 'old') == 'claimed'
    clock.at(11.5, lambda: batch.rows[ROW].update({change: True}))
    before = ended('overlap')
    await refused(returning(batch, clock), batch)
    assert ended('overlap') == before + 1 and clock.now == 12


@pytest.mark.asyncio
async def test_a_recording_deleted_during_the_wait_is_never_claimed(batch, clock):
    """The delete's marker comes before the row says so, and the old connection has just let go."""
    assert claim(batch, 'old') == 'claimed'

    def deleted():
        release(batch, clock)
        batch.rows[(*ROW[:2], TOMBSTONES, 'old')] = {'conversation_id': 'old'}

    clock.at(13, deleted)
    phone = Phone()
    phone.speaks(b'sound')
    with pytest.raises(BatchPrivacyBlocked, match='conversation_deleted'):
        await returning(batch, clock, phone=phone)._claim_batch_producer('old', deepcopy(batch.rows[ROW]))
    assert clock.now == 13.5 and phone.sent == [] and producer_wait._waiting == 0
    assert batch.rows[ROW][PRODUCER]['token'] == 'old' and batch.rows[ROW][PRODUCER]['phase'] == 'disconnected'


@pytest.mark.asyncio
async def test_androids_background_socket_is_refused_at_once(batch, clock):
    assert claim(batch, 'old') == 'claimed'
    await refused(returning(batch, clock, phone=Phone('okhttp/4.12.0')), batch)
    assert clock.now == 10 and 'handover' not in batch.rows[ROW][PRODUCER]


def test_the_last_packet_is_kept_only_for_a_connection_that_asked(batch):
    assert claim(batch, 'old') == 'claimed'
    assert release(batch, Time(), 1.0) == 'held'
    assert 'last_packet_at' not in batch.rows[ROW][PRODUCER]


@pytest.mark.asyncio
async def test_a_phone_that_left_or_a_stopping_pod_never_claims(batch, clock, monkeypatch):
    assert claim(batch, 'old') == 'claimed'
    phone = Phone()
    clock.at(11, phone.leaves)
    before = ended('phone_left')
    await refused(returning(batch, clock, phone=phone), batch)
    assert ended('phone_left') == before + 1 and batch.rows[ROW][PRODUCER]['token'] == 'old'

    clock.at(10.5, lambda: release(batch, clock))
    monkeypatch.setattr(producer_wait, 'is_draining', lambda: True)
    await refused(returning(batch, clock), batch)
    assert batch.rows[ROW][PRODUCER]['token'] == 'old'


@pytest.mark.asyncio
async def test_the_pod_limit_the_switch_and_a_running_session_refuse_at_once(batch, clock, monkeypatch):
    assert claim(batch, 'old') == 'claimed'
    monkeypatch.setattr(producer_wait, '_waiting', config.MAX_WAITING)
    await refused(returning(batch, clock), batch)
    assert producer_wait._waiting == config.MAX_WAITING and clock.now == 10
    batch.rows[ROW][PRODUCER].pop('handover')
    monkeypatch.setattr(producer_wait, '_waiting', 0)
    monkeypatch.setattr(producer_wait, '_total_bytes', config.MAX_TOTAL_BYTES)
    await refused(returning(batch, clock), batch)
    assert clock.now == 10
    batch.rows[ROW][PRODUCER].pop('handover')
    monkeypatch.setattr(producer_wait, '_total_bytes', 0)
    running = returning(batch, clock)
    running.host._receive_scheduled = True
    await refused(running, batch)
    monkeypatch.setenv('LISTEN_PRODUCER_WAIT_ENABLED', 'false')
    await refused(returning(batch, clock), batch)
    assert clock.now == 10 and 'handover' not in batch.rows[ROW][PRODUCER]


@pytest.mark.asyncio
async def test_early_packets_keep_order_and_arrival_time_across_the_handover():
    phone = Phone()
    early = producer_wait.EarlyPackets(phone.websocket)
    started = time.time()
    phone.speaks(b'one')
    phone.speaks(b'two')
    await asyncio.sleep(0.05)
    assert early.pending
    first = await phone.websocket.receive()
    assert first['bytes'] == b'one' and abs(first[producer_wait.ARRIVAL][0] - started) < 0.04
    # One frame lands on the reader that is still running, the next on the socket itself.
    assert (await phone.websocket.receive())['bytes'] == b'two'
    waiting = asyncio.create_task(phone.websocket.receive())
    await asyncio.sleep(0)
    phone.speaks(b'three')
    assert (await waiting)['bytes'] == b'three'
    phone.speaks(b'four')
    four = await phone.websocket.receive()
    assert four['bytes'] == b'four' and producer_wait.ARRIVAL not in four
    assert not early.pending
    await early.close()


@pytest.mark.asyncio
async def test_a_receive_that_times_out_loses_no_frame():
    phone = Phone()
    early = producer_wait.EarlyPackets(phone.websocket)
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(phone.websocket.receive(), 0.01)
    phone.speaks(b'late')
    assert (await asyncio.wait_for(phone.websocket.receive(), 1))['bytes'] == b'late'
    await early.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('limit', ['MAX_BYTES', 'MAX_TOTAL_BYTES'])
async def test_early_packets_stop_reading_at_the_limit_and_drop_nothing(monkeypatch, limit):
    # Of one connection, or what all of them hold together.
    monkeypatch.setattr(config, limit, 1500)
    phone = Phone()
    early = producer_wait.EarlyPackets(phone.websocket)
    frames = [bytes([i]) * 100 for i in range(50)]
    for frame in frames:
        phone.speaks(frame)
    await asyncio.sleep(0.01)
    assert len(early._held) == 3 and early._reader.done() and producer_wait._total_bytes == 1500
    assert [(await phone.websocket.receive())['bytes'] for _ in frames] == frames
    assert producer_wait._total_bytes == 0


@pytest.mark.asyncio
async def test_sound_sent_before_a_hang_up_is_read_before_the_session_ends():
    phone = Phone()
    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = SimpleNamespace(websocket=phone.websocket)
    runtime.state = SimpleNamespace(active=True)
    runtime.early_packets = producer_wait.EarlyPackets(phone.websocket)
    phone.speaks(b'sound')
    phone.leaves()
    await asyncio.sleep(0.01)
    event = SimpleNamespace(to_json=lambda: {})
    assert not await runtime.asend_event(event) and await runtime._send_ping()
    assert runtime.state.active and phone.websocket.client_state == WebSocketState.CONNECTED
    assert (await phone.websocket.receive())['bytes'] == b'sound'
    assert (await phone.websocket.receive())['type'] == 'websocket.disconnect'
    assert not await runtime._send_ping() and not runtime.state.active


@pytest.mark.asyncio
@pytest.mark.parametrize('left_while_waiting', [False, True])
async def test_the_real_receive_loop_stores_early_sound_once_at_the_time_it_came(monkeypatch, left_while_waiting):
    stack = _Stack(monkeypatch, v2=True, conversation_id=CONV1)
    try:
        now = [T0 + 100.0]
        monkeypatch.setattr(producer_wait, 'time', SimpleNamespace(time=lambda: now[0], monotonic=lambda: now[0] - T0))
        phone, stored = Phone(), []
        early = producer_wait.EarlyPackets(phone.websocket)
        # Silence is the same bytes every time: each packet is stored, none is taken for a copy.
        frames = [b'\x00\x00' * 1600, b'\x00\x00' * 1600, b'\x05\x00' * 1600]
        for frame in frames:
            phone.speaks(frame)
            await asyncio.sleep(0.01)
            now[0] += 0.1
        if left_while_waiting:
            phone.leaves()
            await asyncio.sleep(0.01)
        # The recording is won five seconds after the last of them.
        stack.clock.update(wall=now[0] + 5, mono=now[0] + 5 - T0)
        stack.host.request.websocket, stack.host.early_packets = phone.websocket, early

        async def append(raw, conversation_id, timestamp, samples, *_args, **_kwargs):
            stored.append((raw, conversation_id, round(timestamp - T0, 3)))

        monkeypatch.setattr(stack.receiver.raw_archive, 'append', append)
        loop = asyncio.create_task(stack.receiver.receive_data())
        await asyncio.sleep(0.05)
        if not left_while_waiting:
            phone.speaks(b'\x07\x00' * 1600)
            phone.leaves()
        await asyncio.wait_for(loop, 5)
        # A packet is stored where its sound began: its length before it came.
        assert stored[:3] == [(frame, CONV1, at) for frame, at in zip(frames, (99.9, 100.0, 100.1))]
        assert len(stored) == (3 if left_while_waiting else 4)
        last = T0 + (100.2 if left_while_waiting else 105.3)
        assert stack.receiver.last_packet_at().timestamp() == pytest.approx(last)
    finally:
        await early.close()
        stack.restore()


@pytest.mark.asyncio
@pytest.mark.parametrize('released', [True, False])
async def test_every_second_around_midnight_is_stored_once(batch, clock, monkeypatch, released):
    """The phone sent seconds 0-2 on the old connection and 3-5 on the waiting one, and midnight fell in between."""
    seconds = [bytes([second + 1, 0]) * 16000 for second in range(6)]
    batch.rows[ROW].update(
        started_at=NOW - timedelta(seconds=60),
        server_batch_audio_start=NOW.timestamp() - 23,
        server_batch_audio_end=NOW.timestamp() - 20,
    )
    assert claim(batch, 'old', NOW - timedelta(seconds=30)) == 'claimed'
    clock.now = -5.0
    if released:
        clock.at(0.2, lambda: release(batch, clock, -20))
    first, phone, stored = Phone(), Phone(), []
    for sound in seconds[:3]:
        first.speaks(sound)
    for sound in seconds[3:]:
        phone.speaks(sound)
    new = returning(batch, clock, phone=phone)
    if not released:
        await refused(new, batch)
        # Its seconds are still unread, and the phone was told nothing: it brings them from its own file.
        assert phone.sent == [] and [(await phone.websocket.receive())['bytes'] for _ in range(3)] == seconds[3:]
        await new.host.early_packets.close()
        return

    assert not await new._claim_batch_producer('old', deepcopy(batch.rows[ROW]))
    early = new.host.early_packets
    # The caller now opens the next recording. Each connection's sound goes through the real receive loop.
    try:
        for name, device, waited in (('old', first, None), (CONV1, phone, early)):
            stack = _Stack(monkeypatch, v2=True, conversation_id=name)
            try:
                stack.host.request.websocket, stack.host.early_packets = device.websocket, waited

                async def append(raw, conversation_id, *_args, **_kwargs):
                    stored.append((conversation_id, raw))

                monkeypatch.setattr(stack.receiver.raw_archive, 'append', append)
                device.leaves()
                await asyncio.wait_for(asyncio.create_task(stack.receiver.receive_data()), 5)
            finally:
                stack.restore()
        assert stored == [('old', sound) for sound in seconds[:3]] + [(CONV1, sound) for sound in seconds[3:]]
    finally:
        await early.close()


@pytest.mark.parametrize('awaiting,ago,silence', [(True, 6, 6), (False, 60, 0)])
def test_a_busy_receive_loop_is_not_a_silent_phone(awaiting, ago, silence):
    receiver = object.__new__(ListenReceiver)
    receiver.host = SimpleNamespace(state=SimpleNamespace(last_activity_time=time.time() - ago))
    receiver._awaiting_packet = awaiting
    assert receiver.silence() == pytest.approx(silence, abs=0.5)
