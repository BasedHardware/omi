"""Record the real FastAPI dispatcher with synthetic consumers, offline."""

import json
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import enrichment, sync
from utils.conversations import final_pass_retry

app = FastAPI()
app.include_router(sync.router)
app.dependency_overrides[sync.verify_cloud_tasks_oidc] = lambda: 0
client = TestClient(app)
cases = []


def record(payload):
    resp = client.post('/v2/sync-jobs/run', json=payload)
    cases.append(dict(payload=payload, status=resp.status_code, body=resp.json()))


with (
    patch.object(sync, 'get_sync_ledger_fence_mode', return_value=sync.SyncLedgerFenceMode.ACTIVE),
    patch.object(final_pass_retry, 'consume', return_value={'outcome': 'stale'}),
    patch.object(sync.label_rerun, 'run', return_value={'outcome': 'skipped_off'}),
    patch.object(enrichment.reprocess, 'owns_runtime', return_value=True),
    patch.object(enrichment.enrichment_config, 'route', return_value='sync_queue'),
    patch.object(enrichment, 'run_enrichment', return_value='busy'),
    patch.object(sync.legacy_dark, 'record_dark_ack'),
):
    final = dict(kind='batch_final_pass', key='a' * 64, task_token='b' * 32)
    labels = dict(kind='speaker_label_rerun', uid='owner', conversation_id='target', membership='c' * 64)
    reprocess = dict(kind='sync_reprocess', key='key', task_token='token')
    for task in [
        final,
        {**final, 'extra': 0},
        {**final, 'key': 'A' * 64},
        labels,
        {**labels, 'queued_at': 42},
        {**labels, 'queued_at': True},
        {**labels, 'queued_at': 0},
        reprocess,
        {**reprocess, 'task_token': ''},
        {**reprocess, 'extra': 1},
        {'kind': 'sync_transcription'},
    ]:
        record(task)

Path(__file__).with_name('tasks.json').write_text(json.dumps(cases, indent=2) + '\n')
