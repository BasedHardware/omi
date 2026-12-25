"""Experiment ``commit_wake``: a GPU commit tells the serving backend which owner to project.

The GPU pump commits a result but cannot write it into the conversation; the serving backend finds
the committed row on its next sweep. Off for an owner (the default) that stays exactly so: the pump's
hook drops the owner, the worker sends nothing and builds neither a client nor a thread, and the
endpoint accepts nothing for that owner. On for an owner, the pump's ``on_committed`` hook queues the
owner id, one background thread posts it to ``/v2/batch-pipeline/commit-wake``, and the endpoint asks
for one targeted walk of that owner's log. The wake is a hint: every failure is
swallowed and the sweep remains the backstop.
"""

import asyncio
import json
import threading
from pathlib import Path

import pytest
from fastapi import HTTPException

from config import reliability_experiments
from routers import batch_pipeline as routes
from utils.batch_pipeline import commit_wake
from utils.batch_pipeline.compute_client import ComputeClient

EXPERIMENT = 'commit_wake'
SERVING = 'https://serving.test'
BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')


@pytest.fixture
def off(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')


def test_the_experiment_is_registered_and_off_by_default(off):
    assert EXPERIMENT in reliability_experiments.EXPERIMENTS
    assert commit_wake.enabled('owner-a') is False
    assert commit_wake.enabled(None) is False


# --- Worker side ---


def test_off_the_hook_sends_nothing_and_builds_neither_client_nor_thread(off, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_SHADOW_RECOVERY_API_URL', SERVING)
    from utils.batch_pipeline import compute_client

    monkeypatch.setattr(compute_client, 'shadow_from_env', lambda: pytest.fail('no client while off'))
    hook = commit_wake.sender_from_env()
    hook({'owner_id': 'owner-a', 'segment_id': 's1'})
    assert hook._thread is None and hook._pending == {}
    assert hook.flush() == 0


def test_the_hook_decides_per_owner(off, monkeypatch):
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda name, uid: name == EXPERIMENT and uid == 'in')
    calls = []
    hook = commit_wake.CommitWakeSender(lambda owners: calls.append(list(owners)) or len(owners), start_thread=False)
    hook({'owner_id': 'in'})
    hook({'owner_id': 'out'})
    assert hook.flush() == 1 and calls == [['in']]


def test_without_a_serving_target_the_pump_gets_no_hook(on, monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_SHADOW_RECOVERY_API_URL', raising=False)
    assert commit_wake.sender_from_env() is None


def test_on_the_hook_posts_to_the_serving_backend(on, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_SHADOW_RECOVERY_API_URL', SERVING)
    sent = threading.Event()
    calls = []

    class Client:
        def commit_wake(self, owners):
            calls.append(list(owners))
            sent.set()
            return len(owners)

    from utils.batch_pipeline import compute_client

    monkeypatch.setattr(compute_client, 'shadow_from_env', Client)
    hook = commit_wake.sender_from_env()
    assert isinstance(hook, commit_wake.CommitWakeSender)
    hook({'owner_id': 'owner-a', 'segment_id': 's1'})
    assert sent.wait(5), 'the background thread sends without being asked'
    assert calls == [['owner-a']]


def test_an_owner_waits_once_and_calls_are_bounded(on):
    calls = []
    hook = commit_wake.CommitWakeSender(lambda owners: calls.append(list(owners)) or len(owners), start_thread=False)
    for index in range(40):
        hook({'owner_id': f'owner-{index}'})
        hook({'owner_id': f'owner-{index}'})  # a second commit of the same owner before the call
    assert hook.flush() == 40
    assert [len(call) for call in calls] == [32, 8]
    assert calls[0][:2] == ['owner-0', 'owner-1'], 'arrival order'
    assert hook.flush() == 0, 'nothing is sent twice'


def test_entries_without_a_usable_owner_and_overflow_are_dropped(on):
    calls = []
    hook = commit_wake.CommitWakeSender(lambda owners: calls.append(list(owners)) or len(owners), start_thread=False)
    for entry in ({}, {'owner_id': None}, {'owner_id': ''}, {'owner_id': 'x' * 129}, 'not a row'):
        hook(entry)
    assert hook.flush() == 0 and calls == []
    for index in range(commit_wake.MAX_PENDING_OWNERS + 50):
        hook({'owner_id': f'owner-{index}'})
    assert hook.flush() == commit_wake.MAX_PENDING_OWNERS


def test_a_failed_call_is_swallowed_and_later_owners_still_go(on, caplog):
    calls = []

    def send(owners):
        calls.append(list(owners))
        if len(calls) == 1:
            raise TimeoutError('serving backend busy')
        return len(owners)

    hook = commit_wake.CommitWakeSender(send, start_thread=False)
    hook({'owner_id': 'owner-a'})
    assert hook.flush() == 0, 'the failed owner is dropped: the sweep finds its row'
    hook({'owner_id': 'owner-b'})
    assert hook.flush() == 1
    assert calls == [['owner-a'], ['owner-b']]
    assert 'owner-a' not in caplog.text and 'owner-b' not in caplog.text, 'no identity in the log'


class Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, _limit):
        return self.body


def test_the_client_sends_owner_ids_with_the_worker_token():
    seen = {}

    def send(request, timeout):
        seen.update(url=request.full_url, body=json.loads(request.data), auth=request.get_header('Authorization'))
        seen['timeout'] = timeout
        return Response(b'{"accepted": 2}')

    client = ComputeClient(SERVING, SERVING, 'dev', token=lambda: 'worker-token', send=send)
    assert client.commit_wake(['owner-a', 'owner-b']) == 2
    assert seen == {
        'url': SERVING + '/v2/batch-pipeline/commit-wake',
        'body': {'stage': 'dev', 'owner_ids': ['owner-a', 'owner-b']},
        'auth': 'Bearer worker-token',
        'timeout': 3,
    }


@pytest.mark.parametrize('body', [b'[]', b'{"accepted": "2"}', b'{"accepted": 3}', b'{"accepted": -1}', b'{}'])
def test_the_client_refuses_a_receipt_it_cannot_read(body):
    client = ComputeClient(SERVING, SERVING, 'dev', token=lambda: 't', send=lambda request, timeout: Response(body))
    with pytest.raises(ValueError):
        client.commit_wake(['owner-a', 'owner-b'])


# --- Serving side ---


class Wakes:
    def __init__(self):
        self.requested = []

    def request(self, owner_id):
        self.requested.append(owner_id)
        return True


def test_off_the_endpoint_accepts_nothing_and_starts_nothing(off, monkeypatch):
    wakes = Wakes()
    monkeypatch.setattr(commit_wake, 'wakes', lambda: wakes)
    body = routes.CommitWakeRequest(stage='dev', owner_ids=['owner-a'])
    assert asyncio.run(routes.commit_wake(body)) == {'accepted': 0}
    assert wakes.requested == []


def test_on_the_endpoint_asks_for_one_walk_per_owner(on, monkeypatch):
    wakes = Wakes()
    monkeypatch.setattr(commit_wake, 'wakes', lambda: wakes)
    body = routes.CommitWakeRequest(stage='dev', owner_ids=['owner-a', 'owner-b', 'owner-a', 'x' * 129])
    assert asyncio.run(routes.commit_wake(body)) == {'accepted': 2}
    assert wakes.requested == ['owner-a', 'owner-b']


def test_on_a_wake_for_another_stage_is_refused(on, monkeypatch):
    wakes = Wakes()
    monkeypatch.setattr(commit_wake, 'wakes', lambda: wakes)
    with pytest.raises(HTTPException) as refused:
        asyncio.run(routes.commit_wake(routes.CommitWakeRequest(stage='prod', owner_ids=['owner-a'])))
    assert refused.value.status_code == 409
    assert wakes.requested == []


def test_the_request_is_bounded():
    with pytest.raises(ValueError):
        routes.CommitWakeRequest(stage='dev', owner_ids=[])
    with pytest.raises(ValueError):
        routes.CommitWakeRequest(stage='dev', owner_ids=['o'] * 33)
    with pytest.raises(ValueError):
        routes.CommitWakeRequest(stage='dev', owner_ids=['owner-a'], extra=1)


def test_the_endpoint_is_authenticated_as_the_worker_on_the_serving_audience(monkeypatch):
    from utils import cloud_tasks

    seen = {}

    def verify(request, *, audience, invoker_sa, log_failure):
        seen.update(audience=audience, invoker=invoker_sa)
        return 1

    monkeypatch.setattr(cloud_tasks, 'verify_configured_cloud_tasks_oidc', verify)
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_AUDIENCE', 'https://admission.test')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', SERVING)
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT', 'worker@test')
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'tasks@test')

    class Url:
        path = '/v2/batch-pipeline/commit-wake'

    class Request:
        url = Url()

    routes.verify_worker(Request())
    assert seen == {'audience': SERVING, 'invoker': 'worker@test'}


def test_a_wake_walks_at_once_and_a_wake_during_the_walk_adds_exactly_one(monkeypatch):
    walks = []

    async def scenario():
        gate = asyncio.Event()

        async def walk(owner_id):
            walks.append(owner_id)
            if len(walks) == 1:
                await gate.wait()

        monkeypatch.setattr(commit_wake, '_project_owner', walk)
        monkeypatch.setattr(commit_wake, '_wakes', None)
        monkeypatch.setattr(commit_wake, 'SETTLE_SECONDS', 0.0)
        coalescer = commit_wake.wakes()
        coalescer.request('owner-a')
        await asyncio.sleep(0.05)
        assert walks == ['owner-a'], 'nothing but the settle delay stands before the first walk'
        coalescer.request('owner-a')
        coalescer.request('owner-a')
        gate.set()
        for _ in range(100):
            if coalescer.pending() == 0:
                break
            await asyncio.sleep(0.01)
        assert coalescer.pending() == 0

    asyncio.run(scenario())
    monkeypatch.setattr(commit_wake, '_wakes', None)
    assert walks == ['owner-a', 'owner-a'], 'no head-wait round, one follow-up for the wakes that arrived meanwhile'


# --- Dependable and measured: counters, the retry on a busy owner claim, and the timing series ---

from utils.batch_pipeline import commit_to_text, provider_drain, worker_metrics
from utils.batch_pipeline.projection import Walk
from utils.batch_pipeline.serving import Serving


def counted(counter, outcomes):
    return {outcome: counter.labels(outcome)._value.get() for outcome in outcomes}


@pytest.fixture
def wake_counts(monkeypatch):
    """The serving counter's movement during one test, with clean per-process wake state."""
    monkeypatch.setattr(commit_wake, '_wakes', None)
    monkeypatch.setattr(commit_wake, '_received', {})
    monkeypatch.setattr(commit_wake, '_busy', {})
    before = counted(commit_wake.COMMIT_WAKE, commit_wake.OUTCOMES)

    def moved():
        after = counted(commit_wake.COMMIT_WAKE, commit_wake.OUTCOMES)
        return {
            outcome: int(after[outcome] - before[outcome]) for outcome in after if after[outcome] != before[outcome]
        }

    return moved


class WalkingService:
    """Stands in for Serving: one scripted walk per try, in order; the last one repeats."""

    def __init__(self, *walks):
        self.walks = list(walks)
        self.calls = []
        self.claim_first = []

    async def drain_settled_async(self, owner_id, *, origin, started, claim_first=False):
        self.calls.append((owner_id, origin))
        self.claim_first.append(claim_first)
        started()
        walk = self.walks.pop(0) if len(self.walks) > 1 else self.walks[0]
        if isinstance(walk, Exception):
            raise walk
        return walk


def run_wakes(monkeypatch, service, owners, *, during_sleep=None, concurrency=None):
    """Request a wake per owner on a coalescer whose sleeps are recorded, not waited."""
    from utils.batch_pipeline import serving as serving_module

    monkeypatch.setattr(serving_module, 'serving_for_stage', lambda stage: service)
    sleeps = []

    async def scenario():
        async def sleep(seconds):
            sleeps.append(seconds)
            if seconds and during_sleep is not None:
                during_sleep(coalescer, seconds)
            await asyncio.sleep(0)

        options = {} if concurrency is None else {'concurrency': concurrency}
        coalescer = provider_drain.OwnerDrainCoalescer(
            commit_wake._project_owner,
            head_wait=lambda: 0.0,
            delay=0.0,
            retry_delays=commit_wake.BUSY_RETRY_DELAYS,
            task_name=commit_wake.TASK_NAME,
            sleep=sleep,
            **options,
        )
        monkeypatch.setattr(commit_wake, '_wakes', coalescer)
        commit_wake.request(list(owners))
        for _ in range(2000):
            if coalescer.pending() == 0:
                break
            await asyncio.sleep(0.005)
        assert coalescer.pending() == 0
        return coalescer

    asyncio.run(scenario())
    return sleeps


BUSY = Walk([], [], stop='claim_busy')
# What the walk reports when the row-by-row assignment claim is refused (owner drain off).
ROW_CLAIM_BUSY = 'blocked_projection_assignment_claim_busy'
WROTE = Walk([], ['segment-1'], stop='end')
EMPTY = Walk([], [], stop='end')


def test_every_wake_is_counted_even_when_the_rule_admits_nobody(off, wake_counts, monkeypatch):
    monkeypatch.setattr(commit_wake, 'wakes', lambda: pytest.fail('no coalescer while off'))
    assert commit_wake.request(['owner-a', 'owner-b']) == 0
    assert wake_counts() == {'received': 2}


def test_a_walk_that_writes_is_counted_once_and_timed(on, wake_counts, monkeypatch):
    service = WalkingService(WROTE)
    started = commit_wake.WAKE_START._sum.get(), sum(bucket.get() for bucket in commit_wake.WAKE_START._buckets)
    sleeps = run_wakes(monkeypatch, service, ['owner-a'])
    assert service.calls == [('owner-a', 'wake')]
    assert sleeps == [0.0], 'no settle delay and no retry'
    assert wake_counts() == {'received': 1, 'accepted': 1, 'walk_started': 1, 'walk_wrote': 1}
    assert sum(bucket.get() for bucket in commit_wake.WAKE_START._buckets) == started[1] + 1
    assert commit_wake._received == {} and commit_wake._busy == {}


def test_a_busy_owner_claim_is_retried_and_the_second_try_writes(on, wake_counts, monkeypatch):
    service = WalkingService(BUSY, WROTE)
    sleeps = run_wakes(monkeypatch, service, ['owner-a'])
    assert service.calls == [('owner-a', 'wake')] * 2
    assert sleeps == [0.0, commit_wake.BUSY_RETRY_DELAYS[0]]
    assert wake_counts() == {
        'received': 1,
        'accepted': 1,
        'walk_started': 1,
        'walk_busy': 1,
        'walk_retried': 1,
        'walk_wrote': 1,
    }
    assert commit_wake._busy == {}


def test_a_claim_that_stays_busy_is_left_to_the_sweep_after_the_last_retry(on, wake_counts, monkeypatch):
    service = WalkingService(BUSY)
    sleeps = run_wakes(monkeypatch, service, ['owner-a'])
    tries = len(commit_wake.BUSY_RETRY_DELAYS) + 1
    assert len(service.calls) == tries, 'bounded: one try and one retry per delay, then nothing'
    assert sleeps == [0.0, *commit_wake.BUSY_RETRY_DELAYS]
    assert wake_counts() == {
        'received': 1,
        'accepted': 1,
        'walk_started': 1,
        'walk_busy': tries,
        'walk_retried': tries - 1,
        'walk_gave_up': 1,
    }
    assert commit_wake._busy == {}


def test_the_row_by_row_claim_refusal_is_a_busy_claim_too(on, wake_counts, monkeypatch):
    # Owner drain off: the claim is taken per row and a refusal stops the walk as a blocked row.
    service = WalkingService(Walk([], [], stop=ROW_CLAIM_BUSY), EMPTY)
    run_wakes(monkeypatch, service, ['owner-a'])
    assert wake_counts()['walk_busy'] == 1 and wake_counts()['walk_empty'] == 1


@pytest.mark.parametrize('owner_drain, stop', [('true', 'claim_busy'), ('false', ROW_CLAIM_BUSY)])
def test_the_stop_the_real_walk_gives_for_a_held_claim_is_one_the_wake_retries(monkeypatch, owner_drain, stop):
    # The projector's own walk on the result-log model, with the owner claim held by someone else. The
    # token is read from the walk, not written by hand: a renamed stop must fail here, not pass silently.
    from contextlib import contextmanager

    from tests.unit.test_batch_pipeline_owner_chain_projection import BURST, ResultLog, chain, projector_for
    from utils.batch_pipeline import projection

    @contextmanager
    def held(namespace, key):
        yield False

    monkeypatch.setattr(projection, 'projection_claim', held)
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_DRAIN_ENABLED', owner_drain)
    monkeypatch.delenv('BATCH_PIPELINE_OWNER_CHAIN_PROJECTION_ENABLED', raising=False)
    log = ResultLog()
    chain(log, BURST, 'a', 2)
    walk = projector_for(log).walk_owner(BURST, origin='wake')
    assert walk.stop == stop and walk.advanced == []
    assert walk.stop in commit_wake.BUSY_STOPS and commit_wake._settle(walk) is True


def test_no_other_stop_of_the_walk_is_taken_for_a_busy_claim():
    from utils.batch_pipeline.projection_walk_stop import WALK_STOPS

    assert commit_wake.BUSY_STOPS == {'claim_busy', ROW_CLAIM_BUSY}
    assert commit_wake.BUSY_STOPS & WALK_STOPS == {'claim_busy'}, 'the other one is a blocked_<reason> stop'
    # The sweep's block label for the same refusal is not a walk stop and must not be mistaken for one.
    assert 'blocked_assignment_claim_busy' not in commit_wake.BUSY_STOPS


def test_a_second_wake_during_the_retry_sleep_folds_into_the_retry(on, wake_counts, monkeypatch):
    service = WalkingService(BUSY, WROTE)
    tasks = []

    def wake_again(coalescer, seconds):
        tasks.append(coalescer.pending())
        commit_wake.request(['owner-a'])
        tasks.append(coalescer.pending())

    run_wakes(monkeypatch, service, ['owner-a'], during_sleep=wake_again)
    assert tasks == [1, 1], 'no second task for the owner'
    assert len(service.calls) == 2, 'the retry started after the second wake, so it serves it: no further round'
    assert wake_counts()['accepted'] == 2 and wake_counts()['walk_wrote'] == 1


def test_a_wake_after_the_last_try_started_still_gets_its_own_round(on, wake_counts, monkeypatch):
    calls = []

    class Service:
        async def drain_settled_async(self, owner_id, *, origin, started, claim_first=False):
            started()
            calls.append(owner_id)
            if len(calls) == 1:
                commit_wake.request(['owner-a'])  # arrives while the walk runs
            return WROTE

    run_wakes(monkeypatch, Service(), ['owner-a'])
    assert calls == ['owner-a', 'owner-a']
    assert wake_counts()['walk_started'] == 2


def test_a_retrying_owner_holds_no_drain_slot_while_it_waits(on, wake_counts, monkeypatch):
    order = []

    class Service:
        async def drain_settled_async(self, owner_id, *, origin, started, claim_first=False):
            started()
            order.append(owner_id)
            return BUSY if owner_id == 'owner-a' and order.count('owner-a') == 1 else WROTE

    # One drain slot for the whole process: owner-b can only walk if owner-a's retry sleep released it.
    run_wakes(monkeypatch, Service(), ['owner-a', 'owner-b'], concurrency=1)
    assert order == ['owner-a', 'owner-b', 'owner-a']


def test_a_try_that_wrote_rows_and_then_met_a_busy_claim_is_retried_too(on, wake_counts, monkeypatch):
    # Owner drain off: the claim is taken per row, so a walk can write a row and lose the next one.
    partly = Walk([], ['segment-1'], stop=ROW_CLAIM_BUSY)
    service = WalkingService(partly, Walk([], ['segment-2'], stop='end'))
    sleeps = run_wakes(monkeypatch, service, ['owner-a'])
    assert len(service.calls) == 2 and sleeps == [0.0, commit_wake.BUSY_RETRY_DELAYS[0]]
    assert wake_counts() == {
        'received': 1,
        'accepted': 1,
        'walk_started': 1,
        'walk_wrote': 2,
        'walk_busy': 1,
        'walk_retried': 1,
    }


def test_a_wake_during_a_retry_wait_leaves_no_receipt_time_behind(on, wake_counts, monkeypatch):
    service = WalkingService(BUSY, WROTE)
    observed = []
    monkeypatch.setattr(commit_wake.WAKE_START, 'observe', observed.append)

    def wake_again(coalescer, seconds):
        if seconds in commit_wake.BUSY_RETRY_DELAYS:
            commit_wake.request(['owner-a'])
            assert 'owner-a' in commit_wake._received

    run_wakes(monkeypatch, service, ['owner-a'], during_sleep=wake_again)
    assert commit_wake._received == {}, 'the retry served that wake: a later wake is timed from its own receipt'
    assert len(observed) == 1, 'only the first try of a round is timed'


def test_a_walk_with_the_owner_chain_switched_off_is_not_counted_as_empty(on, wake_counts, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_CHAIN_PROJECTION_ENABLED', 'off')
    projector = Projecting(EMPTY)
    service, _ = serving_with(projector)
    walk = asyncio.run(service.drain_settled_async('owner-a', origin='wake'))
    assert walk.stop == 'chain_off' and projector.walks == []
    from utils.batch_pipeline.projection_walk_stop import WALK_STOPS

    assert 'chain_off' in WALK_STOPS
    run_wakes(monkeypatch, WalkingService(walk), ['owner-a'])
    assert wake_counts() == {'received': 1, 'accepted': 1, 'walk_started': 1, 'walk_stopped': 1}


@pytest.mark.parametrize(
    'walk, outcome',
    [
        (EMPTY, 'walk_empty'),
        (Walk([], [], stop='privacy_blocked'), 'walk_stopped'),
        (Walk([], [], stop='error'), 'walk_error'),
        (None, 'walk_error'),
        (Walk([], ['segment-1'], more=True, stop='deadline'), 'walk_wrote'),
    ],
)
def test_what_a_walk_came_to_is_named(on, wake_counts, monkeypatch, walk, outcome):
    run_wakes(monkeypatch, WalkingService(walk), ['owner-a'])
    moved = wake_counts()
    assert moved == {'received': 1, 'accepted': 1, 'walk_started': 1, outcome: 1}


def test_a_walk_that_raises_is_counted_and_swallowed_by_the_coalescer(on, wake_counts, monkeypatch):
    run_wakes(monkeypatch, WalkingService(RuntimeError('store down')), ['owner-a'])
    assert wake_counts() == {'received': 1, 'accepted': 1, 'walk_started': 1, 'walk_error': 1}
    assert commit_wake._busy == {}


# Reads product source: runs in the slow-guardrail lane (tests/slow_guardrail_manifest.txt).
@pytest.mark.slow
def test_a_wake_lost_with_its_process_changes_nothing_durable(on, wake_counts, monkeypatch):
    # The hint lives in memory only: an accepted wake whose task never ran left no state to repair.
    class Lost:
        def request(self, owner_id):
            return True

    monkeypatch.setattr(commit_wake, 'wakes', lambda: Lost())
    assert commit_wake.request(['owner-a']) == 1
    assert wake_counts() == {'received': 1, 'accepted': 1}
    source = (BACKEND / 'utils/batch_pipeline/commit_wake.py').read_text()
    # Neither half of the wake touches the store: the committed row is the only state there is.
    sender = (BACKEND / 'utils/batch_pipeline/commit_wake_sender.py').read_text()
    for module in (source, sender):
        assert 'from database' not in module and 'import database' not in module


def test_wakes_of_one_owner_inside_the_settle_delay_cost_one_walk(on, wake_counts, monkeypatch):
    service = WalkingService(WROTE)

    def burst(coalescer, seconds):
        commit_wake.request(['owner-a'])
        commit_wake.request(['owner-a'])

    from utils.batch_pipeline import serving as serving_module

    monkeypatch.setattr(serving_module, 'serving_for_stage', lambda stage: service)
    sleeps = []

    async def scenario():
        async def sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 1:
                burst(coalescer, seconds)  # two more commits of the same upload land during the settle
            await asyncio.sleep(0)

        coalescer = provider_drain.OwnerDrainCoalescer(
            commit_wake._project_owner,
            head_wait=lambda: 0.0,
            delay=commit_wake.SETTLE_SECONDS,
            retry_delays=commit_wake.BUSY_RETRY_DELAYS,
            fold_settle=True,
            sleep=sleep,
        )
        monkeypatch.setattr(commit_wake, '_wakes', coalescer)
        commit_wake.request(['owner-a'])
        for _ in range(2000):
            if coalescer.pending() == 0:
                break
            await asyncio.sleep(0.005)
        assert coalescer.pending() == 0

    asyncio.run(scenario())
    assert sleeps == [commit_wake.SETTLE_SECONDS]
    assert len(service.calls) == 1, 'the walk started after all three wakes: one walk serves them'
    assert wake_counts()['accepted'] == 3 and wake_counts()['walk_started'] == 1


def test_the_wake_coalescer_reads_under_its_own_origin_and_retries(monkeypatch):
    monkeypatch.setattr(commit_wake, '_wakes', None)
    coalescer = commit_wake.wakes()
    monkeypatch.setattr(commit_wake, '_wakes', None)
    assert coalescer._delay == commit_wake.SETTLE_SECONDS == 0.5 and coalescer._fold_settle is True
    assert coalescer._task_name == 'batch_commit_wake' != provider_drain.TASK_NAME
    assert coalescer._retry_delays == commit_wake.BUSY_RETRY_DELAYS == (0.5, 1.0, 2.0, 4.0)
    # The provider route keeps its behaviour: no retry, its own task name.
    plain = provider_drain.OwnerDrainCoalescer(lambda owner: None, head_wait=lambda: 0.0)
    assert plain._retry_delays == () and plain._task_name == provider_drain.TASK_NAME
    assert plain._fold_settle is False and plain._delay == provider_drain.DRAIN_DELAY_SECONDS


# --- The serving walk a wake asks for ---


class Projecting:
    owes_index = False

    def __init__(self, walk):
        self.walk, self.walks, self.followups, self.drains = walk, [], [], []

    def walk_owner(self, owner_id, *, origin):
        self.walks.append((owner_id, origin))
        return self.walk

    async def start_followups(self, priority, *, discover):
        self.followups.append((list(priority), discover))

    def request_drain(self, owner_id, *, reason):
        self.drains.append((owner_id, reason))


def serving_with(projector, committed=0):
    service = Serving(store=None, projector=projector)
    order = []
    service.drain_owner = lambda owner_id, recovered=None: order.append('commit') or committed
    return service, order


def test_the_serving_walk_returns_its_stop_and_names_its_origin(monkeypatch):
    projector = Projecting(Walk(['segment-1'], ['segment-1'], stop='end'))
    service, order = serving_with(projector)
    walk = asyncio.run(service.drain_settled_async('owner-a', origin='wake', started=lambda: order.append('started')))
    assert walk.stop == 'end' and walk.advanced == ['segment-1']
    assert order == ['started', 'commit'], 'the start is stamped on the worker thread before any work'
    assert projector.walks == [('owner-a', 'wake')]
    assert projector.followups == [(['segment-1'], False)]


def test_the_provider_route_keeps_its_walk_and_is_named_provider():
    projector = Projecting(BUSY)
    service, _ = serving_with(projector)
    assert asyncio.run(service.drain_settled_async('owner-a')).stop == 'claim_busy'
    assert projector.walks == [('owner-a', 'provider')]
    assert projector.followups == []


def test_a_failing_serving_walk_reports_an_error_stop_instead_of_raising():
    class Failing(Projecting):
        def walk_owner(self, owner_id, *, origin):
            raise RuntimeError('store down')

    service, _ = serving_with(Failing(None))
    assert asyncio.run(service.drain_settled_async('owner-a', origin='wake')).stop == 'error'


def test_a_maintenance_commit_of_an_admitted_owner_asks_the_in_process_drain(on, wake_counts):
    projector = Projecting(EMPTY)
    service, _ = serving_with(projector, committed=2)
    assert service.drain_owner_in_maintenance('owner-a') == 2
    assert projector.drains == [('owner-a', 'targeted_wake')]
    assert wake_counts() == {'maintenance_commit': 1}


def test_a_maintenance_commit_asks_nothing_when_off_or_when_nothing_was_committed(off, on_owner_b, wake_counts):
    projector = Projecting(EMPTY)
    service, _ = serving_with(projector, committed=2)
    service.drain_owner_in_maintenance('owner-a')  # the rule does not admit owner-a
    service, _ = serving_with(projector, committed=0)
    service.drain_owner_in_maintenance('owner-b')  # admitted, but nothing committed
    assert projector.drains == [] and wake_counts() == {}


@pytest.fixture
def on_owner_b(monkeypatch):
    monkeypatch.setattr(reliability_experiments, 'enabled', lambda name, uid=None: uid == 'owner-b')


def test_a_maintenance_commit_asks_nothing_with_the_owner_drain_switched_off(on, wake_counts, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_DRAIN_ENABLED', 'off')
    projector = Projecting(EMPTY)
    service, _ = serving_with(projector, committed=1)
    service.drain_owner_in_maintenance('owner-a')
    assert projector.drains == [] and wake_counts() == {}


# Reads product source: runs in the slow-guardrail lane (tests/slow_guardrail_manifest.txt).
@pytest.mark.slow
def test_every_maintenance_commit_site_goes_through_the_hand_over():
    source = (BACKEND / 'utils/batch_pipeline/serving.py').read_text()
    maintain = source[source.index('    def _maintain(') : source.index('_serving_lock = Lock()')]
    assert 'self.drain_owner(' not in maintain
    assert maintain.count('self.drain_owner_in_maintenance') == 3
    assert 'self.drain_owner_in_maintenance(held_owner)' in source
    # A targeted wake walks the owner itself right after its commit: no hand-over there.
    settled = source[source.index('    def _walk_settled(') : source.index('    def reconcile(')]
    assert 'drain_owner_in_maintenance' not in settled


# --- Worker end: what became of each owner id ---


def worker_counts():
    return counted(worker_metrics.COMMIT_WAKE, worker_metrics.COMMIT_WAKE_OUTCOMES)


def test_the_worker_counts_queued_coalesced_sent_failed_and_dropped(on):
    before = worker_counts()
    fail = [True]

    def send(owners):
        if fail[0]:
            raise ConnectionError('refused')
        return len(owners)

    hook = commit_wake.CommitWakeSender(send, start_thread=False, count=worker_metrics.commit_wake)
    hook({'owner_id': 'owner-a'})
    hook({'owner_id': 'owner-a'})
    hook({'owner_id': 'owner-b'})
    assert hook.flush() == 0
    fail[0] = False
    for index in range(commit_wake.MAX_PENDING_OWNERS + 3):
        hook({'owner_id': f'owner-{index}'})
    assert hook.flush() == commit_wake.MAX_PENDING_OWNERS
    moved = {outcome: int(value - before[outcome]) for outcome, value in worker_counts().items()}
    assert moved == {
        'queued': 2 + commit_wake.MAX_PENDING_OWNERS,
        'coalesced': 1,
        'send_failed': 2,
        'sent': commit_wake.MAX_PENDING_OWNERS,
        'dropped_full': 3,
    }


def test_a_failing_counter_never_reaches_the_commit_loop(on):
    def broken(outcome, owners):
        raise RuntimeError('registry gone')

    hook = commit_wake.CommitWakeSender(lambda owners: len(owners), start_thread=False, count=broken)
    hook({'owner_id': 'owner-a'})
    assert hook.flush() == 1


# Reads product source: runs in the slow-guardrail lane (tests/slow_guardrail_manifest.txt).
@pytest.mark.slow
def test_the_worker_registers_its_counter_and_passes_it_to_the_hook():
    runtime = (BACKEND / 'diarizer/batch_pipeline_runtime.py').read_text()
    assert 'on_committed=commit_wake_sender_from_env(count=commit_wake_count)' in runtime
    assert worker_metrics.COMMIT_WAKE in worker_metrics.COLLECTORS
    with pytest.raises(ValueError):
        worker_metrics.commit_wake('unknown')
    # The serving backend imports the sender module for ``enabled``; it must not gain the worker's series.
    sender = (BACKEND / 'utils/batch_pipeline/commit_wake_sender.py').read_text()
    assert 'worker_metrics' not in sender.replace('``worker_metrics.commit_wake``', '')
    assert 'prometheus_client' not in sender


# Reads product source: runs in the slow-guardrail lane (tests/slow_guardrail_manifest.txt).
@pytest.mark.slow
def test_the_hook_runs_only_after_the_commit_returned():
    # "Wake ahead of the row" cannot happen: the pump calls the hook with the entry the commit returned.
    pump = (BACKEND / 'utils/batch_pipeline/pump.py').read_text()
    drain = pump[pump.index('    async def drain_owner(self, owner_id: str)') :]
    commit, hook = drain.index('self.merge.commit_next'), drain.index('self.on_committed, entry')
    assert commit < drain.index('if entry is None:') < hook


# --- commit_to_text: who found the row, and how long it waited ---


@pytest.fixture
def text_samples(monkeypatch):
    seen = []

    class Recorder:
        def __init__(self, series):
            self.series = series

        def labels(self, path, cohort):
            series = self.series

            class Child:
                def observe(self, value):
                    seen.append((series, path, cohort, value))

            return Child()

    monkeypatch.setattr(commit_to_text, 'COMMIT_TO_TEXT', Recorder('commit'))
    monkeypatch.setattr(commit_to_text, 'READY_TO_TEXT', Recorder('ready'))
    return seen


def test_a_write_is_timed_from_commit_and_from_ready_under_the_walks_origin(on, text_samples):
    with commit_to_text.walk_origin('wake'):
        commit_to_text.observe({'committed_at': 100.0}, {'ready_at': 40.0}, 'owner-a', 100.4)
    assert text_samples == [('commit', 'wake', 'on', pytest.approx(0.4)), ('ready', 'wake', 'on', pytest.approx(60.4))]


def test_outside_any_named_walk_the_path_is_other_and_the_cohort_follows_the_rule(off, text_samples):
    commit_to_text.observe({'committed_at': 100.0}, {'ready_at': 99.0}, 'owner-a', 111.0)
    assert [sample[1:3] for sample in text_samples] == [('other', 'off')] * 2
    with commit_to_text.walk_origin('made-up'):
        assert commit_to_text.current_origin() == 'other', 'labels are a closed set'
    assert commit_to_text.current_origin() == 'other'


def test_origins_nest_and_restore(text_samples):
    with commit_to_text.walk_origin('sweep'):
        with commit_to_text.walk_origin('drain'):
            assert commit_to_text.current_origin() == 'drain'
        assert commit_to_text.current_origin() == 'sweep'


@pytest.mark.parametrize('stamp', [None, 'soon', True, float('nan'), float('inf')])
def test_a_missing_or_broken_stamp_observes_nothing_and_never_raises(off, text_samples, stamp):
    commit_to_text.observe({'committed_at': stamp}, {'ready_at': stamp}, 'owner-a', 100.0)
    commit_to_text.observe(None, None, 'owner-a', 100.0)
    assert text_samples == []


def test_a_clock_a_little_ahead_reads_zero_not_negative(off, text_samples):
    commit_to_text.observe({'committed_at': 100.2}, None, 'owner-a', 100.0)
    assert text_samples == [('commit', 'other', 'off', 0.0)]


VENDOR_ROW = {'stt_route': {'stt_route': 'provider'}, 'provider_intent': {'settled_at': 90.0}}


def test_a_vendor_row_without_the_ready_stamp_is_timed_from_its_settle(off, text_samples):
    # Settled while provider settle did not stamp ready_at: the settle instant is when its transcript was ready.
    commit_to_text.observe({'committed_at': 99.0}, VENDOR_ROW, 'owner-a', 100.0)
    assert text_samples == [('commit', 'other', 'off', 1.0), ('ready', 'other', 'off', 10.0)]
    del text_samples[:]
    commit_to_text.observe(None, {**VENDOR_ROW, 'ready_at': 95.0}, 'owner-a', 100.0)
    assert text_samples == [('ready', 'other', 'off', 5.0)], 'the stamp wins when the row has one'


@pytest.mark.parametrize(
    'job',
    [
        {'provider_intent': {'settled_at': 90.0}},  # no route
        {'stt_route': {'stt_route': 'parakeet'}, 'provider_intent': {'settled_at': 90.0}},  # a GPU row
        {'stt_route': {'stt_route': 'provider'}},  # never settled
        {'stt_route': {'stt_route': 'provider'}, 'provider_intent': {'settled_at': None}},  # attempt running
        {'stt_route': 'provider', 'provider_intent': 'settled'},  # not the stored shape
    ],
)
def test_only_a_settled_vendor_row_borrows_its_settle_instant(off, text_samples, job):
    commit_to_text.observe({'committed_at': 99.0}, job, 'owner-a', 100.0)
    assert text_samples == [('commit', 'other', 'off', 1.0)]


def test_the_ready_time_is_the_one_the_ordered_merge_reads(monkeypatch):
    from utils.batch_pipeline import merge

    monkeypatch.delenv('BATCH_PIPELINE_PROVIDER_MERGE_MEMBERSHIP_ENABLED', raising=False)
    rows = [
        VENDOR_ROW,
        {**VENDOR_ROW, 'ready_at': 95.0},
        {'ready_at': 95.0},
        {'stt_route': {'stt_route': 'parakeet'}, 'provider_intent': {'settled_at': 90.0}},
        {'stt_route': {'stt_route': 'provider'}},
    ]
    assert [commit_to_text._ready_since(row) for row in rows] == [merge._ready_since(row) for row in rows]
    assert [commit_to_text._ready_since(row) for row in rows] == [90.0, 95.0, 95.0, None, None]


def test_the_cohort_is_the_rule_at_the_write_not_at_the_commit(off, text_samples, monkeypatch):
    # A known limit (module docstring, change note): the result row does not record whether its commit
    # sent a wake. This result was committed while the rule did not admit the owner, so no wake was sent
    # and the scan wrote it; the rule admits the owner by then, and the sample is counted as on.
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    with commit_to_text.walk_origin('sweep'):
        commit_to_text.observe({'committed_at': 80.0}, None, 'owner-a', 100.0)
    assert text_samples == [('commit', 'sweep', 'on', 20.0)]


def test_the_series_exist_for_every_path_and_cohort_before_the_first_write():
    for histogram in (commit_to_text.COMMIT_TO_TEXT, commit_to_text.READY_TO_TEXT):
        assert set(histogram._metrics) == {(path, cohort) for path in commit_to_text.PATHS for cohort in ('on', 'off')}


# Reads product source: runs in the slow-guardrail lane (tests/slow_guardrail_manifest.txt).
@pytest.mark.slow
def test_the_projector_names_each_walk_and_observes_once_after_the_committed_write():
    source = (BACKEND / 'utils/batch_pipeline/projection.py').read_text()
    call = 'commit_to_text.observe(entry, job, binding.owner_id, self.clock())'
    assert source.count(call) == 1
    assert (
        source[: source.index(call)]
        .rstrip()
        .endswith('capture_latency.observe(item, binding.owner_id, self.clock(), job)')
    )
    assert "    @commit_to_text.walk_origin('sweep')\n    def sweep(self" in source
    assert "with commit_to_text.walk_origin('drain'):\n            return self._walk(" in source
    assert 'with commit_to_text.walk_origin(origin):\n            walk = self._walk(' in source


def test_the_decorated_sweep_keeps_its_origin_only_while_it_runs():
    seen = []

    class Scan:
        @commit_to_text.walk_origin('sweep')
        def sweep(self):
            seen.append(commit_to_text.current_origin())
            return 'counts'

    assert Scan().sweep() == 'counts' and Scan().sweep() == 'counts'
    assert seen == ['sweep', 'sweep'] and commit_to_text.current_origin() == 'other'


@pytest.mark.parametrize('profile', ['cloud_run_gmp_sync.yaml', 'cloud_run_gmp_sidecar.yaml'])
def test_the_new_series_pass_every_cloud_run_metrics_profile(profile):
    import re

    import yaml

    config = yaml.safe_load((BACKEND / 'deploy' / profile).read_text())
    keep = next(rule for rule in config['spec']['endpoints'][0]['metricRelabeling'] if rule['action'] == 'keep')
    names = ['omi_batch_pipeline_commit_wake_total']
    for histogram in ('commit_wake_start', 'commit_to_text', 'ready_to_text'):
        names += [f'omi_batch_pipeline_{histogram}_seconds_{suffix}' for suffix in ('bucket', 'count', 'sum')]
    for name in names:
        assert re.fullmatch(keep['regex'], name), name


# --- SCA-10339: a retry checks the owner claim before the merge drain ---


def test_only_a_retry_that_is_not_the_last_try_peeks_the_claim_first(on, wake_counts, monkeypatch):
    service = WalkingService(BUSY)
    run_wakes(monkeypatch, service, ['owner-a'])
    tries = len(commit_wake.BUSY_RETRY_DELAYS) + 1
    # A fresh wake drains first (no added latency); retries peek; the last try drains as before.
    assert service.claim_first == [False] + [True] * (tries - 2) + [False]


class Peeking(Projecting):
    """A projector with a namespace, so the serving walk can peek the owner claim."""

    def __init__(self, walk):
        super().__init__(walk)

        class Inner:
            namespace = 'batch_test'

        class Wrapper:
            store = Inner()

        self.store = Wrapper()


@pytest.fixture
def claim(monkeypatch):
    """The advisory owner claim: ``held`` is what a peek answers, ``peeks`` what it was asked."""
    from utils.batch_pipeline import serving as serving_module

    state = type('Claim', (), {'held': False, 'peeks': [], 'on_peek': None})()

    def peek(namespace, key):
        state.peeks.append((namespace, key))
        if state.on_peek:
            state.on_peek()
        return state.held

    monkeypatch.setattr(serving_module, 'projection_claim_held', peek)
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_DRAIN_ENABLED', 'true')
    monkeypatch.delenv('BATCH_PIPELINE_OWNER_CHAIN_PROJECTION_ENABLED', raising=False)
    return state


def retry_walk(service, **options):
    return asyncio.run(service.drain_settled_async('owner-a', origin='wake', claim_first=True, **options))


def test_a_busy_owner_retry_returns_claim_busy_without_draining_or_walking(claim):
    claim.held = True
    projector = Peeking(WROTE)
    service, order = serving_with(projector)
    walk = retry_walk(service, started=lambda: order.append('started'))
    assert walk.stop == 'claim_busy' and commit_wake._settle(walk) is True, 'still retried, then left to the sweep'
    assert order == ['started'], 'no merge drain'
    assert projector.walks == [] and claim.peeks == [('batch_test', service_owner_key())]


def service_owner_key():
    from utils.batch_pipeline.scheduler import owner_key

    return owner_key('owner-a')


def test_a_claim_released_during_the_check_is_drained_and_walked(claim):
    # The peek answers after the holder finished: free, so the retry does all it did before.
    claim.held = False
    projector = Peeking(WROTE)
    service, order = serving_with(projector)
    walk = retry_walk(service)
    assert order == ['commit'] and projector.walks == [('owner-a', 'wake')] and walk.advanced == ['segment-1']


def test_a_wake_arriving_as_the_holder_finishes_still_writes_the_row(claim):
    # Held at the peek of try one, released before try two: the second retry commits and walks.
    answers = iter([True, False])
    claim.on_peek = lambda: setattr(claim, 'held', next(answers))
    projector = Peeking(WROTE)
    service, order = serving_with(projector)
    assert retry_walk(service).stop == 'claim_busy' and order == []
    assert retry_walk(service).advanced == ['segment-1'] and order == ['commit']
    assert projector.walks == [('owner-a', 'wake')]


def test_a_claim_taken_after_the_peek_is_refused_by_the_walk_as_before(claim):
    # Free at the peek, taken by a concurrent wake before the walk's own acquire: the drain ran (as it
    # always did) and the walk's busy stop keeps the wake retrying.
    projector = Peeking(BUSY)
    service, order = serving_with(projector)
    walk = retry_walk(service)
    assert order == ['commit'] and walk.stop == 'claim_busy' and commit_wake._settle(walk) is True


def test_a_first_try_never_peeks(claim):
    claim.held = True
    projector = Peeking(WROTE)
    service, order = serving_with(projector)
    walk = asyncio.run(service.drain_settled_async('owner-a', origin='wake'))
    assert claim.peeks == [] and order == ['commit'] and walk.advanced == ['segment-1']


def test_the_peek_is_skipped_when_the_claim_is_not_taken_by_the_walk(claim, monkeypatch):
    # Owner drain off: the claim is per row, there is no owner claim to peek; and no projector: no claim.
    claim.held = True
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_DRAIN_ENABLED', 'false')
    service, order = serving_with(Peeking(EMPTY))
    retry_walk(service)
    assert claim.peeks == [] and order == ['commit']


def test_two_concurrent_wakes_for_one_owner_each_peek_and_only_the_unheld_one_drains(claim):
    # One holds the claim (it is mid-walk); the other peeks it held and leaves without a drain. Order
    # per owner is untouched: nothing here commits out of the owner's order, only fewer drains run.
    service, order = serving_with(Peeking(WROTE))
    claim.held = True
    held = retry_walk(service)
    claim.held = False
    free = retry_walk(service)
    assert [held.stop, free.stop] == ['claim_busy', 'end']
    assert order == ['commit'], 'one drain for two wakes'


def test_nothing_to_merge_on_a_free_claim_still_walks(claim):
    projector = Peeking(EMPTY)
    service, order = serving_with(projector, committed=0)
    walk = retry_walk(service)
    assert walk.stop == 'end' and order == ['commit'] and projector.walks == [('owner-a', 'wake')]
