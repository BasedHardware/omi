"""The runs of the push-wakes whole-chain test: three arms and seven delivery scenarios, as plain functions.

Each function drives one or two worlds from start to stop and returns what it observed (no assertions:
the test module judges). They are independent of each other and run side by side, one thread each.

Arms: ``baseline`` has both rules off (today's behaviour); ``accounts`` has rule commit_wake on for the
admitted accounts only and the scans untouched (the first step of a rollout); ``new`` adds rule
batch_scan_pace, which paces both scans of its writing instances for every account. The same plan runs
in all three, so each account has its twins in the other arms.
"""

from concurrent.futures import ThreadPoolExecutor
import time
from urllib.error import URLError

from testing.batch_push_chain import collect as rows
from testing.batch_push_chain.common import RULES, write_json
from testing.batch_push_chain.plans import Timing, arm_plan, small_plan, text_ceiling
from testing.batch_push_chain.stack import Stack, World, post_wake, wait_for


def boot(
    stack: Stack,
    name: str,
    timing: Timing,
    plan: dict,
    *,
    rules=RULES,
    paced: bool = True,
    wake: str = 'random',
    faults: tuple[dict | None, ...] = (None, None),
    wake_ports=None,
    serialize_transactions: bool = False,
    pace_seconds: float | None = None,
) -> World:
    """A world with its writing instances listening and its worker seeded and pumping; nothing admitted yet.

    One writing instance per entry of ``faults``. ``pace_seconds`` names the scan pace on the rule's
    payload; left out, a compressed world names its timing's and a production world names none (the
    product's default applies)."""
    assert timing.stock_interval == timing.followup_interval  # one pace for both scans, as in the product
    if pace_seconds is None and timing.tick:
        pace_seconds = timing.stock_interval
    world = stack.world(
        name,
        rules=rules,
        pace=paced,
        pace_seconds=pace_seconds,
        settings=timing.settings(),
        tick=timing.tick,
    )
    if serialize_transactions:
        world.transaction_lock = str(world.dir / 'transactions.lock')
    for index, fault in enumerate(faults):
        if index:
            time.sleep(timing.pass_period / len(faults))  # instances of a fleet do not tick in phase
        world.start_instance(faults=fault)
    ports = None if wake_ports is None else [world.instances[index].port for index in wake_ports]
    worker = world.start_worker(plan, wake=wake, ports=ports)
    world.wait_instances()
    world.wait_worker(worker)
    return world


def poll_every(timing: Timing) -> float:
    return max(0.5, timing.pass_period / 4)


def planned(plan: dict) -> int:
    return len(plan['units'])


def stock_rows(plan: dict) -> int:
    return sum(int(owner.get('old', 1)) for owner in plan['owners'] if owner['kind'] == 'stuck')


def wait_stock_written(world: World, plan: dict, seconds: float) -> None:
    """The seeded stuck uploads' first units are written before the measured load starts, in every arm."""
    wanted = stock_rows(plan)
    if not wanted:
        return
    client = rows.client_for(world.project)
    try:
        wait_for(lambda: rows.stock_written(client) >= wanted, seconds, f'{world.name}: old stock written', every=0.5)
    finally:
        client.close()


def wait_units(
    world: World, plan: dict, seconds: float, *, stage: str = 'closed', count: int | None = None, every: float = 0.5
) -> dict:
    """Poll the world's rows until ``count`` planned units (all by default) reached ``stage``."""
    wanted = planned(plan) if count is None else count
    client = rows.client_for(world.project)
    last: dict = {}

    def reached():
        last.update(rows.progress(client))
        return last[stage] >= wanted

    try:
        wait_for(reached, seconds, f'{world.name}: {wanted} units {stage}', every=every)
    except TimeoutError:
        last['timed_out'] = True
    finally:
        client.close()
    return last


def metrics(world: World) -> list[dict]:
    return [item.metrics() for item in world.instances if not item.stopped]


QUIET = (
    'wakes_in_memory',
    'wake_receipts',
    'wake_busy',
    'followups_running',
    'followups_queued',
    'followups_owed_by_walks',
    'closing_retries',
    'drain_requests',
    'draining',
)


def wait_quiet(world: World, seconds: float) -> list[dict]:
    """Once everything is delivered, each live instance must be seen holding nothing: no wake waiting or
    retrying, no follow-up queued, owed or running, no owner drain. Returns the state each was last seen in."""
    seen: dict[str, dict] = {}

    def quiet() -> bool:
        for item in world.instances:
            if item.stopped or seen.get(item.name, {}).get('quiet'):
                continue
            state = item.state()
            seen[item.name] = {**{name: state[name] for name in QUIET}, 'quiet': not any(state[name] for name in QUIET)}
        return all(entry['quiet'] for entry in seen.values())

    try:
        wait_for(quiet, seconds, f'{world.name}: instances to hold nothing in memory', every=0.2)
    except TimeoutError:
        pass
    return [{'name': name, **entry} for name, entry in seen.items()]


def wait_timers(world: World, timing: Timing) -> dict:
    """A head-wait timer set for a row that something else then committed sleeps on to its instant and
    finds nothing to do. Once everything is delivered the worker's table must empty by itself, within the
    head wait plus the timer's margin, spread and retries."""
    worker = world.workers[-1]
    last: dict = {}

    def empty() -> bool:
        last.update(pending=worker.state().get('timers_pending'))
        return last['pending'] == 0

    try:
        wait_for(empty, timing.head_wait + 12, f'{world.name}: head-wait timers to run out', every=0.25)
    except TimeoutError:
        pass
    return last


def finish(world: World, plan: dict, timing: Timing, **extra) -> dict:
    """Stop the world's processes in order (worker, then instances) and read back everything it wrote."""
    began = time.monotonic()
    quiet = wait_quiet(world, 3 * timing.pass_period + 10)
    timers = wait_timers(world, timing)
    settled = time.monotonic()
    workers = [world.stop_worker(worker) for worker in world.workers]
    live = [item for item in world.instances if not item.stopped]
    with ThreadPoolExecutor(max_workers=max(1, len(live))) as pool:
        instances = list(pool.map(world.stop_instance, live))
    stopped = time.monotonic()
    stored = rows.collect(world.project, plan)
    return {
        'world': world.name,
        'dir': str(world.dir),
        'workers': workers,
        'instances': instances,
        'quiet': quiet,
        'timers': timers,
        'rows': stored,
        'plan': plan,
        'finish_seconds': {
            'settle': settled - began,
            'stop': stopped - settled,
            'read back': time.monotonic() - stopped,
        },
        **extra,
    }


def read_delta(before: list[dict], after: list[dict]) -> dict[str, float]:
    """Billed reads of a world's writing instances between two snapshots, by origin."""
    total: dict[str, float] = {}
    for first, last in zip(before, after):
        start, end = rows.reads(first), rows.reads(last)
        for origin, value in end.items():
            total[origin] = total.get(origin, 0.0) + value - start.get(origin, 0.0)
    return {origin: value for origin, value in sorted(total.items()) if value}


def run_arms(stack: Stack, timing: Timing) -> dict:
    """The arms side by side on fresh data, driven in lockstep so they are measured over the same seconds."""
    plan = arm_plan(stack.run, timing)
    shapes = {
        'baseline': {'rules': (), 'paced': False},
        'accounts': {'rules': RULES, 'paced': False},
        'new': {'rules': RULES, 'paced': True},
    }

    def start_arm(name: str) -> World:
        return boot(stack, name, timing, plan, serialize_transactions=True, **shapes[name])

    marks = {'begin': time.monotonic()}
    with ThreadPoolExecutor(max_workers=len(shapes)) as pool:
        arms = dict(zip(shapes, pool.map(start_arm, shapes)))
        marks['booted'] = time.monotonic()
        list(pool.map(lambda world: wait_stock_written(world, plan, 60 + 6 * timing.pass_period), arms.values()))
        time.sleep(timing.pass_period)  # one more pass each, so the stock's follow-up attempts have been made
        before = {name: metrics(world) for name, world in arms.items()}
        started = time.time()
        marks['go'] = time.monotonic()
        for world in arms.values():
            world.go()
        load = max(unit['at'] for unit in plan['units'])
        # The paced arm waits its newest-commits window and the stock reads that carry a row the newest
        # read missed (``plans.text_ceiling``); the other arms finish sooner, and this is a deadline.
        budget = (
            load
            + timing.hold
            + timing.head_wait
            + text_ceiling(plan, timing)
            + timing.followup_interval
            + 2 * timing.pass_period
            + 60
        )
        seen = dict(
            zip(arms, pool.map(lambda world: wait_units(world, plan, budget, every=poll_every(timing)), arms.values()))
        )
        # Reads are compared over one window: both arms from the same start to the same end.
        after = {name: metrics(world) for name, world in arms.items()}
        window = time.time() - started
        marks['closed'] = time.monotonic()
        phases = {
            'start processes and seed old stock': marks['booted'] - marks['begin'],
            'old stock written': marks['go'] - marks['booted'],
            'load to last upload closed': marks['closed'] - marks['go'],
        }
        done = pool.map(
            lambda name: finish(
                arms[name],
                plan,
                timing,
                progress=seen[name],
                reads=read_delta(before[name], after[name]),
                window_seconds=window,
                started=started,
                phases=phases,
            ),
            arms,
        )
        return dict(zip(arms, done))


def scenario_budget(timing: Timing, plan: dict) -> float:
    """How long a scenario may take after its load starts before it is reported as not delivered.

    Includes the stock path a row can wait for, the newest-commits window it may have to wait out first
    when the scans are paced, and the follow-up read that closes it."""
    return timing.head_wait + text_ceiling(plan, timing) + timing.followup_interval + 2 * timing.pass_period + 60


def cohort_owners(plan: dict) -> list[str]:
    return [owner['id'] for owner in plan['owners'] if owner['id'].split('-')[3] == 'on']


def run_unreachable(stack: Stack, timing: Timing) -> dict:
    """Scenario 1: every commit-wake call fails for the whole run (nothing listens on the port)."""
    cells = [('clean', True, 2), ('clean', True, 2), ('dead', True, 2), ('clean', False, 1)]
    plan = small_plan(stack.run, timing, cells, spacing=3.0)
    world = boot(stack, 'unreachable', timing, plan, wake='unreachable')
    started = world.go()
    seen = wait_units(world, plan, scenario_budget(timing, plan), every=poll_every(timing))
    return finish(world, plan, timing, progress=seen, started=started)


def run_newest_fails(stack: Stack, timing: Timing) -> dict:
    """Scenario 5: the newest-commits read fails on every pass of every instance, and no wake arrives."""
    cells = [('clean', True, 2), ('clean', True, 2), ('dead', True, 2), ('clean', False, 1)]
    plan = small_plan(stack.run, timing, cells, spacing=3.0)
    fault = {'newest_fail': True, 'pass_clock': True}
    faults = (fault, fault)
    world = boot(stack, 'newestfail', timing, plan, wake='unreachable', faults=faults)
    clock_path = world.dir / 'pass-clock.json'

    # Each pass runs to completion at one simulated instant. Give the worker real time to
    # publish the load while the clock is parked, then let the serving passes discover it.
    def wait_pass(seconds: float) -> None:
        wait_for(
            lambda: all(item.state()['passes'].get('finished_at') == seconds for item in world.instances),
            60 + timing.pass_period,
            f'{world.name}: serving pass at {seconds:g} s to finish',
        )

    wait_pass(0)
    started = world.go()
    budget = scenario_budget(timing, plan)
    committed = wait_units(world, plan, budget, stage='committed')
    if committed.get('timed_out'):
        raise TimeoutError(f'{world.name}: not all units committed at clock zero: {committed}')
    pending = {unit['sid'] for unit in plan['units']}
    written_at = {}
    client = rows.client_for(world.project)
    try:
        # Stop the measured window at the next paced read. A row found beyond the
        # latency bound (or still unwritten here) fails the test even if it closes later.
        for step in range(1, int(timing.stock_interval / timing.pass_period)):
            seconds = step * timing.pass_period
            write_json(str(clock_path), {'seconds': seconds})
            wait_pass(seconds)
            wait_for(
                lambda: all(
                    not (state['drain_requests'] or state['draining'])
                    for state in (item.state() for item in world.instances)
                ),
                60,
                f'{world.name}: owner drains from the pass at {seconds:g} s',
            )
            for sid, unit in rows.unit_rows(client, sorted(pending)).items():
                if unit.get('written_at') is not None:
                    written_at[sid] = seconds
                    pending.remove(sid)
            if not pending:
                break
    finally:
        client.close()
        clock_path.unlink()
    seen = wait_units(world, plan, budget, every=poll_every(timing))
    return finish(world, plan, timing, progress=seen, started=started, written_at_pass=written_at)


# Rounds of duplicate wakes while rows flow. A round names every owner on every instance, so a few
# rounds already make each wake of the window a duplicate many times over (early and late rounds carry
# the rest of the count the test needs). More than that only adds contention: every accepted wake starts
# a walk, and the walks compete with the pump's commits for the emulator's collection locks (a contended
# transaction costs 2 s there). The old loop posted one round every 0.25 s in compressed time, which
# starved the pump on a loaded runner and could outlast the scenario's budget.
DURING_WAKE_ROUNDS = 4
# How long one wake call may take to be acknowledged. The harness client allows 5 s by default
# (``stack.post_wake``, and the worker stand-in's own sender in ``worker.py``); the product's sender
# gives up at ``COMMIT_WAKE_TIMEOUT_SECONDS`` (3 s) and counts ``send_failed``. On a loaded runner the
# route can need more than the harness's 5 s to answer, so the driver allows a couple of serving passes
# on top. A call that still times out is a hint the product would have dropped: counted as lost, never
# a scenario failure. An ack slower than the product's 3 s is a production ``send_failed`` the harness
# does not reproduce, so the two budgets are not the same number.
WAKE_ACK_SECONDS = 5.0


def run_duplicates(stack: Stack, timing: Timing) -> dict:
    """Scenario 6: wakes before any row exists, many times over while rows flow, and after all is written.

    Every call names every account of the world, admitted or not; the worker's own wakes go to every
    instance twice. A few rounds while rows flow already make every wake of the window a duplicate many
    times over, and posting more only takes the emulator's collection locks from the pump's commits. A
    call the runner is too busy to acknowledge is a hint the harness's sender would have dropped (the
    product's own sender would count it ``send_failed``): it is counted as lost, and the rows still have
    to arrive. Every phase still counts its attempts, so a route that never answers fails the test
    instead of passing as if its wakes had made the duplicates."""
    cells = [('clean', True, 3), ('clean', True, 3), ('dead', True, 2), ('clean', False, 2)]
    plan = small_plan(stack.run, timing, cells, spacing=3.0)
    world = boot(stack, 'duplicates', timing, plan, wake='everywhere_twice')
    owners = [owner['id'] for owner in plan['owners']]
    ports = [item.port for item in world.instances]
    posted = {phase: {'calls': 0, 'acked': 0, 'accepted': 0, 'lost': 0} for phase in ('early', 'during', 'late')}
    ack_seconds = WAKE_ACK_SECONDS + 2 * timing.pass_period

    def post(phase: str) -> None:
        for port in ports:
            posted[phase]['calls'] += 1
            try:
                accepted = post_wake(port, owners, timeout=ack_seconds)
            except (TimeoutError, URLError) as error:
                if isinstance(error, URLError) and not isinstance(error.reason, TimeoutError):
                    raise
                # A hint the runner was too busy to acknowledge is one the product would have dropped
                # too, and the scans still have to deliver its rows. Only acknowledged calls enter the
                # admission comparison; the test bounds what may be lost.
                posted[phase]['lost'] += 1
                continue
            posted[phase]['acked'] += 1
            posted[phase]['accepted'] += accepted

    post('early')  # ahead of every row: the walk finds nothing to write
    started = world.go()
    client = rows.client_for(world.project)
    deadline = time.monotonic() + scenario_budget(timing, plan)
    seen: dict = {}
    rounds = 0
    try:
        while True:
            if rounds < DURING_WAKE_ROUNDS:
                post('during')
                rounds += 1
            seen = rows.progress(client)
            if seen['closed'] >= planned(plan):
                break
            if time.monotonic() >= deadline:
                seen['timed_out'] = True
                break
            time.sleep(timing.pass_period)
    finally:
        client.close()
    wait_for(lambda: all(item.state()['wakes_in_memory'] == 0 for item in world.instances), 60, 'wakes to run')
    before = rows.collect(world.project, plan, phone=False)
    for _ in range(3):
        post('late')  # after the scan and the earlier wakes wrote everything
    wait_for(lambda: all(item.state()['wakes_in_memory'] == 0 for item in world.instances), 60, 'late wakes to run')
    return finish(
        world,
        plan,
        timing,
        progress=seen,
        started=started,
        wakes_posted=posted,
        admitted_accounts=len(cohort_owners(plan)),
        text_before_late_wakes=before['text'],
    )


def run_instance_killed(stack: Stack, timing: Timing) -> dict:
    """Scenario 2: an instance dies holding accepted wakes and owed follow-ups; the other one delivers.

    The victim's wakes never walk (its settle delay is lengthened) and, once the fault is switched on,
    the follow-ups it starts never run: both stay in its memory. Three steps, each made certain by
    holding one instance's serving pass for a few seconds:

    1. warm-up, victim held: the survivor writes and closes one upload, so its paced follow-up read has
       run and its interval is counting;
    2. survivor held: the victim's scan writes the ``owed`` uploads and keeps their follow-ups;
    3. victim held too: the ``woken`` units commit and their wakes are accepted by the victim.

    Then the victim gets SIGKILL and the survivor's pass is let go.
    """
    warm = small_plan(stack.run, timing, [('clean', True, 1)], first=20, gate='warm')
    owed = small_plan(stack.run, timing, [('clean', True, 2), ('clean', True, 2)], spacing=2.0)
    woken = small_plan(stack.run, timing, [('clean', True, 1), ('dead', True, 1)], first=10, gate='woken')
    plan = {
        'owners': warm['owners'] + owed['owners'] + woken['owners'],
        'units': warm['units'] + owed['units'] + woken['units'],
    }
    faults = ({'wake_settle': 600.0}, None)
    world = boot(stack, 'killed', timing, plan, wake='first', faults=faults, wake_ports=[0])
    victim, survivor = world.instances
    patience = 60 + 3 * timing.pass_period

    def hold(item) -> None:
        item.fault('pause_passes', True)
        wait_for(lambda: not item.state()['passes']['running'], patience, f'{item.name} to finish its pass')

    wait_for(
        lambda: all(item.state()['stock_last_read_age'] is not None for item in world.instances),
        patience,
        'both instances to make a first pass',
    )
    hold(victim)
    world.go('warm')
    wait_units(world, plan, patience, count=len(warm['units']), every=0.25)
    wait_for(lambda: survivor.state()['followup_last_read_age'] is not None, patience, 'the survivor to read')
    hold(survivor)
    survivor_before = survivor.state()
    victim.fault('stall_followups', True)
    victim.fault('pause_passes', False)
    started = world.go()
    done = len(warm['units']) + len(owed['units'])
    wait_units(world, plan, patience, stage='written', count=done, every=0.25)
    wait_for(lambda: victim.state()['followups_stalled'] >= 1, 30, 'the victim to hold owed follow-ups')
    hold(victim)
    accepted = victim.state()['wake']['accepted']
    world.go('woken')
    wait_units(world, plan, patience, stage='committed', every=0.25)
    wait_for(lambda: victim.state()['wake']['accepted'] > accepted, 30, 'the victim to accept the last wakes')
    held = victim.state()
    world.kill_instance(victim)
    killed = time.time()
    survivor.fault('pause_passes', False)
    seen = wait_units(world, plan, scenario_budget(timing, plan), every=poll_every(timing))
    return finish(
        world,
        plan,
        timing,
        progress=seen,
        started=started,
        killed=killed,
        victim_at_kill=held,
        survivor_before=survivor_before,
        warm_units=[unit['sid'] for unit in warm['units']],
        owed_units=[unit['sid'] for unit in owed['units']],
        woken_units=[unit['sid'] for unit in woken['units']],
    )


def run_worker_restarted(stack: Stack, timing: Timing) -> dict:
    """Scenario 3: the worker gets SIGKILL while head-wait timers are pending; a new worker process starts."""
    cells = [('vendor', True, 1), ('vendor', True, 1), ('vendor', False, 1)]
    plan = small_plan(stack.run, timing, cells)
    world = boot(stack, 'restart', timing, plan)
    first = world.workers[0]
    started = world.go()
    wait_for(lambda: first.state().get('timers_pending', 0) >= 2, 60, 'head-wait timers to be pending', every=0.05)
    at_kill = first.state()
    world.kill_worker(first)
    killed = time.time()
    second = world.start_worker(plan, admit=False, seed=False)
    world.wait_worker(second)
    seen = wait_units(world, plan, scenario_budget(timing, plan), every=poll_every(timing))
    return finish(world, plan, timing, progress=seen, started=started, killed=killed, worker_at_kill=at_kill)


def run_instances_down(stack: Stack, timing: Timing) -> dict:
    """Scenario 4: no writing instance runs while units commit, for longer than the newest-commits window."""
    cells = [('clean', True, 2), ('clean', True, 2), ('clean', False, 2), ('clean', False, 1)]
    plan = small_plan(stack.run, timing, cells, spacing=2.0)
    world = boot(stack, 'down', timing, plan)
    wait_for(
        lambda: all(item.state()['stock_last_read_age'] is not None for item in world.instances),
        60 + 2 * timing.pass_period,
        'both instances to make a first pass',
    )
    for item in list(world.instances):
        world.stop_instance(item)
    started = world.go()
    wait_units(world, plan, 60, stage='committed')
    committed = time.time()
    time.sleep(timing.recent_window + 1.0)
    restarted = time.time()
    for index in range(2):
        if index:
            time.sleep(timing.pass_period / 2)
        world.start_instance()
    world.wait_instances()
    seen = wait_units(world, plan, scenario_budget(timing, plan), every=poll_every(timing))
    return finish(world, plan, timing, progress=seen, started=started, committed=committed, restarted=restarted)


# Scenario 7 in production timing: the pace an operator would start rule batch_scan_pace at.
STARTING_PACE_SECONDS = 120.0
# The follow-up scan's first backoff step: the product's, and the compressed world's.
BACKOFF_SECONDS = 60.0
COMPRESSED_BACKOFF_SECONDS = 6.0


def run_closing_fails(stack: Stack, timing: Timing) -> dict:
    """Scenario 7: the closing step of every upload fails once while both scans are paced.

    One writing instance, so that nothing but its own next attempt can close an upload: the in-process
    retry for the accounts rule commit_wake admits, and for the others the paced follow-up discovery
    read, as before. The pace is carried by the rule's payload."""
    cells = [('clean', True, 2), ('clean', True, 2), ('clean', False, 2), ('clean', False, 2)]
    plan = small_plan(stack.run, timing, cells, spacing=3.0)
    discovery_unit = plan['units'][0]['sid']
    plan['units'][0]['gate'] = 'discovery'
    pace = timing.stock_interval if timing.tick else STARTING_PACE_SECONDS
    backoff = COMPRESSED_BACKOFF_SECONDS if timing.tick else BACKOFF_SECONDS
    fault = {
        'fail_first_close': True,
        'discover_first_close': discovery_unit,
        **({'backoff_base': backoff} if timing.tick else {}),
    }
    world = boot(stack, 'closingfails', timing, plan, faults=(fault,), pace_seconds=pace, serialize_transactions=True)
    # Let the hintless receipt trigger the first discovery on its own. Otherwise discovery can
    # fail another receipt between its write and the walk's handoff, and a late hint closes it
    # before the expected discovery retry. An empty world need not run follow-up discovery.
    started = world.go('discovery')
    wait_for(
        lambda: discovery_unit in world.instances[0].state()['first_close_failures'],
        scenario_budget(timing, plan),
        'first discovered close to fail before admitting the walk cases',
    )
    world.go()
    seen = wait_units(world, plan, scenario_budget(timing, plan), every=poll_every(timing))
    return finish(
        world,
        plan,
        timing,
        progress=seen,
        started=started,
        pace_seconds=pace,
        backoff_seconds=backoff,
        discovery_unit=discovery_unit,
    )


SCENARIOS = {
    'unreachable': run_unreachable,
    'instance_killed': run_instance_killed,
    'worker_restarted': run_worker_restarted,
    'instances_down': run_instances_down,
    'newest_fails': run_newest_fails,
    'duplicates': run_duplicates,
    'closing_fails': run_closing_fails,
}
