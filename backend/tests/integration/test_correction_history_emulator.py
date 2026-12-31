"""Clear correction history when a conversation is deleted."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import review_changes, review_store, review_transcript_changes as edits, users
from database.review_overlay_merge import transfer
from models.review import ReviewItem
from models.speaker_tag_prompts import SpeakerTagPrompt, SpeakerTagPromptKind, SpeakerTagPromptOrigin
from routers import developer
from tests.integration import test_card_delete_atomic_firestore as card_delete
from tests.integration import test_merge_sources_follow_the_delete_firestore as sources
from tests.integration.test_card_delete_atomic_firestore import cards, plane, route
from utils import review
from utils.other import storage

__all__ = ['cards', 'plane', 'route', 'history']

delete_card = card_delete._delete  # pyright: ignore[reportPrivateUsage]
drain_erasures = card_delete._drain_erasures  # pyright: ignore[reportPrivateUsage]
set_hold = card_delete._hold  # pyright: ignore[reportPrivateUsage]
conversation_rows = card_delete._rows  # pyright: ignore[reportPrivateUsage]
run_erasures = sources._run_erasures  # pyright: ignore[reportPrivateUsage]

pytestmark = pytest.mark.integration


@pytest.fixture
def history(cards, monkeypatch):
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr(edits, 'sync_conversations', lambda *a, **kw: None)
    monkeypatch.setattr(edits, 'sync_transcript_chunks', lambda *a, **kw: None)
    uid = cards.uid
    user = review_store.user(uid)
    refs = {}
    for cid in ('gone', 'kept'):
        line = dict(id=cid, text=f'Synthetic {cid} version one', speaker='SPEAKER_01', start=1, end=8)
        conversation_rows(cards).document(cid).update({'transcript_segments': [line], 'discarded': False})
        assert edits.edit_user_segment(uid, cid, cid, f'Synthetic {cid} version two') == 'ok'
        key = review_changes.list_changes(uid).changes[0].change_id
        prompt = SpeakerTagPrompt(
            id=cid,
            kind=SpeakerTagPromptKind.identify,
            origin=SpeakerTagPromptOrigin.unnamed,
            conversation_id=cid,
            speaker_id=1,
            segment_ids=[cid],
            clip_start=1,
            clip_end=8,
            excerpt=f'Synthetic {cid} version two',
        )
        item = review._speaker_item(uid, prompt)  # pyright: ignore[reportPrivateUsage]
        assert item and review_store.offer_item(uid, item, prompt.model_dump(mode='python'), 'v1')
        refs[cid] = (
            user.collection('review_changes').document(review_store.safe_id(key)),
            user.collection('review_answers').document(review_store.safe_id(item.item_id)),
        )
        change, question = (review_store.require_doc(uid, ref.get().to_dict()) for ref in refs[cid])
        correction = change['transcript_overlay']['corrections'][0]
        assert (
            correction['before'] == line['text'] and correction['after'] == question['item']['quote'] == prompt.excerpt
        )
    return refs


@pytest.mark.parametrize('retry', [False, True])
def test_clear_correction_history(cards, route, history, retry, monkeypatch):
    snapshots = [ref.get().to_dict() for ref in history['gone']]
    assert delete_card(route).status_code == 204
    assert not conversation_rows(cards).document('gone').get().exists
    if retry:
        for ref, row in zip(history['gone'], snapshots):
            ref.set(row)
        user = review_store.user(cards.uid)
        ledger = user.collection('pipeline_ledger').document('gone')
        fact = user.collection('recording_facts').document('fact')
        ledger.set({'id': 'gone'})
        fact.set({'conversation_id': 'gone'})
        assert delete_card(route).status_code == 204
        assert not ledger.get().exists and not fact.get().exists
        assert 'erased' in drain_erasures(monkeypatch, route)
    assert [ref.get().exists for ref in history['gone']] == [False, False]
    assert all(ref.get().exists for ref in history['kept'])
    key = review_store.require_doc(cards.uid, history['kept'][0].get().to_dict())['change']['change_id']
    assert review_changes.set_undone(cards.uid, key, True).undone


def test_conversation_only(cards, route, history):
    assert delete_card(route, cascade=False).status_code == 204
    assert all(ref.get().exists for ref in history['gone'])


def test_hold_release(cards, route, history, monkeypatch):
    set_hold(cards)
    assert delete_card(route).headers['X-Omi-Delete-Outcome'] == 'held_deferred'
    assert set(drain_erasures(monkeypatch, route, passes=2)) == {'held'}
    assert all(ref.get().exists for ref in history['gone'])
    set_hold(cards, active=False)
    assert 'erased' in drain_erasures(monkeypatch, route)
    assert not any(ref.get().exists for ref in history['gone'])


def test_account_history(cards, history):
    users.delete_user_data(cards.uid)
    assert not any(ref.get().exists for refs in history.values() for ref in refs)


def test_conditional_repeat(cards, route, history, monkeypatch):
    version = conversation_rows(cards).document('gone').get().update_time
    saved = history['gone'][0].get().to_dict()
    assert delete_card(route, revision=version).status_code == 204
    history['gone'][0].set(saved)
    assert delete_card(route, revision=version).headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    assert 'erased' in drain_erasures(monkeypatch, route)
    assert not history['gone'][0].get().exists


def test_merged_history(cards, route, history):
    rows = conversation_rows(cards)
    line = rows.document('gone').get().to_dict()['transcript_segments'][0]
    rows.document('merged').set({'id': 'merged', 'status': 'completed', 'transcript_segments': [line]})
    assert transfer(cards.uid, ['gone'], 'merged')
    ref = history['gone'][0]
    key = review_store.require_doc(cards.uid, ref.get().to_dict())['change']['change_id']
    assert delete_card(route).status_code == 204
    assert review_changes.set_undone(cards.uid, key, True).undone
    assert delete_card(route, 'merged').status_code == 204
    assert not ref.get().exists


def test_question_sources(cards, route, history):
    user = review_store.user(cards.uid)
    saved = review_store.require_doc(cards.uid, history['gone'][1].get().to_dict())
    item = ReviewItem.model_validate(saved['item'])
    proposal = item.model_dump()
    proposal.update(
        kind='spelling',
        item_id='spelling:example',
        speaker=None,
        source_ref='conversations/gone#gone',
        spelling=dict(term_id='term', options=['A', 'B'], allow_custom=True),
    )
    source = {'records': {'conversations/gone': conversation_rows(cards).document('gone').get().to_dict()}}
    spelling = ReviewItem.model_validate(proposal)
    review_store.enqueue_review_proposal(cards.uid, spelling, evidence_version='v1', source=source)
    ref = user.collection('review_proposals').document(review_store.safe_id(spelling.item_id))
    assert ref.get().exists and review_store.offer_item(cards.uid, spelling, source, 'v1')
    assert delete_card(route).status_code == 204
    assert not ref.get().exists and not user.collection('review_answers').document(ref.id).get().exists
    assert not review_store.offer_item(cards.uid, item, saved['source'], 'v2')


def test_owner_agreement(cards, route, history, caplog):
    ref = history['gone'][0]
    saved = review_store.require_doc(cards.uid, ref.get().to_dict())
    saved['transcript_overlay']['corrections'][0]['conversation_id'] = 'kept'
    ref.set(review_store.encode_doc(cards.uid, saved))
    assert delete_card(route).status_code == 204
    assert ref.get().exists
    assert 'undecided=1' in caplog.text


def test_developer_cascade(cards, route, history, monkeypatch):
    monkeypatch.setattr(storage, 'delete_owner_prompt_embedding_cache', MagicMock())
    monkeypatch.setattr(storage, 'delete_privacy_conversation_audio', MagicMock())
    monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
    monkeypatch.setattr(developer.vector_db, 'delete_vector', MagicMock())
    monkeypatch.setattr(developer.vector_db, 'delete_transcript_chunk_vectors', MagicMock())
    monkeypatch.setattr(developer, 'get_developer_memory_default_memory_write_auth_context', MagicMock())
    monkeypatch.setattr(
        developer, 'authorize_memory_external_default_memory_write', lambda *a, **kw: SimpleNamespace(allowed=True)
    )
    auth = developer.ApiKeyAuth(uid=cards.uid, scopes=['conversations:write'])
    ref = history['gone'][0]
    saved = ref.get().to_dict()
    assert developer.delete_conversation_endpoint('gone', cascade=True, uid=auth) == {'success': True}
    assert not any(ref.get().exists for ref in history['gone'])
    ref.set(saved)
    assert developer.delete_conversation_endpoint('gone', cascade=True, uid=auth) == {'success': True}
    assert 'erased' in run_erasures(monkeypatch, route)
    assert not any(ref.get().exists for ref in history['gone'])


def test_repeat_during_hold(cards, route, history, monkeypatch):
    ref = history['gone'][0]
    row = ref.get().to_dict()
    assert delete_card(route).status_code == 204
    ref.set(row)
    set_hold(cards)
    assert delete_card(route).status_code == 204
    assert ref.get().exists
    set_hold(cards, active=False)
    assert 'erased' in drain_erasures(monkeypatch, route)
    assert not ref.get().exists


def test_review_pages(cards, route, history):
    user = review_store.user(cards.uid)
    batch = cards.client.batch()
    for idx in range(101):
        target = 'gone' if idx % 2 == 0 else 'kept'
        ref = user.collection('review_changes').document(f'example{idx}')
        edit = {
            'collection': 'conversations',
            'document_id': target,
            'before': {'transcript_segments': {'value': [{'text': 'Invented example'}]}},
        }
        batch.set(ref, review_store.encode_doc(cards.uid, {'change': {'refs': []}, 'edits': [edit]}))
    batch.commit()
    assert delete_card(route).status_code == 204
    assert {doc.id for doc in user.collection('review_changes').stream()} == {
        history['kept'][0].id,
        *(f'example{idx}' for idx in range(1, 101, 2)),
    }


def test_task_sources(cards, route, history, caplog):
    source = {'evidence_refs': [{'kind': 'conversation', 'id': 'gone'}]}
    question = review._task_item(  # pyright: ignore[reportPrivateUsage]
        cards.uid,
        SimpleNamespace(
            candidate_id='task',
            created_at=datetime.now(timezone.utc),
            evidence_refs=[
                SimpleNamespace(kind=SimpleNamespace(value='conversation'), id='gone', transcript_segment_ids=['gone'])
            ],
            workstream_id=None,
            task_change=SimpleNamespace(description='Plan a trip', due_at=None),
        ),
    )
    assert question.quote and review_store.offer_item(cards.uid, question, source, 'v1')
    mixed = question.model_copy(update={'item_id': 'task:mixed'})
    source['evidence_refs'].append({'kind': 'conversation', 'id': 'kept'})
    assert review_store.offer_item(cards.uid, mixed, source, 'v1')
    assert delete_card(route).status_code == 204
    answers = review_store.user(cards.uid).collection('review_answers')
    assert not answers.document(review_store.safe_id(question.item_id)).get().exists
    assert answers.document(review_store.safe_id(mixed.item_id)).get().exists
    assert 'undecided=1' in caplog.text
