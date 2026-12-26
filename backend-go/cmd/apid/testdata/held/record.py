"""Record the real held-manifest FastAPI responses with an in-memory batch store.

Run in backend/ with OMI_ENV_STAGE=local and a test ENCRYPTION_SECRET:
    .venv/bin/python ../backend-go/cmd/apid/testdata/held/record.py
"""

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.getcwd())

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import held_local_replay as router
from tests.unit.test_held_local_replay import _FakeBatchStore
from utils.sync.held_local_replay import owner_key_for

app = FastAPI()
app.include_router(router.router)
app.dependency_overrides[router.held_replay_uid] = lambda: 'owner'


class RecordingStore(_FakeBatchStore):
    hits = 0

    def allowance_page(self, *args, **kwargs):
        page = super().allowance_page(*args, **kwargs)
        self.hits = len(page)
        return page


store = RecordingStore()
for segment, fields in {
    'a': {'overflow_language': 'es', 'conversation_id': 'hidden'},
    'b': {
        'projection_binding': {'record_origin': True, 'job_id': 'bp_example', 'language': 'fr'},
        'conversation_id': 'target',
        'overflow_language': 'unused',
    },
    'c': {'owner_id': 'other', 'owner_key': owner_key_for('owner'), 'overflow_language': 'foreign'},
    'd': {'state': 'privacy_blocked'},
    'e': {'state': 'superseded'},
    'f': {'owner_id': 'other'},
    'g': {'capture_at': 1700000000.25, 'policy': {'source_role': 'upload'}},
}.items():
    store.seed_job(segment, {
        'owner_id': 'owner', 'state': 'allowance_held', 'capture_at': 100.0,
        'duration_seconds': 2.5, 'audio_uri': 'never-emit', **fields,
    })

cases = []
with patch.object(router, '_store', return_value=store), patch.object(router, '_namespace', return_value='batch_pipeline_dev'):
    with TestClient(app) as client:
        for query in (
            '', '?limit=3', '?limit=2&cursor=100.0:b', '?limit=1&cursor=100.0:b', '?limit=1&cursor=100.0:c',
            '?cursor=1700000000.25:g', '?limit=50&limit=1', '?cursor=', '?cursor=broken', '?cursor=a:b',
            '?limit=101', '?limit=0', '?limit=x',
        ):
            store.hits = 0
            res = client.get('/v2/sync-local-files/held-audio' + query)
            cases.append({'query': query, 'status': res.status_code, 'hits': store.hits, 'body': res.json()})
Path(__file__).with_name('python.json').write_text(json.dumps({'jobs': store.tables['jobs'], 'cases': cases}, indent=2) + '\n')
