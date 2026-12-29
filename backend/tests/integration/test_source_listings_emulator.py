"""Ask the same question about listings for every source, through both delete routes."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable
import pytest

from database import _client, conversation_merge_jobs, legal_holds, merged_sources
from database import session_audio_purge_jobs as jobs
from routers import developer
from tests.integration.test_conversation_batch_purge_emulator import plane, route  # noqa: F401
from tests.integration.test_session_audio_purge_emulator import (
    _due,
    _listing,
    _pass,
    _row,
    _store,
    bucket,
    merge,
    sent,
)
from tests.support.purge_dispatch import purge_tasks  # noqa: F401
from utils.other import storage
from utils.sync.assignment import _donor_redirect_patch

pytestmark = pytest.mark.integration


@pytest.fixture(params=['/v1/conversations/', '/v1/dev/user/conversations/'])
def remove(request, plane, route, bucket, merge, sent, monkeypatch):
    monkeypatch.setattr(_client, 'db', plane.client)
    monkeypatch.setattr('utils.cloud_tasks.is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setattr(route.routes, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio)
    monkeypatch.setattr(storage, 'delete_owner_prompt_embedding_cache', MagicMock())
    monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
    monkeypatch.setattr(developer.vector_db, 'delete_vector', MagicMock())
    monkeypatch.setattr(developer.vector_db, 'delete_transcript_chunk_vectors', MagicMock())
    route.app.include_router(developer.router)
    route.app.dependency_overrides[developer.get_auth_for_conversation_delete] = lambda: SimpleNamespace(uid=plane.uid)
    donor = {'id': 'source', 'status': 'completed', 'transcript_segments': [{'text': 'synthetic'}]}
    _row(plane, 'source').set({**donor, **_donor_redirect_patch(donor, 'owner')})
    _row(plane, 'owner').set({'id': 'owner', 'status': 'completed', 'sync_merged_from': ['source']})
    with TestClient(route.app) as client:
        yield lambda cid: client.delete(request.param + cid)


def _mark(plane):
    return plane.client.document(f'users/{plane.uid}/deleted_conversations/source').get().to_dict()


@pytest.mark.parametrize('field', merged_sources.LISTS)
def test_a_living_listing_keeps_the_source(plane, remove, bucket, sent, field):
    _row(plane, 'other').set({'id': 'other', 'status': 'completed', **_listing(field, 'source')})
    source = _row(plane, 'source')
    before = source.get().to_dict()
    audio = _store(plane, bucket, 'source')
    assert remove('owner').is_success
    assert not _row(plane, 'owner').get().exists
    assert source.get().to_dict() == before and audio.exists() and _mark(plane) is None
    original = jobs._delete_ref(plane.client, plane.uid, 'owner')
    _due(plane, original.id, jobs.PASSES[-1])
    assert _pass(sent) and audio.exists() and not original.get().exists
    if field not in merged_sources.NAMES:
        return
    assert remove('other').is_success
    assert not source.get().exists and not audio.exists() and _mark(plane)[jobs.ERASED_WITH] == 'other'
    job = jobs._delete_ref(plane.client, plane.uid, 'source')
    for age in jobs.PASSES:
        late = _store(plane, bucket, 'source')
        _due(plane, job.id, age)
        assert _pass(sent) and not late.exists()
    assert not job.get().exists


@pytest.mark.parametrize('target', [None, 'owner'])
def test_a_deleted_listing_has_no_separate_owner(plane, remove, bucket, target):
    _row(plane, 'other').set({'deleted': True, 'sync_merged_into': target, 'sync_merged_from': ['source']})
    audio = _store(plane, bucket, 'source')
    assert remove('owner').is_success
    assert not audio.exists() and not _row(plane, 'source').get().exists
    assert _mark(plane)[jobs.ERASED_WITH] == 'owner'


@pytest.mark.parametrize('wait', ['merge', 'pages', 'read', 'hold'])
def test_wait_then_repeat(plane, remove, bucket, sent, monkeypatch, wait):
    from tests.integration.test_owed_sources_emulator import _check, _debts

    audio = _store(plane, bucket, 'source')
    source = _row(plane, 'source')
    before = source.get().to_dict()
    with monkeypatch.context() as patch:
        if wait == 'merge':
            job = plane.client.collection(conversation_merge_jobs.COLLECTION).document()
            job.set(dict(uid=plane.uid, kind=conversation_merge_jobs.KIND, phase='held', conversation_ids=['source']))
        elif wait == 'pages':
            patch.setattr(merged_sources, '_LISTING_PAGE', 1)
            patch.setattr(merged_sources, '_LISTING_PAGES', 1)
        elif wait == 'read':
            patch.setattr(merged_sources, 'listed_by_a_living', MagicMock(side_effect=ServiceUnavailable('retry')))
        else:
            legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service')
        response = remove('owner')
        assert response.status_code in (200, 204, 409, 503), response.text
        assert source.get().to_dict() == before and audio.exists() and _mark(plane) is None
        if wait == 'merge':
            job.delete()
        if wait == 'hold':
            legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service', active=False)
    if wait in ('merge', 'pages'):
        assert response.is_success and not _row(plane, 'owner').get().exists and _debts(plane)
        _check(plane, sent)
        assert not _debts(plane)
    else:
        assert remove('owner').is_success
    assert not audio.exists() and not source.get().exists


def test_overlapping_requests_keep_the_listing(plane, remove, bucket):
    _row(plane, 'other').set({'id': 'other', 'sync_merged_from': ['source']})
    audio = _store(plane, bucket, 'source')

    def attempt(key):
        try:
            return remove(key).is_success
        except legal_holds.DestructiveOperationInProgress:
            return False  # The other request holds the account.

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert any(list(pool.map(attempt, ['owner', 'owner'])))
    assert audio.exists() and _mark(plane) is None
    assert remove('other').is_success
    assert not audio.exists()


def test_an_interrupted_merge_keeps_only_the_listed_source(plane, remove, bucket, sent):
    from tests.integration.test_owed_sources_emulator import _check, _debts

    other = _row(plane, 'other')
    job = plane.client.collection(conversation_merge_jobs.COLLECTION).document()
    job.set(dict(uid=plane.uid, kind=conversation_merge_jobs.KIND, status='leased', conversation_ids=['other']))
    other.set(
        dict(
            id='other',
            status='merging',
            merge_job_id=job.id,
            transcript_corrections_moved_to='owner',
            sync_merged_from=['source'],
        )
    )
    audio = _store(plane, bucket, 'source')
    assert remove('owner').is_success and not _row(plane, 'owner').get().exists
    assert audio.exists() and _mark(plane) is None and _debts(plane)
    job.update({'status': 'completed'})
    assert remove('other').is_success
    _check(plane, sent)
    assert not _debts(plane)
    assert not audio.exists() and not _row(plane, 'source').get().exists


@pytest.mark.parametrize('blocked', ['listed', 'unreadable', 'held'])
def test_a_later_audio_pass_checks_the_stored_list(plane, remove, bucket, sent, monkeypatch, blocked):
    assert remove('owner').is_success
    mark = plane.client.document(f'users/{plane.uid}/deleted_conversations/source')
    mark.set({jobs.ERASED_WITH: 'owner'})
    late = _store(plane, bucket, 'source')
    own = _store(plane, bucket, 'owner')
    job = jobs._delete_ref(plane.client, plane.uid, 'owner')
    with monkeypatch.context() as patch:
        if blocked == 'listed':
            _row(plane, 'other').set({'id': 'other', 'sync_merged_from': ['source']})
        elif blocked == 'unreadable':
            patch.setattr(merged_sources, 'listed_by_a_living', MagicMock(side_effect=ServiceUnavailable('retry')))
        else:
            held = plane.client.collection(conversation_merge_jobs.COLLECTION).document()
            held.set(dict(uid=plane.uid, kind=conversation_merge_jobs.KIND, phase='held', conversation_ids=['source']))
        _due(plane, job.id, jobs.PASSES[-1])
        assert _pass(sent) and late.exists() and job.get().exists
        if blocked == 'held':
            assert not own.exists() and job.get().to_dict()['waiting_ids'] == ['source']
            held.delete()
        _row(plane, 'other').delete()
    _due(plane, job.id, jobs.PASSES[-1])
    assert _pass(sent) and not late.exists() and not job.get().exists


@pytest.mark.parametrize('paused', [True, False])
def test_a_merge_stopped_after_the_redirect(plane, remove, bucket, sent, merge, monkeypatch, paused):
    if not paused:
        monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    donor = {'id': 'source', 'status': 'completed', 'recording': True, 'sync_batch_session_id': 'source'}
    source = _row(plane, 'source')
    source.set({**donor, **_donor_redirect_patch(donor, 'other')})
    _row(plane, 'owner').set({'id': 'owner', 'status': 'completed'})
    _row(plane, 'other').set({'id': 'other', 'status': 'completed', 'sync_merged_from': ['source']})
    original = merge._delete_document

    def stop(uid, cid, *args, **kwargs):
        if cid == 'other':
            raise InterruptedError
        return original(uid, cid, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(merge, '_delete_document', stop)
        with pytest.raises(InterruptedError):
            merge.delete_merged_source(plane.uid, 'other', 'owner')
    before = source.get().to_dict()
    assert before['sync_merged_into'] == 'owner'
    audio = _store(plane, bucket, 'source')
    assert remove('owner').is_success
    assert source.get().to_dict() == before and audio.exists() and _mark(plane) is None
    job = jobs._delete_ref(plane.client, plane.uid, 'owner')
    _due(plane, job.id, jobs.PASSES[-1])
    assert _pass(sent) and audio.exists() and not job.get().exists
    assert remove('other').is_success
    assert not source.get().exists and not audio.exists()
