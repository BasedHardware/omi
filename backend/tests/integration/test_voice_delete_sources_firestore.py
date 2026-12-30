"""Conversation deletion across source forms and release boundaries on loopback Firestore."""

from contextlib import nullcontext
from datetime import timedelta

import pytest
from fastapi import BackgroundTasks, Request
from google.cloud import firestore

from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tomb, legal_holds, merged_sources, users
from routers import conversations as api
from tests.integration.test_merge_own_audio_firestore import world  # noqa: F401
from tests.integration.test_voice_recording_firestore import erase, recording  # noqa: F401
from tests.unit.test_merge_own_audio import AT
from services.users import data_export
from utils import speech_profile_deletion as voices
from utils.conversations.merge_conversations import hide_held_voice_samples

pytestmark = pytest.mark.integration


@pytest.fixture
def samples(recording, monkeypatch):
    w = recording
    w.ordinary('other', (100, 10, 1))
    w.seed()
    user = w.documents.parent
    person = user.collection('people').document('p')
    source = dict(conversation_id='rec', segment_ids=['line'])
    user.update(dict(owner_voice_confirmations=[dict(**source, embedding=[1.0, 0.0])], owner_voice_pooled_at=AT))
    person.update(dict(speech_sample_source=source, speech_samples=['sample.wav'], speaker_embedding=[1.0, 0.0]))
    removed = []
    monkeypatch.setattr(voices, 'delete_speech_profile_blob', removed.append)
    return w, user, person, removed


def accept(w, target='card', **options):
    tomb.accept_deletion(w.uid, target, expected_exists=True, voice_samples_too=True, **options)


@pytest.mark.parametrize('age', [None, 0, 365])
def test_tap_and_replay(samples, age, monkeypatch):
    w, user, person, removed = samples
    marker = user.collection(tomb.COLLECTION).document('card')
    if age is not None:
        marker.set(
            dict(
                erases_voice_samples=False,
                deleted_at=firestore.SERVER_TIMESTAMP if not age else AT - timedelta(days=age),
            )
        )
    monkeypatch.setattr(api, 'accepts_conversation_deletes', lambda: True)
    monkeypatch.setattr(api, '_same_account_delete_running', lambda *_: True)
    monkeypatch.setattr(api, 'record_product_event', lambda *a, **kw: None)
    request = Request({'type': 'http', 'headers': [(b'x-app-platform', b'ios')]})
    for _ in range(2):
        assert api.delete_conversation('card', BackgroundTasks(), True, request, w.uid).status_code == 204
    assert marker.get().get('erases_voice_samples')
    assert erase(w) == 'erased'
    assert person.get().get('name') == 'Sam'
    assert bool(users.get_person_speaker_embedding(w.uid, 'p')) == (age is not None)
    assert bool(users.get_user_speaker_embedding(w.uid)) == (age is not None)
    assert removed == ([] if age is not None else ['sample.wav'])


def test_previous_writer_and_current_runner(samples):
    w, user, person, removed = samples
    accept(w)
    user.collection(tomb.COLLECTION).document('card').update({'voice_sources': firestore.DELETE_FIELD})
    person.update({'speech_sample_source.conversation_id': 'card'})
    assert erase(w) == 'erased'
    assert user.get().get('owner_voice_confirmations')
    assert removed == ['sample.wav']


@pytest.mark.parametrize('shared', ['claim', 'listing', 'merge', 'hold', 'retry'])
def test_recording_custody(samples, shared, monkeypatch):
    w, user, person, removed = samples
    target = 'card'
    if shared == 'claim':
        w.documents.document('rec').update(
            {'claims': firestore.ArrayUnion([dict(conversation_id='other', start=AT, end=AT + timedelta(seconds=1))])}
        )
    if shared == 'listing':
        w.documents.document('other').update({'v3_recording_ids': ['rec']})
    if shared == 'merge':
        user.update({'owner_voice_confirmations': [dict(conversation_id='other', embedding=[1.0, 0.0])]})
        target = w.merge('card', 'other')
        assert user.get().get('owner_voice_confirmations') and not removed
    user.update({'speaker_embedding_base': [0.0, 1.0]})
    accept(w, target, legal_hold_deferred=shared == 'hold')
    if shared == 'hold':
        legal_holds.place_legal_hold(w.uid, issuer='admin')
        hide_held_voice_samples(w.uid, target)
        assert erase(w) == 'held'
        legal_holds.place_legal_hold(w.uid, issuer='admin', active=False)
        assert user.get().get('held_owner_voice_confirmations') and person.get().get('held_voice_samples')
        assert not removed
    if shared == 'retry':

        def busy(*a):
            raise tomb.SourcesUndecided()

        with monkeypatch.context() as mp:
            mp.setattr(merged_sources, 'listed_by_a_living', busy)
            assert erase(w) == 'superseded'
        assert not w.documents.document(target).get().exists and not removed
        accept(w, 'other')
        assert erase(w, 'other') == 'erased'
    assert erase(w, target) == 'erased'
    if shared in ('claim', 'listing'):
        assert not removed and user.get().get('owner_voice_confirmations')
        return
    assert removed == ['sample.wav'] and not person.get().to_dict().get('held_voice_samples')
    assert user.get().get('speaker_embedding') == [0.0, 1.0]
    assert not user.get().to_dict().get('held_owner_voice_confirmations')


@pytest.mark.parametrize('state', [{'status': 'in_progress'}, {'v3_pending': True}])
def test_open_recording_waits_for_its_claims(samples, state):
    w, user, person, removed = samples
    row = w.documents.document('rec')
    row.update(state)
    accept(w)
    assert erase(w) == 'superseded'
    assert user.get().get('owner_voice_confirmations') and not removed
    claim = dict(conversation_id='other', start=AT, end=AT + timedelta(seconds=1))
    row.update({'status': 'completed', 'v3_pending': False, 'claims': firestore.ArrayUnion([claim])})
    assert erase(w) == 'erased'
    assert user.get().get('owner_voice_confirmations') and person.get().get('speech_samples') and not removed


def test_export_leaves_out_held_entries(samples, monkeypatch):
    w, user, _, _ = samples
    monkeypatch.setattr(
        data_export,
        'get_user_profile',
        lambda uid: {'uid': uid, 'held_owner_voice_confirmations': [{'embedding': [1.0]}]},
    )
    export = data_export._iter_user_data_export_from_spool(w.uid, None)
    first = next(export) + next(export)
    assert w.uid in first and 'held_owner_voice_confirmations' not in first


@pytest.mark.parametrize("scope", list(tomb.DeleteScope))
@pytest.mark.parametrize("armed", [True, False])
def test_pending_voice_scope(samples, monkeypatch, scope, armed):
    check_pending_voice(samples, monkeypatch, scope, armed=armed)


def test_pending_voice_shared(samples, monkeypatch):
    check_pending_voice(samples, monkeypatch, tomb.DeleteScope.CONVERSATION, shared=True)


def test_pending_voice_without_scope(samples, monkeypatch):
    check_pending_voice(samples, monkeypatch, None, armed=False)


def check_pending_voice(samples, monkeypatch, scope, *, armed=True, shared=False):
    w, user, person, removed = samples
    rec = w.documents.document('rec')
    rec.update({'v3_pending': True})
    marker = user.collection(tomb.COLLECTION).document('card')
    expected = scope or tomb.DeleteScope.CONVERSATION
    full = expected is tomb.DeleteScope.EVERYTHING
    job = jobs.erasure_job_ref(voices.get_firestore_client(), w.uid, 'card', collection=expected.collection)
    cascade = jobs.erasure_job_ref(voices.get_firestore_client(), w.uid, 'card')
    calls = []
    monkeypatch.setattr(api, 'retraction_can_be_skipped', lambda *a, **kw: False)
    monkeypatch.setattr(api.MemoryService, 'retract_conversation_memories', lambda *a, **kw: calls.append('memories'))
    monkeypatch.setattr(
        api.MemoryService, 'retract_inactive_conversation_memories', lambda *a, **kw: calls.append('history')
    )
    monkeypatch.setattr(api.action_items_db, 'delete_action_items_for_conversation', lambda *a: calls.append('tasks'))

    with tomb.defer_batch_purges(w.uid) if armed else nullcontext():
        tomb.record_deletion(w.uid, 'card', expected_exists=True, voice_samples_too=True, owes=scope)
    if scope is None:
        marker.update({'voice_scope': firestore.DELETE_FIELD})
    assert job.get().exists == armed
    revision = job.get().get('audio_purge_revision') if full and armed else None
    api.delete_conversation_and_frame_evidence(w.uid, 'card')
    assert not w.documents.document('card').get().exists
    assert marker.get().get('voice_pending') == ['rec']
    if revision:
        assert not tomb.settle_audio_purge(w.uid, 'card', revision=revision, source_ids=[])
    assert not tomb.settle_partial_erasure(w.uid, 'card', scope=expected)
    assert job.get().exists and cascade.get().exists == full
    assert bool(job.get().to_dict().get('retract_memories')) == (expected is tomb.DeleteScope.WITH_MEMORIES)

    def retry():
        return jobs.run_erasure_job(
            job.id,
            int(job.get().to_dict().get('generation') or 0),
            erase=api.erase_accepted_conversation if full else api.erase_interrupted_delete,
            collection=expected.collection,
        )

    assert retry() == 'superseded'
    assert job.get().exists and not removed and marker.get().get('voice_pending') == ['rec']
    if shared:
        w.documents.document('other').update({'v3_recording_ids': ['rec']})
    rec.update({'v3_pending': False})
    assert retry() == 'erased'
    assert not job.get().exists and not cascade.get().exists and not marker.get().to_dict().get('voice_pending')
    assert removed == ([] if shared else ['sample.wav'])
    assert bool(person.get().to_dict().get('speech_samples')) == shared
    assert bool(user.get().to_dict().get('owner_voice_confirmations')) == shared
    assert ('tasks' in calls) == full
    assert ('memories' in calls) == (expected is not tomb.DeleteScope.CONVERSATION)
    assert ('history' in calls) == (expected is tomb.DeleteScope.WITH_MEMORIES)
