# LIFECYCLE: permanent
"""A conversation-fenced result_ready merge head is retired instead of holding the owner's catch-up log (#28578).

The ordered merge commits an owner's results from the head. A catch-up row whose result was ready and
whose conversation was then deleted refused every commit, and nothing ended a result_ready row, so
each later catch-up row stayed merge_pending behind it (prod 2026-12-14: one 5-day-old head held
2,117 ready rows). These proofs run the production Scheduler, OrderedMerge and Store transaction
(real queries, real privacy fence) on every store backend; only audio and results are synthetic.
Require OMI_REQUIRE_STORE_BACKENDS=sim,emulator,postgres for a full proof.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault('OMI_ENV_STAGE', 'offline')
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

pytest_plugins = ['tests.conftest']

import pytest

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from testing.store_fixtures import store_backend  # noqa: F401
from utils.batch_pipeline.contracts import Priority, WorkItem, WorkResult
from utils.batch_pipeline.merge import FENCED_HEAD_REVOKES_PER_CALL, STALE_HEAD_SWITCH, OrderedMerge
from utils.batch_pipeline.scheduler import Scheduler

pytestmark = pytest.mark.integration
NOW = 4_000_000.0
# Captured well before admission, so every row is catch-up class (fresh_capture False).
CAPTURE = NOW - 20_000


@pytest.fixture
def h(store_backend, monkeypatch):  # noqa: F811
    # Keep heads where the scenario put them; stale-retry promotion has its own proof.
    monkeypatch.setenv(STALE_HEAD_SWITCH, 'false')
    store_backend.seed_user('owner')
    return store_backend


def row(h, segment):
    return h.store.run(lambda tx: tx.get('jobs', segment))


def result(h, segment):
    return h.store.run(lambda tx: tx.get('results', segment))


def ready_catch_up(h, segments, sources=None):
    """Admit, lease and complete each segment: result_ready, merge_pending, catch-up class.

    ``sources`` maps a segment to the capture-source conversation its audio came from."""
    uid = h.uid('owner')
    queue = Scheduler(h.store)
    for index, segment in enumerate(segments):
        h.customer.add_conversation(uid, f'conv-{segment}')
        source = (sources or {}).get(segment)
        if source:
            h.customer.add_conversation(uid, source)
        item = WorkItem(
            segment,
            uid,
            CAPTURE + index * 100,
            f'sim://audio/{segment}',
            10.0,
            Priority.FRESH,
            conversation_id=f'conv-{segment}',
            privacy_generation=0,
            capture_source_conversation_id=source,
        )
        assert queue.enqueue(item, NOW - 50)
    leases: dict = {}
    for _ in range(len(segments) + 2):
        leases.update({lease.item.segment_id: lease for lease in queue.pull(NOW, len(segments))})
    assert set(leases) == set(segments)
    for segment in segments:
        assert queue.complete(WorkResult(segment, f'gs://synthetic/results/{segment}'), leases[segment].token, NOW)
    for segment in segments:
        job = row(h, segment)
        assert job['state'] == 'result_ready' and job['merge_pending'] is True and job['fresh_capture'] is False


def drain(merge, uid, now):
    committed = []
    while entry := merge.commit_next(uid, now):
        committed.append(entry['segment_id'])
    return committed


def test_a_deleted_conversation_head_is_retired_and_the_rows_behind_it_commit(h):
    ready_catch_up(h, ['a', 'b', 'c'])
    uid = h.uid('owner')
    h.customer.delete_conversation(uid, 'conv-a')
    merge = OrderedMerge(h.store)

    assert drain(merge, uid, NOW + 1) == ['b', 'c']
    retired = row(h, 'a')
    assert retired['state'] == 'privacy_blocked' and retired['merge_pending'] is False
    assert retired['privacy_blocked_at'] == NOW + 1
    # Revoke-only: the fenced result is never published, and the row keeps its identity.
    assert result(h, 'a') == {}
    assert retired['conversation_id'] == 'conv-a' and retired['result']['result_uri'] == 'gs://synthetic/results/a'
    assert [result(h, s)['log_sequence'] for s in ('b', 'c')] == [1, 2]
    # Nothing is left to hold the owner.
    assert merge.commit_next(uid, NOW + 2) is None


def test_a_fenced_row_in_the_middle_is_retired_when_it_becomes_the_head(h):
    ready_catch_up(h, ['a', 'b', 'c'])
    uid = h.uid('owner')
    h.customer.delete_conversation(uid, 'conv-b')
    merge = OrderedMerge(h.store)

    assert drain(merge, uid, NOW + 1) == ['a', 'c']
    assert row(h, 'b')['state'] == 'privacy_blocked' and result(h, 'b') == {}
    assert result(h, 'c')['previous_segment_id'] == 'a'


def test_a_head_refused_only_through_its_capture_source_is_retired(h):
    ready_catch_up(h, ['a', 'b'], sources={'a': 'conv-src-a'})
    uid = h.uid('owner')
    h.customer.delete_conversation(uid, 'conv-src-a')
    assert row(h, 'a')['capture_source_conversation_id'] == 'conv-src-a'
    merge = OrderedMerge(h.store)
    if h.name != 'emulator':
        # Only Firestore's commit fence reads the capture source, so only there does the drain itself
        # meet the fence; elsewhere prove the recheck directly. Every backend rechecks the same pair.
        assert h.store.revoke_fenced_merge_head('a', NOW + 1) is True

    assert drain(merge, uid, NOW + 1) == ['b']
    retired = row(h, 'a')
    assert retired['state'] == 'privacy_blocked' and retired['merge_pending'] is False
    assert result(h, 'a') == {}


def test_an_owner_wide_fence_keeps_the_head_and_strict_order(h):
    ready_catch_up(h, ['a', 'b'])
    uid = h.uid('owner')
    h.customer.delete_account(uid)
    merge = OrderedMerge(h.store)

    with pytest.raises(BatchPrivacyBlocked):
        merge.commit_next(uid, NOW + 1)
    for segment in ('a', 'b'):
        job = row(h, segment)
        assert job['state'] == 'result_ready' and job['merge_pending'] is True
        assert result(h, segment) == {}


def test_a_run_of_fenced_heads_is_bounded_per_call_and_finishes_on_the_next(h):
    fenced = [f'f{index:02d}' for index in range(FENCED_HEAD_REVOKES_PER_CALL + 2)]
    ready_catch_up(h, [*fenced, 'z'])
    uid = h.uid('owner')
    for segment in fenced:
        h.customer.delete_conversation(uid, f'conv-{segment}')
    merge = OrderedMerge(h.store)

    # One call retires at most FENCED_HEAD_REVOKES_PER_CALL heads, then reports the fence as before.
    with pytest.raises(BatchPrivacyBlocked):
        merge.commit_next(uid, NOW + 1)
    states = [row(h, segment)['state'] for segment in fenced]
    assert states.count('privacy_blocked') == FENCED_HEAD_REVOKES_PER_CALL
    # The next drain (a held re-offer or the next ready wake) finishes the run and commits the live row.
    assert drain(merge, uid, NOW + 2) == ['z']
    assert all(row(h, segment)['state'] == 'privacy_blocked' for segment in fenced)
