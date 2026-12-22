"""Synthetic Opus through Listen custody, Pusher storage and encrypted record refs."""

from dataclasses import asdict, replace
import hashlib
import json
import math
import struct
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import NotFound

from config.audio_custody import packet_projection
from tests.unit.test_audio_durable_outbox import host, remote  # noqa: F401
from tests.unit.test_batch_pipeline_artifacts import item, setup as artifact_store
from utils.batch_pipeline.source_audio import MAGIC, materialize
from utils.other import storage
from utils.other.audio_opus import _get_opuslib
from utils.other.audio_outbox import AudioReceipt, commit_pcm_window
from utils.other.listen_packet_projection import PacketCut, PacketProjectionWriter
from utils.other.live_audio_archive import LiveAudioArchive
from utils.other.raw_audio import decode_capture
from utils.pusher_audio_window import append_window_run
from utils.pusher_protocol import ByteBudget


def enable_packet_qa(monkeypatch, uid='owner'):
    monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '100')
    monkeypatch.setenv('LISTEN_PACKET_PROJECTION_QA_OWNER_SHA256', hashlib.sha256(uid.encode()).hexdigest())


def test_packet_projection_requires_an_identified_owner(monkeypatch):
    enable_packet_qa(monkeypatch)
    assert packet_projection('owner')
    assert not packet_projection(None)
    assert not packet_projection('')


def _write_chunk(bucket, data, start, cuts, sequence):
    buffer = bytearray()
    frame, stored = append_window_run(
        durable=True,
        sequence=sequence,
        packet_cuts=cuts,
        buffer=buffer,
        audio_data=data,
        start=start,
        budget=ByteBudget(len(data)),
    )
    assert stored
    receipt = commit_pcm_window(
        'owner', bytes(buffer), 'record', start, 16000, '1' * 32, sequence, [frame], framed=True
    )
    [path] = storage.upload_audio_chunks_batch(
        [dict(timestamp=start, data=data, custody_receipt=receipt.to_dict())],
        'owner',
        'record',
        'standard',
        sample_rate=16000,
        reconcile_prefix=False,
    )
    return receipt, dict(
        bucket=bucket.name,
        path=path,
        generation=bucket.blob(path).generation,
        sample_rate=16000,
        pcm_sha256=hashlib.sha256(data).hexdigest(),
        start_frame=0,
        offset_frame=0,
        frames=len(data) // 2,
    )


@pytest.fixture
async def capture(remote):
    h = host()
    h.request.codec = 'opus'
    h.is_multi_channel = False
    archive = LiveAudioArchive(h, packet_tags=True)
    opus = _get_opuslib()
    encoder, decoder = opus.Encoder(16000, 1, 'audio'), opus.Decoder(16000, 1)
    tags, packets, pcm = [], [], []
    for i in range(5):
        signal = struct.pack('<320h', *(int(13000 * math.sin(j / 7)) for j in range(i * 320, (i + 1) * 320)))
        packet = encoder.encode(signal, 320)
        if i == 0:
            # One VBR-free frame, one padding byte. Changing padding preserves the PCM.
            assert packet[0] & 3 == 0
            packet = bytes([packet[0] | 3, 0x41, 1]) + packet[1:] + b'\x00'
        packets.append(packet)
        pcm.append(decoder.decode(packet, 1920))
        tags.append(await archive.append(packet, 'record', 1000 + i * 0.02, 320, decoded=pcm[-1]))
        if i == 1:
            await archive.finish_recording('record')
    await archive.close()
    receipts = [AudioReceipt(**event.receipt) for event in h.events]
    assert len(receipts) == 2
    assert all(
        set(row) == {'sequence', 'byte_offset', 'bytes', 'start', 'samples', 'gap_before', 'sha256', 'source'}
        for event in h.events
        for row in event.frames
    )
    audio = b''.join(pcm)
    cuts = [PacketCut(tag, 0, 320) for tag in tags]
    left = [*cuts[:2], replace(cuts[2], samples=110)]
    right = [replace(cuts[2], offset=110, samples=210), *cuts[3:]]
    window1, first = _write_chunk(remote, audio[:1500], 1000.0, left, 0)
    window2, second = _write_chunk(remote, audio[1500:], 1000 + 750 / 16000, right, 1)
    windows = {first['path']: window1, second['path']: window2}

    def read(bucket, path, generation):
        assert bucket == remote.name
        return remote.blob(path, generation=generation).download_as_bytes(if_generation_match=generation)

    def read_chunk(bucket, path, generation):
        return read(bucket, path, generation), windows[path]

    def writer():
        return PacketProjectionWriter(
            'owner', archive.capture_session_id, remote.name, remote.name, receipts, read, read_chunk
        )

    return SimpleNamespace(
        windows=windows,
        receipts=receipts,
        writer=writer,
        first=first,
        second=second,
        packets=packets,
        audio=audio,
        left=left,
    )


async def test_no_packet_tags_by_default(remote):
    h = host()
    h.request.codec = 'opus'
    h.is_multi_channel = False
    archive = LiveAudioArchive(h)
    assert await archive.append(b'\xf8\xff\xfe', 'record', 1000, 320, decoded=bytes(640)) is None
    await archive.close()
    assert len(h.events) == 1


def test_continuous_packs_split_packet_and_clipped_committed_refs(capture, remote):
    case = capture
    a, b = case.receipts
    reset = decode_capture(remote.blob(b.path).data, json.loads(remote.blob(b.manifest_path).data)['capture'])
    assert reset != case.audio[1280:]
    writer = case.writer()
    first = writer.project('record', case.first['path'], case.first['generation'])
    second = writer.project('record', case.second['path'], case.second['generation'])
    refs = [
        first.bind(dict(case.first, offset_frame=319, frames=431)),
        second.bind(dict(case.second, start_frame=431, frames=211)),
    ]
    store, _, _ = artifact_store()
    work = replace(item(conversation_id='record'), owner_id='owner', duration_seconds=642 / 16000)
    body = (
        MAGIC
        + json.dumps(
            dict(owner_id='owner', conversation_id='record', capture_at=work.capture_at, context={}, references=refs)
        ).encode()
    )
    work = replace(work, audio_uri=store.stage_audio(work, body, record_origin=True))
    _, retained = store.load_record_source_table(work)
    assert retained == refs
    assert retained[0]['pusher_window_v1'] == case.windows[case.first['path']].to_dict()
    assert materialize(body, work, lambda ref: remote.blob(ref['path']).data)[44 : 44 + 1284] == case.audio[638:1922]
    x, y = retained[0]['listen_packets_v1']
    [z] = retained[1]['listen_packets_v1']
    assert [(r['first_sequence'], r['last_sequence'], r['packet_offset'], r['frames']) for r in (x, y, z)] == [
        (0, 1, 319, 321),
        (2, 2, 0, 110),
        (2, 3, 110, 211),
    ]
    assert [(r['pack_offset'], r['chunk_offset'], r['start_frame']) for r in (x, y, z)] == [
        (319, 319, 0),
        (0, 640, 321),
        (110, 0, 431),
    ]
    assert x['byte_end'] == len(remote.blob(a.path).data)
    assert y['byte_offset'] == z['byte_offset'] == 0
    assert y['byte_end'] == len(case.packets[2]) + 4
    assert z['byte_end'] == y['byte_end'] + len(case.packets[3]) + 4
    for row, source in ((x, a), (y, b), (z, b)):
        assert row['generation'] == int(source.generation)
        assert row['manifest_generation'] == int(source.manifest_generation)
        assert row['manifest_sha256'] == source.manifest_sha256
        assert row['sha256'] == source.sha256
        assert row['path'] == source.path and row['stream'] == case.left[0].packet.stream


@pytest.mark.parametrize(
    'change',
    [
        dict(generation=18),
        dict(generation=True),
        dict(bucket='other'),
        dict(path='chunks/owner/record/2.batch.bin'),
        dict(pcm_sha256='0' * 64),
        dict(offset_frame=1),
        dict(offset_frame=None),
        dict(offset_frame=False),
        dict(frames=True),
        dict(start_frame=-1),
        dict(frames=0),
        dict(start_frame=False),
        dict(sample_rate=8000),
    ],
)
def test_wrong_processed_reference(capture, change):
    c = capture
    chunk = c.writer().project('record', c.first['path'], c.first['generation'])
    with pytest.raises(ValueError):
        chunk.bind(c.first | change)


@pytest.mark.parametrize(
    'mutation',
    [
        'missing',
        'reorder',
        'duplicate',
        'offset',
        'stream',
        'conversation',
        'owner',
        'coordinate',
        'pcm_digest',
        'padding',
        'raw',
        'manifest',
        'media_generation',
        'manifest_generation',
        'wrong_bucket',
        'chunk_generation',
        'processed',
        'reset',
        'missing_pack',
        'short',
        'byte_offset',
        'pack_order',
        'repeated_pack',
        'no_cuts',
        'window_generation',
        'wrong_window',
    ],
)
def test_mutations_cannot_emit_mapping(capture, remote, mutation):
    c = capture
    a, b = c.receipts
    cuts = list(c.left)
    packet = cuts[0].packet
    generation = c.first['generation']
    window = c.windows[c.first['path']]
    if mutation == 'no_cuts':
        cuts.clear()
    elif mutation == 'window_generation':
        c.windows[c.first['path']] = replace(window, manifest_generation='19')
    elif mutation == 'wrong_window':
        c.windows[c.first['path']] = c.windows[c.second['path']]
    elif mutation == 'missing':
        del cuts[1]
    elif mutation == 'reorder':
        cuts.reverse()
    elif mutation == 'duplicate':
        cuts[1] = cuts[0]
    elif mutation == 'offset':
        cuts[0] = replace(cuts[0], offset=1, samples=319)
    elif mutation == 'short':
        cuts[-1] = replace(cuts[-1], samples=109)
    elif mutation == 'padding':
        alternate = c.packets[0][:-1] + b'\x01'
        assert _get_opuslib().Decoder(16000, 1).decode(alternate, 1920) == c.audio[:640]
        cuts[0] = replace(cuts[0], packet=replace(packet, sha256=hashlib.sha256(alternate).hexdigest()))
    elif mutation in ('raw', 'manifest', 'processed'):
        blob = remote.blob({'raw': b.path, 'manifest': a.manifest_path, 'processed': c.first['path']}[mutation])
        blob.data = blob.data[:-1] + bytes([blob.data[-1] ^ 1])
    elif mutation in ('media_generation', 'manifest_generation', 'wrong_bucket'):
        field = {
            'media_generation': 'generation',
            'manifest_generation': 'manifest_generation',
            'wrong_bucket': 'bucket',
        }[mutation]
        c.receipts[1] = replace(b, **{field: '18'})
    elif mutation == 'chunk_generation':
        generation += 1
    elif mutation == 'reset':
        reset = decode_capture(remote.blob(b.path).data, json.loads(remote.blob(b.manifest_path).data)['capture'])
        remote.blob(c.first['path']).data = c.audio[:1280] + reset[:220]
    elif mutation == 'missing_pack':
        c.receipts.pop()
    elif mutation == 'pack_order':
        c.receipts.reverse()
    elif mutation == 'repeated_pack':
        c.receipts[1] = a
    else:
        change = {
            'stream': dict(stream='a' * 32),
            'conversation': dict(conversation='other'),
            'owner': dict(owner='other'),
            'coordinate': dict(sequence=False),
            'byte_offset': dict(byte_offset=1),
            'pcm_digest': dict(pcm_sha256='0' * 64),
        }
        cuts[0] = replace(cuts[0], packet=replace(packet, **change[mutation]))
    if mutation in (
        'missing',
        'reorder',
        'duplicate',
        'offset',
        'short',
        'padding',
        'no_cuts',
        'stream',
        'conversation',
        'owner',
        'coordinate',
        'byte_offset',
        'pcm_digest',
    ):
        # Re-seal the fake manifest to exercise semantic checks past its digest.
        blob = remote.blob(window.manifest_path)
        body = json.loads(blob.data)
        body['frames'][0]['listen_cuts_v1'] = [asdict(cut) for cut in cuts]
        body['capture_end_checkpoint'] = body['frames'][-1]
        blob.data = json.dumps(body).encode()
        c.windows[c.first['path']] = replace(window, manifest_sha256=hashlib.sha256(blob.data).hexdigest())
    writer = c.writer()
    with pytest.raises((ValueError, NotFound)):
        writer.project('record', c.first['path'], generation)
    with pytest.raises(ValueError, match='invalidated'):
        writer.project('record', c.first['path'], c.first['generation'])


@pytest.mark.parametrize('field,value', [('sha256', '0' * 64), ('byte_offset', 1), ('sequence', 7), ('bytes', 4)])
def test_resealed_source_table_still_requires_packet_bytes(capture, remote, field, value):
    c = capture
    receipt = c.receipts[0]
    blob = remote.blob(receipt.manifest_path)
    manifest = json.loads(blob.data)
    manifest['frames'][0][field] = value
    data = json.dumps(manifest).encode()
    digest = hashlib.sha256(data).hexdigest()
    path = receipt.manifest_path.replace(receipt.manifest_sha256, digest)
    remote.blob(path).upload_from_string(data, if_generation_match=0)
    c.receipts[0] = replace(receipt, manifest_path=path, manifest_sha256=digest)
    with pytest.raises(ValueError):
        c.writer().project('record', c.first['path'], c.first['generation'])


def test_no_arbitrary_decoder_restart_or_chunk_reuse(capture):
    c = capture
    with pytest.raises(ValueError):
        c.writer().project('record', c.second['path'], c.second['generation'])
    writer = c.writer()
    writer.project('record', c.first['path'], c.first['generation'])
    with pytest.raises(ValueError):
        writer.project('record', c.first['path'], c.first['generation'])
