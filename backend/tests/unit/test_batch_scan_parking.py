"""BATCH_SCAN_PARKING (SCA-7495 PR-3): parked rows leave hot pages, events unpark them, off restores today."""

import asyncio
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from google.cloud import firestore
import pytest

from database import batch_pipeline_scan_parking as parking
from database.batch_pipeline_projection import ProjectionBlocked
from database.batch_pipeline_projection_finish import PROJECTION_FINISH_DUE_FIELD, projection_finish_state_fields
from database.batch_pipeline_projection_followup_clock import DUE_FIELD as FOLLOWUP_DUE
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_owner_chain_projection import BURST, ResultLog, chain, projector_for
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import projection, projection_finish_page, projection_followup, serving
from utils.batch_pipeline.projection_followup_clock import FollowupClock
from utils.batch_pipeline.serving import Serving

NS = 'batch_pipeline_dev'


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    @contextmanager
    def claim(*_):
        yield True

    monkeypatch.setattr(projection, 'projection_claim', claim)
    monkeypatch.setattr(projection_followup, 'projection_claim', claim)
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_STRIPING_ENABLED', 'off')
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_DRAIN_ENABLED', 'false')
    monkeypatch.delenv('BATCH_SCAN_PARKING', raising=False)
    for name in (
        'BATCH_PIPELINE_SWEEP_OWNER_CHAIN_ENABLED',
        'BATCH_PIPELINE_PROJECTION_PENDING_PAGE_ENABLED',
        'BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED',
    ):
        monkeypatch.delenv(name, raising=False)


def row_store(**rows):
    client = StrictFirestore({(f'{NS}_results', sid): row for sid, row in rows.items()})
    return SimpleNamespace(
        client=client,
        store=SimpleNamespace(namespace=NS),
        ref=lambda kind, sid: client.collection(f'{NS}_{kind}').document(sid),
    )


def stored(store, sid):
    return store.client.rows[(f'{NS}_results', sid)]


def followup_row(due=1.0):
    return {'segment_id': 'a', 'projection_state': 'ready', 'projection': {'state': 'ready'}, FOLLOWUP_DUE: due}


def finish_row(due=1.0):
    return {'segment_id': 'a', 'projection_state': 'persisted', PROJECTION_FINISH_DUE_FIELD: due}


# --- the parking clock -----------------------------------------------------------------------------


def test_delay_doubles_from_a_minute_and_never_exceeds_the_hour():
    assert [parking.park_delay(step) for step in range(8)] == [60, 120, 240, 480, 960, 1920, 3600, 3600]
    assert parking.park_delay(10_000) == parking.MAX_SECONDS == 3600


def test_repeated_unchanged_followup_parks_escalate_to_the_timer_bound():
    store = row_store(a=followup_row())
    now, waits = 100.0, []
    for _ in range(9):
        before = deepcopy(stored(store, 'a'))
        assert parking.park_followup(store, 'a', before, now, 60.0)
        due = stored(store, 'a')[FOLLOWUP_DUE]
        assert stored(store, 'a')[parking.PARKED_UNTIL_FIELD] == due
        waits.append(due - now)
        # The row is off the page until its clock is due, then the next unchanged attempt parks it again.
        now = due
    assert waits == [60, 120, 240, 480, 960, 1920, 3600, 3600, 3600]


def test_a_future_clock_or_a_changed_row_is_never_parked():
    store = row_store(a=followup_row(due=500.0))
    assert not parking.park_followup(store, 'a', deepcopy(stored(store, 'a')), 100.0, 60.0)
    store = row_store(a=followup_row())
    before = deepcopy(stored(store, 'a'))
    stored(store, 'a')['projection'] = {'state': 'ready', 'conversation_id': 'new'}
    assert not parking.park_followup(store, 'a', before, 100.0, 60.0)
    assert stored(store, 'a')[FOLLOWUP_DUE] == 1.0
    assert parking.PARKED_UNTIL_FIELD not in stored(store, 'a')


def test_a_state_move_or_hold_release_unparks_and_restarts_the_backoff():
    store = row_store(a=followup_row())
    for now in (100.0, 160.0):
        assert parking.park_followup(store, 'a', deepcopy(stored(store, 'a')), now, 60.0)
    assert parking.parked_step(stored(store, 'a'), FOLLOWUP_DUE) == 2
    # Hold release and every receipt state move stamp both clocks to now (projection_finish_state_fields).
    stored(store, 'a').update(projection_finish_state_fields('ready', 300.0, async_projection=True))
    assert stored(store, 'a')[FOLLOWUP_DUE] == 300.0
    assert not parking.is_parked(stored(store, 'a'), FOLLOWUP_DUE, 300.0)
    assert parking.parked_step(stored(store, 'a'), FOLLOWUP_DUE) == 0
    assert parking.park_followup(store, 'a', deepcopy(stored(store, 'a')), 300.0, 60.0)
    assert stored(store, 'a')[FOLLOWUP_DUE] == 360.0


def test_finish_parking_skips_async_clocks_and_rows_that_left_the_finish_states():
    store = row_store(a=finish_row())
    assert parking.park_finish(store, 'a', deepcopy(stored(store, 'a')), 100.0)
    assert stored(store, 'a')[PROJECTION_FINISH_DUE_FIELD] == 160.0
    for row in (finish_row(due=-1.0), {**finish_row(), 'projection_state': 'pending'}, finish_row(due=None)):
        store = row_store(a=row)
        assert not parking.park_finish(store, 'a', deepcopy(row), 100.0)
        assert stored(store, 'a') == row


# --- dependency events ----------------------------------------------------------------------------


def test_unpark_returns_parked_rows_to_now_and_writes_nothing_for_others():
    store = row_store(a=followup_row(), b=finish_row(), c=followup_row(), d={'projection_state': 'completed'})
    store.client.rows[(f'{NS}_results', 'b')]['segment_id'] = 'b'
    assert parking.park_followup(store, 'a', deepcopy(stored(store, 'a')), 100.0, 60.0)
    assert parking.park_finish(store, 'b', deepcopy(stored(store, 'b')), 100.0)
    untouched = deepcopy(stored(store, 'c'))
    assert parking.unpark(store, ['a', 'b', 'c', 'd', 'a'], 120.0) == 2
    assert stored(store, 'a')[FOLLOWUP_DUE] == 120.0
    assert stored(store, 'b')[PROJECTION_FINISH_DUE_FIELD] == 120.0
    for sid in ('a', 'b'):
        assert stored(store, sid)[parking.PARKED_UNTIL_FIELD] is firestore.DELETE_FIELD
        assert stored(store, sid)[parking.PARKED_STEP_FIELD] is firestore.DELETE_FIELD
    assert stored(store, 'c') == untouched
    assert stored(store, 'd') == {'projection_state': 'completed'}


def test_quarantine_settle_unparks_the_recovered_content(monkeypatch):
    service = Serving(MemoryStore(), projector=Mock())
    service.merge.release_set = Mock(return_value=['unit', 'sibling'])
    calls = []
    monkeypatch.setattr(serving, 'unpark', lambda store, ids, now: calls.append(list(ids)) or 1)
    monkeypatch.setattr(serving, 'owner_chain_projection_enabled', lambda: False)
    service.reconcile(owner_id='owner', recovered='unit', owner_only=True)
    assert calls == [['unit', 'sibling']]
    monkeypatch.setenv('BATCH_SCAN_PARKING', 'off')
    service.reconcile(owner_id='owner', recovered='unit', owner_only=True)
    assert calls == [['unit', 'sibling']]


def test_a_failed_unpark_never_fails_the_recovery(monkeypatch):
    service = Serving(MemoryStore(), projector=Mock())
    service.merge.release_set = Mock(side_effect=RuntimeError('unavailable'))
    monkeypatch.setattr(serving, 'owner_chain_projection_enabled', lambda: False)
    assert service.unpark_recovered('unit') == 0


# --- the follow-up clock ----------------------------------------------------------------------------


def clock_for(store, now=100.0):
    projector = SimpleNamespace(store=store, clock=lambda: now)
    clock = FollowupClock(projector)
    clock.active = True
    return clock


def test_followup_settle_parks_with_parking_on_and_keeps_the_fixed_defer_off(monkeypatch):
    store = row_store(a=followup_row())
    clock = clock_for(store)
    clock.observe('a', stored(store, 'a'))
    assert clock.settle('a', 'incomplete', 900.0)
    assert stored(store, 'a')[parking.PARKED_STEP_FIELD] == 1

    monkeypatch.setenv('BATCH_SCAN_PARKING', 'off')
    store = row_store(a=followup_row())
    clock = clock_for(store)
    clock.observe('a', stored(store, 'a'))
    assert clock.settle('a', 'incomplete', 900.0)
    # Exactly today's write: the 60 s bounded defer and no park fields.
    assert stored(store, 'a') == {**followup_row(), FOLLOWUP_DUE: 160.0}


@pytest.mark.parametrize('outcome', ['blocked', 'retry', 'timeout', 'claim_busy', 'completed', 'coalesced'])
def test_only_an_incomplete_followup_parks(outcome):
    store = row_store(a=followup_row())
    clock = clock_for(store)
    clock.observe('a', stored(store, 'a'))
    assert not clock.settle('a', outcome, 900.0)
    assert stored(store, 'a') == followup_row()


# --- the finish page ---------------------------------------------------------------------------------


def finish_log(n=2):
    log = ResultLog(async_projection=False)
    ids = chain(log, BURST, 'a', n)
    for sid in ids:
        log.results[sid]['projection_state'] = 'persisted'
        log.results[sid][PROJECTION_FINISH_DUE_FIELD] = 1.0
        log.results[sid]['projection'] = {'state': 'persisted', 'conversation_id': None, 'enrichment_required': False}
    log.projection_finish_backfill_complete = Mock(return_value=True)
    projector = projector_for(log)
    projector.clock = lambda: 1000.0
    return log, ids, projector


def test_a_parked_finish_row_costs_no_read_until_due_and_off_reads_it_again(monkeypatch):
    monkeypatch.setenv('BATCH_PROJECTION_FINISH_ASYNC_SKIP_ENABLED', 'true')
    log, ids, projector = finish_log()
    projector._finish = Mock(return_value=None)
    log.results[ids[0]][PROJECTION_FINISH_DUE_FIELD] = 4000.0  # parked until after this clock
    projector.sweep()
    assert [c.args[0] for c in projector._finish.call_args_list] == ids[1:]
    # Kill switch: today's page (``inf``) reads parked rows on the next lap.
    monkeypatch.setenv('BATCH_SCAN_PARKING', 'off')
    projector._finish.reset_mock()
    projector.sweep()
    assert [c.args[0] for c in projector._finish.call_args_list] == [ids[1], ids[0]]


def test_finish_cutoff_is_the_clock_only_while_parking():
    page = projection_finish_page.FinishPage(SimpleNamespace(clock=lambda: 50.0))
    assert page.cutoff() == 50.0
    page.projector = SimpleNamespace(clock=lambda: float('nan'))
    assert page.cutoff() == float('inf')


def test_finish_cutoff_off_is_unbounded(monkeypatch):
    monkeypatch.setenv('BATCH_SCAN_PARKING', 'off')
    assert projection_finish_page.FinishPage(SimpleNamespace(clock=lambda: 50.0)).cutoff() == float('inf')


def test_a_blocked_sync_finish_row_is_parked_with_its_read_preimage(monkeypatch):
    monkeypatch.setenv('BATCH_PROJECTION_FINISH_ASYNC_SKIP_ENABLED', 'true')
    log, ids, projector = finish_log(1)
    expected = deepcopy(log.results[ids[0]])

    def blocked(*_args, **_kwargs):
        log.results[ids[0]]['mutated_by_attempt'] = True  # an in-place hint change must not move the fence
        raise ProjectionBlocked('held')

    projector._finish = Mock(side_effect=blocked)
    parks = []
    monkeypatch.setattr(projection_finish_page, 'park_finish', lambda store, sid, row, now: parks.append((sid, row)))
    counts = projector.sweep()
    assert counts['blocked'] == 1
    assert parks == [(ids[0], expected)]


def test_finish_parking_waits_for_the_clock_page(monkeypatch):
    monkeypatch.setenv('BATCH_PROJECTION_FINISH_ASYNC_SKIP_ENABLED', 'true')
    page = projection_finish_page.FinishPage(SimpleNamespace(clock=lambda: 50.0, store=None))
    park = Mock()
    monkeypatch.setattr(projection_finish_page, 'park_finish', park)
    assert not page.park('a', {'projection_state': 'persisted'})  # backfill not confirmed complete
    page.complete = True
    monkeypatch.setenv('BATCH_SCAN_PARKING', 'off')
    assert not page.park('a', {'projection_state': 'persisted'})
    park.assert_not_called()
    monkeypatch.delenv('BATCH_SCAN_PARKING')
    park.side_effect = RuntimeError('contention')
    assert not page.park('a', {'projection_state': 'persisted'})  # a failed hint leaves the row due


# --- leader-only sweep --------------------------------------------------------------------------------


class Lease:
    def __init__(self, held):
        self.held = held

    def acquire(self):
        return self.held


def serving_with(lease):
    projector = Mock()
    projector.has_async_followups = False
    service = Serving(MemoryStore(), projector=projector, leader=lease)
    service._maintain = Mock()
    return service, projector


def test_a_periodic_pass_sweeps_only_on_the_maintenance_leader():
    service, projector = serving_with(Lease(False))
    service.reconcile(periodic=True)
    projector.sweep.assert_not_called()
    # Follow-up discovery stays scheduled on the instance that did not sweep.
    assert projector.has_async_followups is True
    service, projector = serving_with(Lease(True))
    service.reconcile(periodic=True)
    projector.sweep.assert_called_once()


def test_explicit_reconcile_and_parking_off_sweep_everywhere(monkeypatch):
    service, projector = serving_with(Lease(False))
    service.reconcile(periodic=False)
    projector.sweep.assert_called_once()
    monkeypatch.setenv('BATCH_SCAN_PARKING', 'off')
    service.reconcile(periodic=True)
    assert projector.sweep.call_count == 2


# --- coalescing drain cadence ------------------------------------------------------------------------


def test_coalescing_poll_backs_off_while_nothing_is_due(monkeypatch):
    assert serving.coalescing_drain_interval(0) == 60.0
    assert serving.coalescing_drain_interval(None) == 60.0
    assert serving.coalescing_drain_interval(3) == 2.0
    monkeypatch.setenv('BATCH_SCAN_PARKING', 'off')
    assert {serving.coalescing_drain_interval(found) for found in (None, 0, 3)} == {2.0}


@pytest.mark.parametrize('value,enabled', [(None, True), ('on', True), ('false', True), (' OFF ', False)])
def test_only_off_disables_parking(monkeypatch, value, enabled):
    from config.batch_pipeline import scan_parking_enabled

    if value is None:
        monkeypatch.delenv('BATCH_SCAN_PARKING', raising=False)
    else:
        monkeypatch.setenv('BATCH_SCAN_PARKING', value)
    assert scan_parking_enabled() is enabled


def test_drain_reports_due_groups_and_none_off_lease(monkeypatch):
    from utils.batch_pipeline import upload_coalescing

    async def run_blocking(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(upload_coalescing, 'run_blocking', run_blocking)
    monkeypatch.setattr(upload_coalescing, '_drain_scan', AsyncMock(return_value=2))
    leader = Mock()
    leader.acquire.return_value = False
    assert asyncio.run(upload_coalescing.drain(Mock(), leader=leader)) is None
    leader.acquire.return_value = True
    assert asyncio.run(upload_coalescing.drain(Mock(), leader=leader)) == 2
