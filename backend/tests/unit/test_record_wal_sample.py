from collections import Counter
from functools import partial
import hashlib
import json
from pathlib import Path
import re
import runpy
import struct
import time
from types import SimpleNamespace
from unittest.mock import Mock

from google.api_core.exceptions import AlreadyExists
import prometheus_client
from prometheus_client.parser import text_string_to_metric_families
import pytest
import yaml

from scripts.check_prometheus_gmp_keep import effective_rules
from config import record_wal_sample as config
from database import record_wal_sample as state
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.batch_pipeline import record_wal_sample as sampler
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.record_wal_alignment import CLOCK_RATE, Packet
from utils.other.raw_audio import WAL_FORMAT

ATTEMPT_COUNTER = 'omi_record_wal_handoff_sample_attempts_total'
IO_COUNTER = 'omi_record_wal_handoff_sample_io_total'
IO_UNITS = ('point_reads', 'gcs_requests', 'remote_bytes')


@pytest.mark.parametrize(
    ('service', 'revision', 'expected_available'),
    [
        ('backend-sync', 'backend-sync-guard-fixture', True),
        ('backend-sync', '', False),
        ('backend-integration', 'backend-integration-guard-fixture', False),
    ],
)
def test_dark_startup_exports_exact_revision_cap_zeros(monkeypatch, service, revision, expected_available):
    monkeypatch.setenv('K_SERVICE', service)
    monkeypatch.setenv('K_REVISION', revision)
    monkeypatch.delenv('RECORD_WAL_SAMPLE_START_EPOCH', raising=False)
    registry = prometheus_client.CollectorRegistry()
    monkeypatch.setattr(prometheus_client, 'Counter', partial(prometheus_client.Counter, registry=registry))
    runpy.run_path(sampler.__file__)

    profile = Path(__file__).resolve().parents[2] / 'deploy/cloud_run_gmp_sync.yaml'
    rules = effective_rules(yaml.safe_load(profile.read_text())['spec']['endpoints'][0]['metricRelabeling'])
    exported = prometheus_client.generate_latest(registry).decode()
    samples = {}
    for family in text_string_to_metric_families(exported):
        for sample in family.samples:
            if sample.name not in (ATTEMPT_COUNTER, IO_COUNTER):
                continue
            for rule in rules:
                fields = {**sample.labels, '__name__': sample.name}
                value = ';'.join(fields.get(label, '') for label in rule['sourceLabels'])
                assert bool(re.fullmatch(rule['regex'], value)) == (rule['action'] == 'keep')
            assert sample.labels['revision'] == revision
            samples[sample.labels.get('outcome') or sample.labels['unit']] = sample.value
    expected = dict.fromkeys(('claimed_slot', *IO_UNITS), 0) if expected_available else {}
    assert samples == expected


def budget():
    return ArtifactReadBudget(time.monotonic() + 20, sampler.MAX_MANIFEST_TOTAL, 14)


def test_sample_enabled_for_exact_service_window(monkeypatch):
    start = 1_800_000_000
    monkeypatch.setenv('RECORD_WAL_SAMPLE_START_EPOCH', str(start))
    monkeypatch.setenv('K_SERVICE', 'backend-integration')
    assert config.slot_at(start) is None
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    assert config.slot_at(start - 1) is None
    assert config.slot_at(start) == config.slot_at(start + 179)
    assert config.slot_at(start + 180) == config.slot_at(start) + 1
    assert config.slot_at(start + 86_399) is None
    assert config.slot_at(start + 86_400) is None
    assert len({config.slot_at(now) for now in range(start, start + 86_400, 180)}) == 480
    monkeypatch.setenv('RECORD_WAL_SAMPLE_START_EPOCH', str(start + 1))
    assert config.slot_at(start + 1) is None


def test_point_read_budget_refuses_before_the_eleventh_read():
    reads = sampler.SampleReads(budget())
    for _ in range(10):
        assert reads.timeout(1) == 1
    with pytest.raises(ArtifactReadLimit):
        reads.timeout(1)
    assert reads.issued == 10


def test_slot_contenders_share_one_create_without_retry(monkeypatch):
    ref = Mock()
    ref.create.side_effect = [None, AlreadyExists('claimed')]
    intake_reference = Mock(return_value=ref)
    monkeypatch.setattr(state.FirestoreTransaction, 'intake_reference', intake_reference)
    store1 = SimpleNamespace(client=object(), namespace='prod')
    store2 = SimpleNamespace(client=object(), namespace='other-revision')
    assert state.claim_slot(store1, 44, budget())
    assert not state.claim_slot(store2, 44, budget())
    assert intake_reference.call_args_list[0].args[1:] == intake_reference.call_args_list[1].args[1:]
    assert all(call.kwargs == {'timeout': 0.25, 'retry': None} for call in ref.create.call_args_list)
    ref.get.assert_not_called()


def _pack(tmp_path):
    path = tmp_path / 'audio_device_opus_16000_1_fs320_1700000000.bin'
    payloads = [bytes((0xF8, index)) for index in range(10)]
    path.write_bytes(b''.join(struct.pack('<I', len(payload)) + payload for payload in payloads))
    return path


def test_counts_encoded_packet_matches_and_clock_without_releasing_custody(tmp_path):
    path = _pack(tmp_path)
    files = sampler.read_staged_packets([path], budget())
    _, size, wal = files[0]
    live = [Packet(p.digest, p.ticks, p.start + 2 * CLOCK_RATE, p.size) for p in wal]
    measured, offsets = sampler._count(files, [live], {}, False, budget())
    assert measured == {('duplicate', 'bytes'): size, ('duplicate', 'ticks'): 9600}
    assert offsets == {'250ms_to_5s': 1}
    # An equally plausible placement on another run invalidates the match.
    measured, offsets = sampler._count(files, [live, live], {}, False, budget())
    assert measured == {('ambiguous', 'bytes'): size, ('ambiguous', 'ticks'): 9600}
    assert not offsets


def test_bracketed_hole_remains_ambiguous_with_unverified_upload_ordinals(tmp_path):
    path = _pack(tmp_path)
    files = sampler.read_staged_packets([path], budget())
    _, _, wal = files[0]
    live = [
        Packet(p.digest, p.ticks, p.start, p.size, ('track', 0, index))
        for index, p in enumerate(wal)
        if index not in {4, 5}
    ]
    claims = {
        path.name: {
            'codec': 'opus',
            'frame_count': 10,
            'capture_root': 'track',
            'clock_epoch': 0,
            'source_frame_start': 0,
        }
    }
    counted, _ = sampler._count(files, [live], claims, True, budget())
    assert counted['ambiguous_bracketed', 'ticks'] == 1920
    assert ('gap', 'ticks') not in counted
    counted, _ = sampler._count(files, [live], claims, False, budget())
    assert not counted['ambiguous_bracketed', 'ticks']
    assert counted['ambiguous', 'ticks'] == 1920
    counted, _ = sampler._count(files, [live], {}, True, budget())
    assert not counted['ambiguous_bracketed', 'ticks']
    assert counted['ambiguous', 'ticks'] == 1920


def test_manifest_body_only_with_both_preconditions(monkeypatch):
    media = SimpleNamespace(
        name='raw-live/owner/record/pack/hash.bin',
        generation=123,
        size=6,
        metadata={
            'format': WAL_FORMAT,
            'codec': 'opus',
            'source_layout': 'mono',
            'conversation_id': 'record',
            'clock_source': 'server_projected',
            'consent_state': 'private_cloud_sync_enabled',
            'custody_schema': 'audio_custody_v1',
            'channels': '1',
            'sample_rate': '16000',
            'sha256': 'b' * 64,
            'encrypted': 'false',
        },
    )
    payload = json.dumps(
        {
            'schema': 'audio_custody_v1',
            'media': {'bucket': 'private', 'path': media.name, 'generation': '123', 'sha256': 'b' * 64},
            'capture': {'sample_rate': 16000, 'format': WAL_FORMAT, 'channels': 1},
            'frames': [
                {
                    'sequence': 0,
                    'byte_offset': 0,
                    'bytes': 6,
                    'start': 1_700_000_000,
                    'gap_before': False,
                    'samples': 320,
                    'sha256': 'a' * 64,
                }
            ],
        }
    ).encode()
    listed = SimpleNamespace(
        name='audio-outbox/owner/record/pack/hash.bin',
        size=len(payload),
        generation=456,
        metageneration=5,
        metadata={
            'format': 'audio-custody-manifest-v1',
            'conversation_id': 'record',
            'encrypted': 'false',
            'sha256': hashlib.sha256(payload).hexdigest(),
        },
    )
    blob = Mock()
    blob.download_as_bytes.return_value = payload
    bucket = SimpleNamespace(name='private', blob=Mock(return_value=blob))
    spent = budget()
    assert sampler._manifest(bucket, 'owner', 'record', media, listed, spent)[0].ticks == 960
    bucket.blob.assert_called_once_with(listed.name)
    assert blob.download_as_bytes.call_args.kwargs['if_generation_match'] == 456
    assert blob.download_as_bytes.call_args.kwargs['if_metageneration_match'] == 5
    assert blob.download_as_bytes.call_args.kwargs['retry'] is None
    assert blob.download_as_bytes.call_args.kwargs['raw_download'] is True
    assert spent.received_bytes == len(payload)

    bound = json.loads(payload)
    root = '00000000-0000-4000-8000-000000000001'
    mark = {'device': 'a' * 64, 'ring': '7', 'seq': 4, 'first': 0, 'counts': [2]}
    bound['frames'][0]['source'] = dict(capture_root=root, clock_epoch=1, source_frame=2, ring_mark=mark)
    wire = json.dumps(bound).encode()
    listed.size = len(wire)
    listed.metadata['sha256'] = hashlib.sha256(wire).hexdigest()
    blob.download_as_bytes.return_value = wire
    frame = sampler._manifest(bucket, 'owner', 'record', media, listed, budget(), positions=True)[0]
    assert frame.ring_mark == ('a' * 64, '7', 4, 0, (2,))
    assert frame.source == (root, 1, 2)
    media.generation += 1
    with pytest.raises(ValueError):
        sampler._manifest(bucket, 'owner', 'record', media, listed, spent)
    media.generation -= 1
    for invalid in (b'null', b'[]', b'"manifest"'):
        listed.size = len(invalid)
        listed.metadata['sha256'] = hashlib.sha256(invalid).hexdigest()
        blob.download_as_bytes.return_value = invalid
        with pytest.raises(ValueError, match='manifest must be a JSON object'):
            sampler._manifest(bucket, 'owner', 'record', media, listed, budget())


def test_continuation_is_ambiguous_and_never_paginated():
    bucket = Mock()
    iterator = bucket.list_blobs.return_value
    iterator.pages = iter([[object()]])
    iterator.next_page_token = 'more-results'
    spent = budget()
    with pytest.raises(ArtifactReadLimit):
        sampler._page(bucket, 'bounded/', 6, spent)
    assert spent.objects == 1
    assert bucket.list_blobs.call_args.kwargs['retry'] is None


@pytest.mark.asyncio
async def test_privacy_race_drops_the_sample_before_any_measurement_publishes(monkeypatch, tmp_path):
    slot = 5001
    revision = 'backend-sync-privacy-fixture'
    monkeypatch.setattr(sampler, 'slot_at', lambda now: slot)
    monkeypatch.setattr(sampler, '_latest_attempted', -1)
    monkeypatch.setattr(sampler, '_REVISION', revision)
    monkeypatch.setattr(state, 'claim_slot', Mock(return_value=True))
    monkeypatch.setattr(
        state, 'authority', Mock(side_effect=[(1, {}), BatchPrivacyBlocked('privacy_generation_changed')])
    )
    monkeypatch.setattr(sampler, 'read_manifest_inventory', Mock(return_value=([], False)))
    counted = Mock(return_value=(Counter(), Counter()))
    monkeypatch.setattr(sampler, '_count', counted)
    attempts = Mock()
    monkeypatch.setattr(sampler, 'attempts', attempts)

    async def direct(executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(sampler, 'run_blocking', direct)
    content = next(
        str(i) for i in range(10000) if int(hashlib.sha256(str(i).encode()).hexdigest()[:12], 16) % 1000 == 0
    )
    await sampler.observe(
        store=object(),
        uid='owner',
        cid='record',
        source='device',
        device='model',
        paths=[str(_pack(tmp_path))],
        content_id=content,
        claims={},
        status_code=503,
        has_jobs=True,
    )
    counted.assert_not_called()
    attempts.labels.assert_any_call('authority_refused', revision)
    assert state.authority.call_args.kwargs['expected_generation'] == 1


def test_alternate_chunks_suppress_gaps_without_discarding_positive_evidence(monkeypatch, tmp_path):
    path = _pack(tmp_path)
    files = sampler.read_staged_packets([path], budget())
    _, size, wal = files[0]
    media = SimpleNamespace(name='raw-live/owner/record/pack/hash.bin')
    listed = SimpleNamespace(name='audio-outbox/owner/record/pack/hash.bin')
    root = Mock()
    root.list_blobs.side_effect = [
        SimpleNamespace(pages=iter([[media]]), next_page_token=None),
        SimpleNamespace(pages=iter([[listed]]), next_page_token=None),
        SimpleNamespace(pages=iter([[object()]]), next_page_token='another-chunk'),
    ]
    monkeypatch.setattr(sampler, 'get_private_cloud_sync_bucket', lambda: root)
    monkeypatch.setattr(sampler, '_manifest', lambda *_, **kwargs: wal)
    inventory_budget = budget()
    runs, no_alternate = sampler.read_manifest_inventory('owner', 'record', True, inventory_budget)
    measured, _ = sampler._count(files, runs, {}, no_alternate, budget())
    assert not no_alternate
    assert measured['duplicate', 'bytes'] == size
    assert inventory_budget.objects == 3
    assert root.list_blobs.call_args.kwargs['page_size'] == 1


def test_staged_durations_come_from_headers_and_bad_sibling_keeps_its_byte_count(tmp_path):
    variable = _pack(tmp_path)
    short, nominal = bytes((0xF0, 1)), bytes((0xF8, 2))
    variable.write_bytes(struct.pack('<I', len(short)) + short + struct.pack('<I', len(nominal)) + nominal)
    bad = variable.with_name(variable.name.replace('1700000000', '1700000010'))
    bad.write_bytes(struct.pack('<I', 100) + short)
    files = sampler.read_staged_packets([str(variable), str(bad)], budget())
    measured, _ = sampler._count(files, [], {}, False, budget())
    assert measured['ambiguous', 'ticks'] == 480 + 960
    assert measured['ambiguous', 'bytes'] == variable.stat().st_size + bad.stat().st_size
    assert measured['ambiguous', 'unknown_duration_files'] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(('status', 'dispatch'), [(503, 'refused'), (200, 'accepted'), (202, 'accepted')])
async def test_observe_publishes_counted_duplicate_bytes_under_the_existing_reply(
    monkeypatch, tmp_path, status, dispatch
):
    path = _pack(tmp_path)
    _, size, wal = sampler.read_staged_packets([str(path)], budget())[0]
    monkeypatch.setattr(sampler, 'slot_at', lambda now: 5002)
    monkeypatch.setattr(sampler, '_latest_attempted', -1)
    monkeypatch.setattr(state, 'claim_slot', Mock(return_value=True))
    revision = 'backend-sync-active-fixture'
    monkeypatch.setattr(sampler, '_REVISION', revision)

    def authority(store, uid, cid, source, device, budget, reads, **options):
        reads.timeout(1)
        return 1, {}

    def inventory(uid, cid, candidate, budget):
        budget.begin()
        budget.reserve(17)
        budget.received_bytes += 17
        return [wal], False

    monkeypatch.setattr(state, 'authority', authority)
    monkeypatch.setattr(sampler, 'read_manifest_inventory', inventory)
    observed = Mock()
    monkeypatch.setattr(sampler, 'totals', observed)

    async def direct(executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(sampler, 'run_blocking', direct)
    content = next(
        str(i) for i in range(10000) if int(hashlib.sha256(str(i).encode()).hexdigest()[:12], 16) % 1000 == 0
    )
    registry = prometheus_client.REGISTRY
    claimed = {'outcome': 'claimed_slot', 'revision': revision}
    io_labels = [{'unit': unit, 'revision': revision} for unit in IO_UNITS]
    previous_claims = registry.get_sample_value(ATTEMPT_COUNTER, claimed) or 0
    previous_io = [registry.get_sample_value(IO_COUNTER, labels) or 0 for labels in io_labels]
    await sampler.observe(
        store=object(),
        uid='owner',
        cid='record',
        source='device',
        device='model',
        paths=[str(path)],
        content_id=content,
        claims={},
        status_code=status,
        has_jobs=True,
    )
    assert [call.args for call in observed.labels.call_args_list] == [
        (dispatch, 'duplicate', 'bytes'),
        (dispatch, 'duplicate', 'ticks'),
    ]
    assert [call.args for call in observed.labels.return_value.inc.call_args_list] == [(size,), (9600,)]
    assert registry.get_sample_value(ATTEMPT_COUNTER, claimed) == previous_claims + 1
    current_io = [registry.get_sample_value(IO_COUNTER, labels) for labels in io_labels]
    assert current_io == [value + increase for value, increase in zip(previous_io, (2, 1, 17))]


def test_read_manifest_inventory_skips_empty_unframed_zero_sample_pack(monkeypatch):
    diag_payload = b'\xde\xad\xbe\xef'
    diag_raw = struct.pack('<I', len(diag_payload)) + diag_payload
    media_name_path = 'raw-live/owner/record/pack-empty/0.bin'
    manifest_name_path = 'audio-outbox/owner/record/pack-empty/manifest.json'
    manifest_bytes = json.dumps(
        {
            'schema': 'audio_custody_v1',
            'media': {
                'bucket': 'private',
                'path': media_name_path,
                'generation': '10',
                'sha256': hashlib.sha256(diag_raw).hexdigest(),
            },
            'capture': {'sample_rate': 16000, 'format': WAL_FORMAT, 'channels': 1},
            'frames': [
                {
                    'sequence': 0,
                    'byte_offset': 0,
                    'bytes': len(diag_raw),
                    'start': 1_700_000_000.0,
                    'gap_before': False,
                    'samples': 0,
                    'sha256': hashlib.sha256(diag_payload).hexdigest(),
                }
            ],
        }
    ).encode()
    media_blob = SimpleNamespace(
        name=media_name_path,
        generation=10,
        metageneration=1,
        size=len(diag_raw),
        metadata={
            'format': WAL_FORMAT,
            'codec': 'opus',
            'source_layout': 'mono',
            'conversation_id': 'record',
            'clock_source': 'server_projected',
            'consent_state': 'private_cloud_sync_enabled',
            'custody_schema': 'audio_custody_v1',
            'channels': '1',
            'sample_rate': '16000',
            'sha256': hashlib.sha256(diag_raw).hexdigest(),
            'encrypted': 'false',
        },
    )
    manifest_blob = SimpleNamespace(
        name=manifest_name_path,
        generation=11,
        metageneration=1,
        size=len(manifest_bytes),
        metadata={
            'format': 'audio-custody-manifest-v1',
            'conversation_id': 'record',
            'encrypted': 'false',
            'sha256': hashlib.sha256(manifest_bytes).hexdigest(),
        },
    )
    dl_blob = Mock()
    dl_blob.download_as_bytes.return_value = manifest_bytes

    def list_blobs(prefix='', **_kwargs):
        if prefix.startswith('raw-live/'):
            return SimpleNamespace(pages=iter([[media_blob]]), next_page_token=None)
        if prefix.startswith('audio-outbox/'):
            return SimpleNamespace(pages=iter([[manifest_blob]]), next_page_token=None)
        return SimpleNamespace(pages=iter([[]]), next_page_token=None)

    bucket = SimpleNamespace(name='private', list_blobs=list_blobs, blob=Mock(return_value=dl_blob))
    monkeypatch.setattr(sampler, 'get_private_cloud_sync_bucket', lambda: bucket)
    versions = []
    runs, no_alt = sampler.read_manifest_inventory('owner', 'record', False, budget(), versions=versions)
    assert runs == []
    assert versions == []
    assert no_alt is False


def test_manifest_pcm_positions_rejects_unframed_zero_sample_row():
    media = SimpleNamespace(
        name='raw-live/owner/record/pack/hash.bin',
        generation=123,
        size=4,
        metadata={
            'format': 'pcm16le',
            'codec': 'pcm16',
            'source_layout': 'mono',
            'conversation_id': 'record',
            'clock_source': 'server_projected',
            'consent_state': 'private_cloud_sync_enabled',
            'custody_schema': 'audio_custody_v1',
            'channels': '1',
            'sample_rate': '16000',
            'sha256': 'b' * 64,
            'encrypted': 'false',
        },
    )
    payload = json.dumps(
        {
            'schema': 'audio_custody_v1',
            'media': {'bucket': 'private', 'path': media.name, 'generation': '123', 'sha256': 'b' * 64},
            'capture': {'sample_rate': 16000, 'format': 'pcm16le', 'channels': 1},
            'frames': [
                {
                    'sequence': 0,
                    'byte_offset': 0,
                    'bytes': 4,
                    'start': 1_700_000_000,
                    'gap_before': False,
                    'samples': 0,
                    'sha256': 'a' * 64,
                }
            ],
        }
    ).encode()
    listed = SimpleNamespace(
        name='audio-outbox/owner/record/pack/hash.bin',
        size=len(payload),
        generation=456,
        metageneration=5,
        metadata={
            'format': 'audio-custody-manifest-v1',
            'conversation_id': 'record',
            'encrypted': 'false',
            'sha256': hashlib.sha256(payload).hexdigest(),
        },
    )
    blob = Mock()
    blob.download_as_bytes.return_value = payload
    bucket = SimpleNamespace(name='private', blob=Mock(return_value=blob))
    with pytest.raises(ValueError, match='invalid frame duration'):
        sampler._manifest(bucket, 'owner', 'record', media, listed, budget(), positions=True)
