"""Review cleanup across owner scopes and erasure job generations."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import Aborted, DeadlineExceeded

from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from database import legal_holds, review_history, review_store
from database.go_conversation_purge import ERASED_WITH
from tests.integration.test_correction_history_emulator import (  # noqa: F401
    delete_card,
    run_erasures,
    conversation_rows,
    cards,
    history,
    plane,
    route,
)
from tests.integration.test_wider_delete_firestore import developer_delete  # noqa: F401
from utils.conversations import merge_conversations, wider_delete

__all__ = ['cards', 'plane', 'route', 'history', 'developer_delete', 'history_job', 'mark_deleted', 'history_present']

pytestmark = pytest.mark.integration
FULL = tombstones.DeleteScope.EVERYTHING
PARTIAL = tombstones.DeleteScope.WITH_MEMORIES
CURSOR = 'review_history_cursor'


def history_job(cards, scope=FULL):
    return jobs.erasure_job_ref(cards.client, cards.uid, 'gone', collection=scope.collection)


def history_present(history):
    assert all(ref.get().exists for ref in history['kept'])
    return [ref.get().exists for ref in history['gone']]


def mark_deleted(cards, **fields):
    conversation_rows(cards).document('gone').delete()
    review_store.user(cards.uid).collection(tombstones.COLLECTION).document('gone').set(
        {'conversation_id': 'gone', **fields}
    )


@pytest.mark.parametrize('pages', [1, review_history.REQUEST_PAGES])
@pytest.mark.parametrize(
    'mark',
    [
        {},
        {'delete_scope': 'not_by_person'},
        {'delete_scope': 'unknown'},
        {'delete_scope': 'conversation'},
        {'delete_scope': 'everything', 'kept_by_merge': True},
        {'sync_merged_into': 'kept'},
        {'delete_scope': 'with_memories', 'review_history_excluded': False},
        {'delete_scope': 'everything', 'review_history_excluded': False},
    ],
    ids=['legacy-merge', 'internal-purge', 'unknown', 'conversation', 'merge', 'redirect', 'developer', 'app'],
)
def test_repeat_uses_the_recorded_scope(cards, route, history, monkeypatch, mark, pages):
    mark_deleted(cards, **mark)
    monkeypatch.setattr(review_history, 'REQUEST_PAGES', pages)
    scope = mark.get('delete_scope')
    if scope == PARTIAL.value:
        assert wider_delete.finish_history(cards.uid, 'gone', PARTIAL)
    else:
        assert delete_card(route, cascade=scope != 'conversation').status_code == 204
    owes = scope in (FULL.value, PARTIAL.value) and not mark.get('kept_by_merge')
    assert history_present(history) == [True, True]
    assert history_job(cards).get().exists == (owes and scope == FULL.value)
    assert history_job(cards, PARTIAL).get().exists == (owes and scope == PARTIAL.value)
    run_erasures(monkeypatch, route, passes=2)
    assert history_present(history) == [not owes] * 2


def test_wider_request_finishes_both_jobs(cards, route, history, monkeypatch):
    tombstones.accept_deletion(cards.uid, 'gone', owes=PARTIAL)
    job = history_job(cards, PARTIAL)
    with monkeypatch.context() as small:
        small.setattr(review_history, 'RUNNER_PAGES', 1)
        run_erasures(monkeypatch, route, passes=1)
    assert job.get().to_dict()[CURSOR]['collection'] == 1
    assert delete_card(route).status_code == 204
    run_erasures(monkeypatch, route, passes=3)
    assert history_present(history) == [False, False]
    assert not job.get().exists and not history_job(cards).get().exists


def _unavailable(*args, **kwargs):
    raise Aborted('synthetic contention')


@pytest.mark.parametrize('scope', [FULL, PARTIAL])
def test_checkpoint_retry(cards, route, history, monkeypatch, scope):
    tombstones.accept_deletion(cards.uid, 'gone', owes=scope)
    job = history_job(cards, scope)
    accepted = job.get().to_dict()['accepted_at']
    with monkeypatch.context() as fault:
        fault.setattr(review_history, 'RUNNER_PAGES', 0)
        fault.setattr(tombstones, 'save_history_cursor', _unavailable)
        with pytest.raises(tombstones.SourcesUndecided):
            run_erasures(monkeypatch, route, passes=1)
    assert history_present(history) == [True, True]
    assert job.get().to_dict()['accepted_at'] == accepted
    assert run_erasures(monkeypatch, route) == ['erased']
    assert not job.get().exists and history_present(history) == [False, False]


def test_repeat_during_contention(cards, route, history, monkeypatch):
    mark_deleted(cards, delete_scope=FULL.value, review_history_excluded=False)
    with legal_holds.destructive_operation_gate(cards.uid, firestore_client=cards.client):
        assert delete_card(route).status_code == 204
        assert history_present(history) == [True, True]
        assert history_job(cards).get().exists
    assert run_erasures(monkeypatch, route) == ['erased']
    assert history_present(history) == [False, False]


def test_repeat_does_not_acquire(cards, route, history, monkeypatch):
    mark_deleted(cards, delete_scope=FULL.value, review_history_excluded=False)
    real = legal_holds._acquire_destructive_operation_transaction  # pyright: ignore[reportPrivateUsage]

    def delayed(*args, **kwargs):
        real(*args, **kwargs)
        raise DeadlineExceeded('synthetic')

    with monkeypatch.context() as fault:
        fault.setattr(legal_holds, '_acquire_destructive_operation_transaction', delayed)
        assert delete_card(route).status_code == 204
    gate = cards.client.document(f'legal_hold_deletion_gates/{cards.uid}').get().to_dict() or {}
    assert gate.get('state') != 'running'
    assert history_job(cards).get().exists
    assert delete_card(route, 'kept').headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    assert run_erasures(monkeypatch, route) == ['erased']
    assert all(not ref.get().exists for pair in history.values() for ref in pair)


def test_repeat_requires_a_durable_job(cards, route, history, monkeypatch):
    mark_deleted(cards, delete_scope=FULL.value, review_history_excluded=False)
    with monkeypatch.context() as fault:
        fault.setattr(review_history, 'REQUEST_PAGES', 0)
        fault.setattr(tombstones, 'save_history_cursor', _unavailable)
        fault.setattr(tombstones, 'accept_deletion', _unavailable)
        response = delete_card(route)
    assert (response.status_code, response.json()) == (409, {'detail': 'account_gate_busy'})
    assert response.headers['retry-after'] == '2'
    assert not history_job(cards).get().exists and history_present(history) == [True, True]
    assert delete_card(route).status_code == 204
    assert run_erasures(monkeypatch, route) == ['erased']
    assert history_present(history) == [False, False]


def test_repeat_and_duplicate_delivery_during_a_page(cards, route, history, monkeypatch):
    mark_deleted(cards, delete_scope=FULL.value, review_history_excluded=False)
    assert delete_card(route).status_code == 204
    job = history_job(cards)
    claim = jobs.claim_dispatch(job.id, collection=FULL.collection, now=job.get().to_dict()['due_at'])
    assert claim is not None
    generation, _ = claim
    entered, resume = Event(), Event()
    original = review_history.clear

    def pause(*args, **kwargs):
        if kwargs.get('runner'):
            entered.set()
            assert resume.wait(30)
        return original(*args, **kwargs)

    def run():
        return jobs.run_erasure_job(job.id, generation, erase=route.routes.erase_accepted_conversation)

    monkeypatch.setattr(review_history, 'clear', pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run)
        try:
            assert entered.wait(30)
            before = job.get().to_dict()
            assert pool.submit(run).result(timeout=10) != 'erased'
            assert delete_card(route).status_code == 204
            assert job.get().to_dict() == before and history_present(history) == [True, True]
        finally:
            resume.set()
        assert first.result(timeout=30) == 'erased'
    assert not job.get().exists and history_present(history) == [False, False]


@pytest.mark.parametrize('scope', [FULL, PARTIAL])
def test_accepted_repeat_uses_the_active_job(cards, route, history, scope, monkeypatch, developer_delete):
    tombstones.accept_deletion(cards.uid, 'gone', owes=scope)
    job = history_job(cards, scope)
    original = job.get()
    if scope is FULL:
        assert delete_card(route).headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    else:
        assert developer_delete() == {'success': True}
    assert job.get().update_time == original.update_time and history_present(history) == [True, True]
    assert run_erasures(monkeypatch, route) == ['erased']
    assert not job.get().exists and history_present(history) == [False, False]


def test_legacy_audio_revision_never_authorizes_history(cards, route, history):
    mark_deleted(cards)
    revision = tombstones.owe_audio_purge(cards.uid, 'gone', source_ids=[], due_in_seconds=60)
    assert revision is not None
    route.routes._delete_privacy_audio_after_response(cards.uid, 'gone', source_ids=[], owed_revision=revision)
    assert not history_job(cards).get().exists
    assert history_present(history) == [True, True]


def test_checkpoint_requires_owner_authority(cards, route, history, monkeypatch):
    tombstones.accept_deletion(cards.uid, 'gone', owes=FULL)
    job = history_job(cards)
    job.update({CURSOR: {'collection': 0}})
    mark_deleted(cards)
    initial = job.get().to_dict()
    with pytest.raises(tombstones.SourcesUndecided):
        run_erasures(monkeypatch, route, passes=1)
    assert history_present(history) == [True, True]
    assert job.get().to_dict()['accepted_at'] == initial['accepted_at']
    mark_deleted(cards, delete_scope=FULL.value, review_history_excluded=False)
    assert run_erasures(monkeypatch, route) == ['erased']
    assert not job.get().exists and history_present(history) == [False, False]


def test_repeat_checks_a_committed_checkpoint(cards, route, history, monkeypatch):
    mark_deleted(cards, delete_scope=FULL.value, review_history_excluded=False)
    save = tombstones.save_history_cursor

    def lose_reply(*args, **kwargs):
        save(*args, **kwargs)
        raise DeadlineExceeded('synthetic')

    with monkeypatch.context() as fault:
        fault.setattr(tombstones, 'save_history_cursor', lose_reply)
        assert delete_card(route).status_code == 204
    assert history_job(cards).get().exists and history_present(history) == [True, True]
    assert run_erasures(monkeypatch, route) == ['erased']
    assert history_present(history) == [False, False]


@pytest.mark.parametrize('redirect', [False, True])
def test_older_mark_without_certification(cards, route, history, monkeypatch, redirect):
    tombstones.accept_deletion(cards.uid, 'gone', owes=FULL)
    fields = {'sync_merged_into': 'kept'} if redirect else {}
    mark_deleted(cards, delete_scope=FULL.value, **fields)
    job = history_job(cards)
    if redirect:
        job.update({CURSOR: {'collection': 1}})
    assert run_erasures(monkeypatch, route, passes=1) == ['erased']
    assert not job.get().exists and history_present(history) == [True, True]
    assert delete_card(route).status_code == 204
    assert not job.get().exists and history_present(history) == [True, True]


@pytest.mark.parametrize('certification', [None, 0, True])
def test_repeat_requires_explicit_owner_mark(cards, route, history, certification):
    fields = {} if certification is None else {'review_history_excluded': certification}
    mark_deleted(cards, delete_scope=FULL.value, **fields)
    assert delete_card(route).status_code == 204
    assert not history_job(cards).get().exists and history_present(history) == [True, True]


@pytest.mark.parametrize('checkpoint', [True, False])
def test_parent_delete_preserves_pending_owner_cascade(cards, route, history, monkeypatch, checkpoint):
    monkeypatch.setattr(merge_conversations, 'delete_conversation_audio_files', MagicMock())
    monkeypatch.setattr(merge_conversations, 'delete_vector', MagicMock())
    rows = conversation_rows(cards)
    rows.document('parent').set({'id': 'parent', 'status': 'completed', 'sync_merged_from': ['gone']})
    assert not rows.document('gone').get().to_dict().get('sync_merged_into')
    with monkeypatch.context() as interrupted:
        if checkpoint:
            interrupted.setattr(review_history, 'REQUEST_PAGES', 0)
        else:
            interrupted.setattr(wider_delete, 'history_complete', lambda *args: False)
        assert delete_card(route).status_code == 204
    job = history_job(cards)
    initial = job.get().to_dict()
    assert initial and (CURSOR in initial) is checkpoint
    assert history_present(history) == [True, True]
    assert delete_card(route, 'parent', cascade=False).status_code == 204
    mark = tombstones.deletion_of(cards.client, cards.uid, 'gone')
    assert mark and mark[ERASED_WITH] == 'parent'
    assert mark['review_history_excluded'] is False
    assert history_present(history) == [True, True]
    assert run_erasures(monkeypatch, route, passes=1) == ['erased']
    assert not job.get().exists and history_present(history) == [False, False]
