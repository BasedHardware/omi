"""Review ownership and continuation across cascade requests."""

from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import DeadlineExceeded

from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from database import legal_holds, review_history, review_store, users
from database.review_overlay_merge import transfer
from tests.integration.test_correction_history_emulator import (  # noqa: F401
    delete_card,
    drain_erasures,
    conversation_rows,
    cards,
    history,
    plane,
    route,
)
from utils.conversations import merge_conversations

__all__ = ['cards', 'plane', 'route', 'history']

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('shared', [False, True])
def test_merged_question_owner(cards, route, history, shared, caplog):
    rows = conversation_rows(cards)
    line = rows.document('gone').get().to_dict()['transcript_segments'][0]
    rows.document('merged').set({'id': 'merged', 'status': 'completed', 'transcript_segments': [line]})
    assert transfer(cards.uid, ['gone'], 'merged')
    merge_conversations.delete_conversation_with_sync_sources(cards.uid, 'gone', merged_into='merged')
    assert all(ref.get().exists for ref in history['gone'])
    if shared:
        rows.document('kept').update({'external_data.merge_metadata.source_conversation_ids': ['gone']})
    assert delete_card(route, 'merged').status_code == 204
    assert [ref.get().exists for ref in history['gone']] == [False, True]
    assert 'undecided=1' in caplog.text


@pytest.mark.parametrize('shared', [False, True])
@pytest.mark.parametrize('chain', [False, True])
def test_claimed_redirect(cards, route, history, shared, chain, monkeypatch):
    monkeypatch.setattr(merge_conversations, 'delete_conversation_audio_files', MagicMock())
    monkeypatch.setattr(merge_conversations, 'delete_vector', MagicMock())
    user = review_store.user(cards.uid)
    marks = user.collection('deleted_conversations')
    marks.document('prior').set({'sync_merged_into': 'middle' if chain else 'gone', 'kept_by_merge': True})
    if chain:
        marks.document('middle').set({'sync_merged_into': 'gone', 'kept_by_merge': True})
    conversation_rows(cards).document('gone').update({'sync_merged_from': ['prior', 'middle'] if chain else ['prior']})
    if shared:
        conversation_rows(cards).document('kept').update({'sync_merged_from': ['prior']})
    marks.document('kept').set({'sync_merged_into': 'gone'})
    marks.document('loop').set({'sync_merged_into': 'loop'})
    conversation_rows(cards).document('gone').update(
        {'external_data.merge_metadata.source_conversation_ids': ['loop', 'other']}
    )
    saved = review_store.require_doc(cards.uid, history['gone'][1].get().to_dict())
    answers = user.collection('review_answers')
    for key in ('prior', 'loop', 'other'):
        saved['source']['conversation_id'] = saved['item']['speaker']['conversation_id'] = key
        answers.document(key).set(review_store.encode_doc(cards.uid, saved))
    assert delete_card(route).status_code == 204
    assert answers.document('prior').get().exists == shared
    assert all(answers.document(key).get().exists for key in ('loop', 'other'))
    assert all(ref.get().exists for ref in history['kept'])


def test_context_and_mixed_proposal(cards, route, history, caplog):
    user = review_store.user(cards.uid)
    memory = user.collection('review_changes').document('memory')
    proposal = user.collection('review_proposals').document('proposal')
    change = {
        'change': {'refs': [], 'context': {'segments': [{'text': 'Synthetic'}]}},
        'memory_edit': {'memory_id': 'm'},
        'before': {'evidence': [{'conversation_id': 'gone'}, {'conversation_id': 'kept'}]},
    }
    memory.set(review_store.encode_doc(cards.uid, change))
    records = {'conversations/gone': {'id': 'gone'}, 'memories/m': {}}
    queued = {'item': {'kind': 'agent_proposal'}, 'source': {'records': records}, 'status': 'pending'}
    proposal.set(review_store.encode_doc(cards.uid, queued))
    assert delete_card(route).status_code == 204
    assert memory.get().exists and proposal.get().exists
    assert 'undecided=2' in caplog.text


def test_scan_retry(cards, route, history, monkeypatch):
    def unavailable(*args, **kwargs):
        raise DeadlineExceeded('synthetic')

    with monkeypatch.context() as fault:
        fault.setattr(review_history, 'clear', unavailable)
        assert delete_card(route).status_code == 204
        assert not conversation_rows(cards).document('gone').get().exists
        assert all(ref.get().exists for ref in history['gone'])
    assert 'erased' in drain_erasures(monkeypatch, route)
    assert not any(ref.get().exists for ref in history['gone'])
    monkeypatch.setattr(review_history, 'clear', unavailable)
    assert delete_card(route).status_code == 204


def test_busy_on_replay(cards, route, history, monkeypatch):
    ref = history['gone'][0]
    raw = ref.get().to_dict()
    assert delete_card(route).status_code == 204
    ref.set(raw)

    def busy(*args, **kwargs):
        raise legal_holds.DestructiveOperationInProgress('busy')

    with monkeypatch.context() as contention:
        contention.setattr(legal_holds, 'destructive_operation_gate', busy)
        assert delete_card(route).status_code == 204
        assert ref.get().exists
    assert 'erased' in drain_erasures(monkeypatch, route)
    assert not ref.get().exists


@pytest.mark.parametrize('moved', [False, True])
def test_version_change(cards, route, history, monkeypatch, moved):
    original = review_history.conversation_owner
    ref = history['gone'][0]
    replacement = history['kept' if moved else 'gone'][0].get().to_dict()
    changed = False

    def change_once(uid, raw):
        nonlocal changed
        owner = original(uid, raw)
        if owner == 'gone' and not changed:
            changed = True
            ref.set({**replacement, 'revision': 2})
        return owner

    monkeypatch.setattr(review_history, 'conversation_owner', change_once)
    assert delete_card(route).status_code == 204
    assert changed and ref.get().exists == moved
    assert not history['gone'][1].get().exists


def test_resume_after_request(cards, route, history, monkeypatch):
    col = history['gone'][0].parent
    batch = cards.client.batch()
    kept = history['kept'][0].get().to_dict()
    for i in range(200):
        batch.set(col.document(f'prefix{i:03}'), {**kept, 'sequence': i})
    batch.set(col.document('tail'), history['gone'][0].get().to_dict())
    batch.commit()
    seen = []
    original = review_history.conversation_owner

    def observe(uid, raw):
        if 'sequence' in raw:
            seen.append(raw['sequence'])
        return original(uid, raw)

    monkeypatch.setattr(review_history, 'conversation_owner', observe)
    assert delete_card(route).status_code == 204
    assert not conversation_rows(cards).document('gone').get().exists
    assert col.document('tail').get().exists and 0 < len(seen) < 200
    assert jobs.erasure_job_ref(cards.client, cards.uid, 'gone').get().exists
    assert 'erased' in drain_erasures(monkeypatch, route)
    assert seen == list(range(200))
    assert not col.document('tail').get().exists


def test_runner_handoff_and_wipe(cards, route, history, monkeypatch):
    ref = jobs.erasure_job_ref(cards.client, cards.uid, 'gone')
    with monkeypatch.context() as bounded:
        bounded.setattr(review_history, 'REQUEST_PAGES', 1)
        bounded.setattr(review_history, 'RUNNER_PAGES', 1)
        assert delete_card(route).status_code == 204
        assert ref.get().to_dict()['review_history_cursor']['collection'] == 1
        drain_erasures(monkeypatch, route, passes=1)
        assert ref.get().to_dict()['review_history_cursor']['collection'] == 2
    users.delete_user_data(cards.uid)
    drain_erasures(monkeypatch, route)
    assert not ref.get().exists
    assert not any(ref.get().exists for ref in history['kept'])


def test_elapsed_budget(cards, route, history, monkeypatch):
    with monkeypatch.context() as bounded:
        bounded.setattr(review_history, 'REQUEST_SECONDS', 0)
        assert delete_card(route).status_code == 204
        assert not conversation_rows(cards).document('gone').get().exists
        assert all(ref.get().exists for ref in history['gone'])
    assert 'erased' in drain_erasures(monkeypatch, route)
    assert not any(ref.get().exists for ref in history['gone'])


def test_with_memories_cursor(cards, route, history, monkeypatch):

    scope = tombstones.DeleteScope.WITH_MEMORIES
    tombstones.accept_deletion(cards.uid, 'gone', owes=scope)
    job = jobs.erasure_job_ref(cards.client, cards.uid, 'gone', collection=scope.collection)

    def run():
        claim = jobs.claim_dispatch(job.id, collection=scope.collection, now=job.get().to_dict()['due_at'])
        assert claim is not None
        generation, _ = claim
        return jobs.run_erasure_job(
            job.id, generation, erase=route.routes.erase_interrupted_delete, collection=scope.collection
        )

    with monkeypatch.context() as bounded:
        bounded.setattr(review_history, 'RUNNER_PAGES', 1)
        assert run() == 'superseded'
        assert job.get().to_dict()['review_history_cursor']['collection'] == 1
        assert not tombstones.settle_partial_erasure(cards.uid, 'gone', scope=scope)
    assert run() == 'erased'
    assert not job.get().exists
    assert not jobs.erasure_job_ref(cards.client, cards.uid, 'gone').get().exists
    assert not any(ref.get().exists for ref in history['gone'])
    assert all(ref.get().exists for ref in history['kept'])
