"""Real Listen and gap writers, retained recording and transcript projection. Only recognition is synthetic."""

import base64
from contextlib import nullcontext
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import wave

import numpy as np

from database import raw_live_route_writes, raw_live_routes
from tests.unit.test_pendant_journal_gaps import ROOT, world  # noqa: F401
from utils.batch_pipeline import live, projection_segments, source_audio
from utils.other import audio_outbox, raw_audio, raw_audio_read, storage

# Fixed mono 20ms libopus packets at 400, 800, 1200 and 1600 Hz. Each half-second tone represents one word.
TONES = [
    'uH9cROMHHpLKgdXcOaLPevEInQi+zF+9JJ62a14IhXtn+IEDFMDk+fnmqBts1SxcCek8MLue',
    'uH6hBHA3SjvGgi/zefhEDQWJhxn9rHxhd+XVMEllxw/gIhXtn+IEDFMBMhH/8CG5ImeB5yOY2oEMbi4=',
    'uHZliWYsHqteU4Ccn2oTHASQxMWhxwV05lC4RBylrTSjM2DH+CwgYuMgBX2G4NaOf/AAA1BVdsw=',
    'uHGRWu1rTd6ZfSqkRBmRa4wKMi28A8rcqHJor8n/CvbM2DH+IJoY9BkkgMwE8AB//Wzj0g==',
]
FIXTURE = (
    Path(__file__).resolve().parents[3] / 'backend-go/internal/adapters/playbackworker/testdata/pendant_gap.json.gz'
)


def listen(start, first, packets):
    pack = raw_audio.CapturePack('opus', 16000)
    frames = []
    for i, encoded in enumerate(packets):
        packet = base64.b64decode(encoded)
        stamp = start + i * 0.02
        frames.append(
            dict(
                sequence=i,
                start=stamp,
                samples=320,
                byte_offset=len(pack.data),
                bytes=len(packet) + 4,
                gap_before=False,
                sha256=hashlib.sha256(packet).hexdigest(),
                source=dict(capture_root=ROOT, clock_epoch=1, source_frame=first + i),
            )
        )
        pack.append(packet, 'cid', stamp, 320)
    data, metadata = pack.encoded()
    metadata.update(clock_source='server_projected', source_layout='mono', consent_state='private_cloud_sync_enabled')
    return audio_outbox.commit_capture(
        'owner', data, f'cid/0/0/{"a"*32}/{first}', metadata, frames, data_protection_level='standard'
    ).to_dict()


def fixture_pack(bucket, receipt, order):
    media = bucket.blob(receipt['path'])
    media.time_created = datetime(2026, 1, 1, 0, 0, order, tzinfo=timezone.utc)
    manifest = bucket.blob(receipt['manifest_path'])
    return dict(
        receipt=receipt,
        created=media.time_created.isoformat(),
        metadata=media.metadata,
        media=base64.b64encode(media.data).decode(),
        manifest=base64.b64encode(manifest.data).decode(),
    )


def recognize(pcm):
    # Recover tokens from actual decoded audio, independent of the route order and packet timestamps.
    names = {400: 'we', 800: 'found', 1200: 'the', 1600: 'keys'}
    words = []
    for i, block in enumerate(np.frombuffer(pcm, dtype='<i2').reshape(-1, 8000)):
        hz = int(np.argmax(abs(np.fft.rfft(block)))) * 2
        words.append(dict(word=names[hz], timestamp=[i / 2, (i + 1) / 2], speaker='SPEAKER_00'))
    return words


def test_retained_transcript_includes_repair_once(world, monkeypatch):
    private = storage.get_private_cloud_sync_bucket()
    client = private.client
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '100')
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', private.name)
    monkeypatch.setattr(live, 'private_cloud_sync_bucket', private.name)
    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda *args: False)
    monkeypatch.setattr(raw_live_route_writes, 'get_firestore_client', lambda: world.db)
    monkeypatch.setattr(raw_live_route_writes, 'external_write_fence', lambda *a, **kw: nullcontext())
    # Discard the single-frame bound stubs and commit two actual regional Listen packs.
    for edge in ('before_receipt', 'after_receipt'):
        del world.db.rows[raw_live_routes.route_ref(world.db, 'owner', world.body[edge]['path']).path]
    a = listen(1000.0, 0, [TONES[0]] * 25)
    c = listen(1001.0, 75, [TONES[2]] * 25 + [TONES[3]] * 25)
    result = world.post(
        before_receipt=dict(path=a['path'], generation=a['generation'], end_frame=25, end_ts=1000.5),
        after_receipt=dict(path=c['path'], generation=c['generation'], start_frame=75, start_ts=1001.0),
        first_frame=25,
        frames=[TONES[1]] * 25 + [TONES[2]] * 25,
    )
    assert result.status_code == 200, result.text
    b = result.json()['receipt']
    # Both readers see the same immutable bytes. C was committed before the repair, so C owns the overlap.
    packs = [fixture_pack(world.bucket, receipt, i) for i, receipt in enumerate((a, c, b))]
    assert packs == json.loads(gzip.decompress(FIXTURE.read_bytes()))

    def lookup(uid, path, **kwargs):
        return world.db.rows[raw_live_routes.route_ref(world.db, uid, path).path]['receipt']

    monkeypatch.setattr(
        raw_live_routes,
        'committed_receipts',
        lambda *a, **kw: [row['receipt'] for row in world.db.rows.values() if row.get('published_for') == 'cid'],
    )
    for module in (raw_live_routes, raw_audio_read):
        monkeypatch.setattr(module, 'receipt_for_path', lookup)
    chunks = storage.list_audio_chunks(
        'owner', 'cid', require_archive=True, source_metadata=True, strict_raw=True, client=client
    )
    assert [chunk['path'] for chunk in chunks] == [a['path'], b['path'], c['path']]
    assert [chunk['span']['samples'] for chunk in chunks] == [8000, 8000, 16000]
    ((start, duration, refs),) = live.retained_record_units('owner', 'cid', chunks, client, b'x' * 32)
    assert (start, duration) == (1000.0, 2.0)
    item = SimpleNamespace(
        owner_id='owner',
        conversation_id='cid',
        capture_at=start,
        duration_seconds=duration,
        segment_id='gap',
        timing_store=None,
    )
    body = (
        source_audio.MAGIC
        + json.dumps(
            dict(
                owner_id='owner', conversation_id='cid', capture_at=start, context={'synthetic': True}, references=refs
            )
        ).encode()
    )
    wav = source_audio.materialize(body, item, lambda ref: raw_audio_read.read_pack(private, ref['path'], 'owner'))
    with wave.open(io.BytesIO(wav), 'rb') as stream:
        assert stream.getnframes() == 32000
        words = recognize(stream.readframes(32000))
    payload = dict(audio_seconds=duration, recovery_version=1, words=words)
    segments = projection_segments.projection_segments(item, SimpleNamespace(record_origin=True), payload)
    assert ' '.join(s.text for s in segments).split() == ['We', 'found', 'the', 'keys']
