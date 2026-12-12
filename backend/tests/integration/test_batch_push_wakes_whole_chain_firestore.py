"""Batch pipeline, polling to push: the whole chain, today's behaviour against the two rules.

Rule ``commit_wake`` is per account: the commit wake, the head-wait timer, the gone-head skip and the
in-process retry of a failed closing attempt. Rule ``batch_scan_pace`` is one switch for every account:
it paces both serving scans, at the interval its payload names.

The claim under test: every push is only a hint. The database row stays the truth and the timed scans
still deliver everything, so nothing is lost, written twice or left with an upload that never closes,
whether a hint arrives once, many times, early, late or never.

What runs (``testing/batch_push_chain``), as separate OS processes on the loopback Firestore emulator and
a private ``redis-server``:

- a worker per world: the production ``Pump`` (lanes, publication, per-owner drain, maintenance, ready
  discovery, head-wait timers) over the real scheduler and ordered merge, the upload route's admission
  transaction with the intake row it writes, and ``CommitWakeSender`` posting over loopback HTTP;
- two writing instances per world: ``start_serving_from_env`` unchanged (serving pass with maintenance,
  first scan, follow-up scan, owner drain, and the service's other loops) and the real
  ``POST /v2/batch-pipeline/commit-wake`` route behind uvicorn; real Firestore transactions, the real
  owner claim and usage counters on Redis with Lua.

What is not real: the GPU and its stored result (scripted: a result at once, a failure first, or a policy
hold), the worker's spend check (every lease allowed), artifact storage, the paid recovery recogniser,
Cloud Tasks (enrichment), the search index, the plan lookup, the route's OIDC check. Admission enters at
the route's transaction, not over HTTP with audio. The rules are switched through the resolver seam
(``config.reliability_experiments.configure_resolver``: per account, and for every account), never
through the development override.

Arms (same accounts, same uploads, side by side on fresh data):

- ``baseline``: both rules off;
- ``accounts``: ``commit_wake`` on for the ``on`` accounts only, ``batch_scan_pace`` off. The first step
  of a rollout: the ``off`` accounts share the workers and instances and must see no change;
- ``new``: the same, plus ``batch_scan_pace`` on, so both scans of the writing instances are paced for
  every account, the ``off`` ones included.

Account classes: nothing ahead; dead units ahead that hold their place; old vendor-route units ahead
that never finish; a unit that fails once and returns on the scheduler's retry with a follower ready
behind it; a unit refused by a policy hold that returns after the head wait with a follower behind it.
Each arm also holds old uploads that can never close, which every scan keeps reading.

Seven delivery scenarios, each in a world of its own with both rules on (``commit_wake`` for the ``on``
accounts, the scans paced): the wake
endpoint unreachable; a writing instance killed with wakes and owed follow-ups in memory; the worker
killed with head-wait timers pending; no writing instance up while units commit; the newest-commits read
failing; duplicate, early and late wakes; the closing step of every upload failing once.

Time. The default mode compresses what has a setting so the run fits the emulator-proofs job
(``testing/batch_push_chain/plans.py`` lists every value): head wait 60 to 10 s, policy hold 180 to 90 s,
serving pass every 20 to 2 s, newest-commits window 120 to 12 s, the scan pace 300 to 20 s, empty-lane
back-off 10 to 2 s. ``PUSH_CHAIN_TIMINGS=production`` runs the same tests with production's
values. In both modes the scenario worlds start once the arms' worlds have stopped (the arms are the only
timed comparison), so a run takes the arms plus the slowest scenario rather than the longer of the two: 129 s
on a loaded CI runner against 98 s when the seven worlds ran beside the arms; the emulator-proofs job budget
pays that, not a weaker comparison. A paced world's interval travels on the rule's payload,
as an operator would set it; a production-timing world names none and gets the product's 300 s, except
scenario 7, which names 120 s (the pace the rule is meant to start at). In both modes the pump runs one
flight and one publication at a time, because the emulator locks a whole collection for any transaction
that queries it (see ``plans.py``).

Other switches: ``PUSH_CHAIN_DIR`` keeps logs, ``results.json`` and ``report.txt`` there;
``PUSH_CHAIN_ONLY=arms,unreachable`` runs a subset; ``PUSH_CHAIN_SPAWN=exec`` starts each instance with
its own interpreter instead of a fork; ``PUSH_CHAIN_TRACE=1`` names the code behind each contended
transaction in the process logs.

Run: FIRESTORE_EMULATOR_HOST=127.0.0.1:<port> \\
     pytest -q -s tests/integration/test_batch_push_wakes_whole_chain_firestore.py
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import threading
import time
import traceback

import pytest

from testing.batch_push_chain import collect as rows, report
from testing.batch_push_chain.common import RULES
from testing.batch_push_chain.plans import CLASSES, COMPRESSED, PRODUCTION, text_ceiling
from testing.batch_push_chain.scenarios import QUIET, SCENARIOS, run_arms
from testing.batch_push_chain.stack import Stack
from utils.batch_pipeline.projection_closing_retry import RETRY_DELAYS, RETRY_JITTER

pytestmark = pytest.mark.integration

TIMING = PRODUCTION if os.getenv('PUSH_CHAIN_TIMINGS', '').strip().lower() == 'production' else COMPRESSED
PASS = TIMING.pass_period
# Two runs of the same arm differ by this much: one serving pass, one lock timeout of the emulator (2 s:
# two transactions that read then write the same rows wait that long there) and a second.
TOLERANCE = PASS + 3.0
# Fixed product durations no setting scales.
WORKER_LEASE_SECONDS = 30.0
PUMP_MAINTENANCE_SECONDS = 5.0
# The emulator's lock timeout: what one contended transaction costs there.
EMULATOR_LOCK_SECONDS = 2.0
# A scenario that starts only once another one's world has stopped. Every world is a handful of processes
# on one machine and the arms are compared on their timings, so a scenario added later takes a finished
# one's place instead of adding to the peak load (a CI runner had none to spare: a harness call of another
# scenario timed out when scenario 7 first ran beside all the others). The arms are the suite's only timed
# comparison, so every scenario waits for them: beside the seven scenario worlds a class median moved by
# more than the tolerance between two runs of the same commit (a contended transaction and a wake's
# busy-claim retries cost seconds each on a loaded runner), which measured the machine, not the rules.
STARTS_AFTER = {**{name: 'arms' for name in SCENARIOS}, 'closing_fails': 'unreachable'}


@pytest.fixture(scope='module')
def runs(tmp_path_factory):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('requires a loopback Firestore emulator')
    root = Path(os.getenv('PUSH_CHAIN_DIR') or tmp_path_factory.mktemp('push_chain'))
    jobs = {'arms': run_arms, **SCENARIOS}
    only = {name.strip() for name in os.getenv('PUSH_CHAIN_ONLY', '').split(',') if name.strip()}
    if only:
        jobs = {name: job for name, job in jobs.items() if name in only}
    started = time.monotonic()
    stack = Stack(root, fork=os.getenv('PUSH_CHAIN_SPAWN', 'fork') != 'exec').start()
    results: dict = {}
    stopped = {name: threading.Event() for name in jobs}

    def one(name: str) -> None:
        try:
            earlier = STARTS_AFTER.get(name)
            if earlier in stopped:  # not selected (PUSH_CHAIN_ONLY): nothing to wait for
                stopped[earlier].wait()
            results[name] = jobs[name](stack, TIMING)
        except Exception:
            results[name] = {'error': traceback.format_exc()}
        finally:
            stopped[name].set()

    try:
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            list(pool.map(one, jobs))
    finally:
        stack.stop()
    wall = time.monotonic() - started
    text = report.render(results, TIMING, wall)
    (root / 'results.json').write_text(json.dumps(results, default=str))
    (root / 'report.txt').write_text(text)
    print('\n' + text)
    results['_wall'] = wall
    results['_zygote'] = getattr(stack, 'zygote_hello', None)
    return results


def got(runs: dict, name: str) -> dict:
    if name not in runs:
        pytest.skip(f'{name} was not selected (PUSH_CHAIN_ONLY)')
    if 'error' in runs[name]:
        pytest.fail(f'{name} did not run to the end:\n{runs[name]["error"]}')
    return runs[name]


def worlds(runs: dict) -> dict[str, dict]:
    """Every world that ran, by name: the two arms and the scenarios."""
    made = {}
    for name, result in runs.items():
        if name.startswith('_') or 'error' in result:
            continue
        if name == 'arms':
            made.update({f'arms/{arm}': world for arm, world in result.items()})
        else:
            made[name] = result
    return made


def delivery_problems(result: dict) -> list[str]:
    """Everything that would mean a unit was lost, written twice, or left with an upload that never closes."""
    problems = []
    if (result.get('progress') or {}).get('timed_out'):
        problems.append(f"not delivered in time: {result['progress']}")
    planned: dict[str, list[str]] = {}
    for unit in result['rows']['units']:
        planned.setdefault(unit['owner'], []).append(unit['sid'])
        label = f"{unit['owner'].split('-', 2)[2]}/{unit['sid']}"
        if not unit['admitted']:
            problems.append(f'{label}: never admitted')
            continue
        if unit['state'] != 'committed' or unit['merge_pending']:
            problems.append(f"{label}: job state {unit['state']}, still pending in the log: {unit['merge_pending']}")
        if unit['projection_state'] != 'completed':
            problems.append(f"{label}: result row left {unit['projection_state']}")
        for stamp in ('ready_at', 'committed_at', 'written_at', 'closed_at'):
            if not isinstance(unit.get(stamp), (int, float)):
                problems.append(f'{label}: no {stamp}')
        if unit.get('phone') != 'completed':
            problems.append(f"{label}: the phone's status read answers {unit.get('phone')}")
    for owner, text in result['rows']['text'].items():
        label = owner.split('-', 2)[2]
        expected = set(planned.get(owner, []))
        for sid, count in text['by_unit'].items():
            if count != 1:
                problems.append(f'{label}: the text of {sid} is in the conversation {count} times')
            if sid not in expected and not sid.startswith('s-'):
                problems.append(f'{label}: text of an unplanned unit {sid}')
        missing = expected - set(text['by_unit'])
        if missing:
            problems.append(f'{label}: no text for {sorted(missing)}')
        if text['segments'] != sum(text['by_unit'].values()):
            problems.append(f"{label}: {text['segments']} lines stored, {sum(text['by_unit'].values())} accounted for")
    stored = result['rows']
    # One old unit per ``old`` of every account whose class has old stock (the plan the worker seeded from).
    with_old_stock = ('dead', 'aged', 'vendor', 'stuck')
    seeded = sum(int(owner.get('old', 1)) for owner in result['plan']['owners'] if owner['kind'] in with_old_stock)
    if (
        stored['old_units'] != seeded
        or stored['old_units_still_holding_place'] != seeded
        or stored['old_units_with_a_result']
    ):
        problems.append(
            f"old units changed: {seeded} seeded, {stored['old_units']} found, "
            f"{stored['old_units_still_holding_place']} still hold their place, "
            f"{stored['old_units_with_a_result']} got a result"
        )
    for worker in result['workers']:
        state = (worker or {}).get('state') or {}
        if state.get('failed_admits') or state.get('pump_error'):
            problems.append(f"worker: failed admissions {state.get('failed_admits')}, pump {state.get('pump_error')}")
    if result['workers'][-1] is None:
        problems.append('the last worker left no final state')
    return problems


def assert_delivered(result: dict) -> None:
    problems = delivery_problems(result)
    assert not problems, '\n'.join(problems)


def spans(units: list[dict], start: str, end: str) -> list[float]:
    return rows.spans(units, start, end)


def instance_counter(result: dict, name: str, **labels) -> float:
    return sum(rows.counter(snapshot, name, **labels) for snapshot in result['instances'])


def wake_outcomes(result: dict, outcome: str) -> int:
    return sum(
        ((snapshot or {}).get('state') or {}).get('wake', {}).get(outcome, 0) for snapshot in result['instances']
    )


# --- the processes are what the test says they are -------------------------------------------------


def test_each_arm_runs_the_rules_it_is_named_for(runs):
    arms = got(runs, 'arms')
    if runs['_zygote'] is not None:
        assert runs['_zygote']['threads'] == 1, 'the zygote must fork with nothing but its main thread'
    switched = {
        name: (arm['workers'][-1]['state']['rules'], arm['workers'][-1]['state']['pace']) for name, arm in arms.items()
    }
    assert switched == {'baseline': ([], False), 'accounts': (sorted(RULES), False), 'new': (sorted(RULES), True)}
    for name, world in worlds(runs).items():
        for snapshot in world['instances']:
            assert snapshot is not None, f'{name}: an instance left no final state'
            assert snapshot['state']['resolver_intact'], f'{name}: the per-account resolver was replaced'
    baseline, accounts, new = arms['baseline'], arms['accounts'], arms['new']
    # Baseline: no wake is sent, accepted or walked, no timer is set, no wait is skipped, no scan is paced.
    assert baseline['workers'][-1]['state']['sent']['calls'] == 0
    assert wake_outcomes(baseline, 'received') == 0
    assert instance_counter(baseline, 'omi_batch_projection_stock_passes_total') == 0
    assert rows.counter(baseline['workers'][-1], 'omi_batch_pipeline_merge_wait_timer_total') == 0
    assert all('gone_head_skip' not in unit['flags'] for unit in baseline['rows']['units'])
    # With commit_wake: the cohort's rows travel the push path; no row of an account outside it does.
    for arm in (accounts, new):
        assert all('gone_head_skip' not in unit['flags'] for unit in arm['rows']['units'] if not unit['cohort'])
        assert any('gone_head_skip' in unit['flags'] for unit in arm['rows']['units'] if unit['cohort'])
        assert instance_counter(arm, 'omi_batch_pipeline_commit_to_text_seconds_count', path='wake', cohort='off') == 0
        assert instance_counter(arm, 'omi_batch_pipeline_commit_to_text_seconds_count', path='wake', cohort='on') > 0
        assert wake_outcomes(arm, 'received') == wake_outcomes(arm, 'accepted') > 0
    # The per-account rule alone paces no scan; the scans' own rule paces both.
    paced = 'omi_batch_projection_stock_passes_total'
    followups = 'omi_batch_pipeline_projection_followup_outcomes_total'
    assert instance_counter(accounts, paced) == 0
    assert instance_counter(accounts, followups, outcome='discovery_paced') == 0
    assert instance_counter(new, paced, outcome='paced') > 0
    assert instance_counter(new, followups, outcome='discovery_paced') > 0


def test_every_row_a_sweep_wrote_is_counted_with_the_read_that_found_it(runs):
    """The sweep-read counter is fed by the projector's own write hook, in real sweeps of every world:
    it moves exactly once per row written on path ``sweep``, and only a paced read's rows can carry
    ``main`` or ``finish``."""
    problems = []
    for name, world in worlds(runs).items():
        by_sweep = sum(count for path, count in report.paths(world).items() if path.startswith('sweep/'))
        counted = instance_counter(world, 'omi_batch_pipeline_sweep_writes_total')
        if counted != by_sweep:
            problems.append(f'{name}: {by_sweep:.0f} rows written by a sweep, {counted:.0f} counted with a read')
    assert not problems, '\n'.join(problems)
    assert sum(
        instance_counter(world, 'omi_batch_pipeline_sweep_writes_total') for world in worlds(runs).values()
    ), 'no sweep wrote a row in any world'


# --- arms ------------------------------------------------------------------------------------------


@pytest.mark.parametrize('arm', ['baseline', 'accounts', 'new'])
def test_every_unit_is_written_once_and_every_upload_closes(runs, arm):
    assert_delivered(got(runs, 'arms')[arm])


def test_every_arm_stores_the_same_text_per_account(runs):
    arms = got(runs, 'arms')
    counts = {
        name: {owner.split('-', 2)[2]: text['segments'] for owner, text in arm['rows']['text'].items()}
        for name, arm in arms.items()
    }
    assert counts['baseline'] == counts['accounts'] == counts['new']
    # Not only as many lines: the same planned units, each once. (Every unit carries the same scripted
    # words, so which units are in a conversation is the whole of its text.)
    units = {
        name: {
            owner.split('-', 2)[2]: {sid: count for sid, count in text['by_unit'].items() if sid.startswith('u-')}
            for owner, text in arm['rows']['text'].items()
        }
        for name, arm in arms.items()
    }
    assert units['baseline'] == units['accounts'] == units['new']
    per_account = TIMING.units_per_owner
    assert all(
        count == (TIMING.stuck_uploads if account.startswith('stuck') else per_account)
        for account, count in counts['new'].items()
    ), counts['new']


def held_units(arm: dict, account: str) -> tuple[dict, list[dict]]:
    """The held account's head and the units behind it."""
    units = [unit for unit in arm['rows']['units'] if unit['owner'].split('-', 2)[2] == account]
    head = next(unit for unit in units if unit['role'] == 'head')
    return head, [unit for unit in units if unit['role'] != 'head']


def test_the_log_order_is_the_same_in_every_arm(runs):
    arms = got(runs, 'arms')
    late = {
        name: {
            owner.split('-', 2)[2]: positions for owner, positions in rows.late_positions(arm['rows']['units']).items()
        }
        for name, arm in arms.items()
    }
    problems = []
    for name, arm in arms.items():
        for account, positions in sorted(late[name].items()):
            kind = account.split('-')[0]
            if kind == 'held':
                # The head is refused once by policy and returns after TIMING.hold; the units behind it
                # are ready at once and pass it after the head wait. Which one the log records first is
                # a race between that return and their own commit: a loaded runner can delay a follower
                # past the return and the head then commits first (CI run 46809256962 attempt 1 did).
                # Require only what is independent of the machine: the held unit is the only one that
                # may be late, it really waited its hold, and when a follower did go first it used a
                # sanctioned release, never a skip of a head about to return.
                head, followers = held_units(arm, account)
                others = [position for position in positions if position != 0]
                if others:
                    problems.append(f'{name}/{account}: units {others} were passed; only the held unit may be late')
                head_seq = head.get('log_sequence')
                for unit in followers:
                    seq = unit.get('log_sequence')
                    if seq is None or head_seq is None or seq > head_seq:
                        continue  # it committed after the head returned: it followed the head, it did not pass it
                    flags = set(unit['flags'])
                    if not flags & {'head_wait_bypass', 'gone_head_skip'}:
                        problems.append(f"{name}/{unit['sid']}: passed the held head without a sanctioned release")
                    if 'head_wait_bypass' in flags and unit['committed_at'] - unit['ready_at'] < TIMING.head_wait - 0.5:
                        problems.append(f"{name}/{unit['sid']}: passed the held head before the wait ended")
                returned, admitted = head.get('ready_at'), head.get('admitted_at')
                held_for = (
                    returned - admitted
                    if isinstance(returned, (int, float)) and isinstance(admitted, (int, float))
                    else None
                )
                if held_for is None or held_for < TIMING.hold - 1:
                    took = 'no stamped return' if held_for is None else f'{held_for:.1f} s'
                    problems.append(f'{name}/{account}: the held unit returned after {took}, before its hold')
            elif kind == 'slow' and TIMING is COMPRESSED:
                continue  # judged below: a 10 s wait is close to the 5 s retry on a loaded machine
            elif positions:
                problems.append(f'{name}/{account}: units {positions} were passed')
        # A unit about to finish is never passed early: a follower of a retrying unit is never committed
        # through the gone-head skip, and if it did commit past it, it had waited out the whole head wait.
        for unit in arm['rows']['units']:
            if unit['kind'] != 'slow' or unit['role'] == 'head':
                continue
            waited = unit['committed_at'] - unit['ready_at']
            if 'gone_head_skip' in unit['flags']:
                problems.append(f"{name}/{unit['sid']}: skipped the wait behind a unit that was about to return")
            if 'head_wait_bypass' in unit['flags'] and waited < TIMING.head_wait - 0.5:
                problems.append(f"{name}/{unit['sid']}: passed its head after {waited:.1f} s, before the wait ended")
    if TIMING is PRODUCTION:
        # The held head's order is the race judged above from each arm's own log; the rest is fixed.
        fixed = lambda marks: {account: value for account, value in marks.items() if not account.startswith('held')}
        assert fixed(late['baseline']) == fixed(late['accounts']) == fixed(late['new']), late
    else:
        same = lambda marks: {
            account: value for account, value in marks.items() if not account.startswith(('slow', 'held'))
        }
        assert same(late['baseline']) == same(late['accounts']) == same(late['new'])
    assert not problems, '\n'.join(problems)


@pytest.mark.parametrize('arm', ['accounts', 'new'])
def test_accounts_outside_the_cohort_are_served_as_in_baseline(runs, arm):
    """Neither rule may slow anyone who is not on the push path: not the cohort's wakes on shared workers
    and instances (``accounts``), and not the paced scans (``new``).

    Tolerance (``TOLERANCE``): over all such accounts, the median wait from commit to text and from text
    to a closed upload may exceed baseline's by one serving pass plus three seconds. Bound: none of their
    rows waits longer for its text than the stock path allows (``plans.text_ceiling``), or longer for its
    upload to close than one follow-up interval plus two passes. Where the scans are paced (``new``), the
    text bound includes one newest-commits window and the stock reads the plan's pages can require: that
    read samples a random half page inside the window on every pass, so a row it did not offer before its
    window passed is carried by the paced stock scan instead (see ``ProjectionDiscovery.recent_page``).
    Their order wait is not a scan's doing; it must still be the whole head wait behind a unit that cannot
    arrive, as in baseline."""
    arms = {name: world for name, world in got(runs, 'arms').items() if name in ('baseline', arm)}
    off = {name: report.cell(world['rows']['units'], None, False) for name, world in arms.items()}
    problems = []
    for label, start, end in (
        ('committed to written', 'committed_at', 'written_at'),
        ('written to closed', 'written_at', 'closed_at'),
    ):
        before, after = report.median(off['baseline'], start, end), report.median(off[arm], start, end)
        if after > before + TOLERANCE:
            problems.append(f'{label}: median {after:.2f} s in the {arm} arm, {before:.2f} s in baseline')
    written = report.largest(off[arm], 'committed_at', 'written_at')
    closed = report.largest(off[arm], 'written_at', 'closed_at')
    # A row of an account without a wake is written by the newest-commits read or, when that read did not
    # offer it, by a stock read. The newest-commits read samples a random point inside its window on every
    # pass, so a pass of a loaded runner can land after a row's commit for that row's whole window; the row
    # then waits for the stock scan. Paced (``new``) that is the window it waited out, then the stock reads
    # the plan's pages need to reach it; unpaced (``accounts``) the stock scan runs on every pass, so one
    # stock interval (the same ceiling as before) still covers the row.
    text_bound = text_ceiling(arms[arm]['plan'], TIMING, paced=arm == 'new')
    if written > text_bound:
        problems.append(f'a row waited {written:.1f} s for its text, past {text_bound:.0f} s')
    if closed > TIMING.followup_interval + 2 * PASS + 2:
        problems.append(f'an upload waited {closed:.1f} s to close, past the follow-up interval')
    for name, world in arms.items():
        for kind in ('dead', 'aged'):
            for admitted in (True, False) if name == 'baseline' else (False,):
                for unit in report.cell(world['rows']['units'], kind, admitted):
                    waited = unit['committed_at'] - unit['ready_at']
                    if 'head_wait_bypass' not in unit['flags'] or waited < TIMING.head_wait - 0.5:
                        problems.append(f"{name}/{unit['sid']}: committed after {waited:.1f} s with {unit['flags']}")
    assert not problems, '\n'.join(problems)


@pytest.mark.parametrize('arm', ['accounts', 'new'])
def test_cohort_accounts_are_not_slower_than_baseline_in_any_class(runs, arm):
    """Tolerance (``TOLERANCE``): a class median may exceed baseline's by one serving pass plus three seconds.

    The paced arm, compressed, is the exception: a cohort row there may be written by a paced read
    itself, so every span that ends at the write measures the pace, not the rules. Those spans are
    judged against the pace instead, at the end of this test."""
    arms = got(runs, 'arms')
    # Compressed, rule batch_scan_pace slows both scans 15x, so a row a read finds waits for it, and which
    # rows the wakes carried is not fixed: a class median of four rows there cannot say what a wake costs
    # (one CI run of a commit measured its slow class at 8.0 s in this arm, 1.4 s in the unpaced baseline,
    # every row of it carried by the pace; the passing attempt of the same commit measured 0.5 s). The
    # production timings keep the comparison: the wake must carry the cohort before the 300 s pace.
    paced = arm == 'new' and TIMING is not PRODUCTION
    # Both of these end at the write, so they carry the span the pace sets: a row's ready and commit
    # instants are the pump's business (no scan paces the ready discovery or the ordered commit), and the
    # write after them is the pace's. ``ready>committed``, which no scan touches, stays compared — except
    # the slow class's, whose scripted retry sets it (see below).
    paced_spans = ('committed to written', 'result ready to written')
    problems = []
    for kind in CLASSES:
        before = report.cell(arms['baseline']['rows']['units'], kind, True)
        after = report.cell(arms[arm]['rows']['units'], kind, True)
        stages = [
            ('written to closed', 'written_at', 'closed_at'),
        ]
        if kind != 'held':
            # ``held``: the arms put the commit at different instants by design — baseline waits out the
            # head wait, the cohort skips it — and the cohort's write is then a wake, which may meet a busy
            # owner claim and retry on the coalescer's schedule (up to SETTLE_SECONDS + the busy delays).
            # The span from commit to write therefore measures those two instants, not the class's cost.
            # Its residual slack: the end-to-end median below carries the baseline follower's head wait, so a
            # cohort regression smaller than that wait stays invisible for this class; the other classes'
            # commit-to-write stages, which skip the same head, are the tight check for a slow wake (in the
            # unpaced arm, and in the paced one under the production timings).
            stages.append(('committed to written', 'committed_at', 'written_at'))
        if kind != 'slow' or TIMING is PRODUCTION:
            # Compressed, the order wait of the slow class is the scripted retry (5 s) against a 10 s head
            # wait on a loaded machine, in either arm: it is reported, not compared.
            stages += [
                ('result ready to committed', 'ready_at', 'committed_at'),
                ('result ready to written', 'ready_at', 'written_at'),
            ]
        for label, start, end in stages:
            if paced and label in paced_spans:
                continue  # judged against the pace, not the unpaced baseline: see below
            was, now = report.median(before, start, end), report.median(after, start, end)
            if now > was + TOLERANCE:
                problems.append(f'{kind}: {label}, median {now:.2f} s in the {arm} arm, {was:.2f} s in baseline')
    # Where the unit ahead cannot arrive in time, the wait is gone for the cohort and unchanged without the rules.
    # The cohort's follower still pays the emulator's lock, contended on a loaded runner: allow three of those.
    for kind in ('dead', 'aged', 'held'):
        was = report.median(
            report.cell(arms['baseline']['rows']['units'], kind, True, followers=True), 'ready_at', 'committed_at'
        )
        now = report.median(
            report.cell(arms[arm]['rows']['units'], kind, True, followers=True), 'ready_at', 'committed_at'
        )
        if was < TIMING.head_wait - 1 or now > max(3.0, 3 * EMULATOR_LOCK_SECONDS):
            problems.append(f'{kind}: order wait {was:.2f} s in baseline, {now:.2f} s for the cohort')
    assert not problems, '\n'.join(problems)
    # The class exists to prove the skip, not only a median: a median can hide one follower that waited and
    # one that did not. The follower admitted behind its head commits without the head wait. (Later held
    # followers are not gated: in the production timings their head's remaining hold can be shorter than its
    # head wait by the time they are ready, and the skip is then correctly declined.)
    gated = [unit for unit in report.cell(arms[arm]['rows']['units'], 'held', True, followers=True) if unit['gated']]
    assert gated, 'the arm has no held follower admitted behind its head'
    kept = [unit['sid'] for unit in gated if 'gone_head_skip' not in (unit.get('flags') or [])]
    assert not kept, f'{arm}: held followers that kept the head wait: {kept}'
    if paced:
        # What a row the paces found costs: one interval is the longest it waits for the read that takes
        # it (the newest-commits read is never paced, so a commit inside its window is found by the next
        # pass and an older one by the interval's next lap), and two passes and one contended transaction
        # cover the write. One CI run of a commit sat at 13.5 s on its slowest cohort row; a wake-carried
        # row is a second or two. Past this bound a row the paces are meant to deliver did not arrive,
        # which is what this arm proves; the rule's own cost is the unpaced arm's comparison above.
        bound = max(TIMING.stock_interval, TIMING.recent_window) + 2 * PASS + EMULATOR_LOCK_SECONDS
        waited = rows.spans(report.cell(arms[arm]['rows']['units'], None, True), 'committed_at', 'written_at')
        assert waited, f'{arm}: no cohort row carries both a commit and a write'
        assert max(waited) <= bound, f'a cohort row waited {max(waited):.1f} s for its text, past the pace'


def test_with_the_scans_paced_the_writing_instances_read_no_more_per_unit_than_in_baseline(runs):
    """The per-account rule alone adds the wake walks' reads and removes none (reported, not judged)."""
    arms = got(runs, 'arms')
    units = len(arms['new']['rows']['units'])
    baseline, new = (sum(arms[name]['reads'].values()) / units for name in ('baseline', 'new'))
    assert baseline > 0 and new > 0
    assert new <= baseline, f'{new:.1f} reads per unit in the new arm, {baseline:.1f} in baseline'


def test_nothing_is_left_in_memory_once_everything_is_delivered(runs):
    problems = []
    for name, world in worlds(runs).items():
        last = world['workers'][-1]['state']
        # The timer table empties by itself: a timer whose row something else committed runs out and goes.
        if world['timers'].get('pending') != 0 or last['timers_pending'] or last['wakes_waiting_to_send']:
            problems.append(
                f"{name}: worker held {world['timers'].get('pending')} head-wait timers after everything was "
                f"delivered, and stopped with {last['timers_pending']} timers and "
                f"{last['wakes_waiting_to_send']} wakes unsent"
            )
        for seen in world['quiet']:
            if not seen['quiet']:
                problems.append(
                    f"{name}/{seen['name']}: still holding {({key: seen[key] for key in QUIET if seen[key]})}"
                )
        for snapshot in world['instances']:
            state = snapshot['state']
            held = {key: state[key] for key in ('wakes_in_memory', 'wake_receipts', 'wake_busy') if state[key]}
            if held:
                problems.append(f"{name}/{snapshot['name']}: stopped holding {held}")
    assert not problems, '\n'.join(problems)


# --- guaranteed delivery ---------------------------------------------------------------------------


def test_1_the_wake_endpoint_is_unreachable_for_the_whole_run(runs):
    """Bound: every row is written within the stock path of ``plans.text_ceiling`` of its commit, which
    adds the newest-commits window a row the newest read missed waits out before the paced stock scan
    carries it (the wake that would have been a hint is never sent, so every row is a scan's)."""
    result = got(runs, 'unreachable')
    assert_delivered(result)
    worker = result['workers'][-1]['state']
    assert worker['sent']['calls'] > 0 and worker['sent']['failed'] == worker['sent']['calls']
    assert 'sent' not in worker['wake_sender'] and worker['wake_sender']['send_failed'] > 0
    assert wake_outcomes(result, 'received') == 0
    assert instance_counter(result, 'omi_batch_projection_stock_passes_total', outcome='paced') > 0
    assert not any(path.startswith('wake/') for path in report.paths(result))
    bound = text_ceiling(result['plan'], TIMING)
    assert max(spans(result['rows']['units'], 'committed_at', 'written_at')) <= bound


def test_2_an_instance_dies_holding_wakes_and_owed_rows_and_the_survivor_delivers(runs):
    """Bound: everything is written and closed within the stock interval plus the follow-up interval plus
    three passes of the kill."""
    result = got(runs, 'instance_killed')
    assert_delivered(result)
    victim, killed = result['victim_at_kill'], result['killed']
    assert victim['wakes_in_memory'] >= 1 and victim['wake']['walk_started'] == 0, 'the victim held no wake'
    assert victim['followups_stalled'] >= 1, 'the victim held no owed follow-up'
    # The survivor had made its stock read and its follow-up read before: both were pacing from then on.
    assert result['survivor_before']['stock_last_read_age'] is not None
    assert result['survivor_before']['followup_last_read_age'] is not None
    units = {unit['sid']: unit for unit in result['rows']['units']}
    for sid in result['owed_units']:
        # Written by the victim, whose memory alone knew a follow-up was owed; closed by the survivor.
        assert units[sid]['written_at'] < killed < units[sid]['closed_at'], units[sid]
    for sid in result['woken_units']:
        # Committed, with the only hint in the victim's memory; written by the survivor's scan.
        assert units[sid]['committed_at'] < killed < units[sid]['written_at'], units[sid]
    assert len(result['instances']) == 1 and wake_outcomes(result, 'received') == 0
    bound = TIMING.stock_interval + TIMING.followup_interval + 3 * PASS + 5
    assert max(unit['closed_at'] for unit in units.values()) - killed <= bound


def test_3_the_worker_restarts_with_head_wait_timers_pending(runs):
    """The dead worker's timers are gone. The units commit when a ready-discovery pass reaches them after
    the wait: the writing service's, or the new worker's once the dead worker's maintenance lease lapses
    (that pass may set a fresh timer, which is as good).

    Bound: a unit commits no later than its head wait plus that lease (30 s), one maintenance round (5 s)
    and two serving passes."""
    result = got(runs, 'worker_restarted')
    assert_delivered(result)
    assert result['worker_at_kill']['timers_pending'] >= 2, 'no timer was pending when the worker was killed'
    assert result['workers'][0] is None, 'the first worker was to die without a word'
    bound = TIMING.head_wait + WORKER_LEASE_SECONDS + PUMP_MAINTENANCE_SECONDS + 2 * PASS + 5
    for unit in result['rows']['units']:
        waited = unit['committed_at'] - unit['ready_at']
        assert 'head_wait_bypass' in unit['flags'] and 'gone_head_skip' not in unit['flags'], unit
        assert TIMING.head_wait - 0.5 <= waited <= bound, f"{unit['sid']} committed after {waited:.1f} s"


def test_4_no_writing_instance_is_up_while_units_commit(runs):
    """Bound: every row is written within one stock interval plus two passes of the instances' start."""
    result = got(runs, 'instances_down')
    assert_delivered(result)
    restarted = result['restarted']
    units = result['rows']['units']
    # Out of the newest-commits read's reach by the time an instance exists again.
    assert all(unit['committed_at'] <= restarted - TIMING.recent_window for unit in units)
    assert all(unit['written_at'] >= restarted for unit in units)
    assert wake_outcomes(result, 'received') == 0
    bound = TIMING.stock_interval + 2 * PASS + 10
    assert max(unit['written_at'] for unit in units) - restarted <= bound


def test_5_the_newest_commits_read_fails_and_every_pass_falls_back_to_a_whole_page(runs):
    """Bound: every row is written within five passes of its commit, well inside the scan pace: it is found
    by the whole-page fallback of the next passes, not by waiting for a paced read. (Three passes is the
    usual case; two more allow for a contended transaction, which costs the emulator's 2 s lock timeout, on a
    loaded machine.)"""
    result = got(runs, 'newest_fails')
    assert_delivered(result)
    for snapshot in result['instances']:
        assert snapshot['state']['newest_read_failures'] > 0
        assert rows.counter(snapshot, 'omi_batch_projection_stock_passes_total', outcome='read') > 0
        assert rows.counter(snapshot, 'omi_batch_projection_stock_passes_total', outcome='paced') == 0
        assert rows.counter(snapshot, 'omi_fallback_total', from_mode='recent_discovery', to_mode='main_cursor') > 0
    assert wake_outcomes(result, 'received') == 0
    bound = 5 * PASS + 6
    assert bound < TIMING.stock_interval
    assert max(spans(result['rows']['units'], 'committed_at', 'written_at')) <= bound


def test_6_duplicate_early_and_late_wakes_write_each_row_once(runs):
    """A walk a wake started may find nothing, meet a busy owner claim or give up on a contended
    transaction; whatever each of them did, every row is in its conversation once."""
    result = got(runs, 'duplicates')
    assert_delivered(result)
    posted, admitted = result['wakes_posted'], result['admitted_accounts']
    for phase, counts in posted.items():
        # Every attempt named every account; only the cohort's are accepted. A call the route did not
        # acknowledge is a hint the product's sender would have dropped too, so it is counted as lost
        # rather than failing the run; every attempt is still counted, and a phase the route never
        # answered fails here instead of passing as if its wakes had made the duplicates.
        assert counts['calls'] > 0, (phase, counts)
        assert counts['acked'] + counts['lost'] == counts['calls'], (phase, counts)
        assert counts['acked'] > 0, (phase, counts)
        assert counts['accepted'] == counts['acked'] * admitted, (phase, counts)
    units = len(result['rows']['units'])
    assert wake_outcomes(result, 'accepted') >= 3 * units, 'too few wakes to call them duplicates'
    assert wake_outcomes(result, 'walk_empty') > 0, 'no wake found its row already written'
    # The late wakes changed nothing: the same lines, the same content revision of every conversation.
    assert result['text_before_late_wakes'] == result['rows']['text']


def test_7_the_closing_step_fails_once_for_every_upload_while_the_scans_are_paced(runs):
    """Each upload's first closing attempt fails (an injected fault in the closing step, after the text
    is written). One writing instance, so only its own next attempt can close the upload.
    Discovery can see a persisted receipt before a walk hands over its hint. Drop one unit's
    hints to exercise that ordering and use the actual first-close source for every unit.

    Bound, admitted accounts whose first close is owed or targeted: close within the first retry delay stretched by its whole
    jitter, plus three contended transactions on the emulator, two serving passes of a loaded machine and
    three seconds. That is below the scan pace in both timing modes: no paced read is involved, which the
    attempt counts by source below state exactly.

    All other attempts close through discovery. Allow one paced read for the first attempt if it
    was discovered, and bound recovery from the injected failure by the scan backoff plus one pace."""
    result = got(runs, 'closing_fails')
    assert_delivered(result)
    units = result['rows']['units']
    on, off = [unit for unit in units if unit['cohort']], [unit for unit in units if not unit['cohort']]
    assert len(on) == len(off) == 4
    assert len(result['instances']) == 1
    state = result['instances'][0]['state']
    first_failures, closed_by = state['first_close_failures'], state['closed_by']
    unit_ids = {unit['sid'] for unit in units}
    assert set(first_failures) == set(closed_by) == unit_ids, 'every upload must fail once and then close'
    first_sources = Counter(attempt['source'] for attempt in first_failures.values())
    walk_sources = {'owed', 'targeted'}
    assert set(first_sources) <= walk_sources | {'discovered'}
    forced_unit = result['discovery_unit']
    assert forced_unit in {unit['sid'] for unit in on}
    assert first_failures[forced_unit]['source'] == 'discovered'
    assert closed_by[forced_unit] == 'discovered'
    retried = {unit['sid'] for unit in on if first_failures[unit['sid']]['source'] in walk_sources}
    rule_off = {unit['sid'] for unit in off if first_failures[unit['sid']]['source'] in walk_sources}
    assert retried and rule_off, 'both walk-initiated cases must exercise the retry rule'
    assert closed_by == {sid: 'retried' if sid in retried else 'discovered' for sid in unit_ids}
    retries = lambda outcome: instance_counter(
        result, 'omi_batch_pipeline_projection_closing_retry_total', outcome=outcome
    )
    attempts = lambda outcome, source: instance_counter(
        result, 'omi_batch_pipeline_projection_followup_outcomes_by_source_total', outcome=outcome, source=source
    )
    closed = lambda source: instance_counter(result, 'omi_batch_pipeline_text_to_closed_seconds_count', source=source)
    for source, count in first_sources.items():
        assert attempts('retry', source) >= count, (source, first_sources)
    assert retries('scheduled') >= len(retried) and retries('fired') >= len(retried)
    assert retries('rule_off') >= len(rule_off)
    assert attempts('completed', 'retried') == closed('retried') == len(retried)
    assert not retries('exhausted') and not retries('dropped_full') and not retries('owner_unknown')
    assert attempts('completed', 'discovered') == closed('discovered') == len(unit_ids - retried)
    assert closed('owed') == closed('targeted') == 0
    assert instance_counter(result, 'omi_batch_pipeline_projection_followup_outcomes_total', outcome='discovery_paced')
    pace, backoff = result['pace_seconds'], result['backoff_seconds']
    quick = RETRY_DELAYS[0] * (1 + RETRY_JITTER) + 3 * EMULATOR_LOCK_SECONDS + 2 * PASS + 3
    assert quick < pace
    for unit in units:
        sid = unit['sid']
        failed = first_failures[sid]
        if sid in retried:
            assert unit['closed_at'] - unit['written_at'] <= quick, sid
        elif failed['source'] == 'discovered':
            assert failed['at'] - unit['written_at'] <= pace + 2 * PASS + 5, sid
            assert unit['closed_at'] - failed['at'] <= backoff + pace + 2 * PASS + 5, sid
        else:
            assert unit['closed_at'] - unit['written_at'] <= backoff + pace + 2 * PASS + 5, sid
    # Every row the sweep wrote itself is counted with the read that found it. Which read found one varies
    # between runs, and must: a new process reads the stock (the main cursor and the finish page) on its
    # first pass whatever the pace, and again every pace interval, while the newest-commits read runs on
    # every pass. A row a stock pass offers is counted ``main`` or ``finish`` (unit test
    # ``test_the_sweep_names_the_read_that_found_each_row_it_writes``), so this world may carry those writes
    # as well as ``newest`` ones; that no upload waited for one is the bounds and close sources above. How
    # many rows the sweep writes at all also varies: no wake is sent for the other accounts, and an owner the
    # sweep handed to the drain is the drain's from then on.
    writes = lambda **labels: instance_counter(result, 'omi_batch_pipeline_sweep_writes_total', **labels)
    by_sweep = sum(count for path, count in report.paths(result).items() if path.startswith('sweep/'))
    assert writes(read='newest') + writes(read='main') + writes(read='finish') == by_sweep
