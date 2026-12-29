"""Exercise stored recording -> card -> claimed, trimmed playback on loopback Firestore."""

import base64
from contextlib import closing
from datetime import datetime, timedelta, timezone
import io
import os
import struct
from uuid import uuid4
import zlib

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import conversation_tombstones, conversations, record_projection_rebuild as jobs
from models.audio_file import AudioFile
from tests.unit.test_playback_list_size import START, piece
from utils.conversations.v3 import audio, planner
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
