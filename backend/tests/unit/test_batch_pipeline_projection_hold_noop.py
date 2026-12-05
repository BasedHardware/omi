"""#27410: a quarantine hold writes only real changes; a discovered attempt skips no-op work."""

from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock

import pytest

from config.policy import ProjectionPolicy
from database import batch_pipeline_projection_hold as hold
from database.batch_pipeline_projection_followup_clock import DUE_FIELD, defer_unchanged
from tests.unit.test_batch_pipeline_projection_followup import followup, owner_claim, ready_followup  # noqa: F401
from tests.unit.test_batch_pipeline_quarantine import projection_fixture, ready_sibling_fixture
from utils.batch_pipeline import projection_followup

PRECHECK_ENV = 'BATCH_PIPELINE_FOLLOWUP_SIBLING_PRECHECK_ENABLED'
RESULTS = 'batch_pipeline_dev_results'
JOBS = 'batch_pipeline_dev_jobs'


@pytest.fixture(autouse=True)
def prod_stage(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.delenv(hold.HOLD_UNCHANGED_SKIP_ENV, raising=False)
    monkeypatch.delenv(PRECHECK_ENV, raising=False)
    monkeypatch.delenv('SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', raising=False)


def use_async(fixture):
    """Production holds settle async rows (their finish clock is the constant -1.0 hint)."""
    client, store, binding = fixture
    for (collection, *_), row in client.rows.items():
        if collection == JOBS:
            row['policy_parts'] = {'projection': ProjectionPolicy(async_projection=True).to_dict()}
    return client, store, binding


def settled(**extra):
    return {
        'projection_state': 'ready',
        'projection_finish_due_at': -1.0,
        'projection_finish_backoff_step': 0,
        DUE_FIELD: 50.0,
        **extra,
    }


@pytest.mark.parametrize(
    'before,expected',
    [
        (settled(), 'empty'),
        (settled(**{DUE_FIELD: 500.0}), 'empty'),  # A deferral survives.
        (settled(projection_state='persisted'), 'stamped'),  # A state move stamps both clocks.
        ({**settled(), DUE_FIELD: None}, 'stamped'),  # A missing clock is filled.
        (settled(projection_finish_backoff_step=2), 'repair'),  # Repaired; the stamp is kept.
        (settled(projection_finish_due_at=40.0), 'repair'),
        (settled(projection_finish_backoff_step=2, **{DUE_FIELD: 500.0}), 'repair'),
    ],
)
def test_hold_fields_drop_only_an_unchanged_ready_row(before, expected):
    fields = hold.hold_fields(before, 100.0, async_projection=True)
    if expected == 'empty':
        assert fields == {}
    elif expected == 'stamped':
        assert fields['projection_state'] == 'ready' and fields[DUE_FIELD] == 100.0
    else:
        assert fields == {
            'projection_state': 'ready',
            'projection_finish_due_at': -1.0,
            'projection_finish_backoff_step': 0,
        }


def test_hold_repair_keeps_a_future_followup_stamp(monkeypatch):
    client, store, binding = use_async(projection_fixture())
    client.rows[(RESULTS, 'good')].update(settled(projection_finish_backoff_step=3, **{DUE_FIELD: 500.0}))
    assert store.hold_for_quarantine('good', binding, 100)
    row = client.rows[(RESULTS, 'good')]
    assert row['projection_finish_backoff_step'] == 0 and row[DUE_FIELD] == 500.0


def test_hold_fields_off_restores_the_full_patch(monkeypatch):
    monkeypatch.setenv(hold.HOLD_UNCHANGED_SKIP_ENV, 'false')
    assert hold.hold_fields(settled(), 100.0, async_projection=True)[DUE_FIELD] == 100.0


def test_sync_policy_finish_clock_is_still_restamped():
    assert hold.hold_fields(settled(projection_finish_due_at=90.0), 100.0, async_projection=False) != {}


@pytest.mark.parametrize('enabled', ['true', 'false'])
def test_repeated_hold_on_a_settled_row_writes_nothing(monkeypatch, enabled):
    monkeypatch.setenv(hold.HOLD_UNCHANGED_SKIP_ENV, enabled)
    client, store, binding = use_async(projection_fixture())
    assert store.hold_for_quarantine('good', binding, 100)  # Fills the missing due clock.
    assert client.rows[(RESULTS, 'good')][DUE_FIELD] == 100
    assert store.hold_for_quarantine('good', binding, 101)
    assert bool(client.transactions[-1].updates) is (enabled == 'false')
    assert client.rows[(RESULTS, 'good')][DUE_FIELD] == (100 if enabled == 'true' else 101)


def test_hold_keeps_a_deferral_and_lets_the_due_clock_defer(monkeypatch):
    client, store, binding = use_async(projection_fixture())
    assert store.hold_for_quarantine('good', binding, 100)
    expected = deepcopy(client.rows[(RESULTS, 'good')])
    # The attempt's own hold no longer changes the preimage the due clock fences on.
    assert store.hold_for_quarantine('good', binding, 101)
    assert defer_unchanged(store, 'good', expected, 102.0, 30.0)
    deferred = client.rows[(RESULTS, 'good')][DUE_FIELD]
    assert deferred == 132.0
    assert store.hold_for_quarantine('good', binding, 103)
    assert client.rows[(RESULTS, 'good')][DUE_FIELD] == deferred


def plain_rows(client, binding):
    return {
        sid: (deepcopy(client.rows.get((JOBS, sid), {})), deepcopy(client.rows.get((RESULTS, sid), {})))
        for sid in binding.segment_ids
    }


def scenario(name, monkeypatch):
    client, store, binding = use_async(ready_sibling_fixture())
    for sid in ('good', 'other'):
        client.rows[(RESULTS, sid)].update(settled())
    bad = client.rows[(JOBS, 'bad')]
    if name == 'unheld_unsettled':
        bad['state'] = 'leased'
    elif name == 'all_ready':
        binding = replace(binding, segment_ids=('good', 'other'))
        for sid in binding.segment_ids:
            client.rows[(JOBS, sid)]['projection_binding']['segment_ids'] = list(binding.segment_ids)
    elif name == 'invalid_prefix':
        # Accounting validates good's receipt first and refuses it before reaching unready bad.
        bad['state'] = 'leased'
        binding = replace(binding, segment_ids=('good', 'bad', 'other'))
        for sid in ('good', 'bad', 'other'):
            client.rows[(JOBS, sid)]['projection_binding']['segment_ids'] = list(binding.segment_ids)
        client.rows[(RESULTS, 'good')]['projection']['speech_seconds'] = -1
    elif name == 'missing_sibling':
        del client.rows[(JOBS, 'bad')]
    elif name == 'foreign_unready':
        bad['state'] = 'leased'
        bad['projection_binding']['content_id'] = 'synthetic-foreign'
    elif name == 'erased_quarantined_foreign':
        # The hold still validates a quarantined job whose result is erased; another sibling is unready.
        client.rows[(RESULTS, 'bad')] = {'projection_state': 'erased', 'segment_id': 'bad'}
        bad['projection_binding']['content_id'] = 'synthetic-foreign'
        client.rows[(RESULTS, 'other')].update(projection_state='persisted', projection={'state': 'persisted'})
    elif name == 'persisted_sibling':
        client.rows[(RESULTS, 'other')]['projection_state'] = 'persisted'
    elif name == 'missing_clock':
        del client.rows[(RESULTS, 'other')][DUE_FIELD]
    elif name == 'foreign_ready':
        client.rows[(JOBS, 'other')]['owner_id'] = 'synthetic-foreign'
    elif name == 'quarantine_mismatch':
        bad['projection_binding']['content_id'] = 'synthetic-foreign'
    elif name == 'merge_pending':
        bad['merge_pending'] = True
    elif name.startswith('record_'):
        from utils.sync import capture_end

        binding = replace(binding, record_origin=True, target_conversation_id='synthetic-conversation')
        for sid in binding.segment_ids:
            client.rows[(JOBS, sid)]['projection_binding'].update(
                record_origin=True, target_conversation_id='synthetic-conversation'
            )
        monkeypatch.setattr(capture_end, 'enabled', lambda: True)
        barrier = 'synthetic-seal' if name == 'record_sealed' else None
        monkeypatch.setattr(capture_end, 'seal_barrier', lambda row: barrier)
    return client, store, binding


CASES = {
    'held_settled': True,
    'unheld_unsettled': True,
    'record_sealed': True,
    'all_ready': False,
    'invalid_prefix': False,
    'missing_sibling': False,
    'foreign_unready': False,
    'erased_quarantined_foreign': False,
    'persisted_sibling': False,
    'missing_clock': False,
    'foreign_ready': False,
    'quarantine_mismatch': False,
    'merge_pending': False,
    'record_unsealed': False,
}


@pytest.mark.parametrize('name', CASES)
def test_precheck_skips_only_when_the_full_path_writes_nothing(monkeypatch, name):
    client, store, binding = scenario(name, monkeypatch)
    reads = []

    def read(sid):
        reads.append(sid)
        return plain_rows(client, binding)[sid]

    verdict = hold.completion_cannot_progress(client, binding, {}, read, 200.0)
    assert verdict is CASES[name]
    assert reads == list(binding.segment_ids)[: len(reads)]  # In order; a refusal stops early.
    if not verdict:
        return
    # The skipped work: accounting stops and the hold commits no change.
    before = deepcopy(client.rows)
    assert store.prepare_accounting(binding, 200.0) is None
    store.hold_for_quarantine('good', binding, 200.0)
    assert client.rows == before
    assert all(not t.updates and not t.sets and not t.creates for t in client.transactions)


def test_precheck_uses_rows_in_hand_before_reading():
    client, _, binding = scenario('held_settled', None)
    rows = plain_rows(client, binding)
    read = Mock(side_effect=lambda sid: rows[sid])
    in_hand = {sid: rows[sid] for sid in ('good', 'other')}
    assert hold.completion_cannot_progress(client, binding, in_hand, read, 200.0)
    read.assert_called_once_with('bad')


async def discovered(f, segment='head'):
    """One attempt as periodic discovery would start it (the only source that may precheck)."""
    token = projection_followup._PRECHECK.set(True)
    try:
        return await f.run(segment)
    finally:
        projection_followup._PRECHECK.reset(token)


def unready_later(f):
    store = f.projector.store
    later = store.client.rows[store.ref('results', 'later').path]
    later.update(projection_state='persisted', projection={'state': 'persisted'})
    store.client.rows[store.ref('results', 'head').path]['projection']['speech_seconds'] = 1.0
    job, entry, _ = store.read('head')
    pinned = ProjectionPolicy.from_dict(job['policy_parts']['projection'])
    f.runner.hints['head'] = projection_followup.DiscoveryHint(job, entry, pinned)
    return store


@pytest.mark.asyncio
@pytest.mark.parametrize('enabled', ['true', 'false'])
async def test_discovered_attempt_stops_before_the_session_check(ready_followup, monkeypatch, enabled):
    f, _ = ready_followup
    monkeypatch.setenv(PRECHECK_ENV, enabled)
    store = unready_later(f)
    before = projection_followup.OUTCOMES.labels('sibling_precheck_incomplete')._value.get()
    outcome = await discovered(f)
    after = projection_followup.OUTCOMES.labels('sibling_precheck_incomplete')._value.get()
    if enabled == 'true':
        assert outcome == 'incomplete' and after == before + 1
        store.check.assert_not_called()
        f.projector.complete_content.assert_not_called()
    else:
        assert after == before
        store.check.assert_called()
        f.projector.complete_content.assert_called_once()


@pytest.mark.asyncio
async def test_same_page_siblings_share_one_verdict_until_the_page_ends(ready_followup, monkeypatch):
    f, _ = ready_followup
    unready_later(f)
    probe = Mock(wraps=hold.completion_cannot_progress)
    monkeypatch.setattr(hold, 'completion_cannot_progress', probe)
    assert await discovered(f) == 'incomplete'
    assert await discovered(f) == 'incomplete'
    assert probe.call_count == 1
    f.runner.forget_page('head')
    f.runner.forget_page('later')
    assert not f.runner.sibling_prechecks


@pytest.mark.asyncio
async def test_ready_upload_and_targeted_attempts_take_the_full_path(ready_followup):
    f, _ = ready_followup
    store = f.projector.store
    job, entry, _ = store.read('head')
    pinned = ProjectionPolicy.from_dict(job['policy_parts']['projection'])
    f.runner.hints['head'] = projection_followup.DiscoveryHint(job, entry, pinned)
    store.client.rows[store.ref('results', 'head').path]['projection']['speech_seconds'] = 1.0
    assert await discovered(f) == 'completed'  # Every sibling ready: completion may commit.
    f.projector.complete_content.reset_mock()
    unready_later(f)
    f.runner.pages.clear()  # A targeted attempt has no page and no hint.
    assert await f.run('head') == 'completed'
    f.projector.complete_content.assert_called_once()


def test_precheck_follows_the_hold_rollback(monkeypatch):
    """C1 off: the legacy hold restamps ready rows, so the precheck must not skip that write."""
    monkeypatch.setenv(hold.HOLD_UNCHANGED_SKIP_ENV, 'false')
    client, store, binding = scenario('held_settled', monkeypatch)
    rows = plain_rows(client, binding)
    assert not hold.completion_cannot_progress(client, binding, {}, lambda sid: rows[sid], 200.0)
    store.hold_for_quarantine('good', binding, 200.0)
    assert client.transactions[-1].updates  # The legacy write still happens.


@pytest.mark.asyncio
async def test_early_exit_seeds_no_durable_due_clock_preimage(ready_followup, monkeypatch):
    f, _ = ready_followup
    unready_later(f)
    observe = Mock()
    monkeypatch.setattr(f.runner.due_clock, 'observe', observe)
    assert await discovered(f) == 'incomplete'
    observe.assert_not_called()
    assert 'head' not in f.runner.due_clock.entries


@pytest.mark.asyncio
async def test_active_due_clock_takes_the_full_path_and_seeds_from_the_validated_snapshot(ready_followup, monkeypatch):
    f, _ = ready_followup
    unready_later(f)
    f.runner.due_clock.active = True
    observe = Mock()
    monkeypatch.setattr(f.runner.due_clock, 'observe', observe)
    probe = Mock(wraps=hold.completion_cannot_progress)
    monkeypatch.setattr(hold, 'completion_cannot_progress', probe)
    assert await discovered(f) == 'completed'
    probe.assert_not_called()
    observe.assert_called_once()
    f.projector.complete_content.assert_called_once()


@pytest.mark.asyncio
async def test_targeted_wake_after_a_cached_negative_verdict_takes_the_full_path(ready_followup):
    f, _ = ready_followup
    unready_later(f)
    assert await discovered(f) == 'incomplete'
    assert list(f.runner.sibling_prechecks.values()) == [True]
    assert not f.runner.completion_attempts  # The verdict is separate from completion coalescing.
    assert await f.run('head') == 'completed'  # A wake never consults the cached verdict.
    f.projector.complete_content.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'source,track_backoff,expected',
    [
        (None, True, True),
        ('discovered', True, True),
        ('requeued', True, False),
        (None, False, False),
        ('owed', False, False),
    ],
)
async def test_only_a_discovered_attempt_may_precheck(followup, source, track_backoff, expected):
    f = followup
    seen = []

    async def run(segment):
        seen.append(projection_followup._PRECHECK.get())
        return 'coalesced'

    f.runner._run = run
    await f.runner.run_attempt('head', track_backoff=track_backoff, source=source)
    assert seen == [expected]
