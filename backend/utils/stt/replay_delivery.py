"""Audio-time pacing and bounded, ordered live delivery behind a replay prefix."""

from __future__ import annotations

import asyncio
import bisect
import logging
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterator, cast

from config.live_stt_replay import (
    ReplayLimits,
    DEFAULT_REPLAY_LIMITS,
    live_tail_catchup_rate,
    replay_prefix_margin_seconds,
)
from utils.stt.live_metrics import REPLAY_SKIPPED, TAIL_CATCHUP
from utils.stt.live_reason import (
    LOCAL_DELIVERY_EXPIRED,
    normalize_live_stt_reason,
)
from utils.stt.send_queue import audio_send_deadline
from utils.stt.provider_stream_end import begin_stream_close, record_stream_end
from utils.stt.socket import release_live_stt_socket

REPLAY_WALL_BUDGET = 25.0
REPLAY_CONNECT_SECONDS = 5.0
REPLAY_PREFIX_SECONDS = REPLAY_WALL_BUDGET - REPLAY_CONNECT_SECONDS
LIVE_TAIL_SECONDS = REPLAY_WALL_BUDGET + 1.0
TAIL_RESIDENCE_SECONDS = 28.0
SHUTDOWN_CLEANUP_SECONDS = 2.0
REPLAY_RATES = {'soniox': 1.0, 'modulate': 1.0, 'deepgram': 1.0, 'parakeet': 1.0}
# Ceiling on the live-tail catch-up multiple per successor family. Soniox asks
# for "real-time or near real-time" input and warns that prolonged bursts may
# disconnect; Modulate and Deepgram document no ingest ceiling; the window leg
# has no wire and a 60 s PCM cushion sized for a catch-up burst.
TAIL_CATCHUP_CEILINGS = {'soniox': 2.0, 'modulate': 2.0, 'deepgram': 2.0, 'parakeet': 4.0}
# The tail drains at the catch-up rate only while it holds more audio than
# this; below it the pump returns to the sustained rate, so the residual lag
# after a drain is at most this plus one packet.
TAIL_CATCHUP_FLOOR_SECONDS = 1.0
# Soniox can refuse a connection about one second after it opens. Written audio is
# held this long for the next provider; the margin covers a slow answer.
LATE_REFUSAL_SECONDS = 3.0
# A full tail sheds this much at once: one gap of a few seconds, not a fragment
# cut out of every sentence while a client keeps sending faster than the pump.
TAIL_SHED_SECONDS = 5.0
# A full tail whose pump has written nothing for this long is a stalled leg. A
# full tail alone is only a fast client.
TAIL_STALL_SECONDS = 10.0
clock = time.monotonic
sleep = asyncio.sleep
logger = logging.getLogger(__name__)


def family(socket: Any, fallback: str = 'unknown') -> str:
    current = socket
    seen: set[int] = set()
    for _ in range(8):
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        service = getattr(current, 'service', None)
        name = getattr(service, 'value', service)
        if name in REPLAY_RATES:
            return name
        name = type(current).__name__.lower()
        matched = next((key for key in REPLAY_RATES if key in name), None)
        if matched:
            return matched
        current = (
            getattr(current, 'raw', None) or getattr(current, '_conn', None) or getattr(current, 'connection', None)
        )
    return fallback if fallback in REPLAY_RATES else 'unknown'


def socket_replay_limits(socket: Any, family_name: str = 'unknown') -> ReplayLimits:
    """Typed endpoint limits: selected target declaration, then adapter, then
    the safe default. Never a guessed family map."""
    current = socket
    seen: set[int] = set()
    for _ in range(8):
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        target = getattr(current, '_routing_target_entry', None) or getattr(current, 'target', None)
        declared = getattr(target, 'replay', None) if target is not None else None
        if isinstance(declared, ReplayLimits):
            return declared
        declared = getattr(current, 'replay_limits', None)
        if isinstance(declared, ReplayLimits):
            return declared
        current = getattr(current, 'raw', None) or getattr(current, '_conn', None)
    declared_rate = getattr(socket, 'max_replay_rate', REPLAY_RATES.get(family_name, 1.0))
    rate = float(declared_rate) if type(declared_rate) in (float, int) and 0 < declared_rate <= 1.0 else 1.0
    if rate == DEFAULT_REPLAY_LIMITS.rate and REPLAY_PACKET_BYTES == DEFAULT_REPLAY_LIMITS.max_frame_bytes:
        return DEFAULT_REPLAY_LIMITS
    return ReplayLimits(rate=rate, max_frame_bytes=REPLAY_PACKET_BYTES)


def tail_catchup_rate(limits: ReplayLimits, family_name: str) -> float:
    """Audio-time multiple the live tail may drain a held backlog at: the
    endpoint's sustained rate times the configured catch-up multiple, capped by
    the family ceiling. Equal to the sustained rate when the switch is off or
    the family is unknown, so an unidentified endpoint never runs ahead."""
    ceiling = TAIL_CATCHUP_CEILINGS.get(family_name, 1.0)
    return limits.rate * max(1.0, min(live_tail_catchup_rate(), ceiling))


REPLAY_PACKET_BYTES = 16 * 1024

WRITER_SLOT_SECONDS = 2.0


def _next_audio_slot(previous: float, duration: float, now: float) -> float:
    """Advance the armed audio slot from the previous slot, not the observed
    send/write time: sub-frame timer oversleep is absorbed instead of
    accumulating drift, while a slip of one frame or longer rebases on the
    clock so it never banks catch-up credit."""
    return (now if now - previous >= duration else previous) + duration


class AudioDeliveryExpired(TimeoutError):
    """A queued live audio frame outlived its absolute capture-age deadline."""


class RecoveryWriteStalled(TimeoutError):
    """A paced recovery write outlived our own episode budget or slot bound.

    The vendor socket is still open; we stopped waiting. It is a local
    delivery bound (``replay_send_stalled``, censored), never ``connection_lost``,
    which would vote against the successor's health (FC-local-bound-as-provider-death)."""


async def paced_send(send: Callable[[], Awaitable[Any]], pace: RecoveryWriterPace, deadline: float | None = None):
    """One recovery-leg wire write inside ``pace.write_bound``, typed by whose bound expired."""
    bound = asyncio.timeout(pace.write_bound(deadline))
    try:
        async with bound:
            await send()
    except TimeoutError:
        if deadline is not None and deadline <= clock():
            raise AudioDeliveryExpired('live audio delivery expired') from None
        if bound.expired():
            raise RecoveryWriteStalled('recovery write exceeded its bound') from None
        raise


class RecoveryWriterPace:
    """Opt-in per-recovery-leg wire cadence shared with the typed limits.

    Sustained writes stay at or below ``rate`` audio time plus the bounded
    jitter allowance of queued-plus-in-flight bytes. The rate is the leg's
    catch-up ceiling, not its sustained pace: admission (``ReplayPacer``) sets
    the sustained wire rate and only raises it while the live tail holds a
    backlog. There is no catch-up credit: slots advance from the previously
    armed slot (sub-frame timer oversleep is absorbed, not accumulated), and a
    stall of one frame or longer rebases on the clock, so a blocked write never
    earns debt that a resumed transport could burst with.
    """

    def __init__(self, sample_rate: int, rate: float, budget: Callable[[], float | None] = lambda: None) -> None:
        self.sample_rate = sample_rate
        self.rate = rate
        self.budget = budget
        self.next_write = 0.0

    async def throttle(self, nbytes: int, deadline: float | None = None) -> None:
        """Wait until this frame's earliest write start. The wait is
        interruptible in <=WRITER_SLOT_SECONDS chunks so an episode deadline
        or a dead leg can't hold the loop, but the slot itself is never
        released early. A queued frame's absolute deadline applies even when
        the next slot is already due."""
        while True:
            if deadline is not None and clock() >= deadline:
                raise AudioDeliveryExpired('live audio delivery expired')
            delay = self.next_write - clock()
            if delay <= 0:
                return
            cap = self.budget()
            if cap is not None and cap <= 0:
                raise RecoveryWriteStalled('recovery writer budget exhausted')
            if deadline is not None:
                await sleep(min(delay, WRITER_SLOT_SECONDS, max(0.000001, deadline - clock())))
            else:
                await sleep(min(delay, WRITER_SLOT_SECONDS))

    def note_write(self, nbytes: int) -> float:
        """Record the write start immediately before ws.send."""
        start = clock()
        self.next_write = _next_audio_slot(self.next_write, nbytes / (2 * self.sample_rate * self.rate), start)
        return start

    def complete_write(self) -> None:
        """Clamp the armed slot to the actual completion — a write that ran
        long keeps its slot in the future; a fast one keeps start+duration."""
        self.next_write = max(self.next_write, clock())

    def write_bound(self, deadline: float | None = None) -> float:
        """Per-write transport bound during recovery: 2s, episode left, and the
        queued frame's remaining absolute deadline — never a send after expiry."""
        cap = self.budget()
        if cap is not None and cap <= 0:
            raise RecoveryWriteStalled('recovery writer budget exhausted')
        bound = WRITER_SLOT_SECONDS if cap is None else min(WRITER_SLOT_SECONDS, cap)
        if deadline is not None:
            remaining = deadline - clock()
            if remaining <= 0:
                raise AudioDeliveryExpired('live audio delivery expired')
            bound = min(bound, remaining)
        return bound


def enable_recovery_writer_pace(
    socket: Any, sample_rate: int, limits: ReplayLimits, budget: Callable[[], float | None]
) -> None:
    """Opt a recovery leg's real transport into writer cadence at the tail's
    catch-up ceiling, so the transport can carry a backlog drain the admission
    pacer allows. Managed wrappers and initial ordinary/PTT legs never see
    this call."""
    if getattr(socket, 'recovery_enabled', None) is False:
        return
    current = socket
    seen: set[int] = set()
    for _ in range(8):
        if current is None or id(current) in seen:
            return
        seen.add(id(current))
        enable = getattr(current, 'enable_writer_pacing', None)
        if callable(enable):
            enable(sample_rate, tail_catchup_rate(limits, family(socket)), budget)
            return
        current = getattr(current, 'raw', None) or getattr(current, '_conn', None)


async def await_frozen_writes(socket: Any, deadline: float | None) -> bool:
    """Wait until the leg's send queue has written every audio frame that was
    enqueued when this call began — the frozen prefix boundary, not the live
    queue that keeps extending behind it."""
    queue = getattr(getattr(socket, 'raw', socket), '_send_queue', None)
    frozen = getattr(queue, 'enqueued_audio', None) if queue is not None else None
    if not isinstance(frozen, int):
        return True
    while True:
        written = getattr(queue, 'written_audio', 0)
        if written >= frozen:
            return True
        raw = getattr(socket, 'raw', socket)
        if getattr(raw, 'is_connection_dead', False):
            return False
        if deadline is not None and clock() >= deadline:
            return False
        await sleep(0.01)


def replay_packets(
    chunks: tuple[tuple[int, bytes], ...], max_frame_bytes: int | None = None
) -> Iterator[tuple[int, bytes]]:
    """Coalesce adjacent s16le capture spans; bound copies and preserve gaps."""
    if max_frame_bytes is None:
        max_frame_bytes = REPLAY_PACKET_BYTES
    pending = bytearray()
    first = 0
    for start, data in chunks:
        if pending and start != first + len(pending) // 2:
            yield first, bytes(pending)
            pending.clear()
        offset = 0
        while offset < len(data):
            if not pending:
                first = start + offset // 2
            count = min(max_frame_bytes - len(pending), len(data) - offset)
            pending.extend(data[offset : offset + count])
            offset += count
            if len(pending) == max_frame_bytes:
                yield first, bytes(pending)
                pending.clear()
    if pending:
        yield first, bytes(pending)


class ReplayPacer:
    def __init__(
        self, sample_rate: int, successor: str, socket: Any = None, limits: ReplayLimits | None = None
    ) -> None:
        self.sample_rate = sample_rate
        if limits is None:
            limits = socket_replay_limits(socket, successor)
        self.limits = limits
        self.rate = limits.rate
        self.catchup_rate = tail_catchup_rate(limits, family(socket, successor))
        self.max_frame_bytes = limits.max_frame_bytes
        self.next_send = clock()
        self.deadline: float | None = None

    async def send(
        self,
        socket: Any,
        data: bytes,
        start: int,
        active: Callable[[], bool],
        *,
        replay: bool,
        admitted: bool = False,
        deadline: float | None = None,
        catchup: bool = False,
    ) -> bool:
        # Owner departure and death are checked at each bounded packet interval;
        # missed slots never earn burst credit. Cancellation interrupts sleep.
        # ``deadline`` is the packet's absolute live-capture bound; the prefix
        # wall in self.deadline still applies to replay sends. ``catchup`` arms
        # the next slot at the catch-up rate: only the live tail asks for it,
        # and only while it holds a backlog, so the prefix never runs ahead.
        packet_deadline = deadline
        if replay and self.deadline is not None:
            packet_deadline = self.deadline if packet_deadline is None else min(packet_deadline, self.deadline)
        while clock() < self.next_send:
            if not active() or socket.is_connection_dead:
                return False
            if packet_deadline is not None:
                remaining = packet_deadline - clock()
                if remaining <= 0:
                    return False
                await sleep(min(self.next_send - clock(), remaining))
            else:
                await sleep(max(0.000001, self.next_send - clock()))
        if not active() or socket.is_connection_dead:
            return False
        if packet_deadline is not None and clock() >= packet_deadline:
            return False
        wait = getattr(socket, 'wait_send_capacity', None)
        if callable(wait):
            wait_timeout = self.limits.queue_wait_seconds
            if packet_deadline is not None:
                wait_timeout = min(wait_timeout, packet_deadline - clock())
                if wait_timeout <= 0:
                    return False
            try:
                capacity = await cast(Callable[..., Awaitable[bool]], wait)(
                    limit=self.limits.queue_packets, timeout=wait_timeout
                )
            except TypeError:
                capacity = await cast(Callable[[], Awaitable[bool]], wait)()
            if not capacity:
                return False
        if not active() or socket.is_connection_dead:
            return False
        if packet_deadline is not None and clock() >= packet_deadline:
            return False
        send = getattr(socket, 'replay_send', None) if replay else None
        token = None
        if deadline is not None:
            token = audio_send_deadline.set(packet_deadline)
        try:
            if admitted:
                accepted = socket.send_admitted_audio(data, ((start, len(data) // 2),))
            else:
                accepted = send(data, start) if callable(send) else socket.send(data, start_sample=start)
        finally:
            if token is not None:
                audio_send_deadline.reset(token)
        complete = (
            getattr(socket, 'complete_send', None) if getattr(socket, 'idle_close_enabled', False) is True else None
        )
        if accepted is True and callable(complete):
            if packet_deadline is not None:
                async with asyncio.timeout(max(0.0, packet_deadline - clock())):
                    accepted = await cast(Callable[[], Awaitable[bool]], complete)()
            else:
                accepted = await cast(Callable[[], Awaitable[bool]], complete)()
        rate = self.catchup_rate if catchup else self.rate
        self.next_send = _next_audio_slot(self.next_send, len(data) / (2 * self.sample_rate * rate), clock())
        await sleep(0)
        succeeded = accepted is True and not socket.is_connection_dead
        if succeeded and getattr(socket, 'idle_close_enabled', False) is True:
            socket.commit_send()
        return succeeded


def raw_transport(socket: Any) -> Any:
    """Unwrap ReplayTailSocket/LiveLeg/Gated/Recording layers to the raw
    provider transport owner whose tasks and wire must be aborted."""
    current = socket
    seen: set[int] = set()
    for _ in range(8):
        if current is None or id(current) in seen:
            return current
        seen.add(id(current))
        inner = getattr(current, 'raw', None) or getattr(current, '_conn', None) or getattr(current, 'connection', None)
        if inner is None or inner is current:
            return current
        current = inner
    return current


async def abort_replay_socket(socket: Any, timeout: float = 2.0) -> None:
    """Close a rejected replay leg, including its adapter's tasks and transport.
    ``timeout`` is one total wall bound shared by the task wait and the
    transport close; a spent budget still cancels and attempts an immediate
    abort rather than awaiting a dead provider. The provider stream end is
    recorded after the transport close, when its close frames exist."""
    begin_stream_close(socket)
    try:
        await _abort_replay_socket(socket, timeout)
    finally:
        record_stream_end(socket)


async def _abort_replay_socket(socket: Any, timeout: float) -> None:
    deadline = clock() + max(0.0, timeout)
    try:
        socket.finish()
    except Exception as error:
        logger.warning('replay abort finish failed: %s', type(error).__name__)
    try:
        release_live_stt_socket(socket)
    except Exception as error:
        logger.warning('replay abort release failed: %s', type(error).__name__)
    raw = raw_transport(socket)
    abort = getattr(raw, 'abort_transport', None)
    if callable(abort):
        await cast(Callable[[float], Awaitable[None]], abort)(max(0.0, deadline - clock()))
        return
    if hasattr(raw, '_closed'):
        raw._closed = True
    tasks = [
        task
        for name in ('_send_task', '_recv_task', '_pump_task', '_sender_task', '_receiver_task')
        if isinstance((task := getattr(raw, name, None)), asyncio.Task)
    ]
    for task in tasks:
        task.cancel()
    if tasks:
        _, pending = await asyncio.wait(tasks, timeout=max(0.0, deadline - clock()))
        for task in pending:
            task.cancel()
    transport = getattr(raw, '_ws', None)
    if transport is not None:
        remaining = deadline - clock()
        closed = remaining > 0
        if closed:
            try:
                async with asyncio.timeout(remaining):
                    await transport.close()
            except Exception as error:
                logger.warning('replay abort transport close failed: %s', type(error).__name__)
                closed = False
            else:
                closed = getattr(transport, 'closed', True) is not False
        if not closed:
            abort = getattr(transport, 'abort', None)
            if not callable(abort):
                abort = getattr(getattr(transport, 'transport', None), 'abort', None)
            if callable(abort):
                try:
                    abort()
                except Exception as error:
                    logger.warning('replay abort transport abort failed: %s', type(error).__name__)
    queued = getattr(raw, '_send_queue', None)
    if queued is not None:
        try:
            clear = getattr(queued, 'clear', None)
            if callable(clear):
                clear()
            else:
                while True:
                    queued.get_nowait()
        except Exception:
            pass


BIRTH_LEDGER_MAX = 8192


class BirthLedger:
    """Bounded (start, end, born) first-admission intervals for live capture.

    A retry must never reset the live-audio residence clock, so each interval
    stores only its first admission; lookups return the containing interval's
    stamp. The ledger is pruned at every capture cut and coalesces adjacent
    intervals (earliest born wins) when it would exceed the entry bound.
    """

    def __init__(self) -> None:
        self._iv: list[list[Any]] = []
        self._starts: list[int] = []

    def __len__(self) -> int:
        return len(self._iv)

    def note(self, start: int, end: int, born: float | None = None) -> float:
        born = clock() if born is None else born
        if end <= start:
            return born
        i = bisect.bisect_right(self._starts, start) - 1
        if i >= 0 and self._iv[i][1] > start:
            if end > self._iv[i][1]:
                self._iv[i][1] = end
                while i + 1 < len(self._iv) and self._iv[i + 1][0] < end:
                    self._iv[i][1] = max(self._iv[i][1], self._iv[i + 1][1])
                    self._iv[i][2] = min(self._iv[i][2], self._iv[i + 1][2])
                    del self._iv[i + 1]
                    del self._starts[i + 1]
            return self._iv[i][2]
        j = i + 1
        self._iv.insert(j, [start, end, born])
        self._starts.insert(j, start)
        if len(self._iv) > BIRTH_LEDGER_MAX:
            self._coalesce()
        return born

    def lookup(self, sample: int) -> float | None:
        i = bisect.bisect_right(self._starts, sample) - 1
        if i >= 0 and self._iv[i][0] <= sample < self._iv[i][1]:
            return self._iv[i][2]
        return None

    def prune_before(self, sample: int) -> None:
        i = 0
        while i < len(self._iv) and self._iv[i][1] <= sample:
            i += 1
        if i:
            del self._iv[:i]
            del self._starts[:i]
        if self._iv and self._iv[0][0] < sample:
            self._iv[0][0] = sample
            self._starts[0] = sample

    def _coalesce(self) -> None:
        merged: list[list[Any]] = []
        for start, end, born in self._iv:
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
                merged[-1][2] = min(merged[-1][2], born)
            else:
                merged.append([start, end, born])
        while len(merged) > BIRTH_LEDGER_MAX:
            best = min(range(len(merged) - 1), key=lambda i: merged[i + 1][0] - merged[i][1])
            merged[best][1] = merged[best + 1][1]
            merged[best][2] = min(merged[best][2], merged[best + 1][2])
            del merged[best + 1]
        self._iv = merged
        self._starts = [entry[0] for entry in merged]


def bounded_snapshot(
    ring: Any,
    source: str,
    successor: str,
    *,
    rate: float | None = None,
    wall_seconds: float | None = None,
    birth: BirthLedger | None = None,
) -> tuple[tuple[int, bytes], ...]:
    """Keep the newest unanswered AUDIO duration; capture gaps consume no quota.

    Called only after the actual successor is constructed so its declared rate,
    not the requested family's, sizes the retained audio. Live intervals whose
    first admission (``birth`` ledger) is already past the residence bound are
    cut through the same metered policy: everything older than the last expired
    live span is discarded once and the fresh suffix still ships.
    """
    pace = 1.0
    if isinstance(rate, (int, float)) and not isinstance(rate, bool) and 0 < rate <= 1.0:
        pace = float(rate)
    wall = REPLAY_PREFIX_SECONDS if wall_seconds is None else max(0.0, wall_seconds)
    now = clock()
    if birth is not None:
        snapshot = ring.snapshot()
        if snapshot:
            birth.prune_before(snapshot[0][0])
        expired_end = 0
        for start, data in snapshot:
            end = start + len(data) // 2
            born = birth.lookup(start)
            if born is None and end > start:
                born = birth.lookup(end - 1)
            if born is not None and now - born > TAIL_RESIDENCE_SECONDS:
                expired_end = end
        if expired_end:
            dropped = ring.finalize_through(expired_end)
            if dropped:
                REPLAY_SKIPPED.labels(source=source, successor=successor).inc(dropped / (2 * ring.sample_rate))
            birth.prune_before(expired_end)
    # The pacer delivers at exactly ``pace`` into a wall of the same length, so
    # audio equal to the wall leaves only the last packet's write-confirm (~30
    # ms) as slack; hold a margin back so the prefix lands inside the wall.
    budget = max(0.0, min(REPLAY_PREFIX_SECONDS, wall) - replay_prefix_margin_seconds())
    remaining = int(budget * pace * ring.sample_rate) * 2
    kept = []
    total = ring.buffered_bytes
    for start, data in reversed(ring.snapshot()):
        count = min(remaining, len(data))
        if count:
            kept.append((start + (len(data) - count) // 2, data[-count:]))
            remaining -= count
        if not remaining:
            break
    kept.reverse()
    skipped = total - sum(len(data) for _, data in kept)
    if skipped:
        REPLAY_SKIPPED.labels(source=source, successor=successor).inc(skipped / (2 * ring.sample_rate))
        # Explicit lossy budget cut, distinct from an emitted-text safe trim.
        ring.finalize_through(kept[0][0] if kept else ring.capture_bounds[1])
    return tuple(kept)


@dataclass
class TailPacket:
    """One live-capture packet held for paced delivery behind a replay prefix."""

    start: int
    data: bytes
    received: float
    admitted: bool = False
    resent: bool = False  # Already counted once in the session's audio and speech seconds.


class ReplayTailSocket:
    """Keep live input ordered and paced after prefix admission, without a lock.

    The receiver's supervisor owns the tail task. At real-time input, <=26s
    PCM is retained here, and no accepted packet may wait past the hard
    residence bound. A client burst larger than the bound sheds its oldest
    audio: it is lost to this leg, never a provider death, so the session and
    its stored audio survive. A leg that stops writing still dies on its write
    deadline, or once the tail is full and TAIL_STALL_SECONDS pass without a
    write. While the tail holds more than TAIL_CATCHUP_FLOOR_SECONDS of
    audio the pump drains it at the pacer's catch-up rate, so audio held through
    a dial, a prefix, a client burst or a missed slot is recovered, not carried as a
    permanent lag until the bound is hit.
    """

    def __init__(
        self,
        socket: Any,
        pacer: ReplayPacer,
        tail: deque[TailPacket],
        host: Any,
        *,
        source: str = 'unknown',
        birth: 'BirthLedger | None' = None,
        retire_interval: Callable[[int], int] | None = None,
        shed_interval: Callable[[int, int], None] | None = None,
        write_wait_seconds: float | None = None,
    ) -> None:
        self.connection, self.pacer, self.tail, self.host = socket, pacer, tail, host
        self._birth = birth
        self._retire_interval = retire_interval
        self._shed_interval = shed_interval
        self._write_wait_seconds = write_wait_seconds
        self._task: asyncio.Task[Any] | None = None
        self._pumping = True
        self._dead = False
        self._local_reason: str | None = None
        self._closing = False
        self._finalize_pending = False
        self._draining = False
        self._pending_write: tuple[Any, int, bytes, Any, int | None] | None = None
        # Audio written to a connection that can still refuse it, and that connection's identity.
        self._refusable: deque[TailPacket] = deque()
        self._refusable_opened: tuple[Any, float] | None = None
        self._progress_at = clock()
        self.source = source if source in REPLAY_RATES else 'unknown'
        self._tail_bytes = 0
        inherited = tuple(tail)
        tail.clear()
        for packet in inherited:
            self._append(packet.start, packet.data, packet.received, admitted=packet.admitted, resent=packet.resent)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.connection, name)

    @property
    def is_connection_dead(self) -> bool:
        return self._dead or self.connection.is_connection_dead

    @property
    def typed_death_reason(self) -> str | None:
        return self._local_reason or self.connection.typed_death_reason

    @property
    def normalized_death_reason(self) -> str:
        return normalize_live_stt_reason(
            self._local_reason,
            getattr(self.connection, 'normalized_death_reason', None),
            self.typed_death_reason,
            getattr(self.connection, 'death_reason', None),
        )

    def _tail_bound_bytes(self) -> float:
        return LIVE_TAIL_SECONDS * self.pacer.sample_rate * 2

    def _catchup_floor_bytes(self) -> float:
        return TAIL_CATCHUP_FLOOR_SECONDS * self.pacer.sample_rate * 2

    def _retire_expired(self) -> None:
        """Retire live intervals past the residence bound through the same
        metered cut as a prefix budget cut, then continue with the fresh
        suffix — one expired interval is audio loss, not provider death."""
        now = clock()
        while self.tail and now - self.tail[0].received > TAIL_RESIDENCE_SECONDS:
            self._skip(self.tail.popleft())

    def _skip(self, packet: TailPacket, *, shed: bool = False) -> None:
        """Meter a packet already taken off the tail and move the leg's clock past it.

        An expired packet cuts recovery through its end. A shed one leaves only its
        own interval. That keeps earlier unanswered speech in the ring, but right
        after a shed the waiting audio alone exceeds one replay's budget, so a
        provider death then still loses that speech live.
        """
        self._tail_bytes -= len(packet.data)
        end = packet.start + len(packet.data) // 2
        dropped = len(packet.data)
        if shed:
            if self._shed_interval is not None:
                self._shed_interval(packet.start, end)
        else:
            if self._retire_interval is not None:
                dropped = max(dropped, self._retire_interval(end))
            if self._birth is not None:
                self._birth.prune_before(end)
        note_dropped = getattr(self.connection, 'note_dropped', None)
        if packet.data and callable(note_dropped):
            note_dropped(packet.start, len(packet.data) // 2, resent=packet.resent)
        if dropped:
            REPLAY_SKIPPED.labels(source=self.source, successor=family(self.connection)).inc(
                dropped / (2 * self.pacer.sample_rate)
            )

    def _make_room(self, incoming: int) -> None:
        """Shed the oldest waiting audio when ``incoming`` bytes would pass the bound.

        The head packet may be mid-write, so its pump owns it: skip from the one behind it.
        """
        bound = self._tail_bound_bytes()
        if self._tail_bytes + incoming <= bound:
            return
        target = bound - TAIL_SHED_SECONDS * self.pacer.sample_rate * 2
        head = self.tail.popleft() if self.tail and self._pumping else None
        while self.tail and self._tail_bytes + incoming > target:
            self._skip(self.tail.popleft(), shed=True)
        if head is not None:
            self.tail.appendleft(head)

    def _append(
        self, start: int, data: bytes, received: float, *, admitted: bool = False, resent: bool = False
    ) -> None:
        """Queue audio in pieces of at most 1 s: one client message can hold
        minutes, and only what exceeds the bound is shed."""
        piece = self.pacer.sample_rate * 2
        for offset in range(0, len(data), piece):
            packet = TailPacket(start + offset // 2, data[offset : offset + piece], received, admitted, resent)
            self._make_room(len(packet.data))
            self.tail.append(packet)
            self._tail_bytes += len(packet.data)

    def _stalled(self, incoming: int) -> bool:
        if (
            self._task is None
            or self._task.done()
            or self._tail_bytes + incoming <= self._tail_bound_bytes()
            or clock() - self._progress_at < TAIL_STALL_SECONDS
        ):
            return False
        self._dead = True
        self._local_reason = LOCAL_DELIVERY_EXPIRED
        return True

    def send(self, data: bytes, start_sample: int | None = None) -> bool:
        if self._closing or self.is_connection_dead:
            return False
        if start_sample is None and not self.tail and not self._pumping:
            return self.connection.send(data)
        if start_sample is None:
            start_sample = 0
        self._retire_expired()
        if self._stalled(len(data)):
            return False
        received = self._birth.note(start_sample, start_sample + len(data) // 2) if self._birth is not None else clock()
        self._append(start_sample, data, received)
        if not self._pumping:
            self._start_pump()
        return True

    def send_admitted_audio(self, data: bytes, spans: Any) -> bool:
        # Queue an already gated onset behind every older replay/tail packet.
        # Preserve each capture interval; concatenated pre-roll can have gaps.
        if data and not spans:
            return False  # No capture proof: never accept bytes without queuing them.
        if self._closing or self.is_connection_dead or self._stalled(len(data)):
            return False
        offset = 0
        for start, length in spans:
            packet = data[offset * 2 : (offset + length) * 2]
            received = self._birth.note(start, start + length) if self._birth is not None else clock()
            self._append(start, packet, received, admitted=True)
            offset += length
        if not self._pumping:
            self._start_pump()
        return True

    def _start_pump(self) -> None:
        if self._task is not None and self._task.done():
            self._task = None
        if self._task is None:
            self._pumping = True
            self._progress_at = clock()
            self._task = self.host.spawn(self._pump_tail(), name='stt_replay_live_tail')

    def start_tail(self, *, draining: bool = False) -> None:
        self._draining = self._draining or draining
        if self.tail:
            self._start_pump()
        else:
            self._pumping = False

    async def _pump_tail(self) -> None:
        try:
            while self.tail:
                self._retire_expired()
                if not self.tail:
                    break
                entry = self.tail[0]
                expired_mid = False
                for position, packet in replay_packets(
                    ((entry.start, entry.data),), max_frame_bytes=self.pacer.max_frame_bytes
                ):
                    born = self._birth.lookup(position) if self._birth is not None else None
                    packet_deadline = (entry.received if born is None else born) + TAIL_RESIDENCE_SECONDS
                    shutdown_deadline = getattr(getattr(self.host, 'receiver', None), 'shutdown_deadline', None)
                    if shutdown_deadline is not None:
                        packet_deadline = min(packet_deadline, shutdown_deadline)
                    if clock() >= packet_deadline:
                        expired_mid = True
                        break
                    raw = raw_transport(self.connection)
                    queue = getattr(raw, '_send_queue', None)
                    enqueued = getattr(queue, 'enqueued_audio', None)
                    self._pending_write = (
                        entry,
                        position,
                        packet,
                        queue,
                        enqueued + 1 if isinstance(enqueued, int) else None,
                    )
                    catchup = self._tail_bytes > self._catchup_floor_bytes()
                    if not await self.pacer.send(
                        self.connection,
                        packet,
                        position,
                        self.active,
                        replay=entry.resent,
                        admitted=entry.admitted,
                        deadline=packet_deadline,
                        catchup=catchup,
                    ):
                        self._pending_write = None
                        if clock() >= packet_deadline and not self.connection.is_connection_dead:
                            expired_mid = True
                            break
                        entry.start = position
                        if getattr(self.connection, 'idle_cost_reselect_requested', False) is True:
                            self._retain_idle_onset()
                        self._dead = True
                        return
                    try:
                        write_deadline = packet_deadline
                        if self._write_wait_seconds is not None:
                            write_deadline = min(write_deadline, clock() + self._write_wait_seconds)
                        confirmed = await await_frozen_writes(self.connection, write_deadline)
                    except asyncio.CancelledError:
                        if not self._closing and not self._debit_pending_write():
                            entry.start = position
                        raise
                    if not confirmed:
                        if not self._debit_pending_write():
                            entry.start = position
                        self._dead = True
                        if not self.connection.is_connection_dead:
                            # The write did not confirm while the vendor socket
                            # stayed open — whether the frame was still inside
                            # its residence or had just reached that deadline
                            # (an unpaced initial leg's blocked send surfaces
                            # here, never as AudioDeliveryExpired). The tail's
                            # own bound: it must not fall to connection_lost,
                            # which votes on the provider circuit and counts as
                            # provider failure (lead ruling 603b95).
                            self._local_reason = LOCAL_DELIVERY_EXPIRED
                        return
                    self._pending_write = None
                    self._progress_at = clock()
                    self._settle_write(entry, position, packet)
                    if catchup and self.pacer.catchup_rate > self.pacer.rate:
                        TAIL_CATCHUP.labels(successor=family(self.connection)).inc(
                            len(packet) / (2 * self.pacer.sample_rate)
                        )
                if expired_mid:
                    if self.tail and self.tail[0] is entry:
                        self.tail.popleft()
                    self._skip(entry)
                    continue
                if self.tail and self.tail[0] is entry:
                    self.tail.popleft()
            self._pumping = False
            if self._finalize_pending:
                self.connection.finalize()
        except asyncio.CancelledError:
            raise
        except Exception:
            self._dead = True

    def active(self) -> bool:
        return (
            (self.host.state.active or self._draining)
            and not self._closing
            and not self.host.state.stt_terminal_failure
        )

    def finalize(self) -> None:
        if self._pumping or self.tail:
            self._finalize_pending = True
        else:
            self.connection.finalize()

    def _debit_pending_write(self) -> bool:
        pending = self._pending_write
        if pending is None:
            return False
        entry, position, packet, queue, target = pending
        if isinstance(target, int) and getattr(queue, 'written_audio', 0) >= target:
            self._settle_write(entry, position, packet)
            self._pending_write = None
            return True
        return False

    def _settle_write(self, entry: TailPacket, position: int, packet: bytes) -> None:
        entry.start = position + len(packet) // 2
        entry.data = entry.data[len(packet) :]
        self._tail_bytes -= len(packet)
        raw = raw_transport(self.connection)
        if not isinstance(getattr(raw, 'refused_unheard', None), bool):
            return
        opened = getattr(raw, '_opened_at', None)  # Changes when an idle connection reopens.
        if self._refusable_opened is None or self._refusable_opened[0] != opened:
            self._refusable.clear()
            self._refusable_opened = (opened, clock())
        if clock() - self._refusable_opened[1] > LATE_REFUSAL_SECONDS:
            self._refusable.clear()
        else:
            self._refusable.append(TailPacket(position, packet, entry.received, entry.admitted, resent=True))

    def finish(self) -> None:
        self._closing = True
        if self._task is not None:
            self._task.cancel()
        try:
            self.connection.finish()
        finally:
            # The receiver tracks the inner connection, not this tail wrapper.
            release_live_stt_socket(self.connection)
        self._debit_pending_write()
        self._pending_write = None
        outcome = getattr(self.connection, 'leg_outcome', None)
        if self.tail and (not self.host.state.active or getattr(outcome, 'owner_closing', False)):
            REPLAY_SKIPPED.labels(source=self.source, successor=family(self.connection)).inc(
                self._tail_bytes / (2 * self.pacer.sample_rate)
            )
        self.tail.clear()
        self._refusable.clear()
        self._tail_bytes = 0

    def _retain_idle_onset(self) -> None:
        # Both the pump and owner-side transfer call this: the monitor can
        # observe planned death before the pacer's final yield returns.
        onset = self.connection.take_unsent_packet()
        if onset is None or not self.tail:
            return
        data, spans = onset
        if not spans or sum(length for _, length in spans) * 2 != len(data):
            return
        received = self.tail[0].received
        boundary = max(start + length for start, length in spans)
        while self.tail and self.tail[0].start < boundary:
            entry = self.tail[0]
            cut = min(len(entry.data) // 2, boundary - entry.start)
            entry.start += cut
            entry.data = entry.data[cut * 2 :]
            if not entry.data:
                self.tail.popleft()
        offset = 0
        retained = []
        for start, length in spans:
            chunk = data[offset * 2 : (offset + length) * 2]
            retained.append(TailPacket(start, chunk, received, admitted=True))
            offset += length
        self.tail.extendleft(reversed(retained))
        self._tail_bytes = sum(len(entry.data) for entry in self.tail)

    def take_tail(self, successor: Any = None) -> deque[TailPacket]:
        """Transfer unwritten capture before aborting a leg without a replay ring.

        Freeze the pump synchronously so cancellation cannot mutate the handed
        off packets. Confirmed writes are debited; an ambiguous write remains
        owed to the successor, and so is audio written to a connection that was
        then refused before any of it became text. The original capture
        timestamps stay intact: ``successor`` is the next leg's epoch, told
        where resent audio starts.
        """
        if getattr(self.connection, 'idle_cost_reselect_requested', False) is True:
            self._retain_idle_onset()
        self._closing = True
        if self._task is not None:
            self._task.cancel()
        self._debit_pending_write()
        self._pending_write = None
        while self.tail and not self.tail[0].data:
            self.tail.popleft()
        tail, self.tail = self.tail, deque()
        self._tail_bytes = 0
        if self._refusable and getattr(raw_transport(self.connection), 'refused_unheard', False) is True:
            tail.extendleft(reversed(self._refusable))
            if successor is not None:
                successor.replay_origin_sample = tail[0].start
        self._refusable.clear()
        return tail

    async def drain_and_close(self) -> None:
        # Accepted tail remains owed after client departure. Drain it before
        # EOS; only cancellation/death/deadline cuts the tail, and finish meters it.
        self._draining = True
        begin_stream_close(self.connection)  # The provider drain or abort below records it after closing.
        shutdown_deadline = getattr(getattr(self.host, 'receiver', None), 'shutdown_deadline', None)
        try:
            if self._task is not None and not self._task.done() and not self.is_connection_dead:
                budget = LIVE_TAIL_SECONDS + SHUTDOWN_CLEANUP_SECONDS
                if shutdown_deadline is not None:
                    budget = max(0.0, min(budget, shutdown_deadline - clock()))
                _, pending = await asyncio.wait({self._task}, timeout=budget)
                if pending:
                    self.finish()
            if shutdown_deadline is None:
                await self.connection.drain_and_close()
            else:
                cleanup_left = lambda: max(0.0, shutdown_deadline + SHUTDOWN_CLEANUP_SECONDS - clock())
                remaining = shutdown_deadline - clock()
                if remaining > 0:
                    drain = self.host.spawn(self.connection.drain_and_close(), name='stt_shutdown_provider')
                    done, _ = await asyncio.wait({drain}, timeout=remaining)
                    if not done:
                        drain.cancel()
                        _, _ = await asyncio.wait({drain}, timeout=cleanup_left())
                        await abort_replay_socket(self.connection, timeout=cleanup_left())
                else:
                    await abort_replay_socket(self.connection, timeout=cleanup_left())
        finally:
            self.finish()
            if self._task is not None:
                bound = SHUTDOWN_CLEANUP_SECONDS
                if shutdown_deadline is not None:
                    bound = max(0.0, min(bound, shutdown_deadline + SHUTDOWN_CLEANUP_SECONDS - clock()))
                _, _ = await asyncio.wait({self._task}, timeout=bound)
