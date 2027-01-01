"""The follow-up scan split by age, and the two follow-up pushes: three arms on the whole chain.

Arms, each in a world of its own on its own Firestore emulator, with the same old stock and the same load:

- ``A``: today. The follow-up discovery read runs on every serving pass of every process.
- ``B``: that read paced to the interval and nothing else
  (``BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS``, the way ``push_pace`` reads it).
- ``C``: the same pace, plus rule ``batch_followup_recent_read`` (the read of recent commits, on the
  serving maintenance leader) and rule ``batch_followup_push`` for the cohort accounts.
- ``D`` (only when asked for with ``--arms``): arm A's read on every pass with arm C's two rules on, the
  state between switching the rules on and pacing the read.

Rule ``commit_wake`` is on for the cohort accounts in every arm and rule ``batch_scan_pace`` is off in
every arm, so the first scan (the projection sweep) reads on every pass everywhere and only the follow-up
step differs.

What runs is the harness of ``tests/integration/test_batch_push_wakes_whole_chain_firestore.py``: the
production pump with a scripted GPU, several writing instances running ``start_serving_from_env`` and the
real commit-wake route, a private ``redis-server``. Vendors and artifact storage are not real.

Old stock. ``stock_cycles`` times nineteen accounts, each with one upload of 2 to 20 units whose last
unit never gets a result: the others are committed and written and then stay unfinished, so a follow-up
attempt on any of them answers ``incomplete``. Once the instances have written them, their commit stamps
are spread over thirteen days (``collect.backdate_stock``) and every instance is replaced by a new
process, so that each process's cursor starts at its own point of an aged stock, as in production. The
counters therefore start at zero after the seeding.

Phases, in every arm, in this order:

1. ``steady``: nothing is admitted. Database reads and writes of the instances, by origin.
2. ``healthy``: cohort and other accounts upload; every wake arrives.
3. ``lost``: the worker's wakes go to a port nothing listens on.
4. ``crash``: wakes go to one instance that is not the maintenance leader and whose follow-ups are held
   in memory (``stall_followups``); it is killed (SIGKILL) once it has written the text, and a new
   process takes its place. The other instances' serving passes are held from the uploads to the kill
   (seconds), so that the victim alone writes the text and the follow-ups it holds are really lost.
   Among the uploads it wrote is the first of three ``dup`` accounts; after the kill each of those
   accounts uploads the same audio again (a duplicate unit that must wait for its source row) and one
   more unit behind it.
5. ``crash_leader``: the same crash with the maintenance leader as the victim.
6. ``claim``: a process that is not the maintenance leader is killed while it is inside follow-up
   attempts and holds their rows' claims (``crash_in_claim``). The claim outlives the process by up to
   its lease, so every other attempt on those rows answers ``claim_busy`` until then. Four attempts are
   stopped that way (the process's four slots): two on plain uploads and two on source rows that a
   duplicate upload, admitted after the kill, waits on. The uploads behind them are only queued in the
   killed process's memory, as in ``crash``; a third source row is left to close before the kill.
7. ``claim_leader``: the same with the maintenance leader as the victim.

A crash phase ends when every unit of it is closed or at ``crash_cap``; a unit still open then is
reported as not recovered within the cap, never dropped.

``real`` runs production's durations (serving pass every 20 s, pace 300 s, the recent window 90 s to
15 min, leases 60 s). ``smoke`` compresses them five to tenfold on a small stock: it checks the driver and
is not a measurement.

Run (starts one emulator per arm on a free loopback port; needs Java, the Firestore emulator jar and
``redis-server``):

    python -m testing.batch_push_chain.followup_study run --mode real --out <dir>
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field, replace
import glob
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback

import redis

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_emulator_proof_key_32_bytes_ok')  # pragma: allowlist secret
os.environ.setdefault('OPENAI_API_KEY', 'fake-key-for-hermetic-tests')

from testing.batch_push_chain import collect as rows  # noqa: E402 - the environment above comes first
from testing.batch_push_chain.common import PUSH_RULES, RULES  # noqa: E402
from testing.batch_push_chain.plans import COMPRESSED, PRODUCTION, Timing, account, owner_id, unit  # noqa: E402
from testing.batch_push_chain.stack import Instance, Stack, World, free_port, listening, wait_for  # noqa: E402

INTERVAL_SETTING = 'BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS'
ARMS = {
    'A': {'paced': False, 'recent': False, 'push': False},
    'B': {'paced': True, 'recent': False, 'push': False},
    'C': {'paced': True, 'recent': True, 'push': True},
    # Today's interval with both rules on: the state between switching the rules on and pacing the read.
    # Not in the default run; ask for it with ``--arms``.
    'D': {'paced': False, 'recent': True, 'push': True},
}
# The phases that kill a process inside follow-up attempts: phase -> the victim is the maintenance leader.
CLAIM_PHASES = {'claim': False, 'claim_leader': True}
DAY = 86400.0
READS = 'omi_firestore_billed_reads_by_origin_total'
WRITES = 'omi_firestore_billed_writes_by_origin_total'


@dataclass(frozen=True)
class Shape:
    """Durations and sizes of one mode, seconds and counts."""

    name: str
    timing: Timing
    interval: float  # the follow-up discovery pace of arms B and C
    values: dict  # per-instance harness values for compressed time (``instance`` lists them)
    instances: int
    seeders: int  # instances that only write the old stock, stopped before the measuring
    seed_tick: float  # their serving pass, in every mode
    stock_cycles: int  # nineteen accounts each: 190 old unfinished rows a cycle
    seed_cap: float
    steady: float
    healthy_on: int
    healthy_off: int
    healthy_units: int
    healthy_spacing: float
    healthy_window: float
    lost_spacing: float
    lost_window: float
    crash_spacing: float
    written_cap: float
    hold_before_kill: float
    settle: float  # from the kill to the duplicate uploads
    fresh_after: float
    crash_cap: float
    poll: float

    @property
    def stock_rows(self) -> int:
        return self.stock_cycles * sum(size - 1 for size in range(2, 21))


REAL = Shape(
    name='real',
    timing=PRODUCTION,
    interval=300.0,
    values={},
    instances=4,
    seeders=1,
    seed_tick=2.0,
    stock_cycles=27,  # 5,130 rows
    seed_cap=7200.0,
    steady=600.0,
    healthy_on=8,
    healthy_off=4,
    healthy_units=6,
    healthy_spacing=25.0,
    healthy_window=600.0,
    lost_spacing=10.0,
    lost_window=300.0,
    crash_spacing=2.0,
    written_cap=90.0,
    hold_before_kill=5.0,
    settle=25.0,
    fresh_after=2.0,
    crash_cap=1800.0,
    poll=2.0,
)
SMOKE = Shape(
    name='smoke',
    timing=COMPRESSED,
    interval=30.0,
    # ``claim_lease``: the advisory claim's 300 s by the same five as ``time_scale``.
    values={'lease_ttl': 6.0, 'time_scale': 5.0, 'backoff_base': 6.0, 'claim_lease': 60.0},
    instances=4,
    seeders=1,
    seed_tick=2.0,
    stock_cycles=2,
    seed_cap=600.0,
    steady=60.0,
    healthy_on=3,
    healthy_off=1,
    healthy_units=3,
    healthy_spacing=3.0,
    healthy_window=60.0,
    lost_spacing=2.0,
    lost_window=40.0,
    crash_spacing=0.5,
    written_cap=40.0,
    hold_before_kill=1.0,
    settle=3.0,
    fresh_after=0.5,
    crash_cap=240.0,
    poll=0.5,
)
SHAPES = {'real': REAL, 'smoke': SMOKE}


def study_plan(run: str, shape: Shape) -> dict:
    owners: list[dict] = [
        {'id': owner_id(run, 'stuck', False, index), 'kind': 'stuck', 'old': 1, 'units': 2 + index % 19}
        for index in range(shape.stock_cycles * 19)
    ]
    units: list[dict] = []
    made = [0]

    def accounts(count: int, admitted: bool = True) -> list[str]:
        ids = [owner_id(run, 'clean', admitted, made[0] + index) for index in range(count)]
        made[0] += count
        owners.extend({'id': uid, 'kind': 'clean'} for uid in ids)
        return ids

    def load(ids: list[str], phase: str, per: int, spacing: float, gate: str = '') -> None:
        for slot, uid in enumerate(ids):
            for entry in account(uid, 'clean', shape.timing, units=per, start=0.3 * slot, spacing=spacing):
                entry.update(phase=phase)
                if gate:
                    entry.update(gate=gate)
                units.append(entry)

    healthy = accounts(shape.healthy_on) + accounts(shape.healthy_off, admitted=False)
    load(healthy, 'healthy', shape.healthy_units, shape.healthy_spacing)
    load(accounts(4), 'lost', 3, shape.lost_spacing, gate='lost')
    load(accounts(6), 'crash', 2, shape.crash_spacing, gate='crash')
    capture = time.time() - 60.0
    for uid in accounts(3):
        # The same audio twice (one exact-source identity, one capture time), then a later unit behind it.
        key = hashlib.sha256(f'{uid}:source'.encode()).hexdigest()
        same = {'phase': 'dup', 'fixed_capture': capture, 'source_key': key}
        units.append(unit(uid, 'clean', 0.0, 0.0, role='canonical', gate='crash', **same))
        units.append(unit(uid, 'clean', 0.0, 0.0, role='racer', gate='dup', **same))
        units.append(
            unit(
                uid, 'clean', shape.fresh_after, 0.0, role='fresh', gate='dup', phase='dup', fixed_capture=capture + 15
            )
        )
    load(accounts(6), 'crash_leader', 2, shape.crash_spacing, gate='crash_leader')
    for phase in CLAIM_PHASES:
        # Source rows first, so that their follow-ups are the first to take the victim's slots, then the
        # plain uploads. ``stall`` marks the four units (two of each kind) whose attempt the victim is
        # stopped inside; the third source row runs as usual and closes before the kill.
        for index, uid in enumerate(accounts(3)):
            key = hashlib.sha256(f'{uid}:source'.encode()).hexdigest()
            same = {'phase': f'{phase}_dup', 'fixed_capture': capture, 'source_key': key}
            units.append(unit(uid, 'clean', 0.0, 0.0, role='canonical', gate=phase, stall=index < 2, **same))
            units.append(unit(uid, 'clean', 0.0, 0.0, role='racer', gate=f'{phase}_dup', **same))
            units.append(
                unit(
                    uid,
                    'clean',
                    shape.fresh_after,
                    0.0,
                    role='fresh',
                    gate=f'{phase}_dup',
                    phase=f'{phase}_dup',
                    fixed_capture=capture + 15,
                )
            )
        for slot, uid in enumerate(accounts(3)):
            start = shape.crash_spacing + 0.3 * slot
            pair = account(uid, 'clean', shape.timing, units=2, start=start, spacing=shape.crash_spacing)
            for index, entry in enumerate(pair):
                entry.update(phase=phase, gate=phase, stall=index == 0 and slot < 2)
                units.append(entry)
    return {'owners': owners, 'units': units}


def log(arm: str, message: str) -> None:
    print(f'{time.strftime("%H:%M:%S")} arm {arm}: {message}', flush=True)


@dataclass
class Ledger:
    """Counters of every writing instance the world has had since the measuring began, summed.

    A killed process's counters are taken right before the kill and kept."""

    world: World
    kept: dict[str, dict] = field(default_factory=dict)
    members: list[Instance] = field(default_factory=list)

    def note(self, item: Instance) -> None:
        self.kept[item.name] = item.metrics()

    def total(self) -> dict[str, float]:
        for item in self.members:
            if not item.stopped:
                self.note(item)
        summed: dict[str, float] = {}
        for snapshot in self.kept.values():
            for name, labels, value in snapshot['samples']:
                key = json.dumps([name, sorted(labels.items())])
                summed[key] = summed.get(key, 0.0) + value
        worker = self.world.workers[-1].state().get('firestore') or {}
        for kind, value in worker.items():
            summed[json.dumps([f'worker_{kind}', []])] = float(value)
        return summed


def delta(before: dict[str, float], after: dict[str, float]) -> dict[str, float]:
    return {key: after[key] - before.get(key, 0.0) for key in sorted(after) if after[key] != before.get(key, 0.0)}


def by_label(change: dict[str, float], metric: str, *labels: str) -> dict[str, float]:
    found: dict[str, float] = {}
    for key, value in change.items():
        name, pairs = json.loads(key)
        if name == metric:
            values = dict(pairs)
            label = '/'.join(str(values.get(wanted, '')) for wanted in labels)
            found[label] = found.get(label, 0.0) + value
    return dict(sorted(found.items()))


def digest(change: dict[str, float]) -> dict:
    """What the report reads from the counters that moved between two instants."""
    reads, writes = by_label(change, READS, 'origin'), by_label(change, WRITES, 'origin')
    return {
        'reads_by_origin': reads,
        'writes_by_origin': writes,
        'reads': sum(reads.values()),
        'writes': sum(writes.values()),
        'worker_reads': by_label(change, 'worker_reads').get('', 0.0),
        'worker_writes': by_label(change, 'worker_writes').get('', 0.0),
        'followup_outcomes_by_source': by_label(
            change, 'omi_batch_pipeline_projection_followup_outcomes_by_source_total', 'source', 'outcome'
        ),
        'text_to_closed_count_by_source': by_label(change, 'omi_batch_pipeline_text_to_closed_seconds_count', 'source'),
        'text_to_closed_sum_by_source': by_label(change, 'omi_batch_pipeline_text_to_closed_seconds_sum', 'source'),
        'recent_reads': by_label(change, 'omi_batch_pipeline_followup_recent_reads_total', 'outcome'),
        'recent_rows': by_label(change, 'omi_batch_pipeline_followup_recent_rows_total', 'outcome'),
        'pushes': by_label(change, 'omi_batch_pipeline_followup_push_total', 'push', 'outcome'),
        'source_reuse': by_label(change, 'omi_batch_pipeline_source_reuse_total', 'event'),
    }


def live(world: World) -> list[Instance]:
    return [item for item in world.instances if not item.stopped]


def start_instances(world: World, shape: Shape, count: int) -> list[Instance]:
    started = []
    for index in range(count):
        if index:
            time.sleep(shape.timing.pass_period / count)  # instances of a fleet do not tick in phase
        started.append(world.start_instance(faults=dict(shape.values)))
    world.wait_instances()
    return started


def wait_closed(client, sids: list[str], until: float, poll: float) -> dict[str, dict]:
    """Poll the named units until all are closed or the wall time ``until``; returns their last stamps."""
    while True:
        found = rows.unit_rows(client, sids)
        if all(isinstance(found[sid].get('closed_at'), (int, float)) for sid in sids) or time.time() >= until:
            return found
        time.sleep(poll)


class Awake:
    """Seconds the machine slept since this was made: the wall clock runs through a sleep, the monotonic
    clock does not. A phase that slept is reported as such; its durations are not measurements."""

    def __init__(self):
        self.wall, self.steady = time.time(), time.monotonic()

    def asleep(self) -> float:
        return round(max(0.0, (time.time() - self.wall) - (time.monotonic() - self.steady)), 1)


def leader_of(world: World) -> Instance | None:
    leading = [item for item in live(world) if item.state().get('leads')]
    return leading[0] if len(leading) == 1 else None


def crash(world: World, shape: Shape, ledger: Ledger, client, plan: dict, arm: str, phase: str, lead: bool) -> dict:
    """One crash phase: wakes to the victim, its follow-ups held, kill, replacement, wait for the closes."""
    first = [made for made in plan['units'] if made.get('gate') == phase]
    later = [made for made in plan['units'] if made.get('gate') == 'dup'] if phase == 'crash' else []
    wait_for(lambda: leader_of(world) is not None, 6 * shape.timing.pass_period + 90, 'one maintenance leader')
    leader = leader_of(world)
    victim = leader if lead else next(item for item in live(world) if item is not leader)
    log(arm, f'{phase}: victim {victim.name} (leader is {leader.name})')
    victim.fault('stall_followups', True)
    world.route_wakes('first', [victim.port])
    # Only the victim writes these units: a survivor whose sweep met them in the same second would owe
    # their follow-ups itself, and nothing would be lost. The survivors' next pass waits for the kill.
    others = [item for item in live(world) if item is not victim]
    for item in others:
        item.fault('pause_passes', True)
    if later:
        rows.own_artifacts(client, [made for made in first + later if made.get('source_key')])
    before = ledger.total()
    began, awake = time.time(), Awake()
    world.go(phase)
    sids = [made['sid'] for made in first]

    def written() -> bool:
        found = rows.unit_rows(client, sids)
        return all(isinstance(found[sid].get('written_at'), (int, float)) for sid in sids)

    try:
        wait_for(written, shape.written_cap, f'{phase}: text of every unit written', every=shape.poll / 2)
    except TimeoutError:
        log(arm, f'{phase}: not every unit was written before the kill')
    time.sleep(shape.hold_before_kill)
    held = victim.state()
    ledger.note(victim)
    at_kill = rows.unit_rows(client, sids)
    world.kill_instance(victim)
    killed = time.time()
    for item in others:
        item.fault('pause_passes', False)
    lost = [sid for sid in sids if at_kill[sid].get('written_at') and not at_kill[sid].get('closed_at')]
    log(arm, f'{phase}: killed {victim.name}; {len(lost)} of {len(sids)} uploads written and not closed')
    ledger.members.append(world.start_instance(faults=dict(shape.values)))
    world.wait_instances()
    world.route_wakes('random', [item.port for item in live(world)])
    if later:
        time.sleep(shape.settle)
        world.go('dup')
    every = sids + [made['sid'] for made in later]
    found = wait_closed(client, every, killed + shape.crash_cap, shape.poll)
    ended = time.time()
    time.sleep(shape.timing.pass_period)  # the pass that follows the last close, for the counters
    change = delta(before, ledger.total())
    open_ = [sid for sid in every if not found[sid].get('closed_at')]
    log(arm, f'{phase}: {len(every) - len(open_)} of {len(every)} closed {ended - killed:.0f} s after the kill')
    return {
        'victim': victim.name,
        'victim_led': victim is leader,
        'victim_state': {name: held.get(name) for name in ('followups_running', 'followups_queued', 'stalled_rows')},
        'began': began,
        'killed': killed,
        'ended': ended,
        'lost': lost,
        'not_closed_within_cap': open_,
        'cap_seconds': shape.crash_cap,
        'asleep_seconds': awake.asleep(),
        'counters': digest(change),
    }


def crash_in_claim(
    world: World, shape: Shape, ledger: Ledger, client, plan: dict, arm: str, phase: str, lead: bool
) -> dict:
    """One kill inside follow-up attempts: the victim dies holding the claims of the ``stall`` units.

    As ``crash``: wakes go to the victim alone and the other instances' passes are held until the kill,
    so the victim writes the text and starts every follow-up. Its attempts on the ``stall`` units stop
    at their first read, after the claim is taken (``instance._stall_in_claim``); they fill its slots,
    so the follow-ups of the uploads behind them wait in its memory. What Redis holds for each claim is
    read before and after the kill and then on every poll, until the token of the dead process is gone."""
    first = [made for made in plan['units'] if made.get('gate') == phase]
    later = [made for made in plan['units'] if made.get('gate') == f'{phase}_dup']
    stall = [made['sid'] for made in first if made.get('stall')]
    wait_for(lambda: leader_of(world) is not None, 6 * shape.timing.pass_period + 90, 'one maintenance leader')
    leader = leader_of(world)
    victim = leader if lead else next(item for item in live(world) if item is not leader)
    log(arm, f'{phase}: victim {victim.name} pid {victim.pid} (leader is {leader.name})')
    victim.fault('stall_in_claim', True, json.dumps(stall))
    world.route_wakes('first', [victim.port])
    others = [item for item in live(world) if item is not victim]
    for item in others:
        item.fault('pause_passes', True)
    rows.own_artifacts(client, [made for made in first + later if made.get('source_key')])
    before = ledger.total()
    began, awake = time.time(), Awake()
    world.go(phase)
    sids = [made['sid'] for made in first]

    def written() -> bool:
        found = rows.unit_rows(client, sids)
        return all(isinstance(found[sid].get('written_at'), (int, float)) for sid in sids)

    def inside() -> bool:
        return set(stall) <= set(victim.state()['stalled_in_claim'])

    for condition, what in (
        (written, 'text of every unit written'),
        (inside, 'the victim inside every chosen attempt'),
    ):
        try:
            wait_for(condition, shape.written_cap, f'{phase}: {what}', every=shape.poll / 2)
        except TimeoutError:
            log(arm, f'{phase}: not reached before the kill: {what}')
    time.sleep(shape.hold_before_kill)
    held = victim.state()
    victim_attempts = victim.attempts()
    ledger.note(victim)
    at_kill = rows.unit_rows(client, sids)
    claimed = held['stalled_in_claim']  # unit -> key, token, since: the attempts the victim is inside
    store = redis.Redis(
        host='127.0.0.1', port=world.stack.redis_port, db=world.redis_db, socket_timeout=2.0, decode_responses=True
    )

    def in_redis() -> dict[str, dict]:
        return {
            sid: {'value': store.get(entry['key']), 'seconds_left': store.pttl(entry['key']) / 1000.0}
            for sid, entry in claimed.items()
        }

    try:
        claims_before = in_redis()
        world.kill_instance(victim)
        killed = time.time()
        dead = not world.stack.alive(victim.pid)
        claims_after = in_redis()
        for item in others:
            item.fault('pause_passes', False)
        kinds = {}
        for sid in sids:
            row = at_kill[sid]
            kinds[sid] = (
                'claim_held'
                if sid in claimed
                else (
                    'closed_before_kill'
                    if row.get('closed_at')
                    else 'lost_in_memory' if row.get('written_at') else 'unwritten'
                )
            )
        lost = [sid for sid in sids if at_kill[sid].get('written_at') and not at_kill[sid].get('closed_at')]
        for sid, entry in claimed.items():
            log(
                arm,
                f'{phase}: claim {entry["key"]} token {entry["token"]} taken by pid {held["pid"]} '
                f'{killed - entry["since"]:.1f} s before the kill; in Redis after the kill: '
                f'{claims_after[sid]["value"]}, {claims_after[sid]["seconds_left"]:.0f} s left; '
                f'pid {victim.pid} alive: {not dead}',
            )
        log(
            arm,
            f'{phase}: killed {victim.name} inside {len(claimed)} attempts; {len(lost)} of {len(sids)} uploads '
            f'written and not closed',
        )
        ledger.members.append(world.start_instance(faults=dict(shape.values)))
        world.wait_instances()
        world.route_wakes('random', [item.port for item in live(world)])
        if later:
            time.sleep(shape.settle)
            world.go(f'{phase}_dup')
        every = sids + [made['sid'] for made in later]
        gone: dict[str, float] = {}
        while True:
            found = rows.unit_rows(client, every)
            now = time.time()
            for sid, entry in claimed.items():
                if sid not in gone and store.get(entry['key']) != entry['token']:
                    gone[sid] = now - killed
            if all(isinstance(found[sid].get('closed_at'), (int, float)) for sid in every):
                break
            if now >= killed + shape.crash_cap:
                break
            time.sleep(shape.poll)
        ended = time.time()
        time.sleep(shape.timing.pass_period)  # the pass that follows the last close, for the counters
        claims_end = in_redis()
    finally:
        store.close()
    change = delta(before, ledger.total())
    wanted = set(every)
    attempts = [dict(entry, instance=victim.name) for entry in victim_attempts['ended'] if entry['sid'] in wanted]
    for item in live(world):
        attempts += [dict(entry, instance=item.name) for entry in item.attempts()['ended'] if entry['sid'] in wanted]
    attempts.sort(key=lambda entry: entry['ended'])
    open_ = [sid for sid in every if not found[sid].get('closed_at')]
    now_leads = leader_of(world)
    log(arm, f'{phase}: {len(every) - len(open_)} of {len(every)} closed {ended - killed:.0f} s after the kill')
    return {
        'victim': victim.name,
        'victim_pid': victim.pid,
        'victim_led': victim is leader,
        'victim_dead_after_kill': dead,
        'leader_at_start': leader.name,
        'leader_at_end': None if now_leads is None else now_leads.name,
        'victim_state': {
            name: held.get(name) for name in ('pid', 'followups_running', 'followups_queued', 'claims_held')
        },
        'running_at_kill': {sid: entry for sid, entry in victim_attempts['running'].items() if sid in wanted},
        'claims': {
            sid: {
                **entry,
                'redis_before_kill': claims_before[sid],
                'redis_after_kill': claims_after[sid],
                'redis_at_end': claims_end[sid],
                'held_by_victim_after_kill': entry['token'] is not None
                and claims_after[sid]['value'] == entry['token'],
                'gone_seconds_after_kill': gone.get(sid),
            }
            for sid, entry in claimed.items()
        },
        'kinds': kinds,
        'rows_at_kill': at_kill,
        'rows_at_end': found,
        'attempts': attempts,
        'began': began,
        'killed': killed,
        'ended': ended,
        'lost': lost,
        'not_closed_within_cap': open_,
        'cap_seconds': shape.crash_cap,
        'asleep_seconds': awake.asleep(),
        'counters': digest(change),
    }


def run_arm(arm: str, shape: Shape, root: Path, seed_only: bool = False) -> dict:
    spec = ARMS[arm]
    timing = shape.timing
    stack = Stack(root, fork=True).start()
    try:
        plan = study_plan(stack.run, shape)
        settings = {**timing.settings(), INTERVAL_SETTING: str(shape.interval if spec['paced'] else 0)}
        rules = RULES + (PUSH_RULES if spec['push'] else ())
        # ``pace=False`` in every arm on purpose: that argument is rule ``batch_scan_pace``, which also
        # paces the projection sweep. A paced arm is paced through INTERVAL_SETTING above, the setting
        # ``push_pace.followup_interval_seconds`` reads with the rule off, so only the follow-up step
        # differs between arms.
        world = stack.world(
            f'arm-{arm.lower()}', rules=rules, pace=False, recent=spec['recent'], settings=settings, tick=timing.tick
        )
        marks = {'begin': time.time()}
        # Seeding: the worker commits the whole stock with no instance up, then seeding instances on a
        # short tick write it. Both orders of work contend for the emulator's collection locks otherwise.
        worker = world.start_worker(plan)
        world.wait_worker(worker, shape.seed_cap)
        marks['seeded'] = time.time()
        log(arm, f'seeded {worker.state().get("seeded")} in {marks["seeded"] - marks["begin"]:.0f} s')
        with closing(rows.client_for(world.project)) as client:
            seen: dict = {}

            def stock(written: bool) -> bool:
                seen.clear()
                seen.update(rows.stock(client))
                return sum(seen.values()) - (seen.get('unwritten', 0) if written else 0) >= shape.stock_rows

            # The merge commits at most 16 old rows of an account ahead of their writing
            # (``merge_catch_up_depth``), so the largest uploads finish committing only once instances
            # write: start those when the count stops growing.
            last = {'count': -1, 'at': time.monotonic()}

            def committed() -> bool:
                stock(False)
                count = sum(seen.values())
                if count != last['count']:
                    last.update(count=count, at=time.monotonic())
                return count >= shape.stock_rows or time.monotonic() - last['at'] > 30

            wait_for(committed, shape.seed_cap, f'{shape.stock_rows} old rows committed', every=5 * shape.poll)
            marks['stock_committed'] = time.time()
            log(arm, f'{last["count"]} old rows committed in {marks["stock_committed"] - marks["seeded"]:.0f} s')
            # Seeding instances: a short tick, the follow-up discovery read on every pass, and their
            # follow-ups held back until the text is written, so the walks that write and the attempts
            # that ready the rows do not contend for the emulator's locks. They are stopped before the
            # measuring; the stock they leave is the same in every arm: written, and every row ``ready``.
            world.tick, world.settings = shape.seed_tick, {**settings, INTERVAL_SETTING: '0'}
            seeders = [
                world.start_instance(faults={**shape.values, 'stall_followups': True}) for _ in range(shape.seeders)
            ]
            world.wait_instances()
            world.tick, world.settings = timing.tick, settings
            wait_for(lambda: stock(True), shape.seed_cap, f'{shape.stock_rows} old rows written', every=5 * shape.poll)
            marks['stock_written'] = time.time()
            log(arm, f'old stock written in {marks["stock_written"] - marks["stock_committed"]:.0f} s: {dict(seen)}')
            for item in seeders:
                item.fault('stall_followups', False)
            wait_for(
                lambda: stock(True) and seen.get('ready', 0) >= shape.stock_rows,
                shape.seed_cap,
                'every old row attempted once',
                every=5 * shape.poll,
            )
            marks['stock_ready'] = time.time()
            log(arm, f'old stock ready in {marks["stock_ready"] - marks["stock_written"]:.0f} s: {dict(seen)}')
            with ThreadPoolExecutor(max_workers=len(seeders)) as pool:
                list(pool.map(world.stop_instance, seeders))
            if seed_only:
                return {'arm': arm, 'marks': marks, 'stock': dict(seen)}
            moved = rows.backdate_stock(client, span=13 * DAY, newest_age=3600.0)
            ledger = Ledger(world, members=start_instances(world, shape, shape.instances))
            world.route_wakes('random', [item.port for item in live(world)])
            # Every new process has made its first follow-up discovery read and a serving pass after it.
            wait_for(
                lambda: all(
                    item.state()['followup_last_read_age'] is not None and item.state()['passes']['count'] >= 2
                    for item in live(world)
                ),
                10 * timing.pass_period + 60,
                'first passes of the measured instances',
            )
            wait_for(lambda: leader_of(world) is not None, 6 * timing.pass_period + 90, 'one maintenance leader')
            log(arm, f'{moved} rows backdated; {len(live(world))} new instances; leader {leader_of(world).name}')
            phases: dict[str, dict] = {}

            def keep() -> None:
                # What is measured so far, so that an interrupted arm still leaves its finished phases.
                (root / 'phases.partial.json').write_text(json.dumps({'arm': arm, 'phases': phases}, indent=1))

            def window(name: str, seconds: float, sids: list[str], start=None) -> None:
                before, began, awake = ledger.total(), time.time(), Awake()
                if start is not None:
                    start()
                found = wait_closed(client, sids, began + seconds, shape.poll) if sids else {}
                closed = time.time()
                time.sleep(max(0.0, began + seconds - time.time()))
                phases[name] = {
                    'began': began,
                    'seconds': time.time() - began,
                    'all_closed_after': closed - began if sids else None,
                    'not_closed_in_window': [sid for sid in sids if not found[sid].get('closed_at')],
                    'counters': digest(delta(before, ledger.total())),
                    'asleep_seconds': awake.asleep(),
                }
                keep()
                log(arm, f'{name}: reads {phases[name]["counters"]["reads"]:.0f}, writes '
                         f'{phases[name]["counters"]["writes"]:.0f} in {phases[name]["seconds"]:.0f} s')  # fmt: skip

            of = lambda phase: [made['sid'] for made in plan['units'] if made.get('phase') == phase]
            window('steady', shape.steady, [])
            window('healthy', shape.healthy_window, of('healthy'), start=world.go)

            def lose() -> None:
                world.route_wakes('unreachable')
                world.go('lost')

            window('lost', shape.lost_window, of('lost'), start=lose)
            world.route_wakes('random', [item.port for item in live(world)])
            phases['crash'] = crash(world, shape, ledger, client, plan, arm, 'crash', lead=False)
            keep()
            phases['crash_leader'] = crash(world, shape, ledger, client, plan, arm, 'crash_leader', lead=True)
            keep()
            for name, lead in CLAIM_PHASES.items():
                try:
                    phases[name] = crash_in_claim(world, shape, ledger, client, plan, arm, name, lead)
                except Exception as error:
                    # What the arm measured before this phase is still collected and reported.
                    log(arm, f'{name}: failed: {type(error).__name__}: {error}')
                    phases[name] = {'error': f'{type(error).__name__}: {error}', 'trace': traceback.format_exc()}
                    for item in live(world):
                        item.fault('pause_passes', False)
                        item.fault('stall_in_claim', False)
                    world.route_wakes('random', [item.port for item in live(world)])
                keep()
            totals = digest(ledger.total())
            states = [{'name': item.name, **item.state()} for item in live(world)]
            stock_end = dict(rows.stock(client))
            dispositions = {
                sid: found.get('disposition')
                for sid, found in rows.unit_rows(client, [made['sid'] for made in plan['units']]).items()
            }
        load = {'owners': [owner for owner in plan['owners'] if owner['kind'] != 'stuck'], 'units': plan['units']}
        stored = rows.collect(world.project, load)
        for worker in world.workers:
            world.stop_worker(worker)
        with ThreadPoolExecutor(max_workers=shape.instances) as pool:
            list(pool.map(world.stop_instance, live(world)))
        extra = {made['sid']: made for made in plan['units']}
        for record in stored['units']:
            record['phase'] = extra[record['sid']].get('phase')
            record['copies'] = stored['text'][record['owner']]['by_unit'].get(record['sid'], 0)
            record['disposition'] = dispositions.get(record['sid'])
        return {
            'arm': arm,
            'mode': shape.name,
            'spec': spec,
            'interval': shape.interval if spec['paced'] else 0,
            'instances': shape.instances,
            'stock_rows': shape.stock_rows,
            'stock_at_end': stock_end,
            'marks': marks,
            'phases': phases,
            'totals_since_measuring_began': totals,
            'units': stored['units'],
            'final_states': states,
        }
    finally:
        stack.stop()


def emulator_jar() -> str:
    named = os.environ.get('FIRESTORE_EMULATOR_JAR')
    found = sorted(glob.glob(str(Path.home() / '.cache/firebase/emulators/cloud-firestore-emulator-*.jar')))
    if not named and not found:
        raise RuntimeError('no Firestore emulator jar: set FIRESTORE_EMULATOR_JAR')
    return named or found[-1]


def run_all(shape: Shape, out: Path, arms: list[str], seed_only: bool = False) -> None:
    """One emulator and one arm process per arm, side by side; each arm writes ``<out>/<arm>/arm.json``."""
    java = os.environ.get('JAVA') or shutil.which('java')
    if java is None:
        raise RuntimeError('java is required for the Firestore emulator: set JAVA')
    jar = emulator_jar()
    out.mkdir(parents=True, exist_ok=True)
    emulators: list[subprocess.Popen] = []
    try:
        hosts = {}
        for arm in arms:
            port = free_port()
            (out / arm).mkdir(exist_ok=True)
            emulators.append(
                subprocess.Popen(
                    [java, '-Xmx4g', '-jar', jar, '--host=127.0.0.1', f'--port={port}'],
                    stdout=open(out / arm / 'emulator.log', 'ab'),
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            )
            hosts[arm] = port
        for arm, port in hosts.items():
            wait_for(lambda port=port: listening(port), 60, f'Firestore emulator of arm {arm}')

        def one(arm: str) -> int:
            env = dict(
                os.environ, FIRESTORE_EMULATOR_HOST=f'127.0.0.1:{hosts[arm]}', GOOGLE_CLOUD_PROJECT='demo-followup'
            )
            command = [sys.executable, '-m', 'testing.batch_push_chain.followup_study', 'arm']
            command += [
                '--arm',
                arm,
                '--mode',
                shape.name,
                '--out',
                str(out),
                '--stock-cycles',
                str(shape.stock_cycles),
            ]
            command += ['--seeders', str(shape.seeders), '--seed-tick', str(shape.seed_tick)]
            command += ['--seed-only'] if seed_only else []
            with open(out / arm / 'arm.log', 'ab') as stream:
                return subprocess.run(command, env=env, stdout=stream, stderr=subprocess.STDOUT).returncode

        with ThreadPoolExecutor(max_workers=len(arms)) as pool:
            codes = dict(zip(arms, pool.map(one, arms)))
        print(json.dumps({'out': str(out), 'exit_codes': codes}), flush=True)
        failed = sorted(arm for arm, code in codes.items() if code != 0)
        if failed:
            # An arm that died leaves no ``arm.json``: the run must not read as a finished study.
            raise SystemExit(f'arms failed: {", ".join(failed)} (see <out>/<arm>/arm.log)')
    finally:
        for process in emulators:
            process.terminate()
        for process in emulators:
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                process.kill()


def spread(values: list[float]) -> str:
    if not values:
        return 'none'
    made = rows.summary(values)
    return f'{made["median"]:.1f} / {made["p90"]:.1f} / {made["max"]:.1f} (n={made["n"]})'


def spans(units: list[dict], start: str, end: str, *, base: float | None = None) -> list[float]:
    found = []
    for made in units:
        first = base if base is not None else made.get(start)
        if isinstance(first, (int, float)) and isinstance(made.get(end), (int, float)):
            found.append(made[end] - first)
    return found


def report(out: Path) -> str:
    """The results of a finished run as one Markdown table per subject, an arm per column."""
    arms = {}
    for name in sorted(ARMS):
        path = out / name / 'arm.json'
        if path.exists():
            arms[name] = json.loads(path.read_text())
    if not arms:
        return 'no arm finished'
    head = '| | ' + ' | '.join(f'arm {name}' for name in arms) + ' |\n|---|' + '---|' * len(arms)
    lines = []

    def table(title: str, entries: list[tuple[str, dict]]) -> None:
        lines.extend(['', f'### {title}', '', head])
        for label, cells in entries:
            lines.append(f'| {label} | ' + ' | '.join(str(cells.get(name, '')) for name in arms) + ' |')

    def per_minute(phase: str, kind: str, origin: str | None = None) -> dict:
        cells = {}
        for name, arm in arms.items():
            entry = arm['phases'][phase]
            seconds = entry.get('seconds') or (entry['ended'] - entry['began'])
            counters = entry['counters']
            value = counters[kind] if origin is None else counters[f'{kind}_by_origin'].get(origin, 0.0)
            cells[name] = f'{60.0 * value / seconds:.0f}'
        return cells

    def asleep(phase: str) -> list[tuple[str, dict]]:
        cells = {name: arm['phases'][phase].get('asleep_seconds', 0.0) for name, arm in arms.items()}
        if not any(cells.values()):
            return []
        return [('machine asleep inside the phase, s (its times are not measurements)', cells)]

    def units_of(arm: dict, phase: str, **match) -> list[dict]:
        return [
            made
            for made in arm['units']
            if made.get('phase') == phase and all(made.get(key) == value for key, value in match.items())
        ]

    any_arm = next(iter(arms.values()))
    lines.append(
        f'Mode {any_arm["mode"]}: {any_arm["stock_rows"]} old unfinished rows, {any_arm["instances"]} serving '
        f'processes. Follow-up discovery interval: '
        + ', '.join(f'arm {name} {arm["interval"]:g} s' for name, arm in arms.items())
        + '. Times are seconds, shown as median / p90 / max.'
    )
    for phase in ('steady', 'healthy', 'lost'):
        origins = sorted(
            {
                origin
                for arm in arms.values()
                for kind in ('reads', 'writes')
                for origin in arm['phases'][phase]['counters'][f'{kind}_by_origin']
            }
        )
        entries = [('reads a minute, all origins', per_minute(phase, 'reads'))]
        entries += [(f'reads a minute: `{origin}`', per_minute(phase, 'reads', origin)) for origin in origins]
        entries += [('writes a minute, all origins', per_minute(phase, 'writes'))]
        entries += [(f'writes a minute: `{origin}`', per_minute(phase, 'writes', origin)) for origin in origins]
        entries = [entry for entry in entries if any(cell != '0' for cell in entry[1].values())]
        if phase != 'steady':
            for label, match in (('cohort accounts', {'cohort': True}), ('other accounts', {'cohort': False})):
                picked = {name: units_of(arm, phase, **match) for name, arm in arms.items()}
                if not any(picked.values()):
                    continue
                entries.append(
                    (
                        f'commit to first text, {label}',
                        {name: spread(spans(found, 'committed_at', 'written_at')) for name, found in picked.items()},
                    )
                )
                entries.append(
                    (
                        f'text to closed, {label}',
                        {name: spread(spans(found, 'written_at', 'closed_at')) for name, found in picked.items()},
                    )
                )
            entries.append(
                (
                    'uploads not closed in the window',
                    {name: len(arm['phases'][phase]['not_closed_in_window']) for name, arm in arms.items()},
                )
            )
        seconds = any_arm['phases'][phase]['seconds']
        table(f'{phase} ({seconds:.0f} s window, serving processes only)', entries + asleep(phase))
    for phase in ('crash', 'crash_leader'):
        entries = []
        cells: dict[str, dict] = {label: {} for label in (
            'victim', 'uploads written and not closed at the kill', 'kill to closed, those uploads',
            'not closed within the cap', 'phase length', 'reads a minute, all origins', 'writes a minute, all origins',
        )}  # fmt: skip
        for name, arm in arms.items():
            entry = arm['phases'][phase]
            lost = [made for made in arm['units'] if made['sid'] in set(entry['lost'])]
            cells['victim'][name] = f'{entry["victim"]}' + (' (leader)' if entry['victim_led'] else '')
            cells['uploads written and not closed at the kill'][name] = len(entry['lost'])
            cells['kill to closed, those uploads'][name] = spread(spans(lost, '', 'closed_at', base=entry['killed']))
            cells['not closed within the cap'][
                name
            ] = f'{len(entry["not_closed_within_cap"])} (cap {entry["cap_seconds"]:.0f} s)'
            cells['phase length'][name] = f'{entry["ended"] - entry["killed"]:.0f} s after the kill'
        cells['reads a minute, all origins'] = per_minute(phase, 'reads')
        cells['writes a minute, all origins'] = per_minute(phase, 'writes')
        entries += list(cells.items()) + asleep(phase)
        if phase == 'crash':
            more: dict[str, dict] = {label: {} for label in (
                'source upload: kill to closed', 'duplicate unit: commit to written as a copy',
                'unit behind the duplicate: commit to first text',
                'duplicate units stored as a copy of their source',
                'walks stopped on a duplicate waiting for its source', 'duplicate text copies (must be 0)',
                'source follow-ups requested', 'owner walks requested',
            )}  # fmt: skip
            for name, arm in arms.items():
                entry = arm['phases'][phase]
                pushes = entry['counters']['pushes']
                more['source upload: kill to closed'][name] = spread(
                    spans(units_of(arm, 'dup', role='canonical'), '', 'closed_at', base=entry['killed'])
                )
                racers = units_of(arm, 'dup', role='racer')
                more['duplicate unit: commit to written as a copy'][name] = spread(
                    spans(racers, 'committed_at', 'written_at')
                )
                more['unit behind the duplicate: commit to first text'][name] = spread(
                    spans(units_of(arm, 'dup', role='fresh'), 'committed_at', 'written_at')
                )
                copied = sum(1 for made in racers if made.get('disposition') == 'source_alias')
                more['duplicate units stored as a copy of their source'][name] = f'{copied} of {len(racers)}'
                waits = entry['counters']['source_reuse'].get('alias_wait', 0)
                more['walks stopped on a duplicate waiting for its source'][name] = f'{waits:.0f}'
                more['duplicate text copies (must be 0)'][name] = sum(made.get('copies', 0) for made in racers)
                more['source follow-ups requested'][name] = f'{pushes.get("source_followup/requested", 0):.0f}'
                more['owner walks requested'][
                    name
                ] = f'{pushes.get("owner_walk/requested", 0) + pushes.get("owner_walk/delayed", 0):.0f}'
            entries += list(more.items())
        table(f'{phase}', entries)
    for phase in CLAIM_PHASES:
        ran = {name: arm['phases'][phase] for name, arm in arms.items() if phase in arm['phases']}
        if not ran:
            continue
        failed = {name: entry['error'] for name, entry in ran.items() if 'error' in entry}
        if failed:
            table(f'{phase}: the phase failed', [('error', failed)])
            ran = {name: entry for name, entry in ran.items() if name not in failed}
        if not ran:
            continue
        labels = (
            'victim',
            'attempts the victim was killed inside',
            'their claims still in Redis under the dead process after the kill',
            'claim life left at the kill',
            'the dead process\'s claim gone, after the kill',
            'kill to closed, uploads whose claim the victim held',
            'of them: plain uploads',
            'of them: source rows a duplicate waits on',
            'closed by an attempt from (source and process)',
            'attempts that met the dead claim, by source',
            'text written, relative to the kill (negative: before it)',
            'units of those uploads whose text is stored exactly once',
            'kill to closed, uploads only queued in the victim\'s memory',
            'those closed by an attempt from',
            'duplicate of a claim-held source: kill to text written as a copy',
            'unit behind that duplicate: kill to first text',
            'duplicate of the source closed before the kill: commit to written',
            'duplicate units stored as a copy of their source',
            'duplicate text copies (must be 0)',
            'source follow-ups requested',
            'owner walks requested or delayed',
            'not closed within the cap',
            'phase length',
        )
        cells: dict[str, dict] = {label: {} for label in labels}
        for name, entry in ran.items():
            arm = arms[name]
            units = {made['sid']: made for made in arm['units']}
            killed, kinds, claims = entry['killed'], entry['kinds'], entry['claims']
            leader = entry['leader_at_end']
            of_kind = lambda kind: [units[sid] for sid, found in kinds.items() if found == kind and sid in units]
            held, queued = of_kind('claim_held'), of_kind('lost_in_memory')

            def closers(picked: list[dict]) -> str:
                found: dict[str, int] = {}
                for made in picked:
                    done = [
                        one for one in entry['attempts'] if one['sid'] == made['sid'] and one['outcome'] == 'completed'
                    ]
                    label = 'none'
                    if done:
                        role = 'leader' if done[0]['instance'] == leader else 'follower'
                        label = f'{done[0]["source"]} on the {role}'
                    found[label] = found.get(label, 0) + 1
                return ', '.join(f'{label} x{count}' for label, count in sorted(found.items())) or 'none'

            busy: dict[str, int] = {}
            for one in entry['attempts']:
                if one['sid'] in claims and one['outcome'] == 'claim_busy':
                    busy[one['source']] = busy.get(one['source'], 0) + 1
            pushes = entry['counters']['pushes']
            owners_held = {made['owner'] for made in held if made.get('role') == 'canonical'}
            owners_done = {made['owner'] for made in of_kind('closed_before_kill') if made.get('role') == 'canonical'}
            dups = units_of(arm, f'{phase}_dup')
            racers = [made for made in dups if made.get('role') == 'racer']
            pick = lambda role, owners: [made for made in dups if made.get('role') == role and made['owner'] in owners]
            verified = sum(1 for claim in claims.values() if claim['held_by_victim_after_kill'])
            left = [claim['redis_after_kill']['seconds_left'] for claim in claims.values()]
            cells['victim'][name] = (
                f'{entry["victim"]}' + (' (leader)' if entry['victim_led'] else '')
                + (', dead' if entry['victim_dead_after_kill'] else ', NOT DEAD')
            )  # fmt: skip
            cells['attempts the victim was killed inside'][name] = len(claims)
            cells['their claims still in Redis under the dead process after the kill'][
                name
            ] = f'{verified} of {len(claims)}'
            cells['claim life left at the kill'][name] = spread(left)
            cells['the dead process\'s claim gone, after the kill'][name] = spread(
                [claim['gone_seconds_after_kill'] for claim in claims.values() if claim['gone_seconds_after_kill']]
            )
            cells['kill to closed, uploads whose claim the victim held'][name] = spread(
                spans(held, '', 'closed_at', base=killed)
            )
            cells['of them: plain uploads'][name] = spread(
                spans([made for made in held if made.get('role') != 'canonical'], '', 'closed_at', base=killed)
            )
            cells['of them: source rows a duplicate waits on'][name] = spread(
                spans([made for made in held if made.get('role') == 'canonical'], '', 'closed_at', base=killed)
            )
            cells['closed by an attempt from (source and process)'][name] = closers(held)
            cells['attempts that met the dead claim, by source'][name] = (
                ', '.join(f'{source} x{count}' for source, count in sorted(busy.items())) or 'none'
            )
            cells['text written, relative to the kill (negative: before it)'][name] = spread(
                spans(held, '', 'written_at', base=killed)
            )
            once = sum(1 for made in held if made.get('copies') == 1)
            cells['units of those uploads whose text is stored exactly once'][name] = f'{once} of {len(held)}'
            cells['kill to closed, uploads only queued in the victim\'s memory'][name] = spread(
                spans(queued, '', 'closed_at', base=killed)
            )
            cells['those closed by an attempt from'][name] = closers(queued)
            cells['duplicate of a claim-held source: kill to text written as a copy'][name] = spread(
                spans(pick('racer', owners_held), '', 'written_at', base=killed)
            )
            cells['unit behind that duplicate: kill to first text'][name] = spread(
                spans(pick('fresh', owners_held), '', 'written_at', base=killed)
            )
            cells['duplicate of the source closed before the kill: commit to written'][name] = spread(
                spans(pick('racer', owners_done), 'committed_at', 'written_at')
            )
            copied = sum(1 for made in racers if made.get('disposition') == 'source_alias')
            cells['duplicate units stored as a copy of their source'][name] = f'{copied} of {len(racers)}'
            cells['duplicate text copies (must be 0)'][name] = sum(made.get('copies', 0) for made in racers)
            cells['source follow-ups requested'][name] = f'{pushes.get("source_followup/requested", 0):.0f}'
            cells['owner walks requested or delayed'][
                name
            ] = f'{pushes.get("owner_walk/requested", 0) + pushes.get("owner_walk/delayed", 0):.0f}'
            cells['not closed within the cap'][
                name
            ] = f'{len(entry["not_closed_within_cap"])} (cap {entry["cap_seconds"]:.0f} s)'
            cells['phase length'][name] = f'{entry["ended"] - entry["killed"]:.0f} s after the kill'
        entries = list(cells.items())
        if all(name in ran for name in arms):
            entries += [
                ('reads a minute, all origins', per_minute(phase, 'reads')),
                ('writes a minute, all origins', per_minute(phase, 'writes')),
            ] + asleep(phase)
        table(f'{phase}: killed inside follow-up attempts, holding their claims', entries)
    outcomes = sorted(
        {key for arm in arms.values() for key in arm['totals_since_measuring_began']['followup_outcomes_by_source']}
    )
    table(
        'follow-up attempts over the whole run, by source and outcome',
        [
            (
                f'`{key}`',
                {
                    name: f'{arm["totals_since_measuring_began"]["followup_outcomes_by_source"].get(key, 0):.0f}'
                    for name, arm in arms.items()
                },
            )
            for key in outcomes
        ],
    )
    for title, field_name in (
        ('recent-commits read, passes by outcome', 'recent_reads'),
        ('recent-commits read, rows by outcome', 'recent_rows'),
        ('follow-up pushes by kind and outcome', 'pushes'),
    ):
        keys = sorted({key for arm in arms.values() for key in arm['totals_since_measuring_began'][field_name]})
        if keys:
            table(
                title,
                [
                    (
                        f'`{key}`',
                        {
                            name: f'{arm["totals_since_measuring_began"][field_name].get(key, 0):.0f}'
                            for name, arm in arms.items()
                        },
                    )
                    for key in keys
                ],
            )
    wrong = {
        name: sum(
            1
            for made in arm['units']
            if made.get('copies') != (0 if made.get('role') == 'racer' else 1) and made.get('closed_at')
        )
        for name, arm in arms.items()
    }
    unclosed = {name: sum(1 for made in arm['units'] if not made.get('closed_at')) for name, arm in arms.items()}
    table(
        'integrity',
        [
            ('closed units whose text is not stored exactly once', wrong),
            ('uploads not closed when the arm ended', unclosed),
        ],
    )
    return '\n'.join(lines) + '\n'


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('command', choices=('run', 'arm', 'report'))
    parser.add_argument('--mode', choices=sorted(SHAPES), default='smoke')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--arm', choices=sorted(ARMS))
    parser.add_argument('--arms', default='A,B,C')
    parser.add_argument('--stock-cycles', type=int)
    parser.add_argument('--seeders', type=int)
    parser.add_argument('--seed-tick', type=float)
    parser.add_argument('--seed-only', action='store_true', help='stop once the old stock is in place')
    options = parser.parse_args()
    shape = SHAPES[options.mode]
    if options.stock_cycles:
        shape = replace(shape, stock_cycles=options.stock_cycles)
    if options.seeders:
        shape = replace(shape, seeders=options.seeders)
    if options.seed_tick:
        shape = replace(shape, seed_tick=options.seed_tick)
    if options.command == 'report':
        text = report(options.out)
        (options.out / 'results.md').write_text(text)
        return print(text)
    if options.command == 'run':
        return run_all(shape, options.out, [arm for arm in options.arms.split(',') if arm in ARMS], options.seed_only)
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith('127.0.0.1:'):
        raise SystemExit('a loopback Firestore emulator is required')
    result = run_arm(options.arm, shape, options.out / options.arm, options.seed_only)
    (options.out / options.arm / 'arm.json').write_text(json.dumps(result, indent=1))


if __name__ == '__main__':
    main()
