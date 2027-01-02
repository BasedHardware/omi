"""Local worker fixture for duplicate audio across the two admission owners."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import random
import struct

import numpy as np
import pytest

from database.batch_pipeline_intake import admit
from diarizer.batch_pipeline_models import StagedAudio
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import live_receipt_overlap as overlap
from utils.batch_pipeline.audio import RATE, audio_unit
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem, WorkResult
from utils.batch_pipeline.recovery_disposition import inspect_audio
from utils.batch_pipeline.scheduler import owner_key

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

        def input(self, kind, data, *, receipt_offset=31, device='ios-device', segment_id=None):
            live = kind == 'live'
            uid = 'owner'
            segment_id = segment_id or kind
            cid = f'{kind}-capture-{segment_id}'
            content = f'{kind}-content-{segment_id}'
            if live:
                self.store.rows['conversations', f'{uid}/{cid}'] = {
                    'status': 'completed',
                    'record_lane_owner': 'batch_live_v1',
                    'record_audio_closed': True,
                    'server_batch_only': True,
                    'client_device_id': device,
                    'client_platform': 'ios',
                }
                self.store.rows['jobs', segment_id] = {
                    'state': 'record_pending',
                    'owner_id': uid,
                    'conversation_id': cid,
                    'record_content_id': content,
                    'privacy_generation': 0,
                }
            # The receipt clock is an estimate. It differs from the native
            # clock by much more than sample/filename timestamp precision.
            start = LIVE_START if live else LIVE_START + receipt_offset
            original = audio_unit(start, data)
            item = WorkItem(
                segment_id,
                uid,
                start,
                f'gs://test/{kind}/{segment_id}#1',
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
                (segment_id,),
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

        def finish(self, segment_id):
            job = self.store.rows['jobs', segment_id]
            job.update(
                state='result_ready',
                result=WorkResult(segment_id, f'gs://test/results/{segment_id}').to_dict(),
            )

        def input_to_stt(self, segment_id):
            item = WorkItem.from_dict(self.store.rows['jobs', segment_id])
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
        if kind == first:
            worker.finish(kind)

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
def test_second_admission_masks_only_a_completed_transcription(worker, first):
    shared = pcm(44, RATE * 2)
    inputs = {kind: worker.input(kind, shared) for kind in ('live', 'receipt')}
    second = 'receipt' if first == 'live' else 'live'
    worker.admit(worker.prepare(first, inputs[first]))
    worker.finish(first)
    prepared = worker.prepare(second, inputs[second])
    assert prepared[0][0].live_receipt_overlap_samples == (0, RATE * 2)
    worker.admit(prepared)
    assert worker.input_to_stt(first) == shared
    assert worker.input_to_stt(second) == bytes(len(shared))


@pytest.mark.parametrize(
    'state', ['ready', 'retry', 'leased', 'provider_pending', 'provider_running', 'allowance_held']
)
def test_incomplete_opposite_job_is_not_a_mask_owner(worker, state):
    shared = pcm(45, RATE * 2)
    live = worker.input('live', shared)
    receipt = worker.input('receipt', shared)
    worker.admit(worker.prepare('live', live))
    job = worker.store.rows['jobs', 'live']
    job.update(state=state)

    proposed = worker.prepare('receipt', receipt)
    assert proposed[0][0].live_receipt_overlap_samples == ()
    worker.admit(proposed)
    assert worker.input_to_stt('receipt') == shared


def test_candidate_state_change_before_admission_drops_the_prepared_mask(worker):
    shared = pcm(46, RATE * 2)
    live = worker.input('live', shared)
    receipt = worker.input('receipt', shared)
    worker.admit(worker.prepare('live', live))
    worker.finish('live')

    prepared = worker.prepare('receipt', receipt)
    assert prepared[0][0].live_receipt_overlap_samples == (0, RATE * 2)
    worker.store.rows['jobs', 'live']['state'] = 'allowance_held'
    with pytest.raises(overlap.OverlapChanged):
        worker.admit(prepared)

    fresh = worker.prepare('receipt', receipt)
    assert fresh[0][0].live_receipt_overlap_samples == ()
    worker.admit(fresh)
    assert worker.input_to_stt('receipt') == shared


def test_masked_candidate_can_prove_its_unmasked_tail(worker):
    shared = pcm(47, RATE * 2)
    tail = pcm(48, RATE * 2)
    receipt_a = worker.input('receipt', shared, segment_id='receipt-a')
    worker.admit(worker.prepare('receipt', receipt_a))
    worker.finish('receipt-a')

    live = worker.input('live', shared + tail, segment_id='live-tail')
    live_plan = worker.prepare('live', live)
    assert live_plan[0][0].live_receipt_overlap_samples == (0, RATE * 2)
    worker.admit(live_plan)
    worker.finish('live-tail')

    receipt_b = worker.input('receipt', tail, receipt_offset=33, segment_id='receipt-b')
    receipt_plan = worker.prepare('receipt', receipt_b)
    assert receipt_plan[0][0].live_receipt_overlap_samples == (0, RATE * 2)
    worker.admit(receipt_plan)

    assert worker.input_to_stt('live-tail') == bytes(len(shared)) + tail
    assert worker.input_to_stt('receipt-b') == bytes(len(tail))


def test_bucket_index_preserves_all_candidates_without_slot_collisions(worker):
    sources = {}
    for index in range(5):
        segment_id = f'receipt-{index}'
        sources[segment_id] = pcm(50 + index, RATE * 2)
        receipt = worker.input('receipt', sources[segment_id], segment_id=segment_id)
        worker.admit(worker.prepare('receipt', receipt))
        worker.finish(segment_id)

    first = worker.input('live', sources['receipt-0'], segment_id='live-index-match')
    indexed = {
        entry['segment_id']
        for (table, key), row in worker.store.rows.items()
        if table == 'projections' and key.startswith('ios-overlap-index-v2-')
        for entry in row.get('entries', [])
    }
    assert indexed == set(sources)

    prepared = worker.prepare('live', first)
    assert prepared[0][0].live_receipt_overlap_samples == (0, RATE * 2)
    worker.admit(prepared)
    assert worker.input_to_stt('live-index-match') == bytes(len(sources['receipt-0']))


def test_full_bucket_index_keeps_existing_hints_and_skips_new_hint(worker):
    receipt = worker.input('receipt', pcm(60, RATE * 2), segment_id='receipt-over-cap')
    item, binding = receipt
    partition = [
        binding.owner_id,
        binding.client_device_id,
        binding.source,
        binding.is_locked,
        binding.privacy_generation,
    ]
    scope = overlap.hashlib.sha256(overlap.json.dumps(partition, separators=(',', ':')).encode()).hexdigest()
    bucket = int((item.capture_at + item.duration_seconds) // overlap.BUCKET_SECONDS)
    key = overlap._hint_key(scope, bucket, 'receipt')
    expires_at = datetime.fromtimestamp(NOW, timezone.utc) + timedelta(hours=1)
    existing = [
        {'segment_id': f'old-{index}', 'conversation_id': 'older-capture', 'expires_at': expires_at}
        for index in range(overlap.MAX_HINTS_PER_BUCKET)
    ]
    worker.store.rows['projections', key] = {
        'owner_id': binding.owner_id,
        'owner_key': owner_key(binding.owner_id),
        'entries': existing,
    }

    worker.admit(worker.prepare('receipt', receipt))

    stored = worker.store.rows['projections', key]['entries']
    assert len(stored) == overlap.MAX_HINTS_PER_BUCKET
    assert {entry['segment_id'] for entry in stored} == {entry['segment_id'] for entry in existing}


def test_reader_accepts_legacy_slot_hints_during_rollout(worker):
    shared = pcm(61, RATE * 2)
    receipt = worker.input('receipt', shared, segment_id='legacy-receipt')
    worker.admit(worker.prepare('receipt', receipt))
    worker.finish('legacy-receipt')

    item, binding = receipt
    partition = [
        binding.owner_id,
        binding.client_device_id,
        binding.source,
        binding.is_locked,
        binding.privacy_generation,
    ]
    scope = overlap.hashlib.sha256(overlap.json.dumps(partition, separators=(',', ':')).encode()).hexdigest()
    bucket = int(item.capture_at // overlap.BUCKET_SECONDS)
    index_key = overlap._hint_key(scope, bucket, 'receipt')
    del worker.store.rows['projections', index_key]
    worker.store.rows['projections', f'ios-overlap-{scope}-{bucket}-receipt-3'] = {
        'owner_id': binding.owner_id,
        'owner_key': owner_key(binding.owner_id),
        'segment_id': item.segment_id,
        'conversation_id': item.conversation_id,
        'expires_at': datetime.fromtimestamp(NOW, timezone.utc) + timedelta(days=1),
    }

    live = worker.input('live', shared)
    prepared = worker.prepare('live', live)
    assert prepared[0][0].live_receipt_overlap_samples == (0, RATE * 2)
    worker.admit(prepared)


def test_repeated_anchor_is_ambiguous():
    audio = pcm(1, RATE * 2)
    assert overlap.shared_ranges(audio, audio + pcm(5, RATE) + audio) == ()


def test_bucket_index_rows_remain_visible_to_conversation_purge():
    from database.batch_pipeline_purge import row_belongs

    index = {
        'owner_id': 'owner',
        'entries': [
            {'segment_id': 'one', 'conversation_id': 'deleted'},
            {'segment_id': 'two', 'conversation_id': 'retained'},
        ],
    }
    assert row_belongs(index, 'deleted')
    assert row_belongs(index, 'retained')
    assert not row_belongs(index, 'unrelated')
