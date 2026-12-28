"""Synthetic faults through the ordinary update, re-derive and review writers."""

import pytest

from database import conversations, conversations_v3_rederive, review_changes, transcript_pointer
from models.review import ReviewChange
from tests.integration.test_review_surface_emulator import NOW, harness  # noqa: F401
from tests.unit.test_transcript_reference_owner import lake, manifest

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    'patch',
    [
        {'id': 'foreign', 'transcript_segments': manifest('foreign')},
        {'transcript_segments': manifest(None)},
        {'`transcript_segments`': manifest('foreign')},
        {'`transcript_segments`.conversation_id': 'foreign'},
        {'transcript_segments.conversation_id': 'foreign'},
        {'transcript_segments.key': lake('foreign')['key']},
    ],
)
def test_update_preserves_original_version(harness, patch):
    _, uid, user, _ = harness
    target = user.collection('conversations').document('card')
    target.set({'id': 'card', 'transcript_segments': [{'text': 'original'}]})
    before = target.get()
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch):
        conversations.update_conversation(uid, 'card', patch)
    assert target.get().update_time == before.update_time


def test_update_rejects_a_well_formed_lake_key_from_another_card(harness):
    _, uid, user, _ = harness
    target = user.collection('conversations').document('card')
    target.set({'transcript_segments': [{'text': 'original'}]})
    pointer = lake('foreign')
    pointer['key'] = pointer['key'].replace('/owner/', f'/{uid}/')
    before = target.get()
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch):
        conversations.update_conversation(uid, 'card', {'transcript_segments': pointer})
    assert target.get().update_time == before.update_time


def test_rederive_undo_refuses_whole_group(harness):
    _, uid, user, db = harness
    cards = user.collection('conversations')
    entries = []
    for cid in ('first', 'second'):
        cards.document(cid).set(
            {'id': cid, 'v3_rederive_live_run': 'run', 'transcript_segments': [{'text': 'original'}]}
        )
        entries.append({'id': cid, 'raw': {'id': cid, 'transcript_segments': []}})
    entries[1]['raw']['transcript_segments'] = manifest('first')
    before = [doc.update_time for doc in cards.stream()]
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch):
        conversations_v3_rederive.undo_live_rederive(uid, [], 'run', entries, firestore_client=db)
    assert [doc.update_time for doc in cards.stream()] == before


def test_review_and_undo_refuse_without_advancing_journal(harness, monkeypatch):
    _, uid, user, _ = harness
    monkeypatch.setattr(review_changes, 'sync_conversations', lambda *a, **kw: None)
    target = user.collection('conversations').document('card')
    patch = {'transcript_segments': {**manifest('foreign'), 'tail': 'encoded'}}
    target.set(patch)
    change = ReviewChange(change_id='edit', kind='other', title='Synthetic', created_at=NOW)
    edit = review_changes.AgentEdit(collection='conversations', document_id='card', patch=patch)
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch):
        review_changes.record_agent_change(uid, change, [edit], edit_key='edit')
    edit.patch = {'transcript_segments': [{'text': 'original'}]}
    review_changes.record_agent_change(uid, change, [edit], edit_key='edit')
    before = target.get()
    journal = next(user.collection('review_changes').stream())
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch):
        review_changes.set_undone(uid, 'edit', True)
    assert target.get().update_time == before.update_time
    assert journal.reference.get().update_time == journal.update_time
