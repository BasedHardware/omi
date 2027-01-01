"""Bound source checks for already released facts and tasks without reading whole transcripts on clean accounts."""

from google.cloud.firestore_v1.base_query import FieldFilter, Or


def flagged(uid, *, client):
    """A single matching row is enough to require individual disclosure checks."""
    filters = [
        FieldFilter(field, '==', True)
        for field in (
            'deleted',
            'is_deleted',
            'v3_owner_deleted',
            'v3_audio_erased',
            'v3_recording_text_erased',
            'v3_audio_purge_pending',
            'is_locked',
            'v3_derived',
            'processing_deferred',
        )
    ]
    coll = client.collection('users').document(uid).collection('conversations')
    return bool(list(coll.where(filter=Or(filters)).select([]).limit(1).stream(retry=None, timeout=2.0)))
