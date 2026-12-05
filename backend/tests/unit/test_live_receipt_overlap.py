"""Local worker fixture for duplicate audio across the two admission owners."""

from dataclasses import replace
import random
import struct

import numpy as np
import pytest

from database.batch_pipeline_intake import admit
from diarizer.batch_pipeline_models import StagedAudio
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import live_receipt_overlap as overlap
from utils.batch_pipeline.audio import RATE, audio_unit
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.recovery_disposition import inspect_audio

SWITCH = 'BATCH_IOS_LIVE_RECEIPT_OVERLAP_ENABLED'
NOW = 1750000200
LIVE_START = NOW - 60


def pcm(seed, frames):
    rng = random.Random(seed)
    return struct.pack(f'<{frames}h', *(rng.randint(1, 30000) for _ in range(frames)))


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_UID_ALLOWLIST', 'owner')
    monkeypatch.setenv(SWITCH, 'true')
    monkeypatch.setattr(overlap, '_snapshot', lambda store, read, budget: store.run(read))

    class WorkerFixture:
        def __init__(self):
            self.store = MemoryStore()
            self.originals = {}

        def input(self, kind, data, *, receipt_offset=31, device='ios-device'):
            live = kind == 'live'
            uid, cid = 'owner', 'live-capture' if live else 'wal-capture'
            if live:
                content = 'record-content'
                self.store.rows['conversations', f'{uid}/{cid}'] = {
                    'status': 'completed',
                    'record_lane_owner': 'batch_live_v1',
                    'record_audio_closed': True,
                    'server_batch_only': True,
                    'client_device_id': device,
                    'client_platform': 'ios',
                }
                self.store.rows['jobs', kind] = {
                    'state': 'record_pending',
                    'owner_id': uid,
                    'conversation_id': cid,
                    'record_content_id': content,
                    'privacy_generation': 0,
                }
            else:
                content = 'wal-content'
            # The receipt clock is an estimate. It differs from the native
            # clock by much more than sample/filename timestamp precision.
            start = LIVE_START if live else LIVE_START + receipt_offset
            original = audio_unit(start, data)
            item = WorkItem(
                kind,
                uid,
                start,
                f'gs://test/{kind}#1',
                original.duration_seconds,
                Priority.FRESH,
                conversation_id=cid,
                privacy_generation=0,
                capture_time_trust=None if live else 'untrusted',
            )
            self.originals[item.audio_uri] = original.wav
            binding = ProjectionBinding(
                uid,
                f'bp_{content}',
                content,
                (kind,),
                client_device_id=device,
                client_platform='ios',
                target_conversation_id=cid if live else None,
                record_origin=live,
                native_record=live,
            )
            return item, binding

        def fetch_audio(self, item, **kwargs):
            return self.originals[item.audio_uri]

        def prepare(self, kind, candidate):
            item, binding = candidate
            items, proof = overlap.prepare(self.store, self, [item], binding, NOW, kind=kind)
            return items, binding, proof

        def admit(self, candidate):
            items, binding, proof = candidate
            return admit(self.store, items, binding, NOW, namespace='test_overlap', live_receipt_proof=proof)

        def input_to_stt(self, kind):
            item = WorkItem.from_dict(self.store.rows['jobs', kind])
            original = self.fetch_audio(item)
            gpu = (StagedAudio(self.fetch_audio).decode(item) * 32768).astype('<i2').tobytes()
            provider, _, spans = inspect_audio(
                item, original, vad=lambda data: [{'start': 0, 'end': 1}] if any(data) else []
            )
            assert gpu == provider
            assert bool(spans) == bool(any(gpu))
            return gpu

    return WorkerFixture()


@pytest.mark.parametrize('first', ['live', 'receipt'])
@pytest.mark.parametrize('case', ['full', 'partial', 'different', 'disabled', 'other_device'])
def test_cross_path_worker_input(worker, monkeypatch, first, case):
    shared = pcm(1, 2 * RATE + 113)
    left, right = pcm(2, RATE // 3), pcm(3, RATE // 2)
    if case == 'disabled':
        monkeypatch.delenv(SWITCH)
    source = {
        'live': shared if case != 'partial' else left + shared,
        'receipt': shared + right if case == 'partial' else shared,
    }
    if case == 'different':
        source['receipt'] = pcm(4, len(shared) // 2)
    inputs = {
        kind: worker.input(
            kind,
            data,
            receipt_offset=0 if case == 'different' else 31,
            device='second-phone' if kind == 'receipt' and case == 'other_device' else 'ios-device',
        )
        for kind, data in source.items()
    }
    raw_before = dict(worker.originals)
    second = 'receipt' if first == 'live' else 'live'
    for kind in (first, second):
        proposed = worker.prepare(kind, inputs[kind])
        receipt = worker.admit(proposed)
        assert receipt['outcome'] == 'batch'
        assert worker.admit(worker.prepare(kind, inputs[kind])) == receipt  # Lost ACK.

    assert worker.originals == raw_before
    assert worker.input_to_stt(first) == source[first]
    if case in {'different', 'disabled', 'other_device'}:
        # Disabled reproduction sends both full copies. Distinct audio and
        # exact audio from a different device also remain eligible.
        expected = source[second]
    elif case == 'full':
        expected = bytes(len(shared))
    elif second == 'live':
        expected = left + bytes(len(shared))
    else:
        expected = bytes(len(shared)) + right
    assert worker.input_to_stt(second) == expected

    monkeypatch.delenv(SWITCH, raising=False)
    assert worker.input_to_stt(second) == expected  # Worker retries use the admitted view.


@pytest.mark.parametrize('first', ['live', 'receipt'])
def test_concurrent_plans_retry_against_winning_admission(worker, first):
    shared = pcm(44, RATE * 2)
    inputs = {kind: worker.input(kind, shared) for kind in ('live', 'receipt')}
    a, b = worker.prepare('live', inputs['live']), worker.prepare('receipt', inputs['receipt'])
    winner, stale = (a, b) if first == 'live' else (b, a)
    second = 'receipt' if first == 'live' else 'live'
    worker.admit(winner)
    with pytest.raises(overlap.OverlapChanged):
        worker.admit(stale)
    worker.admit(worker.prepare(second, inputs[second]))
    assert worker.input_to_stt(first) == shared
    assert worker.input_to_stt(second) == bytes(len(shared))


def test_repeated_anchor_is_ambiguous():
    audio = pcm(1, RATE * 2)
    assert overlap.shared_ranges(audio, audio + pcm(5, RATE) + audio) == ()
