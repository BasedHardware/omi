"""Read the exact held generation's storage protection. Never download or change audio."""

import hashlib
import os
import re
from urllib.parse import urlsplit

from google.cloud import storage

from utils.sync.stage import current_stage


def _reference(uid, segment, job, namespace, bucket):
    if (
        job.get('owner_id') != uid
        or job.get('segment_id') != segment
        or job.get('state') != 'allowance_held'
        or job.get('audio_erased_at') is not None
        or job.get('owner_cancelled')
    ):
        return None
    uri = urlsplit(str(job.get('audio_uri') or ''))
    owner = hashlib.sha256(uid.encode()).hexdigest()
    prefix = f'/batch-pipeline/{namespace}/owners/{owner}/audio/{segment}/'
    if (
        uri.scheme != 'gs'
        or uri.netloc != bucket
        or uri.query
        or not uri.path.startswith(prefix)
        or not re.fullmatch(r'[a-f0-9]{32}\.enc', uri.path[len(prefix) :])
        or not re.fullmatch(r'[1-9][0-9]{0,19}', uri.fragment)
    ):
        return None
    return uri.path[1:], int(uri.fragment)


def inspect(client, uid, segment):
    namespace = 'batch_pipeline_' + current_stage()
    bucket = os.environ.get('BUCKET_BATCH_PIPELINE')
    if not bucket:
        return {'state': 'bucket_unconfigured'}
    job = (
        client.collection(namespace + '_jobs')
        .document(segment)
        .get(
            field_paths=[
                'owner_id',
                'segment_id',
                'state',
                'audio_erased_at',
                'owner_cancelled',
                'audio_uri',
                'projection_binding.private_cloud_sync_enabled',
            ]
        )
        .to_dict()
        or {}
    )
    target = _reference(uid, segment, job, namespace, bucket)
    if not target:
        return {'state': 'no_matching_held_audio'}
    user = client.collection('users').document(uid).get(field_paths=['private_cloud_sync_enabled']).to_dict() or {}
    if (
        user.get('private_cloud_sync_enabled') is not True
        or (job.get('projection_binding') or {}).get('private_cloud_sync_enabled') is not True
    ):
        return {'state': 'sync_off_or_unconfirmed'}
    name, generation = target
    blob = storage.Client().bucket(bucket).get_blob(name, generation=generation, timeout=8, retry=None)
    if not blob or blob.generation != generation:
        return {'state': 'generation_unavailable'}
    return {
        'state': 'present',
        'temporary_hold': bool(blob.temporary_hold),
        'event_based_hold': bool(blob.event_based_hold),
        'created_at': blob.time_created.isoformat(),
    }
