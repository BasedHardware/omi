"""Reliability experiment ``parallel_speaker_evidence``: the same inputs, serial against side by side.

Synthetic units only: no packet data, credentials or inference. Every case runs one world through
``batch_identity_evidence.load`` twice (experiment off, then on) and requires the two outcomes to be equal:
the evidence, the cache, the reasons, the error, and then the speakers the resolver assigns from it.
"""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
import hashlib
import io
import random
import threading
import time
import wave

import numpy as np
import pytest

from config import reliability_experiments
from config.policy import ProjectionPolicy
from database.batch_final_pass import ReferenceUnavailable
from models.conversation import Conversation
from models.structured import Structured
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.projection_segments import projection_segments
from utils.conversations import batch_identity_evidence as serial
from utils.conversations import batch_identity_parallel as parallel
from utils.conversations import final_pass_batch as batch
from utils.conversations import speaker_resolution as stage

UID = 'synthetic-parallel-owner'
CAPTURE = 5000.0
UNIT_SECONDS = 10
VOICES = {'A': 0, 'B': 1, 'C': 2}
FLAG = reliability_experiments.PARALLEL_SPEAKER_EVIDENCE_FLAG_KEY
REAL_RESOLVE = stage._resolve

# One unit's turns: (voice, start, end) on the unit clock. Voices recur across units under local labels
# that differ from unit to unit, as a per-unit diarizer produces them.
TWO_VOICES = [('A', 0.2, 4.6), ('B', 5.0, 9.6)]
OTHER_PAIR = [('B', 0.3, 3.9), ('C', 4.4, 9.5)]
ONE_VOICE = [('A', 0.2, 9.4)]
THREE_VOICES = [('C', 0.2, 2.9), ('A', 3.2, 6.1), ('B', 6.5, 9.7)]
INTERLEAVED = [('A', 0.2, 3.0), ('B', 3.2, 6.4), ('A', 6.6, 9.6)]
SIX = [TWO_VOICES, OTHER_PAIR, ONE_VOICE, THREE_VOICES, INTERLEAVED, TWO_VOICES]
TWELVE = [*SIX, OTHER_PAIR, THREE_VOICES, ONE_VOICE, TWO_VOICES, INTERLEAVED, OTHER_PAIR]
# Units that begin before the one ahead of them has ended (a live copy and a phone-file copy of the same
# speech): how many fresh seconds each brings depends on the order they are counted in.
OVERLAPPED = {4: 6.0, 9: 10.0}


def _wav(pcm: bytes) -> bytes:
    output = io.BytesIO()
    with wave.open(output, 'wb') as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(16000)
        file.writeframes(pcm)
    return output.getvalue()


def _label(voice: str, index: int) -> str:
    return f'SPEAKER_{(VOICES[voice] + index) % 3:02d}'


def _unit(index: int, turns):
    """Payload and PCM of one unit. Each voice's speech carries its own sample value (and the unit's index),
    so the fake voice-vector service can tell whose clip it was sent."""
    samples = np.zeros(UNIT_SECONDS * 16000, dtype='<i2')
    words, diarization = [], []
    for position, (voice, start, end) in enumerate(turns):
        samples[round(start * 16000) : round(end * 16000)] += (VOICES[voice] + 1) * 1000 + index
        diarization.append({'start': start, 'end': end, 'speaker': _label(voice, index)})
        left, right = start + 0.1, end - 0.1
        step = (right - left) / 3
        for n, text in enumerate(('Synthetic', 'speech', f'{voice.lower()}{index}.')):
            words.append(
                {'word': text, 'timestamp': [round(left + n * step, 3), round(left + (n + 1) * step - 0.05, 3)]}
            )
    payload = {
        'audio_seconds': UNIT_SECONDS,
        'speech_seconds': UNIT_SECONDS,
        'speech_spans': [{'start': 0, 'end': UNIT_SECONDS}],
        'words_provider': 'parakeet',
        'words': words,
        'diarization': {'turns': diarization},
    }
    return payload, samples.tobytes()


def voice_vector(clip: bytes) -> np.ndarray:
    """A deterministic stand-in for /v2/embedding: the voice's axis plus a small clip-specific offset."""
    with wave.open(io.BytesIO(clip)) as source:
        samples = np.frombuffer(source.readframes(source.getnframes()), dtype='<i2')
    vector = np.zeros(256, dtype=np.float32)
    for value in np.unique(samples // 1000):
        if 1 <= value <= 3:
            vector[value - 1] += float(np.count_nonzero(samples // 1000 == value))
    vector /= max(1.0, float(np.linalg.norm(vector)))
    digest = hashlib.sha256(clip).digest()
    for n in range(4):
        vector[16 + digest[n] % 200] += 0.03
    return vector


class World:
    """Staged units behind fakes of the three services the evidence step waits on."""

    def __init__(self, scripts, overlapped=None, v3=False):
        self.units = [f'unit-{index:02d}' for index in range(len(scripts))]
        self.binding = ProjectionBinding(
            UID, 'job', 'content', tuple(self.units), private_cloud_sync_enabled=True, record_origin=True
        )
        self.items, self.payloads, self.audio = {}, {}, {}
        segments = []
        for index, (unit, turns) in enumerate(zip(self.units, scripts)):
            self.items[unit] = WorkItem(
                unit,
                UID,
                CAPTURE + index * UNIT_SECONDS - (overlapped or {}).get(index, 0.0),
                f'gs://fake/{unit}#1',
                UNIT_SECONDS,
                Priority.FRESH,
                privacy_generation=0,
            )
            self.payloads[unit], pcm = _unit(index, turns)
            self.audio[unit] = _wav(pcm)
            for segment in projection_segments(self.items[unit], self.binding, self.payloads[unit]):
                # Stored offsets follow the conversation, not any unit's audio clock.
                segment.start += 300 + index * UNIT_SECONDS
                segment.end += 300 + index * UNIT_SECONDS
                segments.append(segment)
        self.conversation = Conversation(
            id='conversation',
            created_at=datetime.fromtimestamp(CAPTURE, timezone.utc),
            started_at=datetime.fromtimestamp(CAPTURE - 300, timezone.utc),
            finished_at=datetime.fromtimestamp(CAPTURE + len(scripts) * UNIT_SECONDS, timezone.utc),
            structured=Structured(),
            transcript_segments=segments,
            private_cloud_sync_enabled=True,
            audio_files=[],
            # A conversations-v3 row holds its speech through claims on a source recording: the path every
            # user-ended conversation takes. Its fence is read again with every fence check.
            v3_recording_ids=['recording'] if v3 else None,
        )
        self.recording = {
            'claims': [
                {
                    'conversation_id': 'conversation',
                    'start': self.conversation.started_at,
                    'end': self.conversation.finished_at,
                }
            ],
            'deleted_spans': [],
        }
        self.lock = threading.Lock()
        self.calls: list[tuple[str, str]] = []
        self.clips: list[bytes] = []
        self.faults: dict[tuple[str, str], object] = {}
        self.pause = lambda kind, unit: None
        self.embedding_now = 0
        self.embedding_peak = 0

    def note(self, kind, unit):
        with self.lock:
            self.calls.append((kind, unit))
        self.pause(kind, unit)
        fault = self.faults.get((kind, unit))
        if isinstance(fault, Exception):
            raise fault
        return fault

    def reference(self, store, uid, unit, conversation_id, *, read_budget=None, source_ids=()):
        read_budget.timeout(3)
        self.note('reference', unit)
        return self.items[unit], f'gs://fake/{unit}/result#1', self.binding, ProjectionPolicy()

    def fence(self, uid, recording_id):
        self.note('fence', recording_id)
        return deepcopy(self.recording)

    def result(self, item, uri, *, read_budget):
        read_budget.begin()
        read_budget.reserve(1024)
        self.note('result', item.segment_id)
        return deepcopy(self.payloads[item.segment_id])

    def fetch(self, item, *, read_budget):
        read_budget.begin()
        body = self.audio[item.segment_id]
        read_budget.reserve(len(body))
        self.note('audio', item.segment_id)
        return body

    def embed(self, clip, *args, **kwargs):
        with wave.open(io.BytesIO(clip)) as source:
            samples = np.frombuffer(source.readframes(source.getnframes()), dtype='<i2')
        unit = self.units[int(samples[samples > 0][0]) % 1000]
        with self.lock:
            self.clips.append(clip)
            self.embedding_now += 1
            self.embedding_peak = max(self.embedding_peak, self.embedding_now)
        try:
            fault = self.note('embed', unit)
            return fault if fault is not None else voice_vector(clip)
        finally:
            with self.lock:
                self.embedding_now -= 1

    def count(self, kind):
        return sum(1 for seen, _ in self.calls if seen == kind)

    def segments(self, units: int) -> list[str]:
        """Ids of the stored segments of the first ``units`` units."""
        first = {f'final:batch:{unit}' for unit in self.units[:units]}
        return [s.id for s in self.conversation.transcript_segments if s.speaker_id_scope in first]

    def labels(self, units: int) -> int:
        """Unit labels (one voice-vector request each) in the first ``units`` units."""
        return sum(
            len({turn['speaker'] for turn in self.payloads[unit]['diarization']['turns']})
            for unit in self.units[:units]
        )


@pytest.fixture
def stand(monkeypatch):
    """Point the evidence step at a World; returns the function that installs one."""
    monkeypatch.setenv('BATCH_CONVERSATION_SPEAKERS_ENABLED', 'true')
    monkeypatch.setenv('BATCH_ORIGINAL_IDENTITY_EVIDENCE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_FINAL_PASS_ENABLED', 'false')
    monkeypatch.setenv('CONVERSATION_SPEAKER_RESOLUTION_ENABLED', 'true')
    monkeypatch.delenv(parallel.UNITS_AT_ONCE_ENV, raising=False)
    monkeypatch.setattr(batch, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(batch, 'FirestoreStore', lambda *_: object())

    def install(world: World) -> World:
        monkeypatch.setattr(batch, 'load_reference', world.reference)
        monkeypatch.setattr(batch, 'source_recording_fence', world.fence)
        monkeypatch.setattr(
            batch, 'artifacts_for', lambda _: SimpleNamespace(load_result=world.result, fetch_audio=world.fetch)
        )
        return world

    return install


def _plain(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def gather(world: World, monkeypatch, *, side_by_side: bool, cache=None, clip_seconds=None, **options):
    """One pass over a fresh copy of the world's conversation; everything the caller can observe of it."""
    monkeypatch.setenv(reliability_experiments.ENV, FLAG if side_by_side else '')
    world.calls.clear()
    world.clips.clear()
    conversation = deepcopy(world.conversation)
    cache = deepcopy(cache) if cache is not None else {}
    clip_seconds = dict(clip_seconds) if clip_seconds is not None else {}
    reasons: list[str] = []
    seen = {'cache': cache, 'clip_seconds': clip_seconds, 'reasons': reasons}
    try:
        evidence = serial.load(
            UID,
            conversation,
            options.get('deadline', time.monotonic() + 30),
            cache=cache,
            clip_seconds=clip_seconds,
            extract=world.embed,
            max_attempts=options.get('max_attempts', 1500),
            reason=reasons.append,
        )
    except Exception as error:
        return {**_plain(seen), 'raised': (type(error).__name__, str(error))}
    try:
        evidence.validate()
        revalidated = 'unchanged'
    except Exception as error:
        revalidated = (type(error).__name__, str(error))
    return _plain(
        {
            **seen,
            'vectors': evidence.vectors,
            'seconds': evidence.seconds,
            'word_seconds': evidence.word_seconds,
            'attempted': evidence.attempted,
            'successful': evidence.successful,
            'cache_hits': evidence.cache_hits,
            'revalidated': revalidated,
        }
    )


def both(world, monkeypatch, **options):
    one = gather(world, monkeypatch, side_by_side=False, **options)
    serial_clips = sorted(world.clips)
    serial_calls = sorted(world.calls)
    two = gather(world, monkeypatch, side_by_side=True, **options)
    assert two == one
    # Insertion order is part of the contract: the resolver and the stored cache both iterate these.
    for name in ('vectors', 'seconds', 'word_seconds', 'cache', 'clip_seconds'):
        assert list(two.get(name, {})) == list(one.get(name, {}))
    return one, serial_clips, serial_calls


@pytest.mark.parametrize('v3', [False, True], ids=['recording_row', 'v3_row'])
def test_six_units_three_recurring_voices_give_the_same_evidence(stand, monkeypatch, v3):
    world = stand(World(SIX, v3=v3))
    spy = []
    real = parallel.load
    monkeypatch.setattr(parallel, 'load', lambda *a, **kw: spy.append(1) or real(*a, **kw))
    one, clips, calls = both(world, monkeypatch)
    assert spy == [1]  # The off run never entered the module; the on run did, once.
    assert 'raised' not in one and one['revalidated'] == 'unchanged'
    assert one['attempted'] == one['successful'] == 12 and one['cache_hits'] == 0
    assert sorted(one['vectors']) == sorted(world.segments(6)) and len(one['vectors']) == 13 and len(one['cache']) == 12
    # The same clips reach the voice-vector service, each once, and no read is added or dropped.
    assert sorted(world.clips) == clips and sorted(world.calls) == calls
    assert world.embedding_peak <= parallel.DEFAULT_UNITS_AT_ONCE


@pytest.mark.parametrize('v3', [False, True], ids=['recording_row', 'v3_row'])
def test_twelve_units_with_single_voice_and_interleaved_turns(stand, monkeypatch, v3):
    world = stand(World(TWELVE, v3=v3))
    one, clips, calls = both(world, monkeypatch)
    assert one['attempted'] == one['successful'] == 24
    assert sorted(world.clips) == clips and sorted(world.calls) == calls
    # Every clip holds one voice's samples only.
    for clip in clips:
        with wave.open(io.BytesIO(clip)) as source:
            samples = np.frombuffer(source.readframes(source.getnframes()), dtype='<i2')
        assert len(set((samples // 1000).tolist())) == 1


def test_units_that_overlap_in_time_count_fresh_seconds_in_the_same_order(stand, monkeypatch):
    plain = gather(stand(World(TWELVE)), monkeypatch, side_by_side=False)
    world = stand(World(TWELVE, overlapped=OVERLAPPED))
    one, _, _ = both(world, monkeypatch)
    # The overlap is real in this world: the second copy of a stretch brings fewer fresh seconds.
    assert sum(one['seconds'].values()) < sum(plain['seconds'].values()) - 5


def test_cached_labels_mixed_with_missing_ones(stand, monkeypatch):
    world = stand(World(TWELVE))
    warm = gather(world, monkeypatch, side_by_side=False)
    # Keep every third vector, as a later pass finds them after late units joined and others were replaced.
    kept = [key for index, key in enumerate(warm['cache']) if index % 3 == 0]
    cache = {key: (warm['cache'][key][0], np.asarray(warm['cache'][key][1], dtype=np.float32)) for key in kept}
    cache['batch-unit:stale'] = (4.0, np.eye(1, 256, dtype=np.float32)[0])
    seconds = {key: warm['clip_seconds'][key] for key in kept}
    one, clips, _ = both(world, monkeypatch, cache=cache, clip_seconds=seconds)
    assert one['cache_hits'] == len(kept) and one['attempted'] == 24 - len(kept)
    assert 'batch-unit:stale' not in one['cache'] and len(one['cache']) == 24
    assert one['vectors'] == warm['vectors'] and sorted(world.clips) == clips


@pytest.mark.parametrize('kind', ['reference', 'result', 'audio'])
@pytest.mark.parametrize(
    'fault',
    [
        ReferenceUnavailable('skipped_expired'),
        ReferenceUnavailable('failed_incomplete_coverage', 'no_job'),
        ConnectionError('synthetic transient'),
        ArtifactReadLimit('artifact byte limit'),
        ValueError('synthetic'),
    ],
    ids=['expired', 'no_job', 'transient', 'read_limit', 'other'],
)
def test_a_unit_whose_read_fails(stand, monkeypatch, kind, fault):
    world = stand(World(SIX))
    world.faults[(kind, 'unit-03')] = fault
    # Whatever the serial loop made of it (an error, a partial result, an abstention) is what both made.
    one, clips, _ = both(world, monkeypatch)
    assert set(clips) <= set(world.clips)
    # A unit without a job is skipped and the rest still counts; every other refusal ends the pass.
    if isinstance(fault, ReferenceUnavailable) and fault.reason == 'no_job' and kind == 'reference':
        assert sorted(one['vectors']) == sorted(
            set(world.segments(6)) - set(world.segments(4)[len(world.segments(3)) :])
        )
        assert 'no_job' in one['reasons']


@pytest.mark.parametrize(
    'fault',
    [
        ConnectionError('synthetic voice-vector outage'),
        TimeoutError('synthetic voice-vector timeout'),
        np.zeros(256, dtype=np.float32),
        np.ones(8, dtype=np.float32),
        np.full(256, np.nan, dtype=np.float32),
    ],
    ids=['outage', 'timeout', 'zero_vector', 'wrong_size', 'not_finite'],
)
def test_a_voice_vector_request_that_fails_or_answers_badly(stand, monkeypatch, fault):
    world = stand(World(TWELVE))
    world.faults[('embed', 'unit-05')] = fault
    one, clips, _ = both(world, monkeypatch)
    if isinstance(fault, TimeoutError):
        # Out of time is the one failure that keeps what earlier units proved: units 0-4, nothing later.
        assert 'raised' not in one and one['reasons'][-1] == 'read_budget'
        assert sorted(one['vectors']) == sorted(world.segments(5)) and one['revalidated'] == 'unchanged'
        assert one['attempted'] == world.labels(5) + 1 and one['successful'] == world.labels(5)
    else:
        assert 'raised' in one
    assert set(clips) <= set(world.clips)  # Later units may have asked already; none of it is kept.


@pytest.mark.parametrize('max_attempts', [0, 1, 5, 7, 23, 24])
def test_the_attempt_allowance_cuts_at_the_same_label(stand, monkeypatch, max_attempts):
    world = stand(World(TWELVE))
    one, clips, _ = both(world, monkeypatch, max_attempts=max_attempts)
    assert one['attempted'] == min(24, max_attempts)
    # The cut is exact, so not one request more is made side by side.
    assert sorted(world.clips) == clips and len(clips) == min(24, max_attempts)


def _ceiling(monkeypatch, *, max_bytes=None, max_objects=None):
    def budget(deadline, default_bytes, default_objects):
        return ArtifactReadBudget(deadline, max_bytes or default_bytes, max_objects or default_objects)

    monkeypatch.setattr(serial, 'ArtifactReadBudget', budget)
    monkeypatch.setattr(parallel, 'ArtifactReadBudget', budget)


@pytest.mark.parametrize('whole_units,extra', [(0, 512), (3, 0), (3, 1024), (3, 2000), (7, 320000), (12, 0)])
def test_the_byte_ceiling_refuses_the_same_read(stand, monkeypatch, whole_units, extra):
    world = stand(World(TWELVE))
    unit_bytes = 1024 + len(world.audio['unit-00'])
    _ceiling(monkeypatch, max_bytes=whole_units * unit_bytes + extra)
    one, _, calls = both(world, monkeypatch)
    assert [c for c in sorted(world.calls) if c[0] in ('audio', 'result')] == [
        c for c in sorted(calls) if c[0] in ('audio', 'result')
    ]
    assert 'raised' not in one
    assert sorted(one['vectors']) == sorted(world.segments(whole_units)) and len(one['cache']) == world.labels(
        whole_units
    )
    assert (one['reasons'][-1:] == ['read_budget']) == (whole_units < 12)


@pytest.mark.parametrize('objects', [1, 6, 7, 23, 24])
def test_the_object_ceiling_refuses_the_same_read(stand, monkeypatch, objects):
    world = stand(World(TWELVE))
    _ceiling(monkeypatch, max_objects=objects)
    one, _, _ = both(world, monkeypatch)
    assert sorted(one['vectors']) == sorted(world.segments(objects // 2))


@pytest.mark.parametrize('moves', ['unit', 'claim'])
def test_evidence_that_changes_during_the_pass_is_refused_either_way(stand, monkeypatch, moves):
    """Unit 4's reference (or the conversation's claim on its recording) changes while unit 2 is at the
    voice-vector service. Serially unit 4 is read afterwards and its first fence check refuses; side by side
    it may have been checked before the change, and then the closing fence check refuses. Nothing built on
    evidence that moved is ever returned."""
    world = stand(World(SIX, v3=True))
    items, recording = dict(world.items), deepcopy(world.recording)

    def moved(kind, unit):
        if (kind, unit) == ('embed', 'unit-02') and moves == 'unit':
            world.items['unit-04'] = replace(world.items['unit-04'], privacy_generation=1)
        if (kind, unit) == ('embed', 'unit-02') and moves == 'claim':
            world.recording['deleted_spans'] = [
                {'start': world.conversation.started_at, 'end': world.conversation.finished_at}
            ]

    world.pause = moved
    for side_by_side in (False, True):
        world.items.update(items)
        world.recording = deepcopy(recording)
        outcome = gather(world, monkeypatch, side_by_side=side_by_side)
        assert outcome['raised'] == ('PermissionError', 'batch evidence changed')


def test_a_first_fence_check_that_fails(stand, monkeypatch):
    world = stand(World(SIX))
    seen = []

    def reference(store, uid, unit, conversation_id, *, read_budget=None, source_ids=()):
        answer = World.reference(world, store, uid, unit, conversation_id, read_budget=read_budget)
        # The prologue's read of unit 3 names one result; every later read of it names another.
        seen.append(unit)
        return answer if unit != 'unit-03' or seen.count(unit) == 1 else (answer[0], 'gs://fake/moved#2', *answer[2:])

    def run(side_by_side):
        seen.clear()
        monkeypatch.setattr(batch, 'load_reference', reference)
        return gather(world, monkeypatch, side_by_side=side_by_side)

    one, two = run(False), run(True)
    assert one == two and one['raised'] == ('PermissionError', 'batch evidence changed')


@pytest.mark.parametrize('seed', range(24))
@pytest.mark.slow
def test_arrival_order_does_not_change_the_outcome(stand, monkeypatch, seed):
    """Every wait takes a random few milliseconds, so reads and vectors come back in a shuffled order."""
    world = stand(World(TWELVE))
    expected = gather(world, monkeypatch, side_by_side=False)
    clips = sorted(world.clips)
    dice = random.Random(seed)
    waits = {}

    def shuffled(kind, unit):
        with world.lock:
            wait = waits.setdefault((kind, unit, len(waits)), dice.uniform(0, 0.0015))
        time.sleep(wait)

    world.pause = shuffled
    monkeypatch.setenv(parallel.UNITS_AT_ONCE_ENV, str(2 + seed % 7))
    shuffled_run = gather(world, monkeypatch, side_by_side=True)
    assert shuffled_run == expected
    for name in ('vectors', 'seconds', 'word_seconds', 'cache', 'clip_seconds'):
        assert list(shuffled_run[name]) == list(expected[name])
    assert sorted(world.clips) == clips
    assert world.embedding_peak <= 2 + seed % 7


@pytest.mark.parametrize('seed', range(8))
@pytest.mark.slow
def test_arrival_order_with_a_failing_unit_and_a_tight_allowance(stand, monkeypatch, seed):
    world = stand(World(TWELVE))
    dice = random.Random(100 + seed)
    world.faults[(dice.choice(['result', 'audio', 'embed']), f'unit-{dice.randrange(12):02d}')] = dice.choice(
        [ConnectionError('synthetic'), TimeoutError('synthetic'), ReferenceUnavailable('skipped_expired')]
    )
    options = {'max_attempts': dice.choice([4, 9, 1500])}
    expected = gather(world, monkeypatch, side_by_side=False, **options)
    world.pause = lambda kind, unit: time.sleep(random.Random(f'{seed}{kind}{unit}').uniform(0, 0.0015))
    assert gather(world, monkeypatch, side_by_side=True, **options) == expected


@pytest.mark.slow
def test_out_of_time_is_unavailable_either_way(stand, monkeypatch):
    """A pass that runs past its deadline keeps nothing, serially or side by side: the closing fence check
    cannot be made after the deadline. Side by side simply gets further before it."""
    world = stand(World(SIX))
    for side_by_side in (False, True):
        deadline = time.monotonic() + 0.03

        def outlast(kind, unit):
            # Unit 1's voice-vector request comes back just after the deadline.
            if (kind, unit) == ('embed', 'unit-01'):
                time.sleep(max(0.0, deadline - time.monotonic()) + 0.002)

        world.pause = outlast
        outcome = gather(world, monkeypatch, side_by_side=side_by_side, deadline=deadline)
        # (On a machine too slow to pass even unit 0's fence check in time there is nothing to refuse.)
        assert outcome.get('raised') == ('ArtifactReadLimit', 'artifact read deadline') or not outcome['vectors']
        assert world.count('embed') >= 1 or 'raised' not in outcome


def test_one_unit_at_a_time_or_a_child_pool_caller_stays_serial(stand, monkeypatch):
    world = stand(World(SIX))
    expected = gather(world, monkeypatch, side_by_side=False)
    threads = set()
    world.pause = lambda kind, unit: threads.add(threading.current_thread().name)
    monkeypatch.setenv(parallel.UNITS_AT_ONCE_ENV, '1')
    assert gather(world, monkeypatch, side_by_side=True) == expected
    assert threads == {threading.current_thread().name}
    monkeypatch.setenv(parallel.UNITS_AT_ONCE_ENV, '4')
    monkeypatch.setattr(parallel, '_on_child_pool', lambda: True)
    threads.clear()
    assert gather(world, monkeypatch, side_by_side=True) == expected
    assert threads == {threading.current_thread().name}


def test_units_at_once_is_bounded(monkeypatch):
    for raw, expected in (('', 4), ('0', 1), ('-3', 1), ('2', 2), ('8', 8), ('64', 8), ('many', 4)):
        (
            monkeypatch.setenv(parallel.UNITS_AT_ONCE_ENV, raw)
            if raw
            else monkeypatch.delenv(parallel.UNITS_AT_ONCE_ENV, raising=False)
        )
        assert parallel.units_at_once() == expected


def test_one_absolute_cutoff_for_outstanding_work(monkeypatch):
    monkeypatch.setattr(parallel, 'time', SimpleNamespace(monotonic=lambda: 113.0))
    timeouts = []
    future = SimpleNamespace(result=lambda timeout: timeouts.append(timeout))
    parallel._take(future, 100.0, TimeoutError())
    parallel._take(future, 95.0, TimeoutError())
    assert timeouts == [2.0, 0.0]
    with pytest.raises(ArtifactReadLimit):
        parallel._in_order([lambda: pytest.fail('admitted after deadline')], 1, 100.0)


def test_only_the_waits_leave_the_callers_thread(stand, monkeypatch):
    """Reasons and every change to the cache and the evidence happen on the caller's thread, in unit order."""
    world = stand(World(SIX))
    caller = threading.current_thread().name
    where = {}
    world.pause = lambda kind, unit: where.setdefault(kind, set()).add(threading.current_thread().name)
    reasons = []

    class Watched(dict):
        def __setitem__(self, key, value):
            reasons.append(('cache', threading.current_thread().name))
            super().__setitem__(key, value)

    monkeypatch.setenv(reliability_experiments.ENV, FLAG)
    world.faults[('reference', 'unit-05')] = ReferenceUnavailable('failed_incomplete_coverage', 'no_job')
    cache = Watched()
    serial.load(
        UID,
        deepcopy(world.conversation),
        time.monotonic() + 30,
        cache=cache,
        clip_seconds={},
        extract=world.embed,
        max_attempts=1500,
        reason=lambda reason: reasons.append((reason, threading.current_thread().name)),
    )
    assert {name for _, name in reasons} == {caller} and ('no_job', caller) in reasons
    assert where.pop('audio') == where.pop('result') == {caller}
    assert all(caller not in names for names in where.values())
    assert all(name.startswith('storage') for names in where.values() for name in names)


# --- The speakers the resolver assigns from that evidence -------------------------------------------------


@pytest.fixture
def resolver(stand, monkeypatch):
    monkeypatch.setattr(stage, '_resolve', REAL_RESOLVE)
    monkeypatch.setattr(stage, 'speaker_embedding_configured', lambda: True)
    monkeypatch.setattr(stage, '_embed_missing', lambda *a, **kw: pytest.fail('additive sentence embedding'))
    monkeypatch.setattr(stage.speaker_evidence, 'begin', lambda *_: None)
    monkeypatch.setattr(stage.speaker_evidence, 'finish', lambda *_: None)
    monkeypatch.setattr(stage.conversations_db, 'get_manual_speaker_receipt', lambda *_: {})
    owner, friend = np.zeros(256, dtype=np.float32), np.zeros(256, dtype=np.float32)
    owner[VOICES['A']], friend[VOICES['B']] = 1.0, 1.0
    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *a, **kw: {'user': owner, 'friend': friend})

    def resolve(world: World, *, side_by_side: bool, stored=None, **options):
        monkeypatch.setenv(reliability_experiments.ENV, FLAG if side_by_side else '')
        monkeypatch.setattr(stage, 'extract_embedding_from_bytes', world.embed)
        uploads = []
        monkeypatch.setattr(stage, 'download_speaker_embedding_cache', lambda *a: stored)
        monkeypatch.setattr(stage, 'upload_speaker_embedding_cache', lambda *a: uploads.append(a[-1]))
        world.calls.clear()
        world.clips.clear()
        conversation = deepcopy(world.conversation)
        assert stage.resolve_speakers_for_processing(UID, conversation, **options)
        diagnostics = deepcopy(conversation.owner_recognition_diagnostics or {})
        for row in diagnostics.values():
            if isinstance(row, dict):
                row.pop('elapsed_seconds', None)
        return {
            'segments': [
                (
                    s.id,
                    s.speaker,
                    s.speaker_id,
                    s.speaker_id_scope,
                    s.is_user,
                    s.person_id,
                    s.speaker_identity_status,
                    s.speaker_match_source,
                    s.speaker_label_source,
                    s.speaker_word_seconds,
                )
                for s in conversation.transcript_segments
            ],
            'resolution': conversation.speaker_resolution.model_dump() if conversation.speaker_resolution else None,
            'scores': _plain(conversation.speaker_match_scores),
            'diagnostics': _plain(diagnostics),
            'stored': uploads,
        }

    return resolve


@pytest.mark.parametrize('v3', [False, True], ids=['recording_row', 'v3_row'])
@pytest.mark.parametrize('scripts', [SIX, TWELVE], ids=['six', 'twelve'])
def test_the_resolver_assigns_the_same_speakers(stand, resolver, scripts, v3):
    world = stand(World(scripts, v3=v3))
    one = resolver(world, side_by_side=False)
    clips = sorted(world.clips)
    two = resolver(world, side_by_side=True)
    assert two == one and sorted(world.clips) == clips
    assert one['resolution']['status'] == 'resolved'
    by_id = {row[0]: row for row in one['segments']}
    voices = {}
    for index, turns in enumerate(scripts):
        for position, (voice, _, _) in enumerate(turns):
            row = by_id[world.conversation.transcript_segments[sum(map(len, scripts[:index])) + position].id]
            voices.setdefault(voice, set()).add(row[2])
            # The owner's voice is named the owner, the enrolled friend the friend, the third nobody.
            assert (row[4], row[5]) == {'A': (True, None), 'B': (False, 'friend'), 'C': (False, None)}[voice]
    # One speaker number per voice across every unit, and no two voices share one.
    assert all(len(ids) == 1 for ids in voices.values())
    assert len({next(iter(ids)) for ids in voices.values()}) == len(voices)
    # A second pass over the stored cache makes no request and assigns the same speakers, either way.
    for side_by_side in (False, True):
        again = resolver(world, side_by_side=side_by_side, stored=one['stored'][-1])
        assert not world.clips and again['segments'] == one['segments']


@pytest.mark.parametrize(
    'options,fault',
    [
        ({'max_embedding_attempts': 5}, None),
        ({'max_embedding_attempts': 24, 'budget_seconds': 5.0, 'allow_owner_audio_repair': False}, None),
        ({}, ('embed', 'unit-07', ConnectionError('synthetic'))),
        ({}, ('embed', 'unit-07', TimeoutError('synthetic'))),
        ({}, ('audio', 'unit-02', ReferenceUnavailable('skipped_expired'))),
        ({}, ('reference', 'unit-09', ReferenceUnavailable('failed_incomplete_coverage', 'no_job'))),
        ({}, ('fence', 'recording', None)),
    ],
    ids=[
        'allowance',
        'completed_refresh_caps',
        'vector_outage',
        'vector_timeout',
        'audio_expired',
        'unit_without_job',
        'claim_revoked',
    ],
)
def test_the_resolver_abstains_the_same_way(stand, resolver, options, fault):
    world = stand(World(TWELVE, overlapped=OVERLAPPED, v3=True))
    recording = deepcopy(world.recording)
    if fault and fault[0] == 'fence':
        # The claim on the source recording is withdrawn while unit 6 is at the voice-vector service.
        world.pause = lambda kind, unit: (
            world.recording.update(claims=[]) if (kind, unit) == ('embed', 'unit-06') else None
        )
    elif fault:
        world.faults[fault[:2]] = fault[2]
    outcomes = []
    for side_by_side in (False, True):
        world.recording = deepcopy(recording)
        outcomes.append(resolver(world, side_by_side=side_by_side, **options))
    assert outcomes[0] == outcomes[1]
    if fault and fault[0] in ('fence', 'audio') or fault and isinstance(fault[2], ConnectionError):
        assert outcomes[0]['resolution']['status'] == 'unavailable' and not outcomes[0]['stored']
        assert not any(row[4] or row[5] for row in outcomes[0]['segments'])
