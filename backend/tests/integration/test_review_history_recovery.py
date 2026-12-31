"""Review cleanup across response, page and settlement boundaries."""

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from google.api_core.exceptions import Aborted
from google.cloud import firestore
from starlette.responses import Response

from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from database import review_history, review_store
from database.conversations_v3_undo_removals import removal_ref
from database.review_overlay_merge import transfer
from routers import developer
from tests.integration.test_correction_history_emulator import (  # noqa: F401
    delete_card,
    run_erasures,
    set_hold,
    conversation_rows,
    cards,
    history,
    plane,
    route,
)
from tests.integration.test_review_history_jobs import CURSOR, PARTIAL, history_job, mark_deleted, history_present
from utils.conversations import merge_conversations
from utils.other import lake_wipe, storage
from utils.screen_frames import store

__all__ = ['cards', 'plane', 'route', 'history']

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('undo', [True, False])
def test_maintenance_fence(cards, route, history, undo):
    if undo:
        removal_ref(review_store.user(cards.uid), 'gone').set({'removed_by_undo': True})
    lake_wipe._fence_conversation_uploads(cards.uid, 'gone')  # pyright: ignore[reportPrivateUsage]
    conversation_rows(cards).document('gone').delete()
    assert delete_card(route).status_code == 204
    assert history_present(history) == [True, True] and not history_job(cards).get().exists


@pytest.mark.parametrize('stage', ['response', 'page', 'checkpoint', 'completion'])
def test_interrupted_response(cards, route, history, monkeypatch, stage):
    sent = []
    original = Response.__call__

    async def observe(self, scope, receive, send):
        async def capture(message):
            await send(message)
            if message['type'] == 'http.response.body':
                sent.append((history_present(history), history_job(cards).get().exists))

        await original(self, scope, receive, capture)

    with monkeypatch.context() as fault:
        fault.setattr(Response, '__call__', observe)
        if stage == 'response':
            fault.setattr(route.routes, '_delete_privacy_audio_after_response', lambda *a, **kw: None)
        elif stage == 'page':
            real = firestore.Transaction._commit  # pyright: ignore[reportPrivateUsage]

            def commit(tx):
                deletes = [write.delete for write in tx._write_pbs if write.delete]
                result = real(tx)
                if any('/review_changes/' in name for name in deletes):
                    raise Aborted('synthetic reply loss')
                return result

            fault.setattr(firestore.Transaction, '_commit', commit)
            fault.setattr(review_history, 'REQUEST_PAGES', 1)
        elif stage == 'checkpoint':
            fault.setattr(review_history, 'REQUEST_PAGES', 1)
            fault.setattr(tombstones, 'save_history_cursor', Mock(side_effect=Aborted('synthetic')))
        else:
            fault.setattr(tombstones, 'settle_audio_purge', lambda *a, **kw: False)
        assert delete_card(route).status_code == 204
    assert sent == [([True, True], True)]
    assert history_job(cards).get().exists
    assert run_erasures(monkeypatch, route) == ['erased']
    assert not history_job(cards).get().exists and history_present(history) == [False, False]


def test_partial_settlement_waits_for_the_page(cards, route, history, monkeypatch):
    for module, name in (
        (storage, 'delete_owner_prompt_embedding_cache'),
        (storage, 'delete_privacy_conversation_audio'),
        (store, 'delete_conversation_screen_frames'),
        (developer.vector_db, 'delete_vector'),
        (developer.vector_db, 'delete_transcript_chunk_vectors'),
        (developer, 'authorize_memory_external_default_memory_write'),
    ):
        monkeypatch.setattr(module, name, Mock(return_value=Mock(allowed=True)))
    key = developer.ApiKeyAuth(cards.uid, ['conversations:write', 'memories:write'], app_id='app', key_id='key')
    with monkeypatch.context() as fault:
        fault.setattr(review_history, 'REQUEST_PAGES', 0)
        fault.setattr(tombstones, 'save_history_cursor', Mock(side_effect=Aborted('synthetic')))
        assert developer.delete_conversation_endpoint('gone', cascade=True, uid=key) == {'success': True}
    assert history_job(cards, PARTIAL).get().exists and history_present(history) == [True, True]
    assert run_erasures(monkeypatch, route) == ['erased']
    assert not history_job(cards, PARTIAL).get().exists and history_present(history) == [False, False]


@pytest.mark.parametrize('pages', [1, review_history.RUNNER_PAGES])
def test_hold_between_passes(cards, route, history, monkeypatch, pages):
    col = history['gone'][0].parent
    col.document('00000-00000').set(history['gone'][0].get().to_dict())
    for start in range(1, pages * review_history.PAGE_SIZE, 400):
        batch = cards.client.batch()
        for index in range(start, min(start + 400, pages * review_history.PAGE_SIZE)):
            batch.set(col.document(f'00000-{index:05}'), {'change': {'refs': []}})
        batch.commit()
    mark_deleted(cards, delete_scope='everything')
    assert delete_card(route).status_code == 204
    job = history_job(cards)
    initial = job.get().to_dict()
    assert initial and history_present(history) == [True, True]
    with monkeypatch.context() as small:
        small.setattr(review_history, 'RUNNER_PAGES', pages)
        assert run_erasures(monkeypatch, route, passes=1) == ['superseded']
    saved = job.get().to_dict()
    assert saved[CURSOR] != initial[CURSOR]
    set_hold(cards)
    assert run_erasures(monkeypatch, route, passes=1) == ['held']
    assert job.get().to_dict()[CURSOR] == saved[CURSOR]
    assert job.get().to_dict()['accepted_at'] == initial['accepted_at']
    assert history['gone'][1].get().exists
    set_hold(cards, active=False)
    for _ in range(20):
        # The worker backs off as far as six hours. Resume at each actual due time.
        due = job.get().to_dict()['due_at']
        monkeypatch.setattr(jobs, '_now', lambda: due)
        if run_erasures(monkeypatch, route, passes=1) == ['erased']:
            break
        assert job.get().to_dict()['accepted_at'] == initial['accepted_at']
    assert not job.get().exists and history_present(history) == [False, False]


@pytest.mark.parametrize('kind', ['conflict', 'unreadable'])
def test_undecided_evidence_is_counted_until_resolved(cards, route, history, monkeypatch, caplog, kind):
    ref = history['gone'][0]
    valid = ref.get().to_dict()
    if kind == 'conflict':
        row = review_store.require_doc(cards.uid, valid)
        row['change']['context'] = {'conversation_id': 'kept'}
        ref.set(review_store.encode_doc(cards.uid, row))
    else:
        ref.update({'change': {'review_encrypted_v1': 'invalid'}})
    assert delete_card(route).status_code == 204
    assert history_present(history) == [True, False]
    job = history_job(cards)
    initial = job.get().to_dict()
    assert initial[CURSOR]['undecided'] == 1 and 'undecided=1' in caplog.text
    assert 'erased' not in run_erasures(monkeypatch, route, passes=1)
    assert job.get().to_dict()['accepted_at'] == initial['accepted_at']
    ref.set(valid)
    assert 'erased' in run_erasures(monkeypatch, route)
    assert not job.get().exists and history_present(history) == [False, False]


@pytest.mark.parametrize('scope', ['not_by_person', 'invalid', None])
def test_voice_flag_and_missing_parent(cards, route, history, scope, monkeypatch):
    if scope:
        mark_deleted(cards, delete_scope=scope, erases_voice_samples=False)
    else:
        conversation_rows(cards).document('gone').delete()
        monkeypatch.setattr(route.routes, 'has_voice_samples_taught_from', lambda *args: False)
    with TestClient(route.app) as client:
        for _ in range(2):
            response = client.delete('/v1/conversations/gone?cascade=true', headers={'X-Delete-Intent': 'person'})
            assert response.status_code == 204
            run_erasures(monkeypatch, route, passes=2)
            assert history_present(history) == [True, True] and not history_job(cards).get().exists


def test_transfer_across_pages(cards, route, history, monkeypatch):
    line = conversation_rows(cards).document('gone').get().to_dict()['transcript_segments'][0]
    conversation_rows(cards).document('merged').set(
        {'id': 'merged', 'status': 'completed', 'transcript_segments': [line]}
    )
    assert transfer(cards.uid, ['gone'], 'merged')
    merge_conversations.delete_conversation_with_sync_sources(cards.uid, 'gone', merged_into='merged')
    monkeypatch.setattr(review_history, 'REQUEST_PAGES', 1)
    assert delete_card(route, 'merged').status_code == 204
    job = jobs.erasure_job_ref(cards.client, cards.uid, 'merged')
    assert job.get().to_dict()[CURSOR]['collection'] == 1
    for _ in range(2):
        run_erasures(monkeypatch, route, passes=1)
        assert job.get().to_dict()[CURSOR]['undecided'] == 1
        assert history_present(history) == [False, True]
    history['gone'][1].delete()
    assert 'erased' in run_erasures(monkeypatch, route)
    assert not job.get().exists
