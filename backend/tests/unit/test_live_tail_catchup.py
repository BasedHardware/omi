"""Live-tail catch-up pacing (P47b: follow-up B of the local-delivery deaths).

Audio that arrives while a successor dials and replays its prefix is held in
the 26 s live tail. Before this change the tail pump drained it at exactly the
endpoint rate: ``_next_audio_slot`` discards every missed slot and the pump
never runs ahead of 1x, so a near-full prefix left the leg a permanent 15-25 s
backlog, every later pump slip added to it for good, and the next client burst
overflowed the tail bound while the vendor socket was healthy. The pump now drains at the catch-up rate
(``LISTEN_LIVE_TAIL_CATCHUP_RATE``, default 1.5x; ``1`` restores the exact-rate
tail) while the tail holds more than TAIL_CATCHUP_FLOOR_SECONDS of audio, then
returns to the sustained rate.

Every scenario drives the real adapter over the shared virtual clock, so the
clock only advances inside sleeps and the process is idle throughout, exactly
as the listen pod is in production. The client captures on a fixed cadence
independent of the pump, so a stalled pump finds every packet it missed.
"""

import asyncio
import itertools
from collections import deque
from types import SimpleNamespace

import pytest

from config.live_stt_replay import (
    DEFAULT_LIVE_TAIL_CATCHUP_RATE,
    LIVE_TAIL_CATCHUP_RATE_ENV,
    MAX_LIVE_TAIL_CATCHUP_RATE,
    ReplayLimits,
    live_tail_catchup_rate,
)
from tests.unit.fixtures.replay_clock import virtual_clock  # noqa: F401
from tests.unit.test_live_replay_provider_pairs import Transport, stop
from utils.stt import replay_delivery
from utils.stt import soniox as soniox_module
from utils.stt import streaming as st
from utils.stt.live_metrics import REPLAY_SKIPPED, TAIL_CATCHUP
from utils.stt.live_session import LiveLegSocket
from utils.stt.replay_delivery import (
    LIVE_TAIL_SECONDS,
    TAIL_CATCHUP_CEILINGS,
    TAIL_CATCHUP_FLOOR_SECONDS,
    TAIL_SHED_SECONDS,
    TAIL_STALL_SECONDS,
    BirthLedger,
    ReplayPacer,
    ReplayTailSocket,
    TailPacket,
    abort_replay_socket,
    bounded_snapshot,
    enable_recovery_writer_pace,
    tail_catchup_rate,
)
from utils.stt.resilient_stream import ResilientAudio
from utils.stt.soniox import SafeSonioxSocket
from utils.stt.streaming import SafeModulateSocket

SAMPLE_RATE = 16000
BYTES_PER_SECOND = 2 * SAMPLE_RATE
# Dial (5 s) plus the margined prefix (19 s) at 1x: the tail a successor
# inherits after a near-full prefix.
HOLD_SECONDS = 24.0
FLOOR = TAIL_CATCHUP_FLOOR_SECONDS


@pytest.fixture(autouse=True)
def _stt_failover_recovery_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('STT_FAILOVER_RECOVERY_ENABLED', 'true')


def tail_host():
    return SimpleNamespace(
        state=SimpleNamespace(active=True, stt_terminal_failure=False),
        spawn=lambda coro, name=None: asyncio.create_task(coro),
    )


def catchup_seconds(successor='modulate'):
    return TAIL_CATCHUP.labels(successor=successor)._value.get()


def skipped_seconds():
    return sum(s.value for m in REPLAY_SKIPPED.collect() for s in m.samples if s.name.endswith('_total'))


class SlippingPacer(ReplayPacer):
    """The pump coroutine is descheduled for ``slip`` seconds right before an
    armed send: an event-loop stall (P32 measured up to 745 ms) as the pacer
    experiences it. The client keeps capturing meanwhile."""

    timer = None
    slip = 0.75

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.slips_at = deque()

    async def send(self, *args, **kwargs):
        if self.slips_at and self.timer.now >= self.slips_at[0]:
            self.slips_at.popleft()
            await self.timer.sleep(self.slip)
        return await super().send(*args, **kwargs)


class Leg:
    """A paid leg behind the live tail: the real Modulate adapter over the
    virtual-clock Transport (20 ms per write), the tail wrapper the receiver
    builds, and a real-time client feeding it. Each captured packet carries a
    distinct sample marker so the wire can be checked for order, loss and
    duplication byte for byte."""

    def __init__(self, timer, *, recovery, packet_seconds, write_wait_seconds=None, pacer_cls=ReplayPacer, ring=None):
        self.timer = timer
        self.transport = Transport()
        self.transport.timer = timer
        self.raw = SafeModulateSocket(self.transport, lambda _: None, asyncio.get_running_loop())
        send = self.raw.send
        self.raw.send = lambda data, start_sample=None: send(data)
        limits = ReplayLimits()
        if recovery:
            enable_recovery_writer_pace(self.raw, SAMPLE_RATE, limits, lambda: None)
        self.birth = BirthLedger()
        self.pacer = pacer_cls(SAMPLE_RATE, 'modulate', self.raw, limits=limits)
        self.delivery = ReplayTailSocket(
            self.raw,
            self.pacer,
            deque(),
            tail_host(),
            source='parakeet',
            birth=self.birth,
            write_wait_seconds=write_wait_seconds,
            **({'retire_interval': ring.finalize_through, 'shed_interval': ring.discard} if ring is not None else {}),
        )
        self.packet_seconds = packet_seconds
        self.packet_bytes = int(packet_seconds * BYTES_PER_SECOND)
        self.produced = []
        self.rejected_at = None
        self._count = 0
        self._sample = 0
        self._due = packet_seconds

    def emit(self, data=None):
        if data is None:
            self._count += 1
            data = (self._count % 65535 + 1).to_bytes(2, 'little') * (self.packet_bytes // 2)
        start = self._sample
        self.birth.note(start, start + len(data) // 2)
        accepted = self.delivery.send(data, start)
        self.produced.append(data)
        self._sample += len(data) // 2
        if not accepted and self.rejected_at is None:
            self.rejected_at = self.timer.now
        return accepted

    def burst(self, seconds):
        """One oversized client frame, as the receiver flushes it: a single
        tail entry the pump splits into 16 KiB packets."""
        self._count += 1
        marker = (self._count % 65535 + 1).to_bytes(2, 'little')
        return self.emit(marker * int(seconds * SAMPLE_RATE))

    async def capture(self, until):
        while self._due < until:
            if self.timer.now < self._due:
                await self.timer.sleep(self._due - self.timer.now)
            self.emit()
            self._due += self.packet_seconds

    async def observe(self, until, samples, every=1.0):
        while self.timer.now < until:
            samples.append((self.timer.now, self.backlog_seconds, self.oldest_age))
            await self.timer.sleep(every)

    @property
    def backlog_seconds(self):
        return self.delivery._tail_bytes / BYTES_PER_SECOND

    @property
    def oldest_age(self):
        return self.timer.now - self.delivery.tail[0].received if self.delivery.tail else 0.0

    def assert_alive(self):
        assert self.rejected_at is None
        assert not self.delivery.is_connection_dead
        assert not self.raw.is_connection_dead
        assert self.delivery.typed_death_reason is None

    def assert_wire_is_the_capture(self):
        """Ordered, no duplicate, no gap: the wire is a prefix of the capture,
        and what is still held is at most the floor plus one packet."""
        wire = self.transport.pcm
        expected = b''.join(self.produced)
        assert wire == expected[: len(wire)]
        assert len(expected) - len(wire) <= (FLOOR + self.packet_seconds) * BYTES_PER_SECOND

    def assert_wire_rate_within(self, multiple, window=4.0):
        """No ``window`` of wire writes carries more than ``multiple`` real
        time of audio plus the two-packet queue allowance."""
        stamps = self.transport.sent_at
        sizes = [len(frame) for frame in self.transport.sent if isinstance(frame, bytes)]
        assert len(stamps) == len(sizes)
        allowance = 2 * max(sizes)
        start = 0
        for end in range(len(stamps)):
            while stamps[end] - stamps[start] > window:
                start += 1
            assert sum(sizes[start : end + 1]) <= multiple * window * BYTES_PER_SECOND + allowance

    async def close(self):
        await abort_replay_socket(self.delivery)


@pytest.mark.asyncio
async def test_near_full_prefix_backlog_drains_at_catch_up_and_returns_to_realtime(monkeypatch, virtual_clock):
    monkeypatch.delenv(LIVE_TAIL_CATCHUP_RATE_ENV, raising=False)
    leg = Leg(virtual_clock, recovery=True, packet_seconds=0.5)
    counted_before = catchup_seconds()
    try:
        # Capture during the dial and the paced prefix is held, never pumped.
        await leg.capture(until=HOLD_SECONDS)
        assert leg.backlog_seconds == pytest.approx(HOLD_SECONDS, abs=0.5)
        leg.delivery.start_tail()

        # The excess over the floor drains at (1.5 - 1.0) s per s of wall time
        # against real-time input; allow a little for packet granularity.
        drain = (HOLD_SECONDS - FLOOR) / (DEFAULT_LIVE_TAIL_CATCHUP_RATE - 1.0)
        settled_by = HOLD_SECONDS + drain + 3.0
        samples = []
        await asyncio.gather(leg.capture(until=settled_by), leg.observe(settled_by, samples))

        leg.assert_alive()
        # Bounded latency: the oldest held packet never ages past the tail
        # bound, the backlog only falls (one packet of jitter), and the leg
        # ends within a packet of the floor instead of carrying 24 s for life.
        assert max(age for _, _, age in samples) <= LIVE_TAIL_SECONDS
        assert all(later <= earlier + 0.5 for (_, earlier, _), (_, later, _) in zip(samples, samples[1:]))
        assert leg.backlog_seconds <= FLOOR + 0.5
        first_settled = next(t for t, backlog, _ in samples if backlog <= FLOOR + 0.5)
        assert first_settled <= HOLD_SECONDS + drain + 1.0
        # The wire is the capture, in order, with nothing lost or repeated.
        leg.assert_wire_is_the_capture()
        # Never above the catch-up ceiling, and never deeper than the two
        # packets the replay queue allows.
        leg.assert_wire_rate_within(DEFAULT_LIVE_TAIL_CATCHUP_RATE)
        assert leg.raw._send_queue.high_water <= 2
        counted = catchup_seconds() - counted_before
        assert counted > HOLD_SECONDS
        assert counted <= len(leg.transport.pcm) / BYTES_PER_SECOND

        # A later 3 s client burst, which overflows the 1x leg (see the kill
        # switch case), is absorbed and drained.
        assert leg.burst(3.0)
        await leg.capture(until=settled_by + 3.0 / (DEFAULT_LIVE_TAIL_CATCHUP_RATE - 1.0) + 3.0)
        leg.assert_alive()
        assert leg.backlog_seconds <= FLOOR + 0.5
        leg.assert_wire_is_the_capture()
    finally:
        await leg.close()


@pytest.mark.asyncio
async def test_kill_switch_keeps_the_exact_rate_tail_and_the_permanent_backlog(monkeypatch, virtual_clock):
    """``LISTEN_LIVE_TAIL_CATCHUP_RATE=1`` is the pre-change tail: the backlog
    a near-full prefix leaves is carried for the rest of the leg, so a 3 s
    client burst passes the 26 s bound and the oldest waiting audio is shed."""
    monkeypatch.setenv(LIVE_TAIL_CATCHUP_RATE_ENV, '1')
    leg = Leg(virtual_clock, recovery=True, packet_seconds=0.5)
    counted_before = catchup_seconds()
    try:
        await leg.capture(until=HOLD_SECONDS)
        leg.delivery.start_tail()
        await leg.capture(until=HOLD_SECONDS + 60.0)

        leg.assert_alive()
        assert leg.backlog_seconds >= HOLD_SECONDS - 1.0
        assert leg.oldest_age >= HOLD_SECONDS - 1.0
        assert catchup_seconds() == counted_before
        assert leg.raw._writer_pace.rate == 1.0

        before = skipped_seconds()
        assert leg.burst(3.0)
        leg.assert_alive()
        assert leg.backlog_seconds <= LIVE_TAIL_SECONDS
        assert skipped_seconds() - before >= TAIL_SHED_SECONDS
    finally:
        await leg.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('piece_seconds', [0.1, 1.0, 120.0])
async def test_outage_burst_larger_than_the_tail_sheds_the_oldest_and_keeps_the_leg(
    monkeypatch, virtual_clock, piece_seconds
):
    """A client that held 120 s through an outage sends it at once, in small
    frames or as one message. The leg lives, the wire stays ordered with no
    repeat, and the audio next to live is what the provider hears."""
    monkeypatch.delenv(LIVE_TAIL_CATCHUP_RATE_ENV, raising=False)
    leg = Leg(virtual_clock, recovery=False, packet_seconds=0.03, write_wait_seconds=2.0)
    before = skipped_seconds()
    # Live markers restart above the held ones, so each held second stays recognisable.
    leg._count = 1000
    held = b''.join((second + 1).to_bytes(2, 'little') * SAMPLE_RATE for second in range(120))
    try:
        leg.delivery.start_tail()
        size = int(piece_seconds * BYTES_PER_SECOND)
        for offset in range(0, len(held), size):
            assert leg.emit(held[offset : offset + size])
            assert leg.backlog_seconds <= LIVE_TAIL_SECONDS
        leg._due = virtual_clock.now + leg.packet_seconds
        await leg.capture(until=virtual_clock.now + 100.0)

        leg.assert_alive()
        assert leg.backlog_seconds <= FLOOR + 0.5
        samples = memoryview(bytes(leg.transport.pcm)).cast('H')
        heard = [value for value, _ in itertools.groupby(value for value in samples if value <= 120)]
        assert heard == sorted(set(heard))
        # At most one packet may already be mid-write when the shed starts.
        assert set(range(101, 121)) <= set(heard) and len(heard) <= LIVE_TAIL_SECONDS + 1
        assert skipped_seconds() - before == pytest.approx(120 - len(heard), abs=1.0)
    finally:
        await leg.close()


@pytest.mark.asyncio
async def test_provider_death_right_after_a_shed_replays_only_the_newest_19_seconds(virtual_clock):
    """At the shipped limits a shed still leaves over 20 s waiting, more than one
    replay carries (25 s wall - 5 s connect - 1 s margin). The unanswered speech
    before the hole is still in the ring, and that older limit cuts it."""
    ring = ResilientAudio(SAMPLE_RATE, ring_seconds=90, strict_replay=True)
    leg = Leg(virtual_clock, recovery=False, packet_seconds=1.0, write_wait_seconds=2.0, ring=ring)

    def emit(second):
        start, data = leg._sample, second.to_bytes(2, 'little') * SAMPLE_RATE
        accepted = leg.emit(data)
        ring.append(data, start)  # The receiver retains a packet once the tail accepts it.
        return accepted

    def seconds(chunks):
        return [value for _, data in chunks for value, _ in itertools.groupby(memoryview(data).cast('H'))]

    try:
        leg.delivery.start_tail()
        assert all(emit(second) for second in (1, 2, 3))
        await virtual_clock.until(lambda: leg.transport.byte_count == 3 * BYTES_PER_SECOND)
        leg.transport.gate.clear()  # The provider stops taking audio and has answered nothing.
        assert all(emit(second) for second in range(4, 31))
        await virtual_clock.until(lambda: leg.delivery.is_connection_dead)

        waiting = [4, *range(11, 31)]  # The 27th packet shed 5 to 10; 4 was mid-write.
        assert [packet.start // SAMPLE_RATE + 1 for packet in leg.delivery.tail] == waiting
        assert seconds(ring.snapshot()) == [1, 2, 3, *waiting]
        # The hole does not count against the ring's capacity.
        assert ring.projected_span_samples(b'\0\0', leg._sample) == ring.buffered_bytes // 2 + 1
        before = skipped_seconds()
        assert seconds(bounded_snapshot(ring, 'parakeet', 'modulate', birth=leg.birth)) == list(range(12, 31))
        assert skipped_seconds() - before == 5  # 1, 2, 3, 4 and 11 are lost live too, and metered.
    finally:
        leg.transport.gate.set()
        await leg.close()


@pytest.mark.parametrize('late', [False, True], ids=['held-before', 'appended-after'])
def test_discarded_interval_leaves_recovery_whenever_its_audio_arrives(late):
    ring = ResilientAudio(10, ring_seconds=90, strict_replay=True)
    audio = b''.join(value.to_bytes(2, 'little') for value in range(100))
    if not late:
        ring.append(audio, 0)
    ring.discard(20, 50)
    ring.discard(50, 60)
    ring.discard(80, 90)
    if late:
        assert ring.append_bounded(audio, 0) == 0
    assert ring.snapshot() == ((0, audio[:40]), (60, audio[120:160]), (90, audio[180:]))
    assert ring.projected_span_samples(b'\0\0', 100) == 51
    ring.finalize_through(60)
    assert ring.snapshot() == ((60, audio[120:160]), (90, audio[180:]))
    assert ring.projected_span_samples(b'\0\0', 100) == 31


@pytest.mark.asyncio
@pytest.mark.parametrize('entry', ['inherited', 'admitted'])
async def test_one_very_long_first_piece_stays_inside_the_tail_bound(virtual_clock, entry):
    leg = Leg(virtual_clock, recovery=False, packet_seconds=1.0)
    seconds = 40
    audio = b''.join((second + 1).to_bytes(2, 'little') * SAMPLE_RATE for second in range(seconds))
    try:
        if entry == 'inherited':
            held = deque([TailPacket(0, audio, 0.0)])
            leg.delivery = ReplayTailSocket(leg.raw, leg.pacer, held, tail_host(), birth=leg.birth)
        else:
            assert leg.delivery.send_admitted_audio(audio, ((0, seconds * SAMPLE_RATE),))
        packets = list(leg.delivery.tail)
        assert leg.backlog_seconds == sum(len(packet.data) for packet in packets) / BYTES_PER_SECOND
        assert leg.backlog_seconds <= LIVE_TAIL_SECONDS
        assert all(len(packet.data) <= BYTES_PER_SECOND for packet in packets)
        assert all(packet.data[:2] == (packet.start // SAMPLE_RATE + 1).to_bytes(2, 'little') for packet in packets)
        assert packets[-1].start == (seconds - 1) * SAMPLE_RATE
        assert all(packet.admitted == (entry == 'admitted') for packet in packets)
    finally:
        await leg.close()


@pytest.mark.asyncio
async def test_dropped_audio_that_was_sent_again_is_not_counted_twice(virtual_clock):
    """Soniox refused a connection after it took 6 s; the next one also inherits a full tail."""
    leg = Leg(virtual_clock, recovery=False, packet_seconds=1.0)
    chain = SimpleNamespace(audio_seconds=6.0)
    provider = SimpleNamespace(session=chain, sample_rate=SAMPLE_RATE, _send_tracker=None)
    dropped = []

    def note_dropped(start, samples, *, resent=False):
        dropped.append((start // SAMPLE_RATE, resent))
        LiveLegSocket.note_dropped(provider, start, samples, resent=resent)

    leg.raw.note_dropped = note_dropped
    held = deque(
        TailPacket(second * SAMPLE_RATE, b'\1\0' * SAMPLE_RATE, 0.0, resent=second < 6) for second in range(30)
    )
    try:
        leg.delivery = ReplayTailSocket(leg.raw, leg.pacer, held, tail_host(), birth=leg.birth)
        assert dropped == [(second, second < 6) for second in range(1, 7)]
        assert [packet.start // SAMPLE_RATE for packet in leg.delivery.tail if packet.resent] == [0]
        assert chain.audio_seconds == 7.0  # Only second 6 was new.
    finally:
        await leg.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('write_wait_seconds', [None, 2.0])
@pytest.mark.parametrize('burst', [False, True], ids=['real-time', 'burst'])
async def test_stalled_provider_dies_no_later_than_a_full_tail_used_to(virtual_clock, write_wait_seconds, burst):
    """Before shedding, a full tail ended a stalled leg after at most 26 s of
    real-time audio. A leg without a write limit must not shed forever instead."""
    leg = Leg(virtual_clock, recovery=False, packet_seconds=0.5, write_wait_seconds=write_wait_seconds)
    leg.transport.gate.clear()
    try:
        leg.delivery.start_tail()
        if burst:
            assert leg.burst(60.0)
        await leg.capture(until=LIVE_TAIL_SECONDS + 2.0)
        assert leg.delivery.is_connection_dead
        assert leg.delivery.typed_death_reason == 'delivery_expired'
        limit = LIVE_TAIL_SECONDS + 1.0
        if burst:
            limit = TAIL_STALL_SECONDS + TAIL_SHED_SECONDS
        if write_wait_seconds is not None:
            limit = write_wait_seconds + 1.0
        assert leg.rejected_at <= limit
    finally:
        leg.transport.gate.set()
        await leg.close()


@pytest.mark.asyncio
async def test_client_burst_on_an_initial_leg_is_absorbed_without_tripping_the_tail_bound(monkeypatch, virtual_clock):
    """An initial paid leg (no writer pace, 2 s write confirm) receiving the
    receiver's real 30 ms flushes takes a 5 s client frame: the pump drains
    the excess at 1.5x and settles back under the floor with the confirm
    bound untouched."""
    monkeypatch.delenv(LIVE_TAIL_CATCHUP_RATE_ENV, raising=False)
    leg = Leg(virtual_clock, recovery=False, packet_seconds=0.03, write_wait_seconds=2.0)
    try:
        leg.delivery.start_tail()
        await leg.capture(until=2.0)
        assert leg.backlog_seconds <= FLOOR
        assert leg.burst(5.0)
        assert leg.backlog_seconds >= 5.0

        drain = (5.0 - FLOOR) / (DEFAULT_LIVE_TAIL_CATCHUP_RATE - 1.0)
        samples = []
        settled_by = 2.0 + drain + 2.0
        await asyncio.gather(leg.capture(until=settled_by), leg.observe(settled_by, samples, every=0.5))

        leg.assert_alive()
        assert leg.backlog_seconds <= FLOOR + 0.03
        assert max(age for _, _, age in samples) <= 5.0 + 0.1
        leg.assert_wire_is_the_capture()
        leg.assert_wire_rate_within(DEFAULT_LIVE_TAIL_CATCHUP_RATE, window=2.0)
        assert leg.raw._writer_pace is None
    finally:
        await leg.close()


@pytest.mark.asyncio
async def test_client_burst_at_the_exact_rate_is_carried_for_the_rest_of_the_leg(monkeypatch, virtual_clock):
    monkeypatch.setenv(LIVE_TAIL_CATCHUP_RATE_ENV, '1')
    leg = Leg(virtual_clock, recovery=False, packet_seconds=0.03, write_wait_seconds=2.0)
    try:
        leg.delivery.start_tail()
        await leg.capture(until=2.0)
        assert leg.burst(5.0)
        await leg.capture(until=14.0)
        leg.assert_alive()
        assert leg.backlog_seconds >= 5.0 - 0.1
    finally:
        await leg.close()


@pytest.mark.asyncio
async def test_pump_slips_are_recovered_instead_of_accumulating(monkeypatch, virtual_clock):
    """Four 750 ms stalls of the pump coroutine (the P32 loop-lag maximum)
    while the client keeps capturing the receiver's real 30 ms flushes. A
    stall that long is 25 frames past the armed slot, so ``_next_audio_slot``
    rebases and the slot credit is gone for good: each one used to be a
    permanent 750 ms of lag. Now a single stall sits under the floor, and the
    moment a second one pushes the tail over it the pump drains back."""
    monkeypatch.delenv(LIVE_TAIL_CATCHUP_RATE_ENV, raising=False)
    leg = Leg(virtual_clock, recovery=True, packet_seconds=0.03, pacer_cls=SlippingPacer)
    leg.pacer.timer = virtual_clock
    leg.pacer.slips_at = deque([4.0, 8.0, 12.0, 16.0])
    try:
        leg.delivery.start_tail()
        samples = []
        await asyncio.gather(leg.capture(until=20.0), leg.observe(20.0, samples, every=0.25))

        leg.assert_alive()
        assert not leg.pacer.slips_at
        assert max(backlog for _, backlog, _ in samples) <= FLOOR + leg.pacer.slip + 0.03
        assert leg.backlog_seconds <= FLOOR + 0.03
        assert leg.oldest_age <= FLOOR + 0.03
        leg.assert_wire_is_the_capture()
        leg.assert_wire_rate_within(DEFAULT_LIVE_TAIL_CATCHUP_RATE, window=2.0)
    finally:
        await leg.close()


@pytest.mark.asyncio
async def test_pump_slips_at_the_exact_rate_are_permanent(monkeypatch, virtual_clock):
    monkeypatch.setenv(LIVE_TAIL_CATCHUP_RATE_ENV, '1')
    leg = Leg(virtual_clock, recovery=True, packet_seconds=0.03, pacer_cls=SlippingPacer)
    leg.pacer.timer = virtual_clock
    leg.pacer.slips_at = deque([4.0, 8.0, 12.0, 16.0])
    try:
        leg.delivery.start_tail()
        await leg.capture(until=20.0)
        leg.assert_alive()
        assert not leg.pacer.slips_at
        # Four unrecovered stalls, each short of its full length only by the
        # one frame the slot anchoring absorbs.
        assert leg.backlog_seconds >= 4 * (leg.pacer.slip - 2 * 0.03)
        assert leg.oldest_age >= 4 * (leg.pacer.slip - 2 * 0.03)
    finally:
        await leg.close()


class ParakeetWindowStub:
    """A window successor: no send queue, no wire, no capacity wait."""

    is_connection_dead = False
    typed_death_reason = None

    def __init__(self, timer):
        self.timer = timer
        self.sent = []
        self.sent_at = []

    def send(self, data, start_sample=None):
        self.sent.append(data)
        self.sent_at.append(self.timer.now)
        return True

    def finish(self):
        pass


@pytest.mark.asyncio
async def test_window_successor_drains_at_its_own_higher_ceiling(monkeypatch, virtual_clock):
    monkeypatch.setenv(LIVE_TAIL_CATCHUP_RATE_ENV, '3')
    socket = ParakeetWindowStub(virtual_clock)
    pacer = ReplayPacer(SAMPLE_RATE, 'parakeet', socket, limits=ReplayLimits())
    assert pacer.catchup_rate == 3.0
    delivery = ReplayTailSocket(socket, pacer, deque(), tail_host(), source='soniox', birth=BirthLedger())
    counted_before = catchup_seconds('parakeet')
    packet = b'\x01\x00' * 8000  # 0.5 s
    for n in range(20):
        assert delivery.send(packet, n * 8000)
    assert delivery._tail_bytes == 20 * len(packet)
    delivery.start_tail()
    await virtual_clock.sleep(0.5 * 20 / 3.0 + 0.6)
    assert socket.sent == [packet] * 20
    assert delivery._tail_bytes == 0
    assert not delivery.is_connection_dead
    # Eighteen packets go at 3x while the tail holds more than the floor; the
    # nineteenth sees exactly the floor (two packets) and the rest go at 1x.
    gaps = [b - a for a, b in zip(socket.sent_at, socket.sent_at[1:])]
    assert all(gap == pytest.approx(0.5 / 3.0, abs=1e-6) for gap in gaps[:-1])
    assert gaps[-1] == pytest.approx(0.5, abs=1e-6)
    assert catchup_seconds('parakeet') - counted_before == pytest.approx(18 * 0.5)


class StubSocket:
    is_connection_dead = False

    def send(self, data, start_sample=None):
        return True


@pytest.mark.asyncio
async def test_prefix_replay_never_uses_the_catch_up_rate(monkeypatch, virtual_clock):
    monkeypatch.delenv(LIVE_TAIL_CATCHUP_RATE_ENV, raising=False)
    pacer = ReplayPacer(SAMPLE_RATE, 'soniox', limits=ReplayLimits())
    assert pacer.rate == 1.0 and pacer.catchup_rate == DEFAULT_LIVE_TAIL_CATCHUP_RATE
    frame = b'\x01\x00' * 8000  # 0.5 s
    for n in range(10):
        assert await pacer.send(StubSocket(), frame, n * 8000, lambda: True, replay=True)
    assert pacer.next_send == pytest.approx(10 * 0.5)
    for n in range(10, 20):
        assert await pacer.send(StubSocket(), frame, n * 8000, lambda: True, replay=False)
    assert pacer.next_send == pytest.approx(20 * 0.5)
    for n in range(20, 23):
        assert await pacer.send(StubSocket(), frame, n * 8000, lambda: True, replay=False, catchup=True)
    assert pacer.next_send == pytest.approx(20 * 0.5 + 3 * 0.5 / DEFAULT_LIVE_TAIL_CATCHUP_RATE)


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', [SafeModulateSocket, SafeSonioxSocket])
@pytest.mark.parametrize('env, expected', [(None, DEFAULT_LIVE_TAIL_CATCHUP_RATE), ('1', 1.0), ('3', 2.0)])
async def test_recovery_writer_pace_is_installed_at_the_family_ceiling(monkeypatch, kind, env, expected):
    if env is None:
        monkeypatch.delenv(LIVE_TAIL_CATCHUP_RATE_ENV, raising=False)
    else:
        monkeypatch.setenv(LIVE_TAIL_CATCHUP_RATE_ENV, env)
    raw = kind(Transport(), lambda _: None, asyncio.get_running_loop())
    try:
        enable_recovery_writer_pace(raw, SAMPLE_RATE, ReplayLimits(), lambda: None)
        assert raw._writer_pace.rate == expected
    finally:
        await stop([raw])


def test_unidentified_transport_writer_pace_stays_at_the_sustained_rate(monkeypatch):
    monkeypatch.delenv(LIVE_TAIL_CATCHUP_RATE_ENV, raising=False)
    installed = []
    socket = SimpleNamespace(enable_writer_pacing=lambda sample_rate, rate, budget: installed.append(rate))
    enable_recovery_writer_pace(socket, SAMPLE_RATE, ReplayLimits(rate=0.5), lambda: None)
    assert installed == [0.5]


@pytest.mark.parametrize(
    'env, family_name, rate, expected',
    [
        (None, 'soniox', 1.0, DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        (None, 'modulate', 1.0, DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        (None, 'deepgram', 1.0, DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        (None, 'parakeet', 1.0, DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        (None, 'unknown', 1.0, 1.0),
        ('1', 'soniox', 1.0, 1.0),
        ('1', 'parakeet', 1.0, 1.0),
        ('3', 'soniox', 1.0, TAIL_CATCHUP_CEILINGS['soniox']),
        ('3', 'modulate', 1.0, TAIL_CATCHUP_CEILINGS['modulate']),
        ('3', 'parakeet', 1.0, 3.0),
        ('4', 'parakeet', 1.0, TAIL_CATCHUP_CEILINGS['parakeet']),
        (None, 'soniox', 0.5, 0.5 * DEFAULT_LIVE_TAIL_CATCHUP_RATE),  # a slower endpoint scales down
        ('2', 'soniox', 0.5, 1.0),
    ],
)
def test_tail_catchup_rate_shapes(monkeypatch, env, family_name, rate, expected):
    if env is None:
        monkeypatch.delenv(LIVE_TAIL_CATCHUP_RATE_ENV, raising=False)
    else:
        monkeypatch.setenv(LIVE_TAIL_CATCHUP_RATE_ENV, env)
    assert tail_catchup_rate(ReplayLimits(rate=rate), family_name) == pytest.approx(expected)


def test_family_ceilings_stay_inside_the_env_clamp():
    assert all(1.0 < ceiling <= MAX_LIVE_TAIL_CATCHUP_RATE for ceiling in TAIL_CATCHUP_CEILINGS.values())
    assert TAIL_CATCHUP_CEILINGS['parakeet'] >= max(
        TAIL_CATCHUP_CEILINGS[f] for f in ('soniox', 'modulate', 'deepgram')
    )


@pytest.mark.parametrize(
    'raw, expected',
    [
        (None, DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        ('', DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        ('1', 1.0),
        ('1.0', 1.0),
        ('1.25', 1.25),
        (' 2 ', 2.0),
        ('4', 4.0),
        ('4.5', DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        ('0.5', DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        ('0', DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        ('-1', DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        ('inf', DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        ('nan', DEFAULT_LIVE_TAIL_CATCHUP_RATE),
        ('off', DEFAULT_LIVE_TAIL_CATCHUP_RATE),
    ],
)
def test_live_tail_catchup_rate_env(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv(LIVE_TAIL_CATCHUP_RATE_ENV, raising=False)
    else:
        monkeypatch.setenv(LIVE_TAIL_CATCHUP_RATE_ENV, raw)
    assert live_tail_catchup_rate() == expected
