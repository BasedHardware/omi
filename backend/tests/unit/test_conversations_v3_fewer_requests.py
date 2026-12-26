"""The live builder pass with fewer database requests: experiments lean_builder_pass,
outline_context_on_demand and tombstone_check_written_rows.

Each experiment changes how the pass fetches documents or keeps its lease. These tests pin, piece by piece,
that the new path asks for the same documents and reaches the same answers, and that the old path is what
runs when an experiment is off. The whole pass against a real database, old against new, is
tests/integration/test_conversations_v3_fewer_requests_firestore.py.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config import reliability_experiments as experiments
from database import conversations_v3 as store
from database import conversations_v3_leases as leases
from utils.conversations.v3 import context, service
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_conversations_v3_review import AT, builder, source
from tests.unit.test_conversations_v3_transactions import (
    L,
    R,
    lifecycle_owner_import,
    speaker_evidence_import,
    strict,
)

LEAN, ON_DEMAND, WRITTEN_ONLY = (
    experiments.LEAN_BUILDER_PASS_FLAG_KEY,
    experiments.OUTLINE_CONTEXT_ON_DEMAND_FLAG_KEY,
    experiments.TOMBSTONE_CHECK_WRITTEN_ROWS_FLAG_KEY,
)
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def earlier_outline_path(monkeypatch):
    """The outline tests here cover the path ``OMI_V3_OUTLINE_POLICY=off`` keeps as the kill switch."""
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'off')


def switch(monkeypatch, *names):
    monkeypatch.setenv(experiments.ENV, ','.join(names))


# --- the lease claim that also answers the back-off question -------------------------------------------


def test_the_observed_claim_takes_a_free_lease_and_returns_the_document_it_wrote(strict):
    strict.rows[L] = {'open_id': 'c', 'llm_preemptible': True, 'until': NOW - timedelta(seconds=1), 'token': 'gone'}
    token, row, refusal = leases.acquire_observed('synthetic', 'builder', firestore_client=strict)
    assert token and refusal is None
    assert row == strict.rows[L] and row['token'] == token and row['open_id'] == 'c'
    assert 'llm_preemptible' not in row
    # The same lease as the plain claim: a second worker is refused while it is held.
    assert leases.acquire('synthetic', 'builder', firestore_client=strict) is None
    assert leases.acquire_observed('synthetic', 'builder', firestore_client=strict) == (None, strict.rows[L], None)


def test_a_refusing_gate_writes_nothing_and_is_asked_before_the_held_check(strict):
    held = {'token': 'another', 'until': NOW + timedelta(minutes=2), 'v3_backoff_until': NOW + timedelta(minutes=9)}
    strict.rows[L] = dict(held)
    seen = []
    answer = leases.acquire_observed(
        'synthetic', 'builder', gate=lambda row: seen.append(dict(row)) or 'backoff', firestore_client=strict
    )
    assert answer == (None, held, 'backoff')
    assert seen == [held] and strict.rows[L] == held


def test_a_gate_that_lets_the_claim_through_changes_nothing(strict):
    token, row, refusal = leases.acquire_observed(
        'synthetic', 'builder', gate=lambda row: None, firestore_client=strict
    )
    assert token == strict.rows[L]['token'] and refusal is None


def test_backoff_of_is_backoff_state_for_a_document_in_hand(strict, monkeypatch):
    monkeypatch.setattr(store, 'get_firestore_client', lambda: strict)
    for row in (
        {},
        {'v3_backoff_until': NOW, 'v3_blocked_reason': 'target_exists'},
        {'v3_backoff_until': NOW, 'v3_blocked_reason': 'v3_derived_budget'},
        {'v3_backoff_until': NOW, 'v3_blocked_reason': 'v3_derived_budget', 'v3_bounded_pending_attempted': True},
    ):
        strict.rows[L] = row
        assert store.backoff_of(row) == store.backoff_state('synthetic')


# --- renewing the lease by age -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_lease_is_renewed_every_time_without_a_clock_and_by_age_with_one(monkeypatch):
    renewed = []

    async def blocking(pool, fn, *args, **kwargs):
        renewed.append(args)

    monkeypatch.setattr(service, 'run_blocking', blocking)
    tick = [1000.0]
    monkeypatch.setattr(service.time, 'monotonic', lambda: tick[0])
    await service._renew_lease('u', 'builder', 't')
    await service._renew_lease('u', 'builder', 't')
    assert len(renewed) == 2  # the baseline: every call renews

    clock = [tick[0]]
    tick[0] += leases.LEASE_SECONDS / 3 - 1
    await service._renew_lease('u', 'builder', 't', clock)
    assert len(renewed) == 2 and clock == [1000.0]
    tick[0] += 1  # a third of the lease's life: the keeper's own cadence
    await service._renew_lease('u', 'builder', 't', clock)
    assert renewed[-1] == ('u', 'builder', 't') and clock == [tick[0]]
    await service._renew_lease('u', 'builder', 't', clock)
    assert len(renewed) == 3


# --- the pending page read once ------------------------------------------------------------------------


def test_a_pending_page_stands_in_for_the_query_only_when_it_holds_the_same_rows():
    rows = list(range(40))
    complete = store.PendingPage(rows, complete=True)
    assert complete.first(32) == rows[:32] and complete.first(64) == rows
    cut_short = store.PendingPage(rows, complete=False)
    assert cut_short.first(32) == rows[:32]
    assert cut_short.first(41) is None  # the scan stopped at its limit: later rows may exist


def pending_docs(*rows):
    return [
        SimpleNamespace(id=row['id'], update_time=1, to_dict=lambda row=row: dict(row), reference=None) for row in rows
    ]


@pytest.fixture
def scan(strict, monkeypatch):
    page = []
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(store, '_oldest_pending', lambda coll, limit: SimpleNamespace(stream=lambda: page[:limit]))
    transactions = Mock(wraps=store.run_preloaded_transaction_with_contention_retry)
    monkeypatch.setattr(store, 'run_preloaded_transaction_with_contention_retry', transactions)
    return page, transactions


def test_a_page_without_terminal_markers_runs_no_clear_transaction(strict, scan):
    page, transactions = scan
    page.extend(pending_docs(*({'id': f'r{i}', 'recording': True, 'v3_pending': True} for i in range(9))))
    token = leases.acquire('synthetic', 'builder', firestore_client=strict)
    transactions.reset_mock()
    lease_row = {**strict.rows[L], 'v3_bounded_pending_limit': 8}
    limit, pending = store.clear_terminal_pending('synthetic', token, lease_row=lease_row, firestore_client=strict)
    transactions.assert_not_called()
    assert limit == 8 and pending.complete and [doc.id for doc in pending.snapshots] == [f'r{i}' for i in range(9)]
    # The same answer the baseline reaches through its fenced transaction.
    strict.rows[L]['v3_bounded_pending_limit'] = 8
    assert store.clear_terminal_pending('synthetic', token, firestore_client=strict) == limit
    assert transactions.call_count == 1


def test_terminal_markers_are_cleared_as_before_and_leave_the_page(strict, scan):
    page, transactions = scan
    rows = [
        {'id': 'kept', 'recording': True, 'v3_pending': True},
        {'id': 'gone', 'recording': True, 'v3_pending': True, 'discarded': True, '_test_revision': 1},
    ]
    for row in rows:
        strict.rows[(*R[:-1], row['id'])] = dict(row)
    page.extend(pending_docs(*rows))
    token = leases.acquire('synthetic', 'builder', firestore_client=strict)
    limit, pending = store.clear_terminal_pending(
        'synthetic', token, lease_row=dict(strict.rows[L]), firestore_client=strict
    )
    assert limit is None and [doc.id for doc in pending.snapshots] == ['kept']
    assert strict.rows[(*R[:-1], 'gone')]['v3_pending'] is False
    assert strict.rows[(*R[:-1], 'kept')]['v3_pending'] is True


def test_a_lost_lease_still_stops_the_clear_when_there_is_something_to_clear(strict, scan):
    page, _ = scan
    row = {'id': 'gone', 'recording': True, 'v3_pending': True, 'discarded': True}
    strict.rows[(*R[:-1], 'gone')] = dict(row)
    page.extend(pending_docs(row))
    with pytest.raises(store.Conflict, match='lease_lost'):
        store.clear_terminal_pending('synthetic', 'stale-token', lease_row={}, firestore_client=strict)


# --- batched reads return what single reads return -----------------------------------------------------


@pytest.mark.parametrize('batched', [False, True])
def test_source_snapshots_keep_the_asked_order_and_report_missing_documents(strict, batched):
    coll = strict.collection('users').document('synthetic').collection('conversations')
    for cid in ('a', 'c'):
        strict.rows[(*R[:-1], cid)] = {'id': cid}
    found = list(store._source_snapshots(strict, coll, ['c', 'missing', 'a'], batched=batched))
    assert [(cid, snapshot.exists) for cid, snapshot in found] == [('c', True), ('missing', False), ('a', True)]
    assert [snapshot.to_dict() for _, snapshot in found if snapshot.exists] == [{'id': 'c'}, {'id': 'a'}]


@pytest.mark.parametrize('batched', [False, True])
def test_adoptable_gives_the_same_rows_either_way(strict, monkeypatch, batched):
    monkeypatch.setattr(store, 'decode_row', lambda uid, snapshot: snapshot.to_dict())
    base = R[:-1]
    strict.rows[(*base, 'live')] = {'id': 'live', 'v3_derived': True}
    strict.rows[(*base, 'tombstoned')] = {'id': 'tombstoned', 'v3_derived': True}
    strict.rows[(*base, 'deleted')] = {'id': 'deleted', 'v3_derived': True, 'deleted': True}
    strict.rows[(*base, 'a-recording')] = {'id': 'a-recording', 'v3_derived': True, 'recording': True}
    strict.rows[('users', 'synthetic', 'deleted_conversations', 'tombstoned')] = {'deleted': True}
    ids = ['live', 'tombstoned', 'deleted', 'a-recording', 'absent']
    found = store.adoptable('synthetic', ids, batched=batched, firestore_client=strict)
    assert found == {'live': {'id': 'live', 'v3_derived': True}}


# --- the pass wires them in only when the experiment is on ---------------------------------------------


@pytest.fixture
def lean_world(builder, monkeypatch):
    """The shared builder harness plus the calls only the lean pass makes, each recorded."""
    calls = {'renew': 0, 'plain_claim': 0, 'load': [], 'scan': [], 'adoptable': []}
    lease = {'token': 'token', 'until': NOW + timedelta(minutes=4), 'open_id': None}
    # The pinned loader calls below are main's allowlist pass: no settle-older clock (CONVERSATIONS_V3_SETTLE_OLDER_DEFAULT).
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_DEFAULT', 'off')
    monkeypatch.setattr(leases, 'renew', lambda *a: calls.__setitem__('renew', calls['renew'] + 1))
    monkeypatch.setattr(leases, 'acquire', lambda *a, promote_llm=False: calls.__setitem__('plain_claim', 1) or 'token')
    monkeypatch.setattr(leases, 'acquire_observed', lambda uid, key, gate=None: ('token', lease, gate(lease)))
    page = store.PendingPage([], True)
    monkeypatch.setattr(
        store,
        'clear_terminal_pending',
        lambda uid, token, lease_row=None: (
            None if lease_row is None else calls['scan'].append(lease_row) or (None, page)
        ),
    )

    def load(uid, **kwargs):
        calls['load'].append(kwargs)
        return {'r': source()}, {}, []

    monkeypatch.setattr(store, 'load', load)
    monkeypatch.setattr(store, 'adoptable', lambda uid, ids, **kw: calls['adoptable'].append(kw) or {})
    return calls, lease, page


@pytest.mark.asyncio
async def test_the_lean_pass_reuses_its_claim_and_skips_the_renewals(lean_world, builder, monkeypatch):
    calls, lease, page = lean_world
    preference_read = Mock(return_value='')
    monkeypatch.setattr('database.users.get_user_language_preference', preference_read)
    switch(monkeypatch, LEAN)
    assert await service.reconcile('u') == 'committed'
    preference_read.assert_not_called()
    assert calls['plain_claim'] == 0 and calls['scan'] == [lease]
    assert calls['load'] == [
        {
            'unlocked_page': calls['load'][0]['unlocked_page'],
            'batch_gets': True,
            'pending_page': page,
            'lease_state': lease,
            'lease_token': 'token',
            'sibling_reads': calls['load'][0]['sibling_reads'],  # the pass's shared allowance, on or off
        }
    ]
    assert calls['adoptable'] == [{'batched': True}]
    assert calls['renew'] == 0  # a pass of milliseconds never reaches a third of the lease's life
    assert builder[0]  # and it commits as before


@pytest.mark.asyncio
async def test_with_the_experiment_off_the_pass_calls_what_it_always_called(lean_world, builder, monkeypatch):
    calls, _, _ = lean_world
    switch(monkeypatch)
    monkeypatch.setattr(store, 'adoptable', lambda *a: calls['adoptable'].append({}) or {})
    assert await service.reconcile('u') == 'committed'
    assert calls['plain_claim'] == 1 and not calls['scan']
    assert [sorted(kwargs) for kwargs in calls['load']] == [['lease_token', 'sibling_reads', 'unlocked_page']]
    assert calls['adoptable'] == [{}]
    assert calls['renew'] == 2  # before the one stretch and before the commit


@pytest.mark.asyncio
async def test_the_lean_pass_answers_a_parked_and_a_busy_account_as_before(lean_world, monkeypatch):
    calls, lease, _ = lean_world
    switch(monkeypatch, LEAN)
    # Collection can precede this pass by more than the entire backoff interval.
    lease.update(v3_backoff_until=datetime.now(timezone.utc) + timedelta(minutes=5), v3_blocked_reason='target_exists')
    assert await service.reconcile('u') == 'backoff'
    service.drain_processing.assert_awaited_once()  # summaries earlier passes left owed are still served
    assert not calls['load']

    monkeypatch.setattr(leases, 'acquire_observed', lambda uid, key, gate=None: (None, {'token': 'x'}, None))
    assert await service.reconcile('u') == 'busy'
    assert not calls['load']


# --- the outline background on demand ------------------------------------------------------------------


def test_the_lines_key_follows_what_was_said_and_ignores_nothing_it_is_given():
    group = {'fingerprint': 'f1'}
    base = [('system', 'rules'), ('human', 'the lines')]
    key = context.lines_key(group, base, [])
    assert key == context.lines_key({'fingerprint': 'f1'}, list(base), [])
    assert key != context.lines_key({'fingerprint': 'f2'}, base, [])
    assert key != context.lines_key(group, [('system', 'rules'), ('human', 'other lines')], [])
    assert key != context.lines_key(group, base, [('human', 'Preceding conversation: Plan\nYou planned.')])
    # Never the same value as the fingerprint of the same input: the two keys cannot be confused.
    assert key != context.cache_key(group, base)


@pytest.fixture
def outlined(builder, monkeypatch):
    """One finished recording, its stored outlines carried from each pass to the next."""
    committed, prompts = builder
    reads = []
    monkeypatch.setattr(service.context, 'outline_sources', lambda *a: reads.append(1) or ({}, [], []))
    cache = []
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': source()}, {}, list(cache)))

    async def pass_():
        assert await service.reconcile('u') == 'committed'
        cache[:] = committed[-1][5]
        return len(reads), len(prompts)

    return pass_, cache


@pytest.mark.asyncio
async def test_a_stored_outline_is_found_by_its_lines_without_the_background_read(outlined, monkeypatch):
    pass_, cache = outlined
    switch(monkeypatch, ON_DEMAND)
    assert await pass_() == (1, 1)  # nothing stored yet: the background is read and the model asked
    stored = [dict(row) for row in cache]
    assert all(row['lines_key'] and row['fingerprint'] for row in stored)
    assert await pass_() == (1, 1)  # same lines: no read, no model call
    assert cache == stored  # and the stored outline, fingerprint included, is what it was


@pytest.mark.asyncio
async def test_with_the_experiment_off_the_background_is_read_on_every_pass(outlined, monkeypatch):
    pass_, cache = outlined
    switch(monkeypatch)
    assert await pass_() == (1, 1)
    assert not any('lines_key' in row for row in cache)
    assert await pass_() == (2, 1)  # read again; the fingerprint still spares the model call


@pytest.mark.asyncio
async def test_outlines_stored_by_the_old_path_are_matched_by_fingerprint_then_keyed(outlined, monkeypatch):
    pass_, cache = outlined
    switch(monkeypatch)
    await pass_()
    fingerprints = [row['fingerprint'] for row in cache]
    switch(monkeypatch, ON_DEMAND)
    assert await pass_() == (2, 1)  # a stored row has no lines key yet: read the background, match as before
    assert [row['fingerprint'] for row in cache] == fingerprints and all(row['lines_key'] for row in cache)
    assert await pass_() == (2, 1)  # from now on it is found by its lines
    switch(monkeypatch)
    assert await pass_() == (3, 1)  # switched back: the extra key is ignored and the fingerprint still matches
    assert [row['fingerprint'] for row in cache] == fingerprints


@pytest.mark.asyncio
async def test_with_nothing_stored_the_prompt_and_fingerprint_are_the_same_either_way(builder, monkeypatch):
    committed, prompts = builder
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': source()}, {}, []))
    switch(monkeypatch)
    await service.reconcile('u')
    switch(monkeypatch, ON_DEMAND)
    await service.reconcile('u')
    assert prompts[0] == prompts[1]
    old, new = (attempt[5] for attempt in committed)
    assert [row['fingerprint'] for row in old] == [row['fingerprint'] for row in new]


@pytest.mark.asyncio
async def test_changed_lines_miss_the_stored_outline_and_are_asked_about_as_the_baseline_asks(builder, monkeypatch):
    committed, prompts = builder
    reads, said, cache = [], ['speech for a synthetic plan'], []
    monkeypatch.setattr(service.context, 'outline_sources', lambda *a: reads.append(1) or ({}, [], []))

    def load(*a, **kw):
        return {'r': source(transcript_segments=[{'text': said[0], 'start': 0, 'end': 10}])}, {}, list(cache)

    monkeypatch.setattr(store, 'load', load)

    async def pass_():
        assert await service.reconcile('u') == 'committed'
        return [dict(row) for row in committed[-1][5]]

    switch(monkeypatch, ON_DEMAND)
    cache[:] = first = await pass_()
    assert (len(reads), len(prompts)) == (1, 1)
    said[0] = 'speech for a synthetic plan and then for another one'
    changed = await pass_()
    # The stored outline is of other lines: it is not reused, the background is read and the model asked again.
    assert (len(reads), len(prompts)) == (2, 2) and prompts[1] != prompts[0]
    assert {row['lines_key'] for row in changed}.isdisjoint(row['lines_key'] for row in first)
    assert {row['fingerprint'] for row in changed}.isdisjoint(row['fingerprint'] for row in first)
    # The baseline, from the same stored outline and the same changed lines: the same prompt and fingerprint.
    switch(monkeypatch)
    cache[:] = [{k: v for k, v in row.items() if k != 'lines_key'} for row in first]
    baseline = await pass_()
    assert len(prompts) == 3 and prompts[2] == prompts[1]
    assert [row['fingerprint'] for row in baseline] == [row['fingerprint'] for row in changed]


@pytest.mark.asyncio
async def test_a_stretch_not_ready_for_an_outline_reads_no_background_unless_an_old_row_could_match(
    builder, monkeypatch
):
    reads, seen = [], []
    monkeypatch.setattr(service.context, 'outline_sources', lambda *a: reads.append(1) or ({}, [], []))
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': source()}, {}, []))
    real = service._reconcile_outlines

    async def record(uid, key, token, groups, cached, report, **kwargs):
        seen.append((groups, kwargs))
        return await real(uid, key, token, groups, cached, report, **kwargs)

    monkeypatch.setattr(service, '_reconcile_outlines', record)
    switch(monkeypatch)
    await service.reconcile('u')
    (groups, kwargs), old_rows = seen[0], builder[0][0][5]
    assert old_rows and 'lines_key' not in old_rows[0]
    waiting = [{**group, 'outline_ready': False} for group in groups]

    async def outline_of(cached):
        del reads[:]
        outlines, _ = await real('u', 'builder', 'token', waiting, cached, {}, **kwargs)
        return outlines[0][0]['title'], len(reads)

    switch(monkeypatch, ON_DEMAND)
    # A row the old path stored can only be matched by its fingerprint: read the background and match it.
    assert await outline_of(old_rows) == ('A plan', 1)
    # Once every stored row carries a lines key, a stretch no row matches is shown without an outline, unread.
    keyed = [{**row, 'lines_key': 'the key of other lines'} for row in old_rows]
    assert await outline_of(keyed) == ('', 0)
    assert await outline_of([]) == ('', 0)
    switch(monkeypatch)
    assert await outline_of(old_rows) == ('A plan', 1)  # the baseline reads it every time
    assert len(builder[1]) == 1  # and none of this asked the model again


# --- the tombstone lookup ------------------------------------------------------------------------------


def stored_card(strict, title='A plan'):
    """One conversation committed from one recording, and what a later pass loads and plans for it."""
    strict.rows[R] = {'recording': True, 'v3_pending': True}
    token = leases.acquire('synthetic', 'builder', firestore_client=strict)
    row = {
        'id': 'c',
        'status': 'completed',
        'started_at': AT,
        'finished_at': AT,
        'v3_recording_ids': ['r'],
        'transcript_segments': [],
        'structured': {'title': title},
    }
    source_row = {'id': 'r', 'recording': True, '_v3_revision': 1}
    store.commit_projection('synthetic', token, {'r': source_row}, {}, [row], [], firestore_client=strict)
    card = (*R[:-1], 'c')
    existing = {'c': {**strict.rows[card], '_v3_revision': 1}}
    recordings = {'r': {**strict.rows[R], 'id': 'r', '_v3_revision': 1}}
    return token, row, card, existing, recordings


def commit_again(strict, token, recordings, existing, row):
    planned = {**{k: v for k, v in existing['c'].items() if not k.startswith('_')}, **row}
    return store.commit_projection('synthetic', token, recordings, existing, [planned], [], firestore_client=strict)


@pytest.mark.parametrize('written_only', [False, True])
def test_an_unchanged_row_with_a_tombstone_parks_the_baseline_and_is_left_alone_by_the_experiment(
    strict, monkeypatch, written_only
):
    monkeypatch.setenv('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES', 'on')
    switch(monkeypatch, *([WRITTEN_ONLY] if written_only else []))
    token, row, card, existing, recordings = stored_card(strict)
    strict.rows[('users', 'synthetic', 'deleted_conversations', 'c')] = {'deleted': True}
    before = dict(strict.rows[card])
    if written_only:
        assert commit_again(strict, token, recordings, existing, row) == set()
    else:
        with pytest.raises(store.Conflict, match='^target_deleted$'):
            commit_again(strict, token, recordings, existing, row)
    assert strict.rows[card] == before


@pytest.mark.parametrize('written_only', [False, True])
def test_a_tombstoned_row_that_would_change_is_never_written(strict, monkeypatch, written_only):
    monkeypatch.setenv('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES', 'on')
    switch(monkeypatch, *([WRITTEN_ONLY] if written_only else []))
    token, row, card, existing, recordings = stored_card(strict)
    strict.rows[('users', 'synthetic', 'deleted_conversations', 'c')] = {'deleted': True}
    before = dict(strict.rows[card])
    with pytest.raises(store.Conflict, match='^target_deleted$'):
        commit_again(strict, token, recordings, existing, {**row, 'structured': {'title': 'A new plan'}})
    assert strict.rows[card] == before


@pytest.mark.parametrize('written_only', [False, True])
def test_a_new_row_is_always_looked_up(strict, monkeypatch, written_only):
    switch(monkeypatch, *([WRITTEN_ONLY] if written_only else []))
    strict.rows[R] = {'recording': True, 'v3_pending': True}
    strict.rows[('users', 'synthetic', 'deleted_conversations', 'c')] = {'deleted': True}
    token = leases.acquire('synthetic', 'builder', firestore_client=strict)
    row = {
        'id': 'c',
        'status': 'completed',
        'started_at': AT,
        'finished_at': AT,
        'v3_recording_ids': ['r'],
        'transcript_segments': [],
        'structured': {},
    }
    with pytest.raises(store.Conflict, match='^target_deleted$'):
        store.commit_projection(
            'synthetic',
            token,
            {'r': {'id': 'r', 'recording': True, '_v3_revision': 1}},
            {},
            [row],
            [],
            firestore_client=strict,
        )
    assert (*R[:-1], 'c') not in strict.rows


def test_an_unchanged_row_whose_transcript_parts_are_written_is_still_looked_up(strict, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES', 'on')
    monkeypatch.setattr(store, 'multipart_transcript_write_enabled', lambda uid=None: True)
    part = 'a' * 64  # a part id is a digest; the manifest must parse for the part-retirement check
    manifest = {'format': store.transcript_multipart.FORMAT, 'conversation_id': 'c', 'parts': [part], 'tail': 't'}
    staged = {'manifest': manifest, 'writes': {part: b'encoded lines'}}
    monkeypatch.setattr(store.transcript_multipart, 'prepare_write', lambda *a: dict(staged))
    monkeypatch.setattr(
        store, 'estimate_firestore_document_bytes', lambda row, path: 0
    )  # the fixture's path is a tuple
    token, row, card, existing, recordings = stored_card(strict)
    assert strict.rows[card]['transcript_parts_present'] is True
    # A pass's load hands the commit the stored manifest beside the row; part retirement compares against it.
    existing['c'][store.transcript_multipart.PRIOR_FIELD] = strict.rows[card]['transcript_segments']
    strict.rows[('users', 'synthetic', 'deleted_conversations', 'c')] = {'deleted': True}
    before = {path: dict(value) for path, value in strict.rows.items()}
    switch(monkeypatch, WRITTEN_ONLY)
    # The row itself equals what is stored, but the batch would write its part documents again.
    with pytest.raises(store.Conflict, match='^target_deleted$'):
        commit_again(strict, token, recordings, existing, row)
    assert strict.rows == before


def test_without_unchanged_write_skipping_every_planned_row_is_written_and_so_looked_up(strict, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES', 'off')
    switch(monkeypatch, WRITTEN_ONLY)
    token, row, card, existing, recordings = stored_card(strict)
    strict.rows[('users', 'synthetic', 'deleted_conversations', 'c')] = {'deleted': True}
    with pytest.raises(store.Conflict, match='^target_deleted$'):
        commit_again(strict, token, recordings, existing, row)
