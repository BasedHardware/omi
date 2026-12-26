"""Exercise live custody, range repair, transcript coverage and lost HTTP ACK on one real stack."""

import hashlib
import json
import os
import subprocess
import sys
import uuid

from . import batch
from .run import _auth_headers, _fresh_pcm_filename, _seed_capture_conversation


def _name_inside_one_hour(name, seconds=60):
    """Return the recording name and start time, moved so the recording stays in one clock hour.

    Capture packs and receipt queries are per clock hour, and this case is one
    60-second recording read back with one hour key. A start in the last minute
    of an hour split the first pack: on 2026-12-10 a start at 21:59:57Z produced
    receipts of 48000, 240000, 240000 and 192000 samples instead of three of
    240000. Such a run starts a minute earlier; an older start is always valid.
    """
    stem, stamp = name.rsplit('_', 1)
    timestamp = int(stamp.split('.')[0])
    if timestamp % 3600 > 3600 - seconds:
        timestamp -= seconds
    return f'{stem}_{timestamp}.bin', timestamp


def run(stack):
    uid = stack.scenario_uid('shared-receipt')
    stack.seed_user(uid)
    stack.firestore.collection('users').document(uid).update(
        {
            'private_cloud_sync_enabled': True,
            'transcription_preferences.single_language_mode': True,
        }
    )
    stack.set_words(uid, 'words', 0)
    cid, root = uuid.uuid4().hex, str(uuid.uuid4())
    _seed_capture_conversation(stack, uid, cid)
    name, timestamp = _name_inside_one_hour(_fresh_pcm_filename())
    original = batch._framed(batch._speech_pcm(1) * 15)
    file = stack.state_dir / 'shared-receipt-fixture.bin'
    file.write_bytes(original)
    device = 'ios_' + batch.DEVICE_HASH
    subprocess.run(
        [
            sys.executable,
            '-m',
            'testing.sync_cloud_tasks_stack.shared_receipt_fixture',
            uid,
            cid,
            root,
            str(timestamp),
            str(file),
            device,
        ],
        check=True,
        env={**stack.env, 'OMI_SYNC_STACK_ROLE': 'admission'},
    )
    q = dict(conversation=cid, root=root, hour=timestamp // 3600, epoch=0, first=0, count=600)
    auth = _auth_headers(uid)
    url = stack.admission_url

    def ranges(query):
        r = stack.http.post(url + '/v2/capture-receipts', headers=auth, json=query)
        r.raise_for_status()
        return sorted(r.json()['ranges'])

    assert ranges(q) == [[0, 150], [150, 300], [300, 450]]
    assert ranges({**q, 'epoch': 1}) == []
    header = dict(
        name=name,
        capture_root=root,
        clock_epoch=0,
        source_frame_start=0,
        frame_count=600,
        rate_hz=16000,
        codec='pcm16',
        channel='mono',
    )
    headers = {
        **auth,
        'X-App-Platform': 'ios',
        'X-Device-Id-Hash': batch.DEVICE_HASH,
        'X-Omi-Capture-Evidence': json.dumps({'version': 1, 'files': [header]}),
    }
    descriptor = {**q, 'name': name, 'sha256': hashlib.sha256(original).hexdigest()}
    sparse = bytes(450 * 4) + original[450 * 3204 :]

    def post(path, data, extra=None):
        return stack.http.post(
            url + path,
            headers={**headers, **(extra or {})},
            params={'conversation_id': cid},
            files=[('files', (name, data, 'application/octet-stream'))],
            timeout=60,
        )

    def borrow(d):
        return post('/v2/capture-receipts/upload', sparse, {'X-Omi-Shared-Receipt': json.dumps(d)})

    miss = borrow({**descriptor, 'sha256': '0' * 64})
    assert miss.status_code == 409 and miss.headers['x-omi-shared-receipt'] == 'miss'
    accepted = borrow(descriptor)
    assert accepted.status_code == 202, accepted.text
    job = accepted.json()['job_id']
    again = post('/v2/sync-local-files', original)
    assert again.status_code == 202 and again.json()['job_id'] == job
    upload = batch.Upload(uid, job, cid, '', 60.0)
    intake = stack.doc('intakes', job)
    upload.segment_ids, upload.content_id = intake['segment_ids'], intake['content_id']
    batch._drive_to_status(stack, upload, 'completed')
    observed = [
        event
        for event in stack.evidence_events('providers')
        if event.get('event') == 'words_started' and set(event['segment_ids']).intersection(upload.segment_ids)
    ]
    assert len(observed) == 1 and observed[0]['input_samples'] == 15 * 16000, observed
