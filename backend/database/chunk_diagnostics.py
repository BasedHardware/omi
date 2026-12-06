"""Owner-scoped, expiring technical reports. Only validated, content-free rows reach this store."""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from google.api_core.exceptions import GoogleAPICallError
from google.auth.exceptions import GoogleAuthError
from google.cloud import firestore, firestore_admin_v1

from database._client import get_data_plane_firestore_client, run_transactional
from database.batch_pipeline_store import FirestoreTransaction
from database.legal_holds import external_write_fence
from database.sync_jobs import get_sync_job
from database.sync_ledger import sync_content_reference
from utils.sync.stage import current_stage

COLLECTION = 'mobile_chunk_diagnostics'


class RetentionUnavailable(Exception):
    """A report cannot be accepted until the serving database confirms expiry."""


@lru_cache(maxsize=1)
def _schema_client():
    return firestore_admin_v1.FirestoreAdminClient()


def _require_active_ttl(client):
    path = f'{client._database_string}/collectionGroups/{COLLECTION}/fields/expires_at'
    try:
        field = _schema_client().get_field(request={'name': path}, timeout=2, retry=None)
    except (GoogleAPICallError, GoogleAuthError) as error:
        raise RetentionUnavailable from error
    if field.ttl_config.state != firestore_admin_v1.Field.TtlConfig.State.ACTIVE:
        raise RetentionUnavailable


def reports(client, uid):
    return client.collection('users').document(uid).collection(COLLECTION)


def save_page(uid, payload):
    client = get_data_plane_firestore_client()
    _require_active_ttl(client)
    # The row array stays in one unqueried field. Identical retries address the same document.
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    ref = reports(client, uid).document(f"{payload['window']}_{digest}")
    expires = datetime.fromtimestamp(payload['observed_ms'] / 1000, timezone.utc) + timedelta(days=30)

    @firestore.transactional
    def write(tx):
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            tx.set(ref, {'payload': encoded, 'expires_at': expires})

    run_transactional(client, write)


def _epoch_ms(value):
    if isinstance(value, datetime):
        value = value.timestamp()
    return round(value * 1000) if type(value) in (float, int) and 0 < value < 4102444800 else None


def server_evidence(client, uid, handles):
    """Readonly field projections. Never invoke the status-poll path, which may redrive work."""
    evidence = {}
    namespace = f'batch_pipeline_{current_stage()}'
    refs = [FirestoreTransaction.intake_reference(client, namespace, key) for key in handles if key.startswith('bp_')]
    ledger_keys = {}
    for snap in (
        client.get_all(refs, field_paths=['owner_id', 'accepted_at', 'settled_at', 'content_id']) if refs else ()
    ):
        row = snap.to_dict() or {}
        if row.get('owner_id') != uid:
            continue
        evidence[snap.id] = {'accepted_ms': _epoch_ms(row.get('accepted_at'))}
        if row.get('settled_at'):
            evidence[snap.id]['custody_settled_ms'] = _epoch_ms(row['settled_at'])
        if row.get('content_id'):
            ledger_keys.setdefault(row['content_id'], []).append(snap.id)
    refs = [sync_content_reference(client, uid, key) for key in ledger_keys]
    for snap in client.get_all(refs, field_paths=['status', 'completed_at']) if refs else ():
        row = snap.to_dict() or {}
        if row.get('status') == 'completed':
            for key in ledger_keys[snap.id]:
                evidence[key].update(content_processed=True, processed_ms=_epoch_ms(row.get('completed_at')))
    for key in handles:
        if key.startswith('bp_'):
            continue
        job = get_sync_job(key)
        if job and job.get('uid') == uid:
            evidence[key] = {'accepted_ms': _epoch_ms(job.get('created_at'))}
            if job.get('status') == 'completed':
                evidence[key].update(content_processed=True, processed_ms=_epoch_ms(job.get('completed_at')))
    return evidence


def read_page(uid, window, after, now):
    client = get_data_plane_firestore_client()
    collection = reports(client, uid)
    prefix = f'{window}_'
    query = collection.order_by('__name__').end_at({'__name__': collection.document(prefix + 'g')})
    if after:
        query = query.start_after({'__name__': collection.document(prefix + after)})
    else:
        query = query.start_at({'__name__': collection.document(prefix + '0')})
    snapshots = list(query.limit(2).stream())
    if not snapshots:
        return {'report': None, 'next': None}
    snap = snapshots[0]
    stored = snap.to_dict()
    cursor = snap.id[len(prefix) :] if len(snapshots) > 1 else None
    if stored['expires_at'] <= now:
        return {'report': None, 'next': cursor}
    page = json.loads(stored['payload'])
    handles = {item['receipt'] for item in page['chunks'] if item.get('receipt')}
    evidence = server_evidence(client, uid, handles)
    for item in page['chunks']:
        item['server'] = evidence.get(item.pop('receipt', None))
    return {'report': page, 'next': cursor}
