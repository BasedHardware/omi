"""Lately refused units get a recovery dispatch pass of their own, beside the document-order sweep."""

import asyncio
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from prometheus_client import REGISTRY

from config import reliability_experiments
from config.batch_pipeline import (
    RECOVERY_WINDOW_DISPATCH_WORKERS,
    recovery_catchup_window_seconds,
    recovery_fresh_window_seconds,
)
from config.policy import resolve_stage_policy
from tests.unit.test_batch_pipeline_quarantine_recovery import row, setup  # noqa: F401
from utils.batch_pipeline import quarantine_recovery as module
from utils.batch_pipeline.serving import Serving

FLAG = reliability_experiments.RECOVERY_FRESH_DISPATCH_FLAG_KEY
OWNER = 'synthetic-owner'


@pytest.fixture
def lane(setup, monkeypatch):  # noqa: F811
    """Window page, sweep page and dispatch are observable; the rule admits OWNER only."""
    _, _, binding, _, _, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_ALL_ADMITTED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '8')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', '600')
    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS', raising=False)
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda name, uid: name == FLAG and uid == OWNER)
    monkeypatch.setattr(
        module, 'load_stage_policy', lambda *args: ({}, resolve_stage_policy(binding.owner_id, 'recovery'))
    )
    fresh, walk = Mock(return_value=[]), Mock(return_value=[])
    monkeypatch.setattr(module, 'fresh_recovery_candidates', fresh)
    monkeypatch.setattr(module, 'recovery_candidates', walk)
    recovery.dispatch = Mock(return_value='queued')
    return SimpleNamespace(recovery=recovery, fresh=fresh, walk=walk, binding=binding)


def dispatched(recovery):
    return [call.args[0] for call in recovery.dispatch.call_args_list]


@pytest.mark.parametrize(
    'value,expected',
    [(None, 0), ('', 0), ('off', 0), ('0', 0), ('59', 0), ('60', 60), ('1800', 1800), ('21600', 21600), ('21601', 0)]
    + [('-5', 0), ('x', 0), ('1.5', 0)],
)
def test_fresh_window_is_off_unless_a_bounded_value_is_set(monkeypatch, value, expected):
    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', raising=False)
    if value is not None:
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', value)
    assert recovery_fresh_window_seconds() == expected


@pytest.mark.parametrize(
    'value,expected',
    [
        (None, 0),
        ('off', 0),
        ('0', 0),
        ('59', 0),
        ('60', 0),
        ('899', 0),
        ('900', 0),
        ('901', 901),
        ('86400', 86400),
        ('172800', 172800),
        ('172801', 0),
    ]
    + [('x', 0)],
)
def test_catchup_window_is_off_unless_a_bounded_value_is_set(monkeypatch, value, expected):
    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS', raising=False)
    if value is not None:
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS', value)
    assert recovery_catchup_window_seconds(900) == expected


class _FreshQuery:
    """Evaluates the filters, the two-field order, the cursor and the limit fresh_recovery_candidates uses."""

    def __init__(self, docs, filters=(), order=(), after=None, count=None):
        self.docs, self.filters, self.order, self.after, self.count = docs, filters, order, after, count

    def where(self, field, op, value):
        assert (field, op) in {
            ('state', '=='),
            ('recovery_state', '=='),
            ('enqueued_at', '>='),
            ('quarantined_at', '>='),
        }
        return _FreshQuery(self.docs, (*self.filters, (field, op, value)), self.order, self.after, self.count)

    def order_by(self, field):
        return _FreshQuery(self.docs, self.filters, (*self.order, field), self.after, self.count)

    def document(self, doc_id):
        return doc_id

    def start_after(self, cursor):
        return _FreshQuery(self.docs, self.filters, self.order, (cursor[self.order[0]], cursor['__name__']), self.count)

    def select(self, fields):
        assert fields in (('owner_id', 'enqueued_at'), ('owner_id', 'enqueued_at', 'quarantined_at'))
        self.fields = fields
        return self

    def limit(self, count):
        self.count = count
        return self

    def stream(self):
        assert self.order in (('enqueued_at', '__name__'), ('quarantined_at', '__name__'))
        keep = lambda data: all(data.get(f) == v if op == '==' else data.get(f, -1) >= v for f, op, v in self.filters)
        rows = sorted((data[self.order[0]], doc_id) for doc_id, data in self.docs.items() if keep(data))
        return iter(
            [
                SimpleNamespace(
                    id=doc_id,
                    to_dict=lambda doc_id=doc_id: {
                        k: self.docs[doc_id][k] for k in self.fields if k in self.docs[doc_id]
                    },
                )
                for at, doc_id in rows
                if self.after is None or (at, doc_id) > self.after
            ][: self.count]
        )


def test_fresh_page_holds_only_recent_units_without_an_intent_oldest_first():
    from database.batch_pipeline_quarantine_recovery import fresh_recovery_candidates

    unit = lambda at, state='quarantined', recovery='held': {
        'owner_id': 'o',
        'state': state,
        'recovery_state': recovery,
        'enqueued_at': at,
        'quarantined_at': at,
    }
    docs = {
        'zz-old': unit(50),  # Refused before the window: left to the walk.
        'b-new': unit(130),
        'a-new': unit(130),
        'c-newest': unit(190),
        'prepared': unit(150, recovery='prepared'),  # Already handed over.
        'spent': unit(150, recovery='failed_held'),
        'committed': unit(150, state='committed'),  # A projection hold, not a refusal.
    }
    client = SimpleNamespace(collection=lambda name: _FreshQuery(docs))
    page = fresh_recovery_candidates(client, 'test', 100, limit=64)
    assert page == [('a-new', 'o', 130, 130), ('b-new', 'o', 130, 130), ('c-newest', 'o', 190, 190)]
    assert fresh_recovery_candidates(client, 'test', 100, limit=2) == page[:2]
    assert fresh_recovery_candidates(client, 'test', 100, limit=64, after={'at': 130, 'id': 'a-new'}) == page[1:]
    # The page size is capped like the walk's.
    many = {f'u-{index:03d}': unit(200 + index) for index in range(80)}
    client = SimpleNamespace(collection=lambda name: _FreshQuery(many))
    assert len(fresh_recovery_candidates(client, 'test', 100, limit=500)) == 64


def test_the_sweep_is_the_same_with_the_window_on_or_off(lane, monkeypatch):
    """The document-order sweep keeps its whole pass and never reads a window page."""
    lane.walk.return_value = [('w-1', OWNER), ('w-2', OWNER)]
    lane.fresh.return_value = [('f-1', OWNER, 40.0, 40.0)]
    assert lane.recovery.sweep() == {'queued': 2}
    assert lane.walk.call_args.kwargs == {'limit': 8, 'after_id': None}
    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS')
    assert lane.recovery.sweep() == {'queued': 2}
    assert lane.walk.call_args.kwargs == {'limit': 8, 'after_id': None}
    lane.fresh.assert_not_called()
    assert dispatched(lane.recovery) == ['w-1', 'w-2', 'w-1', 'w-2']


def test_just_refused_jobs_enter_the_fresh_page_even_after_a_long_admission_wait():
    from database.batch_pipeline_quarantine_recovery import fresh_recovery_candidates

    base = {'owner_id': OWNER, 'state': 'quarantined', 'recovery_state': 'held'}
    now = 2000
    jobs = {f'wait-{wait}': {**base, 'enqueued_at': now - wait, 'quarantined_at': now} for wait in (899, 900, 901)}
    jobs['older-refusal'] = {**base, 'enqueued_at': 1, 'quarantined_at': now - 901}
    jobs['legacy'] = {**base, 'enqueued_at': now - 900}
    client = SimpleNamespace(collection=lambda _: _FreshQuery(jobs))
    page = fresh_recovery_candidates(client, 'test', now - 900, limit=2)
    assert [r[0] for r in page] == ['wait-899', 'wait-900']
    last_id, _, last_refusal, _ = page[-1]
    assert fresh_recovery_candidates(client, 'test', now - 900, after={'at': last_refusal, 'id': last_id}) == [
        ('wait-901', OWNER, now, now - 901)
    ]
    # Legacy rows without a refusal stamp still enter the optional admission-time scan.
    assert {r[0] for r in fresh_recovery_candidates(client, 'test', now - 900, catchup=True)} == {
        'legacy',
        'wait-899',
        'wait-900',
    }


def test_window_unset_plans_nothing_and_reads_nothing(lane, monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS', '86400')
    lane.fresh.return_value = [('f-1', OWNER, 40.0, 40.0)]
    assert lane.recovery.plan_windows() == []
    assert lane.recovery.window_pass() == {}
    lane.fresh.assert_not_called()
    lane.walk.assert_not_called()
    lane.recovery.dispatch.assert_not_called()


def test_window_pass_hands_lately_refused_units_over_oldest_first(lane):
    lane.fresh.return_value = [('f-1', OWNER, 40.0, 40.0), ('f-2', OWNER, 41.0, 41.0)]
    assert lane.recovery.window_pass() == {'queued': 2}
    assert dispatched(lane.recovery) == ['f-1', 'f-2']
    # The window's lower edge follows the clock (100 s in the fixture).
    assert lane.fresh.call_args.args[2] == 100 - 600
    assert lane.fresh.call_args.kwargs == {'limit': 8, 'after': None, 'catchup': False}
    lane.fresh.assert_called_once()  # No catch-up page unless its window is set.
    lane.walk.assert_not_called()  # The window pass never reads the sweep's page.


def test_ownerless_row_advances_the_window_cursor_without_dispatch(lane):
    lane.fresh.side_effect = [
        [(f'missing-{i}', None, 32.0, 32.0) for i in range(8)],
        [('valid', OWNER, 33.0, 33.0)],
    ]
    assert lane.recovery.window_pass() == {'queued': 1}
    assert dispatched(lane.recovery) == ['valid']
    assert lane.fresh.call_args.kwargs['after'] == {'at': 32.0, 'id': 'missing-7'}


def test_a_full_fresh_page_continues_on_the_next_pass_and_a_short_one_wraps(lane):
    lane.fresh.return_value = [(f'f-{index}', OWNER, 40.0 + index, 40.0 + index) for index in range(8)]
    lane.recovery.window_pass()
    # A full page continues after its last row on the next pass.
    assert lane.recovery._window_after['fresh'] == {'at': 47.0, 'id': 'f-7'}
    lane.fresh.return_value = [('f-8', OWNER, 48.0, 48.0)]
    lane.recovery.window_pass()
    assert lane.fresh.call_args.kwargs['after'] == {'at': 47.0, 'id': 'f-7'}
    # A short page reached the newest unit: the next pass starts at the window's oldest edge again.
    assert lane.recovery._window_after['fresh'] is None


def test_rows_of_owners_the_rule_does_not_admit_do_not_use_up_the_pass(lane):
    others = [(f'o-{index:02d}', 'other-owner', 10.0 + index, 10.0 + index) for index in range(16)]
    mine = [('m-1', OWNER, 30.0, 30.0), ('m-2', OWNER, 31.0, 31.0)]
    rows = others + mine

    def page(client, namespace, since, *, limit, after, catchup):
        start = 0 if after is None else next(i for i, r in enumerate(rows) if r[0] == after['id']) + 1
        return rows[start : start + limit]

    lane.fresh.side_effect = page
    assert lane.recovery.window_pass() == {'queued': 2}
    assert dispatched(lane.recovery) == ['m-1', 'm-2']
    assert lane.fresh.call_count == 3  # Two full pages of other owners, then the short page.
    # Bounded: a window filled with other owners costs at most four pages a pass.
    rows[:] = [(f'o-{index:03d}', 'other-owner', 10.0 + index, 10.0 + index) for index in range(80)]
    lane.fresh.reset_mock()
    assert lane.recovery.window_pass() == {}
    assert lane.fresh.call_count == 4
    assert lane.recovery._window_after['fresh'] == {'at': 41.0, 'id': 'o-031'}


def test_an_owner_the_rule_does_not_admit_is_left_to_the_sweep(lane):
    lane.fresh.return_value = [('f-other', 'other-owner', 40.0, 40.0), ('f-mine', OWNER, 41.0, 41.0)]
    assert lane.recovery.window_pass() == {'queued': 1}
    assert dispatched(lane.recovery) == ['f-mine']
    lane.walk.return_value = [('f-other', 'other-owner')]
    assert lane.recovery.sweep() == {'queued': 1}  # The sweep reaches it, as today.
    assert dispatched(lane.recovery) == ['f-mine', 'f-other']


def test_catchup_page_drains_older_stock_in_age_order_an_eighth_pass_at_a_time(lane, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS', '86400')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '16')
    old = [('old-0', OWNER, -5000.0, -5000.0)] + [
        (f'old-{index}', 'other-owner', -5000.0 + index, -5000.0 + index) for index in range(1, 5)
    ]

    def page(client, namespace, since, *, limit, after, catchup):
        if not catchup:
            assert since == 100 - 600
            return [('new-1', OWNER, 90.0, 90.0), ('old-0', OWNER, 91.0, 91.0)]
        assert since == 100 - 86400 and limit == 2
        start = 0 if after is None else next(i for i, r in enumerate(old) if r[0] == after['id']) + 1
        return old[start : start + limit]

    lane.fresh.side_effect = page
    assert lane.recovery.plan_windows() == [
        ('new-1', OWNER, 'fresh'),
        ('old-0', OWNER, 'fresh'),  # Found by both pages: handed over once.
        ('old-1', 'other-owner', 'catchup'),
    ]
    assert [c[0] for c in lane.recovery.plan_windows() if c[2] == 'catchup'] == ['old-2', 'old-3']
    assert [c[0] for c in lane.recovery.plan_windows() if c[2] == 'catchup'] == ['old-4']
    assert lane.recovery._window_after == {'fresh': None, 'catchup': None}


def test_a_failed_window_page_dispatches_nothing_and_leaves_the_sweep_alone(lane, caplog):
    lane.fresh.side_effect = RuntimeError('index missing: private detail')
    assert lane.recovery.window_pass() == {}
    assert 'action=fresh_page outcome=retry exception_type=RuntimeError' in caplog.text
    assert 'private detail' not in caplog.text
    lane.walk.return_value = [('w-1', OWNER)]
    assert lane.recovery.sweep() == {'queued': 1}
    assert lane.walk.call_args.kwargs['limit'] == 8


def test_a_window_unit_that_cannot_be_handed_over_is_not_retried_every_pass(lane):
    clock = [100.0]
    lane.recovery.clock = lambda: clock[0]
    lane.fresh.return_value = [('f-stuck', OWNER, 40.0, 40.0), ('f-ok', OWNER, 41.0, 41.0)]
    lane.recovery.dispatch = Mock(side_effect=lambda sid, uid: 'held' if sid == 'f-stuck' else 'queued')
    assert lane.recovery.window_pass() == {'held': 1, 'queued': 1}
    lane.fresh.return_value = [('f-stuck', OWNER, 40.0, 40.0)]  # Still held, so still in the window.
    assert lane.recovery.window_pass() == {}
    assert dispatched(lane.recovery) == ['f-stuck', 'f-ok']
    lane.walk.return_value = [('f-stuck', OWNER)]
    assert lane.recovery.sweep() == {'held': 1}  # The sweep keeps visiting it.
    clock[0] += module.FRESH_SKIP_SECONDS + 1  # The skip is forgotten after half an hour.
    assert lane.recovery.window_pass() == {'held': 1}
    assert dispatched(lane.recovery).count('f-stuck') == 3


def test_skip_memory_is_bounded(lane, monkeypatch):
    monkeypatch.setattr(module, 'FRESH_SKIP_LIMIT', 3)
    lane.recovery.dispatch = Mock(return_value='disabled')
    lane.fresh.return_value = [(f'f-{index}', OWNER, 40.0 + index, 40.0 + index) for index in range(5)]
    lane.recovery.window_pass()
    assert list(lane.recovery._fresh_skip) == ['f-2', 'f-3', 'f-4']


def test_window_pass_and_sweep_do_not_block_each_other(lane):
    lane.fresh.return_value = [('f-1', OWNER, 40.0, 40.0)]
    lane.walk.return_value = [('w-1', OWNER)]
    assert lane.recovery._sweeping.acquire(blocking=False)  # The sweep is mid-scan.
    try:
        assert lane.recovery.window_pass() == {'queued': 1}
    finally:
        lane.recovery._sweeping.release()
    assert lane.recovery.begin_window_pass()  # A window pass is mid-flight.
    try:
        assert lane.recovery.sweep() == {'queued': 1}
        assert lane.recovery.window_pass() == {}  # One window pass at a time per instance.
    finally:
        lane.recovery.end_window_pass()


def test_lane_and_outcome_are_counted(lane):
    count = lambda lane_name, outcome: REGISTRY.get_sample_value(
        'omi_batch_pipeline_recovery_dispatch_total', {'lane': lane_name, 'outcome': outcome}
    )
    before = {key: count(*key) or 0 for key in [('fresh', 'queued'), ('walk', 'pending'), ('walk', 'other')]}
    lane.fresh.return_value = [('f-1', OWNER, 40.0, 40.0)]
    lane.walk.return_value = [('w-1', OWNER), ('w-2', OWNER)]
    lane.recovery.dispatch = Mock(side_effect=['queued', 'pending', 'never-seen-before'])
    lane.recovery.window_pass()
    lane.recovery.sweep()
    assert {key: count(*key) - before[key] for key in before} == {
        ('fresh', 'queued'): 1,
        ('walk', 'pending'): 1,
        ('walk', 'other'): 1,
    }


def test_oldest_wait_gauge_reads_the_oldest_unit_found_and_zero_when_none(lane):
    gauge = lambda lane_name: REGISTRY.get_sample_value(
        'omi_batch_pipeline_recovery_window_oldest_wait_seconds', {'lane': lane_name}
    )
    lane.fresh.return_value = [
        ('f-other', 'other-owner', 10.0, 10.0),
        ('f-1', OWNER, 95.0, 40.0),
        ('f-2', OWNER, 97.0, 70.0),
    ]
    lane.recovery.plan_windows()
    assert gauge('fresh') == 60.0  # 100 s on the clock, admitted at 40 s; the other owner is not counted.
    assert gauge('catchup') == 0.0
    lane.fresh.return_value = []
    lane.recovery.plan_windows()
    assert gauge('fresh') == 0.0


def test_first_task_of_a_unit_records_how_long_it_waited_since_the_refusal(setup, monkeypatch):  # noqa: F811
    client, _, binding, _, _, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', 'https://synthetic.run.app')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASKS_QUEUE', 'batch-quarantine-recovery')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', '600')
    monkeypatch.setenv(reliability_experiments.ENV, FLAG)
    monkeypatch.setattr(module, 'enqueue_named_task', Mock())
    monkeypatch.setattr(module, 'named_task_exists', Mock(return_value=False))
    row(client)['quarantined_at'] = 58.0
    clock = [100.0]
    recovery.clock = lambda: clock[0]
    sample = lambda suffix, fresh: REGISTRY.get_sample_value(
        f'omi_batch_pipeline_recovery_refused_to_dispatch_seconds_{suffix}', {'fresh': fresh}
    )
    before = (sample('count', 'on') or 0, sample('sum', 'on') or 0, sample('count', 'off') or 0)
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    assert sample('count', 'on') - before[0] == 1
    assert sample('sum', 'on') - before[1] == pytest.approx(42.0)
    # A later wake of the same intent is a repair, not the first hand-over: it is not observed again.
    clock[0] += 3600
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    assert sample('count', 'on') - before[0] == 1
    assert (sample('count', 'off') or 0) == before[2]


class _Recovery:
    """Stands in for QuarantineRecovery: records how many hand-overs overlap."""

    def __init__(self, candidates):
        self.candidates, self.lock, self.active, self.peak = candidates, threading.Lock(), 0, 0
        self.passing, self.sweep = threading.Lock(), Mock(return_value={'queued': 1})
        self.plan_windows = Mock(side_effect=lambda: list(self.candidates))

    def begin_window_pass(self):
        return self.passing.acquire(blocking=False)

    def end_window_pass(self):
        self.passing.release()

    def dispatch_candidate(self, candidate):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        time.sleep(0.02)
        with self.lock:
            self.active -= 1
        return 'queued' if candidate[2] == 'fresh' else 'pending'

    tally = staticmethod(module.QuarantineRecovery.tally)


@pytest.mark.asyncio
async def test_window_loop_tick_does_nothing_while_the_window_is_unset(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', raising=False)
    recovery = _Recovery([('a', 'o', 'fresh')])
    service = Serving(Mock(), recovery=recovery)
    assert await service.dispatch_fresh_recovery() is None
    recovery.plan_windows.assert_not_called()
    assert service.dispatch_recovery() == {'queued': 1}  # The sweep tick is as before.
    recovery.sweep.assert_called_once()


@pytest.mark.asyncio
async def test_window_loop_tick_hands_units_over_side_by_side_within_the_bound(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', '900')
    recovery = _Recovery(
        [(f'f-{index}', 'o', 'fresh') for index in range(10)] + [(f'c-{index}', 'o', 'catchup') for index in range(2)]
    )
    service = Serving(Mock(), recovery=recovery)
    assert await service.dispatch_fresh_recovery() == {'queued': 10, 'pending': 2}
    recovery.sweep.assert_not_called()  # The tick never runs the sweep.
    assert 2 <= recovery.peak <= RECOVERY_WINDOW_DISPATCH_WORKERS
    assert not recovery.passing.locked()


@pytest.mark.asyncio
async def test_window_loop_tick_yields_to_a_running_pass_and_to_another_leader(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', '900')
    recovery = _Recovery([('a', 'o', 'fresh')])
    service = Serving(Mock(), recovery=recovery)
    assert recovery.begin_window_pass()  # The previous tick is still handing over.
    try:
        assert await service.dispatch_fresh_recovery() == {}
    finally:
        recovery.end_window_pass()
    follower = Serving(Mock(), recovery=recovery, leader=SimpleNamespace(acquire=lambda: False))
    assert await follower.dispatch_fresh_recovery() is None
    assert await Serving(Mock()).dispatch_fresh_recovery() is None  # No recovery configured.
    assert recovery.peak == 0


@pytest.mark.asyncio
async def test_a_failed_plan_releases_the_window_lock(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', '900')
    recovery = _Recovery([])
    recovery.plan_windows = Mock(side_effect=RuntimeError('query failed'))
    with pytest.raises(RuntimeError):
        await Serving(Mock(), recovery=recovery).dispatch_fresh_recovery()
    assert not recovery.passing.locked()


@pytest.mark.asyncio
@pytest.mark.parametrize('window,ticks', [('900', True), (None, False)])
async def test_serving_runtime_runs_the_window_loop_only_with_the_window_set(monkeypatch, window, ticks):
    from utils.batch_pipeline import serving

    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_INTERVAL_SECONDS', '1')
    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', raising=False)
    if window:
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', window)
    passes, fresh = asyncio.Event(), asyncio.Event()

    async def reconcile_async(**kwargs):
        passes.set()

    async def dispatch_fresh_recovery():
        fresh.set()

    service = SimpleNamespace(
        store=Mock(),
        metrics=None,
        reconcile_async=reconcile_async,
        dispatch_recovery=Mock(),
        dispatch_fresh_recovery=dispatch_fresh_recovery,
        sweep_held_dead_letters=Mock(),
    )

    async def drain_recordings(store, **kwargs):
        return None

    monkeypatch.setattr(serving, 'current_stage', lambda: 'prod')
    monkeypatch.setattr(serving, 'serving_for_stage', lambda stage: service)
    monkeypatch.setattr(serving, 'drain_recordings', drain_recordings)
    runtime = serving.start_serving_from_env()
    await asyncio.wait_for(passes.wait(), timeout=5)
    for _ in range(50):
        if (fresh.is_set() or not ticks) and service.dispatch_recovery.called:
            break
        await asyncio.sleep(0.01)
    await serving.stop_serving(runtime)
    assert fresh.is_set() is ticks
    assert service.dispatch_recovery.called  # The sweep loop runs either way.
    assert runtime[1].done()


def test_experiment_is_registered_and_off_without_a_rule(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(reliability_experiments, '_resolver', None)
    assert FLAG in reliability_experiments.EXPERIMENTS
    assert reliability_experiments.enabled(FLAG, OWNER) is False
    assert asyncio.iscoroutinefunction(Serving.dispatch_fresh_recovery)
