"""Packet-hash WAL coverage verdict (SCA-5807): identity diff, then shadow/enforce/off on the strict path."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import hashlib
import io
import json
import logging
from pathlib import Path
import re
import struct
import threading
import time
from types import SimpleNamespace

import prometheus_client
import pytest
import yaml

from config import record_wal_packet_diff as packet_diff_config
from config.batch_pipeline import Priority
from config.policy import BatchUnitPolicy
from database.record_wal_handoff import HandoffConflict
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.sync.content_id import compute_sync_content_id
from utils.batch_pipeline import (
    live_upload,
    record_lease_append,
    record_wal_metrics,
    record_wal_packet_diff as pd,
    record_wal_sample,
    record_wal_source,
)
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
from utils.batch_pipeline.artifacts import ArtifactStore, ProtectionContext
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.record_wal_alignment import CLOCK_RATE, Packet
from utils.batch_pipeline.source_audio import MAGIC as RECORD_MAGIC
from utils.other.audio_frame_table import FRAME_SCHEMA
from utils.other.raw_audio import WAL_FORMAT

TICKS = 960  # 20 ms at 48 kHz


def _check(_ceiling):
    return 2


def _packets(labels, start=1_000 * 48_000):
    """One Opus-sized packet per label; equal labels are byte-identical packets (silence/DTX)."""
    return [
        Packet(hashlib.sha256(label.encode()).hexdigest(), TICKS, start + i * TICKS, 40)
        for i, label in enumerate(labels)
    ]


def _speech(prefix, count):
    return [f'{prefix}{i}' for i in range(count)]


def _diff(files, runs, admitted=None):
    return pd.diff([(name, 0, wal) for name, wal in files], runs, _check, admitted)


FRAMES = TICKS // 3  # 16 kHz frames per packet: the attestation's unit


def _pack(name, run, generation=1):
    """One live pack as the manifest inventory returns it: (media, manifest, run)."""
    media = SimpleNamespace(name=name, generation=generation, metadata={'sample_rate': '16000'})
    return media, SimpleNamespace(name=name + '.manifest'), run


def _attestation(*slices):
    return {'slices': [{'path': p, 'generation': g, 'first': f * FRAMES, 'count': c * FRAMES} for p, g, f, c in slices]}


# --- the verdict ---------------------------------------------------------------------------


def test_every_packet_present_live_is_matched():
    labels = _speech('a', 30)
    result = _diff([('w1.bin', _packets(labels))], [_packets(labels)])
    assert result.state == 'matched'
    assert result.matched_seconds == pytest.approx(30 * 0.02)
    assert (result.unmatched_seconds, result.unmatched_runs) == (0.0, {})


def test_interior_hole_is_partial_and_names_the_exact_run():
    labels = _speech('a', 30)
    live = _packets(labels)
    wal = _packets(labels)
    # Live lost nothing in time, but packets 12..14 carry different bytes from the phone's copy.
    for index in (12, 13, 14):
        wal[index] = Packet(hashlib.sha256(f'x{index}'.encode()).hexdigest(), TICKS, wal[index].start, 40)
    result = _diff([('w1.bin', wal)], [live])
    assert result.state == 'partial'
    assert result.unmatched_runs == {'w1.bin': ((12, 3),)}
    assert result.unmatched_seconds == pytest.approx(0.06)
    assert result.matched_seconds == pytest.approx(27 * 0.02)


def test_missing_tail_is_partial():
    labels = _speech('a', 30)
    result = _diff([('w1.bin', _packets(labels))], [_packets(labels[:20])])
    assert result.state == 'partial'
    assert result.unmatched_runs == {'w1.bin': ((20, 10),)}


def test_repeated_digest_packets_match_only_along_the_anchored_diagonal():
    labels = _speech('a', 8) + ['silence'] * 25 + _speech('b', 8)
    result = _diff([('w1.bin', _packets(labels))], [_packets(labels)])
    assert result.state == 'matched'
    # A WAL made only of repeated packets has no anchor, so it can never match.
    silent = ['silence'] * 25
    assert _diff([('w1.bin', _packets(silent))], [_packets(silent)]).state == 'unmatched'


def test_silence_beyond_the_live_copy_is_not_matched():
    # Live kept only 5 of the phone's 25 silent packets and then stopped.
    wal = _speech('a', 8) + ['silence'] * 25
    live = _speech('a', 8) + ['silence'] * 5
    result = _diff([('w1.bin', _packets(wal))], [_packets(live)])
    assert result.state == 'partial'
    assert result.unmatched_runs == {'w1.bin': ((13, 20),)}


def test_ambiguous_anchor_never_matches():
    labels = _speech('a', 10)
    # The same speech appears twice in live custody: no unique placement exists.
    live = [_packets(labels), _packets(labels, start=2_000 * 48_000)]
    result = _diff([('w1.bin', _packets(labels))], live)
    assert result.state == 'unmatched'
    assert result.matched_seconds == 0.0
    assert result.unmatched_runs == {'w1.bin': ((0, 10),)}


def test_two_files_cannot_claim_the_same_live_packets():
    labels = _speech('a', 10)
    result = _diff([('w1.bin', _packets(labels)), ('w2.bin', _packets(labels))], [_packets(labels)])
    assert result.state == 'partial'
    assert result.unmatched_runs == {'w2.bin': ((0, 10),)}


def test_a_live_packet_the_record_did_not_admit_is_unmatched():
    # Overlap trimming: the live capture holds packets 20..29, but the record jobs only use 0..19.
    labels = _speech('a', 30)
    admitted = {(0, pos) for pos in range(20)}
    result = _diff([('w1.bin', _packets(labels))], [_packets(labels)], admitted)
    assert result.state == 'partial'
    assert result.unmatched_runs == {'w1.bin': ((20, 10),)}
    assert _diff([('w1.bin', _packets(labels))], [_packets(labels)], set()).state == 'unmatched'


def test_admitted_positions_follow_the_attested_slices_by_object_generation():
    run = _packets(_speech('a', 30))
    budget = pd.ArtifactReadBudget(float('inf'), 1, 1)
    ordered = [_pack('raw-live/u/c/p1', run)]
    covered = pd.admitted_positions(_attestation(('raw-live/u/c/p1', 1, 5, 10))['slices'], ordered, budget)
    assert covered == {(0, pos) for pos in range(5, 15)}
    # A different object generation is a different capture: nothing is admitted.
    assert pd.admitted_positions(_attestation(('raw-live/u/c/p1', 2, 0, 30))['slices'], ordered, budget) == set()


def test_no_live_packets_and_unsupported_files():
    labels = _speech('a', 10)
    assert _diff([('w1.bin', _packets(labels))], []).state == 'no_live_packets'
    assert _diff([('w1.bin', _packets(labels)), ('w2.pcm', [])], [_packets(labels)]).state == 'unsupported'


@pytest.mark.parametrize(
    'error, deadline, state',
    [
        (ArtifactReadLimit('artifact read deadline'), 0.0, 'timed_out'),
        (ArtifactReadLimit('artifact object limit'), float('inf'), 'over_limit'),
        (HandoffConflict('native owner context changed'), float('inf'), 'authority_refused'),
        (OSError('staged file missing'), float('inf'), 'check_failed'),
        # A read that the limit cut off raises the error of its own library.
        (OSError('read timed out'), 0.0, 'timed_out'),
        (HandoffConflict('native owner context changed'), 0.0, 'authority_refused'),
    ],
)
def test_read_failures_degrade_to_a_named_state_without_raising(monkeypatch, error, deadline, state):
    def refused(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(pd.authority_reads, 'authority', refused)
    budget = pd.ArtifactReadBudget(deadline, 1, 1)
    attested = _attestation(('raw-live/u/c/p1', 1, 0, 10))
    assert pd.verdict(['w.bin'], 'u', 'c', 'omi', 'd', object(), budget, attestation=attested).state == state


@pytest.mark.parametrize('attestation', [None, {}, {'slices': []}, {'slices': 'x'}])
def test_without_an_attestation_nothing_is_read_or_matched(monkeypatch, attestation):
    def unexpected(*_args, **_kwargs):
        raise AssertionError('no read without an attestation')

    monkeypatch.setattr(pd.authority_reads, 'authority', unexpected)
    budget = pd.ArtifactReadBudget(float('inf'), 1, 1)
    assert pd.verdict(['w.bin'], 'u', 'c', 'omi', 'd', object(), budget, attestation=attestation).state == (
        'not_attested'
    )


def test_enforce_rechecks_the_live_objects_behind_a_match(monkeypatch):
    labels = _speech('a', 10)
    rechecked = []
    pack = _pack('raw-live/u/c/p1', _packets(labels))

    def inventory(_uid, _cid, _budget, *, versions, **_kwargs):
        versions.append(pack)
        return [pack[2]], False

    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, {}))
    monkeypatch.setattr(pd, 'read_staged_packets', lambda *_args, **_kwargs: [('w.bin', 0, _packets(labels))])
    monkeypatch.setattr(pd, 'read_opus_manifest_inventory', inventory)
    monkeypatch.setattr(pd, 'recheck_manifest_inventory', lambda versions, _budget: rechecked.append(len(versions)))
    budget = pd.ArtifactReadBudget(float('inf'), 1, 1)
    whole = _attestation(('raw-live/u/c/p1', 1, 0, 10))

    def verdict(enforce=False, attestation=whole):
        return pd.verdict(['w.bin'], 'u', 'c', 'omi', 'd', object(), budget, enforce, attestation).state

    assert verdict() == 'matched'
    assert rechecked == []
    assert verdict(True) == 'matched'
    assert rechecked == [1]
    # The record trimmed the last four packets: the live pack holds them, the record does not.
    assert verdict(True, _attestation(('raw-live/u/c/p1', 1, 0, 6))) == 'partial'
    assert rechecked == [1]

    def moved(_versions, _budget):
        raise RuntimeError('generation changed')

    monkeypatch.setattr(pd, 'recheck_manifest_inventory', moved)
    assert verdict(True) == 'check_failed'


# --- the strict path -----------------------------------------------------------------------


class _Tx:
    def __init__(self, rows):
        self.rows = rows

    def get(self, kind, key):
        return dict(self.rows.get((kind, key), {}))

    def put(self, kind, key, value):
        self.rows[(kind, key)] = value

    def check_privacy(self, *_args):
        return None


class _Store:
    def __init__(self):
        self.rows = {('content', 'u1/record'): {'job_id': 'bp_record', 'dispatch_protocol': 'batch_v1'}}

    def run(self, function):
        return function(_Tx(self.rows))


@pytest.fixture
def strict(monkeypatch, tmp_path):
    """A registered record whose decoded PCM comparison always fails, as it does in production."""
    memo: set[str] = set()
    verdicts: list[str] = []
    order: list[str] = []
    wal_path = tmp_path / 'audio_omi_opus_16000_1_fs320_1000.bin'
    wal_path.write_bytes(_make_opus_pack_bytes([bytes((0xF8, i + 1)) for i in range(4)]))

    async def noop(*_args, **_kwargs):
        return None

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '100')
    # The registry's shadow expiry must not turn these tests off on a later date.
    monkeypatch.setitem(packet_diff_config.SHADOW_EXPIRES, packet_diff_config.PACKET_DIFF_MODE_ENV, '2999-01-01')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_WAIT_MEMO', 'true')
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff_enabled', lambda: False)
    monkeypatch.setattr(record_lease_append, 'retain_upload', noop)
    monkeypatch.setattr(record_lease_append, 'rearm_partial', noop)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _store: object())
    pcm = SimpleNamespace(covered=False)

    def covered(*_args):
        order.append('pcm')
        return pcm.covered

    monkeypatch.setattr(live_upload, '_covered', covered)
    monkeypatch.setattr(live_upload, '_upload_identity', lambda _paths: (1, 100))
    monkeypatch.setattr(live_upload, 'cached_coverage_wait', lambda key: key in memo)
    monkeypatch.setattr(live_upload, 'remember_coverage_wait', memo.add)
    monkeypatch.setattr(
        live_upload,
        'durable_status',
        lambda _store, _uid, job_id: {
            'job_id': job_id,
            'status': 'completed',
            'total_files': 1,
            'total_segments': 1,
            'poll_after_ms': 0,
            'lane': 'record',
        },
    )

    def answer(state, *seconds, capture_start=None):
        def verdict(*_args, **_kwargs):
            verdicts.append(state)
            order.append('diff')
            return pd.PacketDiff(state, *seconds, capture_start=capture_start)

        monkeypatch.setattr(pd, 'verdict', verdict)

    store = _Store()

    async def upload():
        return await live_upload._answer_registered_upload(
            store, 'u1', 'c1', 'wal', [str(wal_path)], 'omi', 'd1', {}, 'record', {}, [{'segment_id': 's1'}], None
        )

    async def upload_as(**changes):
        args = dict(prior={}, device='d1', envelope_allowed=True) | changes
        return await live_upload._answer_registered_upload(
            store,
            'u1',
            'c1',
            'wal',
            [str(wal_path)],
            'omi',
            args['device'],
            {},
            'record',
            args['prior'],
            [{'segment_id': 's1'}],
            None,
            envelope_allowed=args['envelope_allowed'],
        )

    return SimpleNamespace(
        answer=answer,
        upload=upload,
        upload_as=upload_as,
        verdicts=verdicts,
        memo=memo,
        store=store,
        order=order,
        pcm=pcm,
        wal_path=wal_path,
    )


def _count(mode, state):
    return record_wal_metrics.packet_diff.labels(mode, state)._value.get()


def _pcm_count(state, pcm):
    return record_wal_metrics.packet_diff_pcm.labels(state, pcm)._value.get()


async def test_shadow_counts_the_verdict_and_keeps_the_503(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    strict.answer('matched')
    before = _count('shadow', 'matched')
    response = await strict.upload()
    assert response.status_code == 503
    assert ('content', 'u1/wal') not in strict.store.rows
    await pd.drain_shadow_tasks()
    assert _count('shadow', 'matched') == before + 1
    assert strict.verdicts == ['matched']
    # Local WAL packets are pre-read before _covered() removes them; network diff runs detached after PCM.
    assert strict.order == ['pcm', 'diff']


async def test_shadow_counts_what_the_pcm_check_answered_beside_the_verdict(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    strict.answer('unmatched')
    strict.pcm.covered = True
    before = _pcm_count('unmatched', 'covered')
    assert (await strict.upload()).status_code == 202
    await pd.drain_shadow_tasks()
    assert _pcm_count('unmatched', 'covered') == before + 1


async def test_enforce_match_answers_without_the_pcm_check(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('matched')
    assert (await strict.upload()).status_code == 202
    assert strict.order == ['diff']


async def test_a_packet_match_keeps_what_an_audit_of_the_release_needs(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('matched', 84.92, 0.0, capture_start=1000.0)
    assert (await strict.upload()).status_code == 202
    assert strict.store.rows[('content', 'u1/wal')]['packet_match'] == {
        'capture_start': 1000.0,
        'file_seconds': 84.92,
        'matched_seconds': 84.92,
    }


async def test_enforce_miss_still_gets_the_pcm_check(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('partial', 59.0, 1.0)
    strict.pcm.covered = True
    assert (await strict.upload()).status_code == 202
    assert strict.order == ['diff', 'pcm']
    # Decoded sound released this copy, so the row must not claim a packet match.
    assert 'packet_match' not in strict.store.rows[('content', 'u1/wal')]


@pytest.mark.parametrize('changes', [{'device': None}, {'envelope_allowed': False}])
async def test_enforce_never_releases_a_copy_outside_its_scope(strict, monkeypatch, changes):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('matched')
    assert (await strict.upload_as(**changes)).status_code == 503
    assert strict.verdicts == []


async def test_enforce_answers_a_match_like_proven_coverage(strict, monkeypatch):
    # A miss memoized before enforcement must not answer without the diff running.
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    strict.answer('partial')
    assert (await strict.upload()).status_code == 503
    await pd.drain_shadow_tasks()
    assert strict.memo, 'shadow memoizes the miss under the plain key'
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('matched')
    response = await strict.upload()
    assert response.status_code == 202
    assert strict.store.rows[('content', 'u1/wal')]['record_content_id'] == 'record'
    assert strict.verdicts == ['partial', 'matched']


@pytest.mark.parametrize('state', ['timed_out', 'check_failed'])
async def test_enforce_does_not_memoize_a_miss_after_a_retryable_state(strict, monkeypatch, state):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer(state)
    response = await strict.upload()
    assert response.status_code == 503
    assert not strict.memo
    assert response.retry_coverage is None, 'a coverage ticket would stop the phone uploading again'
    strict.answer('matched')
    assert (await strict.upload()).status_code == 202


@pytest.mark.parametrize(
    'state', ['partial', 'unmatched', 'no_live_packets', 'unsupported', 'over_limit', 'authority_refused']
)
async def test_enforce_keeps_the_503_for_anything_but_matched(strict, monkeypatch, state):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer(state)
    assert (await strict.upload()).status_code == 503
    assert ('content', 'u1/wal') not in strict.store.rows
    # The negative is memoized under the enforce key: the retry answers without a second diff.
    assert (await strict.upload()).status_code == 503
    assert strict.verdicts == [state]


@pytest.mark.parametrize('mode', ['off', 'bogus'])
async def test_off_does_no_packet_work(strict, monkeypatch, mode):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', mode)

    def forbidden(*_args, **_kwargs):
        raise AssertionError('packet diff read in off mode')

    monkeypatch.setattr(pd, 'read_staged_packets', forbidden)
    monkeypatch.setattr(pd, 'read_opus_manifest_inventory', forbidden)
    monkeypatch.setattr(pd.authority_reads, 'authority', forbidden)
    assert (await strict.upload()).status_code == 503


async def test_mode_is_off_outside_backend_sync_and_outside_the_cohort(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('matched')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '0')
    assert (await strict.upload()).status_code == 503
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '100')
    monkeypatch.setenv('K_SERVICE', 'backend')
    assert (await strict.upload()).status_code == 503
    assert strict.verdicts == []


async def test_busy_slot_skips_and_counts(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    strict.answer('matched')
    before = _count('shadow', 'skipped_busy')
    assert pd._slot.acquire(blocking=False)
    try:
        assert (await strict.upload()).status_code == 503
    finally:
        pd._slot.release()
    assert _count('shadow', 'skipped_busy') == before + 1
    assert strict.verdicts == []
    assert strict.memo, 'shadow changes nothing: the PCM miss is memoized as today'


async def test_the_slot_is_free_again_after_a_verdict(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    strict.answer('matched')
    await strict.upload()
    await pd.drain_shadow_tasks()
    assert pd._slot.acquire(blocking=False)
    pd._slot.release()


async def test_the_strict_path_hands_the_intake_attestation_to_the_diff(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    seen = []

    def verdict(*args, **_kwargs):
        seen.append(args[8])
        return pd.PacketDiff('matched')

    monkeypatch.setattr(pd, 'verdict', verdict)
    attested = _attestation(('raw-live/u1/c1/p1', 1, 0, 10))
    await live_upload._answer_registered_upload(
        strict.store,
        'u1',
        'c1',
        'wal',
        [str(strict.wal_path)],
        'omi',
        'd1',
        {},
        'record',
        {},
        [{'segment_id': 's1'}],
        None,
        attestation=attested,
    )
    await pd.drain_shadow_tasks()
    assert seen == [attested]


def test_only_an_attestation_of_this_revision_and_these_units_is_used():
    attested = {'revision': 3, 'units': ['s1', 's2'], 'slices': [{}]}
    intake = {'segment_ids': ['s1', 's2'], 'wal_duplicate_source_v1': attested}
    row = {'record_upload_revision': 3}
    assert pd.current_attestation(intake, row) is attested
    assert pd.current_attestation(intake, {'record_upload_revision': 4}) is None
    assert pd.current_attestation(intake | {'segment_ids': ['s1']}, row) is None
    assert pd.current_attestation(intake | {'coalesce_group': 'g'}, row) is None
    assert pd.current_attestation({'segment_ids': ['s1', 's2']}, row) is None


async def test_the_enforce_memo_key_keeps_the_coverage_ticket_shape(strict, monkeypatch):
    # The coverage-wait ticket embeds the memo key and only verifies 64 lowercase hex.
    keys = {}
    for mode in ('shadow', 'enforce'):
        monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', mode)
        strict.answer('unmatched')
        strict.memo.clear()
        assert (await strict.upload()).status_code == 503
        await pd.drain_shadow_tasks()
        (keys[mode],) = strict.memo
    assert all(len(key) == 64 and set(key) <= set('0123456789abcdef') for key in keys.values())
    assert keys['shadow'] != keys['enforce']


# --- production blockers: check-time slices, opus-only inventory, raised caps, telemetry ---


class _MemoryBlob:
    def __init__(self, bucket, name):
        self.bucket = bucket
        self.name = name
        self.metadata = {}
        self.generation = 0
        self.metageneration = 0
        self.size = 0
        self.data = b''
        self.chunk_size = None

    def upload_from_file(self, stream, **_kwargs):
        data = stream.read() if hasattr(stream, 'read') else bytes(stream)
        self.data = data
        self.size = len(data)
        self.generation = self.bucket.next_gen()
        self.metageneration = 1
        self.bucket.blobs[self.name] = self

    def reload(self, if_generation_match=None, if_metageneration_match=None, **_kwargs):
        stored = self.bucket.blobs[self.name]
        if if_generation_match is not None and stored.generation != if_generation_match:
            raise RuntimeError('generation mismatch')
        if if_metageneration_match is not None and stored.metageneration != if_metageneration_match:
            raise RuntimeError('metageneration mismatch')
        self.generation = stored.generation
        self.metageneration = stored.metageneration
        self.size = stored.size
        self.metadata = dict(stored.metadata)

    def download_as_bytes(self, if_generation_match=None, if_metageneration_match=None, **_kwargs):
        stored = self.bucket.blobs[self.name]
        if if_generation_match is not None and stored.generation != if_generation_match:
            raise RuntimeError('generation mismatch')
        if if_metageneration_match is not None and stored.metageneration != if_metageneration_match:
            raise RuntimeError('metageneration mismatch')
        return stored.data


class _MemoryBucket:
    def __init__(self, name='omi-private-cloud-sync', page_size=1000):
        self.name = name
        self.page_size = page_size
        self.blobs: dict[str, _MemoryBlob] = {}
        self._gen = 10

    def next_gen(self):
        self._gen += 1
        return self._gen

    def put(self, name, data: bytes, metadata: dict):
        blob = _MemoryBlob(self, name)
        blob.data = data
        blob.size = len(data)
        blob.metadata = dict(metadata)
        blob.generation = self.next_gen()
        blob.metageneration = 1
        self.blobs[name] = blob
        return blob

    def blob(self, name, generation=None):
        existing = self.blobs.get(name)
        if existing is not None:
            copy = _MemoryBlob(self, name)
            copy.generation = existing.generation if generation is None else generation
            copy.metageneration = existing.metageneration
            copy.size = existing.size
            copy.metadata = dict(existing.metadata)
            copy.data = existing.data
            return copy
        return _MemoryBlob(self, name)

    def list_blobs(self, prefix='', page_size=None, **_kwargs):
        matched = [blob for name, blob in sorted(self.blobs.items()) if name.startswith(prefix)]
        step = min(self.page_size, page_size or self.page_size)
        pages = [matched[i : i + step] for i in range(0, len(matched), step)] or [[]]
        return SimpleNamespace(pages=iter(pages), next_page_token=None)


class _MemoryClient:
    def __init__(self, buckets):
        self.buckets = {b.name: b for b in buckets}

    def bucket(self, name):
        return self.buckets[name]


def _make_opus_pack_bytes(packet_payloads: list[bytes]) -> bytes:
    return b''.join(struct.pack('<I', len(p)) + p for p in packet_payloads)


def _add_live_opus_pack(bucket: _MemoryBucket, uid: str, cid: str, pack_id: str, payloads: list[bytes], start: float):
    raw = _make_opus_pack_bytes(payloads)
    media_path = f'raw-live/{uid}/{cid}/{pack_id}/0.bin'
    manifest_path = f'audio-outbox/{uid}/{cid}/{pack_id}/manifest.json'
    media_blob = bucket.put(
        media_path,
        raw,
        {
            'format': WAL_FORMAT,
            'codec': 'opus',
            'sample_rate': '16000',
            'channels': '1',
            'source_layout': 'mono',
            'encrypted': 'false',
            'conversation_id': cid,
            'clock_source': 'server_projected',
            'consent_state': 'private_cloud_sync_enabled',
            'custody_schema': 'audio_custody_v1',
            'sha256': hashlib.sha256(raw).hexdigest(),
        },
    )
    frames = []
    offset = 0
    for idx, payload in enumerate(payloads):
        row_bytes = 4 + len(payload)
        frames.append(
            {
                'sequence': idx,
                'start': round(start + idx * 0.02, 6),
                'samples': 320,
                'gap_before': False,
                'byte_offset': offset,
                'bytes': row_bytes,
                'sha256': hashlib.sha256(payload).hexdigest(),
            }
        )
        offset += row_bytes
    manifest_bytes = json.dumps(
        {
            'schema': 'audio_custody_v1',
            'media': {
                'bucket': bucket.name,
                'path': media_path,
                'generation': str(media_blob.generation),
                'sha256': media_blob.metadata['sha256'],
            },
            'capture': {'format': WAL_FORMAT, 'sample_rate': 16000, 'channels': 1},
            'frames': frames,
        },
        sort_keys=True,
        separators=(',', ':'),
    ).encode()
    bucket.put(
        manifest_path,
        manifest_bytes,
        {
            'format': 'audio-custody-manifest-v1',
            'custody_schema': 'audio_custody_v1',
            'conversation_id': cid,
            'encrypted': 'false',
            'sha256': hashlib.sha256(manifest_bytes).hexdigest(),
        },
    )
    return media_blob


def _add_live_pcm_pack(bucket: _MemoryBucket, uid: str, cid: str, pack_id: str, *, source_layout=None, fmt='pcm16le'):
    codec = 'flac' if fmt == 'flac' else 'pcm16'
    meta = {
        'format': fmt,
        'codec': codec,
        'sample_rate': '16000',
        'channels': '1',
        'encrypted': 'false',
        'conversation_id': cid,
        'clock_source': 'server_projected',
        'consent_state': 'private_cloud_sync_enabled',
        'custody_schema': 'audio_custody_v1',
        'sha256': hashlib.sha256(b'\x00' * 640).hexdigest(),
    }
    if source_layout is not None:
        meta['source_layout'] = source_layout
    bucket.put(f'raw-live/{uid}/{cid}/{pack_id}/0.bin', b'\x00' * 640, meta)
    manifest_bytes = b'{"schema":"audio_custody_v1","frames":[]}'
    bucket.put(
        f'audio-outbox/{uid}/{cid}/{pack_id}/manifest.json',
        manifest_bytes,
        {
            'format': 'audio-custody-manifest-v1',
            'custody_schema': 'audio_custody_v1',
            'conversation_id': cid,
            'encrypted': 'false',
            'sha256': hashlib.sha256(manifest_bytes).hexdigest(),
        },
    )


def _artifact_store(staging_bucket: _MemoryBucket, generation: int = 7) -> ArtifactStore:
    key = hashlib.sha256(b'test-owner-key').digest()
    return ArtifactStore(
        _MemoryClient([staging_bucket]),
        bucket=staging_bucket.name,
        namespace='batch_pipeline_test_diff',
        authorize=lambda _item: ProtectionContext('standard', generation),
        authorize_read=lambda _item, read_budget=None: ProtectionContext('standard', generation),
        key_for_owner=lambda _uid: key,
        register_artifact=lambda *_args, **_kwargs: None,
    )


def _stage_record_job(
    artifacts: ArtifactStore,
    uid: str,
    cid: str,
    segment_id: str,
    capture_at: float,
    duration: float,
    refs: list[dict],
    *,
    generation: int = 7,
    state: str = 'committed',
    magic: bytes = RECORD_MAGIC,
):
    item = WorkItem(
        segment_id=segment_id,
        owner_id=uid,
        capture_at=capture_at,
        audio_uri='record:pending',
        duration_seconds=duration,
        priority=Priority.FRESH,
        conversation_id=cid,
        privacy_generation=generation,
        requires_compute_admission=True,
    )
    payload = (
        magic
        + json.dumps(
            {
                'owner_id': uid,
                'conversation_id': cid,
                'capture_at': capture_at,
                'references': refs,
                'context': {'owner_id': uid, 'conversation_id': cid, 'segment_id': segment_id},
            },
            separators=(',', ':'),
        ).encode()
    )
    uri = artifacts.stage_audio(item, payload, record_origin=True, record_lane_owner='batch_live_v1')
    return {
        'segment_id': segment_id,
        'owner_id': uid,
        'conversation_id': cid,
        'capture_at': capture_at,
        'duration_seconds': duration,
        'priority': int(Priority.FRESH),
        'privacy_generation': generation,
        'state': state,
        'audio_uri': uri,
        'record_origin': True,
    }


def _closed_row():
    return {
        'record_lane_owner': 'batch_live_v1',
        'record_audio_closed': True,
        'record_upload_revision': 3,
    }


def test_check_time_derived_slices_match_intake_attestation_and_respect_overlap_trim(monkeypatch, tmp_path):
    uid, cid = 'u1', 'c1'
    archive = _MemoryBucket('omi-private-cloud-sync')
    staging = _MemoryBucket('omi-staging-test')
    artifacts = _artifact_store(staging, generation=7)
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(pd, 'private_archive_bucket', lambda: archive.name)

    # Pack 1 has 12 packets, Pack 2 has 12 packets; record jobs trimmed the first 3 packets of Pack 1
    # (overlap trim) and skipped Pack 2 packets 8..11 (last 4 packets).
    p1_payloads = [bytes((0xF8, i + 1)) for i in range(12)]
    p2_payloads = [bytes((0xF8, 100 + i)) for i in range(12)]
    b1 = _add_live_opus_pack(archive, uid, cid, 'pack1', p1_payloads, 1000.0)
    b2 = _add_live_opus_pack(archive, uid, cid, 'pack2', p2_payloads, 1000.24)
    # Mix in server-decoded pcm16le (source_layout=None and 'mono') and flac objects in the same folder.
    _add_live_pcm_pack(archive, uid, cid, 'pcm-none', source_layout=None)
    _add_live_pcm_pack(archive, uid, cid, 'pcm-mono', source_layout='mono')
    _add_live_pcm_pack(archive, uid, cid, 'flac-1', source_layout='mono', fmt='flac')

    refs1 = [
        {
            'bucket': archive.name,
            'path': b1.name,
            'generation': b1.generation,
            'offset_frame': 3 * 320,
            'frames': 9 * 320,
            'sample_rate': 16000,
            'metadata': dict(b1.metadata),
        }
    ]
    refs2 = [
        {
            'bucket': archive.name,
            'path': b2.name,
            'generation': b2.generation,
            'offset_frame': 0,
            'frames': 8 * 320,
            'sample_rate': 16000,
            'metadata': dict(b2.metadata),
        }
    ]
    job1 = _stage_record_job(artifacts, uid, cid, 's1', 1000.06, 0.18, refs1)
    job2 = _stage_record_job(artifacts, uid, cid, 's2', 1000.24, 0.16, refs2)

    # Intake-time attestation uses the exact same units/refs.
    units = [(1000.06, 0.18, refs1), (1000.24, 0.16, refs2)]
    staged = [WorkItem.from_dict(job1), WorkItem.from_dict(job2)]
    intake_att = record_wal_source.attest(
        archive.name, uid, cid, _closed_row(), {'record_upload_revision': 3}, units, staged
    )
    assert intake_att is not None

    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, _closed_row()))
    budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)
    derived = pd._derive_slices(uid, cid, 7, _closed_row(), [job1, job2], artifacts, archive.name, budget)
    assert derived == intake_att['slices']

    # Upload all 24 packets: packets 0..2 and 20..23 were trimmed/unadmitted -> must be partial, NEVER matched.
    wal_path = tmp_path / 'audio_omi_opus_16000_1_fs320_1000.bin'
    wal_path.write_bytes(_make_opus_pack_bytes(p1_payloads + p2_payloads))
    via_intake = pd.verdict([str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, attestation=intake_att)
    via_derived = pd.verdict(
        [str(wal_path)],
        uid,
        cid,
        'omi',
        'd1',
        object(),
        budget,
        attestation=None,
        jobs=[job1, job2],
        artifacts=artifacts,
    )
    assert via_derived == via_intake
    assert via_derived.state == 'partial'
    assert via_derived.unmatched_runs == {wal_path.name: ((0, 3), (20, 4))}

    # Upload only the exact admitted slice (packets 3..19): both shadow and enforce derive the
    # same raw-live AAD-authenticated slices and answer matched (SCA-9435: enforce must not
    # exit not_attested when the record has committed OMIRECORD1 manifests covering the upload).
    admitted_wal = tmp_path / 'audio_omi_opus_16000_1_fs320_1001.bin'
    admitted_wal.write_bytes(_make_opus_pack_bytes(p1_payloads[3:] + p2_payloads[:8]))
    matched_intake = pd.verdict([str(admitted_wal)], uid, cid, 'omi', 'd1', object(), budget, attestation=intake_att)
    matched_derived = pd.verdict(
        [str(admitted_wal)],
        uid,
        cid,
        'omi',
        'd1',
        object(),
        budget,
        enforce=False,
        attestation=None,
        jobs=[job1, job2],
        artifacts=artifacts,
    )
    assert matched_derived == matched_intake
    assert matched_derived.state == 'matched'

    enforced_derived = pd.verdict(
        [str(admitted_wal)],
        uid,
        cid,
        'omi',
        'd1',
        object(),
        budget,
        enforce=True,
        attestation=None,
        jobs=[job1, job2],
        artifacts=artifacts,
    )
    assert enforced_derived == matched_intake
    assert enforced_derived.state == 'matched'

    called_factory = False

    def _trace_factory():
        nonlocal called_factory
        called_factory = True
        return artifacts

    enforced = asyncio.run(
        pd.evaluate(
            mode='enforce',
            uid=uid,
            cid=cid,
            source='omi',
            device='d1',
            paths=[str(admitted_wal)],
            store=object(),
            attestation=None,
            jobs=[job1, job2],
            artifacts_factory=_trace_factory,
        )
    )
    assert enforced.state == 'matched'
    assert called_factory is True

    # Enforce still refuses when jobs are uncommitted, overlap-masked or coalesced,
    # and when the staged OMIRECORD1 manifest is tampered — the same closed-fail
    # checks the shadow path uses.
    uncommitted = {**job1, 'state': 'provider_pending'}
    assert pd.verdict(
        [str(admitted_wal)],
        uid,
        cid,
        'omi',
        'd1',
        object(),
        budget,
        enforce=True,
        attestation=None,
        jobs=[uncommitted, job2],
        artifacts=artifacts,
    ) == pd.PacketDiff('not_attested')
    overlap_masked = {**job2, 'live_receipt_overlap_samples': [0, 320]}
    assert pd.verdict(
        [str(admitted_wal)],
        uid,
        cid,
        'omi',
        'd1',
        object(),
        budget,
        enforce=True,
        attestation=None,
        jobs=[job1, overlap_masked],
        artifacts=artifacts,
    ) == pd.PacketDiff('not_attested')
    assert pd.verdict(
        [str(admitted_wal)],
        uid,
        cid,
        'omi',
        'd1',
        object(),
        budget,
        enforce=True,
        attestation=None,
        jobs=[job1, job2],
        artifacts=artifacts,
        coalesced=True,
    ) == pd.PacketDiff('not_attested')
    non_manifest_job = _stage_record_job(artifacts, uid, cid, 's-wav', 1000.06, 0.18, refs1, magic=b'RIFF')
    assert pd.verdict(
        [str(admitted_wal)],
        uid,
        cid,
        'omi',
        'd1',
        object(),
        budget,
        enforce=True,
        attestation=None,
        jobs=[non_manifest_job, job2],
        artifacts=artifacts,
    ) == pd.PacketDiff('not_attested')


@pytest.mark.parametrize(
    ('row_patch', 'job_patch', 'kwargs'),
    [
        ({'record_audio_closed': False}, {}, {}),
        ({'record_audio_partial': True}, {}, {}),
        ({'record_upload_failed': True}, {}, {}),
        ({'record_wal_handoff_present': True}, {}, {}),
        ({}, {'state': 'result_ready'}, {}),
        ({}, {'state': 'quarantine_parked'}, {}),
        ({}, {'state': 'provider_pending'}, {}),
        ({}, {'state': 'dead'}, {}),
        ({}, {'privacy_generation': 99}, {}),
        ({}, {'owner_id': 'other'}, {}),
        ({}, {'conversation_id': 'other'}, {}),
        ({}, {'artifact_disposition': {'state': 'missing'}}, {}),
        ({}, {'live_receipt_overlap_samples': [0, 320]}, {}),
        ({}, {}, {'coalesced': True}),
    ],
)
def test_check_time_derivation_fails_closed_for_incomplete_or_untrusted_records(
    monkeypatch, tmp_path, row_patch, job_patch, kwargs
):
    uid, cid = 'u1', 'c1'
    archive = _MemoryBucket('omi-private-cloud-sync')
    staging = _MemoryBucket('omi-staging-test')
    artifacts = _artifact_store(staging, generation=7)
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(pd, 'private_archive_bucket', lambda: archive.name)

    payloads = [bytes((0xF8, i + 1)) for i in range(8)]
    b1 = _add_live_opus_pack(archive, uid, cid, 'pack1', payloads, 1000.0)
    refs = [
        {'bucket': archive.name, 'path': b1.name, 'generation': b1.generation, 'offset_frame': 0, 'frames': 8 * 320}
    ]
    job = _stage_record_job(artifacts, uid, cid, 's1', 1000.0, 0.16, refs) | job_patch
    row = _closed_row() | row_patch

    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, row))
    wal_path = tmp_path / 'audio_omi_opus_16000_1_fs320_1000.bin'
    wal_path.write_bytes(_make_opus_pack_bytes(payloads))
    budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)
    result = pd.verdict(
        [str(wal_path)],
        uid,
        cid,
        'omi',
        'd1',
        object(),
        budget,
        jobs=[job],
        artifacts=artifacts,
        **kwargs,
    )
    assert result.state == 'not_attested'


def test_check_time_derivation_rejects_non_manifest_and_chunks_only_and_enforces_job_cap(monkeypatch, tmp_path):
    uid, cid = 'u1', 'c1'
    archive = _MemoryBucket('omi-private-cloud-sync')
    staging = _MemoryBucket('omi-staging-test')
    artifacts = _artifact_store(staging, generation=7)
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(pd, 'private_archive_bucket', lambda: archive.name)
    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, _closed_row()))

    payloads = [bytes((0xF8, i + 1)) for i in range(8)]
    b1 = _add_live_opus_pack(archive, uid, cid, 'pack1', payloads, 1000.0)
    wal_path = tmp_path / 'audio_omi_opus_16000_1_fs320_1000.bin'
    wal_path.write_bytes(_make_opus_pack_bytes(payloads))
    budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)

    # Non-OMIRECORD1 staged blob (e.g. raw WAV) -> not_attested.
    non_manifest = _stage_record_job(artifacts, uid, cid, 's-wav', 1000.0, 0.16, [], magic=b'RIFF')
    assert (
        pd.verdict(
            [str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, jobs=[non_manifest], artifacts=artifacts
        ).state
        == 'not_attested'
    )

    # Job referencing chunks/ in shadow mode derives a capture-time window and matches without reading chunks/.
    chunks_only = _stage_record_job(
        artifacts,
        uid,
        cid,
        's-chunk',
        1000.0,
        0.16,
        [
            {
                'bucket': archive.name,
                'path': f'chunks/{uid}/{cid}/1000.000.opus.enc',
                'generation': 1,
                'start_frame': 0,
                'frames': 8 * 320,
            }
        ],
    )
    assert (
        pd.verdict(
            [str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, jobs=[chunks_only], artifacts=artifacts
        ).state
        == 'matched'
    )
    # enforce=True now also matches a chunks/-only committed OMIRECORD1 record: the derived
    # chunk_window carries the same AAD-authenticated custody as a raw-live slice, and 91.8%
    # of live prod intakes reference only chunks/ (SCA-9435 F1).
    assert (
        pd.verdict(
            [str(wal_path)],
            uid,
            cid,
            'omi',
            'd1',
            object(),
            budget,
            enforce=True,
            jobs=[chunks_only],
            artifacts=artifacts,
        ).state
        == 'matched'
    )

    # Mixed chunks/ + raw-live/ -> merges both admitted windows/slices cleanly.
    mixed = _stage_record_job(
        artifacts,
        uid,
        cid,
        's-mix',
        1000.0,
        0.16,
        [
            {
                'bucket': archive.name,
                'path': f'chunks/{uid}/{cid}/1000.000.opus.enc',
                'generation': 1,
                'start_frame': 0,
                'frames': 4 * 320,
            },
            {
                'bucket': archive.name,
                'path': b1.name,
                'generation': b1.generation,
                'offset_frame': 4 * 320,
                'frames': 4 * 320,
            },
        ],
    )
    assert (
        pd.verdict([str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, jobs=[mixed], artifacts=artifacts).state
        == 'matched'
    )

    # Too many jobs -> over_limit.
    monkeypatch.setattr(pd, 'MAX_DERIVED_JOBS', 1)
    assert (
        pd.verdict(
            [str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, jobs=[mixed, mixed], artifacts=artifacts
        ).state
        == 'over_limit'
    )


def test_opus_inventory_handles_many_packs_with_pcm16le_and_keeps_strict_checks(monkeypatch, tmp_path):
    uid, cid = 'u1', 'c1'
    # Force multi-page GCS listing (page_size=7) with 12 Opus packs + 15 pcm16le objects (> old MAX_PACKS=6).
    archive = _MemoryBucket('omi-private-cloud-sync', page_size=7)
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, _closed_row()))

    all_payloads = []
    slices = []
    for pack_idx in range(12):
        payloads = [bytes((0xF8, (pack_idx * 4 + j) % 200 + 1)) for j in range(4)]
        all_payloads.extend(payloads)
        blob = _add_live_opus_pack(archive, uid, cid, f'op-{pack_idx:02d}', payloads, 1000.0 + pack_idx * 0.08)
        slices.append({'path': blob.name, 'generation': blob.generation, 'first': 0, 'count': 4 * 320})
        _add_live_pcm_pack(archive, uid, cid, f'pcm-{pack_idx:02d}', source_layout=None)
    _add_live_pcm_pack(archive, uid, cid, 'pcm-extra-1', source_layout=None)
    _add_live_pcm_pack(archive, uid, cid, 'pcm-extra-2', source_layout='mono')
    _add_live_pcm_pack(archive, uid, cid, 'pcm-extra-3', source_layout=None)

    wal_path = tmp_path / 'audio_omi_opus_16000_1_fs320_1000.bin'
    wal_path.write_bytes(_make_opus_pack_bytes(all_payloads))
    budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)
    result = pd.verdict([str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, attestation={'slices': slices})
    assert result.state == 'matched'

    # An Opus pack missing source_layout='mono' MUST still fail closed (check_failed), never bypass strict checks.
    bad_blob = archive.blobs[f'raw-live/{uid}/{cid}/op-00/0.bin']
    bad_blob.metadata.pop('source_layout')
    assert (
        pd.verdict([str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, attestation={'slices': slices}).state
        == 'check_failed'
    )

    # Conflicting metadata (format=WAL_FORMAT, codec='pcm16', no source_layout) MUST NOT be skipped as pcm16le.
    bad_blob.metadata['codec'] = 'pcm16'
    assert (
        pd.verdict([str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, attestation={'slices': slices}).state
        == 'check_failed'
    )

    # Exceeding MAX_PACKS or MAX_LISTED_OBJECTS returns over_limit.
    bad_blob.metadata['source_layout'] = 'mono'
    monkeypatch.setattr(pd, 'MAX_PACKS', 5)
    assert (
        pd.verdict([str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, attestation={'slices': slices}).state
        == 'over_limit'
    )

    # Only pcm16le objects in raw-live/ -> no_live_packets.
    pcm_only = _MemoryBucket('omi-private-cloud-sync')
    _add_live_pcm_pack(pcm_only, uid, cid, 'pcm-only', source_layout=None)
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: pcm_only)
    monkeypatch.setattr(pd, 'MAX_PACKS', 128)
    assert (
        pd.verdict([str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, attestation={'slices': slices}).state
        == 'no_live_packets'
    )


async def test_shadow_counts_matched_partial_unmatched_separately_and_exports_scraped_telemetry(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    for state in ('matched', 'partial', 'unmatched'):
        strict.memo.clear()
        strict.answer(state)
        before_state = _count('shadow', state)
        before_pcm = _pcm_count(state, 'miss')
        before_dur = record_wal_metrics.packet_diff_duration_seconds._sum.get()
        before_bytes = record_wal_metrics.packet_diff_fetch_bytes_hist._sum.get()
        response = await strict.upload()
        assert response.status_code == 503
        await pd.drain_shadow_tasks()
        assert _count('shadow', state) == before_state + 1
        assert _pcm_count(state, 'miss') == before_pcm + 1
        assert record_wal_metrics.packet_diff_duration_seconds._sum.get() >= before_dur
        assert record_wal_metrics.packet_diff_fetch_bytes_hist._sum.get() >= before_bytes

    # Verify GMP sync scrape profiles retain all packet_diff metric samples (counters + histograms).
    backend_dir = Path(__file__).resolve().parents[2]
    exported = prometheus_client.generate_latest().decode()
    for profile_name in ('cloud_run_gmp_sync.yaml', 'cloud_run_gmp_backend_sync.yaml'):
        rules = yaml.safe_load((backend_dir / 'deploy' / profile_name).read_text())['spec']['endpoints'][0][
            'metricRelabeling'
        ]
        matched_names = set()
        for line in exported.splitlines():
            if not line.startswith('omi_record_wal_handoff_packet_diff_') or line.startswith('#'):
                continue
            metric_name = line.split('{', 1)[0].split(' ', 1)[0]
            if metric_name.endswith('_created'):
                continue
            matched_names.add(metric_name)
            for rule in rules:
                if rule['sourceLabels'] == ['__name__']:
                    assert bool(re.fullmatch(rule['regex'], metric_name)) == (rule['action'] == 'keep'), (
                        profile_name,
                        metric_name,
                    )
        assert {
            'omi_record_wal_handoff_packet_diff_total',
            'omi_record_wal_handoff_packet_diff_duration_seconds_bucket',
            'omi_record_wal_handoff_packet_diff_duration_seconds_count',
            'omi_record_wal_handoff_packet_diff_duration_seconds_sum',
            'omi_record_wal_handoff_packet_diff_manifest_bytes_bucket',
            'omi_record_wal_handoff_packet_diff_manifest_bytes_count',
            'omi_record_wal_handoff_packet_diff_manifest_bytes_sum',
        } <= matched_names


def test_shadow_expires_after_seven_days_and_defaults_to_shadow_at_10_percent(monkeypatch):
    assert packet_diff_config.SHADOW_EXPIRES[packet_diff_config.PACKET_DIFF_MODE_ENV] == '2026-12-16'
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.delenv('RECORD_WAL_PACKET_DIFF_MODE', raising=False)
    monkeypatch.delenv('RECORD_WAL_PACKET_DIFF_PERCENT', raising=False)

    class _ClockBefore(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 15, 12, 0, tzinfo=tz or timezone.utc)

    monkeypatch.setattr(packet_diff_config, 'datetime', _ClockBefore)
    modes = [packet_diff_config.packet_diff_mode(f'user-{i}') for i in range(200)]
    assert 'shadow' in modes
    assert 'enforce' not in modes
    assert 5 <= modes.count('shadow') <= 40

    class _ClockExpired(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 16, 0, 0, tzinfo=tz or timezone.utc)

    monkeypatch.setattr(packet_diff_config, 'datetime', _ClockExpired)
    assert all(packet_diff_config.packet_diff_mode(f'user-{i}') == 'off' for i in range(50))


async def test_registered_record_response_end_to_end_check_time_shadow_counts_without_releasing(monkeypatch, tmp_path):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '100')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_WAIT_MEMO', 'false')
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff_enabled', lambda: False)
    monkeypatch.setitem(packet_diff_config.SHADOW_EXPIRES, packet_diff_config.PACKET_DIFF_MODE_ENV, '2999-01-01')

    async def noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(record_lease_append, 'retain_upload', noop)
    monkeypatch.setattr(record_lease_append, 'rearm_partial', noop)

    uid, cid = 'u1', 'c1'
    archive = _MemoryBucket('omi-private-cloud-sync')
    staging = _MemoryBucket('omi-staging-test')
    artifacts = _artifact_store(staging, generation=7)
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(pd, 'private_archive_bucket', lambda: archive.name)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _store: artifacts)
    monkeypatch.setattr(live_upload, '_covered', lambda *_args: False)

    payloads = [bytes((0xF8, i + 1)) for i in range(8)]
    b1 = _add_live_opus_pack(archive, uid, cid, 'pack1', payloads, 1000.0)
    _add_live_pcm_pack(archive, uid, cid, 'pcm-1', source_layout=None)
    refs = [
        {'bucket': archive.name, 'path': b1.name, 'generation': b1.generation, 'offset_frame': 0, 'frames': 8 * 320}
    ]
    job = _stage_record_job(artifacts, uid, cid, 's1', 1000.0, 0.16, refs)

    content, _ = live_upload.record_identity(uid, cid)
    store = MemoryStore()
    store.privacy_generation = 7
    store.rows['intakes', 'bp_' + content] = {'segment_ids': ['s1']}
    store.rows['jobs', 's1'] = job
    store.rows['content', f'{uid}/{content}'] = {'dispatch_protocol': 'batch_v1', 'job_id': 'bp_' + content}
    row = _closed_row() | {'source': 'omi', 'client_device_id': 'd1'}
    store.rows['conversations', f'{uid}/{cid}'] = row
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    monkeypatch.setattr(
        pd.authority_reads,
        'authority',
        lambda _store, _uid, _cid, _source, _device, _budget, _reads, expected_generation=None: (7, row),
    )

    wal_path = tmp_path / 'audio_omi_opus_16000_1_fs320_1000.bin'
    wal_path.write_bytes(_make_opus_pack_bytes(payloads))
    before = _count('shadow', 'matched')
    response = await live_upload.registered_record_response(
        uid=uid,
        conversation_id=cid,
        content_id=compute_sync_content_id(uid, [wal_path]),
        paths=[str(wal_path)],
        source='omi',
        client_device_id='d1',
        loaded_conversation=row,
        policy=BatchUnitPolicy(batch_enabled=True, live_admission_enabled=True, live_record_enabled=True),
    )
    assert response.status_code == 503
    await pd.drain_shadow_tasks()
    assert _count('shadow', 'matched') == before + 1

    # Coalesced intake must fail closed to not_attested.
    store.rows['intakes', 'bp_' + content] = {'segment_ids': ['s1'], 'coalesce_group': 'g1'}
    before_unattested = _count('shadow', 'not_attested')
    response2 = await live_upload.registered_record_response(
        uid=uid,
        conversation_id=cid,
        content_id=compute_sync_content_id(uid, [wal_path]),
        paths=[str(wal_path)],
        source='omi',
        client_device_id='d1',
        loaded_conversation=row,
        policy=BatchUnitPolicy(batch_enabled=True, live_admission_enabled=True, live_record_enabled=True),
    )
    assert response2.status_code == 503
    await pd.drain_shadow_tasks()
    assert _count('shadow', 'not_attested') == before_unattested + 1


# --- shadow chunks/ capture windows, zero-sample diagnostic rows, parallel GCS, detached shadow ---


def _add_custom_opus_pack(
    bucket: _MemoryBucket,
    uid: str,
    cid: str,
    pack_id: str,
    entries: list[tuple[bytes, int, float]],
    *,
    frame_schema: str | None = None,
    media_size_override: int | None = None,
):
    """Build a raw-live Opus pack with explicit (payload, samples, start) entries."""
    raw = _make_opus_pack_bytes([payload for payload, _, _ in entries])
    media_path = f'raw-live/{uid}/{cid}/{pack_id}/0.bin'
    manifest_path = f'audio-outbox/{uid}/{cid}/{pack_id}/manifest.json'
    media_meta = {
        'format': WAL_FORMAT,
        'codec': 'opus',
        'sample_rate': '16000',
        'channels': '1',
        'source_layout': 'mono',
        'encrypted': 'false',
        'conversation_id': cid,
        'clock_source': 'server_projected',
        'consent_state': 'private_cloud_sync_enabled',
        'custody_schema': 'audio_custody_v1',
        'sha256': hashlib.sha256(raw).hexdigest(),
    }
    if frame_schema is not None:
        media_meta['frame_schema'] = frame_schema
    media_blob = bucket.put(media_path, raw, media_meta)
    if media_size_override is not None:
        media_blob.size = media_size_override
    frames = []
    offset = 0
    previous_end = None
    for idx, (payload, samples, start) in enumerate(entries):
        row_bytes = 4 + len(payload)
        gap_before = previous_end is not None and abs(start - previous_end) > 0.002
        frames.append(
            {
                'sequence': idx,
                'start': start,
                'samples': samples,
                'gap_before': gap_before,
                'byte_offset': offset,
                'bytes': row_bytes,
                'sha256': hashlib.sha256(payload).hexdigest(),
            }
        )
        offset += row_bytes
        previous_end = start + samples / 16000
    capture_meta: dict[str, object] = {'format': WAL_FORMAT, 'sample_rate': 16000, 'channels': 1}
    if frame_schema is not None:
        capture_meta['frame_schema'] = frame_schema
    manifest_bytes = json.dumps(
        {
            'schema': 'audio_custody_v1',
            'media': {
                'bucket': bucket.name,
                'path': media_path,
                'generation': str(media_blob.generation),
                'sha256': media_blob.metadata['sha256'],
            },
            'capture': capture_meta,
            'frames': frames,
        },
        sort_keys=True,
        separators=(',', ':'),
    ).encode()
    bucket.put(
        manifest_path,
        manifest_bytes,
        {
            'format': 'audio-custody-manifest-v1',
            'custody_schema': 'audio_custody_v1',
            'conversation_id': cid,
            'encrypted': 'false',
            'sha256': hashlib.sha256(manifest_bytes).hexdigest(),
        },
    )
    return media_blob


def test_shadow_chunks_windows_matched_partial_unmatched_and_mixed_zero_chunk_reads(monkeypatch, tmp_path):
    uid, cid = 'u1', 'c1'
    archive = _MemoryBucket('omi-private-cloud-sync')
    staging = _MemoryBucket('omi-staging-test')
    artifacts = _artifact_store(staging, generation=7)
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(pd, 'private_archive_bucket', lambda: archive.name)
    monkeypatch.setattr(pd, 'derived_audio_bucket', lambda: 'omi-derived-audio')
    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, _closed_row()))

    # Spy on archive.list_blobs and archive.blob to prove zero chunks/ GCS reads occur.
    orig_list = archive.list_blobs
    orig_blob = archive.blob

    def guarded_list(prefix='', **kwargs):
        assert not prefix.startswith('chunks/'), f'unexpected chunks/ list: {prefix}'
        return orig_list(prefix=prefix, **kwargs)

    def guarded_blob(name, **kwargs):
        assert not name.startswith('chunks/'), f'unexpected chunks/ blob read: {name}'
        return orig_blob(name, **kwargs)

    monkeypatch.setattr(archive, 'list_blobs', guarded_list)
    monkeypatch.setattr(archive, 'blob', guarded_blob)

    p1_payloads = [bytes((0xF8, i + 1)) for i in range(10)]
    p2_payloads = [bytes((0xF8, 100 + i)) for i in range(10)]
    _add_live_opus_pack(archive, uid, cid, 'pack1', p1_payloads, 1000.0)
    b2 = _add_live_opus_pack(archive, uid, cid, 'pack2', p2_payloads, 1000.20)
    budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)

    # 1. matched: chunks/ ref in derived_audio_bucket covers packets 2..9 (0.04..0.20).
    job_matched = _stage_record_job(
        artifacts,
        uid,
        cid,
        's-matched',
        1000.04,
        0.16,
        [
            {
                'bucket': 'omi-derived-audio',
                'path': f'chunks/{uid}/{cid}/1000.040.opus.enc',
                'generation': 1,
                'start_frame': 0,
                'frames': 8 * 320,
                'sample_rate': 16000,
            }
        ],
    )
    wal_matched = tmp_path / 'audio_omi_opus_16000_1_fs320_1000.bin'
    wal_matched.write_bytes(_make_opus_pack_bytes(p1_payloads[2:]))
    assert (
        pd.verdict(
            [str(wal_matched)], uid, cid, 'omi', 'd1', object(), budget, jobs=[job_matched], artifacts=artifacts
        ).state
        == 'matched'
    )

    # 2. partial: WAL has packets 0..9, but chunks/ window only covers packets 2..7 -> packets 0..1 and 8..9 excluded.
    job_partial = _stage_record_job(
        artifacts,
        uid,
        cid,
        's-partial',
        1000.0,
        0.16,
        [
            {
                'bucket': archive.name,
                'path': f'chunks/{uid}/{cid}/1000.040.opus.enc',
                'generation': 1,
                'start_frame': 2 * 320,
                'frames': 6 * 320,
            }
        ],
    )
    wal_full_p1 = tmp_path / 'audio_omi_opus_16000_1_fs320_1001.bin'
    wal_full_p1.write_bytes(_make_opus_pack_bytes(p1_payloads))
    res_partial = pd.verdict(
        [str(wal_full_p1)], uid, cid, 'omi', 'd1', object(), budget, jobs=[job_partial], artifacts=artifacts
    )
    assert res_partial.state == 'partial'
    assert res_partial.unmatched_runs == {wal_full_p1.name: ((0, 2), (8, 2))}

    # 3. unmatched: WAL has pack2 packets (1000.20..1000.40), chunks/ window only covers pack1 (1000.00..1000.20).
    wal_p2 = tmp_path / 'audio_omi_opus_16000_1_fs320_1002.bin'
    wal_p2.write_bytes(_make_opus_pack_bytes(p2_payloads))
    job_p1 = _stage_record_job(
        artifacts,
        uid,
        cid,
        's-p1',
        1000.0,
        0.20,
        [
            {
                'bucket': archive.name,
                'path': f'chunks/{uid}/{cid}/1000.000.opus.enc',
                'generation': 1,
                'start_frame': 0,
                'frames': 10 * 320,
            }
        ],
    )
    assert (
        pd.verdict([str(wal_p2)], uid, cid, 'omi', 'd1', object(), budget, jobs=[job_p1], artifacts=artifacts).state
        == 'unmatched'
    )

    # 4. mixed chunks/ + uncovered raw-live/ tail across two jobs merges both cleanly.
    job_tail = _stage_record_job(
        artifacts,
        uid,
        cid,
        's-tail',
        1000.20,
        0.20,
        [
            {
                'bucket': archive.name,
                'path': b2.name,
                'generation': b2.generation,
                'offset_frame': 0,
                'frames': 10 * 320,
            }
        ],
    )
    wal_both = tmp_path / 'audio_omi_opus_16000_1_fs320_1003.bin'
    wal_both.write_bytes(_make_opus_pack_bytes(p1_payloads + p2_payloads))
    assert (
        pd.verdict(
            [str(wal_both)], uid, cid, 'omi', 'd1', object(), budget, jobs=[job_p1, job_tail], artifacts=artifacts
        ).state
        == 'matched'
    )

    # 5. enforce=True derives the same chunk_window slices shadow does and matches a committed
    # chunks/-only record (SCA-9435 F1: 91.8% of live prod intakes only reference chunks/).
    assert (
        pd.verdict(
            [str(wal_matched)],
            uid,
            cid,
            'omi',
            'd1',
            object(),
            budget,
            enforce=True,
            jobs=[job_matched],
            artifacts=artifacts,
        ).state
        == 'matched'
    )
    derived_chunk_slices = pd._derive_slices(uid, cid, 7, _closed_row(), [job_matched], artifacts, archive.name, budget)
    assert derived_chunk_slices and derived_chunk_slices[0]['kind'] == 'chunk_window'
    assert (
        pd.verdict(
            [str(wal_matched)],
            uid,
            cid,
            'omi',
            'd1',
            object(),
            budget,
            enforce=True,
            attestation={'slices': derived_chunk_slices},
        ).state
        == 'matched'
    )


def test_enforce_mode_chunks_window_rejects_tampered_uncommitted_overlap_bad_bucket_refs(monkeypatch, tmp_path):
    """SCA-9435 F1: enforce=True derives the same chunk_window slices shadow does, so the
    rejection contract must hold identically for chunks/ refs — a tampered OMIRECORD1 manifest,
    an uncommitted or overlap-masked job, and an out-of-allowlist bucket all fail closed as
    not_attested, exactly as they do for raw-live/ refs.
    """
    uid, cid = 'u1', 'c1'
    archive = _MemoryBucket('omi-private-cloud-sync')
    staging = _MemoryBucket('omi-staging-test')
    artifacts = _artifact_store(staging, generation=7)
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(pd, 'private_archive_bucket', lambda: archive.name)
    monkeypatch.setattr(pd, 'derived_audio_bucket', lambda: 'omi-derived-audio')
    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, _closed_row()))

    payloads = [bytes((0xF8, i + 1)) for i in range(8)]
    _add_live_opus_pack(archive, uid, cid, 'pack1', payloads, 1000.0)
    wal_path = tmp_path / 'audio_omi_opus_16000_1_fs320_1000.bin'
    wal_path.write_bytes(_make_opus_pack_bytes(payloads))
    budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)

    def chunk_ref(**patch):
        base = {
            'bucket': archive.name,
            'path': f'chunks/{uid}/{cid}/1000.000.opus.enc',
            'generation': 1,
            'start_frame': 0,
            'frames': 8 * 320,
            'sample_rate': 16000,
        }
        return base | patch

    # Baseline: a committed chunks/ record matches under enforce.
    baseline = _stage_record_job(artifacts, uid, cid, 's-ok', 1000.0, 0.16, [chunk_ref()])
    assert (
        pd.verdict(
            [str(wal_path)],
            uid,
            cid,
            'omi',
            'd1',
            object(),
            budget,
            enforce=True,
            jobs=[baseline],
            artifacts=artifacts,
        ).state
        == 'matched'
    )

    # Uncommitted job -> not_attested.
    uncommitted = {**baseline, 'state': 'provider_pending'}
    assert (
        pd.verdict(
            [str(wal_path)],
            uid,
            cid,
            'omi',
            'd1',
            object(),
            budget,
            enforce=True,
            jobs=[uncommitted],
            artifacts=artifacts,
        ).state
        == 'not_attested'
    )

    # Overlap-masked job -> not_attested (never even enters derivation).
    overlap_masked = {**baseline, 'live_receipt_overlap_samples': [0, 320]}
    assert (
        pd.verdict(
            [str(wal_path)],
            uid,
            cid,
            'omi',
            'd1',
            object(),
            budget,
            enforce=True,
            jobs=[overlap_masked],
            artifacts=artifacts,
        ).state
        == 'not_attested'
    )

    # Bad bucket (outside {private_archive_bucket(), derived_audio_bucket()}) -> not_attested.
    bad_bucket = _stage_record_job(artifacts, uid, cid, 's-bad-bucket', 1000.0, 0.16, [chunk_ref(bucket='evil-bucket')])
    assert (
        pd.verdict(
            [str(wal_path)],
            uid,
            cid,
            'omi',
            'd1',
            object(),
            budget,
            enforce=True,
            jobs=[bad_bucket],
            artifacts=artifacts,
        ).state
        == 'not_attested'
    )

    # Tampered OMIRECORD1 manifest (non-manifest magic) -> not_attested.
    tampered = _stage_record_job(artifacts, uid, cid, 's-tamper', 1000.0, 0.16, [chunk_ref()], magic=b'RIFF')
    assert (
        pd.verdict(
            [str(wal_path)],
            uid,
            cid,
            'omi',
            'd1',
            object(),
            budget,
            enforce=True,
            jobs=[tampered],
            artifacts=artifacts,
        ).state
        == 'not_attested'
    )


def test_chunk_window_rounding_boundary_and_adjacent_merge():
    budget = pd.ArtifactReadBudget(float('inf'), 1, 1)
    # Use a base tick at an exact integer and test +-1 tick float rounding tolerance vs +-2 ticks exclusion.
    base = 1000 * CLOCK_RATE
    run = [
        Packet('d0', 960, base - 960, 40),  # strictly before window
        Packet('d1', 960, base - 1, 40),  # 1-tick float rounding before lo -> admitted
        Packet('d2', 960, base + 960, 40),  # interior
        Packet('d3', 960, base + 1920, 40),  # ends at base + 2880; window hi = base + 2879 (+1 rounding) -> admitted
        Packet('d4', 960, base + 2880, 40),  # strictly after window
    ]
    ordered = [_pack('raw-live/u/c/p1', run)]
    slices = [{'kind': 'chunk_window', 'start_tick': base, 'end_tick': base + 2879}]
    covered = pd.admitted_positions(slices, ordered, budget, allow_chunk_windows=True)
    assert covered == {(0, 1), (0, 2), (0, 3)}
    # +-2 ticks outside window must NOT be admitted.
    boundary_run = [
        Packet('a', 960, base - 2, 40),
        Packet('b', 960, base + 1920, 40),  # ends at base + 2880 when hi = base + 2878 (+2)
    ]
    assert (
        pd.admitted_positions(
            [{'kind': 'chunk_window', 'start_tick': base, 'end_tick': base + 2878}],
            [_pack('raw-live/u/c/p1', boundary_run)],
            budget,
            allow_chunk_windows=True,
        )
        == set()
    )
    with pytest.raises(ValueError, match='chunk_window slices require shadow mode'):
        pd.admitted_positions(slices, ordered, budget, allow_chunk_windows=False)

    # Adjacent/overlapping chunks/ slices across two jobs merge cleanly (including 1-tick float rounding).
    cap1 = 1000.0
    cap2 = 1000.04  # right after 2 * 320 samples (0.04 s)
    job_a = {
        'segment_id': 'sa',
        'owner_id': 'u1',
        'conversation_id': 'c1',
        'capture_at': cap1,
        'duration_seconds': 0.04,
        'priority': int(Priority.FRESH),
        'privacy_generation': 7,
        'state': 'committed',
        'audio_uri': 'gs://omi-staging-test/a#1',
    }
    job_b = {**job_a, 'segment_id': 'sb', 'capture_at': cap2, 'audio_uri': 'gs://omi-staging-test/b#1'}
    fake_store = SimpleNamespace(
        load_record_source_table=lambda item, read_budget=None: (
            item.capture_at,
            [
                {
                    'bucket': 'omi-private-cloud-sync',
                    'path': f'chunks/u1/c1/{item.capture_at:.3f}.opus.enc',
                    'start_frame': 0,
                    'frames': 2 * 320,
                    'sample_rate': 16000,
                }
            ],
        )
    )
    merged = pd._derive_slices(
        'u1', 'c1', 7, _closed_row(), [job_a, job_b], fake_store, 'omi-private-cloud-sync', budget
    )
    assert merged == [
        {'kind': 'chunk_window', 'start_tick': 1000 * CLOCK_RATE, 'end_tick': 1000 * CLOCK_RATE + 4 * 960}
    ]


def test_chunk_window_rejects_invalid_capture_at_buckets_traversal_and_geometry(monkeypatch):
    uid, cid = 'u1', 'c1'
    archive = _MemoryBucket('omi-private-cloud-sync')
    staging = _MemoryBucket('omi-staging-test')
    artifacts = _artifact_store(staging, generation=7)
    monkeypatch.setattr(pd, 'derived_audio_bucket', lambda: '')
    budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)

    def make_fake_artifacts(capture_at, refs):
        return SimpleNamespace(load_record_source_table=lambda _item, read_budget=None: (capture_at, refs))

    valid_job = {
        'segment_id': 's1',
        'owner_id': uid,
        'conversation_id': cid,
        'capture_at': 1000.0,
        'duration_seconds': 0.2,
        'priority': int(Priority.FRESH),
        'privacy_generation': 7,
        'state': 'committed',
        'audio_uri': 'gs://omi-staging-test/x#1',
    }
    valid_ref = {
        'bucket': archive.name,
        'path': f'chunks/{uid}/{cid}/1000.000.opus.enc',
        'start_frame': 0,
        'frames': 320,
        'sample_rate': 16000,
    }
    # Invalid capture_at values (missing/None, bool, NaN, inf, <= 0).
    for bad_cap in (None, True, False, 0, -5.0, float('nan'), float('inf')):
        assert (
            pd._derive_slices(
                uid, cid, 7, _closed_row(), [valid_job], make_fake_artifacts(bad_cap, [valid_ref]), archive.name, budget
            )
            is None
        )

    # Invalid buckets (empty string when derived_audio_bucket is '', or unknown bucket), traversal, bad geometry.
    bad_refs = [
        valid_ref | {'bucket': ''},
        valid_ref | {'bucket': 'evil-bucket'},
        valid_ref | {'path': f'chunks/{uid}/{cid}/../other/1.opus'},
        valid_ref | {'path': f'chunks/{uid}/{cid}/./1.opus'},
        valid_ref | {'path': f'chunks/other/{cid}/1.opus'},
        valid_ref | {'path': f'chunks/{uid}/{cid}/' + 'a' * 513},
        valid_ref | {'start_frame': -1},
        valid_ref | {'start_frame': True},
        valid_ref | {'frames': 0},
        valid_ref | {'frames': -10},
        valid_ref | {'frames': True},
        valid_ref | {'sample_rate': 8000},
        valid_ref | {'sample_rate': True},
        valid_ref | {'sample_rate': 'not-an-int'},
    ]
    for bad_ref in bad_refs:
        job = _stage_record_job(artifacts, uid, cid, 's-bad', 1000.0, 0.2, [bad_ref])
        assert pd._derive_slices(uid, cid, 7, _closed_row(), [job], artifacts, archive.name, budget) is None


@pytest.mark.parametrize('overlap_ms', [2, 200])
async def test_overlapping_manifest_is_repeatably_unproven_only_on_strict_upload(strict, monkeypatch, overlap_ms):
    archive = _MemoryBucket('omi-private-cloud-sync')
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, _closed_row()))
    entries = [(bytes((0xF8, i + 1)), 320, 1000 + i * 0.02 - (overlap_ms / 1000 if i else 0)) for i in range(4)]
    pack = _add_custom_opus_pack(archive, 'u1', 'c1', 'overlap', entries, frame_schema=FRAME_SCHEMA)
    args = dict(
        uid='u1',
        cid='c1',
        source='omi',
        device='d1',
        paths=[str(strict.wal_path)],
        store=strict.store,
        attestation=_attestation((pack.name, pack.generation, 0, 4)),
    )
    original = strict.wal_path.read_bytes()
    for _ in range(2):
        assert (await pd.evaluate(mode='enforce', **args)).state == 'frame_overlap'
    assert (await pd.evaluate(mode='shadow', **args)).state == 'check_failed'
    assert strict.wal_path.read_bytes() == original


def test_unframed_zero_sample_diagnostic_rows_and_empty_run_and_reason_logs(monkeypatch, tmp_path, caplog):
    uid, cid = 'u1', 'c1'
    archive = _MemoryBucket('omi-private-cloud-sync')
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, _closed_row()))

    # Unframed pack with zero-sample diagnostic rows before, between, and after real Opus packets.
    real_payloads = [bytes((0xF8, i + 1)) for i in range(6)]
    diag_payload = b'\xde\xad\xbe\xef'
    entries = [
        (diag_payload, 0, 999.98),
        (real_payloads[0], 320, 1000.00),
        (real_payloads[1], 320, 1000.02),
        (diag_payload, 0, 1000.04),
        (real_payloads[2], 320, 1000.04),
        (real_payloads[3], 320, 1000.06),
        (real_payloads[4], 320, 1000.08),
        (real_payloads[5], 320, 1000.10),
        (diag_payload, 0, 1000.12),
    ]
    b_unframed = _add_custom_opus_pack(archive, uid, cid, 'unframed-diag', entries, frame_schema=None)
    # Also add an unframed pack containing ONLY zero-sample rows (must not raise IndexError).
    _add_custom_opus_pack(archive, uid, cid, 'unframed-only-diag', [(diag_payload, 0, 998.0)], frame_schema=None)

    wal_path = tmp_path / 'audio_omi_opus_16000_1_fs320_1000.bin'
    wal_path.write_bytes(_make_opus_pack_bytes(real_payloads))
    budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)
    slices = [{'path': b_unframed.name, 'generation': b_unframed.generation, 'first': 0, 'count': 6 * 320}]
    res = pd.verdict([str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, attestation={'slices': slices})
    assert res.state == 'matched'

    # An unframed pack with ONLY zero-sample rows (no other packs) returns no_live_packets (no IndexError).
    only_empty = _MemoryBucket('omi-private-cloud-sync')
    b_empty = _add_custom_opus_pack(
        only_empty, uid, cid, 'only-diag', [(diag_payload, 0, 1000.0), (diag_payload, 0, 1000.02)], frame_schema=None
    )
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: only_empty)
    assert (
        pd.verdict(
            [str(wal_path)],
            uid,
            cid,
            'omi',
            'd1',
            object(),
            budget,
            attestation={
                'slices': [{'path': b_empty.name, 'generation': b_empty.generation, 'first': 0, 'count': 320}]
            },
        ).state
        == 'no_live_packets'
    )

    # Corrupt byte length on unframed zero-sample pack MUST still fail closed with bounded static reason.
    bad_size_bucket = _MemoryBucket('omi-private-cloud-sync')
    b_trunc = _add_custom_opus_pack(
        bad_size_bucket,
        uid,
        cid,
        'trunc',
        [(diag_payload, 0, 999.98), (real_payloads[0], 320, 1000.0)],
        frame_schema=None,
        media_size_override=999,
    )
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: bad_size_bucket)
    with caplog.at_level(logging.INFO):
        caplog.clear()
        assert (
            pd.verdict(
                [str(wal_path)],
                uid,
                cid,
                'omi',
                'd1',
                object(),
                budget,
                attestation={
                    'slices': [{'path': b_trunc.name, 'generation': b_trunc.generation, 'first': 0, 'count': 320}]
                },
            ).state
            == 'check_failed'
        )
        assert any('reason=manifest_length' in rec.message for rec in caplog.records)

    # A FRAMED pack with samples == 0 MUST still fail closed (frame_table).
    framed_zero_bucket = _MemoryBucket('omi-private-cloud-sync')
    b_framed_zero = _add_custom_opus_pack(
        framed_zero_bucket,
        uid,
        cid,
        'framed-zero',
        [(diag_payload, 0, 999.98), (real_payloads[0], 320, 1000.0)],
        frame_schema=FRAME_SCHEMA,
    )
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: framed_zero_bucket)
    with caplog.at_level(logging.INFO):
        caplog.clear()
        assert (
            pd.verdict(
                [str(wal_path)],
                uid,
                cid,
                'omi',
                'd1',
                object(),
                budget,
                attestation={
                    'slices': [
                        {'path': b_framed_zero.name, 'generation': b_framed_zero.generation, 'first': 0, 'count': 320}
                    ]
                },
            ).state
            == 'check_failed'
        )
        # A FRAMED pack with samples == 0 trips the frame-field rule, not the generic frame-table bucket.
        assert any('reason=frame_field' in rec.message for rec in caplog.records)
        assert not any('reason=frame_table' in rec.message for rec in caplog.records)

    # Static reason helper never leaks arbitrary exception text.
    assert pd._check_failed_reason(ValueError('secret user pii string')) == 'other'
    assert pd._check_failed_reason(KeyError('raw-live/secret-uid/secret-cid/pack')) == 'manifest_missing'
    assert pd._check_failed_reason(ValueError('conflicting live manifests')) == 'manifest_conflict'


def test_check_failed_reason_splits_former_frame_table_bucket():
    """Each of the eight former ``frame_table`` violations gets its own static label."""
    expectations = {
        'invalid capture frame table': 'frame_table_shape',
        'invalid capture frame': 'frame_field',
        'capture frames overlap': 'frame_overlap',
        'capture gap marker differs from frame positions': 'frame_gap_marker',
        'invalid packet proof': 'packet_proof',
        'invalid packet offset': 'packet_offset',
        'invalid frame duration': 'frame_duration',
        'PCM manifest byte length differs from sample count': 'pcm_byte_length',
    }
    assert len(set(expectations.values())) == len(expectations)
    for message, reason in expectations.items():
        assert pd._check_failed_reason(ValueError(message)) == reason
    # The bucket name itself no longer answers for any message.
    assert 'frame_table' not in set(expectations.values())


def test_thread_safe_budget_and_bounded_parallel_inventory_and_slice_derivation(monkeypatch):
    # 1. Thread-safe ArtifactReadBudget never exceeds max_objects or max_bytes under contention.
    budget = pd.ArtifactReadBudget(float('inf'), max_bytes=1000, max_objects=20)
    successes = {'begins': 0, 'reserves': 0}
    lock = threading.Lock()

    def worker():
        local_begins = 0
        local_reserves = 0
        for _ in range(10):
            try:
                budget.begin()
                local_begins += 1
            except ArtifactReadLimit:
                pass
            try:
                budget.reserve(100)
                budget.record_received(100)
                local_reserves += 1
            except ArtifactReadLimit:
                pass
        with lock:
            successes['begins'] += local_begins
            successes['reserves'] += local_reserves

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(worker) for _ in range(8)]
        for fut in futs:
            fut.result()
    assert successes['begins'] == budget.objects == 20
    assert successes['reserves'] * 100 == budget.downloaded_bytes == budget.received_bytes == 1000

    # 2. Bounded parallel read_opus_manifest_inventory (<= 4 active downloads, deterministic pack order).
    uid, cid = 'u1', 'c1'
    archive = _MemoryBucket('omi-private-cloud-sync')
    for idx in range(8):
        payloads = [bytes((0xF8, idx * 4 + j + 1)) for j in range(2)]
        _add_live_opus_pack(archive, uid, cid, f'pack-{idx:02d}', payloads, 1000.0 + idx * 0.04)

    active = 0
    max_active = 0
    active_lock = threading.Lock()
    orig_manifest = record_wal_sample._manifest

    def tracked_manifest(*args, **kwargs):
        nonlocal active, max_active
        with active_lock:
            active += 1
            max_active = max(max_active, active)
        try:
            time.sleep(0.01)
            return orig_manifest(*args, **kwargs)
        finally:
            with active_lock:
                active -= 1

    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(record_wal_sample, '_manifest', tracked_manifest)
    versions: list = []
    inv_budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)
    runs, _ = record_wal_sample.read_opus_manifest_inventory(
        uid, cid, inv_budget, versions=versions, max_listed=512, max_packs=128
    )
    assert len(runs) == 8
    assert 2 <= max_active <= 4
    assert [v[0].name for v in versions] == [f'raw-live/{uid}/{cid}/pack-{idx:02d}/0.bin' for idx in range(8)]

    # 3. Parallel _derive_slices respects job order and MAX_OBJECTS/DEADLINE.
    staging = _MemoryBucket('omi-staging-test')
    artifacts = _artifact_store(staging, generation=7)
    jobs = [
        _stage_record_job(
            artifacts,
            uid,
            cid,
            f's-{idx}',
            1000.0 + idx * 0.1,
            0.1,
            [
                {
                    'bucket': archive.name,
                    'path': f'chunks/{uid}/{cid}/1000.000.opus.enc',
                    'start_frame': 0,
                    'frames': 320,
                }
            ],
        )
        for idx in range(6)
    ]
    derive_budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)
    derived = pd._derive_slices(uid, cid, 7, _closed_row(), jobs, artifacts, archive.name, derive_budget)
    assert derived is not None and len(derived) == 6

    tight_budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, 2)
    with pytest.raises(ArtifactReadLimit):
        pd._derive_slices(uid, cid, 7, _closed_row(), jobs, artifacts, archive.name, tight_budget)


async def test_shadow_detached_returns_without_waiting_and_releases_slot_on_errors(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')

    # 1. Shadow upload returns 503 BEFORE blocked network verdict finishes, then completes detached.
    release_network = threading.Event()
    network_started = threading.Event()

    def slow_verdict(*_args, **_kwargs):
        network_started.set()
        assert release_network.wait(timeout=2.0)
        return pd.PacketDiff('matched', 0.08, 0.0)

    monkeypatch.setattr(pd, 'verdict', slow_verdict)
    strict.pcm.covered = True
    before_pcm = _pcm_count('matched', 'covered')
    before_state = _count('shadow', 'matched')

    response = await strict.upload()
    assert response.status_code == 202
    # _slot is held by the detached task until release_network unblocks it.
    assert not pd._slot.acquire(blocking=False)
    release_network.set()
    await pd.drain_shadow_tasks()
    assert network_started.is_set()
    assert _count('shadow', 'matched') == before_state + 1
    assert _pcm_count('matched', 'covered') == before_pcm + 1
    assert pd._slot.acquire(blocking=False)
    pd._slot.release()

    # 2. If _covered() raises an exception, _slot MUST STILL be released via finally.
    def exploding_covered(*_args):
        raise RuntimeError('pcm decode exploded')

    monkeypatch.setattr(live_upload, '_covered', exploding_covered)
    assert (await strict.upload()).status_code == 503
    assert pd._slot.acquire(blocking=False)
    pd._slot.release()

    # 3. If the detached background task fails unexpectedly, _slot MUST STILL be released.
    monkeypatch.setattr(live_upload, '_covered', lambda *_args: False)

    def crashing_verdict(*_args, **_kwargs):
        raise RuntimeError('unexpected verdict crash')

    monkeypatch.setattr(pd, 'verdict', crashing_verdict)
    before_failed = _count('shadow', 'check_failed')
    assert (await strict.upload()).status_code == 503
    await pd.drain_shadow_tasks()
    assert _count('shadow', 'check_failed') == before_failed + 1
    assert pd._slot.acquire(blocking=False)
    pd._slot.release()

    # 4. If prepare_shadow fails locally (missing file / empty / unsupported), _slot is released immediately.
    before_missing = _count('shadow', 'check_failed')
    missing_handle = await pd.prepare_shadow(['/nonexistent/path/missing.bin'])
    assert missing_handle is not None and missing_handle.early_state == 'check_failed'
    assert _count('shadow', 'check_failed') == before_missing + 1
    assert pd._slot.acquire(blocking=False)
    pd._slot.release()


async def test_launch_shadow_prestart_cancellation_releases_slot(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    called = False

    def unexpected_verdict(*_args, **_kwargs):
        nonlocal called
        called = True
        return pd.PacketDiff('matched')

    monkeypatch.setattr(pd, 'verdict', unexpected_verdict)
    handle = await pd.prepare_shadow([str(strict.wal_path)])
    assert handle is not None and handle.files
    before_tasks = set(pd._SHADOW_TASKS)
    pd.launch_shadow(
        handle,
        covered=False,
        uid='u1',
        cid='c1',
        source='omi',
        device='d1',
        paths=[str(strict.wal_path)],
        store=strict.store,
    )
    new_tasks = set(pd._SHADOW_TASKS) - before_tasks
    assert len(new_tasks) == 1
    task = next(iter(new_tasks))
    # Cancel before the event loop starts _run_shadow() (pre-start shutdown cancellation).
    task.cancel()
    await pd.drain_shadow_tasks()
    assert not called
    assert pd._slot.acquire(blocking=False)
    pd._slot.release()


def test_hung_workers_and_single_sided_listing_timeout_do_not_block_teardown(monkeypatch, tmp_path):
    uid, cid = 'u1', 'c1'

    # 1. Single-sided hung listing in read_opus_manifest_inventory() returns at deadline without waiting.
    archive = _MemoryBucket('omi-private-cloud-sync')
    release_list = threading.Event()
    list_started = threading.Event()
    orig_list_bounded = record_wal_sample._list_bounded

    def fake_list_bounded(bucket, prefix, max_entries, budget):
        if prefix.startswith('audio-outbox/'):
            list_started.set()
            release_list.wait(timeout=5.0)
            return []
        return orig_list_bounded(bucket, prefix, max_entries, budget)

    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(record_wal_sample, '_list_bounded', fake_list_bounded)
    started = time.monotonic()
    try:
        with pytest.raises(ArtifactReadLimit):
            record_wal_sample.read_opus_manifest_inventory(
                uid, cid, pd.ArtifactReadBudget(started + 0.05, pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)
            )
        assert time.monotonic() - started < 1.0
        assert list_started.is_set()
    finally:
        release_list.set()
    monkeypatch.setattr(record_wal_sample, '_list_bounded', orig_list_bounded)

    # 2. Hung worker in parallel manifest downloads returns promptly at deadline.
    for idx in range(2):
        _add_live_opus_pack(archive, uid, cid, f'hung-pack-{idx}', [bytes((0xF8, idx + 1))], 1000.0 + idx * 0.02)
    release_manifest = threading.Event()
    orig_manifest = record_wal_sample._manifest

    def fake_manifest(bucket, m_uid, m_cid, item, manifest, budget, **kwargs):
        if item.name.endswith('hung-pack-1/0.bin'):
            release_manifest.wait(timeout=5.0)
        return orig_manifest(bucket, m_uid, m_cid, item, manifest, budget, **kwargs)

    monkeypatch.setattr(record_wal_sample, '_manifest', fake_manifest)
    started = time.monotonic()
    try:
        with pytest.raises(ArtifactReadLimit):
            record_wal_sample.read_opus_manifest_inventory(
                uid,
                cid,
                pd.ArtifactReadBudget(started + 0.05, pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS),
                max_listed=512,
                max_packs=128,
            )
        assert time.monotonic() - started < 1.0
    finally:
        release_manifest.set()
    monkeypatch.setattr(record_wal_sample, '_manifest', orig_manifest)

    # 3. Hung worker in _load_job_source_tables() fails with timed_out promptly without waiting.
    staging = _MemoryBucket('omi-staging-test')
    artifacts = _artifact_store(staging, generation=7)
    jobs = [
        _stage_record_job(
            artifacts,
            uid,
            cid,
            f's-hung-{idx}',
            1000.0 + idx * 0.1,
            0.1,
            [
                {
                    'bucket': archive.name,
                    'path': f'chunks/{uid}/{cid}/1000.000.opus.enc',
                    'start_frame': 0,
                    'frames': 320,
                }
            ],
        )
        for idx in range(2)
    ]
    release_refs = threading.Event()
    orig_load_source_table = artifacts.load_record_source_table

    def fake_load_source_table(item, *, read_budget=None):
        if item.segment_id == 's-hung-1':
            release_refs.wait(timeout=5.0)
        return orig_load_source_table(item, read_budget=read_budget)

    monkeypatch.setattr(artifacts, 'load_record_source_table', fake_load_source_table)
    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, _closed_row()))
    monkeypatch.setattr(pd, 'private_archive_bucket', lambda: archive.name)
    wal_path = tmp_path / 'audio_omi_opus_16000_1_fs320_1000.bin'
    wal_path.write_bytes(_make_opus_pack_bytes([bytes((0xF8, 1))]))
    started = time.monotonic()
    try:
        res = pd.verdict(
            [str(wal_path)],
            uid,
            cid,
            'omi',
            'd1',
            object(),
            pd.ArtifactReadBudget(started + 0.05, pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS),
            jobs=jobs,
            artifacts=artifacts,
        )
        assert res.state == 'timed_out'
        assert time.monotonic() - started < 1.0
    finally:
        release_refs.set()


@pytest.mark.parametrize('job_count', [1, 2])
def test_shared_parallel_io_pool_bounds_concurrency_across_verdicts_and_stalls(monkeypatch, tmp_path, job_count):
    uid = 'u1'
    archive = _MemoryBucket('omi-private-cloud-sync')
    staging = _MemoryBucket('omi-staging-test')
    artifacts = _artifact_store(staging, generation=7)
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(pd, 'private_archive_bucket', lambda: archive.name)
    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, _closed_row()))

    def _chunk_job(cid: str, seg: str, cap: float, n_frames: int) -> dict:
        return _stage_record_job(
            artifacts,
            uid,
            cid,
            seg,
            cap,
            n_frames / 16000.0,
            [
                {
                    'bucket': archive.name,
                    'path': f'chunks/{uid}/{cid}/1000.000.opus.enc',
                    'start_frame': 0,
                    'frames': n_frames,
                    'sample_rate': 16000,
                }
            ],
        )

    # Verdict 1 (c1): 4 live packs; pack-1..3 stall while pack-0 fails fast -> returns check_failed promptly.
    for idx in range(4):
        _add_live_opus_pack(archive, uid, 'c1', f'p1-{idx}', [bytes((0xF8, 10 + idx))], 1000.0 + idx * 0.02)
    j1 = _chunk_job('c1', 's1', 1000.0, 4 * 320)
    wal1 = tmp_path / 'audio_omi_opus_16000_1_fs320_1001.bin'
    wal1.write_bytes(_make_opus_pack_bytes([bytes((0xF8, 10 + i)) for i in range(4)]))

    # Verdict 2 (c2): 2 live packs (4 packets each -> anchorable) + 2 jobs so _load_job_source_tables uses pool.
    c2_p0 = [bytes((0xF8, 20 + i)) for i in range(4)]
    c2_p1 = [bytes((0xF8, 24 + i)) for i in range(4)]
    _add_live_opus_pack(archive, uid, 'c2', 'p2-0', c2_p0, 1000.0)
    _add_live_opus_pack(archive, uid, 'c2', 'p2-1', c2_p1, 1000.08)
    j2 = [_chunk_job('c2', 's2-a', 1000.0, 4 * 320), _chunk_job('c2', 's2-b', 1000.08, 4 * 320)]
    wal2 = tmp_path / 'audio_omi_opus_16000_1_fs320_1002.bin'
    wal2.write_bytes(_make_opus_pack_bytes(c2_p0 + c2_p1))

    # Verdict 3 (c3): 4 live packs occupying all 4 workers of the shared pool until released.
    for idx in range(4):
        _add_live_opus_pack(archive, uid, 'c3', f'p3-{idx}', [bytes((0xF8, 30 + idx))], 1000.0 + idx * 0.02)
    j3 = _chunk_job('c3', 's3', 1000.0, 4 * 320)
    wal3 = tmp_path / 'audio_omi_opus_16000_1_fs320_1003.bin'
    wal3.write_bytes(_make_opus_pack_bytes([bytes((0xF8, 30 + i)) for i in range(4)]))

    # Verdict 4 must queue even a single source-table read while all four workers are occupied.
    j4 = [_chunk_job('c4', 's4-a', 1000.0, 320), _chunk_job('c4', 's4-b', 1000.02, 320)]
    wal4 = tmp_path / 'audio_omi_opus_16000_1_fs320_1004.bin'
    wal4.write_bytes(_make_opus_pack_bytes([bytes((0xF8, 40))]))

    cond = threading.Condition()
    active = 0
    max_active = 0
    v1_stalled = 0
    v1_stalls_ready = threading.Event()
    release_v1_stalls = threading.Event()
    v3_stalled = 0
    v3_stalls_ready = threading.Event()
    release_v3_stalls = threading.Event()
    v4_executed = threading.Event()

    orig_manifest = record_wal_sample._manifest
    orig_load_source_table = artifacts.load_record_source_table

    def _enter():
        nonlocal active, max_active
        with cond:
            active += 1
            max_active = max(max_active, active)

    def _exit():
        nonlocal active
        with cond:
            active -= 1
            cond.notify_all()

    def tracked_manifest(bucket, m_uid, m_cid, item, manifest, budget, **kwargs):
        nonlocal v1_stalled, v3_stalled
        _enter()
        try:
            if m_cid == 'c1':
                if item.name.endswith('p1-0/0.bin'):
                    assert v1_stalls_ready.wait(timeout=2.0)
                    raise ValueError('fast manifest failure')
                with cond:
                    v1_stalled += 1
                    if v1_stalled == 3:
                        v1_stalls_ready.set()
                release_v1_stalls.wait(timeout=5.0)
            elif m_cid == 'c3':
                with cond:
                    v3_stalled += 1
                    if v3_stalled == 4:
                        v3_stalls_ready.set()
                release_v3_stalls.wait(timeout=5.0)
            elif m_cid == 'c2':
                time.sleep(0.01)
            return orig_manifest(bucket, m_uid, m_cid, item, manifest, budget, **kwargs)
        finally:
            _exit()

    def tracked_source_table(item, *, read_budget=None):
        _enter()
        try:
            if item.conversation_id == 'c4':
                v4_executed.set()
            elif item.conversation_id == 'c2':
                time.sleep(0.01)
            return orig_load_source_table(item, read_budget=read_budget)
        finally:
            _exit()

    monkeypatch.setattr(record_wal_sample, '_manifest', tracked_manifest)
    monkeypatch.setattr(artifacts, 'load_record_source_table', tracked_source_table)

    try:
        # Part A: Verdict 1 fails fast while 3 workers remain stalled; Verdict 2 runs inside the 4-worker cap.
        v1_started = time.monotonic()
        res1 = pd.verdict(
            [str(wal1)],
            uid,
            'c1',
            'omi',
            'd1',
            object(),
            pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS),
            jobs=[j1],
            artifacts=artifacts,
        )
        assert res1.state == 'check_failed'
        assert time.monotonic() - v1_started < 1.0
        with cond:
            assert active == 3

        res2 = pd.verdict(
            [str(wal2)],
            uid,
            'c2',
            'omi',
            'd1',
            object(),
            pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS),
            jobs=j2,
            artifacts=artifacts,
        )
        assert res2.state == 'matched'
        assert max_active <= 4

        release_v1_stalls.set()
        with cond:
            assert cond.wait_for(lambda: active == 0, timeout=2.0)

        # Part B: Verdict 3 occupies all 4 workers; Verdict 4 cannot start beyond the cap,
        # times out promptly, and its cancelled/aborted queued work never runs after stalls release.
        v3_started = time.monotonic()
        res3 = pd.verdict(
            [str(wal3)],
            uid,
            'c3',
            'omi',
            'd1',
            object(),
            pd.ArtifactReadBudget(v3_started + 0.08, pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS),
            jobs=[j3],
            artifacts=artifacts,
        )
        assert res3.state == 'timed_out'
        assert time.monotonic() - v3_started < 1.0
        assert v3_stalls_ready.wait(timeout=2.0)
        with cond:
            assert active == 4

        v4_started = time.monotonic()
        res4 = pd.verdict(
            [str(wal4)],
            uid,
            'c4',
            'omi',
            'd1',
            object(),
            pd.ArtifactReadBudget(v4_started + 0.05, pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS),
            jobs=j4[:job_count],
            artifacts=artifacts,
        )
        assert res4.state == 'timed_out'
        assert time.monotonic() - v4_started < 1.0
        assert max_active <= 4
        assert not v4_executed.is_set()

        release_v3_stalls.set()
        with cond:
            assert cond.wait_for(lambda: active == 0, timeout=2.0)
        # Drain all 4 shared pool workers so any dequeued task would have had a chance to run.
        drain_barrier = threading.Barrier(4)
        drain_futs = [record_wal_sample.parallel_io_executor().submit(drain_barrier.wait, 2.0) for _ in range(4)]
        for fut in drain_futs:
            fut.result()
        assert not v4_executed.is_set()
    finally:
        release_v1_stalls.set()
        release_v3_stalls.set()
        with cond:
            cond.wait_for(lambda: active == 0, timeout=2.0)
