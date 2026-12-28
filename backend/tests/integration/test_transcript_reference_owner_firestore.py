"""Synthetic faults through the ordinary update, re-derive and review writers."""

from datetime import datetime, timedelta, timezone

import pytest

from database import (
    conversations,
    conversations_v3_rederive,
    review_changes,
    review_exact_undo,
    transcript_multipart,
    transcript_pointer,
)
from models.review import ReviewChange
from tests.integration.test_conversations_v3_locked_closure_cost_firestore import one_pass, owner  # noqa: F401
from tests.integration.test_v3_multipart_transcript_firestore import turn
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


def test_update_checks_the_reference_before_handling_multipart_storage(harness):
    _, uid, user, _ = harness
    target = user.collection('conversations').document('card')
    target.set({'transcript_segments': manifest('card')})
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch):
        conversations.update_conversation(uid, 'card', {'transcript_segments': manifest('foreign')})


def test_exact_undo_checks_the_row_staged_for_replacement(harness, monkeypatch):
    _, uid, user, _ = harness
    monkeypatch.setattr(review_changes, 'sync_conversations', lambda *a, **kw: None)
    target = user.collection('conversations').document('card')
    target.set({'id': 'card', 'transcript_segments': []})
    change = ReviewChange(change_id='edit', kind='other', title='Synthetic', created_at=NOW)
    edit = review_changes.AgentEdit(
        collection='conversations', document_id='card', patch={'transcript_segments': [{'text': 'edit'}]}
    )
    review_changes.record_agent_change(uid, change, [edit], edit_key='edit', exact_undo=True)
    # Inject a fault in the replacement while the journal patch itself remains valid.
    monkeypatch.setattr(review_exact_undo, 'restored_row', lambda *_: {'transcript_segments': manifest('foreign')})
    before = target.get()
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch):
        review_changes.set_undone(uid, 'edit', True)
    assert target.get().update_time == before.update_time


def test_exact_title_undo_leaves_the_transcript_alone(harness, monkeypatch):
    client, uid, user, _ = harness
    monkeypatch.setattr(review_changes, 'sync_conversations', lambda *a, **kw: None)
    target = user.collection('conversations').document('card')
    original = {'id': 'card', 'structured': {'title': 'original'}, 'transcript_segments': manifest('foreign')}
    target.set(original)
    change = ReviewChange(change_id='edit', kind='other', title='Synthetic', created_at=NOW)
    edit = review_changes.AgentEdit(collection='conversations', document_id='card', patch={'structured.title': 'edit'})
    review_changes.record_agent_change(uid, change, [edit], edit_key='edit', exact_undo=True)
    assert target.get().get('structured.title') == 'edit'
    assert client.post('/v1/review/changes/edit/undo').status_code == 200
    restored = target.get()
    assert restored.get('structured.title') == 'original'
    assert restored.get('transcript_segments') == original['transcript_segments']


@pytest.mark.asyncio
@pytest.mark.parametrize('stale_id', [False, True, 'same_commit'])
async def test_reconcile_retains_the_manifest_and_counts_against_the_document_path(owner, monkeypatch, stale_id):
    client, user = owner
    cards = user.collection('conversations')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', 'all')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
    monkeypatch.setattr(transcript_multipart, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(transcript_multipart, 'INLINE_TARGET', 32 * 1024)
    monkeypatch.setattr(transcript_multipart, '_SEGMENTS_PER_PART', 1)
    started = datetime.now(timezone.utc) - timedelta(hours=5)

    def record(rid, offset, segments):
        at = started + timedelta(seconds=offset)
        cards.document(rid).set(
            {
                'id': rid,
                'started_at': at,
                'finished_at': at + timedelta(seconds=segments[-1]['end']),
                'created_at': at,
                'source': 'omi',
                'status': 'completed',
                'recording': True,
                'data_protection_level': 'enhanced',
                'transcript_segments': segments,
                'v3_pending': True,
                'v3_pending_since': at,
            }
        )

    record('first', 0, [turn(offset, noise_bytes=12_000) for offset in (0, 100, 200, 300)])
    await one_pass(client, user, outline_every=None)
    (card,) = [doc for doc in cards.stream() if doc.id != 'first']
    stored = card.get('transcript_segments')
    assert stored['conversation_id'] == card.id
    if stale_id == 'same_commit':
        # Equal update times pass the revision fence for either document.
        batch = client.batch()
        batch.set(cards.document('older-name'), {'id': 'older-name', 'structured': {'title': 'kept'}})
        batch.update(card.reference, {'id': 'older-name'})
        batch.commit()
        kept = cards.document('older-name').get()
        assert kept.update_time == card.reference.get().update_time
    elif stale_id:
        card.reference.update({'id': 'older-name'})
    else:
        segments = conversations.decode_transcript_segments_verified(user.id, stored, True)
        other = {'id': 'other', 'transcript_segments': segments, 'data_protection_level': 'enhanced'}
        encoded = conversations.encode_conversation_for_write(user.id, other, 'enhanced', allow_offload=False)
        prepared = transcript_multipart.prepare_write(user.id, other, {}, encoded)
        assert prepared is not None
        for key, blob in prepared['writes'].items():
            cards.document('other').collection('transcript_parts').document(key).set({'blob': blob})
        stored = prepared['manifest']
        card.reference.update({'transcript_segments': stored})
    transcript_pointer.clear_memo()
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'off')
    record('near', 303, [turn(0), turn(5)])
    record('later', 3 * 3600, [turn(0), turn(5)])
    metric = transcript_pointer.reference_refusals.labels('builder', 'multipart')
    before = metric._value.get()
    try:
        result = await one_pass(client, user, outline_every=None)
        assert card.reference.get().get('transcript_segments') == stored
        if stale_id:
            # The existing revision fence still wins, without counting a valid reference.
            assert result['result'] == 'raced'
            assert metric._value.get() == before
            assert all(cards.document(rid).get().get('v3_pending') for rid in ('near', 'later'))
            if stale_id == 'same_commit':
                assert cards.document('older-name').get().to_dict() == kept.to_dict()
        else:
            assert result['result'] == 'committed'
            assert metric._value.get() == before + 1
            for rid in ('near', 'later'):
                source = cards.document(rid).get()
                assert source.get('v3_pending') is False
                assert source.get('claims')
                for claim in source.get('claims'):
                    assert rid in cards.document(claim['conversation_id']).get().get('v3_recording_ids')
    finally:
        transcript_pointer.clear_memo()
