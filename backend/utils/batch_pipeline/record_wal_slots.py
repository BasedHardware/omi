"""Reconcile delayed, empty WAL slots even after the owner's receipt has been erased."""

import logging
import re

from google.api_core.exceptions import NotFound

from config.record_wal_storage import canonical_archive_buckets

_SLOT = re.compile(r'record-wal/([^/]+)/[^/]+/[a-f0-9]{64}/([a-f0-9]{32})/[a-f0-9]{64}\.bin(?:\.enc)?')


def slot_checkpoint(bucket):
    return 'wal_empty_slots_' + bucket


def _page(bucket, token, now):
    from utils.other import storage

    # The only creation allowed after a complete purge is a zero-byte object.
    # A sweep does not need a user list, an upload retry, or access to audio.
    listing = bucket.list_blobs(
        prefix='record-wal/',
        match_glob='record-wal/*/*/*/*/*.bin*',
        versions=True,
        page_token=token,
        page_size=128,
        fields='nextPageToken,items(name,size,generation,timeCreated)',
        timeout=5,
        retry=None,
    )
    for blob in next(listing.pages, ()):
        match = _SLOT.fullmatch(blob.name)
        if not match or blob.size != 0 or not blob.time_created or (now - blob.time_created).total_seconds() < 1800:
            continue
        uid, reservation = match.groups()
        try:
            generation = int(blob.generation or 0)
            if generation <= 0:
                continue
            blob.reload(timeout=5, retry=None)
            if blob.size != 0 or (blob.metadata or {}).get('wal_slot') != reservation:
                continue
            with storage.destructive_operation_gate(uid, kind='audio_conversation_deletion'):
                blob.delete(if_generation_match=generation, timeout=5, retry=None)
        except NotFound:
            pass
        except Exception as error:
            # A held slot must not starve later pages. Revisit on the next pass.
            logging.getLogger(__name__).warning('event=wal_empty_slot outcome=retry error=%s', type(error).__name__)
    return listing.next_page_token


def sweep_slots(store, now):
    from utils.other import storage

    for name in canonical_archive_buckets():
        key = slot_checkpoint(name)
        prior = store.run(lambda tx: tx.get('control', key))
        if not prior or prior['next_scan'] > now.timestamp():
            continue
        token = _page(storage._get_storage_client().bucket(name), prior.get('token'), now)

        def checkpoint(tx):
            if tx.get('control', key) == prior:
                tx.put('control', key, {'next_scan': now.timestamp() + (60 if token else 1800), 'token': token})

        store.run(checkpoint)
