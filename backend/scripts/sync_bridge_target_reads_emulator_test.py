"""Compare the two pending-bridge target checks with the old hydrated reads.

Run in backend via ../backend-go/scripts/with-firestore.sh env PYTHONPATH=. \
    .venv/bin/python scripts/sync_bridge_target_reads_emulator_test.py
"""

import json
import os
import zlib
from collections import Counter
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore


@contextmanager
def measure(client):
    api = client._firestore_api
    get, query, commit = api.batch_get_documents, api.run_query, api.commit
    counts = Counter()

    def documents(request, **kwargs):
        counts['reads'] += len(request['documents'])
        return get(request, **kwargs)

    def photos(*args, **kwargs):
        rows = list(query(*args, **kwargs))
        counts['reads'] += max(1, sum(bool(r.document.name) for r in rows))
        return iter(rows)

    def writes(request, **kwargs):
        counts['writes'] += len(request['writes'])
        return commit(request, **kwargs)

    with (
        patch.object(api, 'batch_get_documents', documents),
        patch.object(api, 'run_query', photos),
        patch.object(api, 'commit', writes),
    ):
        yield counts


def main():
    endpoint = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not endpoint.startswith('127.0.0.1:') or not endpoint.split(':')[-1].isdigit():
        raise SystemExit('Requires a loopback Firestore emulator')
    os.environ.update(
        FIRESTORE_READ_LEVERS='{"backfill_task_reads":100}',
        SYNC_FINALIZE_TARGET_RECOVERY_ENABLED='true',
        SYNC_OPERATION_SNAPSHOT_ENABLED='true',
        ENCRYPTION_SECRET='synthetic-bridge-emulator-only-secret',
        OPENAI_API_KEY='synthetic-offline',
    )
    from database import conversations
    from utils.sync import bridge

    client = firestore.Client(project='demo-bridge-' + uuid4().hex[:12], credentials=AnonymousCredentials())
    rows = client.collection('users').document('owner').collection('conversations')
    source = {
        'id': 'donor',
        'status': 'completed',
        'has_photos': False,
        'sync_bridge_pending': {'target_id': 'live', 'expires_at': 1200},
    }
    rows.document('donor').set(source)
    target = {
        'id': 'live',
        'status': 'in_progress',
        'data_protection_level': 'standard',
        'transcript_segments_compressed': True,
        'transcript_segments': zlib.compress(json.dumps([{'id': 's', 'text': 'Fixture speech'}]).encode()),
    }

    def legacy(database, uid, target_id, **kwargs):
        return database.get_conversation(uid, target_id)

    with (
        patch.object(conversations, 'db', client),
        patch.object(conversations, 'get_firestore_client', return_value=client),
        patch.object(bridge.bridge_pending, 'current_time', return_value=1000),
    ):
        for marked in (False, True):
            if marked:
                target['has_photos'] = False
            rows.document('live').set(target)
            for reader, expected in [(legacy, 4 if marked else 6), (bridge.read_bridge_target, 4)]:
                context = {}
                with patch.object(bridge, 'read_bridge_target', reader), measure(client) as counts:
                    result = bridge.resume_pending('owner', 'donor', source, context)
                assert result == ('donor', None)
                assert context == {'defer_reason': 'pending_live_bridge', 'defer_until': 1030}
                print(reader.__name__, 'marked', marked, 'reads', counts['reads'], 'writes', counts['writes'])
                assert (counts['reads'], counts['writes']) == (expected, 0), counts


if __name__ == '__main__':
    main()
