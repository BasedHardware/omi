"""Real Listen and gap writers, retained recording and transcript projection. Only recognition is synthetic."""

import base64
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import wave

import numpy as np
import pytest

from database import conversations, raw_live_route_writes, raw_live_routes
from tests.unit.test_batch_projection_recording_privacy_target import (
    _batch_live_row,
    _seed_e2e_projector_case,
    _sync_env,  # noqa: F401
)
from tests.unit.test_pendant_journal_gaps import CID, ROOT, world  # noqa: F401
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


@pytest.mark.parametrize('late_listen', [False, True])
def test_retained_transcript_includes_repair_once(world, monkeypatch, late_listen):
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
    row = _batch_live_row('cid', 1000, status='in_progress', record_audio_closed=False, sync_content_revision=3)
    row['transcript_segments'] = [
        dict(
            id=key, text=text, start=left, end=right, speaker='SPEAKER_00', speaker_id=4, is_user=False, person_id=None
        )
        for key, text, left, right in [('old-a', 'We', 0.0, 0.5), ('old-c', 'the keys', 1.0, 2.0)]
    ]
    row['finished_at'] = row['started_at'] + timedelta(seconds=2)
    world.db.rows[CID] = row
    a = listen(1000.0, 0, [TONES[0]] * 25)
    c = listen(1001.0, 75, [TONES[2]] * 25 + [TONES[3]] * 25)
    expected = json.loads(gzip.decompress(FIXTURE.read_bytes()))
    packets = [TONES[1]] * 25 + [TONES[2]] * 25
    if late_listen:
        # Listen reserved the same WAL before crashing, on its own producer path.
        path = f'raw-live/owner/cid/0/0/{"a"*32}/25/{expected[2]["receipt"]["sha256"]}.bin'
        raw_live_route_writes.reserve('owner', 'cid', path, lambda: world.bucket.name)
        ref = raw_live_routes.route_ref(world.db, 'owner', path)
        world.db.create_times[ref.path] = datetime.now(timezone.utc) - timedelta(seconds=301)
    result = world.post(
        before_receipt=dict(path=a['path'], generation=a['generation'], end_frame=25, end_ts=1000.5),
        after_receipt=dict(path=c['path'], generation=c['generation'], start_frame=75, start_ts=1001.0),
        first_frame=25,
        frames=packets,
    )
    assert result.status_code == 200, result.text
    b = result.json()['receipt']
    assert [s['id'] for s in world.db.rows[CID]['transcript_segments']] == ['old-a', 'old-c']
    row.update(record_audio_closed=True, status='completed')
    # Both readers see the same immutable bytes. C was committed before the repair, so C owns the overlap.
    packs = [fixture_pack(world.bucket, receipt, i) for i, receipt in enumerate((a, c, b))]
    assert packs == expected
    if late_listen:
        late = listen(1000.5, 25, packets)
        assert late['path'] == path and late == listen(1000.5, 25, packets)
        fixture_pack(world.bucket, late, 3)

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
    # The Go record writer consumes these same recognized words and timestamps.
    assert words == json.loads(FIXTURE.with_name('pendant_gap_words.json').read_text())
    payload = dict(audio_seconds=duration, recovery_version=1, words=words)
    segments = projection_segments.projection_segments(item, SimpleNamespace(record_origin=True), payload)
    assert ' '.join(s.text for s in segments).split() == ['We', 'found', 'the', 'keys']

    # Close-time native projection must replace the provisional A and C on the original conversation.
    db, store, projector, job, entry, binding = _seed_e2e_projector_case(
        monkeypatch,
        uid='owner',
        duration_seconds=duration,
        user_sync_enabled=True,
        private_cloud_sync_enabled=True,
        record_origin=True,
        native_record=True,
        binding_target_id='cid',
        extra_conversations={'cid': row},
    )
    projector.fetch_audio = lambda item: wav
    projector.load_result = lambda *args: dict(
        audio_seconds=duration,
        speech_seconds=duration,
        speech_spans=[dict(start=0.0, end=duration)],
        language='en',
        diarization=dict(turns=[dict(start=0.0, end=duration, speaker='SPEAKER_00')], speakers={}),
        words=words,
    )
    projector._persist_read('seg-1', job, entry, binding, claimed=True)
    receipt = store.ref('results', 'seg-1').get().to_dict()
    assert receipt['projection_state'] == 'persisted' and receipt['projection']['conversation_id'] == 'cid'
    saved = db.rows[CID]
    lines = conversations.decode_transcript_segments_verified(
        'owner', saved['transcript_segments'], bool(saved.get('transcript_segments_compressed'))
    )
    assert not {'old-a', 'old-c'}.intersection(s['id'] for s in lines)
    assert ' '.join(s['text'] for s in lines).split() == ['We', 'found', 'the', 'keys']
