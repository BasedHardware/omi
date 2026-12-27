"""The delayed erasure queue on real Firestore queries and transactions (loopback emulator only)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from database import conversation_batch_purge_jobs as jobs
from database import delayed_purge_queue, legal_holds
from tests.integration.test_conversation_batch_purge_emulator import (
    _late_writes,
    _quick,
    _reconcile,
    _results_left,
    plane,  # noqa: F401 - fixture
)
from utils.conversations import deletion_batch_purge

pytestmark = pytest.mark.integration
NOW = datetime.now(timezone.utc)


@pytest.fixture
def queue(plane, monkeypatch):  # noqa: F811
    monkeypatch.setattr(deletion_batch_purge, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    rows = plane.client.collection(jobs.COLLECTION)

    def add(uid, cid, *, days, **fields):
        ref, row = jobs.post_window_job(plane.client, uid, cid)
        started = NOW - timedelta(days=days)
        row = {key: value for key, value in row.items() if key != 'due_at'}
        ref.set({**row, 'post_window_started_at': started, 'post_window_due_at': started + timedelta(days=1), **fields})
        plane.client.document(f'users/{uid}/{jobs.TOMBSTONES}/{cid}').set({'id': cid})
        return ref.id

    def half_done(uid, cid, batch=(), **options):
        """A leader that stopped before its last pages, with a segment record it still owes."""
        ref = rows.document(add(uid, cid, **options))
        arm = jobs._arm(ref.get().to_dict())
        members = {job: {**jobs._arm(rows.document(job).get().to_dict()), 'conversation_id': 'm'} for job in batch}
        ref.update({'progress': {'ns': 1}, 'progress_arm': arm, 'owner_batch': members, 'last_outcome': 'checkpointed'})
        segment = jobs.segment_ref(plane.client, ref.id, 'batch_pipeline_prod', 's')
        segment.set({'namespace': 'batch_pipeline_prod', 'segment_id': 's'})
        return ref.id

    return SimpleNamespace(add=add, half_done=half_done, rows=rows, uid=plane.uid, plane=plane)


def _left(queue):
    return {row.id for row in queue.rows.stream()}


def test_the_reads_of_a_pass_run_on_the_automatic_indexes_and_leave_the_batch_out(queue):
    names = [queue.add(f'p{n}', 'c', days=20 - n) for n in range(7)]
    queue.rows.document(names[2]).update({'last_outcome': jobs.DISPATCHED, 'owner_batch': {'x': {}}})
    queue.rows.document(names[3]).update({'lease_until': NOW + timedelta(minutes=5)})
    pages, after = [], None
    while page := delayed_purge_queue.oldest_rows(after=after, limit=3):
        pages += [row.id for row in page]
        after = page[-1]
    assert pages == names
    third = queue.rows.document(names[2]).get().get('post_window_started_at')
    [row] = delayed_purge_queue.oldest_rows(start=third, limit=1)
    assert row.id == names[2] and 'owner_batch' not in row.to_dict()
    assert delayed_purge_queue.due_count(NOW) == 7
    assert [row.id for row in delayed_purge_queue.due_rows(NOW, limit=2)] == names[:2]
    assert [row.id for row in delayed_purge_queue.started_rows()] == [names[2]]
    assert [row.id for row in delayed_purge_queue.leased_rows(NOW)] == [names[3]]


def test_the_next_batch_of_an_owner_takes_the_next_jobs(queue, monkeypatch):
    monkeypatch.setattr(jobs, 'OWNER_BATCH', 2)
    names = [queue.add(queue.uid, f'c{n}', days=20 - n) for n in range(6)]
    taken = []
    for leader in (names[0], names[3]):
        generation, _ = jobs.claim_dispatch(leader)
        _, row, token = jobs.begin_run(leader, generation)
        taken.append(set(jobs.owner_batch(leader, token, row, firestore_client=queue.plane.client)))
        jobs.finish_run(leader, generation, token, 'failed')
    assert taken == [set(names[1:3]), set(names[4:6])]


def test_of_two_live_runs_of_an_owner_neither_traverses_and_one_finishes_later(queue):
    first, second = (queue.add(queue.uid, f'c{n}', days=9 - n) for n in range(2))
    generation, _ = jobs.claim_dispatch(first)
    _, _, token = jobs.begin_run(first, generation)
    assert _quick(second, jobs.claim_dispatch(second)[0]) == 'busy'
    assert _left(queue) == {first, second}
    jobs.finish_run(first, generation, token, 'busy')
    queue.rows.document(first).update({'post_window_due_at': NOW - timedelta(days=1)})
    assert _quick(first, jobs.claim_dispatch(first)[0]) == 'purged'


def test_half_done_traversals_of_an_owner_fold_into_the_oldest(queue):
    member = queue.add(queue.uid, 'm', days=9, post_window_due_at=NOW + timedelta(hours=6))
    lead, *others = [queue.half_done(queue.uid, f'lead{n}', days=19 - n, batch=[member]) for n in range(4)]
    generation, _ = jobs.claim_dispatch(lead)
    _, row, token = jobs.begin_run(lead, generation)
    assert set(jobs.owner_batch(lead, token, row, firestore_client=queue.plane.client)) == {member}
    for other in others:
        folded = queue.rows.document(other).get().to_dict()
        assert folded['progress'] == {'ns': 0} and 'owner_batch' not in folded
        assert jobs.segment_records(other, 'batch_pipeline_prod') == []
        assert jobs.delayed_due(folded, NOW)
    assert len(jobs.segment_records(lead, 'batch_pipeline_prod')) == 1  # The one that goes on keeps its own.


def test_a_hold_placed_after_the_batch_was_taken_erases_nothing(queue, monkeypatch):
    cids = ['a', 'b', 'c']
    names = {queue.add(queue.uid, cid, days=9) for cid in cids}
    _late_writes(queue.plane, cids, others=[])
    take = jobs.owner_batch

    def take_then_hold(*args, **options):
        batch = take(*args, **options)
        assert len(batch) == 2
        legal_holds.place_legal_hold(queue.uid, issuer='admin')
        return batch

    monkeypatch.setattr(jobs, 'owner_batch', take_then_hold)
    [(leader, generation)] = _reconcile(monkeypatch)
    assert _quick(leader, generation) == 'held'
    assert [_results_left(queue.plane, cid) for cid in cids] == [1, 1, 1]
    assert _left(queue) == names


def test_a_living_conversation_keeps_its_rows_when_its_owners_batch_runs(queue, monkeypatch):
    queue.add(queue.uid, 'gone', days=9)
    queue.add(queue.uid, 'alive', days=8)
    queue.plane.client.document(f'users/{queue.uid}/{jobs.TOMBSTONES}/alive').delete()
    _late_writes(queue.plane, ['gone', 'alive'], others=['kept'])
    [(leader, generation)] = _reconcile(monkeypatch)
    assert _quick(leader, generation) == 'purged'
    assert [_results_left(queue.plane, cid) for cid in ('gone', 'alive')] == [0, 1]


def test_a_leader_without_its_tombstone_hands_its_batch_back(queue):
    member = queue.add(queue.uid, 'm', days=9, post_window_due_at=NOW + timedelta(hours=6))
    lead = queue.half_done(queue.uid, 'lead', days=29, batch=[member])
    queue.plane.client.document(f'users/{queue.uid}/{jobs.TOMBSTONES}/lead').delete()
    assert _quick(lead, jobs.claim_dispatch(lead)[0]) == 'no_tombstone'
    assert _left(queue) == {member}
    assert jobs.delayed_due(queue.rows.document(member).get().to_dict(), datetime.now(timezone.utc))
