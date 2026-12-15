"""Record real sync.py playback responses against synthetic storage and user data.

From backend/ with OMI_ENV_STAGE=local and a disposable ENCRYPTION_SECRET:
.venv/bin/python ../backend-go/cmd/apid/testdata/syncaudio/record.py
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.getcwd())

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import sync
from utils.other import storage
from utils.other.playback_identity import resolve_sources, source_fingerprint
from utils.sync import playback

app = FastAPI()
app.include_router(sync.router)
app.dependency_overrides[sync.auth.get_current_user_uid] = lambda: 'owner'
client = TestClient(app)
audio = {'id': 'part', 'legacy_ids': ['old'], 'chunk_timestamps': [1.0, 1.001], 'duration': 3.0}
origin = datetime(2026, 12, 1, 12, 0, 0, 123456, tzinfo=timezone.utc)
fp = storage.compute_audio_files_fingerprint([audio], origin=origin, source_identity=True)
stamp = {
    'audio_files_fingerprint': fp,
    'duration': 3.0,
    'captured_duration': 3.0,
    'spans': [{'file_id': 'part', 'len': 3.0, 'wall_offset': 0.0, 'artifact_offset': 0.0}],
}
row = {
    'audio_files': [audio],
    'started_at': origin,
    'conversation_audio_artifact_fingerprint': fp,
    'conversation_audio': stamp,
}
source = source_fingerprint(
    [
        {'path': 'chunks/owner/conv/1.000.enc', 'generation': 7, 'size': 68, 'timestamp': 1.0},
        {'path': 'chunks/owner/conv/1.001.bin', 'generation': 7, 'size': 2, 'timestamp': 1.001},
    ]
)
cases = []


def record(name, path, *, owner=row, method='GET', header='', artifact=True):
    with (
        patch.object(sync.conversations_db, 'get_conversation', return_value=owner),
        patch.object(playback, 'is_audio_merge_dispatch_enabled', return_value=artifact),
        patch.object(
            playback, 'download_playback_artifact', return_value=None if name == 'terminal' else b'0123456789'
        ),
        patch.object(playback, 'get_merged_audio_signed_url', return_value=None),
        patch.object(playback, 'is_playback_unavailable', return_value=name == 'terminal'),
        patch.object(playback, 'get_playback_failure_retry_epoch', return_value=None),
        patch.object(
            playback,
            'get_playback_artifact_signed_url',
            return_value='https://storage.googleapis.com/demo/playback/owner/conv/part.mp3',
        ),
        patch.object(
            playback,
            'get_conversation_playback_signed_url',
            return_value=f'https://storage.googleapis.com/demo/playback/owner/conv/conversation-{fp}.mp3',
        ),
        patch.object(playback, 'enqueue_conversation_audio_merge'),
        patch.object(playback, 'close_fast_path_enabled', return_value=False),
        patch.object(
            playback,
            'download_audio_chunks_and_merge',
            return_value=pcm,
            side_effect=FileNotFoundError if name == 'missing_chunks' else None,
        ),
        patch.object(playback, 'get_or_create_merged_audio', return_value=(playback.pcm_to_wav(pcm), False)),
    ):
        r = client.request(method, '/v1/sync/audio/conv/' + path, headers={'range': header} if header else {})
    case = dict(name=name, path=path, method=method, header=header, status=r.status_code, artifact=artifact)
    if r.headers.get('content-type') == 'application/json':
        case['body'] = r.json()
    else:
        case['data'] = r.content.hex()
        case['headers'] = {
            k: v
            for k, v in r.headers.items()
            if k
            in {
                'accept-ranges',
                'content-range',
                'cache-control',
                'content-disposition',
                'content-type',
                'content-length',
            }
        }
    cases.append(case)


with patch.object(storage, '_get_storage_client'):
    pcm = storage.download_audio_chunks_and_merge(
        'owner',
        'conv',
        audio['chunk_timestamps'],
        listed_chunks=[],
        chunk_loader=lambda key: (
            (b'\x01\x00\x02\x00' if '1.000.' in key else b'\x03\x00') if key.endswith('.bin') else None
        ),
    )

for header in ('', 'bytes=1-4', 'bytes=7-', 'bytes=-3', 'bytes=4-50', 'bytes=10-', 'bytes=0-1,3-5', 'bytes=-0'):
    record('range ' + header, 'old', header=header)
record('urls', 'urls')
record('precache', 'precache', method='POST')
record('no_audio', 'precache', method='POST', owner={'audio_files': []})
record('empty', 'urls', owner={'audio_files': []})
record('absent', 'part', owner=None)
record('deleted', 'urls', owner={'deleted': True})
record('locked', 'precache', method='POST', owner={'is_locked': True})
record('unknown', 'missing')
record('no_stamps', 'part', owner={'audio_files': [{'id': 'part'}]})
record('invalid', 'part?format=mp3')
record('terminal', 'part')
record('missing_chunks', 'part?format=pcm', artifact=False)
record('pcm', 'part?format=pcm', artifact=False)
record('wav', 'old', artifact=False)
# Before the sample clock normalized the lookup timestamp, the same immutable
# chunk was stamped using its filename. Only the timestamp may change.
chunk = {
    'path': 'chunks/owner/conv/1.000.enc',
    'generation': 7,
    'size': 68,
    'timestamp': 1.0,
    'span': {'start': 1.00025, 'samples': 2, 'sample_rate': 16000},
}
legacy = source_fingerprint([chunk])
old_file = {'id': 'part', 'chunk_timestamps': [1.0], 'source_fingerprint': legacy}
current = {**chunk, 'timestamp': 1.00025, 'legacy_timestamp': 1.0}
assert resolve_sources(old_file, [current]) == [current]
pcm = b'\x01\x00\x02\x00'
record('filename_clock', 'part?format=pcm', artifact=False, owner={'audio_files': [old_file]})
Path(__file__).with_name('python.json').write_text(
    json.dumps(dict(fingerprint=fp, source=source, legacy=legacy, cases=cases), indent=2) + '\n'
)
