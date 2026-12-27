"""A recording keeps its audio while a conversation uses it, whichever ID a delete names."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable
import pytest

from database import conversation_batch_purge_jobs as purge, conversation_merge_jobs, conversation_tombstones
from database import conversations_v3_rederive, legal_holds, merged_sources
from routers import developer
from services.conversation_frame_evidence import delete_conversation_and_frame_evidence
from tests.integration.test_conversation_batch_purge_emulator import _drain_erasures, plane, route  # noqa: F401
from tests.integration.test_session_audio_purge_emulator import _row, _store, bucket  # noqa: F401
from utils.conversations import merge_conversations
from utils.conversations.v3 import Conflict, audio as v3_audio
from utils.other import storage

pytestmark = pytest.mark.integration
RID = 'recording'


@pytest.fixture
def audio(plane, route, bucket, monkeypatch):  # noqa: F811
    """The real eraser on a local bucket. ``route`` alone replaces it."""
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.setattr(route.routes, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio)
    monkeypatch.setattr(
        route.routes, 'delete_conversation_and_frame_evidence', lambda uid, cid: _row(plane, cid).delete()
    )
    return _store(plane, bucket, RID)


def card(plane, cid, **fields):  # noqa: F811
    _row(plane, cid).set(dict(id=cid, status='completed', **fields))


def delete(route, cascade=False, cid=RID):  # noqa: F811
    with TestClient(route.app) as client:
        return client.delete(f'/v1/conversations/{cid}', params={'cascade': cascade})


def share(plane, kind):  # noqa: F811
    listing = {'claim': {}, 'missing': {'sync_merged_from': [RID]}}.get(kind, {'v3_recording_ids': [RID]})
    card(plane, 'other', **listing)
    if kind != 'missing':
        card(plane, RID, recording=True, claims=[{'conversation_id': 'other'}] if kind == 'claim' else [])


def untouched(plane, before):  # noqa: F811
    return (
        _row(plane, RID).get().update_time == before
        and not plane.client.document(f'users/{plane.uid}/deleted_conversations/{RID}').get().exists
        and not purge.erasure_job_ref(plane.client, plane.uid, RID).get().exists
        and not list(plane.client.collection(purge.SESSION_AUDIO_COLLECTION).stream())
    )


@pytest.mark.parametrize('cascade', [False, True])
@pytest.mark.parametrize('kind', ['claim', 'listing', 'missing'])
def test_a_used_recording_stays(plane, route, audio, cascade, kind):  # noqa: F811
    share(plane, kind)
    before = _row(plane, RID).get().update_time
    for _repeat in range(2):
        response = delete(route, cascade)
        assert response.status_code == 204 and response.headers['X-Omi-Delete-Outcome'] == 'already_deleted'
        assert audio.exists() and untouched(plane, before)


@pytest.fixture
def full_delete(route, monkeypatch):  # noqa: F811
    """The real removal of a conversation and its sources, without the services outside Firestore and the bucket."""
    monkeypatch.setattr(route.routes, 'delete_conversation_and_frame_evidence', delete_conversation_and_frame_evidence)
    for name in ('delete_vector', 'MemoryService'):
        monkeypatch.setattr(merge_conversations, name, MagicMock())
    monkeypatch.setattr(merge_conversations, 'retraction_can_be_skipped', lambda *a, **k: True)


@pytest.mark.parametrize('field', merged_sources.NAMES)
@pytest.mark.parametrize('cascade', [False, True])
def test_a_merged_away_source_goes_with_its_conversation(
    plane, route, audio, full_delete, field, cascade
):  # noqa: F811
    card(plane, 'other', **{field: [RID]})
    before = _row(plane, 'other').get().update_time
    assert delete(route, cascade).headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    assert audio.exists() and _row(plane, 'other').get().update_time == before
    assert delete(route, cascade, cid='other').status_code == 204
    assert not audio.exists() and not _row(plane, 'other').get().exists


NOT_FOLLOWED = {
    'unlisted': {},
    'deleted': {'deleted': True, 'sync_merged_from': [RID]},
    'recording': {'v3_recording_ids': [RID]},
    'merged by hand': {'external_data': {'merge_metadata': {'source_conversation_ids': [RID]}}},
}


@pytest.mark.parametrize('case', NOT_FOLLOWED)
def test_an_id_without_a_row_is_deleted_if_no_later_delete_would_reach_it(
    plane, route, bucket, audio, case
):  # noqa: F811
    card(plane, 'other', **NOT_FOLLOWED[case])
    own, before = _store(plane, bucket, 'other'), _row(plane, 'other').get().update_time
    assert delete(route).headers.get('X-Omi-Delete-Outcome') != 'already_deleted'
    assert not audio.exists()
    assert plane.client.document(f'users/{plane.uid}/deleted_conversations/{RID}').get().exists
    assert own.exists() and _row(plane, 'other').get().update_time == before


@pytest.mark.parametrize('present', [True, False])
def test_a_conversation_reads_no_audio_of_a_recording_without_a_row(plane, route, audio, present):  # noqa: F811
    """Playback finds a recording's audio through its row, so nothing is lost with an ID that has none."""
    start = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
    alias = {'id': 'alias', 'recording_id': RID, 'recording_file_id': 'file'}
    piece = {'recording_id': RID, 'audio_file_id': 'file', 'start': 0.0, 'end': 5.0}
    fields = dict(v3_derived=True, v3_recording_ids=[RID], recording_pieces=[piece], audio_files=[alias])
    card(plane, 'other', started_at=start, **fields)
    if present:
        original = {'id': 'file', 'chunk_timestamps': [start.timestamp()], 'started_at': start, 'duration': 5.0}
        claims = [{'conversation_id': 'other', 'start': start, 'end': start + timedelta(seconds=5)}]
        card(plane, RID, recording=True, claims=claims, audio_files=[original], started_at=start)
    row = v3_audio.conversations_db.get_conversation(plane.uid, 'other')
    parts = v3_audio.playback_snapshot(plane.uid, row)['_v3_playback_parts']
    assert ('source' in parts[0]) is present and audio.exists()
    if not present:
        with pytest.raises(HTTPException, match='404'):
            v3_audio.resolve(plane.uid, row, alias)


@pytest.mark.parametrize('kind', ['claim', 'listing'])
@pytest.mark.parametrize('held', [False, True])
def test_an_accepted_delete_uses_the_same_rule(plane, route, audio, monkeypatch, kind, held):  # noqa: F811
    share(plane, kind)
    before = _row(plane, RID).get().update_time
    monkeypatch.setattr(route.routes, 'accepts_conversation_deletes', lambda: True)
    monkeypatch.setattr(route.routes, '_same_account_delete_running', lambda *_: True)
    monkeypatch.setattr(route.routes, '_legal_hold_defers_delete', lambda _uid: held)
    assert delete(route, True).headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    assert audio.exists() and untouched(plane, before)


@pytest.mark.parametrize('cascade', [False, True])
def test_an_unused_recording_is_erased(plane, route, audio, monkeypatch, cascade):  # noqa: F811
    card(plane, RID, recording=True, claims=[])
    card(plane, 'other', v3_recording_ids=[RID], deleted=True)
    assert delete(route, cascade).status_code == 204
    _drain_erasures(monkeypatch, route)
    assert not audio.exists() and not _row(plane, RID).get().exists


@pytest.mark.parametrize('cascade', [False, True])
@pytest.mark.parametrize('kind', ['claim', 'listing'])
def test_a_visible_conversation_is_always_deleted(plane, route, audio, monkeypatch, kind, cascade):  # noqa: F811
    share(plane, kind)
    _row(plane, RID).update({'recording': False})
    response = delete(route, cascade)
    assert response.status_code == 204 and response.headers['X-Omi-Delete-Outcome'] != 'already_deleted'
    _drain_erasures(monkeypatch, route)
    assert not _row(plane, RID).get().exists


def test_a_recording_in_progress_is_deleted_also_after_it_ends(plane, route, audio, monkeypatch):  # noqa: F811
    """The app shows a recording while it runs, so its delete is the person's."""
    share(plane, 'claim')
    _row(plane, RID).update({'status': 'in_progress'})
    conversation_tombstones.accept_deletion(plane.uid, RID)
    assert _row(plane, RID).get().to_dict()['deleted']
    _row(plane, RID).update({'status': 'completed'})
    _drain_erasures(monkeypatch, route)
    assert not _row(plane, RID).get().exists


@pytest.mark.parametrize('claimant', ['deleted', 'gone', 'merged into a deleted one'])
def test_a_claim_of_a_deleted_conversation_keeps_nothing(plane, route, audio, monkeypatch, claimant):  # noqa: F811
    share(plane, 'claim')
    if claimant == 'gone':
        _row(plane, 'other').delete()
    else:
        _row(plane, 'other').update({'deleted': True})
    if claimant == 'merged into a deleted one':
        _row(plane, 'other').update({'sync_merged_into': 'last'})
        card(plane, 'last', deleted=True)
    assert delete(route).status_code == 204
    _drain_erasures(monkeypatch, route)
    assert not audio.exists() and not _row(plane, RID).get().exists


def test_a_claim_follows_a_merge_to_the_living_conversation(plane, route, audio):  # noqa: F811
    share(plane, 'claim')
    _row(plane, 'other').update({'deleted': True, 'sync_merged_into': 'last'})
    card(plane, 'last')
    assert delete(route).headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    assert audio.exists()


@pytest.mark.parametrize('cascade', [False, True])
def test_an_ordinary_delete_asks_nothing_more(plane, route, audio, monkeypatch, cascade):  # noqa: F811
    card(plane, RID)
    asked = MagicMock(side_effect=AssertionError)
    monkeypatch.setattr(merged_sources, 'listed_by_a_living', asked)
    assert delete(route, cascade).status_code == 204
    _drain_erasures(monkeypatch, route)
    asked.assert_not_called()
    assert not audio.exists()


@pytest.mark.parametrize('state', ['queued', 'held', 'unreadable'])
@pytest.mark.parametrize('cascade', [False, True])
def test_an_undecided_recording_is_asked_for_again(plane, route, audio, monkeypatch, state, cascade):  # noqa: F811
    card(plane, RID, recording=True, claims=[])
    before = _row(plane, RID).get().update_time
    if state == 'unreadable':
        failed = MagicMock(side_effect=ServiceUnavailable('busy'))
        monkeypatch.setattr(merged_sources, 'listed_by_a_living', failed)
    else:
        job = dict(uid=plane.uid, kind=conversation_merge_jobs.KIND, conversation_ids=[RID], status=state, phase=state)
        plane.client.collection(conversation_merge_jobs.COLLECTION).document().set(job)
    monkeypatch.setattr(route.routes, 'accepts_conversation_deletes', lambda: True)
    response = delete(route, cascade)
    assert response.status_code == 503 and 'please retry' in response.text
    assert audio.exists() and untouched(plane, before)


@pytest.mark.parametrize('kind', ['claim', 'listing'])
def test_the_decision_belongs_to_the_delete_transaction(plane, route, audio, monkeypatch, kind):  # noqa: F811
    """The conversation starts to use the recording after the request read it."""
    card(plane, RID, recording=True, claims=[])
    read = route.routes.conversations_db.get_conversation_raw_snapshot

    def then_used(*args, **kwargs):
        row = read(*args, **kwargs)
        share(plane, kind)
        return row

    monkeypatch.setattr(route.routes.conversations_db, 'get_conversation_raw_snapshot', then_used)
    assert delete(route).headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    assert audio.exists()


def test_a_runner_never_erases_a_used_recording(plane, route, audio, monkeypatch):  # noqa: F811
    card(plane, RID, recording=True, claims=[])
    conversation_tombstones.accept_deletion(plane.uid, RID)
    card(plane, 'other', v3_recording_ids=[RID])
    with pytest.raises(conversation_tombstones.RecordingInUse):
        _drain_erasures(monkeypatch, route)
    assert audio.exists() and purge.erasure_job_ref(plane.client, plane.uid, RID).get().exists
    _row(plane, 'other').delete()
    _drain_erasures(monkeypatch, route)
    assert not audio.exists()


@pytest.mark.parametrize('kind', ['claim', 'listing', None])
@pytest.mark.parametrize('cascade', [False, True])
def test_the_developer_delete_uses_the_same_rule(plane, route, audio, monkeypatch, kind, cascade):  # noqa: F811
    share(plane, kind) if kind else card(plane, RID, recording=True, claims=[])
    before = _row(plane, RID).get().update_time
    monkeypatch.setattr(developer.conversations_db, 'get_conversation', lambda *_: _row(plane, RID).get().to_dict())
    monkeypatch.setattr(storage, 'delete_owner_prompt_embedding_cache', MagicMock())
    for name in ('delete_vector', 'delete_transcript_chunk_vectors'):
        monkeypatch.setattr(developer.vector_db, name, MagicMock())
    monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
    monkeypatch.setattr('utils.memory.memory_service.MemoryService', MagicMock())
    monkeypatch.setattr('utils.memory.retraction_scope.retraction_can_be_skipped', lambda *a, **k: True)
    monkeypatch.setattr(developer, 'authorize_memory_external_default_memory_write', lambda *a, **k: MagicMock())
    monkeypatch.setattr(developer, 'get_developer_memory_default_memory_write_auth_context', MagicMock())
    monkeypatch.setattr(
        'services.conversation_frame_evidence.delete_conversation_and_frame_evidence',
        lambda _uid, cid: _row(plane, cid).delete(),
    )
    route.app.include_router(developer.router)
    auth = SimpleNamespace(uid=plane.uid, app_id='app', key_id='key', scopes=['conversations:write', 'memories:write'])
    route.app.dependency_overrides[developer.get_auth_for_conversation_delete] = lambda: auth
    with TestClient(route.app) as client:
        response = client.delete(f'/v1/dev/user/conversations/{RID}', params={'cascade': cascade})
    if kind:
        assert response.status_code == 404 and audio.exists() and untouched(plane, before)
    else:
        assert response.status_code == 200, response.text
        assert not audio.exists()


@pytest.mark.parametrize('claimed', [False, True])
@pytest.mark.parametrize('deleted_first', [False, True])
def test_an_undo_never_restores_a_deleted_recording(
    plane, route, audio, monkeypatch, deleted_first, claimed
):  # noqa: F811
    """Whichever commits first, the undo's restored conversation or the delete, the other gives way."""
    raw = dict(id='other', status='completed', v3_recording_ids=[RID])
    claim = dict(index=0, recording_id=RID, claim=dict(conversation_id='other', start=0, end=1))
    entries = [dict(id='other', raw=raw, sources=[RID] if claimed else [], claims=[claim] if claimed else [])]
    card(plane, RID, recording=True, claims=[])
    card(plane, 'new', recording=True)
    card(plane, 'other', v3_rederive_live_run='run', v3_recording_ids=['new'])

    def undo():
        conversations_v3_rederive.undo_live_rederive(plane.uid, [], 'run', entries, firestore_client=plane.client)

    if not deleted_first:
        undo()
        assert delete(route).headers['X-Omi-Delete-Outcome'] == 'already_deleted'
        assert audio.exists() and _row(plane, RID).get().to_dict()['claims'] == ([claim['claim']] if claimed else [])
        return
    erased = []

    def erase(*args, **kwargs):
        with pytest.raises(Conflict, match='undo_source_missing'):
            undo()
        erased.append(storage.delete_privacy_conversation_audio(*args, **kwargs))

    monkeypatch.setattr(route.routes, 'delete_privacy_conversation_audio', erase)
    assert delete(route).status_code == 204 and erased
    assert not audio.exists() and _row(plane, 'other').get().to_dict()['v3_recording_ids'] == ['new']


@pytest.mark.parametrize('claim', [{}, *({'conversation_id': cid} for cid in (None, '', 7, 'a/b', 'a/b/c'))])
@pytest.mark.parametrize('listed', [False, True])
def test_an_unreadable_claim_decides_nothing(plane, route, audio, listed, claim):  # noqa: F811
    card(plane, RID, recording=True, claims=[claim])
    if listed:
        card(plane, 'other', v3_recording_ids=[RID])
    before = _row(plane, RID).get().update_time
    assert delete(route).status_code == 503
    assert audio.exists() and untouched(plane, before)


def test_a_hold_still_comes_first(plane, route, audio, monkeypatch):  # noqa: F811
    share(plane, 'claim')
    monkeypatch.setattr(route.routes, '_legal_hold_defers_delete', MagicMock(side_effect=legal_holds.LegalHoldActive))
    with pytest.raises(legal_holds.LegalHoldActive):
        delete(route)
    assert audio.exists()
