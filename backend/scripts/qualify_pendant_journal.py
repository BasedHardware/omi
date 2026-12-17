"""Rehearse v1 transport recovery and independent backing on a loopback Firestore emulator.

From backend run python -m scripts.qualify_pendant_journal. No input audio, cloud
client, external HTTP listener, training use, or release receipt is supported.
"""

import base64
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory
from uuid import uuid4


def run():
    project = os.environ.get('GOOGLE_CLOUD_PROJECT', '')
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not re.fullmatch(r'demo-[a-z0-9-]+', project) or not re.fullmatch(r'127\.0\.0\.1:[1-9][0-9]{0,4}', host):
        raise ValueError('requires a demo project and a literal loopback Firestore emulator')
    if int(host.split(':')[1]) > 65535:
        raise ValueError('invalid emulator port')
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from google.auth.credentials import AnonymousCredentials
    from google.cloud import firestore

    from database.batch_pipeline_privacy import PRIVACY_COLLECTION, privacy_owner_key
    from database.pendant_journal_intake import Intake
    from database.pendant_journal_page import Key, identity
    from database.pendant_journal_privacy import require_private_archive
    from utils.batch_pipeline.pendant_journal_archive import Intent, erase_versions, read_pack, store_pack
    from utils.batch_pipeline.pendant_journal_backing import Backing, Cut, partition, verify_backing
    from utils.batch_pipeline.pendant_journal_routes import routes
    from utils.batch_pipeline.pendant_journal_transport import handle
    from utils.batch_pipeline.pendant_journal_wire import Source, encode, manifest
    from utils.other.local_storage import LocalStorageClient

    uid = 'synthetic-qualify-' + uuid4().hex
    key = Key(privacy_owner_key(uid), Source('ab' * 32, uuid4().hex), 1, 0)
    client = firestore.Client(project=project, credentials=AnonymousCredentials(), database='(default)')
    try:
        intake = Intake(client, 'dev', lambda tx, k: require_private_archive(client, tx, uid, k))
        owner = intake._owner(key)
        client.collection('users').document(uid).create(
            {'private_cloud_sync_enabled': True, 'data_protection_level': 'enhanced'}
        )
        client.collection(PRIVACY_COLLECTION).document(key.owner_key).set(
            {'generation': 1, 'blocked': False, 'purging': False}
        )
        owner.set({'generation': 1, 'state': 'open'})
        owner.collection('epochs').document(identity(key.payload[:-1])).set({'key': key.payload[:-1], 'frontier': 0})
        with TemporaryDirectory() as tmp:
            bucket = LocalStorageClient(Path(tmp)).bucket('demo-raw')

            async def auth():
                return uid

            async def dispatch(principal, body):
                return handle(intake, bucket, principal, body)

            app = FastAPI()
            for adapter in routes(dispatch, authenticate_http=auth, authenticate_socket=auth):
                app.include_router(adapter)
            specs = [encode(key.source, i * 2, (b'\xf8\xff\xfe', b'\x08\x00')) for i in range(3)]

            def message(op, indices):
                parts = [specs[i] for i in indices]
                return {
                    'version': 1,
                    'generation': 1,
                    'epoch': key.source.epoch,
                    'device': key.source.device,
                    'operation': op,
                    'manifest': manifest(key.source, tuple(e for e, _ in parts)),
                    'leaves': [
                        asdict(e) | ({'body': base64.b64encode(raw).decode()} if op == 'put' else {})
                        for e, raw in parts
                    ],
                }

            def states(result):
                return [leaf['state'] for leaf in result['leaves']]

            with TestClient(app) as api:
                with api.websocket_connect('/v1/pendant-journal/stream', subprotocols=['omi.pendant.journal.v1']) as ws:
                    ws.send_bytes(json.dumps(message('put', (0, 2))).encode())
                    if states(ws.receive_json()) != ['stored', 'stored']:
                        raise RuntimeError('socket store failed')
                gaps = states(api.post('/v1/pendant-journal', json=message('offer', (0, 1, 2))).json())
                if gaps != ['stored', 'missing', 'stored']:
                    raise RuntimeError('cross-transport replay lost its gap')
                if states(api.post('/v1/pendant-journal', json=message('put', (1,))).json()) != ['stored']:
                    raise RuntimeError('hole repair failed')
            leaf, raw = specs[0]
            parts = partition(key.source, leaf, raw, (Cut('11' * 32, 0, 1), Cut('22' * 32, 1, 2)))
            refs = tuple(
                Backing(c, e, store_pack(bucket, uid, Intent(key.owner_key, c.domain), key.source, ((e, b),)))
                for c, e, b in parts
            )
            verify_backing(bucket, uid, key.source, leaf, refs)
            if not erase_versions(bucket, refs[0].original.intent) or read_pack(
                bucket, uid, refs[1].original, key.source, (parts[1][1],)
            ) != (parts[1][2],):
                raise RuntimeError('local sibling survival failed')
            return {
                'layer': 'loopback_firestore_and_local_files',
                'gap_before_repair': gaps,
                'sibling_reconstructed': True,
                'release_emitted': False,
            }
    finally:
        client.close()


def main():
    # A fresh synthetic key is sufficient for this one-process temporary archive.
    os.environ['ENCRYPTION_SECRET'] = secrets.token_hex(32)
    print(json.dumps(run(), sort_keys=True))


if __name__ == '__main__':
    main()
