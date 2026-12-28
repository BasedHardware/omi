"""Every deletion record says what the delete covers, in the commit that writes it; loopback only."""

from unittest.mock import Mock

from fastapi import BackgroundTasks, Request
from google.cloud import firestore
from google.cloud.firestore_v1 import DocumentReference
import pytest

from database import conversation_tombstones as tomb, legal_holds, merged_sources
from database.conversation_batch_purge_jobs import erasure_job_ref
from routers import conversations as api, developer
from tests.integration.test_merge_own_audio_firestore import world  # noqa: F401
from tests.integration.test_voice_delete_sources_firestore import samples  # noqa: F401
from tests.integration.test_voice_recording_firestore import erase, recording  # noqa: F401
from utils.other import lake_wipe

pytestmark = pytest.mark.integration


@pytest.fixture
def account(samples, monkeypatch):  # noqa: F811
    w, user, *_ = samples
    monkeypatch.setattr(api, 'record_product_event', Mock())
    monkeypatch.setattr(api, 'retraction_can_be_skipped', lambda *a, **k: True)
    monkeypatch.setattr('utils.memory.retraction_scope.retraction_can_be_skipped', lambda *a, **k: True)
    monkeypatch.setattr('utils.memory.memory_service.MemoryService', Mock())
    monkeypatch.setattr(developer, 'authorize_memory_external_default_memory_write', lambda *a, **k: Mock(allowed=True))
    return w, lambda cid='card': user.collection(tomb.COLLECTION).document(cid).get().to_dict().get('delete_scope')


def app_delete(w, cascade, platform=b'ios'):
    request = Request({'type': 'http', 'headers': [(b'x-app-platform', platform)]})
    assert api.delete_conversation('card', BackgroundTasks(), cascade, request, w.uid).status_code == 204


@pytest.mark.parametrize('platform', [b'ios', b'windows'])
@pytest.mark.parametrize(('cascade', 'scope'), [(True, 'everything'), (False, 'conversation')])
def test_app_delete(account, platform, cascade, scope):
    w, said = account
    app_delete(w, cascade, platform)
    assert said() == scope


def test_accepted_app_delete_and_its_runner(account, monkeypatch):
    w, said = account
    monkeypatch.setattr(api, 'accepts_conversation_deletes', lambda: True)
    monkeypatch.setattr(api, '_same_account_delete_running', lambda *_: True)
    app_delete(w, True)
    assert said() == 'everything'
    w.documents.parent.collection(tomb.COLLECTION).document('card').update({'delete_scope': firestore.DELETE_FIELD})
    assert erase(w) == 'erased'
    assert said() == 'everything'


@pytest.mark.parametrize(('cascade', 'scope'), [(True, 'everything'), (False, 'conversation')])
def test_delete_under_a_hold(account, cascade, scope):
    w, said = account
    legal_holds.place_legal_hold(w.uid, issuer='admin')
    app_delete(w, cascade)
    assert said() == scope
    legal_holds.place_legal_hold(w.uid, issuer='admin', active=False)


@pytest.mark.parametrize(('cascade', 'scope'), [(True, 'with_memories'), (False, 'conversation')])
def test_developer_delete(account, cascade, scope):
    w, said = account
    key = developer.ApiKeyAuth(w.uid, ['conversations:write', 'memories:write'], app_id='app', key_id='key')
    assert developer.delete_conversation_endpoint('card', cascade=cascade, uid=key) == {'success': True}
    assert said() == scope


@pytest.mark.parametrize(('cascade', 'scope'), [(True, 'everything'), (False, 'conversation')])
def test_merge_and_then_delete_of_the_merged_conversation(account, cascade, scope):
    w, said = account
    first = w.merge('card', 'other')
    w.documents.document(first).update({'sync_merged_from': ['early']})
    w.documents.document('early').set({'id': 'early', 'deleted': True, 'sync_merged_into': first})
    w.documents.document('later').set({**w.documents.document(first).get().to_dict(), 'id': 'later'})
    w.documents.document('later').update({'sync_merged_from': [], 'merge_job_id': firestore.DELETE_FIELD})
    last = w.merge(first, 'later')
    assert said('early') == 'not_by_person'
    w.documents.document(last).update({'sync_merged_from': ['one']})
    w.documents.document('one').set({'id': 'one', 'deleted': True, 'sync_merged_into': last})
    request = Request({'type': 'http', 'headers': [(b'x-app-platform', b'ios')]})
    assert api.delete_conversation(last, BackgroundTasks(), cascade, request, w.uid).status_code == 204
    assert (said(last), said('one')) == (scope, scope)


@pytest.mark.parametrize('first', [None, 'not_by_person', 'conversation', 'with_memories', 'everything'])
@pytest.mark.parametrize('parent', [None, 'conversation', 'with_memories', 'everything'])
def test_a_source_says_what_its_delete_says_and_never_less(account, first, parent):
    w, said = account
    order = [None, 'not_by_person', 'conversation', 'with_memories', 'everything']
    marks = w.documents.parent.collection(tomb.COLLECTION)
    marks.document('card').set({'conversation_id': 'card', **({'delete_scope': parent} if parent else {})})
    assert merged_sources.claim(w.uid, 'card', ['new']) == ['new']
    assert said('new') == parent
    for with_it in ({}, {'erased_with': 'card'}):
        marks.document('old').set({'conversation_id': 'old', **with_it, **({'delete_scope': first} if first else {})})
        assert merged_sources.claim(w.uid, 'card', ['old']) == ['old']
        unknown = first is None and parent != 'everything'
        assert said('old') == (None if unknown else max(first, parent, key=order.index))


@pytest.mark.parametrize('markers', [('conversation', None), ('conversation', 'everything'), ('with_memories',)])
def test_an_upload_hidden_later_says_what_its_delete_said(account, markers):
    w, said = account
    marks = w.documents.parent.collection(tomb.COLLECTION)
    for number, scope in enumerate(markers):
        marks.document(f'm{number}').set({'conversation_id': 'x', **({'delete_scope': scope} if scope else {})})
    follows = [f'm{number}' for number in range(len(markers))]
    tomb.accept_deletion(w.uid, 'card', legal_hold_deferred=True, arm_erasure=False, follows=[*follows, 'absent'])
    assert said() == (None if None in markers else markers[-1])


NARROW = ('not_by_person', 'conversation', 'with_memories')


@pytest.mark.parametrize(
    ('recorded', 'owed', 'scope', 'reads'),
    [
        *((narrow, 'everything', 'everything', 2) for narrow in (None, *NARROW)),
        *((narrow, 'with_memories', 'with_memories', 3) for narrow in (None, *NARROW[:2])),
        *((narrow, 'conversation', 'conversation', 3) for narrow in (None, *NARROW[:2])),
        ('with_memories', 'conversation', 'with_memories', 2),
        ('everything', 'conversation', 'everything', 1),
        ('everything', None, 'everything', 1),
        ('with_memories', None, 'with_memories', 2),
        ('conversation', None, 'conversation', 3),
        ('not_by_person', None, None, 3),
        (None, None, None, 3),
    ],
)
def test_the_wider_of_the_record_and_the_erasure_it_owes(account, monkeypatch, recorded, owed, scope, reads):
    w, _ = account
    user = w.documents.parent
    user.collection(tomb.COLLECTION).document('card').set({'delete_scope': recorded} if recorded else {})
    if owed:
        job = erasure_job_ref(user._client, w.uid, 'card', collection=tomb.DeleteScope(owed).collection)
        job.set({'retract_memories': True} if owed == 'with_memories' else {})
    read, seen = DocumentReference.get, []
    monkeypatch.setattr(DocumentReference, 'get', lambda ref, *a, **k: seen.append(ref.path) or read(ref, *a, **k))
    found = tomb.owner_scope(w.uid, 'card', firestore_client=user._client)
    assert (found.value if found else None, len(seen)) == (scope, reads)


def test_a_mark_that_no_person_asked_for(account):
    w, said = account
    lake_wipe._fence_conversation_uploads(w.uid, 'fenced')
    assert said('fenced') == 'not_by_person'
