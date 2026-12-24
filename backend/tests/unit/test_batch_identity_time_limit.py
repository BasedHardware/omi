"""The real batch resolver on a fake clock: what is kept when its time limit runs out, and what never is."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
import threading
import time
from types import SimpleNamespace

from google.api_core.exceptions import DeadlineExceeded, InternalServerError, ResourceExhausted, ServiceUnavailable
import httpx
import numpy as np
import pytest
import requests

from tests.unit.test_batch_final_pass import lane, UID  # noqa: F401
from tests.unit.test_batch_identity_evidence import original  # noqa: F401
from database import batch_final_pass as references
from database.batch_final_pass import ReferenceUnavailable
from utils.batch_pipeline import artifact_reads, voice_centroids
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
from utils.batch_pipeline.projection_segments import projection_segments
from utils.conversations import batch_identity_evidence as evidence, final_pass_batch as batch
from utils.conversations import speaker_resolution as stage
from utils.conversations.unit_fanout import fan_out
from utils.executors import (
    MonitoredThreadPoolExecutor,
    batch_identity_lookup_executor,
    batch_identity_revalidation_executor,
)
from utils.stt import conversation_speakers

LIMIT = 45.0
THREADS = evidence.REVALIDATION_WORKERS + 1  # The shared pool and the calling thread.


class World:
    """``units`` staged units on a fake clock. Parallel checks advance it once per full round, so a serial loop
    where a parallel one is expected never fills a round and fails the test."""

    def __init__(self, lane, monkeypatch, units):
        self.lane, self.now = lane, 0.0
        self.check_s, self.decode_s, self.embed_s, self.upload_s, self.prints_s = 0.2, 0.5, 0.05, 0.3, 0.2
        self.lookups, self.passes, self.uploads, self.fence_timeouts = Counter(), [], [], []
        self.on_upload = self.on_prints = self.on_fetch = self.before_check = lambda *_: None
        self.fences = {'R': {'claims': [{'conversation_id': 'conversation', 'start': 0, 'end': 99999}]}}
        self._round, self._left, self._waiting, self._number = threading.Condition(), 0, 0, 0
        self.serial, self.round_s = False, None  # ``round_s``: a parallel round on a busy pool.
        first = lane.items['unit-a']
        names = [f'unit-{i:03}' for i in range(units)]
        lane.items.clear()
        lane.items.update(
            (name, replace(first, segment_id=name, capture_at=1000.0 + i * 8, audio_uri=f'gs://fake/{name}#1'))
            for i, name in enumerate(names)
        )
        lane.audio.update((name, b'\x01\x00' * (8 * 16000)) for name in names)
        lane.conversation.transcript_segments = [
            s for item in lane.items.values() for s in projection_segments(item, lane.binding, lane.payload)
        ]
        lane.conversation.v3_recording_ids = ['R']
        monkeypatch.setenv('BATCH_FINAL_PASS_V3_SOURCES_ENABLED', 'true')
        clock = SimpleNamespace(monotonic=lambda: self.now, time=time.time, sleep=time.sleep)
        for module in (evidence, batch, stage, artifact_reads, voice_centroids, conversation_speakers):
            monkeypatch.setattr(module, 'time', clock)
        read, check_all, fetch = batch.load_reference, evidence.check_all, lane.artifacts.fetch_audio
        prints, fan = stage.load_voiceprints_for_resolution, batch.fan_out

        def load_reference(store, uid, unit, cid, *, read_budget, source_ids):
            assert source_ids == ('R',)
            if self.lookups[unit]:
                self.before_check(unit)
            self.lookups[unit] += 1
            self._spend_round(read_budget)
            read_budget.timeout(10)
            return read(store, uid, unit, cid)

        def expect_round(executor, read, items, *, stop):
            self._left = len(items)

            def ends(future):
                if not stop(future):
                    return False
                self._end_round(0)  # Nobody else will join the round the others wait in.
                return True

            return fan(executor, read, items, stop=ends)

        def checked(checks, waited=None):
            began, passed = self.now, None
            try:
                passed = check_all(checks, waited)
                return passed
            finally:
                self.passes.append((len(checks), round(self.now - began, 3), passed))

        def fences(uid, ids, *, timeout):
            self.fence_timeouts.append((self.now, timeout))
            return {rid: self.fences[rid] for rid in ids if rid in self.fences}

        def fetch_audio(item, *, read_budget):
            self.now += min(self.decode_s, read_budget.timeout(60))
            read_budget.timeout(60)
            self.on_fetch(item)
            return fetch(item, read_budget=read_budget)

        def embed(clip, *_args, timeout, **_kwargs):
            self.now += min(self.embed_s, timeout)
            if self.embed_s >= timeout:
                raise httpx.ReadTimeout('synthetic')
            return np.eye(1, 256)[0]

        def load_prints(*args, **kwargs):
            self.now += self.prints_s
            self.on_prints()
            return prints(*args, **kwargs)

        def upload(*_args):
            self.now += self.upload_s
            self.uploads.append(self.now)
            self.on_upload()

        monkeypatch.setattr(batch, 'load_reference', load_reference)
        monkeypatch.setattr(batch, 'fan_out', expect_round)
        monkeypatch.setattr(evidence, 'fan_out', expect_round)
        monkeypatch.setattr(batch, 'source_recording_fences', fences)
        monkeypatch.setattr(evidence, 'check_all', checked)
        monkeypatch.setattr(lane.artifacts, 'fetch_audio', fetch_audio)
        monkeypatch.setattr(stage, 'extract_embedding_from_bytes', embed)
        monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', load_prints)
        monkeypatch.setattr(stage, 'upload_speaker_embedding_cache', upload)

    def _spend_round(self, read_budget):
        with self._round:
            alone = self._left <= 1
            seconds = min(
                self.check_s if alone or self.round_s is None else self.round_s, read_budget.deadline - self.now
            )
            if alone:
                self._left = 0
                self.now += max(0, seconds)
                return
            number, self._waiting = self._number, self._waiting + 1
            if self._waiting == min(THREADS, self._left):
                self.now += max(0, seconds)
                self._end_round(self._left - self._waiting)
            elif not self._round.wait_for(lambda: self._number != number, timeout=10):
                self.serial = True

    def _end_round(self, left):
        with self._round:
            self._left, self._waiting, self._number = left, 0, self._number + 1
            self._round.notify_all()

    def resolve(self):
        conversation = self.lane.conversation
        assert stage.resolve_speakers_for_processing(UID, conversation)
        assert not self.serial, 'reads were not parallel'
        self.labelled = [s for s in conversation.transcript_segments if s.is_user]
        self.exit = conversation.owner_recognition_diagnostics['current_resolver']
        return conversation


@pytest.fixture
def world(original, monkeypatch):  # noqa: F811
    return lambda units: World(original[0], monkeypatch, units)


def assert_nothing_saved(run):
    assert run.lane.conversation.speaker_resolution.status == 'unavailable'
    assert not run.labelled
    assert all(s.speaker_word_seconds is None for s in run.lane.conversation.transcript_segments)


def test_lookups_run_in_parallel_and_still_check_every_unit(world):
    run = world(101)
    run.check_s, run.decode_s = 0.45, 0.05  # One after another, the lookups alone would need the whole 45 s.
    run.resolve()
    assert set(run.lookups) == set(run.lane.items)
    # The first on its own, then 100 in rounds of nine.
    assert THREADS == 9 and run.exit['reference_read_s'] == pytest.approx(0.45 * (1 + 12))
    assert run.labelled and run.now <= LIMIT


def test_lookups_that_filled_the_whole_limit_leave_room_to_finish(world):
    """Production, 2026-12-13: 203 lookups took 44.8 s of a 45.1 s run, and no audio was opened."""
    run = world(203)
    run.check_s = 44.8 / 203
    run.resolve()
    assert len(run.lookups) == 203
    assert run.exit['reference_read_s'] == pytest.approx(run.check_s * (1 + 23), abs=0.01)  # 5.3 s
    assert len(run.labelled) > 30 and run.passes[-1][2] is True and run.now <= LIMIT


def test_time_running_out_during_lookups_saves_nothing(world):
    run = world(30)
    run.check_s = 12.0
    run.resolve()
    assert run.exit['stop_stage'] == 'reference_read_s' and run.exit['stop_reason'] == 'read_budget'
    assert_nothing_saved(run)
    assert not run.uploads and not run.passes


def test_time_running_out_during_decoding_saves_the_units_that_pass_the_check(world):
    run = world(80)
    run.decode_s = 1.0
    run.resolve()
    assert run.exit['stop_reason'] == 'read_budget'
    decoded = run.passes[0][0]
    assert 20 < decoded < 80 and len(run.labelled) == decoded
    # One whole pass before the cache upload and one before publication.
    assert [(count, passed) for count, _, passed in run.passes] == [(decoded, True)] * 2
    assert len(run.uploads) == 1 and run.now <= LIMIT


def test_an_embedding_request_cut_off_by_the_limit_keeps_the_earlier_units(world):
    run = world(40)
    work = []

    def slow_tail(unit):
        # From the 11th unit on, the embedding service stops answering.
        if unit == 'unit-010' and not run.passes:
            run.embed_s = 60.0
            run.now = 33.0
            work.append(unit)

    run.before_check = slow_tail
    run.resolve()
    assert work and run.exit['stop_stage'] == 'embedding_s' and run.exit['stop_reason'] == 'read_budget'
    assert len(run.labelled) == 10
    assert run.passes[0][0] == 11 and run.passes[0][2] is True  # The unfinished unit is checked too.
    assert run.now <= LIMIT


@pytest.mark.parametrize('error, kept', [(requests.exceptions.ReadTimeout('synthetic'), 10), (PermissionError(), 0)])
def test_only_a_timeout_at_the_limit_keeps_the_earlier_units(world, error, kept):
    run = world(40)

    def fetch(item):
        if item.segment_id == 'unit-010':
            run.now = 44.0
            raise error

    run.on_fetch = fetch
    run.resolve()
    assert run.exit['stop_stage'] == 'artifact_decode_s'
    assert len(run.labelled) == kept and run.now <= LIMIT
    if not kept:
        assert_nothing_saved(run)
        assert not run.passes and not run.uploads


def test_an_embedding_timeout_with_time_left_is_still_a_failure(world):
    run = world(4)
    run.embed_s = 60.0
    run.resolve()
    assert run.now < 20
    assert_nothing_saved(run)
    assert not run.passes


def test_the_checks_finish_when_they_run_slower_together_than_alone(world):
    """Production's case: one check takes 0.1 s, a round of them on the shared pool more than ten times that."""
    run = world(60)
    run.check_s, run.round_s = 0.1, 1.2
    run.resolve()
    assert run.exit['stop_reason'] == 'read_budget'
    assert [passed for _, _, passed in run.passes] == [True, True]
    assert len(run.labelled) == run.passes[0][0] >= 20 and run.now <= LIMIT


@pytest.mark.parametrize('units', [1, 9, 60, 170])
@pytest.mark.parametrize('check_s', [0.1, 1.0, 6.0])
@pytest.mark.parametrize('decode_s', [0.2, 2.0, 30.0])
def test_no_mix_of_speeds_outlasts_the_limit_or_publishes_unchecked(world, units, check_s, decode_s):
    run = world(units)
    run.check_s, run.decode_s = check_s, decode_s
    run.resolve()
    assert run.now <= LIMIT
    if run.labelled:
        assert [passed for _, _, passed in run.passes] == [True] * (1 + len(run.uploads))
        assert len(run.labelled) <= run.passes[-1][0]
    else:
        assert_nothing_saved(run)


@pytest.mark.parametrize('resumes_at, check_s', [(43.0, 0.2), (38.0, 1.0)], ids=['upload', 'second_check'])
def test_no_room_for_the_upload_publishes_right_after_the_check_that_passed(world, resumes_at, check_s):
    run = world(40)

    def slow_voiceprints():
        run.now, run.check_s = resumes_at, check_s

    run.on_prints = slow_voiceprints
    run.resolve()
    assert run.labelled and not run.uploads
    assert [passed for _, _, passed in run.passes] == [True]
    assert run.now <= LIMIT


def test_a_check_that_cannot_finish_saves_nothing(world):
    run = world(40)
    run.on_prints = lambda: setattr(run, 'now', 44.5)
    run.resolve()
    assert run.exit['stop_stage'] == 'revalidation_s' and run.exit['stop_reason'] == 'failed'
    assert [passed for _, _, passed in run.passes] == [None]
    assert_nothing_saved(run)
    assert not run.uploads


def _edited(run):
    item = run.lane.items['unit-002']
    run.lane.items['unit-002'] = replace(item, privacy_generation=item.privacy_generation + 1)


def _claim_moved(run):
    run.fences['R'] = {'claims': [{'conversation_id': 'conversation', 'start': 0, 'end': 5}]}


def _deleted(run):
    run.fences['R'] = {**run.fences['R'], 'deleted': True}


def _gone(run):
    del run.fences['R']


def _merged(run):
    def refuse(unit):
        raise ReferenceUnavailable('skipped_merged')

    run.before_check = refuse


@pytest.mark.parametrize('change', [_edited, _claim_moved, _deleted, _gone, _merged])
@pytest.mark.parametrize('decode_s', [0.1, 1.5], ids=['finished', 'cut_off'])
@pytest.mark.parametrize('when', ['on_prints', 'on_upload'])
def test_a_conversation_changed_during_the_run_saves_nothing(world, change, decode_s, when):
    run = world(40)
    run.decode_s = decode_s
    setattr(run, when, lambda: change(run))
    run.resolve()
    assert (run.exit['artifact_decode_s'] > 25) == (decode_s == 1.5)
    assert len(run.passes) == (1 if when == 'on_prints' else 2) and run.passes[-1][2] is not True
    assert len(run.uploads) == (when == 'on_upload')
    assert_nothing_saved(run)


def test_source_reads_are_bounded_by_what_is_left(world):
    run = world(40)
    run.decode_s = 1.0
    run.resolve()
    assert len(run.fence_timeouts) > 40
    assert all(timeout <= min(10, LIMIT - now) for now, timeout in run.fence_timeouts)


def test_the_first_source_read_stops_at_the_decoding_deadline(world):
    run = world(10)
    run.check_s = 10.0  # Lookups end at 20 s; with 18 s reserved, reads must end by 27 s.
    run.resolve()
    assert run.fence_timeouts[0] == (20.0, 7.0)


def test_reserve_follows_the_lookups_time_per_round():
    """A pass is as slow as the parallel lookups were, or slower; fast serial checks must not hide that."""
    rounds = evidence.waves(48)
    slow = evidence.revalidation_reserve(47, [0.6] + [0.1] * 47, 45)
    assert slow == pytest.approx(2 * rounds * 0.6 * evidence.PASS_MARGIN + evidence.POST_DECODE_SECONDS)
    later = evidence.revalidation_reserve(47, [0.2] + [0.5] * 47, 45)
    assert later > evidence.revalidation_reserve(47, [0.2], 45)


def test_source_fences_are_one_masked_bounded_read():
    calls = []

    class Snapshot(SimpleNamespace):
        def to_dict(self):
            return self.data

    def get_all(refs, **options):
        calls.append((refs, options))
        return iter([Snapshot(id='b', exists=False, data=None), Snapshot(id='a', exists=True, data={'deleted': True})])

    def collection(name):
        return SimpleNamespace(document=lambda key: SimpleNamespace(collection=collection, path=(name, key)))

    client = SimpleNamespace(collection=collection, get_all=get_all)
    rows = references.source_recording_fences(UID, ('a', 'b'), timeout=3, firestore_client=client)
    assert rows == {'a': {'deleted': True}}
    ((refs, options),) = calls
    assert [ref.path for ref in refs] == [('conversations', 'a'), ('conversations', 'b')]
    assert options == dict(field_paths=list(references.SOURCE_FENCE_FIELDS), timeout=3, retry=None)


class FailingFences:
    """A source read that fails with ``errors`` in turn, ``seconds`` after each call, then answers."""

    def __init__(self, monkeypatch, errors, seconds):
        self.now, self.errors, self.seconds, self.timeouts = 0.0, list(errors), seconds, []
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep)
        monkeypatch.setattr(references, 'time', clock)

    def sleep(self, seconds):
        self.now += seconds

    def collection(self, name):
        return SimpleNamespace(document=lambda key: SimpleNamespace(collection=self.collection))

    def get_all(self, refs, *, timeout, **_options):
        self.timeouts.append(round(timeout, 3))
        self.now += self.seconds
        if self.errors:
            raise self.errors.pop(0)
        return iter([SimpleNamespace(id='a', exists=True, to_dict=lambda: {'deleted': True})])


@pytest.mark.parametrize('error', [ServiceUnavailable, InternalServerError, ResourceExhausted])
def test_one_passing_server_error_on_the_source_read_is_read_again_in_the_same_time(monkeypatch, error):
    client = FailingFences(monkeypatch, [error('passing')], seconds=0.4)
    assert references.source_recording_fences(UID, ('a',), timeout=3, firestore_client=client) == {
        'a': {'deleted': True}
    }
    assert client.timeouts == [3, 2.5]  # 0.4 s spent, 0.1 s waited.


@pytest.mark.parametrize(
    'errors, seconds, calls',
    [
        ([ServiceUnavailable('one'), ServiceUnavailable('two')], 0.4, 2),  # Read again once, not until it works.
        ([ServiceUnavailable('late')], 2.95, 1),  # No time left for another read.
        ([DeadlineExceeded('slow')], 0.4, 1),  # A timeout has already used the time it was given.
    ],
)
def test_a_source_read_that_keeps_failing_or_runs_out_of_time_raises(monkeypatch, errors, seconds, calls):
    client = FailingFences(monkeypatch, errors, seconds)
    with pytest.raises(type(errors[0])):
        references.source_recording_fences(UID, ('a',), timeout=3, firestore_client=client)
    assert len(client.timeouts) == calls


@pytest.fixture
def pool():
    pools = []

    def make(workers, **options):
        pools.append(
            MonitoredThreadPoolExecutor(
                name='unit_fanout_test', max_workers=workers, wait_on_saturation=True, **options
            )
        )
        return pools[-1]

    yield make
    for made in pools:
        made.shutdown(wait=True)


def never(_future):
    return False


def test_fan_out_keeps_item_order_and_uses_the_calling_thread(pool):
    meet = threading.Barrier(4, timeout=5)  # Three workers and the caller.
    threads = []

    def read(item):
        threads.append(threading.get_ident())
        meet.wait()
        if item % 2:
            raise ValueError(item)
        return item

    results = fan_out(pool(3, max_queue_size=0), read, list(range(8)), stop=never)
    assert [f.exception().args[0] if f.exception() else f.result() for f in results] == list(range(8))
    assert len(set(threads)) == 4 and threading.get_ident() in threads
    assert fan_out(pool(1, max_queue_size=0), read, [], stop=never) == []


def test_runs_sharing_a_pool_never_read_more_than_its_workers_plus_one_each(pool):
    executor, lock = pool(2, max_queue_size=64), threading.Lock()
    active, most = [0], [0]

    def read(item):
        with lock:
            active[0] += 1
            most[0] = max(most[0], active[0])
        time.sleep(0.002)
        with lock:
            active[0] -= 1
        return item

    with ThreadPoolExecutor(5) as runs:
        results = list(runs.map(lambda _: fan_out(executor, read, range(40), stop=never), range(5)))
    assert all([f.result() for f in futures] == list(range(40)) for futures in results)
    assert most[0] <= 2 + 5


@pytest.mark.parametrize('queue', [0, 4], ids=['saturated', 'queued'])
def test_fan_out_on_a_busy_pool_reads_everything_itself(pool, queue):
    executor, release = pool(1, max_queue_size=queue), threading.Event()
    busy = executor.submit(release.wait, 10)
    threads = set()
    try:
        results = fan_out(executor, lambda item: threads.add(threading.get_ident()) or item, range(5), stop=never)
        assert [f.result() for f in results] == list(range(5))
        assert threads == {threading.get_ident()} and not busy.done()
        assert executor._work_queue.qsize() == 0  # Its unused helpers do not stay behind in the queue.
    finally:
        release.set()
    assert busy.result(timeout=5)


@pytest.mark.parametrize('executor', [batch_identity_revalidation_executor, batch_identity_lookup_executor])
def test_every_run_a_process_can_hold_still_gets_its_helpers(executor):
    """Helpers are offered once, so the queue must hold those of every run that can overlap (64 postprocess threads)."""
    assert executor.max_queue_size >= 64 * executor._max_workers


def test_fan_out_stops_after_the_item_that_ends_the_reads(pool):
    read = []

    def one(item):
        read.append(item)
        if item == 2:
            raise ArtifactReadLimit('artifact read deadline')
        return item

    executor, release = pool(1, max_queue_size=0), threading.Event()
    executor.submit(release.wait, 10)
    try:
        results = fan_out(executor, one, range(6), stop=lambda f: f.exception() is not None)
    finally:
        release.set()
    assert read == [0, 1, 2]
    assert [f.cancelled() for f in results] == [False] * 3 + [True] * 3


def test_check_all_needs_every_check():
    ran = []
    assert evidence.check_all([lambda: ran.append(1) or True] * 30) and len(ran) == 30
    assert not evidence.check_all([lambda: True] * 29 + [lambda: False])
    assert not evidence.check_all([lambda: None] * 2)


def test_check_all_stops_after_a_refusal():
    ran, refused = [], threading.Event()

    def refuse():
        refused.set()
        return False

    def later():
        refused.wait(5)
        time.sleep(0.05)
        ran.append(1)
        return True

    assert not evidence.check_all([refuse] + [later] * 100)
    assert len(ran) < 3 * THREADS


def test_lookups_do_not_start_after_the_limit(world, monkeypatch):
    run = world(3)
    run.now = LIMIT
    monkeypatch.setattr(batch, 'load_reference', lambda *a, **kw: pytest.fail('read after the limit'))
    budget = artifact_reads.ArtifactReadBudget(LIMIT, 0, 0)
    with pytest.raises(ArtifactReadLimit):
        batch.read_unit_references(
            object(), UID, run.lane.conversation, sorted(run.lane.items), budget, {}, batch.UnitFailureContext()
        )


@pytest.mark.parametrize('bad, most', [('unit-000', 1), ('unit-003', 1 + THREADS)])
def test_a_failing_dependency_ends_the_lookups_and_names_its_unit(world, monkeypatch, bad, most):
    run, seen, failure, failed = world(60), [], batch.UnitFailureContext(), threading.Event()

    def down(store, uid, unit, *args, **kwargs):
        seen.append(unit)
        if unit == bad:
            failed.set()
            raise httpx.ConnectTimeout('synthetic')
        if unit > bad:
            failed.wait(5)
            time.sleep(0.1)
        return unit

    monkeypatch.setattr(batch, 'load_reference', down)
    budget, units = artifact_reads.ArtifactReadBudget(LIMIT, 0, 0), sorted(run.lane.items)
    with pytest.raises(httpx.ConnectTimeout):
        batch.read_unit_references(object(), UID, run.lane.conversation, units, budget, {}, failure)
    assert bad in seen and len(seen) <= most + 3 and failure.unit == bad


def test_a_shared_unit_found_by_any_lookup_still_refuses_the_whole_conversation(world, monkeypatch):
    run = world(30)
    read = batch.load_reference

    def shared(store, uid, unit, *args, **kwargs):
        reference = read(store, uid, unit, *args, **kwargs)
        if unit == 'unit-027':
            raise ReferenceUnavailable('skipped_shared_unit')
        return reference

    monkeypatch.setattr(batch, 'load_reference', shared)
    run.resolve()
    assert set(run.lookups) == set(run.lane.items)
    assert_nothing_saved(run)
    assert not run.passes and not run.uploads


def _speech(run, seconds):
    """Give the stored segments of each named unit this much speech; the rest keep theirs (under 8 s)."""
    for segment in run.lane.conversation.transcript_segments:
        for unit, length in seconds.items():
            if unit in batch.batch_unit_scope(segment):
                segment.end = segment.start + length


def _opened(run):
    opened = []
    run.on_fetch = lambda item: opened.append(item.segment_id)
    run.resolve()
    return opened


def test_the_units_with_the_most_speech_are_opened_before_time_runs_out(world):
    """Card 3a6febab: the unit with 410 s of speech sorted near the end and was never opened."""
    run = world(40)
    run.decode_s = 6.0
    _speech(run, {'unit-031': 90, 'unit-038': 410, 'unit-020': 90})
    opened = _opened(run)
    assert run.exit['stop_reason'] == 'read_budget' and len(opened) < 10
    # Longest first; equal lengths keep unit-id order.
    assert opened[:5] == ['unit-038', 'unit-020', 'unit-031', 'unit-000', 'unit-001']
    assert any('unit-038' in batch.batch_unit_scope(s) for s in run.labelled)
    assert run.now <= LIMIT


def test_the_switch_restores_unit_id_order(world, monkeypatch):
    monkeypatch.setenv('SPEAKER_RESOLUTION_LONGEST_UNIT_FIRST', 'false')
    run = world(40)
    run.decode_s = 6.0
    _speech(run, {'unit-038': 410})
    opened = _opened(run)
    assert opened == [f'unit-{i:03}' for i in range(len(opened))] and len(opened) < 10
    assert not any('unit-038' in batch.batch_unit_scope(s) for s in run.labelled)


def test_speech_that_cannot_take_a_voice_does_not_move_a_unit_up(world):
    run = world(6)
    _speech(run, {'unit-002': 50, 'unit-004': 400, 'unit-005': 0.9})
    for segment in run.lane.conversation.transcript_segments:
        if 'unit-004' in batch.batch_unit_scope(segment):
            segment.speaker_match_source = 'batch_abstention'
    assert _opened(run) == [f'unit-00{i}' for i in (2, 0, 1, 3, 4, 5)]


def test_opening_every_unit_gives_the_same_labels_in_either_order(world, monkeypatch):
    run = world(6)
    _speech(run, {'unit-003': 7.9, 'unit-005': 7.8})
    untouched, opened, answers, orders = deepcopy(run.lane.conversation), [], [], []
    run.on_fetch = lambda item: opened.append(item.segment_id)
    # Two voices, alternating by unit, so a vector given to the wrong unit changes the labels.
    monkeypatch.setattr(
        stage, 'extract_embedding_from_bytes', lambda *_a, **_kw: np.eye(2, 256)[int(opened[-1][-1]) % 2]
    )
    for switch in ('true', 'false'):
        monkeypatch.setenv('SPEAKER_RESOLUTION_LONGEST_UNIT_FIRST', switch)
        run.now, run.lane.conversation = 0.0, deepcopy(untouched)
        run.lookups.clear()
        opened.clear()
        run.resolve()
        assert run.exit['stop_reason'] == 'complete'
        orders.append(list(opened))
        answers.append(
            [
                (s.id, s.is_user, s.person_id, s.speaker_id, s.speaker_word_seconds)
                for s in run.lane.conversation.transcript_segments
            ]
        )
    assert orders[0][:2] == ['unit-003', 'unit-005'] and orders[1] == sorted(orders[0])
    assert answers[0] == answers[1] and {row[1] for row in answers[0]} == {True, False}
