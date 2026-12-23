"""Pure state machines for audio custody: pendant ring, phone, server.

Hand-written models of the shipping C, Dart and Python, not bindings to them.
Each method names the code it mirrors. ``test_virtual_pendant_chaos`` compiles
the firmware's ``custody.c`` and checks this file's port of it; the server
outcomes used here are the ones the ``worker`` and ``projection`` stages
reproduce on the real product code.

One token is one ring record, one live packet and about 125 ms of speech. The
ring geometry is scaled down so that a wrap takes a few operations.
"""

from dataclasses import dataclass, field
import hashlib

BATCH = 4  # RAW_PACKETS_PER_BATCH, 36 on hardware.
CAPACITY = 24  # Records before overwrite-oldest.
QUEUE = 8  # SD_REQ_QUEUE_MSGS, 100 on hardware.
READ_CHUNK = BATCH  # STORAGE_CHUNK_COUNT is also 36, but a read can start inside a batch.
READ_WINDOW = 6  # ringReadWindowRecords
UPLOAD_FILES = 3
MAX_AUTO_RETRIES = 3  # walMaxAutoRetries
GAP_BREAK = 3_600  # ringRecordGapBreakSeconds is smaller; no operation waits less than a day.
GAP_TOLERANCE = 3  # walTranscriptPauseToleranceSeconds, in tokens.
DAY = 86_400
LOOKBACK = 60 * DAY  # SYNC_BACKFILL_MAX_AGE_SECONDS in production.
RETENTION = 7 * DAY  # LocalAudioRetention.defaultDays
START = 1_800_000_000
EARLIEST = 1_704_067_200  # EARLIEST_CAPTURE_TIME, 2024-01-01.
UNSET_CLOCK = 978_307_200  # A phone that thinks it is 2001.


@dataclass(frozen=True)
class Rules:
    """Custody rules that differ from what ships. All False is the shipping protocol.

    A lane that fixes a finding flips its default here in the same change.
    """

    subscribe_only_when_granted: bool = False
    skip_unreadable_batch: bool = False
    keep_malformed_record: bool = False
    store_before_first_sync: bool = False
    sweep_only_known_clocks: bool = False
    retry_too_old_after_clock_fix: bool = False
    transcript_never_releases: bool = False
    redrive_held_assignment: bool = False
    settle_handback_conflict: bool = False
    # Deliberately broken rules. They prove the checker can see each kind of loss.
    broken_advance_on_mark: bool = False
    broken_delete_uploaded: bool = False
    broken_ignore_ring_id: bool = False


class LiveMark:
    """``omi_live_mark_t`` in custody.c."""

    def __init__(self):
        self.floor = self.last = None  # (seq, session) and (seq, session, index)

    def note(self, seq, session, index):
        if session == 0:
            self.floor = None
            return
        if self.floor is None or self.floor[1] != session:
            self.floor = (seq, session)
        self.last = (seq, session, index)

    def evaluate(self, committed, read):
        if self.floor is None or self.last is None or self.last[1] != self.floor[1]:
            return None
        if self.last[0] + 1 > committed or read < self.floor[0]:
            return None
        return self.last[0] + 1, self.last[2], self.last[1]


def advance_status(read, write, ring_id, requested_id, target):
    """``omi_advance_eval`` in custody.c, with its status names."""
    if requested_id != ring_id:
        return 'mismatch'
    if target <= read:
        return 'ok'
    return 'range' if target > write else 'ok'


@dataclass
class Record:
    token: int
    session: int
    index: int
    stamp: int | None  # None is an uptime stamp: the pendant had no wall clock.
    malformed: bool = False


@dataclass
class Batch:
    base: int
    records: list
    unreadable: bool = False


class Pendant:
    """sd_card.c, transport.c ``pusher`` and storage.c."""

    def __init__(self, world):
        self.world = world
        self.slots = {}
        self.read_seq = self.write_seq = 0
        self.ring_id = 1
        self.current = Batch(0, [])
        self.queue = []
        self.card_ok = True
        self.ever_synced = False
        self.clock = None  # Offset from true time, or None while unset.
        self.connected = self.subscribed = False
        self.grant = 0
        self.sessions = 0
        self.packet = 0
        self.mark = LiveMark()
        self.noted = 0

    def capture(self, token):
        """transport.c ``pusher``: send live, then decide whether the ring gets a copy."""
        live = self.connected and self.subscribed
        if live:
            self.packet = (self.packet + 1) & 0xFFFF
            self.world.link_audio(token, (self.packet - 1) & 0xFFFF)
        if live and not self.grant:
            self.world.removed(token, 'live_without_ring_copy')
            return
        self.submit(token, self.grant if live else 0)

    def submit(self, token, session):
        """``sd_ring_write_record``: a full queue refuses the record at once."""
        if len(self.queue) >= QUEUE:
            self.world.removed(token, 'card_queue_full')
            return
        stamp = None if self.clock is None else self.world.now + self.clock
        self.queue.append(Record(token, session, self.packet, stamp))
        self.drain()

    def drain(self):
        while self.card_ok and self.queue:
            record = self.queue.pop(0)
            if not self.ever_synced and not self.world.rules.store_before_first_sync:
                self.world.removed(record.token, 'before_first_time_sync')
                continue
            self.current.records.append(record)
            if len(self.current.records) == BATCH:
                self.flush()

    def flush(self):
        """``flush_current_batch``: write the batch, reclaim what it overwrote, commit, mark."""
        batch = self.current
        end = batch.base + len(batch.records)
        if not self.card_ok or end == self.write_seq:
            return
        slot = (batch.base // BATCH) % (CAPACITY // BATCH)
        old = self.slots.get(slot)
        self.slots[slot] = Batch(batch.base, list(batch.records))
        floor = self.read_seq
        if self.write_seq <= batch.base and batch.base >= CAPACITY:
            floor = max(floor, batch.base - CAPACITY + BATCH)
        floor = max(floor, end - CAPACITY)
        if old is not None and old.base != batch.base:
            for offset, record in enumerate(old.records):
                if old.base + offset >= self.read_seq:
                    self.world.overwritten(record.token)
        self.read_seq, self.write_seq = floor, end
        while self.noted < end:
            record = batch.records[self.noted - batch.base]
            self.mark.note(self.noted, record.session, record.index)
            self.noted += 1
        found = self.mark.evaluate(self.write_seq, self.read_seq)
        if len(batch.records) == BATCH:
            self.current = Batch(end, [])
        if found and self.connected and self.grant == found[2]:
            self.world.link_mark(self.ring_id, found[0], found[1])

    def batch_at(self, seq):
        batch = self.slots.get((seq // BATCH) % (CAPACITY // BATCH))
        return batch if batch is not None and batch.base <= seq < batch.base + len(batch.records) else None

    def info(self):
        self.flush()
        return self.ring_id, self.read_seq, self.write_seq

    def read(self, start, count):
        """storage.c ``write_to_gatt``: records up to the first batch the card cannot return."""
        self.flush()
        if not self.card_ok or not self.read_seq <= start <= self.write_seq:
            return [], False
        records = []
        for seq in range(start, min(start + count, self.write_seq)):
            batch = self.batch_at(seq)
            if batch is None or batch.unreadable:
                # ``sd_ring_read`` fails the whole chunk, readable records included.
                whole = (
                    len(records) if self.world.rules.skip_unreadable_batch else len(records) // READ_CHUNK * READ_CHUNK
                )
                return records[:whole], False
            records.append(batch.records[seq - batch.base])
        return records, True

    def advance(self, ring_id, target):
        if not self.card_ok:
            return None
        status = advance_status(self.read_seq, self.write_seq, self.ring_id, ring_id, target)
        if status == 'ok' and target > self.read_seq:
            for seq in range(self.read_seq, target):
                batch = self.batch_at(seq)
                if batch is not None:
                    self.world.released(batch.records[seq - batch.base].token)
            self.read_seq = target
        return status

    def enable(self):
        self.sessions += 1
        self.grant = self.sessions

    def disconnect(self):
        """Epoch change revokes the grant; the disconnect flush writes what is buffered."""
        self.connected = self.subscribed = False
        self.grant = 0
        self.flush()

    def tokens(self):
        for record in self.queue:
            yield record.token
        for batch in (self.current, *self.slots.values()):
            for offset, record in enumerate(batch.records):
                if batch.base + offset >= self.read_seq:
                    yield record.token


@dataclass
class Wal:
    key: int
    tokens: list
    start: int  # timerStart; 0 is an unknown capture time.
    live: tuple | None = None  # ((epoch, ring_id), first ordinal, end ordinal)
    ring: tuple | None = None  # (ring_id, first seq, end seq)
    status: str = 'miss'
    job: int | None = None
    retries: int = 0
    synced_at: int = 0
    transcript_only: bool = False
    server_audio: bool = False  # WalAudioEvidence.serverAudio
    custody_digest: str | None = None  # SHA-256 of the bytes sent for the current job.

    @property
    def needs_audio_proof(self):
        """``needsAudioProofForCleanup`` in wal.dart."""
        return not self.server_audio or len(self.custody_digest or '') != 64


@dataclass
class Link:
    """One BLE connection's volatile proof state: ``_DeviceCustody``."""

    epoch: int
    ring_id: int
    live: bool
    reported_read: int
    last_packet: int | None = None
    ordinals: int = 0
    broken: bool = False
    invalid: bool = False
    marks: list = field(default_factory=list)  # (seq, packet index, ordinal boundary)
    anchor: int | None = None
    live_ranges: list = field(default_factory=list)  # (start, end, wal keys)

    @property
    def identity(self):
        return self.epoch, self.ring_id

    def observe(self, packet):
        """``LivePacketOrdinals.observe``"""
        if not self.live or self.broken:
            return None
        if self.last_packet is not None and packet != (self.last_packet + 1) & 0xFFFF:
            self.broken = True
            return None
        self.last_packet = packet
        self.ordinals += 1
        return self.ordinals - 1

    def boundary(self, index):
        """``observeLiveMark`` / ``ordinalBoundaryFor``: the ordinal a mark ends before."""
        if self.last_packet is None:
            return 0 if index == 0 else None
        ahead = (index - self.last_packet) & 0xFFFF
        found = self.ordinals - 1 + ahead if 0 < ahead < 0x8000 else self.ordinals - 1 - (-ahead & 0xFFFF)
        return found if found >= 0 else None


class Phone:
    """local_wal_sync.dart, pendant_ring_custody.dart and ring_storage_sync.dart."""

    def __init__(self, world):
        self.world = world
        self.alive = True
        self.offset = 0  # Phone clock minus true time, or None while it reads 2001.
        self.link = None
        self.epochs = 0
        self.ram = []  # (token, ordinal, (epoch, ring_id))
        self.wals = {}
        self.next_wal = 1
        self.receipts = []  # Durable (ring_id, start, end, wal key).

    def clock(self):
        return UNSET_CLOCK if self.offset is None else self.world.now + self.offset

    # Connection.

    def connect(self, opt_in):
        pendant = self.world.pendant
        if not self.alive or pendant.connected:
            return
        pendant.connected = True
        pendant.ever_synced = True
        granted = opt_in == 'ok'
        if opt_in in ('ok', 'ack_lost'):
            pendant.enable()  # The command landed even when its ack did not.
        ring_id, read, _ = pendant.info()
        self.epochs += 1
        self.link = Link(self.epochs, ring_id, granted, read)
        # performSyncTime runs after the probe.
        pendant.clock = None if self.offset is None else self.offset
        # ``_optInAttempted`` blocks a second opt-in, and audio is subscribed either way.
        pendant.subscribed = granted or not self.world.rules.subscribe_only_when_granted
        self.replay_receipts()

    def disconnect(self):
        self.link = None
        self.world.pendant.disconnect()

    def kill(self):
        for token, _, _ in self.ram:
            self.world.removed(token, 'phone_memory')
        self.ram.clear()
        self.alive = False
        if self.world.pendant.connected:
            self.disconnect()

    def restart(self):
        """Cold start re-arms spent retry budgets (sync_provider.dart)."""
        self.alive = True
        for wal in self.wals.values():
            if wal.status == 'miss':
                wal.retries = 0

    # Live audio.

    def audio(self, token, packet):
        if self.alive and self.link:
            self.ram.append((token, self.link.observe(packet), self.link.identity))

    def on_mark(self, ring_id, seq, index):
        link = self.link
        if link is None or not link.live or link.broken or link.invalid:
            return
        if ring_id != link.ring_id:
            link.broken = True
            return
        if self.world.rules.broken_advance_on_mark:
            self.advance(seq)
            return
        if link.marks:
            last = link.marks[-1]
            if last[:2] == (seq, index):
                return
            step = (index - last[1]) & 0xFFFF
            boundary = last[2] + step
            if seq <= last[0] or not 0 < step < 0x8000 or boundary > link.ordinals:
                link.broken = True
                return
        else:
            boundary = link.boundary(index)
            if boundary is None:
                link.broken = True
                return
        if link.anchor is None:
            link.anchor = seq
        link.marks.append((seq, index, boundary))
        self.settle_live()

    def flush(self):
        """``_flush``: audio file, fsync and index row, then the live proof."""
        while self.alive and self.ram:
            _, ordinal, identity = self.ram[0]
            run = 1
            while run < len(self.ram):
                following = self.ram[run]
                expected = None if ordinal is None else ordinal + run
                if following[1] != expected or following[2] != identity:
                    break
                run += 1
            live = None if ordinal is None else (identity, ordinal, ordinal + run)
            self.store([token for token, _, _ in self.ram[:run]], self.clock(), live=live)
            del self.ram[:run]
        self.settle_live()

    def store(self, tokens, start, **position):
        wal = Wal(self.next_wal, tokens, start, **position)
        self.next_wal += 1
        self.wals[wal.key] = wal
        return wal

    # Pendant release.

    def settle_live(self):
        """``_foldProvenRanges`` over consecutive marks, then ``_maybeAdvanceCustody``."""
        link = self.link
        if link is None or link.invalid:
            return
        if not link.broken:
            # Ordinals restart with the ring id, so frames of an older ring prove nothing here.
            files = sorted(
                (w.live[1], w.live[2], w.key)
                for w in self.wals.values()
                if w.live and (w.live[0] == link.identity or self._broken_scope(w.live[0]))
            )
            while len(link.marks) >= 2:
                (start_seq, _, start), (end_seq, _, end) = link.marks[:2]
                cursor, keys = start, []
                for first, last, key in files:
                    if first <= cursor < last:
                        cursor = last
                        keys.append(key)
                if cursor < end:
                    break
                link.live_ranges.append((start_seq, end_seq, keys))
                link.marks.pop(0)
        self.advance_proven()

    def _broken_scope(self, identity):
        return self.world.rules.broken_ignore_ring_id and identity[0] == self.link.epoch

    def proven(self):
        link = self.link
        ranges = [r for r in link.live_ranges if all(k in self.wals for k in r[2])]
        ranges += [(s, e, [k]) for ring, s, e, k in self.receipts if ring == link.ring_id and k in self.wals]
        frontier, moved = link.reported_read, True
        while moved:
            moved = False
            for start, end, _ in ranges:
                if start <= frontier < end:
                    frontier, moved = end, True
        return frontier

    def advance_proven(self):
        if self.link and not self.link.invalid:
            target = self.proven()
            if target > self.link.reported_read:
                self.advance(target)

    def advance(self, target):
        """``_custodyAdvance``: a lost ack is settled by reading INFO."""
        link, pendant = self.link, self.world.pendant
        status = self.world.send_advance(link.ring_id, target)
        if status == 'mismatch':
            link.invalid = True
        if status in ('ok', 'lost', 'range') and pendant.ring_id == link.ring_id:
            link.reported_read = max(link.reported_read, pendant.read_seq)

    def replay_receipts(self):
        self.advance_proven()

    def ring_sync(self, fault):
        """One ``_readRing`` pass of bounded windows."""
        link, pendant = self.link, self.world.pendant
        if not self.alive or link is None:
            return
        ring_id, read, end = pendant.info()
        if ring_id != link.ring_id:
            # noteInfo adopts the new incarnation and drops every old proof.
            self.link = link = Link(link.epoch, ring_id, link.live, read)
        link.reported_read = max(link.reported_read, read)
        self.advance_proven()
        proving = link.live and not link.broken and not link.invalid and link.marks and link.anchor is not None
        if proving and link.marks[-1][0] >= end:
            end = min(end, link.anchor)  # The live proof releases the rest.
        position = max(read, link.reported_read)
        while position < end and not link.invalid:
            records, ok = pendant.read(position, min(READ_WINDOW, end - position))
            if fault == 'drop':
                records, ok = records[: len(records) // 2], False
            after = self.store_window(ring_id, position, records)
            if fault == 'kill':
                self.kill()
                return
            self.advance_proven()
            if fault == 'drop':
                self.disconnect()
                return
            if after == position + len(records) and ok:
                position = after
                continue
            if not self.release_blocked(after):
                self.world.reader_stopped()
                return
            position = after + 1

    def store_window(self, ring_id, position, records):
        """Store records up to the first one that cannot be decoded. Returns the next sequence."""
        good = []
        for record in records:
            if record.malformed and not self.world.rules.keep_malformed_record:
                break
            good.append(record)
        first = 0
        for index in range(1, len(good) + 1):
            if index < len(good) and not self.clock_breaks(good[index - 1], good[index]):
                continue
            stamp = good[first].stamp
            if stamp is None:
                # No usable clock on either side leaves the capture time unknown.
                stamp = 0 if self.offset is None else self.clock()
            span = (ring_id, position + first, position + index)
            wal = self.store([r.token for r in good[first:index]], stamp, ring=span)
            self.receipts.append((*span, wal.key))
            first = index
        return position + len(good)

    @staticmethod
    def clock_breaks(before, after):
        """``ringRecordClockBoundary``: a file never spans a clock gap or a lost clock."""
        if before.stamp is None or after.stamp is None:
            return before.stamp is not after.stamp
        return not 0 <= after.stamp - before.stamp <= GAP_BREAK

    def release_blocked(self, seq):
        """Shipping code has no way past an unreadable batch. The corrected rule skips one record."""
        pendant = self.world.pendant
        batch = pendant.batch_at(seq)
        if not self.world.rules.skip_unreadable_batch or batch is None or not batch.unreadable:
            return False
        self.advance(seq + 1)
        return True

    # Server upload.

    def upload(self, fault):
        if not self.alive or fault == 'offline':
            return
        if self.world.rules.retry_too_old_after_clock_fix and self.offset == 0:
            for wal in self.wals.values():
                captured = self.world.captured[wal.tokens[0]]
                if wal.status == 'too_old' and abs(wal.start - captured) > DAY:
                    wal.status, wal.start = 'miss', captured
        waiting = [w for w in self.wals.values() if w.status == 'miss' and w.retries < MAX_AUTO_RETRIES]
        # Known clocks go first, newest first; unknown clocks take their own batch.
        # The shipping class calls a 2001 date known, so it can share a batch with real old audio.
        earliest = EARLIEST if self.world.rules.sweep_only_known_clocks else 1
        known = sorted((w for w in waiting if earliest <= w.start <= self.clock()), key=lambda w: -w.start)
        unknown = [w for w in waiting if not earliest <= w.start <= self.clock()]
        for group in (known, unknown):
            for index in range(0, len(group), UPLOAD_FILES):
                batch = [w for w in group[index : index + UPLOAD_FILES] if w.status == 'miss']
                if not batch:
                    continue
                answer = self.world.server.receive(batch, fault)
                if answer == 'too_old':
                    self.retire_too_old(batch)
                elif isinstance(answer, int):
                    for wal in batch:
                        wal.status, wal.job = 'uploaded', answer
                        wal.server_audio = False
                        wal.custody_digest = hashlib.sha256(repr(wal.tokens).encode()).hexdigest()
                else:
                    return  # 409, 503 or a lost response: every file stays ``miss``.

    def retire_too_old(self, batch):
        """``_retireOutsideRecoveryWindow``: every row at or before the proven age is terminal."""
        bound = min(w.start for w in batch)
        for wal in self.wals.values():
            if wal.status != 'miss' or wal.start > bound:
                continue
            if self.world.rules.sweep_only_known_clocks and wal.start < EARLIEST:
                continue
            wal.status = 'too_old'

    def reconcile(self, fault):
        """``_reconcileUploadedWals``. A late answer for a replaced job must change nothing."""
        if not self.alive:
            return
        server = self.world.server
        for wal in self.wals.values():
            asked = wal.job
            if wal.status != 'uploaded' or asked is None:
                continue
            state = 'unknown' if fault == 'expired' else server.jobs.get(asked, {}).get('state', 'unknown')
            for _ in range(2 if fault == 'duplicate' else 1):
                if wal.status != 'uploaded' or wal.job != asked:
                    continue  # _stillUploadedUnder
                if state == 'home':
                    wal.status, wal.job, wal.synced_at = 'synced', None, self.world.now
                    wal.server_audio = True  # A ``home`` job stands for an ``original_stored`` receipt.
                elif state in ('failed', 'unknown'):
                    wal.status, wal.job = 'miss', None
                    wal.retries += state == 'failed'

    def release_by_transcript(self):
        """``confirmSessionTranscription`` with ``walCoveredByTranscript``."""
        if not self.alive:
            return
        self.flush()
        heard = self.world.server.heard
        for wal in self.wals.values():
            if wal.status != 'miss' or not wal.live or not heard.intersection(wal.tokens):
                continue
            gap = longest = 0
            for token in wal.tokens:
                gap = 0 if token in heard else gap + 1
                longest = max(longest, gap)
            if longest <= GAP_TOLERANCE and not self.world.rules.transcript_never_releases:
                wal.status, wal.synced_at, wal.transcript_only = 'synced', self.world.now, True

    def retain(self, low_disk):
        """``LocalAudioRetention.select``: a file goes only once the server has proved it holds the audio."""
        if not self.alive:
            return
        for wal in list(self.wals.values()):
            deletable = wal.status == 'synced' and wal.synced_at > 0 and not wal.needs_audio_proof
            if self.world.rules.broken_delete_uploaded:
                deletable = deletable or wal.status == 'uploaded'
            expired = self.world.now - wal.start > RETENTION and self.world.now - wal.synced_at > DAY
            if deletable and (low_disk or expired):
                del self.wals[wal.key]
                for token in wal.tokens:
                    self.world.removed(token, 'confirmed_copy')

    def tokens(self):
        for token, _, _ in self.ram:
            yield token
        for wal in self.wals.values():
            yield from wal.tokens


class Server:
    """Sync admission, worker and projection, as the replay stages reproduce them."""

    def __init__(self, world):
        self.world = world
        self.jobs = {}
        self.content = {}  # Exact file set to job: only an identical retry finds its first job.
        self.heard = set()  # Words the live socket already turned into transcript.
        self.home = set()
        self.handback = 'python'

    def receive(self, batch, fault):
        if fault in ('503', '409'):
            return fault
        if self.handback == 'conflict' and self.world.rules.settle_handback_conflict:
            self.handback = 'python'
        if self.handback == 'conflict':
            return '503'  # GoCustodyConflict becomes GoAdmissionUnavailable on every retry.
        if self.handback == 'parked':
            self.handback = 'python'  # This retry projects the page; the next one is admitted.
            return '503'
        # A pre-2024 stamp is a reset clock: admitted on the receipt clock, never aged.
        if any(w.start >= EARLIEST and self.world.now - w.start > LOOKBACK for w in batch):
            return 'too_old'
        content = frozenset(w.key for w in batch)
        job = self.content.get(content)
        if job is None:
            job = self.content[content] = len(self.jobs) + 1
            self.jobs[job] = {'state': 'ready', 'tokens': {t for w in batch for t in w.tokens}}
        return 'lost' if fault == 'response_lost' else job

    def work(self, fault):
        """Commit and project every ready job, or leave it where the fault leaves it."""
        for number, job in self.jobs.items():
            if job['state'] == 'held' and self.world.rules.redrive_held_assignment:
                job['state'] = 'ready'
            if job['state'] != 'ready' or fault == 'lease_expired':
                continue
            if fault == 'failed':
                job['state'] = 'failed'
                self.content = {key: value for key, value in self.content.items() if value != number}
            elif fault == 'held':
                job['state'] = 'held'
            else:
                job['state'] = 'home'
                self.home |= job['tokens']

    def tokens(self):
        yield from self.home
        yield from self.heard
        for job in self.jobs.values():
            if job['state'] != 'failed':
                yield from job['tokens']
