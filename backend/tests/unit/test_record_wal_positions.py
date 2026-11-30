"""Synthetic upload, immutable mark and admitted-slice evidence for SCA-5807."""

import hashlib
import json
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import record_wal_duplicate as ledger
from utils.batch_pipeline import record_wal_duplicate as duplicate, record_wal_positions as positions
from utils.batch_pipeline.record_wal_alignment import Packet
from utils.capture_evidence import parse_live_frame, parse_sync_file_claims
from utils.wal_source_positions import record_upload_claims

ROOT = '00000000-0000-4000-8000-000000000001'
DEVICE = 'a' * 64
NAME = 'audio_fixture_opus_16000_1_fs160_100.bin'
SHA = 'b' * 64


def position(counts=(1, 0, 2)):
    return {
        'kind': 'drain',
        'ring': '7',
        'device': DEVICE,
        'seq': 4,
        'offset': 0,
        'counts': list(counts),
        'samples_per_frame': 160,
        'sha256': SHA,
    }


def item(pos=None, name=NAME):
    return {
        'name': name,
        'channel': 'mono',
        'rate_hz': 16000,
        'codec': 'opus',
        'frame_count': 3,
        'position': pos if pos is not None else position(),
    }


def parse(files):
    wire = json.dumps({'version': 1, 'files': files})
    names = [f['name'] for f in files]
    legacy = parse_sync_file_claims(wire, names)
    return record_upload_claims(wire, names, legacy)


def packet(i, mark=None):
    return Packet(str(i), 480, i * 90000, 5, (ROOT, 1, i), mark)


def fixture(covered=(0, 1, 2), marks=True):
    # Separate marks around an empty record. Wall times are intentionally disjoint.
    runs = [
        [
            packet(0),
            packet(1, (DEVICE, '7', 4, 0, (1,)) if marks else None),
            packet(2),
            packet(3, (DEVICE, '7', 6, 1, (2,)) if marks else None),
        ]
    ]
    return duplicate.Inventory(runs, {(0, i) for i in covered}, [], ('archive-session',), ('generation',))


def staged():
    packets = [Packet(str(i), 480, 100 + 480 * i, 5) for i in range(3)]
    return [(NAME, 27, packets)], {
        NAME: {'sha256': SHA, 'size': 27, 'codec': 'opus', 'sample_rate': 16000, 'frame_size': 160, 'frame_count': 3}
    }


def compare(inventory, files=None):
    return positions.placements(*staged(), parse(files or [item()]), inventory, duplicate._budget())


def test_empty_records_skip_coordinates_and_every_frame_is_verified():
    result, measured = compare(fixture())
    assert all(result)
    assert measured['drain', 'matched'] == pytest.approx(0.03)
    assert measured['drain', 'unknown'] == 0
    assert parse([item()])[NAME].get('capture_root') is None


def test_partial_overlap_suppressed_marks_and_wrong_digests():
    result, measured = compare(fixture((0, 2)))
    assert result == [None]
    assert measured['drain', 'matched'] == pytest.approx(0.02)
    assert measured['drain', 'unknown'] == pytest.approx(0.01)
    assert compare(fixture(marks=False))[1]['drain', 'unknown'] == pytest.approx(0.03)
    inventory = fixture()
    inventory.runs[0][0] = Packet('other', 480, 42, 5, (ROOT, 1, 0))
    result, measured = compare(inventory)
    assert result == [None]
    assert measured['drain', 'conflict'] == pytest.approx(0.01)
    assert compare(fixture(), [item(position((2, 0, 1)))])[0] == [None]


def test_mark_cannot_cross_an_archive_session_or_reuse_an_ordinal():
    inventory = fixture()
    inventory.runs.append([packet(0)])
    inventory.capture_sessions += ('other',)
    inventory.fingerprints += ('other-version',)
    assert compare(inventory)[1]['drain', 'conflict'] == pytest.approx(0.01)
    inventory = fixture()
    inventory.runs[0].append(packet(4, (DEVICE, '7', 9, 0, (1,))))
    assert compare(inventory)[0] == [None]


@pytest.mark.asyncio
async def test_mixed_bundle_and_partial_overlap_never_dispatch_receipt(monkeypatch):
    async def inline(executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    layout, desc = staged()

    def read(paths, budget, *, descriptors, positions):
        descriptors.update(desc)
        return layout + [(p, 5, []) for p in paths if p not in desc]

    monkeypatch.setattr(duplicate, 'run_blocking', inline)
    monkeypatch.setattr(duplicate.sample, 'read_staged_packets', read)
    reconcile = Mock(return_value=SimpleNamespace(prior=False, scope=SimpleNamespace(source={})))
    monkeypatch.setattr(duplicate.ledger, 'reconcile', reconcile)
    for paths, covered in (([NAME, 'old.bin'], (0, 1, 2)), ([NAME], (0, 1))):
        monkeypatch.setattr(duplicate, '_inventory', lambda *a, **kw: fixture(covered))
        claims = parse([item()] + ([{'name': 'old.bin'}] if len(paths) > 1 else []))
        assert (
            await duplicate.evaluate(
                None, 'u', 'c', 'omi', 'phone', 'content', None, paths, claims, 'settle', positioned=True
            )
            is None
        )
        assert not any(call.kwargs.get('commit') for call in reconcile.call_args_list)


@pytest.mark.asyncio
async def test_proved_upload_commits_once_and_replay_after_rollback_reads_only(monkeypatch):
    async def inline(executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    layout, desc = staged()

    def read(paths, budget, *, descriptors, positions):
        descriptors.update(desc)
        return layout

    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_SOURCE_FENCE_VERIFIED', 'true')
    # The fence qualifies; only an explicit cohort enables settlement (review F3).
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_PERCENT', '100')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'true')
    monkeypatch.setattr(duplicate, 'run_blocking', inline)
    monkeypatch.setattr(duplicate.sample, 'read_staged_packets', read)
    recheck = Mock()
    monkeypatch.setattr(duplicate, '_recheck', recheck)
    inventory = Mock(return_value=fixture())
    monkeypatch.setattr(duplicate, '_inventory', inventory)
    pre = SimpleNamespace(prior=False, scope=SimpleNamespace(source={}))
    saved = SimpleNamespace(prior=False, reply={'status': 'completed'}, marked=True, receipt_writes=2)
    reconcile = Mock(side_effect=[pre, pre, saved, SimpleNamespace(prior=True, reply=saved.reply)])
    monkeypatch.setattr(ledger, 'reconcile', reconcile)
    args = (None, 'u', 'c', 'omi', 'phone', 'content', None)
    claims = parse([item()])
    measured = positions.ObservedClaims(claims)
    assert await duplicate.evaluate(*args, [NAME], measured, 'measure', positioned=True) is None
    assert measured.measured['drain', 'matched'] == pytest.approx(0.03)
    reconcile.assert_called_once()
    recheck.assert_not_called()

    assert await duplicate.evaluate(*args, [NAME], claims, 'settle', positioned=True) == saved.reply
    assert reconcile.call_args.kwargs['commit'] is True
    recheck.assert_called_once()
    monkeypatch.setenv('RECORD_WAL_SOURCE_POSITIONS_ENABLED', 'false')
    assert duplicate.position_mode('u') == 'off'
    assert await duplicate.replay(*args, claims) == saved.reply
    assert inventory.call_count == 2
    assert sum(c.kwargs.get('commit', False) for c in reconcile.call_args_list) == 1


def test_mic_sample_and_socket_control_require_actual_sample_coordinate(monkeypatch):
    s1 = {'clock_epoch': 1, 'source_frame_start': 0, 'capture_root': ROOT}
    mic = {
        **item(),
        **s1,
        'codec': 'pcm16',
        'position': {'kind': 'mic', 'sample': 320, 'epoch': ROOT, 'sha256': SHA, 'samples_per_frame': 160},
    }
    control = {
        'capture_root': ROOT,
        'clock_epoch': 1,
        'source_frame': 0,
        'version': 1,
        'byte_length': 320,
        'mic_sample': 320,
        'mic_epoch': ROOT,
    }
    assert parse_live_frame(control, 319) is None
    assert parse_live_frame(control, 320)['mic_sample'] == 320
    inventory = fixture()
    layout, desc = staged()
    desc[NAME]['codec'] = 'pcm16'
    inventory.runs = [
        [
            Packet(str(i), 480, i, 5, (ROOT, 1, i), mic_sample=320 + i * 160, mic_epoch=ROOT, codec='pcm16')
            for i in range(3)
        ]
    ]
    claims = parse([mic])
    assert all(positions.placements(layout, desc, claims, inventory, duplicate._budget())[0])
    mic['position']['sample'] += 160
    assert positions.placements(layout, desc, parse([mic]), inventory, duplicate._budget())[0] == [None]
    monkeypatch.setenv('RECORD_WAL_SOURCE_POSITIONS_ENABLED', 'off')
    assert 'mic_sample' not in parse_live_frame(control, 320)
    legacy = {**mic, **s1}
    del legacy['position']
    assert duplicate.legacy_claims(claims, 1) == parse([legacy])


def test_sealed_pcm_file_matches_generation_pinned_live_manifest(tmp_path):
    from utils.batch_pipeline import record_wal_sample as sample

    path = tmp_path / 'audio_phonemic_pcm16_16000_1_fs160_1700000000.bin'
    raw = bytes(320)
    path.write_bytes(struct.pack('<I', len(raw)) + raw)
    desc = {}
    layout = sample.read_staged_packets([path], duplicate._budget(), descriptors=desc, positions=True)
    control = dict(
        version=1, byte_length=320, capture_root=ROOT, clock_epoch=1, source_frame=9, mic_epoch=ROOT, mic_sample=160
    )
    digest = hashlib.sha256(raw).hexdigest()
    fmt = dict(format='pcm16le', codec='pcm16', sample_rate='16000', channels='1')
    media = SimpleNamespace(
        name='raw-live/u/c/pack.bin',
        generation=1,
        metageneration=1,
        size=320,
        metadata=dict(
            fmt,
            sha256=digest,
            encrypted='false',
            source_layout='mono',
            conversation_id='c',
            clock_source='server_projected',
            consent_state='private_cloud_sync_enabled',
            custody_schema='audio_custody_v1',
        ),
    )
    body = json.dumps(
        dict(
            schema='audio_custody_v1',
            media=dict(bucket='private', path=media.name, generation='1', sha256=digest),
            capture=fmt,
            frames=[
                dict(
                    sequence=0,
                    start=1,
                    gap_before=False,
                    samples=160,
                    byte_offset=0,
                    bytes=320,
                    sha256=digest,
                    source=parse_live_frame(control, 320),
                )
            ],
        )
    ).encode()
    listed = SimpleNamespace(
        name='audio-outbox/u/c/pack/manifest',
        size=len(body),
        generation=2,
        metageneration=1,
        metadata=dict(
            format='audio-custody-manifest-v1',
            conversation_id='c',
            encrypted='false',
            sha256=hashlib.sha256(body).hexdigest(),
        ),
    )
    bucket = Mock()
    bucket.name = 'private'
    bucket.blob.return_value.download_as_bytes.return_value = body
    run = sample._manifest(bucket, 'u', 'c', media, listed, duplicate._budget(), positions=True)
    inv = duplicate.Inventory([run], {(0, 0)}, [], ('archive',), ('versions',))
    pos = dict(kind='mic', sample=160, epoch=ROOT, samples_per_frame=160, sha256=desc[path.name]['sha256'])
    claim = dict(
        item(pos, path.name), codec='pcm16', frame_count=1, capture_root=ROOT, clock_epoch=1, source_frame_start=9
    )
    result, measured = positions.placements(layout, desc, parse([claim]), inv, duplicate._budget())
    assert all(result)
    assert measured['mic', 'matched'] == 0.01


def test_released_receipt_keeps_its_closed_source_schema():
    from utils.other.live_audio_archive import _receipt_frame

    triple = {'capture_root': ROOT, 'clock_epoch': 1, 'source_frame': 3}
    mark = {'device': DEVICE, 'ring': '7', 'seq': 5, 'first': 0, 'counts': [1, 2]}
    control = dict(triple, version=1, byte_length=10, ring_mark=mark)
    row = {'source': parse_live_frame(control, 10), 'samples': 160}
    assert row['source']['ring_mark'] == mark
    assert _receipt_frame(row)['source'] == triple
    assert row['source']['ring_mark'] == mark
    assert 'ring_mark' not in parse_live_frame(dict(control, source_frame=2), 10)


@pytest.mark.asyncio
async def test_unbound_drain_counts_unknown_and_disabled_upload_uses_legacy_claims(monkeypatch):
    header = json.dumps({'version': 1, 'files': [item()]})
    counter = positions.seconds.labels('drain', 'unknown')._value
    start = counter.get()

    async def unbound(**kwargs):
        return None

    assert await positions.observe_upload(unbound, header, [NAME], capture_claims={}) is None
    assert counter.get() == pytest.approx(start + 0.03)
    monkeypatch.setenv('RECORD_WAL_SOURCE_POSITIONS_ENABLED', 'false')
    assert await positions.observe_upload(unbound, header, [NAME], capture_claims={}) is None
    assert counter.get() == pytest.approx(start + 0.03)


def test_position_claim_replay_accepts_app_rollback_and_rejects_changed_position():
    s1 = {'clock_epoch': 1, 'source_frame_start': 0, 'capture_root': ROOT}
    files = [{**item({**position(), 'kind': 'live'}), **s1}]
    claims = parse(files)
    request = duplicate._request('u', 'c', 'omi', 'phone', 'content', None, claims)
    stored = {'claim_digest': request.claim_digest, 'legacy_claim_digest': request.legacy_claim_digest}
    assert ledger._same_claims(request, stored)
    rolled = duplicate._request('u', 'c', 'omi', 'phone', 'content', None, duplicate.legacy_claims(claims, 1))
    assert ledger._same_claims(rolled, stored)
    files[0]['position']['seq'] += 1
    changed = duplicate._request('u', 'c', 'omi', 'phone', 'content', None, parse(files))
    assert not ledger._same_claims(changed, stored)


def test_verified_fence_alone_measures_positions_without_settling(monkeypatch):
    # Review F3: verifying the Release fence qualifies the source; an explicit
    # RECORD_WAL_DUPLICATE_PERCENT cohort is still required to settle.
    from config import record_wal_duplicate as config

    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_SOURCE_FENCE_VERIFIED', 'true')
    monkeypatch.delenv('RECORD_WAL_DUPLICATE_PERCENT', raising=False)
    monkeypatch.delenv('RECORD_WAL_DUPLICATE_SHADOW_EPOCH', raising=False)
    assert config.mode('u', 1795000000.0, positioned=True) == ('off', None)
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_PERCENT', '100')
    assert config.mode('u', 1795000000.0, positioned=True) == ('settle', None)
