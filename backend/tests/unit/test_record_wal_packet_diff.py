"""Packet-hash WAL coverage verdict (SCA-5807): identity diff, then shadow/enforce/off on the strict path."""

import asyncio
from datetime import date, datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import struct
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
def strict(monkeypatch):
    """A registered record whose decoded PCM comparison always fails, as it does in production."""
    memo: set[str] = set()
    verdicts: list[str] = []
    order: list[str] = []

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

    def answer(state):
        def verdict(*_args, **_kwargs):
            verdicts.append(state)
            order.append('diff')
            return pd.PacketDiff(state)

        monkeypatch.setattr(pd, 'verdict', verdict)

    store = _Store()

    async def upload():
        return await live_upload._answer_registered_upload(
            store, 'u1', 'c1', 'wal', ['w.bin'], 'omi', 'd1', {}, 'record', {}, [{'segment_id': 's1'}], None
        )

    async def upload_as(**changes):
        args = dict(prior={}, device='d1', envelope_allowed=True) | changes
        return await live_upload._answer_registered_upload(
            store,
            'u1',
            'c1',
            'wal',
            ['w.bin'],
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
    assert _count('shadow', 'matched') == before + 1
    assert strict.verdicts == ['matched']
    # The PCM check's decode removes the staged files, so the diff has to read them first.
    assert strict.order == ['diff', 'pcm']


async def test_shadow_counts_what_the_pcm_check_answered_beside_the_verdict(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    strict.answer('unmatched')
    strict.pcm.covered = True
    before = _pcm_count('unmatched', 'covered')
    assert (await strict.upload()).status_code == 202
    assert _pcm_count('unmatched', 'covered') == before + 1


async def test_enforce_match_answers_without_the_pcm_check(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('matched')
    assert (await strict.upload()).status_code == 202
    assert strict.order == ['diff']


async def test_enforce_miss_still_gets_the_pcm_check(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('partial')
    strict.pcm.covered = True
    assert (await strict.upload()).status_code == 202
    assert strict.order == ['diff', 'pcm']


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
        ['w.bin'],
        'omi',
        'd1',
        {},
        'record',
        {},
        [{'segment_id': 's1'}],
        None,
        attestation=attested,
    )
    assert seen == [attested]


def test_only_an_attestation_of_this_revision_and_these_units_is_used():
    attested = {'revision': 3, 'units': ['s1', 's2'], 'slices': [{}]}
    intake = {'segment_ids': ['s1', 's2'], 'wal_duplicate_source_v1': attested}
    row = {'record_upload_revision': 3}
    assert live_upload._current_attestation(intake, row) is attested
    assert live_upload._current_attestation(intake, {'record_upload_revision': 4}) is None
    assert live_upload._current_attestation(intake | {'segment_ids': ['s1']}, row) is None
    assert live_upload._current_attestation(intake | {'coalesce_group': 'g'}, row) is None
    assert live_upload._current_attestation({'segment_ids': ['s1', 's2']}, row) is None


async def test_the_enforce_memo_key_keeps_the_coverage_ticket_shape(strict, monkeypatch):
    # The coverage-wait ticket embeds the memo key and only verifies 64 lowercase hex.
    keys = {}
    for mode in ('shadow', 'enforce'):
        monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', mode)
        strict.answer('unmatched')
        strict.memo.clear()
        assert (await strict.upload()).status_code == 503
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

    # Upload only the exact admitted slice (packets 3..19): shadow check-time derivation matches
    # intake attestation, while enforce=True strictly requires explicit intake attestation.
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

    enforced_unattested = pd.verdict(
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
    assert enforced_unattested == pd.PacketDiff('not_attested')

    called_factory = False

    def _fail_factory():
        nonlocal called_factory
        called_factory = True
        return artifacts

    enforce_state = asyncio.run(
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
            artifacts_factory=_fail_factory,
        )
    )
    assert enforce_state == 'not_attested'
    assert called_factory is False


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

    # Job referencing only chunks/ (no raw-live/ Opus slice) -> not_attested.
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
                'offset_frame': 0,
                'frames': 2560,
            }
        ],
    )
    assert (
        pd.verdict(
            [str(wal_path)], uid, cid, 'omi', 'd1', object(), budget, jobs=[chunks_only], artifacts=artifacts
        ).state
        == 'not_attested'
    )

    # Mixed chunks/ + raw-live/ -> ignores chunks/, matches raw-live/ slice.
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
                'path': f'chunks/{uid}/{cid}/999.000.opus.enc',
                'generation': 1,
                'offset_frame': 0,
                'frames': 320,
            },
            {
                'bucket': archive.name,
                'path': b1.name,
                'generation': b1.generation,
                'offset_frame': 0,
                'frames': 8 * 320,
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


def test_shadow_expiry_extended_and_defaults_stay_shadow_at_10_percent(monkeypatch):
    assert packet_diff_config.SHADOW_EXPIRES[packet_diff_config.PACKET_DIFF_MODE_ENV] == '2027-01-06'
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.delenv('RECORD_WAL_PACKET_DIFF_MODE', raising=False)
    monkeypatch.delenv('RECORD_WAL_PACKET_DIFF_PERCENT', raising=False)

    class _ClockBefore(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 31, 12, 0, tzinfo=tz or timezone.utc)

    monkeypatch.setattr(packet_diff_config, 'datetime', _ClockBefore)
    modes = [packet_diff_config.packet_diff_mode(f'user-{i}') for i in range(200)]
    assert 'shadow' in modes
    assert 'enforce' not in modes
    assert 5 <= modes.count('shadow') <= 40

    class _ClockExpired(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 6, 0, 0, tzinfo=tz or timezone.utc)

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
    assert _count('shadow', 'not_attested') == before_unattested + 1
