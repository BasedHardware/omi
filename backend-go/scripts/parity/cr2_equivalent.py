"""Instrumented equivalent-fence comparator. Only demo Firestore and local sealed SQL.

This is a separate experimental comparator, never a replacement for the original
Python oracle. The Go fixture supplies real SealEpoch and SealedReceipts on loopback.
"""

import json
import os
import sys
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import ProxyHandler, build_opener
from unittest.mock import patch

from google.cloud import firestore
from google.cloud.firestore_v1.document import DocumentReference

if not __debug__:
    raise RuntimeError('the replay requires assertions')
if not os.environ.get('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:') or not sys.argv[1].startswith(
    'http://127.0.0.1:'
):
    raise RuntimeError('local replay only')
os.environ.update(
    GOOGLE_CLOUD_PROJECT='demo-cr2',
    OMI_ENV_STAGE='prod',
    PIPELINE_LEDGER='on',
    ENCRYPTION_SECRET='test' * 8,
    ADMIN_KEY='demo',
)
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))
from config import go_batch, rollout_cohorts
from database import (
    batch_engine_pin as pins,
    batch_pipeline_privacy as privacy,
    raw_live_route_writes as routes,
    record_audio,
    record_projection_rebuild as debt,
)
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.legal_holds import external_write_fence


class Bill:
    """Count returned point reads (including missing) and successful writes at the RPC seam."""

    def __init__(self):
        self.db = firestore.Client(project='demo-' + uuid.uuid4().hex[:12])
        api = self.db._firestore_api
        get, commit = api.batch_get_documents, api.commit
        self.calls = Counter()
        self.phase = 'setup'

        def read(*args, **kwargs):
            for response in get(*args, **kwargs):
                self.calls[self.phase, 'r'] += 1
                yield response

        def write(*args, **kwargs):
            response = commit(*args, **kwargs)
            self.calls[self.phase, 'w'] += len(response.write_results)
            return response

        api.batch_get_documents, api.commit = read, write

    def report(self, label):
        phases = sorted({p for p, _ in self.calls} - {'setup', 'verify'})
        totals = [sum(self.calls[p, k] for p in phases) for k in 'rw']
        print(
            label,
            'R/W',
            totals,
            'limits',
            [v * 105 // 100 for v in totals],
            {p: [self.calls[p, k] for k in 'rw'] for p in phases},
        )


def deletion(db, tx, uid):
    marker = db.document('account_deletions/' + uid).get(transaction=tx)
    if account_deletion_marker_blocks_access(
        marker_exists=marker.exists, raw_status=(marker.to_dict() or {}).get('wipe_status')
    ):
        raise ValueError('deleting')


def recordings(n, regional):
    b = Bill()
    db = b.db
    user = db.document('users/u')
    user.set({'private_cloud_sync_enabled': True})
    ids = [f'rec{i}' for i in range(n)]
    for cid in ids:
        db.document('users/u/conversations/' + cid).set({'record_lane_owner': 'batch_live_v1'})
    original = DocumentReference.get
    producer = {'pod': 'pushd-emulator', 'process_started_at': 1.0, 'producer_engine': 'pushd'}

    def guarded(ref, *args, **kwargs):
        tx = kwargs.get('transaction')
        if tx is not None and ref.parent.id == 'conversations':
            # Ledger already reads deletion. Add the missing live owner and tombstone.
            if b.phase == 'seal' and getattr(tx, 'ledger', False):
                assert user.get(transaction=tx).exists
            else:
                deletion(db, tx, 'u')
            assert not db.document('users/u/deleted_conversations/' + ref.id).get(transaction=tx).exists
        if tx is not None and ref.parent.id == 'account_deletions' and b.phase == 'seal':
            tx.ledger = True
        snap = original(ref, *args, **kwargs)
        if tx is not None and ref.parent.id == 'conversations':
            row = snap.to_dict()
            assert row and not row.get('deleted') and 'retained_without_transcription_at' not in row
            if b.phase == 'clear':
                assert row['record_upload_sessions'][ref.id] == producer
        return snap

    @firestore.transactional
    def fence(tx, cid):
        with external_write_fence('u', firestore_client=db, transaction=tx):
            assert not db.document('users/u/deleted_conversations/' + cid).get(transaction=tx).exists

    with patch.object(DocumentReference, 'get', guarded), patch.object(routes, 'get_firestore_client', return_value=db):
        for cid in ids:
            b.phase = 'begin'
            assert record_audio.set_record_upload_pending('u', cid, cid, True, producer=producer, firestore_client=db)
        for cid in ids:
            path = 'raw-live/u/' + cid
            if regional:
                b.phase = 'reserve'
                routes.reserve('u', cid, path, lambda: 'regional')
            objects = {}
            for kind in ('media', 'manifest'):
                b.phase = kind
                fence(db.transaction(), cid)
                objects[kind] = str(len(objects) + 1)
                fence(db.transaction(), cid)
            if regional:
                b.phase = 'publish'
                routes.publish(
                    'u',
                    cid,
                    dict(
                        bucket='regional',
                        path=path,
                        generation=objects['media'],
                        manifest_generation=objects['manifest'],
                    ),
                )
        b.phase = 'debt'

        @firestore.transactional
        def mark(tx):
            deletion(db, tx, 'u')
            for cid in ids:
                tx.set(
                    debt.marker_ref(db, 'u', cid),
                    dict(owner_id='u', conversation_id=cid, kind=debt.KIND, requested_at=firestore.SERVER_TIMESTAMP),
                )

        mark(db.transaction())
        for cid in ids:
            b.phase = 'clear'
            assert record_audio.set_record_upload_pending('u', cid, cid, False, firestore_client=db)
            b.phase = 'seal'
            assert record_audio.seal_record_audio('u', cid, firestore_client=db) is None
    b.phase = 'verify'
    for cid in ids:
        assert db.document('users/u/conversations/' + cid).get().get('record_audio_closed')
        assert db.document('users/u/pipeline_ledger/' + cid).get().get('stage') == 'sealed'
    b.report(f'recordings={n} regional={regional}')


def transfer(total, present, fault=None):
    b = Bill()
    db = b.db
    uid = 'external-test'
    key = privacy.privacy_owner_key(uid)
    owner = db.document('batch_pipeline_prod_owners/' + key)
    owner.set(dict(batch_engine='to_go', batch_engine_epoch=1, go_batch_external=True))
    db.document('users/' + uid).set({'private_cloud_sync_enabled': True})
    authority = db.document('batch_pipeline_privacy/' + key)
    authority.set({'go_batch_custody': True}, merge=True)
    ramp = db.document('rollout_cohorts/_ramp')
    ramp.set(
        dict(
            schema_version=1,
            revision=1,
            envs={
                'prod': {
                    'legacy_sync': 'dark',
                    'percents': {'go-batch-bucket-percent': 0, 'legacy-sync': 100, 'batch-pipeline': 100},
                }
            },
        )
    )
    ledger = db.collection('users/' + uid + '/sync_content_ledger')

    def receipt(id, cancelled, days):
        return dict(
            engine='go',
            engine_epoch=1,
            job_id='bp_go_' + id,
            status='owner_cancelled' if cancelled else 'go_session_receipt',
            expires_at=datetime.now(timezone.utc) + timedelta(days=days),
        )

    for i in range(1, present + 1):
        id = f'{i:064x}'
        ledger.document(id).set(receipt(id, i == 1, 1 / 24))

    def authority_read(tx, expected=None):
        snapshots = {}
        generation = privacy.assert_batch_write_allowed(db, tx, uid, snapshots=snapshots, expected_generation=expected)
        user = snapshots['user']
        assert user.get('migration_status') is None and user.get('data_protection_level', 'standard') in (
            'standard',
            'enhanced',
        )
        return generation

    # Extend the Python live privacy walk with Go's additional custody refusals
    # on the same snapshot, with no second read or cached grant.
    orig = DocumentReference.get

    def guarded(ref, *args, **kwargs):
        snap = orig(ref, *args, **kwargs)
        if ref.path == authority.path:
            row = snap.to_dict()
            assert row['go_batch_custody'] is True and all(
                row.get(k, False) is False
                for k in ('blocked', 'purging', 'go_deleting', 'go_deletion_refused', 'go_user_refused')
            )
        return snap

    cursor = 'go_batch_handback_cursor'

    @firestore.transactional
    def start(tx):
        row = owner.get(transaction=tx).to_dict()
        pin = pins.read_pin(row)
        if pin == pins.EnginePin('python', 2) and pins.EXTERNAL_PIN not in row:
            deletion(db, tx, uid)
            return None
        assert row[pins.EXTERNAL_PIN] is True and pin.epoch == 1
        generation = authority_read(tx)
        if pin.admits_go:

            def percent(name, default):
                doc = ramp.get(transaction=tx).to_dict()
                assert doc['schema_version'] == 1 and doc['revision'] >= 0
                return doc['envs']['prod']['percents'].get(name, default)

            rollout_cohorts.configure_runtime_percent(percent, lambda _: 'dark')
            assert go_batch.external_batch_rollback_active()
            tx.update(owner, {'batch_engine': 'to_python', cursor: firestore.DELETE_FIELD})
            return '', generation
        assert pin.engine == 'to_python'
        return row.get(cursor, ''), generation

    @firestore.transactional
    def commit(tx, after, generation, page):
        row = owner.get(transaction=tx).to_dict()
        assert (
            pins.read_pin(row) == pins.EnginePin('to_python', 1)
            and row[pins.EXTERNAL_PIN] is True
            and row.get(cursor, '') == after
        )
        authority_read(tx, generation)
        missing = []
        for item in page:
            id = item['content_id']
            assert id > after and item['handle'] == 'bp_go_' + id
            after = id
            ref = ledger.document(id)
            existing = ref.get(transaction=tx)
            wanted = receipt(id, item['cancelled'], 45)
            if existing.exists:
                assert all(existing.get(k) == wanted[k] for k in ('engine', 'engine_epoch', 'job_id', 'status'))
            else:
                missing.append((ref, wanted))
        for ref, wanted in missing:
            tx.create(ref, wanted)
        if page:
            tx.update(owner, {cursor: after})
        else:
            tx.update(
                owner,
                {
                    'batch_engine': 'python',
                    'batch_engine_epoch': 2,
                    cursor: firestore.DELETE_FIELD,
                    pins.EXTERNAL_PIN: firestore.DELETE_FIELD,
                },
            )

    with patch.object(DocumentReference, 'get', guarded):
        for turn in range(4):
            b.phase = 'park' if turn == 0 else f'restart-{turn}'
            after, generation = start(db.transaction())
            with build_opener(ProxyHandler({})).open(sys.argv[1] + '?after=' + after, timeout=10) as response:
                page = json.load(response) or []
            if turn == 1 and fault:
                # Interrupt after SQL returns the last record, before any page writes.
                b.phase = 'setup'
                if fault == 'cursor':
                    owner.update({cursor: 'b' * 64})
                elif fault == 'generation':
                    authority.update({'generation': 1})
                if fault != 'crash':
                    b.phase = 'stale'
                    try:
                        commit(db.transaction(), after, generation, page)
                    except (AssertionError, privacy.BatchPrivacyBlocked):
                        pass
                    else:
                        raise AssertionError('stale page committed')
                b.phase = 'verify'
                assert not ledger.document(page[0]['content_id']).get().exists
                assert owner.get().get('batch_engine') == 'to_python'
                if fault == 'cursor':
                    print('stale cursor refused before projection')
                    return
                continue
            b.phase = 'project-' + str(turn) if page else 'empty'
            commit(db.transaction(), after, generation, page)
            if not page:
                break
        for i in (1, 2):
            b.phase = f'retry-{i}'
            assert start(db.transaction()) is None
    b.phase = 'verify'
    rows = list(ledger.stream())
    assert len(rows) == total
    for i, snap in enumerate(rows, 1):
        assert (
            snap.id == f'{i:064x}'
            and snap.get('job_id') == 'bp_go_' + snap.id
            and snap.get('status') == ('owner_cancelled' if i == 1 else 'go_session_receipt')
        )
        assert (snap.get('expires_at') < datetime.now(timezone.utc) + timedelta(days=1)) == (i <= present)
    b.report(f'transfer={total} present={present} fault={fault}')


size = int(sys.argv[2])
if size == 0:
    for n in (1, 2):
        for regional in (False, True):
            recordings(n, regional)
for present in ([0, 1, 101] if size else [0]):
    transfer(size, present)

if size:
    for fault in ('crash', 'cursor', 'generation'):
        transfer(size, 0, fault)
