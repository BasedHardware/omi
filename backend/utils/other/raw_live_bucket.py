"""The bucket a raw-live receipt names.

Separate from ``raw_live_source`` because the GPU batch worker needs only this, and that module can
also publish receipts, which would pull the storage and task modules into the worker's process.
"""

from config.record_wal_storage import canonical_regional_bucket


def receipt_bucket(bucket, name):
    if bucket.name == name:
        return bucket
    if name and name == canonical_regional_bucket():
        return bucket.client.bucket(name)
    raise ValueError('raw-live receipt bucket is outside configured storage')
