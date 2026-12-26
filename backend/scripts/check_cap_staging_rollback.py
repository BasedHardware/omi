# LIFECYCLE: permanent
"""Read-only veto for rollback to a sweep that ignores holds. Run only after draining writers."""

import os
import sys

from google.cloud import firestore, storage
from google.cloud.firestore_v1.base_query import FieldFilter

from database.operator_firestore import operator_firestore_database


def unfinished(rows):
    for field, op, value in (('staging_cleanup', '==', True), ('state', 'in', ['staging', 'sealing'])):
        if list(rows.where(filter=FieldFilter(field, op, value)).select([]).limit(1).stream(timeout=30)):
            return True
    return False


def check(db, bucket):
    rows = db.collection_group('stt_cap_holds')
    if unfinished(rows):
        return 'pending'
    # A fragment has no manifest of its own. A composition names the row and its claim digest.
    # Only exact published generations are exempt. Unknown names and old versions veto rollback.
    for blob in bucket.list_blobs(
        prefix='chunks/',
        match_glob='chunks/*/cap-held/*.opus.enc',
        versions=True,
        fields='items(name,generation),nextPageToken',
        timeout=30,
    ):
        _, uid, _, name = blob.name.split('/')
        identity = name.split('.')[0]
        doc = db.collection('users').document(uid).collection('stt_cap_holds').document(identity)
        row = doc.get(field_paths=['audio_path', 'audio_generation', 'state'], timeout=10).to_dict() or {}
        if (
            row.get('audio_path') != blob.name
            or int(row.get('audio_generation') or 0) != int(blob.generation)
            or row.get('state') not in {'held', 'retained', 'completed', 'batch_admitted'}
        ):
            return 'unmatched'
    return 'pending' if unfinished(rows) else 'clear'


def main():
    project = 'based-hardware'
    try:
        database = operator_firestore_database(project)
        if database != 'omi-uc1' or any(os.getenv(k) for k in ('FIRESTORE_EMULATOR_HOST', 'STORAGE_EMULATOR_HOST')):
            raise ValueError('wrong target')
        db = firestore.Client(project=project, database=database)
        bucket = storage.Client(project=project).bucket('omi-private-cloud-sync')
        result = check(db, bucket)
    except Exception:
        result = 'unknown'
    print(result)
    return 0 if result == 'clear' else 1


if __name__ == '__main__':
    sys.exit(main())
