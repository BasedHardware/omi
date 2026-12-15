"""Record Python's GET /v2/sync-local-files/{job_id} answers for synchttp-status-poll parity.

Runs the real FastAPI route (routers/sync.py get_sync_job_status) in-process. Only its
edges are replaced: the authenticated uid, the poll limiter's Redis script, workerd's
session-status reply (go_session._call) and, for the class B cases, the Firestore client.
Nothing in backend/ changes. Regenerate from backend/ with its virtualenv:

    OMI_ENV_STAGE=local ENCRYPTION_SECRET=omi_test_secret_0123456789abcdef0123 \
        .venv/bin/python ../backend-go/cmd/apid/testdata/statuspoll/record.py \
        > ../backend-go/cmd/apid/testdata/statuspoll/python.json
"""

import json
import os
import sys
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.getcwd())

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from database import _client, redis_db  # noqa: E402
from routers import sync  # noqa: E402
from utils.batch_pipeline import go_session  # noqa: E402
from utils.batch_pipeline.go_engine import GoAdmissionUnavailable  # noqa: E402
from utils.sync import go_batch_status  # noqa: E402

UID = 'parity-owner'
HEX = '0123456789abcdef' * 4
HANDLE = 'bp_go_' + HEX
WORKERD = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'workerd.json')

app = FastAPI()
app.include_router(sync.router)
app.dependency_overrides[sync.auth.get_current_user_uid] = lambda: UID
client = TestClient(app, raise_server_exceptions=True)

keys = []


class Limiter:
    """Python's reserve script, answering from a fixed count; records the key it is given."""

    count = 0

    def __call__(self, keys=None, args=None, client=None):
        globals()['keys'].append(keys[0])
        return [1, 1, 20] if Limiter.count < 40 else [0, 40, 20]


def answer(path):
    response = client.get(path)
    out = {'status': response.status_code, 'body': response.content.decode()}
    if 'retry-after' in response.headers:
        out['retry_after'] = response.headers['retry-after']
    return out


def session(reply):
    """workerd's GET /internal/batch/session-status/{handle} as go_session._call returns it."""

    def call(method, path, uid, payload=None, **_):
        assert (method, path, uid) == ('GET', '/internal/batch/session-status/' + HANDLE, UID)
        if isinstance(reply, Exception):
            raise reply
        return None if reply is None else json.loads(reply)

    return mock.patch.object(go_session, '_call', call)


VIEW = {
    'status': 'completed',
    'lane': 'backfill',
    'total_files': 2,
    'total_segments': 2,
    'processed_segments': 2,
    'successful_segments': 2,
    'failed_segments': 0,
    'poll_after_ms': 0,
    'result': {'new_memories': ['new'], 'updated_memories': ['updated'], 'total_segments': 2},
}


def ledger(rows, blocked=False):
    """The sync_content_ledger query of go_batch_status._go_status_ledger_row (as its unit test stubs it)."""
    firestore = mock.Mock()
    query = firestore.collection.return_value.document.return_value.collection.return_value.where
    query.return_value.limit.return_value.get.return_value = [SimpleNamespace(to_dict=lambda r=r: r) for r in rows]
    return [
        mock.patch('google.cloud.firestore_v1.transactional', lambda fn: fn),
        mock.patch.object(_client, 'get_data_plane_firestore_client', lambda: firestore),
        mock.patch.object(go_batch_status, '_go_poll_privacy_blocked', lambda *_: blocked),
    ]


def row(**change):
    out = {'job_id': None, 'engine': 'go', 'engine_epoch': 3, 'status': 'completed', 'batch_go': {'status': dict(VIEW)}}
    out.update(change)
    return out


def main():
    goldens = {'key': None, 'session': [], 'class_a': {}, 'class_b': {}}
    with mock.patch.object(redis_db, '_RATE_LIMIT_RESERVE_LUA', Limiter()):
        with open(WORKERD) as f:
            for reply in json.load(f):
                wire = json.dumps(reply, separators=(',', ':'))
                with session(wire):
                    goldens['session'].append({'workerd': wire, 'python': answer('/v2/sync-local-files/' + HANDLE)})
        with session(None):
            goldens['class_a']['absent'] = answer('/v2/sync-local-files/' + HANDLE)
        with session(GoAdmissionUnavailable('down')):
            goldens['class_a']['unavailable'] = answer('/v2/sync-local-files/' + HANDLE)
        with session(None):
            goldens['class_a']['surface_open_invalid'] = answer('/v2/sync-local-files/' + HANDLE + '?surface_open=maybe')
        Limiter.count = 40
        goldens['class_a']['throttled'] = answer('/v2/sync-local-files/' + HANDLE)
        Limiter.count = 0
        goldens['key'] = keys[0]

        # Class B: bp_go_ ids outside bp_go_[a-f0-9]{64}. The URL map keeps them on Python.
        b1 = {'short': 'bp_go_' + HEX[:63], 'long': 'bp_go_' + HEX + '0', 'upper': 'bp_go_' + HEX.upper(),
              'nonhex': 'bp_go_' + HEX[:63] + 'g'}
        for name, job in b1.items():
            patches = ledger([])
            for p in patches:
                p.start()
            goldens['class_b']['b1_' + name + '_no_row'] = answer('/v2/sync-local-files/' + job)
            for p in patches:
                p.stop()
        goldens['class_b']['b2_over_128'] = answer('/v2/sync-local-files/bp_go_' + 'a' * 123)
        job = b1['short']
        cases = {
            'b1_row_with_view': ([row(job_id=job)], False),
            'b1_row_privacy_blocked': ([row(job_id=job, batch_go={'status': dict(VIEW), 'privacy_blocked': True})], False),
            'b1_row_authority_blocked': ([row(job_id=job)], True),
            'b1_row_cancelled': ([row(job_id=job, status='owner_cancelled')], False),
            'b1_row_without_view': ([row(job_id=job, batch_go={})], False),
            'b1_two_rows': ([row(job_id=job), row(job_id=job)], False),
            'b1_python_engine': ([row(job_id=job, engine='python')], False),
        }
        for name, (rows, blocked) in cases.items():
            patches = ledger(rows, blocked)
            for p in patches:
                p.start()
            goldens['class_b'][name] = answer('/v2/sync-local-files/' + job)
            for p in patches:
                p.stop()
    json.dump(goldens, sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
