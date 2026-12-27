"""Experiment ``end_lock_priority``: a user's End goes first on the account's builder lock.

Off (the default) a user-lane builder pass that finds the lock held answers busy at once, and no pass reads
Redis for it. On, per account: the End's pass waits for the lock (a claim every 1 s for at most 8 s) behind
a short-lived Redis key, and a background pass that sees the key before an outline model call stops there,
commits nothing, schedules the next-minute wake and frees the lock, the way a pass that lost a race does.
Outlines it already paid for are reused by the next pass. Redis faults fail open on both sides. The measurements are taken in both arms.

No test sleeps: the wait's pause and clock are replaced.
"""

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import fakeredis
import pytest
import yaml
from starlette.requests import Request

from scripts.check_prometheus_gmp_keep import effective_rules
from config import reliability_experiments
from database import conversations_v3 as store
from database import conversations_v3_leases as leases
from database import redis_db
from routers import conversations_v3_tasks as route
from tests.unit.test_conversations_v3_review import AT, builder, source  # noqa: F401  (builder is a fixture)
from utils.conversations.v3 import Conflict, end_priority, handoff, metrics, pass_budget, service

EXPERIMENT = 'end_lock_priority'
BACKEND = Path(__file__).resolve().parents[2]
LATER = AT + timedelta(hours=1)
UID = 'u'


def waits(outcome):
    for metric in metrics.END_LOCK_WAIT_SECONDS.collect():
        for sample in metric.samples:
            if sample.name.endswith('_count') and sample.labels == {'outcome': outcome}:
                return sample.value
    return 0


def waited_seconds(outcome):
    for metric in metrics.END_LOCK_WAIT_SECONDS.collect():
        for sample in metric.samples:
            if sample.name.endswith('_sum') and sample.labels == {'outcome': outcome}:
                return sample.value
    return 0


def yields(outcome):
    return metrics.END_LOCK_YIELDS.labels(outcome)._value.get()


class Broken:
    """A Redis that fails every command, and counts them."""

    def __init__(self):
        self.calls = 0

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            self.calls += 1
            raise ConnectionError('synthetic redis fault')

        return fail


class Untouched:
    """A Redis no command may reach."""

    def __getattr__(self, name):
        raise AssertionError(f'redis {name} used')


@pytest.fixture(autouse=True)
def stage(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    # Background passes here exercise the End lock on the Standard outline path; outline Flex (default on)
    # is covered by the Flex-specific test below, which patches its own route.
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'off')


@pytest.fixture
def redis(monkeypatch):
    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(redis_db, 'r', client)
    return client


@pytest.fixture
def steps(monkeypatch):
    """The wait without real time: every pause is recorded and moves the clock."""
    now = [100.0]
    paused = []

    async def pause(seconds):
        paused.append(seconds)
        now[0] += seconds

    async def blocking(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(end_priority, '_pause', pause)
    monkeypatch.setattr(end_priority, '_now', lambda: now[0])
    monkeypatch.setattr(end_priority, 'run_blocking', blocking)
    monkeypatch.setattr(end_priority, 'submit_with_context', lambda pool, fn, *args: fn(*args))
    return paused


def claims(*answers):
    """One claim per call, in order; the last answer repeats."""
    left = list(answers)
    made = []

    async def claim():
        made.append(len(made))
        return left.pop(0) if len(left) > 1 else left[0]

    claim.made = made
    return claim


def test_registered_and_off_by_default(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    assert EXPERIMENT in reliability_experiments.EXPERIMENTS
    assert reliability_experiments.END_LOCK_PRIORITY_FLAG_KEY == EXPERIMENT
    assert end_priority.enabled(UID) is False


def test_which_passes_carry_an_end_and_which_step_aside():
    assert end_priority.carries_end(handoff.USER, on_open=False, derive=False)
    assert not end_priority.carries_end(handoff.BACKGROUND, on_open=False, derive=False)
    assert not end_priority.carries_end(handoff.USER, on_open=True, derive=False)
    assert not end_priority.carries_end(handoff.USER, on_open=False, derive=True)
    ordinary = dict(background=True, on_open=False, derive=False, internal_end=False)
    assert end_priority.steps_aside(handoff.BACKGROUND, **ordinary)
    assert not end_priority.steps_aside(handoff.USER, **ordinary)
    # A wake somebody waits for (a native Finish, a held End's landing) is not a background pass.
    assert not end_priority.steps_aside(handoff.BACKGROUND, **{**ordinary, 'background': False})
    for other in ('on_open', 'derive', 'internal_end'):
        assert not end_priority.steps_aside(handoff.BACKGROUND, **{**ordinary, other: True})


# The End's side: waiting for the lock.


@pytest.mark.asyncio
async def test_the_wait_claims_every_second_behind_the_key_and_ends_with_the_lock(redis, steps):
    seen = []

    async def claim():
        seen.append((redis.scard(end_priority.mark_key(UID)), redis.ttl(end_priority.mark_key(UID))))
        redis.delete(end_priority.mark_key(UID))  # each following claim must observe a fresh announcement
        return 'token' if len(seen) == 3 else None

    before, seconds = waits('got'), waited_seconds('got')
    token = await end_priority.wait_for_lock(UID, claim, None, ended=end_priority.claim_ended)

    assert token == 'token'
    assert steps == [1.0, 1.0, 1.0]
    # The key was there at every claim, short-lived, and is gone once the wait ended.
    assert seen == [(1, end_priority.MARK_SECONDS)] * 3
    assert redis.exists(end_priority.mark_key(UID)) == 0
    assert waits('got') == before + 1 and waited_seconds('got') == pytest.approx(seconds + 3.0)


@pytest.mark.asyncio
async def test_the_wait_is_bounded_and_then_hands_back_the_held_answer(redis, steps):
    claim = claims(None)
    held = object()
    before = waits('gave_up')

    assert await end_priority.wait_for_lock(UID, claim, held, ended=lambda answer: None) is held

    assert len(claim.made) == 8 == int(end_priority.WAIT_SECONDS / end_priority.STEP_SECONDS)
    assert sum(steps) == pytest.approx(end_priority.WAIT_SECONDS)
    assert redis.exists(end_priority.mark_key(UID)) == 0
    assert waits('gave_up') == before + 1


@pytest.mark.asyncio
async def test_slow_claims_use_up_the_same_eight_seconds(redis, steps, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(end_priority, '_now', lambda: now[0])

    async def pause(seconds):
        now[0] += seconds

    monkeypatch.setattr(end_priority, '_pause', pause)

    async def slow_claim():
        now[0] += 1.5  # a claim that itself took 1.5 s
        slow_claim.made += 1
        return None

    slow_claim.made = 0
    await end_priority.wait_for_lock(UID, slow_claim, None, ended=end_priority.claim_ended)
    assert slow_claim.made == 3 and now[0] - 100.0 == pytest.approx(8.0)


@pytest.mark.asyncio
async def test_a_redis_fault_leaves_the_end_waiting_without_the_key(steps, monkeypatch):
    broken = Broken()
    monkeypatch.setattr(redis_db, 'r', broken)
    claim = claims(None, None, 'token')

    assert await end_priority.wait_for_lock(UID, claim, None, ended=end_priority.claim_ended) == 'token'
    # Each bounded step may announce again; cleanup also covers a write whose response was lost.
    assert broken.calls == 4 and len(claim.made) == 3


@pytest.mark.asyncio
async def test_the_lock_a_wait_took_is_handed_over_even_when_the_key_cannot_be_removed(redis, steps, monkeypatch):
    def saturated(pool, fn, *args):
        raise RuntimeError('synthetic executor fault')

    monkeypatch.setattr(end_priority, 'submit_with_context', saturated)
    # Between the claim that took the lock and the pass's own release guard nothing may fail or suspend.
    assert await end_priority.wait_for_lock(UID, claims(None, 'token'), None, ended=end_priority.claim_ended) == 'token'
    assert 0 < redis.ttl(end_priority.mark_key(UID)) <= end_priority.MARK_SECONDS  # it lapses by itself


def test_the_key_is_removed_without_an_await_after_the_claim():
    code = (BACKEND / 'utils/conversations/v3/end_priority.py').read_text()
    wait = code[code.index('async def wait_for_lock') :]
    assert 'await ' not in wait[wait.index('    finally:') :]


@pytest.mark.asyncio
async def test_a_spent_pass_budget_stops_the_wait_and_removes_the_key(redis, steps, monkeypatch):
    def spent():
        assert redis.exists(end_priority.mark_key(UID)) == 1
        raise pass_budget.PassBudgetSpent

    monkeypatch.setattr(pass_budget, 'checkpoint', spent)
    before = waits('stopped')
    with pytest.raises(pass_budget.PassBudgetSpent):
        await end_priority.wait_for_lock(UID, claims(None), None, ended=end_priority.claim_ended)
    assert redis.exists(end_priority.mark_key(UID)) == 0 and steps == []
    assert waits('stopped') == before + 1


@pytest.mark.asyncio
async def test_a_backoff_refusal_met_while_waiting_ends_the_wait(redis, steps):
    refused = (None, {'v3_blocked_reason': 'target_exists'}, 'backoff')
    claim = claims((None, {}, None), refused)
    before = waits('stopped')
    answer = await end_priority.wait_for_lock(UID, claim, (None, {}, None), ended=end_priority.observed_claim_ended)
    assert answer == refused and len(claim.made) == 2 and waits('stopped') == before + 1


@pytest.mark.asyncio
async def test_the_first_claim_is_counted_in_both_arms_and_only_an_admitted_account_waits(redis, steps):
    free, busy = waits('free'), waits('busy')
    # The lock was free: one claim and nothing to wait for, admitted or not.
    for admitted in (False, True):
        claim = claims('token')
        assert await end_priority.first_claim(UID, admitted, claim, ended=end_priority.claim_ended) == 'token'
        assert len(claim.made) == 1
    assert waits('free') == free + 2
    # Held, account not admitted: the answer stands, as on main.
    claim = claims(None, 'late-token')
    assert await end_priority.first_claim(UID, False, claim, ended=end_priority.claim_ended) is None
    assert waits('busy') == busy + 1 and len(claim.made) == 1 and steps == []
    # Held, admitted: the wait.
    claim = claims(None, 'late-token')
    assert await end_priority.first_claim(UID, True, claim, ended=end_priority.claim_ended) == 'late-token'
    assert steps == [1.0] and len(claim.made) == 2


@pytest.mark.asyncio
async def test_a_pass_that_carries_no_end_gets_its_one_claim_and_no_measurement(steps, monkeypatch):
    monkeypatch.setattr(redis_db, 'r', Untouched())
    counted = {outcome: waits(outcome) for outcome in ('free', 'busy', 'got', 'gave_up', 'stopped')}
    for answer in ('token', None):
        claim = claims(answer)
        assert await end_priority.first_claim(UID, None, claim, ended=end_priority.claim_ended) is answer
        assert len(claim.made) == 1
    assert counted == {outcome: waits(outcome) for outcome in counted} and steps == []


@pytest.mark.asyncio
async def test_a_backoff_refusal_at_the_first_claim_is_handed_back_uncounted(redis, steps):
    refused = (None, {'v3_blocked_reason': 'target_exists'}, 'backoff')
    counted = {outcome: waits(outcome) for outcome in ('free', 'busy', 'got', 'gave_up', 'stopped')}
    for admitted in (False, True):
        answer = await end_priority.first_claim(UID, admitted, claims(refused), ended=end_priority.observed_claim_ended)
        assert answer == refused
    assert counted == {outcome: waits(outcome) for outcome in counted} and steps == []


def test_the_role_of_a_pass(monkeypatch):
    ordinary = dict(on_open=False, derive=False, internal_end=False, first_pass=True)
    for experiments, admitted in (('', False), (EXPERIMENT, True)):
        monkeypatch.setenv(reliability_experiments.ENV, experiments)
        # The first pass of an End's delivery: measured in both arms, waits only when admitted.
        assert end_priority.roles(UID, handoff.USER, background=False, **ordinary) == (admitted, None)
        assert end_priority.roles(UID, handoff.USER, background=False, **{**ordinary, 'first_pass': False}) == (
            None,
            None,
        )
        ends_first, watch = end_priority.roles(UID, handoff.BACKGROUND, background=True, **ordinary)
        assert ends_first is None and (watch is not None) is admitted
        for other in (
            dict(background=False),
            dict(background=True, on_open=True),
            dict(background=True, derive=True),
            dict(background=True, internal_end=True),
        ):
            assert end_priority.roles(UID, handoff.BACKGROUND, **{**ordinary, **other}) == (None, None)


# The background pass's side: the look-out.


def test_a_watch_sees_a_waiting_end_and_nothing_else(redis):
    watch = end_priority.Watch(UID)
    assert watch.end_waiting() is False
    redis.set(end_priority.mark_key('someone-else'), '1')
    assert watch.end_waiting() is False and redis.exists(end_priority.yields_key(UID)) == 0
    end_priority.announce(UID, 'test-waiter')
    assert watch.end_waiting() is True
    assert redis.get(end_priority.yields_key(UID)) == '1'
    assert 0 < redis.ttl(end_priority.yields_key(UID)) <= end_priority.YIELD_WINDOW_SECONDS


def test_at_most_four_passes_of_an_account_step_aside_per_window(redis):
    end_priority.announce(UID, 'test-waiter')
    capped = yields('capped')
    answers = [end_priority.Watch(UID).end_waiting() for _ in range(6)]
    assert answers == [True] * end_priority.YIELDS_PER_WINDOW + [False, False]
    assert yields('capped') == capped + 2
    # The count keeps the expiry of the window's first yield, so the allowance comes back.
    assert 0 < redis.ttl(end_priority.yields_key(UID)) <= end_priority.YIELD_WINDOW_SECONDS
    redis.delete(end_priority.yields_key(UID))
    assert end_priority.Watch(UID).end_waiting() is True
    # Another account's allowance is its own.
    end_priority.announce('other', 'test-waiter')
    assert end_priority.Watch('other').end_waiting() is True


def test_a_capped_pass_stops_looking(redis):
    end_priority.announce(UID, 'test-waiter')
    redis.set(end_priority.yields_key(UID), end_priority.YIELDS_PER_WINDOW, ex=60)
    watch = end_priority.Watch(UID)
    assert watch.end_waiting() is False and watch.done is True
    count = redis.get(end_priority.yields_key(UID))
    assert watch.end_waiting() is False and redis.get(end_priority.yields_key(UID)) == count


def test_a_redis_fault_reads_as_nobody_waiting_and_the_pass_stops_looking(monkeypatch):
    broken = Broken()
    monkeypatch.setattr(redis_db, 'r', broken)
    errors = yields('redis_error')
    watch = end_priority.Watch(UID)
    assert watch.end_waiting() is False and watch.end_waiting() is False
    assert broken.calls == 1 and yields('redis_error') == errors + 1


# The builder pass itself.


def morning():
    return source('morning')


def afternoon():
    segments = [{'text': 'other speech about a synthetic trip', 'start': 0, 'end': 10}]
    return source(
        'afternoon', started_at=LATER, finished_at=LATER + timedelta(seconds=10), transcript_segments=segments
    )


@pytest.fixture
def account(builder, monkeypatch, steps):  # noqa: F811
    """A builder over two finished stretches whose paid outlines are stored as the real pass stores them."""
    committed, prompts = builder
    stored, released, wakes = [], [], []

    def save_outline(uid, token, fingerprint, entries, **kwargs):
        stored[:] = [row for row in stored if row['fingerprint'] != fingerprint]
        stored.append({'fingerprint': fingerprint, 'entries': entries})

    def load(*args, **options):
        return {'morning': morning(), 'afternoon': afternoon()}, {}, list(stored)

    monkeypatch.setattr(store, 'save_outline', save_outline)
    monkeypatch.setattr(store, 'load', load)
    monkeypatch.setattr(leases, 'release', lambda uid, key, token: released.append(token))
    monkeypatch.setattr(service, 'enqueue', lambda uid, **kwargs: wakes.append(kwargs))
    return committed, prompts, stored, released, wakes


def lock_held_then_free(monkeypatch, held_claims):
    answers = [None] * held_claims + ['token']
    made = []

    def acquire(uid, key, promote_llm=False):
        made.append(key)
        return answers.pop(0) if len(answers) > 1 else answers[0]

    monkeypatch.setattr(leases, 'acquire', acquire)
    return made


@pytest.mark.asyncio
async def test_off_an_end_that_finds_the_lock_held_is_busy_at_once_and_redis_is_never_asked(account, monkeypatch):
    committed, _, _, _, _ = account
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(redis_db, 'r', Untouched())
    claimed = lock_held_then_free(monkeypatch, 5)
    busy = waits('busy')

    assert await service.reconcile(UID, lane=handoff.USER) == 'busy'
    assert len(claimed) == 1 and committed == [] and waits('busy') == busy + 1
    # A background pass of the same account runs its two model calls without a look at Redis either.
    monkeypatch.setattr(leases, 'acquire', lambda *a, promote_llm=False: 'token')
    assert await service.reconcile(UID, background=True) == 'committed'


@pytest.mark.asyncio
async def test_on_the_end_waits_for_the_lock_and_then_runs_its_pass(account, redis, steps, monkeypatch):
    committed, prompts, _, _, _ = account
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    claimed = lock_held_then_free(monkeypatch, 3)
    got = waits('got')

    assert await service.reconcile(UID, lane=handoff.USER) == 'committed'
    assert len(claimed) == 4 and steps == [1.0, 1.0, 1.0]
    assert len(committed) == 1 and len(prompts) == 2
    assert redis.exists(end_priority.mark_key(UID)) == 0 and waits('got') == got + 1


@pytest.mark.asyncio
async def test_on_a_wait_that_runs_out_answers_busy_as_before(account, redis, steps, monkeypatch):
    committed, _, _, _, _ = account
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    monkeypatch.setattr(leases, 'acquire', lambda *a, promote_llm=False: None)
    gave_up, busy_passes = waits('gave_up'), metrics.RECONCILES.labels('busy')._value.get()

    assert await service.reconcile(UID, lane=handoff.USER) == 'busy'
    assert sum(steps) == pytest.approx(8.0) and committed == []
    assert waits('gave_up') == gave_up + 1 and metrics.RECONCILES.labels('busy')._value.get() == busy_passes + 1
    assert redis.exists(end_priority.mark_key(UID)) == 0


@pytest.mark.asyncio
async def test_on_only_the_first_pass_of_a_delivery_waits(account, redis, steps, monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    monkeypatch.setattr(leases, 'acquire', lambda *a, promote_llm=False: None)
    assert await service.reconcile(UID, lane=handoff.USER, _pass=1) == 'busy'
    assert await service.reconcile(UID, lane=handoff.USER, _seed_ceiling=(1, 1, 2)) == 'busy'
    assert steps == []


@pytest.mark.asyncio
async def test_on_passes_that_carry_no_end_do_not_wait(account, redis, steps, monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    monkeypatch.setattr(leases, 'acquire', lambda *a, promote_llm=False: None)
    assert await service.reconcile(UID, background=True) == 'busy'
    assert await service.reconcile(UID) == 'busy'
    assert steps == [] and redis.exists(end_priority.mark_key(UID)) == 0


@pytest.mark.asyncio
async def test_on_the_lean_pass_waits_through_its_own_claim(account, redis, steps, monkeypatch):
    committed, _, _, _, _ = account
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT + ',lean_builder_pass')
    answers = [(None, {'token': 'other'}, None), (None, {'token': 'other'}, None), ('token', {}, None)]
    monkeypatch.setattr(leases, 'acquire_observed', lambda uid, key, gate=None: answers.pop(0))
    page = store.PendingPage([], True)
    monkeypatch.setattr(store, 'clear_terminal_pending', lambda uid, token, lease_row=None: (None, page))
    monkeypatch.setattr(store, 'adoptable', lambda *a, **kw: {})

    assert await service.reconcile(UID, lane=handoff.USER) == 'committed'
    assert steps == [1.0, 1.0] and len(committed) == 1 and answers == []


@pytest.mark.asyncio
async def test_on_a_background_pass_steps_aside_and_no_answered_stretch_is_asked_again(account, redis, monkeypatch):
    committed, prompts, stored, released, wakes = account
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    answer = service.models.outline

    def model_while_an_end_arrives(uid, prompt):
        end_priority.announce(uid, 'test-waiter')  # the End's task found the lock held during this model call
        return answer(uid, prompt)

    monkeypatch.setattr(service.models, 'outline', model_while_an_end_arrives)
    yielded, races = yields('yielded'), metrics.RACES.labels(end_priority.YIELD_REASON)._value.get()
    before = datetime.now(timezone.utc)

    assert await service.reconcile(UID, background=True) == 'raced'

    # One stretch was answered and stored; the pass stopped before the second call and committed nothing.
    assert len(prompts) == 1 and len(stored) == 1 and committed == []
    assert released == ['token']
    assert yields('yielded') == yielded + 1
    assert metrics.RACES.labels(end_priority.YIELD_REASON)._value.get() == races + 1
    # The work it left is woken at the next minute, like a pass that lost a race.
    assert len(wakes) == 1 and set(wakes[0]) == {'at', 'source'} and wakes[0]['source'] == 'self_race'
    assert timedelta(seconds=59) < wakes[0]['at'] - before < timedelta(seconds=62)

    # The End's pass takes over: it asks the model only for the stretch nobody answered, and commits both.
    monkeypatch.setattr(service.models, 'outline', answer)
    report = {}
    assert await service.reconcile(UID, lane=handoff.USER, report=report) == 'committed'
    assert len(prompts) == 2 and prompts[0] != prompts[1]
    assert report['outline_cache_hits'] == 1 and report['outline_calls'] == 1
    assert len(committed) == 1 and len(committed[0][4]) == 2


def written(row):
    """A planned conversation without the stamps a pass takes from its own clock."""
    return {key: value for key, value in row.items() if not key.startswith('_v3_') and key != 'v3_checked_at'}


@pytest.mark.asyncio
async def test_a_pass_that_stepped_aside_writes_what_an_undisturbed_pass_writes(account, redis, monkeypatch):
    committed, prompts, stored, _, _ = account
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    assert await service.reconcile(UID, background=True) == 'committed'
    baseline_rows, baseline_cache, baseline_prompts = committed[0][4], committed[0][5], list(prompts)
    committed.clear(), prompts.clear(), stored.clear()

    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    end_priority.announce(UID, 'test-waiter')
    assert await service.reconcile(UID, background=True) == 'raced'  # before the first call
    assert prompts == [] and committed == []
    redis.delete(end_priority.mark_key(UID))
    assert await service.reconcile(UID, background=True) == 'committed'

    assert prompts == baseline_prompts
    assert committed[0][5] == baseline_cache
    assert [written(row) for row in committed[0][4]] == [written(row) for row in baseline_rows]


@pytest.mark.asyncio
async def test_on_a_background_pass_with_no_end_waiting_runs_to_its_commit(account, redis, monkeypatch):
    committed, prompts, _, _, wakes = account
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    assert await service.reconcile(UID, background=True) == 'committed'
    assert len(prompts) == 2 and len(committed) == 1 and wakes == []


@pytest.mark.asyncio
@pytest.mark.parametrize('kwargs', [dict(lane=handoff.USER), dict(), dict(background=True, internal_end=True)])
async def test_on_a_pass_somebody_waits_for_never_steps_aside(account, redis, monkeypatch, kwargs):
    committed, prompts, _, _, _ = account
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    end_priority.announce(UID, 'test-waiter')
    assert await service.reconcile(UID, **kwargs) == 'committed'
    assert len(prompts) == 2 and len(committed) == 1
    assert redis.exists(end_priority.yields_key(UID)) == 0


@pytest.mark.asyncio
async def test_on_a_redis_fault_lets_the_background_pass_finish(account, monkeypatch):
    committed, prompts, _, _, _ = account
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    broken = Broken()
    monkeypatch.setattr(redis_db, 'r', broken)
    assert await service.reconcile(UID, background=True) == 'committed'
    assert len(prompts) == 2 and len(committed) == 1 and broken.calls == 1


@pytest.mark.asyncio
async def test_on_a_spent_allowance_lets_the_background_pass_finish(account, redis, monkeypatch):
    committed, prompts, _, _, wakes = account
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    end_priority.announce(UID, 'test-waiter')
    redis.set(end_priority.yields_key(UID), end_priority.YIELDS_PER_WINDOW, ex=60)
    assert await service.reconcile(UID, background=True) == 'committed'
    assert len(prompts) == 2 and len(committed) == 1 and wakes == []


@pytest.mark.asyncio
async def test_a_yield_whose_wake_cannot_be_created_fails_the_task_and_frees_the_lock(account, redis, monkeypatch):
    _, _, _, released, _ = account
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    end_priority.announce(UID, 'test-waiter')

    def refuse(uid, **kwargs):
        raise RuntimeError('synthetic queue fault')

    monkeypatch.setattr(service, 'enqueue', refuse)
    # As for a lost race: without its wake the task fails, and the queue delivers it again.
    with pytest.raises(Conflict):
        await service.reconcile(UID, background=True)
    assert released == ['token']


@pytest.mark.asyncio
async def test_the_switch_is_per_account(account, redis, steps, monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda name, uid: name == EXPERIMENT and uid == 'in')
    lock_held_then_free(monkeypatch, 1)
    assert await service.reconcile('out', lane=handoff.USER) == 'busy'
    assert steps == []
    lock_held_then_free(monkeypatch, 1)
    assert await service.reconcile('in', lane=handoff.USER) == 'committed'
    assert steps == [1.0]
    # The key is the account's own: a background pass of an account outside the rule does not look for it.
    monkeypatch.setattr(leases, 'acquire', lambda *a, promote_llm=False: 'token')
    account[2].clear()  # no stored outlines: each pass below has model calls to make
    end_priority.announce('in', 'test-waiter')
    assert await service.reconcile('out', background=True) == 'committed'
    account[2].clear()
    assert await service.reconcile('in', background=True) == 'raced'


@pytest.mark.asyncio
async def test_the_route_acknowledges_a_background_task_that_stepped_aside(monkeypatch):
    async def stepped_aside(uid, **kwargs):
        return 'raced'

    monkeypatch.setattr(service, 'reconcile', stepped_aside)
    request = Request({'type': 'http', 'headers': []})
    assert await route.reconcile(route.ReconcileRequest(uid=UID), request, _retry=0) == {'outcome': 'raced'}


@pytest.mark.parametrize('profile', ['cloud_run_gmp_sync.yaml', 'cloud_run_gmp_backend_sync.yaml'])
def test_the_new_series_survive_the_sync_scrape_allow_lists(profile):
    config = yaml.safe_load((BACKEND / 'deploy' / profile).read_text())
    rules = [
        rule['regex']
        for rule in effective_rules(config['spec']['endpoints'][0]['metricRelabeling'])
        if rule['action'] == 'keep'
    ]
    names = [f'omi_conversations_v3_end_lock_wait_seconds_{suffix}' for suffix in ('bucket', 'count', 'sum')]
    for name in [*names, 'omi_conversations_v3_end_lock_yields_total', 'omi_conversations_v3_reconciles_total']:
        assert any(re.fullmatch(rule, name) for rule in rules), name


@pytest.mark.asyncio
async def test_waiter_arriving_during_flex_blocks_a_paid_standard_fallback(redis, monkeypatch):
    monkeypatch.setattr(service, '_outline_flex_budget', lambda *args: 120_000)
    monkeypatch.setattr(service, 'outline_cache_prefix_enabled', lambda: False)
    monkeypatch.setattr(service.models, 'require_current_generated_compute', lambda *a, **kw: None)

    async def flex_refused(*args, **kwargs):
        assert end_priority.announce(UID, 'other-waiter')
        return None

    monkeypatch.setattr(service.models, 'background_outline', flex_refused)
    monkeypatch.setattr(store, 'outline_attempt', lambda *a, **kw: pytest.fail('spent a paid fallback attempt'))
    with pytest.raises(Conflict, match=end_priority.YIELD_REASON):
        await service._derive_outline(
            UID,
            'builder',
            'lease',
            {},
            [],
            'fingerprint',
            {},
            cohesion=False,
            silence_gap=None,
            preview_key=None,
            flex_owner_deadline=123,
            end_watch=end_priority.Watch(UID),
        )
    assert end_priority.YIELD_REASON in service.RACES


@pytest.mark.asyncio
async def test_lost_announce_response_recovers_and_cleans_its_waiter(redis, steps, monkeypatch):
    announce = end_priority.announce
    marks = []

    def lose_first_response(uid, waiter):
        assert announce(uid, waiter)
        marks.append(waiter)
        return len(marks) > 1

    monkeypatch.setattr(end_priority, 'announce', lose_first_response)
    assert await end_priority.wait_for_lock(UID, claims(None, 'token'), None, ended=end_priority.claim_ended) == 'token'
    assert len(marks) == 2 and marks[0] == marks[1]
    assert redis.exists(end_priority.mark_key(UID)) == 0


def test_withdrawing_one_waiter_preserves_the_other(redis):
    assert end_priority.announce(UID, 'first') and end_priority.announce(UID, 'second')
    end_priority.withdraw(UID, 'first')
    assert redis.smembers(end_priority.mark_key(UID)) == {'second'}
