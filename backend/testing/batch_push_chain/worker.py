"""GPU worker of the push-wakes whole-chain harness: the production pump with a scripted GPU.

Real: the ``Pump`` as ``diarizer/batch_pipeline_runtime`` builds it (two flights, the pump-recovery leader
lease, lanes, publication, per-owner drain, maintenance with ready discovery, head-wait timers), the
scheduler, the ordered merge, ``CommitWakeSender`` posting to the writing instances over loopback HTTP,
and the admission transaction of the upload route (``database.batch_pipeline_intake.admit`` with the
intake row the route writes).

Scripted: the GPU. A unit's result is returned at once unless the plan says it fails first (the scheduler
then retries it on its own backoff) or is refused once by a policy hold (it returns after the hold).
The spend check a worker makes over HTTP before computing allows every lease. No audio or stored result
exists; old stock that can never finish is written straight into the job rows.

The plan (JSON) lists accounts, their old stock and the units to admit, each ``at`` seconds after the
driver creates the ``go`` file (a unit with a ``gate`` waits for ``go.<gate>`` instead). A worker started
with ``admit`` false only pumps (a restarted worker).

Usage: python -m testing.batch_push_chain.worker <config.json>
"""

import asyncio
import json
import logging
import os
import random
import signal
import sys
import time
import urllib.request
from uuid import uuid4

from prometheus_client import CollectorRegistry

from config.batch_pipeline import worker_pipeline_depth
from database.batch_pipeline_intake import admit
from testing.batch_push_chain.common import NAMESPACE, STAGE, connect, metrics_snapshot, write_json
from testing.batch_push_chain.plans import stuck_upload_size
from utils.batch_pipeline.capacity import PoolCapacity
from utils.batch_pipeline.commit_wake_sender import CommitWakeSender
from utils.batch_pipeline.contracts import FailedWork, HeldWork, Priority, ProjectionBinding, WorkItem, WorkResult
from utils.batch_pipeline.leader import PUMP_RECOVERY, LeaderLease
from utils.batch_pipeline.pump import Pump
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from utils.batch_pipeline.stage_timings import StageTimings
from utils.sync.capture import chunk_identity

logger = logging.getLogger('push_chain.worker')
DAY = 86400.0
DEVICE = 'push-chain-device'
UNIT_SECONDS = 15.0
# Keep the scripted head parked if the emulator delays its follower. The driver releases
# it at the plan's original retry time once the follower has committed.
HOLD_GATE_SECONDS = 300


class ScriptedGpu:
    """Returns a result for every unit at once, except where the plan scripts a failure or a hold."""

    def __init__(self, units: dict[str, dict]):
        self.fail = {sid: int(unit.get('fail', 0)) for sid, unit in units.items() if unit.get('fail')}
        gated_heads = {unit['behind'] for unit in units.values() if unit.get('behind')}
        self.hold = {
            sid: int(unit['hold']) + (HOLD_GATE_SECONDS if sid in gated_heads else 0)
            for sid, unit in units.items()
            if unit.get('hold')
        }
        self.attempts: dict[str, int] = {}
        # Read by the reporting task while the pump's thread adds to ``attempts``: a plain counter.
        self.total = 0

    def process_batch(self, items, **kwargs):
        results = []
        for item in items:
            sid = item.segment_id
            self.attempts[sid] = self.attempts.get(sid, 0) + 1
            self.total += 1
            if sid in self.hold:
                results.append(HeldWork(sid, retry_after=self.hold.pop(sid), reason='fair_use'))
            elif self.fail.get(sid, 0) > 0:
                self.fail[sid] -= 1
                results.append(FailedWork(sid))
            else:
                results.append(WorkResult(sid, f'gs://synthetic/results/{sid}#1', 'success'))
        return results


def new_upload(env, owner: str, sids: tuple[str, ...], capture_at: float, source_key: str | None = None) -> None:
    """One upload of ``sids`` (one unit each, captured back to back), through the route's admission.

    ``source_key``: the exact-source identity of the audio. Two uploads of one account that name the same
    key carry the same audio, so the later one is written as an alias of the earlier one's row."""
    binding = ProjectionBinding(
        owner,
        f'job-{uuid4().hex}',
        f'content-{uuid4().hex}',
        sids,
        client_device_id=DEVICE,
        data_protection_level='standard',
    )
    items = [
        WorkItem(
            sid,
            owner,
            capture_at + index * UNIT_SECONDS,
            f'gs://synthetic/{sid}#1',
            UNIT_SECONDS,
            Priority.DEEP,
            conversation_id=chunk_identity(owner, 'omi', DEVICE, False, capture_at + index * UNIT_SECONDS),
            privacy_generation=0,
            source_reuse_key=source_key,
        )
        for index, sid in enumerate(sids)
    ]
    intake = {
        'owner_id': owner,
        'owner_key': owner_key(owner),
        'content_id': binding.content_id,
        'conversation_id': items[0].conversation_id,
        'segment_ids': list(sids),
        'total_files': len(sids),
        'total_audio_seconds': UNIT_SECONDS * len(sids),
        'lane': 'fresh',
    }
    outcome = admit(env.store, items, binding, time.time(), namespace=NAMESPACE, intake=intake)['outcome']
    if outcome != 'batch':
        raise RuntimeError(f'admission answered {outcome}')


def lease(queue: Scheduler, wanted: list[str]) -> dict:
    leases = {}
    for _ in range(400):
        leases.update({item.item.segment_id: item for item in queue.pull(time.time(), 32)})
        if all(sid in leases for sid in wanted):
            return leases
    raise RuntimeError('seeded unit was not leased')


def wait_parked(env, sid: str, head_wait: float, follower: str, seconds: float = 60.0) -> float:
    """Hold admission of the unit after ``sid`` until ``sid`` is parked beyond the head wait.

    The ``held`` class has a follower behind a unit refused by a policy hold: the row is ``retry`` with
    ``available_at`` past the head wait, which is what makes it gone for the skip. Admitting the follower
    1.5 s after the head is a race with the head's first flight on a loaded runner; the follower then
    correctly keeps its head wait, and the class no longer measures what its name says.

    A transient emulator read is retried, as the admission does; a head still not parked at the deadline
    fails the load, so the class cannot silently measure something else."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            job = env.client.collection(f'{NAMESPACE}_jobs').document(sid).get().to_dict() or {}
        except Exception as error:  # noqa: BLE001 - a passing emulator fault must not stop the load
            logger.warning('parked read failed: %s', type(error).__name__)
            time.sleep(0.2)
            continue
        due = job.get('available_at')
        if job.get('state') == 'retry' and isinstance(due, (int, float)) and due - time.time() > head_wait:
            return due
        time.sleep(0.05)
    raise RuntimeError(f'{sid} was not parked within {seconds:.0f} s; {follower} was not admitted')


async def release_held_head(env, head: str, follower: str, due: float) -> None:
    """Restore the retry once the first follower got its turn and the original hold has expired."""
    await asyncio.sleep(max(0, due - HOLD_GATE_SECONDS - time.time()))
    result = env.client.collection(f'{NAMESPACE}_results').document(follower)
    while time.time() < due:
        if (await asyncio.to_thread(result.get)).exists:

            def release(tx):
                job = tx.get('jobs', head)
                if job.get('state') == 'retry' and job.get('available_at') == due:
                    job['available_at'] = time.time()
                    tx.put('jobs', head, job)

            await asyncio.to_thread(env.store.run, release)
            return
        await asyncio.sleep(0.25)
    raise TimeoutError(f'{follower} did not commit while {head} was held')


def seed(env, queue: Scheduler, plan: dict) -> dict:
    """Accounts and their old stock: units admitted days ago that will never get a result."""
    jobs = env.client.collection(f'{NAMESPACE}_jobs')
    counts = {'dead': 0, 'aged': 0, 'vendor': 0, 'stuck': 0, 'stuck_rows': 0}
    for owner in plan['owners']:
        env.client.collection('users').document(owner['id']).set({'data_protection_level': 'standard'})
    for owner in plan['owners']:
        kind, uid = owner['kind'], owner['id']
        base = time.time() - (3600.0 if kind == 'vendor' else 13 * DAY)
        if kind in ('dead', 'aged', 'vendor'):
            # Earlier units that hold their place in the account's ordered log. ``dead`` and ``aged`` can
            # never get a result; ``vendor`` is a vendor-route unit admitted two minutes ago that has not
            # finished yet, which nothing may treat as gone.
            ids = [f'h-{kind}-{uuid4().hex[:10]}' for _ in range(int(owner.get('old', 1)))]
            for index, sid in enumerate(ids):
                new_upload(env, uid, (sid,), base + 20.0 * index)
            lease(queue, ids)
            for sid in ids:
                if kind == 'dead':
                    jobs.document(sid).update(
                        {
                            'state': 'dead',
                            'fresh_capture': True,
                            'lease_until': 0.0,
                            'enqueued_at': time.time() - 10 * DAY,
                        }
                    )
                else:
                    jobs.document(sid).update(
                        {
                            'state': 'provider_pending',
                            'fresh_capture': True,
                            'lease_until': 0.0,
                            'stt_route': {'stt_route': 'provider'},
                            'enqueued_at': time.time() - (120.0 if kind == 'vendor' else 13 * DAY),
                        }
                    )
                counts[kind] += 1
        elif kind == 'stuck':
            # Old uploads of ``units`` units (two unless the account says otherwise) whose last never
            # finishes: the others are committed (the writing instances write them) and then stay
            # unfinished, so every scan keeps reading them.
            for index in range(int(owner.get('old', 1))):
                size = stuck_upload_size(owner)
                finished = [f's-{uuid4().hex[:12]}' for _ in range(size - 1)]
                second = f'n-{uuid4().hex[:12]}'
                new_upload(env, uid, (*finished, second), base + (60.0 if size == 2 else 600.0) * index)
                leases = lease(queue, [*finished, second])
                for first in finished:
                    done = WorkResult(first, f'gs://synthetic/results/{first}#1', 'success')
                    if not queue.complete(done, leases[first].token, time.time()):
                        raise RuntimeError('seeded unit was not completed')
                    counts['stuck_rows'] += 1
                jobs.document(second).update(
                    {
                        'state': 'provider_pending',
                        'lease_until': 0.0,
                        'stt_route': {'stt_route': 'provider'},
                        'enqueued_at': time.time() - 13 * DAY,
                    }
                )
                counts['stuck'] += 1
    return counts


def wake_sender(config: dict, sent: dict):
    ports, mode = [int(port) for port in config['ports']], config.get('wake', 'random')

    def post(port: int, owner_ids: list[str]) -> int:
        body = json.dumps({'stage': STAGE, 'owner_ids': owner_ids}).encode()
        request = urllib.request.Request(
            f'http://127.0.0.1:{port}/v2/batch-pipeline/commit-wake',
            data=body,
            headers={'Content-Type': 'application/json'},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read())['accepted']

    def routed() -> tuple[str, list[int]]:
        # The driver can re-route wakes while the world runs (``World.route_wakes``): a file next to ``go``.
        try:
            with open(config['go'] + '.wake') as handle:
                route = json.load(handle)
            return route.get('mode') or mode, [int(port) for port in route.get('ports') or ports]
        except (OSError, ValueError):
            return mode, ports

    def send(owner_ids: list[str]) -> int:
        sent['calls'] += 1
        mode, ports = routed()
        try:
            if mode == 'unreachable':
                # A loopback port nothing listens on: the connection is refused, as for an endpoint that is down.
                return post(int(config['dead_port']), owner_ids)
            if mode == 'first':
                return post(ports[0], owner_ids)
            if mode == 'everywhere_twice':
                # Duplicates: every instance gets the same wake two times.
                return sum(post(port, owner_ids) for port in ports for _ in range(2))
            # A load balancer hands the request to any one instance.
            return post(random.choice(ports), owner_ids)
        except Exception:
            sent['failed'] += 1
            raise

    return send


async def main(config: dict) -> None:
    env = connect(config['world'])
    with open(config['plan']) as handle:
        plan = json.load(handle)
    units = {unit['sid']: unit for unit in plan['units']}
    queue = Scheduler(env.store)
    seeded = await asyncio.to_thread(seed, env, queue, plan) if config.get('seed') else {}
    sent = {'calls': 0, 'failed': 0}
    wake_counts: dict[str, int] = {}

    def count(outcome: str, owners: int) -> None:
        wake_counts[outcome] = wake_counts.get(outcome, 0) + owners

    registry = CollectorRegistry()
    gpu = ScriptedGpu(units)
    sender = CommitWakeSender(wake_sender(config, sent), count=count)
    pump = Pump(
        queue,
        gpu,
        timings=StageTimings(registry),
        batch_size=8,
        flights=worker_pipeline_depth(),
        capacity=lambda: PoolCapacity(observed_at=time.time(), available_slots=8),
        leader=LeaderLease(env.store, PUMP_RECOVERY, ttl_seconds=30),
        inline_metrics=False,
        on_committed=sender,
        # The spend check (backend-sync /v2/batch-pipeline/authorize-compute) is outside this harness:
        # every lease is allowed, as for an account with allowance left.
        authorize_compute=lambda leases: {'allowed': [item.item.segment_id for item in leases]},
    )
    progress = {'admitted': 0, 'failed_admits': 0, 'load_started': None, 'load_done': None}

    def snapshot() -> dict:
        return {
            **progress,
            'firestore': {
                kind: sum(value for name, _, value in samples if name == f'omi_firestore_billed_{kind}_by_origin_total')
                for samples in [metrics_snapshot()['samples']]
                for kind in ('reads', 'writes')
            },
            'seeded': seeded,
            'timers_pending': len(pump._wait_timers),
            'wakes_waiting_to_send': len(sender._pending),
            'wake_sender': dict(wake_counts),
            'sent': dict(sent),
            'gpu_attempts': gpu.total,
            'rules': sorted(env.rules),
            'pace': env.pace,
        }

    stop, halt = asyncio.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(name, stop.set)
    running = asyncio.create_task(pump.run(halt))
    write_json(config['ready'], snapshot())

    def admit_one(unit: dict, started: float) -> None:
        for attempt in range(4):
            try:
                capture = unit.get('fixed_capture', started + float(unit['capture']))
                new_upload(env, unit['owner'], (unit['sid'],), capture, unit.get('source_key'))
                progress['admitted'] += 1
                return
            except Exception as error:
                logger.warning('admission attempt %d failed: %s', attempt + 1, type(error).__name__)
        progress['failed_admits'] += 1

    async def load(gate: str, batch: list[dict]) -> None:
        signal_file = config['go'] + (f'.{gate}' if gate else '')
        while not os.path.exists(signal_file):
            await asyncio.sleep(0.05)
        started_wall, started = time.time(), time.monotonic()
        progress['load_started'] = progress['load_started'] or started_wall
        head_wait = float(os.environ.get('BATCH_PIPELINE_MERGE_HEAD_WAIT_SECONDS') or 60.0)

        async def wait_then_admit(unit: dict) -> None:
            due = await asyncio.to_thread(wait_parked, env, unit['behind'], head_wait, unit['sid'])
            await asyncio.to_thread(admit_one, unit, started_wall)
            await release_held_head(env, unit['behind'], unit['sid'], due)

        # A unit behind another waits on its own task: holding the whole load loop for it would push every
        # unit scheduled after it, and the arms are compared on when their load is admitted.
        waiting = []
        for unit in sorted(batch, key=lambda unit: unit['at']):
            pause = started + float(unit['at']) - time.monotonic()
            if pause > 0:
                await asyncio.sleep(pause)
            if unit.get('behind'):
                waiting.append(asyncio.create_task(wait_then_admit(unit), name=unit['sid']))
            else:
                await asyncio.to_thread(admit_one, unit, started_wall)
        if waiting:
            await asyncio.wait(waiting)
            for task in waiting:
                error = None if task.cancelled() else task.exception()
                if error is not None:
                    # The plan could not be admitted as written: the unit never reaches the queue, so the
                    # run's delivery check reports it; stop the pump rather than time the rest of a world
                    # that is missing one unit.
                    logger.error('admission of %s failed: %s: %s', task.get_name(), type(error).__name__, error)
                    halt.set()
        progress['load_done'] = time.time()

    parent = os.getppid()

    async def report() -> None:
        while os.getppid() == parent:
            write_json(config['state'], snapshot())
            await asyncio.sleep(0.25)
        os._exit(3)  # the driver is gone: nobody would stop this process

    gates: dict[str, list[dict]] = {}
    for unit in plan['units'] if config.get('admit') else []:
        gates.setdefault(unit.get('gate') or '', []).append(unit)
    loading = [asyncio.create_task(load(gate, batch)) for gate, batch in gates.items()]
    reporting = asyncio.create_task(report())
    stopping = asyncio.create_task(stop.wait())
    await asyncio.wait({stopping, running}, return_when=asyncio.FIRST_COMPLETED)
    final = snapshot()  # before the pump closes its timers: what was still in memory when asked to stop
    halt.set()
    for task in (*loading, reporting, stopping):
        task.cancel()
    outcome = (await asyncio.gather(running, return_exceptions=True))[0]
    await asyncio.to_thread(sender.flush)
    stages = {}
    for metric in registry.collect():
        for sample in metric.samples:
            if sample.name.endswith('_count'):
                stages[sample.labels.get('stage')] = sample.value
    final.update(stage_counts=stages, pump_error=None if outcome is None else type(outcome).__name__)
    write_json(config['out'], metrics_snapshot({'state': final, 'name': config.get('name')}))


if __name__ == '__main__':
    logging.basicConfig(level=logging.WARNING, format='%(asctime)s %(name)s %(message)s')
    logging.getLogger('utils.batch_pipeline.merge').setLevel(logging.INFO)
    with open(sys.argv[1]) as handle:
        asyncio.run(main(json.load(handle)))
