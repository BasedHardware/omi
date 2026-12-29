"""Review cleanup across owner scopes and erasure job generations."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

import pytest
from google.api_core.exceptions import Aborted, DeadlineExceeded

from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from database import legal_holds, review_history, review_store
from tests.integration.test_correction_history_emulator import (  # noqa: F401
    _delete,
    _hold,
    _rows,
    cards,
    history,
    plane,
    route,
)
from tests.integration.test_merge_sources_follow_the_delete_firestore import _run_erasures
from tests.integration.test_wider_delete_firestore import developer_delete  # noqa: F401
from utils.conversations import wider_delete

pytestmark = pytest.mark.integration
FULL = tombstones.DeleteScope.EVERYTHING
PARTIAL = tombstones.DeleteScope.WITH_MEMORIES
CURSOR = 'review_history_cursor'


def _job(cards, scope=FULL):
    return jobs.erasure_job_ref(cards.client, cards.uid, 'gone', collection=scope.collection)


def _present(history):
    assert all(ref.get().exists for ref in history['kept'])
    return [ref.get().exists for ref in history['gone']]


def _mark(cards, **fields):
    _rows(cards).document('gone').delete()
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
        {'delete_scope': 'with_memories'},
        {'delete_scope': 'everything'},
    ],
    ids=['legacy-merge', 'internal-purge', 'unknown', 'conversation', 'merge', 'redirect', 'developer', 'app'],
)
def test_repeat_uses_the_recorded_scope(cards, route, history, monkeypatch, mark, pages):
    _mark(cards, **mark)
    monkeypatch.setattr(review_history, 'REQUEST_PAGES', pages)
    scope = mark.get('delete_scope')
    if scope == PARTIAL.value:
        assert wider_delete.finish_history(cards.uid, 'gone', PARTIAL)
    else:
        assert _delete(route, cascade=scope != 'conversation').status_code == 204
    owes = scope in (FULL.value, PARTIAL.value) and not mark.get('kept_by_merge')
    assert _present(history) == [True, True]
    assert _job(cards).get().exists == (owes and scope == FULL.value)
    assert _job(cards, PARTIAL).get().exists == (owes and scope == PARTIAL.value)
    _run_erasures(monkeypatch, route, passes=2)
    assert _present(history) == [not owes] * 2


def test_wider_request_finishes_both_jobs(cards, route, history, monkeypatch):
    tombstones.accept_deletion(cards.uid, 'gone', owes=PARTIAL)
    job = _job(cards, PARTIAL)
    with monkeypatch.context() as small:
        small.setattr(review_history, 'RUNNER_PAGES', 1)
        _run_erasures(monkeypatch, route, passes=1)
    assert job.get().to_dict()[CURSOR]['collection'] == 1
    assert _delete(route).status_code == 204
    _run_erasures(monkeypatch, route, passes=3)
    assert _present(history) == [False, False]
    assert not job.get().exists and not _job(cards).get().exists


def _unavailable(*args, **kwargs):
    raise Aborted('synthetic contention')


@pytest.mark.parametrize('scope', [FULL, PARTIAL])
def test_checkpoint_retry(cards, route, history, monkeypatch, scope):
    tombstones.accept_deletion(cards.uid, 'gone', owes=scope)
    job = _job(cards, scope)
    accepted = job.get().to_dict()['accepted_at']
    with monkeypatch.context() as fault:
        fault.setattr(review_history, 'RUNNER_PAGES', 0)
        fault.setattr(tombstones, 'save_history_cursor', _unavailable)
        with pytest.raises(tombstones.SourcesUndecided):
            _run_erasures(monkeypatch, route, passes=1)
    assert _present(history) == [True, True]
    assert job.get().to_dict()['accepted_at'] == accepted
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert not job.get().exists and _present(history) == [False, False]


def test_repeat_during_contention(cards, route, history, monkeypatch):
    _mark(cards, delete_scope=FULL.value)
    with legal_holds.destructive_operation_gate(cards.uid, firestore_client=cards.client):
        assert _delete(route).status_code == 204
        assert _present(history) == [True, True]
        assert _job(cards).get().exists
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert _present(history) == [False, False]


def test_repeat_does_not_acquire(cards, route, history, monkeypatch):
    _mark(cards, delete_scope=FULL.value)
    real = legal_holds._acquire_destructive_operation_transaction

    def delayed(*args, **kwargs):
        real(*args, **kwargs)
        raise DeadlineExceeded('synthetic')

    with monkeypatch.context() as fault:
        fault.setattr(legal_holds, '_acquire_destructive_operation_transaction', delayed)
        assert _delete(route).status_code == 204
    gate = cards.client.document(f'legal_hold_deletion_gates/{cards.uid}').get().to_dict() or {}
    assert gate.get('state') != 'running'
    assert _job(cards).get().exists
    assert _delete(route, 'kept').headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert all(not ref.get().exists for pair in history.values() for ref in pair)


def test_repeat_requires_a_durable_job(cards, route, history, monkeypatch):
    _mark(cards, delete_scope=FULL.value)
    with monkeypatch.context() as fault:
        fault.setattr(review_history, 'REQUEST_PAGES', 0)
        fault.setattr(tombstones, 'save_history_cursor', _unavailable)
        fault.setattr(tombstones, 'accept_deletion', _unavailable)
        response = _delete(route)
    assert (response.status_code, response.json()) == (409, {'detail': 'account_gate_busy'})
    assert response.headers['retry-after'] == '2'
    assert not _job(cards).get().exists and _present(history) == [True, True]
    assert _delete(route).status_code == 204
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert _present(history) == [False, False]


def test_repeat_and_duplicate_delivery_during_a_page(cards, route, history, monkeypatch):
    _mark(cards, delete_scope=FULL.value)
    assert _delete(route).status_code == 204
    job = _job(cards)
    generation, _ = jobs.claim_dispatch(job.id, collection=FULL.collection, now=jobs._now() + timedelta(hours=2))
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
            assert _delete(route).status_code == 204
            assert job.get().to_dict() == before and _present(history) == [True, True]
        finally:
            resume.set()
        assert first.result(timeout=30) == 'erased'
    assert not job.get().exists and _present(history) == [False, False]


@pytest.mark.parametrize('scope', [FULL, PARTIAL])
def test_accepted_repeat_uses_the_active_job(cards, route, history, scope, monkeypatch, developer_delete):
    tombstones.accept_deletion(cards.uid, 'gone', owes=scope)
    job = _job(cards, scope)
    original = job.get()
    if scope is FULL:
        assert _delete(route).headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    else:
        assert developer_delete() == {'success': True}
    assert job.get().update_time == original.update_time and _present(history) == [True, True]
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert not job.get().exists and _present(history) == [False, False]


def test_checkpoint_requires_owner_authority(cards, route, history, monkeypatch):
    tombstones.accept_deletion(cards.uid, 'gone', owes=FULL)
    job = _job(cards)
    job.update({CURSOR: {'collection': 0}})
    _mark(cards)
    initial = job.get().to_dict()
    with pytest.raises(tombstones.SourcesUndecided):
        _run_erasures(monkeypatch, route, passes=1)
    assert _present(history) == [True, True]
    assert job.get().to_dict()['accepted_at'] == initial['accepted_at']
    _mark(cards, delete_scope=FULL.value)
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert not job.get().exists and _present(history) == [False, False]


def test_repeat_checks_a_committed_checkpoint(cards, route, history, monkeypatch):
    _mark(cards, delete_scope=FULL.value)
    save = tombstones.save_history_cursor

    def lose_reply(*args, **kwargs):
        save(*args, **kwargs)
        raise DeadlineExceeded('synthetic')

    with monkeypatch.context() as fault:
        fault.setattr(tombstones, 'save_history_cursor', lose_reply)
        assert _delete(route).status_code == 204
    assert _job(cards).get().exists and _present(history) == [True, True]
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert _present(history) == [False, False]
