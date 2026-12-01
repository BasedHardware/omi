"""SCA-6157 re-park of released, unauthorized allowance stock."""

import pytest

from database.batch_pipeline_allowance_hold import OWNERS, STATE
from utils.batch_pipeline import allowance_repark
from utils.batch_pipeline.allowance_repark import Reparker, released
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item

NOW = 1_000.0


def rows_of(store):
    def rows(key, state, after, limit):
        found = sorted(
            (job['capture_at'], job['segment_id'])
            for (table, _), job in store.rows.items()
            if table == 'jobs' and job.get('owner_key') == key and job.get('state') == state
        )
        if after is not None:
            found = [entry for entry in found if list(entry) > list(after)]
        return [(segment, [capture, segment], dict(store.rows['jobs', segment])) for capture, segment in found[:limit]]

    return rows


def held_then_released(store, queue, *segments, owner='owner'):
    owners = owner if isinstance(owner, tuple) else (owner,) * len(segments)
    for capture, (segment, who) in enumerate(zip(segments, owners), start=1):
        queue.enqueue(item(segment, owner=who, capture=capture), 0)
    for _ in segments:
        lease = queue.pull(1)[0]
        assert lease.item.segment_id in segments
        assert queue.defer(lease.item.segment_id, lease.token, 2, held_reason='allowance_exhausted')
    for segment in segments:
        assert store.rows['jobs', segment]['state'] == STATE
    for segment in segments:
        store.run(
            lambda tx, segment=segment: Scheduler.release_allowance_in_transaction(tx, tx.get('jobs', segment), 5)
        )
        assert store.rows['jobs', segment]['state'] == 'ready'


@pytest.fixture
def world(monkeypatch):
    monkeypatch.delenv('BATCH_ALLOWANCE_PARK_ENABLED', raising=False)
    store = MemoryStore()
    return store, Scheduler(store)


def test_released_rows_repark_and_new_audio_keeps_its_place(world):
    store, queue = world
    held_then_released(store, queue, 'nov-1', 'nov-2')
    queue.enqueue(item('dec-1', owner='owner', capture=3), 6)
    key = owner_key('owner')
    before = store.rows[OWNERS, key].get('held_count', 0)

    report = Reparker(store, rows_of(store), lambda uid: False, apply=True).owner(key, 'owner', NOW)

    assert (report.candidates, report.reparked, report.skipped) == (2, 2, 0)
    for segment in ('nov-1', 'nov-2'):
        job = store.rows['jobs', segment]
        assert job['state'] == STATE
        assert job['merge_pending'] is False
        assert job['compute_decision']['outcome'] == 'held'
        assert job['allowance_held_at'] == NOW
        assert job['allowance_reparked_at'] == NOW
    assert store.rows[OWNERS, key]['held_count'] == before + 2
    # The owner's new audio is now the head of its FIFO.
    assert [lease.item.segment_id for lease in queue.pull(5)] == ['dec-1']


def test_dry_run_counts_and_writes_nothing(world):
    store, queue = world
    held_then_released(store, queue, 'nov-1')
    snapshot = {address: dict(row) for address, row in store.rows.items()}
    report = Reparker(store, rows_of(store), lambda uid: False, apply=False).owner(owner_key('owner'), 'owner', NOW)
    assert (report.rows_scanned, report.candidates, report.reparked) == (1, 1, 0)
    assert {address: dict(row) for address, row in store.rows.items()} == snapshot


def test_unlimited_owner_is_skipped_whole(world):
    store, queue = world
    held_then_released(store, queue, 'nov-1')
    report = Reparker(store, rows_of(store), lambda uid: True, apply=True).owner(owner_key('owner'), 'owner', NOW)
    assert (report.owners_unlimited, report.rows_scanned, report.reparked) == (1, 0, 0)
    assert store.rows['jobs', 'nov-1']['state'] == 'ready'


def test_authorized_leased_and_never_parked_rows_are_left_alone(world):
    store, queue = world
    held_then_released(store, queue, 'nov-1')
    queue.enqueue(item('fresh', owner='owner', capture=2), 6)
    # A released row that admission already authorized stays on its path.
    store.rows['jobs', 'nov-1']['compute_decision'] = {'outcome': 'allowed'}
    report = Reparker(store, rows_of(store), lambda uid: False, apply=True).owner(owner_key('owner'), 'owner', NOW)
    assert (report.rows_scanned, report.candidates, report.reparked) == (2, 0, 0)
    assert store.rows['jobs', 'nov-1']['state'] == 'ready'
    assert store.rows['jobs', 'fresh']['state'] == 'ready'


def test_replay_is_a_noop(world):
    store, queue = world
    held_then_released(store, queue, 'nov-1')
    key = owner_key('owner')
    first = Reparker(store, rows_of(store), lambda uid: False, apply=True).owner(key, 'owner', NOW)
    held = store.rows[OWNERS, key]['held_count']
    second = Reparker(store, rows_of(store), lambda uid: False, apply=True).owner(key, 'owner', NOW + 1)
    assert first.reparked == 1 and second.candidates == 0
    assert store.rows[OWNERS, key]['held_count'] == held


def test_transaction_rechecks_the_row(world):
    store, queue = world
    held_then_released(store, queue, 'nov-1')
    key = owner_key('owner')
    store.rows['jobs', 'nov-1']['token'] = 'leased-meanwhile'
    assert not store.run(lambda tx: allowance_repark.repark_in_transaction(tx, 'nov-1', key, NOW))
    assert not store.run(lambda tx: allowance_repark.repark_in_transaction(tx, 'nov-1', 'other-owner', NOW))
    assert store.rows['jobs', 'nov-1']['state'] == 'ready'


def test_retry_rows_repark_without_a_queue_splice(world):
    store, queue = world
    held_then_released(store, queue, 'nov-1')
    key = owner_key('owner')
    # A detached retry carrying a release (for example recovered before relinking).
    assert queue.pull(1)[0].item.segment_id == 'nov-1'
    job = store.rows['jobs', 'nov-1']
    job.update(state='retry', token='', lease_until=0.0, compute_decision={'outcome': 'unattempted'})
    assert store.run(lambda tx: allowance_repark.repark_in_transaction(tx, 'nov-1', key, NOW))
    assert store.rows['jobs', 'nov-1']['state'] == STATE


@pytest.mark.parametrize(
    'patch,expected',
    [
        ({}, True),
        ({'allowance_held_at': None}, False),
        ({'compute_decision': {'outcome': 'allowed'}}, False),
        ({'state': 'leased'}, False),
        ({'token': 't'}, False),
        ({'lease_until': NOW + 1}, False),
        ({'result': {'x': 1}}, False),
        ({'stt_route': {'stt_route': 'provider'}}, False),
        ({'merge_pending': False}, False),
    ],
)
def test_released_predicate(patch, expected):
    base = {
        'state': 'ready',
        'allowance_held_at': 3.0,
        'compute_decision': {'outcome': 'unattempted'},
        'merge_pending': True,
    }
    assert released({**base, **patch}, NOW) is expected


def test_cli_refuses_unconfirmed_apply_and_wrong_identity(monkeypatch, capsys):
    from scripts import batch_pipeline_allowance_repark as cli

    monkeypatch.setattr('sys.argv', ['x', '--stage', 'prod', '--apply'])
    with pytest.raises(SystemExit):
        cli.main()
    monkeypatch.setattr('sys.argv', ['x', '--stage', 'prod', '--apply', '--confirm-approved-repark'])
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    with pytest.raises(SystemExit):
        cli.main()
    assert 'wrong identity' in capsys.readouterr().err


def test_page_report_sums_owners(world):
    from scripts import batch_pipeline_allowance_repark as cli

    store, queue = world
    held_then_released(store, queue, 'a-1', 'b-1', 'b-2', owner=('a', 'b', 'b'))
    reparker = Reparker(store, rows_of(store), lambda uid: uid == 'b', apply=True)
    owners = [(owner_key('a'), 'a'), (owner_key('b'), 'b')]
    for concurrency in (1, 2):
        report = cli.run_page(reparker, owners, NOW, concurrency).as_dict()
        assert report['owners'] == 2 and report['owners_unlimited'] == 1
    assert store.rows['jobs', 'a-1']['state'] == STATE
    assert store.rows['jobs', 'b-1']['state'] == 'ready'
