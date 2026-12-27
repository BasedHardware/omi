"""A listed owner's locked-closure save of 16 batches: stopped halfway, resumed, and never waited for.

The save is one transaction per batch, so it can stop with some batches stored. The real commit runs here against the
strict in-memory Firestore; tests/integration/test_conversations_v3_locked_save_interrupted_firestore.py runs the same
stops through the whole builder on the emulator.
"""

import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml

from database import conversations_v3 as store, conversations_v3_leases as leases
from routers import conversations as routes
from tests.unit.test_conversations_v3_claim_growth import T0, UID, path, strict  # noqa: F401
from tests.unit.test_conversations_v3_derived_budget import derived, lease_doc, plain_rows  # noqa: F401
from utils.conversations.v3 import Conflict, policy, service, summary
from utils.executors import db_executor, run_blocking

RUNTIME_ENV = Path(__file__).parents[2] / 'deploy/runtime_env.yaml'
CAP = 16
PER_BATCH = 3  # BATCH_MAX_WRITES 5 less the recording's and the lease's writes
NEW = [f'c{i:02d}' for i in range(CAP * PER_BATCH)]


class Stopped(Exception):
    pass


@pytest.fixture
def closure(strict, monkeypatch):
    """One waiting recording with three locked conversations, and new ones that fill every batch the limit allows."""
    monkeypatch.setattr(store, 'BATCH_MAX_WRITES', PER_BATCH + 2)
    monkeypatch.setattr(store, 'DERIVED_LIMIT', 2)  # the closure is past the ordinary bound, so the batch limit applies
    monkeypatch.setattr(store, 'LOCKED_DERIVED_ALLOWANCE', 200)
    monkeypatch.setattr(store, 'LOCKED_MAX_BATCHES', CAP)
    monkeypatch.setenv('CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS', '*')
    locked = [derived(f'l{i}', T0, 10, ['r']) for i in range(3)]
    strict.rows[path('r')] = {
        'id': 'r',
        'recording': True,
        'v3_pending': True,
        'status': 'completed',
        'claims': [
            {'conversation_id': row['id'], 'start': row['started_at'], 'end': row['finished_at']} for row in locked
        ],
    }
    strict.rows.update((path(row['id']), row) for row in locked)
    return strict


def save(strict, before_batch=None):
    """Plan the same closure from what is stored now and save it. ``before_batch(n)`` runs before batch n + 1."""
    token, stored, real = leases.acquire(UID, 'builder', firestore_client=strict), [1], leases.renew

    def renew(*args, **kwargs):
        if before_batch:
            before_batch(stored[0])
        stored[0] += 1
        return real(*args, **kwargs)

    conversations = {p[3]: row for p, row in strict.rows.items() if len(p) == 4 and p[2] == 'conversations'}
    loaded = {cid: {**row, '_v3_revision': 1} for cid, row in conversations.items()}
    rows = [
        {'id': cid, 'status': 'completed', 'started_at': T0, 'finished_at': T0, 'v3_recording_ids': ['r']}
        for cid in NEW
    ]
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(leases, 'renew', renew)
        try:
            store.commit_projection(
                UID, token, {'r': loaded.pop('r')}, loaded, rows, [], key='builder', firestore_client=strict
            )
        finally:
            leases.release(UID, 'builder', token, firestore_client=strict)
    return stored[0]


def stop_after(batches):
    def before_batch(stored):
        if stored == batches:
            raise Stopped

    return before_batch


def placed(strict):
    """The new conversations stored so far, after checking the recording names each of them exactly once."""
    stored = sorted(p[3] for p in strict.rows if p[2] == 'conversations' and p[3].startswith('c'))
    claims = [claim['conversation_id'] for claim in strict.rows[path('r')]['claims']]
    assert sorted(claims) == sorted([*stored, 'l0', 'l1', 'l2'])
    return stored


def test_a_save_that_stops_after_batch_eight_stores_whole_conversations_and_the_next_one_finishes(closure):
    with pytest.raises(Stopped):
        save(closure, stop_after(8))
    assert placed(closure) == NEW[: 8 * PER_BATCH]  # eight whole batches, each conversation claimed with its row
    assert closure.rows[path('r')]['v3_pending'] is True
    halfway = {cid: dict(closure.rows[path(cid)]) for cid in placed(closure)}
    assert save(closure) == CAP
    assert placed(closure) == NEW  # none lost, none twice
    assert closure.rows[path('r')]['v3_pending'] is False
    for cid, row in halfway.items():  # what was shown in between did not change
        # The planner carries these creation stamps over (**existing); the bare rows planned here do not.
        row.pop('terminal_family_at')
        row.pop('has_photos')
        assert row == closure.rows[path(cid)]


def test_a_lease_that_ran_out_stops_the_save_between_batches(closure):
    def taken_over(stored):
        if stored == 8:
            lease_doc(closure)['token'] = 'another pass'

    with pytest.raises(Conflict, match='lease_lost'):
        save(closure, taken_over)
    assert placed(closure) == NEW[: 8 * PER_BATCH]
    assert closure.rows[path('r')]['v3_pending'] is True
    lease_doc(closure).update(token=None, until=None)
    save(closure)
    assert placed(closure) == NEW and closure.rows[path('r')]['v3_pending'] is False


def test_lowering_the_limit_halfway_writes_nothing_and_raising_it_again_finishes(closure, monkeypatch):
    with pytest.raises(Stopped):
        save(closure, stop_after(8))
    documents = lambda: {p: row for p, row in closure.rows.items() if 'conversation_v3_leases' not in p}
    halfway = documents()
    monkeypatch.setattr(store, 'LOCKED_MAX_BATCHES', 6)
    with pytest.raises(store.LockedBatchCap):  # the builder parks on it, as it does today
        save(closure)
    assert documents() == halfway
    monkeypatch.setattr(store, 'LOCKED_MAX_BATCHES', CAP)
    save(closure)
    assert placed(closure) == NEW and closure.rows[path('r')]['v3_pending'] is False


@pytest.mark.asyncio
async def test_opening_a_conversation_does_not_wait_for_a_long_save(closure, monkeypatch):
    """The summary stream gives the builder eight seconds, then answers from what is stored; the save goes on."""
    row = {'id': 'l0', 'v3_derived': True, 'v3_unlocked': True, 'status': 'completed', 'home_hidden': True}
    assert policy.needs_open_reconcile(row, promote_llm=True)
    halfway, answered, outcome, allowed = threading.Event(), threading.Event(), asyncio.Event(), []

    def long_save():
        def before_batch(stored):
            if stored == 8:
                halfway.set()
                assert answered.wait(10), 'the person was still waiting for the save'

        return save(closure, before_batch)

    async def reconcile(uid, **kwargs):
        assert kwargs['on_open'] and kwargs['conversation_id'] == 'l0'
        assert await run_blocking(db_executor, long_save) == CAP
        outcome.set()
        return 'committed'

    real_wait = asyncio.wait_for

    async def wait_for(work, timeout):
        allowed.append(timeout)
        assert await asyncio.to_thread(halfway.wait, 10)
        return await real_wait(work, timeout=0.5)  # ends for certain: batch nine waits for the answer

    with monkeypatch.context() as patched:
        patched.setattr(routes, '_get_valid_conversation_by_id', lambda *a: dict(row))
        patched.setattr(routes, 'require_generated_compute', lambda *a: None)
        patched.setattr(routes.media_disclosure, 'read_card', lambda *a, **kw: routes.media_disclosure.CardRead(row))
        patched.setattr(routes.v3_first_open, 'note', lambda *a: None)
        patched.setattr(summary, 'prepare', AsyncMock(return_value=None))
        patched.setattr(service, 'reconcile', reconcile)
        patched.setattr(routes.asyncio, 'wait_for', wait_for)
        response = await routes.conversation_summary_stream(
            'l0', UID, request=SimpleNamespace(headers={'X-Omi-Recording-Detail': '1'})
        )
    assert response.status_code == 200 and allowed == [8]
    assert placed(closure) == NEW[: 8 * PER_BATCH]  # answered with half the save still to come
    answered.set()
    await real_wait(outcome.wait(), timeout=10)
    assert placed(closure) == NEW and closure.rows[path('r')]['v3_pending'] is False


def test_the_production_limits_keep_one_accounts_worst_day_under_ten_million_reads():
    """Every attempt of the day loads all it may, fills all its batches, and every batch runs three times."""
    services = yaml.safe_load(RUNTIME_ENV.read_text())['environments']['prod']['cloud_run']['services'].values()
    limits = {
        tuple(
            int(service['env'][f'CONVERSATIONS_V3_LOCKED_{name}']['value'])
            for name in ('MAX_BATCHES', 'DAILY_PASSES', 'DERIVED_ALLOWANCE')
        )
        for service in services
        if 'CONVERSATIONS_V3_LOCKED_MAX_BATCHES' in service['env']
    }
    ((batches, attempts, allowance),) = limits  # the same on every service that loads a closure
    slots = batches * (store.BATCH_MAX_WRITES - 1)  # the rows a save can store: each batch also writes the lease
    rows = min(slots, store.DERIVED_LIMIT + allowance)
    load = store.LOCKED_FETCH_FACTOR * rows + 1 + store.SOURCE_LIMIT
    # A batch reads the lease, the deletion marker and the whole closure again, then looks its own rows up among the
    # deleted conversations and, when new, among the stored ones. After the batch its rows and sources are read back.
    commit = batches * (2 + rows + store.SOURCE_LIMIT) + 2 * slots
    readback = slots + batches * store.SOURCE_LIMIT
    assert attempts * (load + store.LOCKED_BATCH_EXECUTIONS * commit + readback) < 10_000_000
