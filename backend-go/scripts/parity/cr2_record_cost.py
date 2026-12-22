"""Firestore cost of one declared Record recording on Go and on Python. Demo emulator only.

Runs the unit fixture ``declared_drains`` (tests/unit/test_go_native_record.py) against a
real Firestore emulator through ``live.drain_recordings`` and counts at the RPC seam:
returned point reads (found or missing), query results and committed writes.

Modes, same recording, same owner, same fixture rows:

- ``go``: declared Record on, selector 100. Drain 1 takes the lookup lease, claims and
  submits; drain 2 polls workerd, settles the paid usage and closes the reservation.
- ``python``: declared Record off. Drain 1 admits the recording to Python's batch
  pipeline (intake transaction, scheduler rows, binding).
- ``python_ramp_zero``: declared Record on, selector 0. Same as ``python`` plus the
  selector decision, which must add no Firestore operation.
- ``go_reseal_after_rollback``: ``go``, then a second seal after declared Record is
  switched off. Drains 3 and 4 finish the reseal on Go and settle once.

Excluded on both sides, as in the original 41/8 run: workerd's own Firestore work, and
Python's scheduler, STT, merge and projection after intake (no emulator driver exists for
that pipeline). GCS, GPU and workerd HTTP are stubbed; usage plan lookup is fixed. The
Python artifact store is real, so its staging authority and registration are counted.

Usage, from backend/: ``../backend-go/scripts/with-firestore.sh .venv/bin/python
../backend-go/scripts/parity/cr2_record_cost.py go python python_ramp_zero``
"""

import asyncio
import json
import os
import sys
import uuid
from collections import Counter
from pathlib import Path

if not os.environ.get('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
    raise RuntimeError('local emulator only')
os.environ.setdefault('GOOGLE_CLOUD_PROJECT', 'demo-cr2')
os.environ.setdefault('ENCRYPTION_SECRET', 'a' * 32)
os.environ.setdefault('ADMIN_KEY', 'demo')
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))

import pytest  # noqa: E402
from google.cloud import firestore  # noqa: E402

from config import go_batch  # noqa: E402
from database import batch_pipeline_backfill_usage as usage, monthly_usage_totals as monthly  # noqa: E402
from database.batch_pipeline_store import FirestoreStore, FirestoreTransaction  # noqa: E402
from tests.unit import test_go_native_record as t  # noqa: E402
from utils.batch_pipeline import go_session_intake, live  # noqa: E402

MODES = ('go', 'python', 'python_ramp_zero', 'go_reseal_after_rollback')
REAL = {
    'publish': usage.publish,
    'increment': monthly.queue_increment,
    'allowed': t.go_native_record._recording_allowed,
    'pin': go_session_intake.owner_pin,
    'admit': live.admit_record_units,
    'artifacts': live.create_artifact_store,
}


def measure(mode):
    m = pytest.MonkeyPatch()
    try:
        m.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch-pipeline')
        t.cohort.__wrapped__(m)
        fake = t.external_record.__wrapped__(None, m)
        fake.rows['users', t.OWNER]['private_cloud_sync_enabled'] = True
        db = firestore.Client(project='demo-' + uuid.uuid4().hex[:12])
        store = FirestoreStore('batch_pipeline_test_cr2', firestore_client=db)
        ref = FirestoreTransaction(db, store.namespace, None)._ref
        ref('go_custody', t.PIN[1]).set({'generation': 4, 'purging': False, 'blocked': False})
        api = db._firestore_api
        get, commit, query = api.batch_get_documents, api.commit, api.run_query
        bill = Counter()
        phase = ['setup']

        def read(*a, **kw):
            for x in get(*a, **kw):
                bill[phase[0], 'reads'] += 1
                yield x

        def run_query(*a, **kw):
            for x in query(*a, **kw):
                if x.document.name:
                    bill[phase[0], 'query'] += 1
                yield x

        def write(*a, **kw):
            x = commit(*a, **kw)
            bill[phase[0], 'writes'] += len(x.write_results)
            return x

        api.batch_get_documents, api.run_query, api.commit = read, run_query, write

        seeded = []

        async def run_drain(label):
            phase[0] = label
            await original(store)
            phase[0] = 'verify'

        async def drain(_fake):
            if not seeded:
                for key, value in _fake.rows.items():
                    ref(*key).set(value)
                seeded.append(True)
            t.go_native_record._recording_allowed = REAL['allowed']
            go_session_intake.owner_pin = REAL['pin']
            usage.publish, monthly.queue_increment = REAL['publish'], REAL['increment']
            if not mode.startswith('go'):
                live.admit_record_units = REAL['admit']
                # The real artifact store: authority, registration and recheck run on
                # Firestore; only the GCS client underneath is a stub.
                live.create_artifact_store = REAL['artifacts']
            await run_drain('drain1')
            if mode.startswith('go'):
                job = ref(*t.JOB).get().to_dict()
                live.time.time = lambda: job['available_at'] + 1
                await run_drain('drain2')
            if mode == 'go_reseal_after_rollback':
                # A second seal arrives after new declared intake is switched off.
                m.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'false')
                _fake.rows[t.TARGET]['record_upload_revision'] = 4
                ref(*t.TARGET).update({'record_upload_revision': 4})
                ref(*t.JOB).update({'state': 'record_pending'})
                for index in (3, 4):
                    job = ref(*t.JOB).get().to_dict()
                    live.time.time = lambda: job['available_at'] + 1
                    await run_drain(f'drain{index}')

        original = live.drain_recordings
        live.drain_recordings = drain
        try:
            if mode == 'python':
                m.setattr(t.go_native_record, 'declared_server_batch_native_record_enabled', lambda: False)
            if mode == 'python_ramp_zero':
                declared = go_batch.GO_BATCH_DECLARED_RECORD_PERCENT
                m.setattr(go_batch, 'runtime_percent', lambda name, env_default: 0 if name == declared else 100)
            t.declared_run.__wrapped__(fake, m).drain()
        finally:
            live.drain_recordings = original
        job = ref(*t.JOB).get().to_dict() or {}
        fence = ref(*t.FENCE).get().to_dict() or {}
        rows = {
            p: {k: bill[p, k] for k in ('reads', 'query', 'writes')}
            for p in sorted({p for p, _ in bill})
            if p != 'verify'
        }
        rows.pop('setup', None)
        total = {k: sum(r[k] for r in rows.values()) for k in ('reads', 'query', 'writes')}
        return {
            'mode': mode,
            'drains': rows,
            'total': total,
            'job_state': job.get('state'),
            'fence_engine': fence.get('engine'),
            'fence_revision': fence.get('upload_revision'),
            'paid_seconds': fence.get('usage_committed_seconds'),
            'python_intake': bool(job.get('record_admitted_at') or job.get('state') not in (None, 'record_pending')),
        }
    finally:
        m.undo()


if __name__ == '__main__':
    for mode in sys.argv[1:] or MODES:
        print('CR2COST', json.dumps(measure(mode), default=str), flush=True)
