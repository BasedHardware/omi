"""Exact PCM is removed before a separately keyed WAL becomes a batch unit."""

from dataclasses import replace
import random
from types import SimpleNamespace

import pytest

from database.batch_pipeline_intake import admit
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline.audio import RATE, audio_unit
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.projection_parts import align_projection_words
from utils.batch_pipeline.wal_overlap import IntakeOverlap, OverlapChanged, pcm, replay, shared_samples

UID = 'synthetic-owner'
NOW = 1_790_000_000


def samples(count, seed):
    return random.Random(seed).randbytes(count * 2)


def test_pcm_overlap_across_bundle_boundaries_and_fractional_alignment():
    prefix, shared, tail = samples(2501, 1), samples(RATE, 2), samples(6001, 3)
    assert shared_samples(shared + tail, prefix + shared, 0) == [(0, RATE)]
    assert shared_samples(prefix + shared, shared + tail, 0) == [(2501, 2501 + RATE)]
    assert shared_samples(shared + tail, prefix + shared, 2 * RATE) == []
    assert shared_samples(b'\0' * RATE * 2, b'\0' * RATE * 2, 0) == []


def test_partial_full_and_concurrent_uploads_share_one_atomic_admission(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_UID_ALLOWLIST', UID)
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '0')
    store, wavs = MemoryStore(), {}
    artifacts = SimpleNamespace(fetch_audio=lambda work: wavs[work.audio_uri])
    first_pcm, shared, last_pcm = samples(RATE // 2, 1), samples(RATE, 2), samples(RATE, 3)
    first_unit = audio_unit(NOW, first_pcm + shared)
    second_unit = audio_unit(NOW + 1, shared + last_pcm)

    def overlap(content, device='device'):
        return IntakeOverlap(store, artifacts, UID, device, 'phone', False, 0, content, NOW)

    def submit(plan, unit):
        sid = plan.content_id
        uri = f'gs://synthetic/{sid}'
        wavs[uri] = unit.wav
        work = replace(
            item(sid, owner=UID),
            capture_at=unit.capture_at,
            duration_seconds=unit.duration_seconds,
            audio_uri=uri,
            privacy_generation=0,
        )
        plan.note(work)
        return admit(
            store,
            [work],
            ProjectionBinding(UID, 'bp_' + sid, sid, (sid,)),
            NOW,
            namespace='test',
            wal_overlap_commit=plan.commit,
        )

    first, racing = overlap('first'), overlap('second')
    assert first.trim(first_unit, 0) == [first_unit]
    assert racing.trim(second_unit, 0) == [second_unit]
    assert submit(first, first_unit)['outcome'] == 'batch'
    with pytest.raises(OverlapChanged):
        submit(racing, second_unit)
    assert ('jobs', 'second') not in store.rows

    retry = overlap('second')
    [remaining] = retry.trim(second_unit, 0)
    assert pcm(remaining.wav) == last_pcm
    assert remaining.capture_at == second_unit.capture_at + 1
    assert list(replay(iter([second_unit]), retry.cuts)) == [remaining]
    assert submit(retry, remaining)['outcome'] == 'batch'

    covered = overlap('third')
    assert covered.trim(second_unit, 0) == []
    store.run(covered.commit)
    assert ('jobs', 'third') not in store.rows
    assert overlap('foreign-device', device='other').trim(second_unit, 0) == [second_unit]


def test_same_clock_point_tokens_share_a_label_and_duplicate_text_collapses():
    words = [
        {'word': 'one', 'timestamp': [1, 1], 'speaker': 'a'},
        {'word': 'one', 'timestamp': [1, 1], 'speaker': 'b'},
        {'word': 'two', 'timestamp': [1, 1], 'speaker': 'b'},
        {'word': 'later', 'timestamp': [2, 2], 'speaker': 'b'},
        {'word': 'voiced', 'timestamp': [2, 3], 'speaker': 'b'},
    ]
    aligned = align_projection_words(words, {'recovery_version': 1}, 'synthetic')
    assert [word['word'] for word in aligned] == ['one', 'two', 'later', 'voiced']
    assert aligned[0]['speaker'] == aligned[1]['speaker'] != aligned[2]['speaker']
    assert aligned[-1] == words[-1]
