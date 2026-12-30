"""Exercise stored recording -> card -> claimed, trimmed playback on loopback Firestore."""

import base64
from contextlib import closing
from datetime import datetime, timedelta, timezone
import io
import os
import struct
from unittest.mock import Mock
from uuid import uuid4
import zlib

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import conversation_tombstones, conversations, record_projection_rebuild as jobs
from models.audio_file import AudioFile
from tests.unit.test_playback_list_size import START, piece
from utils import record_projection_rebuild as consumer
from utils.batch_pipeline.record_seal_budget import SweepBudget
from utils.batch_pipeline import record_projection_rebuild as rebuild
from utils.conversations.v3 import audio, planner
from utils.firestore_document_size import estimate_firestore_value_bytes
from utils.other import storage
from utils.sync import playback

pytestmark = pytest.mark.integration


@pytest.fixture
def recording(monkeypatch):
    if not os.environ.get('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('requires loopback Firestore')
    with closing(
        firestore.Client(project='demo-packed-' + uuid4().hex[:12], credentials=AnonymousCredentials())
    ) as client:
        user = client.document('users/u')
        user.set({'private_cloud_sync_enabled': True})
        ref = user.collection('conversations').document('r')
        ref.set(
            {
                'id': 'r',
                'recording': True,
                'source': 'omi',
                'started_at': instant(START),
                'private_cloud_sync_enabled': True,
            }
        )
        monkeypatch.setattr(conversation_tombstones, 'db', client)
        monkeypatch.setattr(
            conversations,
            'get_conversation',
            lambda uid, cid: client.document(f'users/{uid}/conversations/{cid}').get().to_dict(),
        )
        yield client, ref


def instant(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc)


def files_for(count, fragment):
    chunks = [piece(START + 5.01 * i + 2 * (i // fragment), 5) for i in range(count)]
    return [f.model_dump() for f in conversations.create_audio_files_from_chunks('u', 'r', listed_chunks=chunks)]


def check_card(ref, start, end, expected, monkeypatch):
    row = ref.get().to_dict()
    line = {
        'conversation_id': 'r',
        'start': start,
        'end': end,
        'text': 'hello',
        'segment': {'id': 's', 'text': 'hello', 'is_user': True},
    }
    window = {'lines': [line], 'kind': 'conversation', 'title': 'Story', 'line': 'hello', 'finished': True}
    card = planner.build('u', window, {'r': row})
    cid = card['id']
    assert [p['audio_file_id'] for p in card['recording_pieces']] == [f['id'] for f in expected]
    assert [AudioFile(**f).chunk_spans for f in card['audio_files']] == [AudioFile(**f).chunk_spans for f in expected]
    claims = [dict(c, conversation_id=cid) for c in card.pop('_v3_claims')['r']]
    ref.parent.document(cid).set(card)
    ref.update({'claims': claims})
    snap = audio.playback_snapshot('u', card)
    assert [p['source'] for p in snap['_v3_playback_parts']] == expected
    fingerprint = snap['_v3_playback_fingerprint']
    ref.parent.document(cid).update(
        {
            'conversation_audio': {'audio_files_fingerprint': fingerprint},
            'conversation_audio_artifact_fingerprint': fingerprint,
        }
    )
    monkeypatch.setattr(playback, 'get_conversation_playback_signed_url', lambda *a, **kw: 'cached-local')
    urls = playback.get_audio_signed_urls('u', cid, card['audio_files'], card)
    assert urls['conversation_audio']['signed_url'] == 'cached-local'
    ref.update({'claims': []})
    assert all('source' not in p for p in audio.playback_snapshot('u', card)['_v3_playback_parts'])
    return snap


@pytest.mark.parametrize('count,fragment', [(1500, 5000), (2900, 5000), (5000, 5000), (5000, 50)])
@pytest.mark.parametrize('window', ['first', 'last', 'crossing'])
def test_read_packed_windows(recording, monkeypatch, count, fragment, window):
    _, ref = recording
    files = files_for(count, fragment)
    # Inject the reader contract independently of any enabled writer.
    stored = []
    for f in files:
        raw = b''.join(struct.pack('!dd', s['start'], s['end']) for s in f['chunk_spans'])
        stored.append({**f, 'chunk_spans': 'z1:' + base64.b64encode(zlib.compress(raw)).decode()})
    ref.update({'audio_files': stored})
    first, second, last = files[0], files[1], files[-1]
    start = first['started_at']
    boundary = second['started_at']
    end = last['started_at'] + timedelta(seconds=last['duration'])
    ref.update({'deleted_spans': [{'start': start + timedelta(seconds=1), 'end': start + timedelta(seconds=2)}]})
    delta = timedelta(seconds=4)
    if window == 'first':
        snap = check_card(ref, start, start + delta, [first], monkeypatch)
        assert snap['_v3_playback_parts'][0]['intervals'] == [(0, 1), (2, 4)]
        # Only the held PCM reaches the encoder. The missing second must not be audible.
        chunks = [piece(t, 5) for t in first['chunk_timestamps']]
        monkeypatch.setattr(playback, 'list_audio_chunks', lambda *a, **kw: chunks)
        pcm = b'\x01\x00' * 16000 + b'\x00\x60' * 16000 + b'\x01\x00' * 32000
        monkeypatch.setattr(playback, '_merge_playback_sources', lambda *a, **kw: pcm)
        body, rendered = audio.build_artifact('u', snap)
        assert playback.AudioSegment.from_file(io.BytesIO(body), format='mp3').max < 100
        assert body and [(s['wall_offset'], s['len']) for s in rendered] == [(0, 1), (2, 2)]
    elif window == 'last':
        check_card(ref, end - delta, end, [last], monkeypatch)
    else:
        check_card(ref, boundary - delta, boundary + delta, [first, second], monkeypatch)
    for source in (True, False):
        fingerprint = storage.compute_audio_files_fingerprint
        assert fingerprint(stored, source_identity=source) == fingerprint(files, source_identity=source)


@pytest.mark.parametrize('count,fragment', [(1500, 5000), (2900, 5000), (5000, 5000), (5000, 50)])
def test_write_only_on_refusal(recording, monkeypatch, count, fragment):
    client, ref = recording
    files = files_for(count, fragment)

    def publish():
        return jobs.apply_projection(
            'u',
            'r',
            {'audio_files': files},
            expected_audio_files=ref.get().to_dict().get('audio_files', []),
            firestore_client=client,
            skip_unchanged=True,
        )

    plain = estimate_firestore_value_bytes(files)
    monkeypatch.delenv('PLAYBACK_SPAN_READER_VERSION', raising=False)
    monkeypatch.delenv('PLAYBACK_PACK_SPANS_ENABLED', raising=False)
    if plain > jobs.MAX_AUDIO_LIST_BYTES:
        assert publish() == 'too_large'
        assert 'audio_files' not in ref.get().to_dict()
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    assert publish() is True
    stored = ref.get().to_dict()['audio_files']
    size = estimate_firestore_value_bytes(stored)
    print(f'{count=} parts={len(files)} {plain=} {size=}')
    assert size <= jobs.MAX_AUDIO_LIST_BYTES
    assert (stored == files) == (plain <= jobs.MAX_AUDIO_LIST_BYTES)
    assert [AudioFile(**f).model_dump() for f in stored] == files
    assert publish() in (True, 'wake_pending')  # A replay can add legacy_ids.
    assert publish() == 'wake_pending'


@pytest.mark.parametrize('prefix_length', [250, 750])
def test_repair_saved_pieces_and_protect_text(recording, monkeypatch, prefix_length):
    client, ref = recording
    chunks = [piece(START + 5.01 * i, 5) for i in range(2900)]
    prefix = [
        f.model_dump()
        for f in conversations.create_audio_files_from_chunks('u', 'r', listed_chunks=chunks[:prefix_length])
    ]
    ref.update({'audio_files': prefix})
    monkeypatch.setattr(jobs, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(rebuild, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', lambda *a, **kw: ref.get().to_dict())
    monkeypatch.setattr(storage, 'list_audio_chunks', lambda *a, **kw: chunks)
    monkeypatch.setattr(rebuild.audio_archive, 'admitted', lambda *a: False)
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', 'false')
    assert rebuild.rebuild('u', 'r') == 'too_large'
    monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', 'true')
    ref.update({'transcript_segments': b't' * (jobs.MAX_ROW_BYTES - 5000)})
    # The compact replacement grows the small prefix but shrinks the larger one.
    if prefix_length == 250:
        assert rebuild.rebuild('u', 'r') == 'too_large'
        assert ref.get().to_dict()['audio_files'] == prefix
        ref.update({'transcript_segments': []})
    assert rebuild.rebuild('u', 'r') is True
    files = ref.get().to_dict()['audio_files']
    assert prefix[0]['id'] in files[0]['legacy_ids']
    assert [ts for f in files for ts in f['chunk_timestamps']] == [c['timestamp'] for c in chunks]
    if prefix_length == 750:
        assert estimate_firestore_value_bytes(files) < estimate_firestore_value_bytes(prefix)
        assert len(ref.get().to_dict()['transcript_segments']) == jobs.MAX_ROW_BYTES - 5000
        ref.update({'transcript_segments': []})
    assert rebuild.rebuild('u', 'r') in (True, 'wake_pending')
    assert rebuild.rebuild('u', 'r') == 'wake_pending'


def test_plain_list_fits_but_row_needs_packing(recording, monkeypatch):
    client, ref = recording
    files = files_for(1500, 5000)
    ref.update({'transcript_segments': b't' * (jobs.MAX_ROW_BYTES - 64000)})
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', 'true')
    assert (
        jobs.apply_projection('u', 'r', {'audio_files': files}, expected_audio_files=[], firestore_client=client)
        is True
    )
    stored = ref.get().to_dict()['audio_files']
    assert estimate_firestore_value_bytes(stored) < 64000 < estimate_firestore_value_bytes(files)
    assert [AudioFile(**f).model_dump() for f in stored] == files


def test_too_many_file_maps_still_refused(recording, monkeypatch):
    client, ref = recording
    files = files_for(5000, 10)
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', 'true')
    assert (
        jobs.apply_projection('u', 'r', {'audio_files': files}, expected_audio_files=[], firestore_client=client)
        == 'too_large'
    )
    assert 'audio_files' not in ref.get().to_dict()


def test_repair_damaged_list_from_pieces(recording, monkeypatch):
    client, ref = recording
    chunks = [piece(START + 5.01 * i, 5) for i in range(2900)]
    expected = files_for(len(chunks), 5000)
    ref.update({'audio_files': [dict(f, chunk_spans='z1:bad') for f in expected], 'transcript_segments': ['kept']})
    monkeypatch.setattr(jobs, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(rebuild, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', lambda *a, **kw: ref.get().to_dict())
    monkeypatch.setattr(storage, 'list_audio_chunks', lambda *a, **kw: chunks)
    monkeypatch.setattr(rebuild.audio_archive, 'admitted', lambda *a: False)
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', 'false')
    assert rebuild.rebuild('u', 'r') is True
    row = ref.get().to_dict()
    assert row['transcript_segments'] == ['kept']
    assert [AudioFile(**f).model_dump() for f in row['audio_files']] == expected
    assert rebuild.rebuild('u', 'r') == 'wake_pending'


@pytest.mark.parametrize('switch', ['false', 'true'])
def test_refusal_is_terminal_after_one_pass(recording, monkeypatch, switch):
    client, ref = recording
    ref.update({'transcript_segments': b't' * (jobs.MAX_ROW_BYTES - 5000)})
    listing = Mock(return_value=[piece(START + 5.01 * i, 5) for i in range(2900)])
    validation = Mock(return_value=[])
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', switch)
    monkeypatch.setattr(consumer, 'durable_debt_enabled', lambda: True)
    monkeypatch.setattr(jobs, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(rebuild, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', lambda *a, **kw: ref.get().to_dict())
    monkeypatch.setattr(storage, 'list_audio_chunks', listing)
    monkeypatch.setattr(storage, 'get_private_cloud_sync_bucket', lambda: None)
    monkeypatch.setattr(rebuild.audio_archive, 'admitted', lambda *a: True)
    monkeypatch.setattr(rebuild, 'validated_uncovered_packs', validation)
    jobs.mark_due('u', 'r')
    assert consumer.run(budget=SweepBudget(60), firestore_client=client)['dispositions'] == {'too_large': 1}
    second = consumer.run(budget=SweepBudget(60), firestore_client=client)
    listing.assert_called_once()
    validation.assert_called_once()
    assert second['attempted'] == 0
    assert 'audio_files' not in ref.get().to_dict()
