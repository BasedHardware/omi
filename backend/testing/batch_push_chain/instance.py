"""One writing instance: the product's serving loops and the real commit-wake route, as one OS process.

Runs ``utils.batch_pipeline.serving.start_serving_from_env`` unchanged (the serving pass on its tick, with
maintenance under the leader lease, the first scan and the follow-up scan, and the service's other loops)
against a ``Serving`` built the way ``_serving_for_stage`` builds it, except for what has no stand-in here:
artifact storage (the stored GPU result is ``common.PAYLOAD``; no cleanup or staging reaper), the paid
recovery recogniser and the enrichment sweep. ``POST /v2/batch-pipeline/commit-wake`` is the product's
router behind uvicorn; only its OIDC check is overridden.

Harness-only additions, none of them in the product's path:

- ``tick``: the pause between serving passes when a test compresses time (the product clamps the setting
  to 10 s or more, so a shorter pause is set on the loop's own reference to it);
- ``backoff_base``: the first step of the follow-up scan's per-process row backoff when a test compresses
  time (a constant in the product, 60 s);
- ``lease_ttl``: the life of the two serving maintenance leases when a test compresses time (60 s in the
  product, where ``_serving_for_stage`` builds them), and ``time_scale``: the divisor a compressed world
  applies to the durations of the follow-up scan's read of recent commits and of the follow-up pushes,
  which are constants in the product (90 s, 900 s, 10 s, 60 s; 30 s, 600 s, 3 s);
- ``GET /harness/state`` and ``/harness/metrics`` for the driver;
- ``pass_clock``: the driver advances the stock-pacing clock and releases one serving pass at each
  instant. Removing the clock file resumes automatic passes from the last scripted instant;
- faults, each switched by the presence of a file: ``newest_fail`` raises inside the newest-commits read,
  ``stall_followups`` keeps follow-ups this process started from running, ``pause_passes`` holds the next
  serving pass (the HTTP route still answers), ``fail_first_close`` makes the closing step of each planned
  upload fail the first time anything in the world tries it; and ``wake_settle`` lengthens the wake's
  settle delay so accepted wakes stay in memory;
- ``stall_in_claim`` (a file that lists unit ids as JSON): a follow-up attempt of this process on a listed
  unit stops right after it has taken the unit's claim, at its first read, and stays there holding the
  claim, so that a kill finds the process inside the attempt;
- ``claim_lease``: the life of the advisory claim and, with it, the wait before a row that met a claim is
  offered again by the read of recent commits (half the lease), when a test compresses time (300 s and
  150 s in the product, constants);
- observation only: the claims this process holds (Redis key and token, ``ClaimLedger``) in
  ``/harness/state``, and ``GET /harness/attempts``: every follow-up attempt of a planned unit this
  process started, with its source and outcome.

The scan pace of a world (rule batch_scan_pace) is not set here: ``common.connect`` answers it as the
rule's payload, the way the flag store would.

Usage: python -m testing.batch_push_chain.instance <config.json>   (or forked by ``zygote``)
"""

import asyncio
from contextvars import ContextVar
import json
import logging
import os
from pathlib import Path
import signal
import socket
import sys
import threading
import time

from fastapi import FastAPI
from google.api_core.exceptions import ServiceUnavailable
import uvicorn

from config import reliability_experiments
from routers import batch_pipeline as routes
from database import batch_pipeline_projection_claim as claims
from testing.batch_push_chain.common import PAYLOAD, connect, metrics_snapshot, write_json
from testing.batch_push_chain.stack import read_json
from utils.batch_pipeline import (
    commit_wake,
    followup_push,
    projection_followup,
    projection_followup_recent,
    serving as serving_module,
)
from utils.batch_pipeline.leader import QUEUE_METRICS, SERVING_LEGACY_METRICS, SERVING_MAINTENANCE, LeaderLease
from utils.batch_pipeline.projection import Projector
from utils.batch_pipeline.projection_followup import ProjectionFollowups
from utils.batch_pipeline.scheduler import owner_key
from utils.batch_pipeline.serving import Serving, start_serving_from_env, stop_serving
from utils.sync.stage import require_http_stage

logger = logging.getLogger('push_chain.instance')


def _fault(config: dict, name: str) -> bool:
    path = (config.get('faults') or {}).get(name)
    return bool(path) and os.path.exists(path)


def _inject_newest_failure(config: dict, discovery) -> dict:
    """While the fault file exists, the newest-commits query of ``discovery`` fails like an unavailable read."""
    inside = threading.local()
    real_recent, real_read = discovery.recent_page, discovery.read_page
    counts = {'failed': 0}

    def recent_page(*args, **kwargs):
        inside.on = True
        try:
            return real_recent(*args, **kwargs)
        finally:
            inside.on = False

    def read_page(**scope):
        if getattr(inside, 'on', False) and _fault(config, 'newest_fail'):
            counts['failed'] += 1
            raise ServiceUnavailable('injected: newest-commits read')
        return real_read(**scope)

    discovery.recent_page, discovery.read_page = recent_page, read_page
    if os.environ.get('PUSH_CHAIN_TRACE'):
        real_newest = discovery.newest

        def newest(*args, **kwargs):
            page = real_newest(*args, **kwargs)
            logger.warning('trace newest-commits read: %s', 'whole page instead' if page is None else list(page))
            return page

        discovery.newest = newest
    return counts


def _stall_followups(config: dict) -> dict:
    """While the fault file exists, a follow-up this process started does not run: it stays in memory."""
    real = ProjectionFollowups._run
    held: dict[str, None] = {}

    async def stalled(self, segment):
        while _fault(config, 'stall_followups'):
            held[segment] = None
            await asyncio.sleep(0.1)
        held.pop(segment, None)
        return await real(self, segment)

    ProjectionFollowups._run = stalled
    return held


class ClaimLedger:
    """The world's Redis, unchanged, with a note of every claim this process holds: key -> token.

    The product's claim is ``SET key token NX EX lease`` and its release a script that deletes the key
    only while it still holds that token; both pass through as they are. The token is made inside the
    product and exists nowhere else, so this note is the only way to say afterwards whose claim a key
    left in Redis is."""

    def __init__(self, client):
        self._client = client
        self.held: dict[str, str] = {}

    def set(self, key, token, *args, **options):
        made = self._client.set(key, token, *args, **options)
        if made and options.get('nx'):
            self.held[str(key)] = str(token)
        return made

    def eval(self, script, keys, *args):
        result = self._client.eval(script, keys, *args)
        if keys == 1 and len(args) == 2 and self.held.get(str(args[0])) == str(args[1]):
            self.held.pop(str(args[0]), None)
        return result

    def __getattr__(self, name):
        return getattr(self._client, name)


def _stall_in_claim(config: dict, ledger: ClaimLedger) -> dict:
    """While the fault file lists a unit, an attempt of this process on it stops at its first read.

    ``read_persisted`` is the first thing an attempt does once it holds the unit's claim (a worker
    thread, so the event loop and every other attempt go on). Nothing of the attempt has been written
    yet: the row is as the walk that wrote its text left it."""
    real = ProjectionFollowups.read_persisted
    path = (config.get('faults') or {}).get('stall_in_claim')
    stalled: dict[str, dict] = {}

    def listed(segment: str) -> bool:
        try:
            with open(path) as handle:
                return segment in json.load(handle)
        except (OSError, ValueError, TypeError):
            return False

    def read_persisted(self, segment, **options):
        if path and segment.startswith('u-') and listed(segment):
            key = f'batch_projection:{self.projector.store.store.namespace}:followup:{owner_key(segment)}'
            stalled[segment] = {'key': key, 'token': ledger.held.get(key), 'since': time.time()}
            while listed(segment):
                time.sleep(0.1)
            stalled.pop(segment, None)
        return real(self, segment, **options)

    ProjectionFollowups.read_persisted = read_persisted
    return stalled


def _log_attempts() -> dict:
    """Every follow-up attempt this process starts on a planned unit: source, outcome, wall times."""
    real = ProjectionFollowups.run_attempt
    log = {'running': {}, 'ended': []}

    async def run_attempt(self, segment, *, track_backoff, source=None):
        if not segment.startswith('u-'):
            return await real(self, segment, track_backoff=track_backoff, source=source)
        label = source or ('discovered' if track_backoff else 'targeted')
        began = time.time()
        log['running'][segment] = {'source': label, 'began': began}
        outcome = 'cancelled'
        try:
            outcome = await real(self, segment, track_backoff=track_backoff, source=source)
            return outcome
        finally:
            log['running'].pop(segment, None)
            log['ended'].append(
                {'sid': segment, 'source': label, 'outcome': outcome, 'began': began, 'ended': time.time()}
            )

    ProjectionFollowups.run_attempt = run_attempt
    return log


def _fail_first_close(config: dict, projector) -> dict:
    """While the fault file exists, the closing step of each planned upload fails once in this world.

    Once per upload, not per process: the first caller creates a marker in the world's directory
    (shared by its instances; ``stack.world`` clears it at the start of a run), so a second instance,
    or the same one again, runs the real step. Old stock is left alone."""
    faults = config.get('faults') or {}
    counts = {'first_failures': {}, 'closed_by': {}}
    if not _fault(config, 'fail_first_close'):
        return counts

    real = projector.complete_content
    marks = Path(faults['fail_first_close']).parent / 'fail_first_close.d'
    attempt_source = ContextVar('first_close_attempt_source', default='inline')
    run_attempt = ProjectionFollowups.run_attempt
    schedule = ProjectionFollowups.schedule
    discovery_unit = faults.get('discover_first_close')

    async def record_attempt(self, segment, *, track_backoff, source=None):
        label = source or ('discovered' if track_backoff else 'targeted')
        token = attempt_source.set(label)
        try:
            return await run_attempt(self, segment, track_backoff=track_backoff, source=source)
        finally:
            attempt_source.reset(token)

    async def omit_one_hint(self, priority=(), *, tail=(), discover=True, **options):
        # Losing these in-process hints leaves the real discovery read to find
        # the persisted receipt. The real retry timer is untouched.
        priority = tuple(segment for segment in priority if segment != discovery_unit)
        tail = tuple(segment for segment in tail if segment != discovery_unit)
        return await schedule(self, priority, tail=tail, discover=discover, **options)

    ProjectionFollowups.run_attempt = record_attempt
    ProjectionFollowups.schedule = omit_one_hint

    def complete_content(segment_id, binding, **options):
        if segment_id.startswith('u-') and _fault(config, 'fail_first_close'):
            marks.mkdir(exist_ok=True)
            try:
                os.close(os.open(marks / segment_id, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            except FileExistsError:
                pass
            else:
                counts['first_failures'][segment_id] = {'source': attempt_source.get(), 'at': time.time()}
                raise ServiceUnavailable('injected: closing step')
        result = real(segment_id, binding, **options)
        if result is not None and segment_id.startswith('u-'):
            counts['closed_by'].setdefault(segment_id, attempt_source.get())
        return result

    projector.complete_content = complete_content
    return counts


def build(config: dict):
    env = connect(config['world'])
    faults = config.get('faults') or {}
    env.claims = ClaimLedger(env.redis)
    claims._redis_client = lambda: env.claims  # the same shared Redis, with this process's claims noted
    projector = Projector(env.store, lambda item, uri: PAYLOAD)
    metrics = serving_module._metrics()
    metrics.oldest_leader = LeaderLease(env.store, QUEUE_METRICS, ttl_seconds=20)
    lease_ttl = float(faults.get('lease_ttl') or 60)
    service = Serving(
        env.store,
        metrics=metrics,
        projector=projector,
        leader=LeaderLease(env.store, SERVING_MAINTENANCE, ttl_seconds=lease_ttl),
        legacy_metrics_leader=LeaderLease(env.store, SERVING_LEGACY_METRICS, ttl_seconds=lease_ttl),
    )
    serving_module.serving_for_stage = lambda stage: service
    routes.serving_for_stage = lambda stage: service
    if config.get('tick'):
        tick = float(config['tick'])
        serving_module.serving_tick_seconds = lambda: tick
    if faults.get('wake_settle'):
        commit_wake.SETTLE_SECONDS = float(faults['wake_settle'])
    if faults.get('backoff_base'):
        # Compressed time: the follow-up scan's first backoff step (60 s) has no setting, so it is set here.
        projection_followup.BACKOFF_BASE_SECONDS = float(faults['backoff_base'])
    if faults.get('claim_lease'):
        # Compressed time: the advisory claim's lease (300 s) and the re-offer of a row that met a claim
        # (half of it) are constants in the product. Redis takes the lease as whole seconds.
        lease = max(1, int(float(faults['claim_lease'])))
        claims.LEASE_SECONDS = lease
        projection_followup_recent.CLAIM_BUSY_REOFFER_SECONDS = lease / 2
    if faults.get('time_scale'):
        # Compressed time: the recent-commits read and the follow-up pushes keep their proportions.
        scale = float(faults['time_scale'])
        for module, names in (
            (
                projection_followup_recent,
                (
                    'RECENT_MIN_AGE_SECONDS',
                    'RECENT_MAX_AGE_SECONDS',
                    'RECENT_READ_SPACING_SECONDS',
                    'LEAD_FRESH_SECONDS',
                    'OFFERED_SLACK_SECONDS',
                ),
            ),
            (followup_push, ('SOURCE_GAP_SECONDS', 'SOURCE_WINDOW_SECONDS', 'CLAIM_BUSY_WALK_DELAY_SECONDS')),
        ):
            for name in names:
                setattr(module, name, getattr(module, name) / scale)
    return env, service, projector


def state(service, projector, passes: dict, newest: dict, held: dict, closings: dict, claimed=None) -> dict:
    followups = projector.followups
    ledger, stalled = claimed or (None, {})
    retries = None if followups is None else followups.retries
    outcomes = {name: int(commit_wake.COMMIT_WAKE.labels(name)._value.get()) for name in commit_wake.OUTCOMES}
    coalescer = commit_wake._wakes
    return {
        'passes': dict(passes),
        'wake': outcomes,
        'wakes_in_memory': 0 if coalescer is None else coalescer.pending(),
        'wake_receipts': len(commit_wake._received),
        'wake_busy': len(commit_wake._busy),
        'followups_running': 0 if followups is None else len(followups.tasks),
        'followups_queued': (
            0 if followups is None else len(followups.pending) + len(followups.targeted_pending) + len(followups.owed)
        ),
        'followups_owed_by_walks': len(projector.chain_followups),
        'followups_stalled': len(held),
        'stalled_rows': list(held),
        # This process, the follow-up claims it holds now (key -> token), and the attempts stopped
        # inside their claim (``stall_in_claim``).
        'pid': os.getpid(),
        'claims_held': (
            {} if ledger is None else {key: token for key, token in dict(ledger.held).items() if ':followup:' in key}
        ),
        'stalled_in_claim': {sid: dict(entry) for sid, entry in dict(stalled).items()},
        # The follow-up scan's read of recent commits: does this process lead, and what it holds.
        'leads': service.recent_lead.current(),
        'recent_queued': 0 if followups is None else len(followups.recent_pending),
        'recent_offered': 0 if followups is None else len(followups.recent.offered),
        'push_awaited': len(followup_push._awaited),
        # A waiting row has an entry and, while it waits, a timer: count the rows once.
        'closing_retries': 0 if retries is None else len(set(retries.rows) | set(retries.timers)),
        'closings_failed': len(closings['first_failures']),
        'first_close_failures': dict(closings['first_failures']),
        'closed_by': dict(closings['closed_by']),
        'drain_requests': len(projector.drain_requests),
        'draining': len(projector.draining),
        'newest_read_failures': newest['failed'],
        'stock_last_read_age': (
            None if projector.stock_pace.last is None else projector.stock_pace.monotonic() - projector.stock_pace.last
        ),
        'followup_last_read_age': (
            None
            if followups is None or followups.last_discovery is None
            else time.monotonic() - followups.last_discovery
        ),
    }


async def serve(config: dict, listener: socket.socket | None) -> None:
    env, service, projector = build(config)
    newest = _inject_newest_failure(config, projector.assignment_discovery)
    held = _stall_followups(config)
    attempts = _log_attempts()
    claimed = (env.claims, _stall_in_claim(config, env.claims))
    closings = _fail_first_close(config, projector)
    passes = {'count': 0, 'errors': 0, 'seconds': 0.0, 'running': False}
    reconcile = service.reconcile_async
    clock_path = config.get('pass_clock')
    pass_time = None
    resumed = None

    def stock_clock() -> float:
        elapsed = 0.0 if resumed is None else time.monotonic() - resumed
        return (pass_time or 0.0) + elapsed

    if clock_path:
        projector.stock_pace.monotonic = stock_clock

    async def counted(**kwargs):
        nonlocal pass_time, resumed
        while True:
            if not _fault(config, 'pause_passes'):
                if not clock_path or resumed is not None:
                    break
                clock = read_json(clock_path)
                if clock is None:
                    resumed = time.monotonic()
                    break
                if clock['seconds'] != pass_time:
                    pass_time = clock['seconds']
                    break
            await asyncio.sleep(0.05)
        started = time.monotonic()
        passes['running'] = True
        try:
            result = await reconcile(**kwargs)
            passes['count'] += 1
            return result
        except Exception:
            passes['errors'] += 1
            raise
        finally:
            passes['running'] = False
            passes['seconds'] += time.monotonic() - started
            passes['finished_at'] = pass_time

    service.reconcile_async = counted

    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.verify_worker] = lambda: 1
    app.dependency_overrides[require_http_stage] = lambda: None

    @app.get('/harness/state')
    async def harness_state():
        return state(service, projector, passes, newest, held, closings, claimed)

    @app.get('/harness/metrics')
    async def harness_metrics():
        return metrics_snapshot({'state': state(service, projector, passes, newest, held, closings, claimed)})

    @app.get('/harness/attempts')
    async def harness_attempts():
        return {'running': dict(attempts['running']), 'ended': list(attempts['ended'])}

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(name, stop.set)
    parent = os.getppid()

    async def watch_parent():
        # The driver (or the zygote it owns) is gone: nobody would stop this process.
        while os.getppid() == parent:
            await asyncio.sleep(1.0)
        os._exit(3)

    watching = asyncio.create_task(watch_parent())
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=int(config['port']), log_level='warning'))
    server.install_signal_handlers = lambda: None
    serving = asyncio.create_task(server.serve(sockets=[listener] if listener is not None else None))
    runtime = start_serving_from_env()
    if runtime is None:
        raise RuntimeError('BATCH_PIPELINE_SERVING_ENABLED is not true: no serving loop would run')
    await stop.wait()
    watching.cancel()
    await stop_serving(runtime)
    server.should_exit = True
    await asyncio.gather(serving, return_exceptions=True)
    await asyncio.sleep(0.1)
    final = state(service, projector, passes, newest, held, closings, claimed)
    final['resolver_intact'] = env.resolver is reliability_experiments._resolver
    write_json(config['out'], metrics_snapshot({'state': final, 'name': config.get('name')}))


def run(config: dict, listener: socket.socket | None = None) -> None:
    logging.basicConfig(level=logging.WARNING, format='%(asctime)s %(name)s %(message)s', force=True)
    logging.getLogger('utils.batch_pipeline.commit_wake').setLevel(logging.INFO)
    if os.environ.get('PUSH_CHAIN_TRACE'):
        logging.getLogger('utils.batch_pipeline.projection').setLevel(logging.INFO)
    asyncio.run(serve(config, listener))


if __name__ == '__main__':
    with open(sys.argv[1]) as handle:
        config = json.load(handle)
    if len(sys.argv) == 3:
        with socket.socket(fileno=int(sys.argv[2])) as listener:
            run(config, listener)
    else:
        run(config)
