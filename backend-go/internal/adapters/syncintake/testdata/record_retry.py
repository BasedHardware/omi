"""From backend/ run with PYTHONPATH=. and the offline virtualenv."""

import json
import os
import time
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import sync_record_wait_cache as cache
from routers import sync
from utils.batch_pipeline import live_upload
from utils.sync import capture_manifest as proofs, wal_receipt_lookup as recovery

app = FastAPI()
app.include_router(sync.router)
app.dependency_overrides[sync.auth.get_current_user_uid] = lambda: 'owner'
client = TestClient(app)
now = 1800000000
# Recent audio: the probe hands files 71 hours or older to the upload (SCA-10562).
claims = [{'name': f'audio_fixture_{now - 60}.bin', 'sha256': 'a' * 64}]
content = proofs.sync_content_id_from_claims('owner', [(claims[0]['name'], claims[0]['sha256'])])
payload = {'conversation_id': 'target', 'files': claims}
device = 'android_abcdef01'
cases = []


def record(name, headers, **changes):
    headers = {'X-App-Platform': 'Android', 'X-Device-Id-Hash': 'ABCDEF01', **headers}
    body = {**payload, **changes}
    response = client.put('/v2/sync-local-files', headers=headers, json=body)
    cases.append(
        dict(
            name=name,
            headers=headers,
            payload=body,
            status=response.status_code,
            body=response.json() if response.content else None,
            wait=response.headers.get('x-omi-wal-coverage', ''),
            grant=response.headers.get(proofs.RECOVERY_HEADER, ''),
        )
    )


with (
    patch.dict(
        os.environ,
        {
            'SYNC_RECORD_COVERAGE_PRECHECK_PERCENT': '100',
            'SYNC_RECORD_COVERAGE_RECOVERY_PERCENT': '100',
            'RECORD_WAL_HANDOFF_ENABLED': 'false',
            'RECORD_WAL_PACKET_DIFF_MODE': 'off',
        },
    ),
    patch.object(time, 'time', return_value=now + 0.25),
    patch.object(sync, 'cached_coverage_wait', side_effect=lambda key: key == 'b' * 64),
    patch.object(live_upload, 'cached_record_wait', return_value='reservation_pending'),
    patch.object(live_upload.record_wal_handoff.receipts, 'has_receipts', return_value=False),
    patch.object(recovery, 'first_recovery_wait', return_value=now - 100000),
):
    retry = {'X-Omi-Wal-Retry': proofs.issue_retry_handle('owner', device, 'target', claims)}
    coverage = 'X-Omi-Wal-Coverage'

    def ticket(key='b', ttl=48):
        return proofs.issue_coverage_ticket('owner', device, 'target', content, 'a' * 64, key * 64, 1024, now + ttl)

    record('ordinary', {})
    record('conversation', retry)
    unicode_files = [{**claims[0], 'name': f'capture_é&🌍_{now - 60}.bin'}]
    record(
        'escaped name',
        {'X-Omi-Wal-Retry': proofs.issue_retry_handle('owner', device, 'target', unicode_files)},
        files=unicode_files,
    )
    record('wrong conversation', retry, conversation_id='changed')
    record('empty overrides retry', {**retry, coverage: ''})
    record('coverage', {coverage: ticket()})
    record('capped', {coverage: ticket(ttl=4500)})
    record('too little time', {coverage: ticket(ttl=1)})
    record('expired', {coverage: ticket(ttl=-1)})
    record('memo miss', {**retry, coverage: ticket('c')})
    record('wrong device', {coverage: ticket(), 'X-App-Platform': 'ios'})
    record('wrong content', {coverage: ticket()}, files=[{**claims[0], 'sha256': 'f' * 64}])
    old_files = [{**claims[0], 'name': 'audio_fixture_1790000000.bin'}]
    old_content = proofs.sync_content_id_from_claims('owner', [(f['name'], f['sha256']) for f in old_files])
    old_ticket = proofs.issue_coverage_ticket(
        'owner', device, 'target', old_content, 'a' * 64, 'b' * 64, 1024, now + 48
    )
    old_retry = {'X-Omi-Wal-Retry': proofs.issue_retry_handle('owner', device, 'target', old_files)}
    record('old conversation', old_retry, files=old_files)
    record('old coverage', {coverage: old_ticket}, files=old_files)
    record('prepare', {proofs.RECOVERY_HEADER: 'prepare', coverage: ticket()})
    record('invalid', {}, files=[])

out = {'cases': cases, 'recovery_key': cache._recovery_wait_key(device, 'target', content)}
Path(__file__).with_name('retry.json').write_text(json.dumps(out, indent=2) + '\n')
