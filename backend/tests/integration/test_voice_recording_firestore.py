"""Voice teaching on a live recording and its conversations, with loopback Firestore."""

import asyncio
from datetime import timedelta

from fastapi import BackgroundTasks
import numpy as np
import pytest

from database import conversation_batch_purge_jobs as purge, conversation_tombstones as tomb, conversations_v3
from database import speaker_learning_jobs as jobs
from database._client import get_firestore_client
from routers import conversations as api
from tests.integration.test_merge_own_audio_firestore import FIRST_ERASE_STEPS, world  # noqa: F401
from tests.unit import test_merge_own_audio as audio
from utils import (
    cloud_tasks,
    speaker_identification as people,
    speaker_learning_jobs as learning,
)
from utils.speaker_tag_prompts import service as owner

pytestmark = pytest.mark.integration


@pytest.fixture
def recording(world, monkeypatch):  # noqa: F811
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    monkeypatch.setattr(cloud_tasks, 'enqueue_listen_finalization_job', lambda *a, **kw: None)
    for name in FIRST_ERASE_STEPS:
        monkeypatch.setattr(name, lambda *a, **kw: None)
    monkeypatch.setattr(audio, 'RATE', 16000)
    world.v3('card', 'rec', 0, 40, 7)
    user = world.documents.parent
    user.set(
        dict(
            data_protection_level='enhanced',
            private_cloud_sync_enabled=True,
            save_other_voice_profiles=True,
            speaker_embedding=[1.0] * 256,
        )
    )
    user.collection('people').document('p').set(dict(id='p', name='Sam', created_at=audio.AT, updated_at=audio.AT))
    return world


def erase(w, cid='card'):
    ref = purge.erasure_job_ref(get_firestore_client(), w.uid, cid)
    return purge.run_erasure_job(
        ref.id, int(ref.get().to_dict().get('generation') or 0), erase=api.erase_accepted_conversation
    )


@pytest.mark.parametrize('target', ['owner', 'person', 'person_enroll_error'])
@pytest.mark.parametrize('phase', ['intact', 'partial', 'whole', 'accepted', 'verified', 'unreadable'])
def test_live_label_and_audio_delivery(recording, monkeypatch, target, phase):
    w = recording
    rec, card = w.rows['rec'], w.rows['card']
    files = rec.pop('audio_files')
    rec.update(status='in_progress', audio_files=[])
    mid = audio.AT + timedelta(seconds=20)
    if phase != 'whole':
        rec['claims'][0]['end'] = card['finished_at'] = mid
        rec['claims'].append(dict(conversation_id='next', start=mid, end=rec['finished_at']))
    lines = [
        dict(id=str(i), text=word * 60, start=i, end=i + 14, is_user=False, speaker='SPEAKER_01', speaker_id=1)
        for i, word in [(0, ' first'), (21, ' second')]
    ]
    for cid, row in w.rows.items():
        row.update(
            transcript_segments=lines if cid == 'rec' else lines[:1],
            private_cloud_sync_enabled=True,
            data_protection_level='enhanced',
            structured={},
            deleted=False,
            discarded=False,
        )
        w.documents.document(cid).set(conversations_v3.encode_row(w.uid, row, allow_offload=False))
    heard = []

    def accept():
        tomb.accept_deletion(w.uid, 'card', expected_exists=True, voice_samples_too=True)

    async def verify(wav, rate, text, **kwargs):
        heard.append(text.split()[0])
        if phase == 'verified':
            accept()
        if phase == 'unreadable':
            monkeypatch.setattr(people.conversations_db, 'get_conversation_raw_snapshot', unavailable)
        return text, True, 'ok'

    def embed(*args, **kwargs):
        heard.append('embedding')
        return np.array([[1.0, -1.0] * 128], dtype=np.float32)

    def unavailable(*args, **kwargs):
        raise RuntimeError('enrollment unavailable')

    monkeypatch.setenv('SPEAKER_AUTO_ENROLL_ENABLED', 'true')
    if target == 'person_enroll_error':
        monkeypatch.setattr(learning, 'enroll', unavailable)
    module = owner if target == 'owner' else people
    monkeypatch.setattr(module, 'verify_and_transcribe_sample', verify)
    monkeypatch.setattr(module, 'extract_embedding_from_bytes', embed)
    monkeypatch.setattr(people, 'upload_person_speech_sample_from_bytes', lambda *a: 'sample.wav')
    monkeypatch.setattr(people, 'delete_sample_from_storage', lambda *a: None)
    bg = BackgroundTasks()
    ids = ['0', '21'] if phase == 'partial' else ['0']
    request = api.BulkAssignSegmentsRequest(
        assign_type='is_user' if target == 'owner' else 'person_id',
        value='true' if target == 'owner' else 'p',
        segment_ids=ids,
    )
    api.assign_segments_bulk('rec', request, bg, w.uid)
    asyncio.run(bg())
    assert not heard
    job, state = jobs.claim_delivery_job(w.uid, 'rec', now=jobs._now() + timedelta(minutes=10))
    assert state == 'claimed'
    if phase in ('partial', 'whole', 'accepted'):
        if phase == 'whole':
            w.documents.document('rec').update({'status': 'completed'})
        accept()
        if phase != 'accepted':
            assert erase(w) == 'erased'
    w.documents.document('rec').update({'audio_files': files})
    outcome = asyncio.run(learning._execute_job(w.uid, 'rec', job))
    user = w.documents.parent

    def taught():
        if target == 'owner':
            return user.get().to_dict().get('owner_voice_confirmations')
        return user.collection('people').document('p').get().to_dict().get('speech_sample_source')

    if phase in ('intact', 'partial'):
        assert outcome == 'stored'
        assert heard == ['second' if phase == 'partial' else 'first', 'embedding']
        assert taught()
        if target == 'person':
            assert taught()['segment_ids'] == (['21'] if phase == 'partial' else ['0'])
            asyncio.run(learning._finish(w.uid, 'rec', job, outcome, task_delivery=True))
            settled = jobs.jobs_ref(user, 'rec').get().to_dict()['jobs'][job['job_id']]
            assert settled['last_outcome'] == 'stored'
    else:
        if phase == 'unreadable':
            assert outcome == 'error'
        assert heard == (['first'] if phase in ('verified', 'unreadable') else [])
        assert not taught()
