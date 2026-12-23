"""Resolve a raw-live address using its recorded bucket and immutable generation."""

import time

from config.record_wal_storage import raw_live_regional_bucket
from config.refactor_modes import default_on, raw_live_receipt_recovery_enabled
from database import raw_live_routes
from utils.observability.fallback import record_fallback
from utils.other.audio_frame_table import io_timeout
from utils.other.gcs_read_reuse import REPLACEMENT_CALLS, WAVE1_EVENTS, avoided, discovery_fields
from utils.other.raw_live_bucket import receipt_bucket
from utils.other.raw_live_recovery import UploadPending, receipts_after_recovery

LIST_JOIN_FLAG_KEY = 'RAW_LIVE_REGIONAL_LIST_JOIN_ENABLED'
# One LIST only pays for itself when it replaces more metadata GETs than this.
LIST_JOIN_MIN_RECEIPTS = 12


class RegionalListing:
    """Current object metadata for paths that committed receipts already name.

    The listing is no proof that a pack is published, and a path it cannot
    answer for exactly is not missing: ``match`` returns None and the caller
    reads that object itself.
    """

    def __init__(self, change, bucket, prefix, receipts, field, *, deadline, timeout, limit):
        self._change, self._bucket, self._prefix = change, bucket, prefix
        self._receipts, self._field = receipts, field
        self._deadline, self._timeout, self._limit = deadline, timeout, limit
        self._rows = None

    def match(self, path, generation, sha256):
        if self._rows is None:
            self._rows = self._load()
        blob = self._rows.get(path)
        if (
            blob is None
            or str(blob.generation) != str(generation)
            or type(blob.metageneration) is not int
            or type(blob.size) is not int
            or not sha256
            or (blob.metadata or {}).get('sha256') != sha256
        ):
            WAVE1_EVENTS.labels(self._change, 'unmatched').inc()
            return None
        io_timeout(self._deadline, self._timeout)
        avoided(self._change, 'metadata')
        return blob

    def _load(self):
        rows = {}
        REPLACEMENT_CALLS.labels(self._change, 'list').inc()
        try:
            # Leave at least half of the caller's time for the per-object reads.
            budget = io_timeout(self._deadline, self._timeout) / 2
            stop = time.monotonic() + budget
            paths = {receipt[self._field] for receipt in self._receipts}
            listing = self._bucket.list_blobs(prefix=self._prefix, timeout=budget, retry=None, **discovery_fields())
            for index, blob in enumerate(listing):
                if index >= self._limit or time.monotonic() >= stop:
                    raise TimeoutError('regional raw-live listing budget exhausted')
                if blob.name in paths:
                    rows[blob.name] = blob
        except Exception as error:
            # The receipts are still the whole inventory. Read each object instead.
            record_fallback(
                component='audio_custody',
                from_mode=self._change,
                to_mode='object_get',
                reason='timeout' if isinstance(error, TimeoutError) else 'other',
                outcome='recovered',
            )
            return {}
        return rows


def regional_objects(bucket, uid, cid, *, deadline=None, timeout=10, limit=10000, recover=False):
    """Yield each committed pack with its receipt and the listing of its manifests, if one is worthwhile."""
    regional = raw_live_regional_bucket()
    if not regional:
        return
    target = receipt_bucket(bucket, regional)
    if recover and raw_live_receipt_recovery_enabled():
        receipts = receipts_after_recovery(target, uid, cid, deadline=deadline, timeout=timeout, limit=limit)
    else:
        receipts = raw_live_routes.committed_receipts(uid, cid, limit=limit + 1, timeout=io_timeout(deadline, timeout))
    media = manifests = None
    if len(receipts) > LIST_JOIN_MIN_RECEIPTS and default_on(LIST_JOIN_FLAG_KEY):
        bounds = {'deadline': deadline, 'timeout': timeout, 'limit': limit}
        media = RegionalListing('regional_media_list', target, f'raw-live/{uid}/{cid}/', receipts, 'path', **bounds)
        manifests = RegionalListing(
            'regional_manifest_list', target, f'audio-outbox/{uid}/{cid}/', receipts, 'manifest_path', **bounds
        )
    for index, receipt in enumerate(receipts):
        if index >= limit:
            raise TimeoutError('regional raw-live index budget exhausted')
        path = receipt['path']
        if receipt['bucket'] != regional or not path.startswith(f'raw-live/{uid}/{cid}/'):
            raise ValueError('regional raw-live inventory scope mismatch')
        generation = int(receipt['generation'])
        blob = media.match(path, generation, receipt['sha256']) if media is not None else None
        if blob is None:
            blob = target.blob(path, generation=generation)
            blob.reload(if_generation_match=generation, timeout=io_timeout(deadline, timeout), retry=None)
            if (blob.metadata or {}).get('sha256') != receipt['sha256']:
                raise ValueError('regional raw-live media digest mismatch')
        yield target, blob, receipt, manifests


def has_pending_packs(uid, cid, *, timeout=10):
    """A reservation without a receipt may hold stored audio that no listing shows, so nothing is proven empty."""
    if not raw_live_regional_bucket() or not raw_live_receipt_recovery_enabled():
        return False
    routes = raw_live_routes.committed_and_pending_routes(uid, cid, limit=100, timeout=timeout)
    return any(not route.get('receipt') for route in routes)


def regional_pack_paths(uid, cid, *, timeout=10, limit=10000):
    """Every regional pack reserved for this recording, stored or not."""
    if not raw_live_regional_bucket() or not raw_live_receipt_recovery_enabled():
        return set()
    routes = raw_live_routes.committed_and_pending_routes(uid, cid, limit=limit + 1, timeout=timeout)
    if len(routes) > limit:
        raise TimeoutError('regional raw-live index budget exhausted')
    return {route['path'] for route in routes}


def publish_pending_packs(bucket, uid, cid, *, require_uploaded=False, timeout=10, limit=10000):
    """Publish what a stopped writer left behind before the caller copies this recording.

    ``require_uploaded`` is for a caller that then deletes the originals: it also raises
    ``UploadPending`` while a reserved pack may still be uploading.
    """
    regional = raw_live_regional_bucket()
    if regional and raw_live_receipt_recovery_enabled():
        target = receipt_bucket(bucket, regional)
        try:
            receipts_after_recovery(target, uid, cid, deadline=None, timeout=timeout, limit=limit, require=True)
        except UploadPending:
            if require_uploaded:
                raise
