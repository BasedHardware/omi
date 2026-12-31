"""Exercise the sweeper's actual ordered proof with synthetic versioned GCS objects."""

from threading import Event, current_thread
from types import SimpleNamespace

from google.api_core.exceptions import PreconditionFailed
import pytest

from tests.unit.test_record_seal_repair import PATH, source
from tests.unit.test_record_seal_sweeper import proof
from utils.batch_pipeline import live, record_seal_repair as repair, record_seal_sweeper as sweeper


@pytest.fixture
def media(source, proof, monkeypatch):
    source[1].rows[PATH]['record_upload_sessions'] = {'token': {'pod': 'old', 'process_started_at': 900}}
    chunks = [
        dict(
            path=f'chunks/synthetic/record/{i}.batch.bin',
            generation=i + 1,
            metageneration=7,
            size=8000,
            timestamp=100 + i / 4,
            metadata={},
            source_metadata_reuse=True,
        )
        for i in range(8)
    ]
    monkeypatch.setattr(live, 'private_cloud_sync_bucket', 'synthetic')
    monkeypatch.setattr(repair, 'list_audio_chunks', lambda *a, **kw: chunks)
    monkeypatch.setattr(repair, 'retained_record_units', live.retained_record_units)
    calls, paths = [], []

    def blob(path, generation):
        paths.append(path)
        i = generation - 1
        assert path == f'chunks/synthetic/record/{i}.batch.bin'

        def download(*, if_generation_match, if_metageneration_match, timeout, retry):
            assert if_generation_match == generation and if_metageneration_match == 7
            assert retry is None and timeout > 0
            calls.append(i)
            media.timeouts[i] = timeout
            media.before_return(i)
            return bytes([i, 0]) * 4000

        return SimpleNamespace(download_as_bytes=download)

    storage = SimpleNamespace(bucket=lambda name: SimpleNamespace(blob=blob))
    media = SimpleNamespace(chunks=chunks, storage=storage, calls=calls, paths=paths, before_return=lambda i: None)
    media.timeouts = {}
    media.run = lambda **kw: sweeper.sweep(
        source[0], storage, source[2], inventory=proof, discover=lambda *_: ['pending'], **kw
    )
    return media


def test_sweep_overlaps_gets_but_preserves_serial_proof_and_single_tail_read(media, source, proof, monkeypatch):
    serial = repair.plan_seals(source[0], ['pending'], media.storage, source[2], producer_proof=proof())
    assert serial['entries'][0]['disposition'] == 'eligible'
    assert media.calls == [7, *range(7)]
    media.calls.clear()
    second = Event()

    def out_of_order(i):
        if i == 0:
            assert second.wait(1)
            assert max(set(media.calls) - {7}) < 4
        if i == 1:
            second.set()

    media.before_return = out_of_order
    plans = []
    original = repair.apply_seals

    def apply(store, plan, *args, **kwargs):
        plans.append(plan)
        return original(store, plan, *args, **kwargs)

    monkeypatch.setattr(repair, 'apply_seals', apply)
    report = media.run()
    assert report['dispositions'] == {'sealed': 1}
    assert (report['plan_chunks'], report['plan_bytes']) == (8, 64000)
    assert plans == [serial]
    assert media.calls[0] == 7 and sorted(media.calls) == list(range(8))


@pytest.mark.parametrize('remaining, expected', [(150, 60), (23, 23)])
def test_prefetch_keeps_serial_get_timeout_within_sweep_deadline(media, remaining, expected):
    budget = sweeper.SweepBudget(remaining, clock=lambda: 0.0)
    assert media.run(budget=budget)['outcome'] == 'ok'
    assert media.timeouts[7] == 60  # Serial tail precheck.
    assert all(media.timeouts[i] == expected for i in range(7))
    assert budget.timeout() == 10  # Other sweep RPCs keep their original ceiling.


def test_prefetched_version_race_aborts_before_any_write(media, source):
    def race(i):
        if i == 2:
            raise PreconditionFailed('changed')

    media.before_return = race
    assert media.run()['outcome'] == 'read_error'
    assert media.calls.count(2) == 1
    assert not any(tx.updates for tx in source[1].transactions)


def test_no_out_of_scope_prefetch(media, source):
    media.chunks[2]['path'] = 'chunks/other/record/2.batch.bin'
    assert media.run()['dispositions'] == {'proof_refused': 1}
    assert media.chunks[2]['path'] not in media.paths
    assert not any(tx.updates for tx in source[1].transactions)


def test_deadline_during_download_stops_the_window_without_writes(media, source):
    now = [0.0]

    def expire(i):
        if i == 0:
            now[0] = 150.0

    media.before_return = expire
    report = media.run(budget=sweeper.SweepBudget(150, clock=lambda: now[0]))
    assert report['outcome'] == 'budget_exhausted'
    assert report['plan_chunks'] >= 1
    assert set(media.calls) <= {7, 0, 1, 2, 3}
    assert not any(tx.updates for tx in source[1].transactions)


@pytest.mark.parametrize('change', [dict(size=13 * 1024 * 1024), dict(source_metadata_reuse=False)])
def test_non_prefetchable_objects_stay_serial(media, change):
    for chunk in media.chunks:
        chunk.update(change)
    threads = []
    media.before_return = lambda i: threads.append(current_thread())
    assert media.run()['outcome'] == 'ok'
    assert threads == [current_thread()] * 8
