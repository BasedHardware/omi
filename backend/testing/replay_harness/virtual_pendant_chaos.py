"""Virtual pendant: seeded fault interleavings against the audio custody rule.

The rule: spoken audio may leave a place only when a later place durably holds
it, and once faults stop, all of it must reach Home. A run is a list of
operations. After each one the checker looks for a token that is nowhere; at the
end it lets every retry path run on a healthy system and looks for a token that
is held but can never move.

Run ``python -m testing.replay_harness.virtual_pendant_chaos --runs 10000``.
"""

import argparse
from collections import Counter
from dataclasses import dataclass
import json
import random
import sys
import time

from testing.replay_harness.virtual_pendant_model import (
    CAPACITY,
    DAY,
    LOOKBACK,
    READ_CHUNK,
    START,
    EARLIEST,
    Pendant,
    Phone,
    Rules,
    Server,
)

DELETED, STRANDED, EARLY_RELEASE = 'deleted', 'stranded', 'released_early'
# Losses a finite pendant or the server's age limit allows. They are still
# findings; a corrected protocol is not expected to remove them.
LIMITS = frozenset({'ring_overwrite', 'card_queue_full', 'server_lookback'})
# Places audio leaves in ordinary operation. They never explain a loss alone.
ROUTINE = frozenset({'phone_memory', 'confirmed_copy'})


@dataclass(frozen=True)
class Violation:
    kind: str
    cause: str


class World:
    def __init__(self, rules=Rules()):
        self.rules = rules
        self.now = START
        self.captured = {}
        self.trail = {}  # Token to the places it left, in order.
        self.excused = set()  # Destroyed by the card itself; no protocol can save these.
        self.found = {}  # Violation to the tokens it cost.
        self.gone = set()
        self.silent = False
        self.socket = True
        self.next_ack = self.next_mark = 'ok'
        self.last_advance = None
        self.pendant = Pendant(self)
        self.server = Server(self)
        self.phone = Phone(self)

    # What the links do.

    def link_audio(self, token, packet):
        if self.silent:
            return
        self.phone.audio(token, packet)
        if self.socket and self.phone.alive and self.phone.link:
            self.server.heard.add(token)

    def link_mark(self, *mark):
        fault, self.next_mark = self.next_mark, 'ok'
        for _ in range({'ok': 1, 'drop': 0, 'duplicate': 2}[fault]):
            self.phone.on_mark(*mark)

    def send_advance(self, ring_id, target):
        fault, self.next_ack = self.next_ack, 'ok'
        if fault == 'reordered' and self.last_advance:
            self.pendant.advance(*self.last_advance)  # A delayed older command lands first.
        status = self.pendant.advance(ring_id, target)
        if fault == 'duplicate':
            status = self.pendant.advance(ring_id, target)
        self.last_advance = (ring_id, target)
        return 'lost' if fault == 'lost' or status is None else status

    # What the checker sees.

    def removed(self, token, place):
        self.trail.setdefault(token, []).append(place)

    def overwritten(self, token):
        self.removed(token, 'ring_overwrite')

    def ring_blocker(self):
        """What stops a read at the ring's head: the first chunk already spans it."""
        for seq in range(self.pendant.read_seq, self.pendant.read_seq + READ_CHUNK):
            batch = self.pendant.batch_at(seq)
            if batch is None:
                break
            if batch.unreadable:
                return 'unreadable_batch'
            if batch.records[seq - batch.base].malformed:
                return 'malformed_record'
        return None

    def reader_stopped(self):
        """A read that cannot pass the head explains a later overwrite better than a full ring does."""
        blocker = self.ring_blocker()
        for token in self.pendant.tokens() if blocker else ():
            if blocker not in self.trail.get(token, ()):
                self.removed(token, blocker)

    def released(self, token):
        held = any(token in w.tokens for w in self.phone.wals.values())
        if not held and token not in self.server.tokens() and token not in self.excused:
            self.report(Violation(EARLY_RELEASE, 'pendant_released_unstored_audio'), token)

    def report(self, violation, token):
        self.found.setdefault(violation, []).append(token)
        self.gone.add(token)

    def check_deleted(self):
        present = {*self.pendant.tokens(), *self.phone.tokens(), *self.server.tokens()}
        for token in self.captured.keys() - present - self.gone - self.excused:
            causes = [place for place in self.trail.get(token, ()) if place not in ROUTINE]
            self.report(Violation(DELETED, causes[0] if causes else 'unexplained'), token)

    def check_stranded(self):
        home = self.server.home | self.server.heard
        for token in self.captured.keys() - home - self.gone - self.excused:
            self.report(Violation(STRANDED, self.why_stranded(token)), token)

    def why_stranded(self, token):
        for job in self.server.jobs.values():
            if token in job['tokens'] and job['state'] == 'held':
                return 'held_assignment'
        for wal in self.phone.wals.values():
            if token not in wal.tokens:
                continue
            if wal.transcript_only:
                return 'transcript_gap'
            if wal.status == 'too_old':
                if self.now - self.captured[token] > LOOKBACK:
                    return 'server_lookback'
                return 'unknown_clock_swept' if wal.start < EARLIEST else 'phone_clock_behind'
            if self.server.handback == 'conflict':
                return 'handback_conflict'
        return (self.ring_blocker() if token in self.pendant.tokens() else None) or 'unexplained'

    # Operations. Each is total: one that does not apply does nothing.

    def speak(self, count):
        for _ in range(count):
            token = len(self.captured)
            self.captured[token] = self.now
            self.pendant.capture(token)
        self.pendant.flush()  # timed_flush_due: at most a few seconds later.

    def connect(self, opt_in='ok', silent=False):
        if not self.pendant.connected:
            self.silent = silent
            self.phone.connect(opt_in)

    def disconnect(self):
        if self.pendant.connected:
            self.phone.disconnect()

    def kill(self):
        self.phone.kill()

    def restart(self):
        self.phone.restart()

    def flush(self):
        self.phone.flush()

    def ring_sync(self, fault='ok'):
        self.phone.ring_sync(fault)

    def upload(self, fault='ok'):
        self.phone.upload(fault)

    def work(self, fault='ok'):
        self.server.work(fault)

    def reconcile(self, fault='ok'):
        self.phone.reconcile(fault)

    def ack(self, fault):
        self.next_ack = fault

    def mark(self, fault):
        self.next_mark = fault

    def socket_state(self, up):
        self.socket = up

    def save_transcript(self):
        self.phone.release_by_transcript()

    def retain(self, low_disk):
        self.phone.retain(low_disk)

    def wait(self, days):
        self.now += days * DAY

    def phone_clock(self, offset_days):
        self.phone.offset = None if offset_days is None else offset_days * DAY

    def pendant_clock_lost(self):
        self.pendant.clock = None

    def card(self, ok):
        self.pendant.card_ok = ok
        self.pendant.drain()

    def new_ring_id(self):
        """Mount recovery that cannot prove continuity keeps the audio under a new id."""
        self.pendant.ring_id += 1

    def corrupt(self, position, header):
        """Bit rot in a committed batch: its header, or one record's packed length."""
        pendant = self.pendant
        unread = pendant.write_seq - pendant.read_seq
        if not unread:
            return
        seq = pendant.read_seq + position % unread
        batch = pendant.batch_at(seq)
        if batch is None or batch.base == pendant.current.base:
            return  # The tail batch is rewritten from memory.
        if header:
            batch.unreadable = True
            self.excused.update(r.token for r in batch.records)
        else:
            batch.records[seq - batch.base].malformed = True
            self.excused.add(batch.records[seq - batch.base].token)

    def handback(self, state):
        if self.server.handback == 'python':
            self.server.handback = state


def settle(world):
    """Faults stop. Every shipping retry path gets several turns, a day apart."""
    world.card(True)
    world.phone_clock(0)
    world.next_ack = world.next_mark = 'ok'
    for _ in range(4):
        world.kill() if world.phone.alive and not world.phone.ram else world.disconnect()
        world.restart()
        world.connect()
        for _ in range(2):
            world.flush()
            world.ring_sync()
            world.upload()
            world.work()
            world.reconcile()
        world.wait(1)


def run(operations, rules=Rules()):
    """Return the violations of one interleaving. Stops at nothing; attributes every token once."""
    world = World(rules)
    for name, *arguments in operations:
        getattr(world, name)(*arguments)
        world.check_deleted()
    settle(world)
    world.check_deleted()
    world.check_stranded()
    return world.found


# Weighted operations. Faults are rare enough that most of a run works.
MENU = (
    (22, lambda r: ('speak', r.randint(1, 9))),
    (10, lambda r: ('connect', r.choices(['ok', 'ack_lost', 'command_lost'], [8, 1, 1])[0], r.random() < 0.12)),
    (7, lambda r: ('disconnect',)),
    (4, lambda r: ('kill',)),
    (7, lambda r: ('restart',)),
    (8, lambda r: ('flush',)),
    (9, lambda r: ('ring_sync', r.choices(['ok', 'drop', 'kill'], [7, 2, 1])[0])),
    (9, lambda r: ('upload', r.choices(['ok', '503', '409', 'response_lost', 'offline'], [6, 1, 1, 1, 1])[0])),
    (7, lambda r: ('work', r.choices(['ok', 'lease_expired', 'failed', 'held'], [12, 3, 3, 1])[0])),
    (7, lambda r: ('reconcile', r.choices(['ok', 'duplicate', 'expired'], [5, 2, 1])[0])),
    (3, lambda r: ('ack', r.choice(['lost', 'duplicate', 'reordered']))),
    (2, lambda r: ('mark', r.choice(['drop', 'duplicate']))),
    (4, lambda r: ('socket_state', r.random() < 0.5)),
    (4, lambda r: ('save_transcript',)),
    (4, lambda r: ('retain', r.random() < 0.3)),
    (2, lambda r: ('wait', r.choices([1, 8, 61], [6, 3, 1])[0])),
    (3, lambda r: ('phone_clock', r.choices([0, None, -90], [5, 4, 1])[0])),
    (1, lambda r: ('pendant_clock_lost',)),
    (2, lambda r: ('card', r.random() < 0.7)),
    (1, lambda r: ('new_ring_id',)),
    (1, lambda r: ('corrupt', r.randint(0, CAPACITY - 1), r.random() < 0.5)),
    (1, lambda r: ('handback', r.choices(['parked', 'conflict'], [3, 1])[0])),
)
WEIGHTS = [weight for weight, _ in MENU]


def schedule(seed):
    """The operations of one seed. ``random.Random`` is stable across platforms for these calls."""
    source = random.Random(seed)
    operations = [('connect', 'ok', False)] if source.random() < 0.8 else []
    chosen = source.choices(MENU, WEIGHTS, k=source.randint(10, 70))
    return operations + [make(source) for _, make in chosen]


def shrink(operations, violation, rules=Rules()):
    """Smallest local reproduction: drop operations, then simplify arguments, until neither helps."""

    def fails(candidate):
        return violation in run(candidate, rules)

    operations = list(operations)
    changed = True
    while changed:
        changed = False
        size = max(1, len(operations) // 2)
        while size:
            index = 0
            while index < len(operations):
                candidate = operations[:index] + operations[index + size :]
                if fails(candidate):
                    operations, changed = candidate, True
                else:
                    index += size
            size //= 2
        for index in range(len(operations) - 1):
            (name, *_), (following, *_) = operations[index : index + 2]
            if name == following == 'speak':
                joined = ('speak', operations[index][1] + operations[index + 1][1])
                candidate = [*operations[:index], joined, *operations[index + 2 :]]
                if fails(candidate):
                    operations, changed = candidate, True
                    break
        for index, (name, *arguments) in enumerate(operations):
            for simpler in simpler_arguments(name, arguments):
                candidate = [*operations[:index], (name, *simpler), *operations[index + 1 :]]
                if candidate != operations and fails(candidate):
                    operations, changed = candidate, True
                    break
    return operations


def simpler_arguments(name, arguments):
    if name in ('speak', 'corrupt') and arguments[0] > (name == 'speak'):
        yield [arguments[0] // 2 or 1, *arguments[1:]] if name == 'speak' else [0, *arguments[1:]]
        yield [arguments[0] - 1, *arguments[1:]]
    if name == 'connect' and arguments != ['ok', False]:
        yield ['ok', False]
        yield ['ok', arguments[1]]
        yield [arguments[0], False]
    if name in ('ring_sync', 'upload', 'work', 'reconcile') and arguments != ['ok']:
        yield ['ok']
    if name == 'wait' and arguments[0] > 1:
        yield [1]


@dataclass
class Sweep:
    runs: int
    seconds: float
    tokens: int
    faults: Counter
    violating_runs: Counter  # Violation to the runs that hit it.
    first_seed: dict


def sweep(runs, first=0, rules=Rules()):
    started = time.perf_counter()
    result = Sweep(runs, 0.0, 0, Counter(), Counter(), {})
    for seed in range(first, first + runs):
        operations = schedule(seed)
        for operation in operations:
            result.faults[
                ' '.join(map(str, operation[:2] if operation[0] not in ('speak', 'corrupt') else operation[:1]))
            ] += 1
            result.tokens += operation[1] if operation[0] == 'speak' else 0
        for violation in run(operations, rules):
            result.violating_runs[violation] += 1
            result.first_seed.setdefault(violation, seed)
    result.seconds = time.perf_counter() - started
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--runs', type=int, default=10_000)
    parser.add_argument('--first-seed', type=int, default=0)
    parser.add_argument('--shrink', action='store_true', help='minimize the first run of each violation')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    result = sweep(args.runs, args.first_seed)
    rows = []
    for violation, count in sorted(result.violating_runs.items(), key=lambda item: -item[1]):
        row = {'kind': violation.kind, 'cause': violation.cause, 'runs': count, 'seed': result.first_seed[violation]}
        if args.shrink:
            row['operations'] = shrink(schedule(row['seed']), violation)
        rows.append(row)
    if args.json:
        report = {'runs': result.runs, 'seconds': round(result.seconds, 2), 'tokens': result.tokens}
        print(json.dumps({**report, 'violations': rows}, indent=2))
    else:
        print(f'{result.runs} runs, {result.tokens} tokens, {result.seconds:.1f}s')
        for row in rows:
            print(f"{row['runs']:6d}  {row['kind']:<15} {row['cause']:<32} seed {row['seed']}")
            for operation in row.get('operations', ()):
                print(f'            {operation}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
