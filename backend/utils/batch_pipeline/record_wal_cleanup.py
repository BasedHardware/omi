"""Reclaim unaccepted phone originals independently of upload eligibility."""

import logging
import time

from google.cloud import firestore

from config.record_wal_duplicate import DEVICE_ORIGINAL_FIELD, ORIGINAL_FIELD
from database import batch_pipeline_staging, record_wal_capacity as capacity, record_wal_handoff as receipts
from database._client import run_transactional
from database.batch_pipeline_store import FirestoreTransaction
from utils.batch_pipeline.record_wal_slots import sweep_slots


def discard(store, row):
    """Retire before touching storage. A concurrent terminal commit wins or becomes impossible."""
    from utils.other.record_wal_readback import discard_original

    uid, cid = row['owner_id'], row['conversation_id']
    if (
        row.get('schema') != receipts.ORIGINAL_ONLY
        or row.get('kind') != capacity.RESERVATION_KIND
        or row.get('state') not in ('preparing', 'retiring')
        or row.get('receipt')
        or row['job_id'] != receipts.JOB_PREFIX + row['file_id']
    ):
        raise ValueError('invalid original cleanup reservation')
    ref = FirestoreTransaction.intake_reference(store.client, store.namespace, row['job_id'])
    # Move failed attempts behind the next page. Neither acceptance nor a new
    # reservation can share this reservation's immutable storage directory.
    retiring = dict(row, state='retiring', original_cleanup_at=time.time() + 60)

    @firestore.transactional
    def retire(tx):
        if ref.get(transaction=tx).to_dict() != row:
            return False
        tx.set(ref, retiring)
        return True

    if not run_transactional(store.client, retire, transient=True):
        return
    discard_original(retiring)

    @firestore.transactional
    def release(tx):
        if ref.get(transaction=tx).to_dict() != retiring:
            return
        target = store.client.collection('users').document(uid).collection('conversations').document(cid)
        counter = DEVICE_ORIGINAL_FIELD if 'device_changed_upload' in row else ORIGINAL_FIELD
        count = (target.get(transaction=tx).to_dict() or {}).get(counter, 0)
        refs, counts = capacity.read_ledgers(store.client, tx, uid)
        capacity.write_release(tx, refs, counts, [row['quota_bytes']])
        if type(count) is int and count > 0:
            tx.update(target, {counter: count - 1 if count > 1 else firestore.DELETE_FIELD})
        tx.delete(ref)

    run_transactional(store.client, release, transient=True)


def _due(client, namespace, now):
    # Single-field sparse index. Accepted rows never carry a due time.
    rows = receipts.intake_collection(client, namespace)
    due = rows.where('original_cleanup_at', '<=', now).order_by('original_cleanup_at').limit(2)
    return list(due.stream(timeout=5, retry=None))


def reap_originals(store, now):
    for snap in _due(store.client, store.namespace, now.timestamp()):
        try:
            discard(store, snap.to_dict())
        except Exception as error:
            logging.getLogger(__name__).warning('event=wal_cleanup outcome=retry error=%s', type(error).__name__)


def reap(store, now):
    """Keep the standard staging pass independent of original cleanup failures."""
    try:
        return batch_pipeline_staging.reap(store, now)
    finally:
        try:
            reap_originals(store, now)
            sweep_slots(store, now)
        except Exception as error:
            logging.getLogger(__name__).warning('event=wal_cleanup outcome=unavailable error=%s', type(error).__name__)
