"""Resolve a raw-live address using its recorded bucket and immutable generation."""

from config.record_wal_storage import canonical_regional_bucket, raw_live_regional_bucket
from config.refactor_modes import raw_live_receipt_recovery_enabled
from database import raw_live_routes
from utils.other.audio_frame_table import io_timeout
from utils.other.raw_live_recovery import receipts_after_recovery


def receipt_bucket(bucket, name):
    if bucket.name == name:
        return bucket
    if name and name == canonical_regional_bucket():
        return bucket.client.bucket(name)
    raise ValueError('raw-live receipt bucket is outside configured storage')


def regional_objects(bucket, uid, cid, *, deadline=None, timeout=10, limit=10000, recover=False):
    regional = raw_live_regional_bucket()
    if not regional:
        return
    target = receipt_bucket(bucket, regional)
    if recover and raw_live_receipt_recovery_enabled():
        receipts = receipts_after_recovery(target, uid, cid, deadline=deadline, timeout=timeout, limit=limit)
    else:
        receipts = raw_live_routes.committed_receipts(uid, cid, limit=limit + 1, timeout=io_timeout(deadline, timeout))
    for index, receipt in enumerate(receipts):
        if index >= limit:
            raise TimeoutError('regional raw-live index budget exhausted')
        path = receipt['path']
        if receipt['bucket'] != regional or not path.startswith(f'raw-live/{uid}/{cid}/'):
            raise ValueError('regional raw-live inventory scope mismatch')
        generation = int(receipt['generation'])
        blob = target.blob(path, generation=generation)
        blob.reload(if_generation_match=generation, timeout=io_timeout(deadline, timeout), retry=None)
        if (blob.metadata or {}).get('sha256') != receipt['sha256']:
            raise ValueError('regional raw-live media digest mismatch')
        yield target, blob, receipt
