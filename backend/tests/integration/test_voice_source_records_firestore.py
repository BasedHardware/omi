"""Voice teaching follows the delete record of its source, on loopback Firestore."""

import asyncio
from datetime import timedelta

from fastapi import BackgroundTasks
from google.cloud import firestore
import numpy as np
import pytest

from database import conversation_tombstones as tomb, conversations as conversations_db, conversations_v3
from database import speaker_learning_jobs as jobs
from database.conversation_markers import ConversationMarkersUnavailable
from database.speaker_profile_authority import RECORDING_FIELDS, TEACHING_STATE_FIELDS
from routers import conversations as api
from tests.integration.test_merge_own_audio_firestore import world  # noqa: F401
from tests.integration.test_voice_recording_firestore import recording  # noqa: F401
from tests.unit import test_merge_own_audio as audio
from utils import speaker_identification as people, speaker_learning_jobs as learning
from utils.speaker_tag_prompts import service as owner

pytestmark = pytest.mark.integration
WORDS = {0: ' first', 21: ' second'}


def lines(starts):
    return [
        dict(id=str(i), text=WORDS[i] * 60, start=i, end=i + 14, is_user=False, speaker='SPEAKER_01', speaker_id=1)
        for i in starts
    ]


def save(w, cid, starts, **extra):
    row = w.rows[cid]
    row.update(
        transcript_segments=lines(starts),
        private_cloud_sync_enabled=True,
        data_protection_level='enhanced',
        structured={},
        deleted=False,
        discarded=False,
        **extra,
    )
    w.documents.document(cid).set(conversations_v3.encode_row(w.uid, row, allow_offload=False))


def without_state(w, cid):
    """Leave none of the fields that the source checks read."""
    fields = (*TEACHING_STATE_FIELDS, *RECORDING_FIELDS)
    w.documents.document(cid).update({field: firestore.DELETE_FIELD for field in fields})
    assert conversations_db.get_conversation_raw_snapshot(w.uid, cid, field_paths=list(fields)) == {}


class Models:
    def __init__(self, monkeypatch, target):
        self.heard = []
        self.on_verify = self.on_embed = self.on_store = lambda: None
        module = owner if target == 'owner' else people

        async def verify(wav, rate, text, **kwargs):
            self.heard.append(text.split()[0])
            self.on_verify()
            return text, True, 'ok'

        def embed(*args, **kwargs):
            self.heard.append('embedding')
            self.on_embed()
            return np.array([[1.0, -1.0] * 128], dtype=np.float32)

        def no_vectors(*args, **kwargs):
            raise RuntimeError('enrollment unavailable')

        monkeypatch.setattr(learning, 'enroll', no_vectors)
        monkeypatch.setattr(module, 'verify_and_transcribe_sample', verify)
        monkeypatch.setattr(module, 'extract_embedding_from_bytes', embed)
        monkeypatch.setattr(people, 'upload_person_speech_sample_from_bytes', lambda *a: 'sample.wav')
        monkeypatch.setattr(people, 'delete_sample_from_storage', lambda *a: None)


def label(w, cid, target, ids):
    """Label while the audio is still on its way, so the durable job waits."""
    bg = BackgroundTasks()
    request = api.BulkAssignSegmentsRequest(
        assign_type='is_user' if target == 'owner' else 'person_id',
        value='true' if target == 'owner' else 'p',
        segment_ids=ids,
    )
    api.assign_segments_bulk(cid, request, bg, w.uid)
    asyncio.run(bg())


def claim(w, cid, minutes=10):
    return jobs.claim_delivery_job(w.uid, cid, now=jobs._now() + timedelta(minutes=minutes))


def taught(w, target):
    user = w.documents.parent
    if target == 'owner':
        return user.get().to_dict().get('owner_voice_confirmations')
    return user.collection('people').document('p').get().to_dict().get('speech_sample_source')


@pytest.mark.parametrize('target', ['owner', 'person'])
@pytest.mark.parametrize('when', ['never', 'before', 'verify', 'embed'])
def test_ordinary_conversation_with_a_delete_record(recording, monkeypatch, target, when):
    w = recording
    w.ordinary('plain', (0, 40, 7))
    files = w.rows['plain'].pop('audio_files')
    save(w, 'plain', [0], audio_files=[])
    models = Models(monkeypatch, target)
    label(w, 'plain', target, ['0'])
    job, state = claim(w, 'plain')
    assert state == 'claimed' and not models.heard
    w.documents.document('plain').update({'audio_files': files})

    def delete():
        # Record the source decision.
        tomb.record_deletion(w.uid, 'plain', expected_exists=True, voice_samples_too=True)
        assert w.documents.document('plain').get().exists

    if when == 'before':
        delete()
    elif when == 'verify':
        models.on_verify = delete
    elif when == 'embed':
        models.on_embed = delete
    asyncio.run(learning._execute_job(w.uid, 'plain', job))
    expected = {'never': ['first', 'embedding'], 'before': [], 'verify': ['first'], 'embed': ['first', 'embedding']}
    assert models.heard == expected[when]
    assert bool(taught(w, target)) is (when == 'never')


@pytest.mark.parametrize('target', ['owner', 'person'])
@pytest.mark.parametrize('field', [None, 'discarded', 'is_locked'])
def test_source_state_is_checked_before_each_request(recording, monkeypatch, target, field):
    w = recording
    w.ordinary('plain', (0, 40, 7))
    files = w.rows['plain'].pop('audio_files')
    save(w, 'plain', [0], audio_files=[])
    models = Models(monkeypatch, target)
    label(w, 'plain', target, ['0'])
    job, _ = claim(w, 'plain')
    w.documents.document('plain').update({'audio_files': files})
    if field:
        models.on_verify = lambda: w.documents.document('plain').update({field: True})
    asyncio.run(learning._execute_job(w.uid, 'plain', job))
    assert models.heard == (['first'] if field else ['first', 'embedding'])
    assert bool(taught(w, target)) is (field is None)


@pytest.mark.parametrize('target', ['owner', 'person'])
@pytest.mark.parametrize('cid', ['plain', 'rec'])
@pytest.mark.parametrize('missing', [False, True])
def test_a_row_without_state_fields_teaches_and_a_missing_row_does_not(recording, monkeypatch, target, cid, missing):
    w = recording
    w.ordinary('plain', (0, 40, 7))
    files = w.rows[cid].pop('audio_files')
    save(w, cid, [0], audio_files=[], status='in_progress' if cid == 'rec' else 'completed')
    models = Models(monkeypatch, target)
    label(w, cid, target, ['0'])
    job, state = claim(w, cid)
    assert state == 'claimed'
    w.documents.document(cid).update({'audio_files': files})
    without_state(w, cid)
    if missing:
        models.on_verify = w.documents.document(cid).delete
    asyncio.run(learning._execute_job(w.uid, cid, job))
    assert models.heard == (['first'] if missing else ['first', 'embedding'])
    assert bool(taught(w, target)) is not missing


@pytest.mark.parametrize('cid', ['plain', 'rec'])
@pytest.mark.parametrize('missing', [False, True])
def test_tag_prompt_check_of_a_row_without_state_fields(recording, monkeypatch, cid, missing):
    w = recording
    w.ordinary('plain', (0, 40, 7))
    save(w, cid, [0], audio_files=w.rows[cid]['audio_files'])
    without_state(w, cid)
    models = Models(monkeypatch, 'owner')
    row = conversations_db.get_conversation(w.uid, cid)
    if missing:
        w.documents.document(cid).delete()
    text = owner.clip_expected_text(row, 1, 9)
    if missing and cid == 'rec':
        with pytest.raises(ConversationMarkersUnavailable):  # a recording's check is repeated later
            owner.verified_clip_pcm(w.uid, row, 1, 9, text)
    else:
        owner.verified_clip_pcm(w.uid, row, 1, 9, text)
    assert bool(models.heard) is not missing


@pytest.mark.parametrize('target', ['owner', 'person'])
def test_card_of_a_full_recording(recording, monkeypatch, target):
    """Use the recording fixture at its size limit."""
    w = recording
    files = w.rows['rec'].pop('audio_files')
    save(w, 'rec', [0], audio_files=[], status='in_progress')
    save(w, 'card', [0])
    models = Models(monkeypatch, target)
    label(w, 'rec', target, ['0'])
    job, state = claim(w, 'rec')
    assert state == 'claimed'
    plan = tomb._plan_recordings
    monkeypatch.setattr(tomb, '_plan_recordings', lambda *a, **kw: [])
    tomb.accept_deletion(w.uid, 'card', expected_exists=True, voice_samples_too=True)
    monkeypatch.setattr(tomb, '_plan_recordings', plan)
    w.documents.document('rec').update({'audio_files': files})
    asyncio.run(learning._execute_job(w.uid, 'rec', job))
    assert models.heard == [] and not taught(w, target)


@pytest.mark.parametrize('target', ['owner', 'person'])
def test_unrelated_cut_during_the_job_retries_and_teaches(recording, monkeypatch, target):
    w = recording
    mid = audio.AT + timedelta(seconds=20)
    rec = w.rows['rec']
    rec['claims'][0]['end'] = w.rows['card']['finished_at'] = mid
    rec['claims'].append(dict(conversation_id='next', start=mid, end=rec['finished_at']))
    files = rec.pop('audio_files')
    save(w, 'rec', [0, 21], audio_files=[], status='in_progress')
    save(w, 'card', [0])
    models = Models(monkeypatch, target)
    label(w, 'rec', target, ['21'])
    w.documents.document('rec').update({'audio_files': files})
    models.on_verify = lambda: tomb.accept_deletion(w.uid, 'card', expected_exists=True, voice_samples_too=True)
    outcomes = []
    for turn in range(3):
        job, state = claim(w, 'rec', minutes=10 * (turn + 1))
        if job is None:
            break
        outcome = asyncio.run(learning._execute_job(w.uid, 'rec', job))
        outcomes.append(outcome)
        jobs.finish_job(w.uid, 'rec', job['job_id'], job['lease_token'], outcome)
        models.on_verify = lambda: None
    assert outcomes == ['error', 'stored'] and taught(w, target)


@pytest.mark.parametrize('target', ['owner', 'person'])
def test_mixed_label_still_teaches_the_living_part(recording, monkeypatch, target):
    w = recording
    mid = audio.AT + timedelta(seconds=20)
    rec = w.rows['rec']
    rec['claims'][0]['end'] = w.rows['card']['finished_at'] = mid
    rec['claims'].append(dict(conversation_id='next', start=mid, end=rec['finished_at']))
    files = rec.pop('audio_files')
    save(w, 'rec', [0, 21], audio_files=[], status='in_progress')
    save(w, 'card', [0])
    models = Models(monkeypatch, target)
    label(w, 'rec', target, ['0', '21'])
    tomb.accept_deletion(w.uid, 'card', expected_exists=True, voice_samples_too=True)
    w.documents.document('rec').update({'audio_files': files})
    job, state = claim(w, 'rec')
    assert job, state
    asyncio.run(learning._execute_job(w.uid, 'rec', job))
    assert models.heard == ['second', 'embedding'] and taught(w, target)


@pytest.mark.parametrize('when', ['never', 'before'])
def test_tag_prompt_check_of_a_deleted_conversation(recording, monkeypatch, when):
    w = recording
    w.ordinary('plain', (0, 40, 7))
    save(w, 'plain', [0], audio_files=w.rows['plain']['audio_files'])
    models = Models(monkeypatch, 'owner')
    row = conversations_db.get_conversation(w.uid, 'plain')
    if when == 'before':
        tomb.record_deletion(w.uid, 'plain', expected_exists=True, voice_samples_too=True)
    text = owner.clip_expected_text(row, 1, 9)
    pcm = owner.verified_clip_pcm(w.uid, row, 1, 9, text)
    assert bool(models.heard) is (when == 'never')


@pytest.mark.parametrize('field', [None, 'discarded', 'is_locked'])
def test_tag_prompt_check_reads_the_current_state(recording, monkeypatch, field):
    w = recording
    w.ordinary('plain', (0, 40, 7))
    save(w, 'plain', [0], audio_files=w.rows['plain']['audio_files'])
    models = Models(monkeypatch, 'owner')
    row = conversations_db.get_conversation(w.uid, 'plain')
    if field:
        w.documents.document('plain').update({field: True})
    owner.verified_clip_pcm(w.uid, row, 1, 9, owner.clip_expected_text(row, 1, 9))
    assert bool(models.heard) is (field is None)


@pytest.mark.parametrize('target', ['owner', 'person'])
def test_a_merge_marker_is_not_a_delete(recording, monkeypatch, target):
    w = recording
    w.ordinary('plain', (0, 40, 7))
    files = w.rows['plain'].pop('audio_files')
    save(w, 'plain', [0], audio_files=[])
    models = Models(monkeypatch, target)
    label(w, 'plain', target, ['0'])
    job, _ = claim(w, 'plain')
    w.documents.document('plain').update({'audio_files': files})
    w.documents.parent.collection('deleted_conversations').document('plain').set({'kept_by_merge': True})
    asyncio.run(learning._execute_job(w.uid, 'plain', job))
    assert models.heard == ['first', 'embedding']


@pytest.mark.parametrize('target', ['owner', 'person'])
def test_publication_uses_current_source(recording, monkeypatch, target):
    from database import users, voice_profiles

    w = recording
    w.ordinary('plain', (0, 40, 7))
    files = w.rows['plain'].pop('audio_files')
    save(w, 'plain', [0], audio_files=[])
    models = Models(monkeypatch, target)
    label(w, 'plain', target, ['0'])
    job, _ = claim(w, 'plain')
    w.documents.document('plain').update({'audio_files': files})
    module, name = (
        (voice_profiles, 'add_owner_voice_confirmation')
        if target == 'owner'
        else (users, 'replace_person_speech_profile')
    )
    store = getattr(module, name)

    def late(*args, **kwargs):
        tomb.record_deletion(w.uid, 'plain', expected_exists=True, voice_samples_too=True)
        return store(*args, **kwargs)

    monkeypatch.setattr(module, name, late)
    asyncio.run(learning._execute_job(w.uid, 'plain', job))
    assert models.heard == ['first', 'embedding'] and not taught(w, target)


@pytest.mark.parametrize('target', ['owner', 'person'])
@pytest.mark.parametrize('change', ['marker', 'claims', 'cut', 'shrink', 'split', 'move', 'grow'])
@pytest.mark.parametrize('phase', ['verify', 'store'])
def test_publication_uses_current_recording(recording, monkeypatch, target, change, phase):
    w = recording
    files = w.rows['rec'].pop('audio_files')
    if change == 'move':
        first = w.rows['rec']['claims'][0]
        boundary = audio.AT + timedelta(seconds=20)
        w.rows['rec']['claims'].append(dict(conversation_id='next', start=boundary, end=first['end']))
        first['end'] = boundary
    save(w, 'rec', [0], audio_files=[], status='in_progress')
    save(w, 'card', [0])
    models = Models(monkeypatch, target)
    label(w, 'rec', target, ['0'])
    job, state = claim(w, 'rec')
    assert state == 'claimed'
    ref = w.documents.document('rec')
    ref.update({'audio_files': files})
    module, name = (
        (owner.voice_profiles_db, 'add_owner_voice_confirmation')
        if target == 'owner'
        else (people.users_db, 'replace_person_speech_profile')
    )
    store = getattr(module, name)
    retired = []
    monkeypatch.setattr(people, 'delete_sample_from_storage', retired.append)

    def update_recording():
        if change == 'marker':
            monkeypatch.setattr(tomb, '_plan_recordings', lambda *a, **kw: [])
            tomb.accept_deletion(w.uid, 'card', expected_exists=True, voice_samples_too=False)
        elif change == 'claims':
            ref.update({'claims': []})
        elif change == 'cut':
            span = dict(
                conversation_id='other', start=audio.AT + timedelta(seconds=22), end=audio.AT + timedelta(seconds=23)
            )
            ref.update({'deleted_spans': [span]})
        else:
            claims = ref.get().to_dict()['claims']
            boundary = audio.AT + timedelta(seconds=5)
            if change == 'grow':
                claims[-1]['end'] += timedelta(seconds=5)
            else:
                if change == 'split':
                    claims.append({**claims[0], 'start': boundary + timedelta(seconds=10)})
                if change == 'move':
                    claims[1]['start'] = boundary
                claims[0]['end'] = boundary
            ref.update({'claims': claims})

    def publish(*args, **kwargs):
        if phase == 'store':
            update_recording()
        return store(*args, **kwargs)

    if phase == 'verify':
        models.on_verify = update_recording
    monkeypatch.setattr(module, name, publish)
    outcome = asyncio.run(learning._execute_job(w.uid, 'rec', job))
    if change == 'grow':
        assert outcome == 'stored' and taught(w, target)
        assert models.heard == ['first', 'embedding'] and not retired
        return
    assert not taught(w, target)
    assert models.heard == (['first'] if phase == 'verify' else ['first', 'embedding'])
    if change != 'marker':
        assert outcome == 'error'
    assert retired == (['sample.wav'] if target == 'person' and phase == 'store' else [])
