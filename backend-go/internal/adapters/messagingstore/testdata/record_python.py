"""Record the `then` half of cleanup_vectors.json from the Python backend.

For each vector this seeds the given documents into its own project on the Firestore
emulator, runs the real MessagingStore.cleanup (or, for an `entry` vector, the real
maintenance entry point) with the vector's fixed clock, and writes what Python did: the
counts it returned, or the exception class it raised, and the paths of every document that
survived. Go replays the same vectors in vectors_test.go.

Run from backend-go, with the backend's own interpreter:

    ./scripts/with-firestore.sh ../backend/.venv/bin/python \
        internal/adapters/messagingstore/testdata/record_python.py --backend ../backend --commit "$(git rev-parse HEAD)"

It refuses anything but a loopback emulator, and it never edits `given` or `expect_go`.

Every vector is seeded before the backend is imported. Importing it installs hooks on the
Firestore classes that write bookkeeping documents whenever a user document is set
(database/_client.py); seeded after the import, those would be recorded as survivors of a
cleanup that never touched them. The cleanup itself runs with the hooks installed, as it
does in production.
"""

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
VECTORS = HERE / 'cleanup_vectors.json'


def decode(value, now, cutoff):
    if isinstance(value, dict) and len(value) == 1:
        (key, offset), = value.items()
        if key == '$now':
            return now + timedelta(seconds=offset)
        if key == '$cutoff':
            return cutoff + timedelta(seconds=offset)
    if isinstance(value, dict):
        return {name: decode(item, now, cutoff) for name, item in value.items()}
    return value


def survivors(client):
    found = []

    def walk(collection):
        for ref in collection.list_documents():
            if ref.get().exists:
                found.append(ref.path)
            for child in ref.collections():
                walk(child)

    for root in client.collections():
        walk(root)
    return sorted(found)


def clock(vector):
    now = datetime.fromisoformat(vector['now'].replace('Z', '+00:00')).astimezone(timezone.utc)
    days = vector.get('retention_days', 30)
    return now, days, now - timedelta(days=days)


def seeded(vector, firestore, credentials):
    """Open the vector's own project and write its given documents."""
    now, _, cutoff = clock(vector)
    client = firestore.Client(project='demo-mmvec-' + uuid.uuid4().hex[:12], credentials=credentials)
    for document in vector['given']:
        client.document(document['path']).set(decode(document['fields'], now, cutoff))
    return client


def record(vector, client, store_type, maintenance):
    now, days, _ = clock(vector)
    entry = vector.get('entry')
    try:
        store = store_type(firestore_client=client)
        result = {}
        try:
            if entry is None:
                arguments = {'now': now, 'retention_days': days}
                if vector.get('limit'):
                    arguments['limit'] = vector['limit']
                result['counts'] = store.cleanup(**arguments)
            else:
                result['counts'] = run_entry(maintenance, store, now, entry)
        except Exception as error:  # the class name is the recorded fact
            result = {'error': type(error).__name__}
        result['survivors'] = survivors(client)
        return result
    finally:
        client.close()


def run_entry(maintenance, store, now, entry):
    """Drive utils.messaging.maintenance.run with the store's clock fixed."""
    seen = {}

    class Fixed:
        def cleanup(self, **arguments):
            seen['counts'] = store.cleanup(now=now, **arguments)
            return seen['counts']

    os.environ.pop('OMI_MESSAGING_RETENTION_DAYS', None)
    if entry.get('retention') is not None:
        os.environ['OMI_MESSAGING_RETENTION_DAYS'] = entry['retention']
    original, argv = maintenance.MessagingStore, sys.argv
    maintenance.MessagingStore, sys.argv = Fixed, ['maintenance']
    try:
        maintenance.run()
    finally:
        maintenance.MessagingStore, sys.argv = original, argv
        os.environ.pop('OMI_MESSAGING_RETENTION_DAYS', None)
    return seen['counts']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--backend', required=True, help='path to the backend/ directory to import from')
    parser.add_argument('--commit', required=True, help='the commit of the Python being recorded')
    parser.add_argument('--only', help='record one vector id')
    args = parser.parse_args()

    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith('127.0.0.1:'):
        sys.exit('record_python.py: FIRESTORE_EMULATOR_HOST must be a 127.0.0.1 emulator; refusing to run')
    for name in ('GOOGLE_APPLICATION_CREDENTIALS', 'CLOUDSDK_CONFIG'):
        if os.environ.get(name):
            sys.exit(f'record_python.py: unset {name} first; this recorder never uses credentials')
    # The emulator wrapper exports its own demo project. Any other project name is refused.
    for name in ('GCLOUD_PROJECT', 'GOOGLE_CLOUD_PROJECT'):
        if not os.environ.get(name, 'demo-').startswith('demo-'):
            sys.exit(f'record_python.py: {name} names a real project; this recorder only uses demo projects')
    # Importing database.messaging imports utils.encryption, which wants a key. No vector reads an
    # encrypted field; this synthetic value only satisfies the import.
    os.environ.setdefault('ENCRYPTION_SECRET', 'synthetic-test-only-not-a-secret-0123456789abcdef')
    sys.path.insert(0, str(Path(args.backend).resolve()))

    from google.auth.credentials import AnonymousCredentials
    from google.cloud import firestore

    data = json.loads(VECTORS.read_text())
    chosen = [vector for vector in data['vectors'] if not args.only or vector['id'] == args.only]
    clients = [seeded(vector, firestore, AnonymousCredentials()) for vector in chosen]

    from database.messaging import MessagingStore
    from utils.messaging import maintenance

    recorded = 0
    for vector, client in zip(chosen, clients):
        vector['then'] = record(vector, client, MessagingStore, maintenance)
        recorded += 1
        print(f"recorded {vector['id']}: {vector['then'].get('counts') or vector['then'].get('error')}")
    data['python_commit'] = args.commit
    VECTORS.write_text(json.dumps(data, indent=2) + '\n')
    print(f'{recorded} vectors recorded from Python at {args.commit}')


if __name__ == '__main__':
    main()
