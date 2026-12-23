# Regenerates manifests.json, shared with backend/tests/unit/test_audio_manifest_gzip.py, by
# running the real Python writer over an in-memory bucket. Run from backend/:
#   PYTHONPATH=. ENCRYPTION_SECRET=omi-test-secret-0123456789abcdefghijklmnop .venv/bin/python \
#     ../backend-go/internal/adapters/playbackworker/testdata/generate_manifests.py
import base64
import hashlib
import json
import os
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

from tests.unit.test_audio_durable_outbox import Bucket
from utils.other import audio_outbox, storage
from utils.other.audio_manifest_codec import MAX_MANIFEST_BYTES, encode_manifest

b64 = lambda data: base64.b64encode(data).decode()
os.environ['AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED'] = 'false'
storage.owner_storage_write_gate = lambda *a: nullcontext()
storage.conversation_tombstones.is_deleted = lambda *a: False

packets = [b'\x01\x00' * 160, b'\x02\x00' * 160]
frames = [
    {
        'sequence': i,
        'byte_offset': i * 320,
        'bytes': 320,
        'samples': 160,
        'start': 1000.0 + i,
        'gap_before': bool(i),
        'sha256': hashlib.sha256(packet).hexdigest(),
    }
    for i, packet in enumerate(packets)
]
cases = {}
for encoding, percent in (('plain', '0'), ('gzip', '100')):
    for protection in ('standard', 'enhanced'):
        os.environ['AUDIO_CUSTODY_MANIFEST_GZIP_PERCENT'] = percent
        bucket = Bucket()
        storage._get_storage_client = lambda bucket=bucket: SimpleNamespace(bucket=lambda name: bucket)
        storage.private_cloud_sync_bucket = bucket.name
        receipt = audio_outbox.commit_pcm_window(
            'owner',
            b''.join(packets),
            'record',
            1000.0,
            16000,
            'root',
            0,
            frames,
            data_protection_level=protection,
            framed=True,
        )
        cases[f'{encoding}_{protection}'] = {
            'receipt': receipt.to_dict(),
            'objects': [
                {'name': o.name, 'generation': o.generation, 'metadata': o.stored_metadata, 'data': b64(o.data)}
                for o in (bucket.blobs[receipt.path], bucket.blobs[receipt.manifest_path])
            ],
        }
fixture = {
    'secret': os.environ['ENCRYPTION_SECRET'],
    'pcm': b64(b''.join(packets)),
    'cases': cases,
    # One byte past the decompressed bound in a few stored kilobytes.
    'oversize_gzip': b64(encode_manifest(b' ' * (MAX_MANIFEST_BYTES + 1), {'manifest_encoding': 'gzip'})),
}
Path(__file__).with_name('manifests.json').write_text(json.dumps(fixture, indent=1, sort_keys=True) + '\n')
