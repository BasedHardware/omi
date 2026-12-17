"""Offline FastAPI wire oracle for the registered-record response branches."""

import base64
import hashlib
import json
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import FastAPI
from fastapi.testclient import TestClient

from config.record_audio import record_identity
from database import record_wal_handoff as receipts
from utils.batch_pipeline import live_upload as live
from utils.batch_pipeline.artifacts import ArtifactStore, ProtectionContext
from utils.batch_pipeline.audio import audio_unit
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.record_wal_handoff import inspect_files
from utils.sync.content_id import compute_sync_content_id

uid, cid = 'record-owner', 'target'
device = 'android_abcdef01'
name = 'audio_omi_pcm16_16000_1_fs160_1800000000.bin'
raw = struct.pack('<I4h', 8, 220, 100, -20, 70)
record, segment = record_identity(uid, cid)
owner = hashlib.sha256(uid.encode()).hexdigest()
uri = f'gs://fixture/batch-pipeline/batch_pipeline_prod/owners/{owner}/audio/{segment}/{"a"*32}.enc#7'
job = dict(segment_id=segment, owner_id=uid, capture_at=1800000000.0, duration_seconds=0.00025,
           audio_uri=uri, priority=1, conversation_id=cid, privacy_generation=3, state='committed')
item = WorkItem(**{k: v for k, v in job.items() if k != 'state'})
store = object.__new__(ArtifactStore)
store.namespace = 'batch_pipeline_prod'
store.key_for_owner = lambda owner_id: HKDF(algorithm=hashes.SHA256(), length=32, salt=owner_id.encode(),
                                           info=b'user-data-encryption').derive(b'omi_test_secret_0123456789abcdef0123')
with patch('os.urandom', return_value=bytes(12)):
    sealed = store._seal(item, 'audio', ProtectionContext('enhanced', 3), audio_unit(item.capture_at, raw[4:]).wav)
with TemporaryDirectory() as tmp:
    path = Path(tmp, name)
    path.write_bytes(raw)
    files = inspect_files([str(path)])
    content = compute_sync_content_id(uid, [path])
    key = live._coverage_wait_key(uid, cid, content, [job], (1, len(raw)))
bundle = receipts.bundle_id(uid, cid, files)
file_id = receipts.file_identity(uid, cid, 3, files[0])
app = FastAPI()


@app.post('/v2/sync-local-files')
async def respond(case: str):
    if case == 'covered':
        return live.covered_response()
    if case == 'alias':
        return live.start_response(dict(job_id='bp_' + record, status='completed', total_files=1,
                                        total_segments=1, poll_after_ms=0, lane='fresh'))
    if case == 'memo':
        with (patch.object(live.record_wal_handoff, 'handoff_enabled', return_value=False),
              patch.object(live, 'cached_record_wait', return_value='record_jobs_missing'),
              patch.object(receipts, 'has_receipts', return_value=False)):
            return await live.memoized_record_wait(uid, cid)
    if case in {'miss', 'hit'}:
        return live._coverage_pending(uid, cid, record, key, (1, len(raw)), memo=case)
    return live._pending(live.RecordUploadWait(case))


client = TestClient(app)
cases = {}
for case in ['covered', 'alias', 'memo', 'miss', 'hit', 'record_jobs_missing', 'owner_context_mismatch',
             'audio_coverage_unproven', 'coverage_check_failed', 'receipt_status_missing']:
    response = client.post('/v2/sync-local-files', params={'case': case}, files={'files': (name, raw)})
    cases[case] = dict(status=response.status_code, body=response.text, headers=dict(response.headers))
out = dict(cases=cases, key=key, content=content, record=record, segment=segment, uri=uri, name=name,
           raw=base64.b64encode(raw).decode(), sealed=base64.b64encode(sealed).decode(), bundle=bundle, file=file_id)
Path(__file__).with_name('post.json').write_text(json.dumps(out, indent=2) + '\n')
