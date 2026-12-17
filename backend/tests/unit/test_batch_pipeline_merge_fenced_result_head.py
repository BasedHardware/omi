"""OrderedMerge retires a conversation-fenced result_ready head instead of re-raising forever (#28578).

Unit coverage on the in-memory store. The same scenarios run against Firestore (emulator) and Postgres in
scripts/merge_fenced_result_head_emulator_test.py.
"""

from __future__ import annotations

import logging

import pytest

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from testing.store_fixtures import make_sim
from utils.batch_pipeline import merge as merge_module
from utils.batch_pipeline.contracts import Priority, WorkItem, WorkResult
from utils.batch_pipeline.merge import STALE_HEAD_SWITCH, OrderedMerge
from utils.batch_pipeline.scheduler import Scheduler

NOW = 4_000_000.0
CAPTURE = NOW - 20_000


@pytest.fixture
def h(monkeypatch):
    monkeypatch.setenv(STALE_HEAD_SWITCH, 'false')
    harness = make_sim()
    harness.seed_user('owner')
    yield harness
    harness.close()


def row(h, segment):
    return h.store.run(lambda tx: tx.get('jobs', segment))


def ready_catch_up(h, segments, sources=None):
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
    for segment in segments:
        assert queue.complete(WorkResult(segment, f'gs://synthetic/results/{segment}'), leases[segment].token, NOW)
    return uid


def test_the_head_is_retired_and_the_next_row_commits_in_the_same_call(h, caplog):
    uid = ready_catch_up(h, ['a', 'b'])
    h.customer.delete_conversation(uid, 'conv-a')
    with caplog.at_level(logging.INFO, logger=merge_module.__name__):
        entry = OrderedMerge(h.store).commit_next(uid, NOW + 1)
    assert entry['segment_id'] == 'b'
    assert row(h, 'a')['state'] == 'privacy_blocked' and row(h, 'a')['merge_pending'] is False
    assert 'outcome=fenced_head_revoked' in caplog.text and 'reason=conversation_deleted' in caplog.text


def test_a_failed_revocation_keeps_the_head_and_reports_the_original_fence(h, monkeypatch, caplog):
    uid = ready_catch_up(h, ['a', 'b'])
    h.customer.delete_conversation(uid, 'conv-a')

    def unavailable(segment_id, now):
        raise RuntimeError('store unavailable')

    monkeypatch.setattr(h.store, 'revoke_fenced_merge_head', unavailable)
    with caplog.at_level(logging.WARNING, logger=merge_module.__name__):
        with pytest.raises(BatchPrivacyBlocked) as raised:
            OrderedMerge(h.store).commit_next(uid, NOW + 1)
    assert raised.value.reason.value == 'conversation_deleted'
    assert 'outcome=fenced_head_revoke_retry' in caplog.text
    assert [row(h, s)['state'] for s in 'ab'] == ['result_ready', 'result_ready']


def test_a_store_that_declines_keeps_strict_order(h, monkeypatch):
    uid = ready_catch_up(h, ['a', 'b'])
    h.customer.delete_conversation(uid, 'conv-a')
    calls = []
    monkeypatch.setattr(h.store, 'revoke_fenced_merge_head', lambda segment_id, now: calls.append(segment_id))
    with pytest.raises(BatchPrivacyBlocked):
        OrderedMerge(h.store).commit_next(uid, NOW + 1)
    assert calls == ['a']
    assert row(h, 'b')['state'] == 'result_ready'


def test_an_owner_wide_fence_never_asks_the_store(h, monkeypatch):
    uid = ready_catch_up(h, ['a', 'b'])
    h.customer.delete_account(uid)
    calls = []
    monkeypatch.setattr(h.store, 'revoke_fenced_merge_head', lambda segment_id, now: calls.append(segment_id))
    with pytest.raises(BatchPrivacyBlocked):
        OrderedMerge(h.store).commit_next(uid, NOW + 1)
    assert calls == []


def test_the_store_recheck_covers_the_capture_source_conversation(h):
    uid = ready_catch_up(h, ['a', 'b'], sources={'a': 'conv-src-a'})
    # Its own conversation is live: only the capture source refuses the row.
    assert h.store.revoke_fenced_merge_head('a', NOW + 1) is False
    h.customer.delete_conversation(uid, 'conv-src-a')
    assert h.store.revoke_fenced_merge_head('a', NOW + 1) is True
    assert row(h, 'a')['state'] == 'privacy_blocked' and row(h, 'a')['merge_pending'] is False
