"""Two pushes of the follow-up step (rule ``batch_followup_push``, per account).

A walk that stops on a duplicate whose source row is not ready names that row; where the walk
returns to the event loop the row's follow-up is asked for as a targeted attempt; and when that
attempt leaves the row ready the owner gets one walk. Off for the owner, nothing is asked and the
same events are counted ``rule_off``.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from config import reliability_experiments
from config.policy import ProjectionPolicy
from database import batch_pipeline_source_reuse as reuse
from database import batch_pipeline_store
from database.batch_pipeline_source_projection import project_alias
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.test_batch_pipeline_projection_followup import followup, owner_claim  # noqa: F401 (fixtures)
from tests.unit.test_batch_pipeline_source_reuse import NOW, SOURCE, UID, patch_document, prepare_copy, setup_store
from utils.batch_pipeline import followup_push as push
from utils.batch_pipeline import projection_followup, source_reuse
from utils.batch_pipeline.followup_push import SOURCE as SOURCE_PUSH
from utils.batch_pipeline.followup_push import WALK
from utils.batch_pipeline.projection_closing_retry import OwnerHints

RULE = reliability_experiments.BATCH_FOLLOWUP_PUSH_FLAG_KEY


@pytest.fixture(autouse=True)
def admitted(monkeypatch):
    """Rule batch_followup_push as the flag store answers it: on for the accounts in the returned set."""
    accounts: set[str] = set()
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_OWNER_DRAIN_ENABLED', raising=False)
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda name, uid: name == RULE and uid in accounts)
    monkeypatch.setattr(reliability_experiments, '_warmer', None)
    monkeypatch.setattr(reliability_experiments, '_rule_warmer', None)
    push.reset()
    yield accounts
    push.reset()


@pytest.fixture
def clock(monkeypatch):
    box = [1000.0]
    monkeypatch.setattr(push, '_monotonic', lambda: box[0])
    return box


@pytest.fixture
def later(monkeypatch):
    calls = []
    monkeypatch.setattr(push, '_later', lambda delay, call, *args: calls.append((delay, call, args)))
    return calls


def counted(kind, outcome):
    return int(push.PUSHES.labels(kind, outcome)._value.get())


def projector():
    return SimpleNamespace(
        start_followups=AsyncMock(), request_drain=Mock(), start_drains=Mock(), followup_owners=OwnerHints()
    )


# --- the walk names the row ---------------------------------------------------------------------


def test_a_walk_that_stops_on_a_duplicate_names_its_source_row(monkeypatch):
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-source-secret')
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    monkeypatch.setattr(batch_pipeline_store, 'service_frontier', lambda *args, **kwargs: 0.0)
    monkeypatch.delenv('BATCH_SOURCE_REUSE_ENABLED', raising=False)
    store, original = setup_store()
    copy, binding = prepare_copy(store, original, accepted=False)
    patch_document(store, sync_content_ledger_ref(store.client, UID, 'source-content'), {'status': 'dead_letter'})
    assert source_reuse.take_waits() == {}
    with pytest.raises(reuse.SourceReuseUnavailable, match='canonical source result not ready'):
        project_alias(store, copy, binding, NOW, policy=ProjectionPolicy())
    assert source_reuse.take_waits() == {SOURCE: UID}
    assert source_reuse.take_waits() == {}  # taken once


def test_the_named_rows_are_bounded_and_a_malformed_note_is_dropped(monkeypatch):
    monkeypatch.setattr(source_reuse, 'WAIT_ROWS', 2)
    assert source_reuse.note_wait('owner', 'a') and source_reuse.note_wait('owner', 'b')
    assert source_reuse.note_wait('owner', 'c') is False
    assert source_reuse.note_wait('other', 'a') is True  # a row already named is not a new one
    assert source_reuse.note_wait('owner', None) is False and source_reuse.note_wait('', 'd') is False
    assert source_reuse.take_waits() == {'a': 'other', 'b': 'owner'}
    assert not source_reuse.has_waits()


# --- push 1: the source row's follow-up ---------------------------------------------------------


@pytest.mark.asyncio
async def test_off_nothing_is_asked_and_the_event_is_counted(clock):
    target = projector()
    source_reuse.note_wait('owner', 'source')
    off = counted(SOURCE_PUSH, 'rule_off')
    await push.flush(target)
    target.start_followups.assert_not_awaited()
    assert counted(SOURCE_PUSH, 'rule_off') == off + 1
    # The source row becoming ready is counted too, and asks for no walk.
    walks = counted(WALK, 'rule_off')
    push.attempt_ended(target, 'source', 'incomplete', ready=True, owner='owner')
    target.request_drain.assert_not_called()
    target.start_drains.assert_not_called()
    assert counted(WALK, 'rule_off') == walks + 1


@pytest.mark.asyncio
async def test_a_pass_with_no_named_row_touches_nothing(admitted):
    admitted.add('owner')
    target = projector()
    await push.flush(target)
    await push.flush(None)
    target.start_followups.assert_not_awaited()


@pytest.mark.asyncio
async def test_on_the_source_row_gets_a_targeted_follow_up(admitted, clock):
    admitted.add('owner')
    target = projector()
    source_reuse.note_wait('owner', 'source')
    asked = counted(SOURCE_PUSH, 'requested')
    await push.flush(target)
    target.start_followups.assert_awaited_once_with(['source'], discover=False)
    assert counted(SOURCE_PUSH, 'requested') == asked + 1
    assert target.followup_owners.get('source') == 'owner'  # so a failed attempt can be retried in process


@pytest.mark.asyncio
async def test_one_request_per_row_per_gap_and_three_per_window(admitted, clock):
    admitted.add('owner')
    target = projector()
    coalesced, capped = counted(SOURCE_PUSH, 'coalesced'), counted(SOURCE_PUSH, 'capped')
    for _ in range(4):  # the same row named four times inside the gap: one request
        source_reuse.note_wait('owner', 'source')
        await push.flush(target)
        clock[0] += 5
    assert target.start_followups.await_count == 1 and counted(SOURCE_PUSH, 'coalesced') == coalesced + 3
    for _ in range(4):  # then every 31 s: two more, then capped
        clock[0] += push.SOURCE_GAP_SECONDS + 1
        source_reuse.note_wait('owner', 'source')
        await push.flush(target)
    assert target.start_followups.await_count == push.SOURCE_REQUESTS_PER_WINDOW
    assert counted(SOURCE_PUSH, 'capped') == capped + 2
    clock[0] += push.SOURCE_WINDOW_SECONDS  # a new window
    source_reuse.note_wait('owner', 'source')
    await push.flush(target)
    assert target.start_followups.await_count == push.SOURCE_REQUESTS_PER_WINDOW + 1


@pytest.mark.asyncio
async def test_rows_of_admitted_and_other_owners_in_one_flush(admitted, clock):
    admitted.add('on')
    target = projector()
    source_reuse.note_wait('on', 'a')
    source_reuse.note_wait('off', 'b')
    source_reuse.note_wait('on', 'c')
    await push.flush(target)
    target.start_followups.assert_awaited_once_with(['a', 'c'], discover=False)


@pytest.mark.asyncio
async def test_a_failing_scheduler_never_fails_the_walk_that_led_here(admitted, clock):
    admitted.add('owner')
    target = projector()
    target.start_followups.side_effect = TimeoutError('synthetic scheduler failure')
    source_reuse.note_wait('owner', 'source')
    errors = counted(SOURCE_PUSH, 'error')
    await push.flush(target)
    assert counted(SOURCE_PUSH, 'error') == errors + 1


@pytest.mark.asyncio
async def test_a_slow_flag_store_reads_as_off(admitted, clock, monkeypatch):
    admitted.add('owner')

    async def never(owner, key):
        await asyncio.Event().wait()

    monkeypatch.setattr(reliability_experiments, 'warm', never)
    monkeypatch.setattr(push, 'ADMIT_TIMEOUT_SECONDS', 0.5)
    target = projector()
    source_reuse.note_wait('owner', 'source')
    await push.flush(target)
    target.start_followups.assert_not_awaited()


@pytest.mark.asyncio
async def test_one_flush_checks_the_rule_once_per_owner_whatever_the_rows(admitted, clock, monkeypatch):
    admitted.add('on')
    checks = []

    async def warm(owner, key):
        checks.append(owner)

    monkeypatch.setattr(reliability_experiments, 'warm', warm)
    target = projector()
    off = counted(SOURCE_PUSH, 'rule_off')
    for row in ('a', 'b', 'c'):
        source_reuse.note_wait('on', row)
    for row in ('d', 'e'):
        source_reuse.note_wait('off', row)
    await push.flush(target)
    # A slow flag store costs a flush one bounded wait per owner, not one per row.
    assert sorted(checks) == ['off', 'on']
    target.start_followups.assert_awaited_once_with(['a', 'b', 'c'], discover=False)
    assert counted(SOURCE_PUSH, 'rule_off') == off + 2


# --- push 2: the owner walk ---------------------------------------------------------------------


async def awaited(target, row='source', owner='owner'):
    source_reuse.note_wait(owner, row)
    await push.flush(target)


@pytest.mark.asyncio
async def test_a_ready_source_row_asks_for_one_walk_of_its_owner(admitted, clock):
    admitted.add('owner')
    target = projector()
    await awaited(target)
    asked = counted(WALK, 'requested')
    push.attempt_ended(target, 'source', 'blocked', ready=False, owner=None)  # not ready yet: no walk
    target.request_drain.assert_not_called()
    push.attempt_ended(target, 'source', 'incomplete', ready=True, owner='owner')
    target.request_drain.assert_called_once_with('owner', reason='targeted_wake')
    target.start_drains.assert_called_once_with()
    # A second attempt of the same row asks for nothing more.
    push.attempt_ended(target, 'source', 'completed', ready=True, owner='owner')
    assert target.request_drain.call_count == 1 and counted(WALK, 'requested') == asked + 1


@pytest.mark.asyncio
async def test_a_row_nobody_waits_on_asks_for_no_walk(admitted, clock):
    admitted.add('owner')
    target = projector()
    push.attempt_ended(target, 'row', 'completed', ready=True, owner='owner')
    push.attempt_ended(target, 'row', 'incomplete', ready=True, owner='owner')
    target.request_drain.assert_not_called()


@pytest.mark.asyncio
async def test_a_row_claimed_elsewhere_asks_for_the_walk_a_little_later(admitted, clock, later):
    admitted.add('owner')
    target = projector()
    await awaited(target)
    delayed = counted(WALK, 'delayed')
    push.attempt_ended(target, 'source', 'claim_busy', ready=False, owner=None)
    target.request_drain.assert_not_called()
    assert [(delay, args) for delay, _, args in later] == [(push.CLAIM_BUSY_WALK_DELAY_SECONDS, (target, 'owner'))]
    assert counted(WALK, 'delayed') == delayed + 1
    later[0][1](*later[0][2])
    target.request_drain.assert_called_once_with('owner', reason='targeted_wake')
    # The walk is asked once: a later ready attempt of the row adds nothing.
    push.attempt_ended(target, 'source', 'incomplete', ready=True, owner='owner')
    assert target.request_drain.call_count == 1 and len(later) == 1


@pytest.mark.asyncio
async def test_the_walk_and_the_follow_up_cannot_keep_calling_each_other(admitted, clock):
    """The walk the push asks for stops on the same duplicate again: that note asks for nothing."""
    admitted.add('owner')
    target = projector()
    for _ in range(10):
        await awaited(target)  # the walk names the row
        push.attempt_ended(target, 'source', 'incomplete', ready=True, owner='owner')  # the attempt ends
        clock[0] += 1
    assert target.start_followups.await_count == 1 and target.request_drain.call_count == 1


@pytest.mark.asyncio
async def test_a_duplicate_that_needs_the_upload_closed_gets_a_walk_when_one_closes(admitted, clock):
    admitted.add('owner')
    target = projector()
    await awaited(target)
    push.attempt_ended(target, 'source', 'incomplete', ready=True, owner='owner')
    assert target.request_drain.call_count == 1
    # An upload of another owner closes: nothing. One of this owner closes before the walk named
    # the row again: nothing either, because nobody is known to wait on a closed upload.
    push.attempt_ended(target, 'x', 'completed', ready=True, owner='someone')
    push.attempt_ended(target, 'y', 'completed', ready=True, owner='owner')
    assert target.request_drain.call_count == 1
    for walks in range(2, 2 + push.CLOSE_WALKS_PER_ROW):
        await awaited(target)  # the walk stopped on the duplicate again although the row is ready
        push.attempt_ended(target, 'last-unit', 'completed', ready=True, owner='owner')
        assert target.request_drain.call_count == walks
        push.attempt_ended(target, 'another', 'completed', ready=True, owner='owner')
        assert target.request_drain.call_count == walks  # one walk per note
    await awaited(target)
    push.attempt_ended(target, 'last-unit', 'completed', ready=True, owner='owner')
    assert target.request_drain.call_count == 1 + push.CLOSE_WALKS_PER_ROW  # capped


@pytest.mark.asyncio
async def test_with_the_owner_drain_off_the_walk_is_counted_unavailable(admitted, clock, monkeypatch):
    admitted.add('owner')
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_DRAIN_ENABLED', 'false')
    target = projector()
    await awaited(target)
    unavailable = counted(WALK, 'unavailable')
    push.attempt_ended(target, 'source', 'incomplete', ready=True, owner='owner')
    target.request_drain.assert_not_called()
    assert counted(WALK, 'unavailable') == unavailable + 1


@pytest.mark.asyncio
async def test_a_rule_switched_off_before_the_row_is_ready_asks_for_no_walk(admitted, clock):
    admitted.add('owner')
    target = projector()
    await awaited(target)
    admitted.clear()
    push.attempt_ended(target, 'source', 'incomplete', ready=True, owner='owner')
    target.request_drain.assert_not_called()


@pytest.mark.asyncio
async def test_a_wait_older_than_the_window_is_forgotten(admitted, clock):
    admitted.add('owner')
    target = projector()
    await awaited(target)
    clock[0] += push.SOURCE_WINDOW_SECONDS
    push.attempt_ended(target, 'source', 'incomplete', ready=True, owner='owner')
    target.request_drain.assert_not_called()


@pytest.mark.asyncio
async def test_a_failing_drain_never_fails_the_attempt(admitted, clock):
    admitted.add('owner')
    target = projector()
    target.request_drain.side_effect = RuntimeError('synthetic drain failure')
    await awaited(target)
    errors = counted(WALK, 'error')
    push.attempt_ended(target, 'source', 'incomplete', ready=True, owner='owner')
    assert counted(WALK, 'error') == errors + 1


@pytest.mark.asyncio
async def test_the_remembered_rows_are_bounded(admitted, clock, monkeypatch):
    admitted.add('owner')
    monkeypatch.setattr(push, 'AWAITED_ROWS', 3)
    target = projector()
    for index in range(5):
        await awaited(target, row=f'row{index}')
    assert list(push._awaited) == ['row2', 'row3', 'row4']


# --- through the real scheduler -----------------------------------------------------------------


async def settled(condition, *, seconds=20.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while not condition():
        if loop.time() >= deadline:
            raise AssertionError('the scheduler did not settle')
        await asyncio.sleep(0.001)


@pytest.mark.asyncio
@pytest.mark.parametrize('on', [False, True])
async def test_the_real_attempt_leaves_the_row_ready_and_the_owner_gets_its_walk(followup, admitted, on):
    """Walk names 'head' -> flush asks the scheduler -> the attempt readies it -> one drain request."""
    f = followup
    if on:
        admitted.add('owner')
    f.projector.request_drain = Mock()
    f.projector.start_drains = Mock()
    f.projector.followups = f.runner

    async def start_followups(priority=(), *, discover=True, include_walk=False):
        await f.runner.schedule(priority, discover=discover)

    f.projector.start_followups = start_followups
    f.projector.complete_content.return_value = None  # the upload is not closed: 'incomplete'
    source_reuse.note_wait('owner', 'head')
    await push.flush(f.projector)
    if not on:
        assert not f.runner.tasks and not f.runner.targeted_pending
        f.projector.request_drain.assert_not_called()
        # Off, the row's own follow-up (here: the discovery read) still readies it, and no walk is asked.
        await f.runner.schedule()
        await settled(lambda: not f.runner.tasks and not f.runner.pending)
        f.projector.request_drain.assert_not_called()
        return
    await settled(lambda: not f.runner.tasks)
    assert projection_followup.OUTCOMES_BY_SOURCE.labels('incomplete', 'targeted')._value.get() >= 1
    f.projector.request_drain.assert_called_once_with('owner', reason='targeted_wake')
    f.projector.start_drains.assert_called_once_with()


@pytest.mark.asyncio
async def test_an_attempt_that_does_not_reach_the_rows_receipts_is_not_ready(followup, admitted):
    f = followup
    admitted.add('owner')
    f.projector.request_drain = Mock()
    f.projector.start_drains = Mock()

    async def start_followups(priority=(), *, discover=True, include_walk=False):
        await f.runner.schedule(priority, discover=discover)

    f.projector.start_followups = start_followups
    f.projector.store.mark_enrichment.side_effect = TimeoutError('synthetic enrichment failure')
    source_reuse.note_wait('owner', 'head')
    await push.flush(f.projector)
    await settled(lambda: not f.runner.tasks)
    f.projector.request_drain.assert_not_called()
