"""Reprocess the words the owner sees without replacing the captured speech."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from database import conversations as db, conversations_v3_fence as fence
from database.conversations_v3_fence import ProcessingPersistenceFenced
from database import speaker_resolution_updates
from database.reprocess_input import ReprocessInput
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreSnapshot,
    StrictFirestoreTransaction,
)
from utils.agent_capabilities.transcripts import project
from utils.conversations.speaker_resolution_inputs import transcript_membership
from utils.manual_speaker_assignments import manual_assignment

UID = 'synthetic'
PATH = ('users', UID, 'conversations', 'card')


@pytest.fixture
def store(monkeypatch):
    fake = StrictFirestore()
    fake.rows[PATH] = {
        'id': 'card',
        'status': 'completed',
        'sync_content_revision': 3,
        'data_protection_level': 'standard',
        'structured': {'title': 'Previous'},
        'transcript_segments': [dict(id='one', text='Friday', start=0, end=6, is_user=False)],
        'has_transcript_corrections': True,
        'transcript_correction_overlay': {
            'source': [
                dict(
                    kind='transcript',
                    segment_id='one',
                    segment_index=0,
                    start=0,
                    before='Friday',
                    after='Monday',
                    undone=False,
                )
            ]
        },
    }
    monkeypatch.setattr(db, 'db', fake)
    monkeypatch.setattr(db, '_sync_conversation_search_index', lambda *args: None)
    monkeypatch.setattr(db, 'invalidate_people_stats_cache', lambda *args: None)
    original_set = StrictFirestoreTransaction.set

    def merge_set(self, ref, data, merge=False):
        return original_set(self, ref, {**fake.rows.get(ref.path, {}), **data} if merge else data)

    monkeypatch.setattr(StrictFirestoreTransaction, 'set', merge_set)
    return fake


def prepare(store):
    row = project(UID, deepcopy(store.rows[PATH]))
    words = row['transcript_segments']
    return dict(
        id='card',
        status='completed',
        data_protection_level='standard',
        sync_content_revision=3,
        structured={'title': 'Updated', 'overview': words[0]['text']},
        speaker_resolution={'status': 'resolved', 'input_membership_sha256': transcript_membership(words)},
        transcript_segments=words,
        _reprocess_input=ReprocessInput.capture(UID, row),
    )


def save(payload):
    source = payload.pop('_reprocess_input')
    return db.persist_processing_result_with_lifecycle(UID, payload, reprocess_input=source)


def test_corrected_notes_keep_original_speech_and_original_receipt(store):
    payload = prepare(store)
    assert payload['structured']['overview'] == 'Monday'
    before = deepcopy(store.rows[PATH])
    assert save(payload)
    saved = store.rows[PATH]
    assert saved['structured']['overview'] == 'Monday'
    assert saved['transcript_segments'] == before['transcript_segments']
    assert saved['speaker_resolution']['input_membership_sha256'] == transcript_membership(
        before['transcript_segments']
    )
    assert saved['transcript_correction_overlay'] == before['transcript_correction_overlay']
    assert '_reprocess_input' not in saved


@pytest.mark.parametrize(
    'change', ['edit', 'undo', 'delete', 'piece', 'append', 'replace', 'speaker', 'receipt', 'revision']
)
def test_late_changes_refuse_the_entire_save(store, change):
    payload = prepare(store)
    row = store.rows[PATH]
    if change == 'edit':
        row['transcript_correction_overlay']['source'][0]['after'] = 'Saturday'
    elif change == 'undo':
        row['transcript_correction_overlay']['source'][0]['undone'] = True
    elif change == 'delete':
        del store.rows[PATH]
    elif change == 'piece':
        row['transcript_segments'] = []
    elif change == 'append':
        row['transcript_segments'].append(dict(id='two', text='later', start=7, end=9))
    elif change == 'replace':
        row['transcript_segments'][0]['text'] = 'Different'
    elif change == 'speaker':
        row['manual_speaker_assignments'] = {'segments': {'one': {'person_id': 'changed'}}}
    elif change == 'receipt':
        payload['speaker_resolution']['input_membership_sha256'] = 'other'
    elif change == 'revision':
        row['sync_content_revision'] += 1
    before = deepcopy(store.rows)
    if change in ('delete', 'revision'):
        assert not save(payload)
    else:
        with pytest.raises(ProcessingPersistenceFenced, match='reprocess_input_changed'):
            save(payload)
    assert store.rows == before


def test_first_correction_during_an_unedited_run_refuses_the_save(store):
    row = store.rows[PATH]
    row['has_transcript_corrections'] = False
    payload = prepare(store)
    row['has_transcript_corrections'] = True
    with pytest.raises(ProcessingPersistenceFenced, match="reprocess_input_changed"):
        save(payload)
    assert row['structured']['title'] == 'Previous'


def test_undone_correction_uses_the_capture(store):
    store.rows[PATH]['transcript_correction_overlay']['source'][0]['undone'] = True
    assert save(prepare(store))
    assert store.rows[PATH]['structured']['overview'] == 'Friday'


def test_correction_changes_only_projection_not_the_authority_to_change_speech(store):
    payload = prepare(store)
    source = payload['_reprocess_input']
    assert source.captured != source.projected
    assert source.captured == transcript_membership(store.rows[PATH]['transcript_segments'])
    # A different original cannot be authorized just by projecting the same word.
    different = deepcopy(store.rows[PATH])
    different['transcript_segments'][0]['text'] = 'Thursday'
    different['transcript_correction_overlay']['source'][0]['before'] = 'Thursday'
    payload['_reprocess_input'] = ReprocessInput.capture(UID, project(UID, different))
    assert payload['_reprocess_input'].projected == source.projected
    with pytest.raises(ProcessingPersistenceFenced, match="reprocess_input_changed"):
        save(payload)


def test_edit_receipt_changes_even_if_the_resulting_words_match(store):
    payload = prepare(store)
    store.rows[PATH]['transcript_correction_overlay']['source'][0]['change_id'] = 'new correction'
    with pytest.raises(ProcessingPersistenceFenced, match="reprocess_input_changed"):
        save(payload)


def test_linked_task_and_edited_events_survive_corrected_summary(store):
    payload = prepare(store)
    stored = store.rows[PATH]
    stored['user_events_revision'] = 'owner-cleared'
    stored['structured'].update(action_items=[{'target_task_id': 'linked'}], events=[])
    payload['structured'].update(action_items=[], events=[{'title': 'model'}])
    assert save(payload)
    assert store.rows[PATH]['structured']['action_items'] == [{'target_task_id': 'linked'}]
    assert store.rows[PATH]['structured']['events'] == []


@pytest.mark.parametrize('uid,cid', [('other', 'card'), (UID, 'other')])
def test_other_conversation_cannot_authorize_identical_words(store, uid, cid):
    payload = prepare(store)
    payload['_reprocess_input'] = ReprocessInput.capture(uid, project(UID, dict(store.rows[PATH], id=cid)))
    with pytest.raises(ProcessingPersistenceFenced, match="reprocess_input_changed"):
        save(payload)


def test_legacy_correction_version_checked_inside_transaction(store, monkeypatch):
    from utils.agent_capabilities import transcripts

    overlay = store.rows[PATH].pop('transcript_correction_overlay')
    reads = []

    def load(uid, cid, *, transaction=None, **kwargs):
        assert (uid, cid) == (UID, 'card')
        reads.append(transaction)
        return deepcopy(overlay)

    monkeypatch.setattr(transcripts, 'load_overlay_document', load)
    assert save(prepare(store))
    assert isinstance(reads[-1], StrictFirestoreTransaction)
    payload = prepare(store)
    overlay['source'][0]['change_id'] = 'later'
    with pytest.raises(ProcessingPersistenceFenced, match="reprocess_input_changed"):
        save(payload)
    assert isinstance(reads[-1], StrictFirestoreTransaction)


@pytest.mark.parametrize('corrected', [True, False])
def test_speaker_edit_during_leased_reprocess_keeps_the_live_search_entry(store, monkeypatch, corrected):
    row = store.rows[PATH]
    row.update(v3_derived=True, has_transcript_corrections=corrected)
    row['transcript_segments'][0]['speaker_id'] = 1
    payload = prepare(store)
    segments, receipt, *_ = manual_assignment(row, person_id='owner-choice', is_user=False, speaker_id=1)
    row.update(manual_speaker_assignments=receipt, transcript_segments=segments)
    store.rows[('users', UID, 'conversation_v3_leases', 'summary-card')] = {
        'token': 'lease',
        'until': datetime.now(timezone.utc) + timedelta(minutes=1),
    }
    index = []
    monkeypatch.setattr(db, '_sync_conversation_search_index', lambda *args: index.append(('sync', args)))
    monkeypatch.setattr(db, '_delete_conversation_search_index', lambda *args: index.append(('delete', args)))
    before = deepcopy(store.rows)
    with fence.writer(UID, 'card', 'lease'):
        assert not save(payload)
        assert fence.persistence_declined().reason == 'reprocess_input_changed'
    assert store.rows == before
    assert index == [('sync', (UID, 'card'))]


def test_automatic_speaker_match_does_not_conflict_with_an_ordinary_retry(store, monkeypatch):
    row = store.rows[PATH]
    row.pop('transcript_correction_overlay')
    row['has_transcript_corrections'] = False
    payload = prepare(store)
    at = datetime.now(timezone.utc)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', property(lambda snap: at), raising=False)
    monkeypatch.setattr(speaker_resolution_updates, 'get_firestore_client', lambda: store)
    match = dict(
        id='card', transcript_segments=deepcopy(row['transcript_segments']), speaker_resolution={'status': 'resolved'}
    )
    match['transcript_segments'][0].update(speaker_id=1, person_id='voice-match')
    assert speaker_resolution_updates.persist_speaker_resolution_if_current(UID, match, expected_updated_at=at)
    assert not store.rows[PATH].get('manual_speaker_assignments')
    payload['transcript_segments'][0].update(speaker_id=2, person_id='updated-match')
    assert save(payload)
    assert store.rows[PATH]['structured']['overview'] == 'Friday'
    assert not store.rows[PATH].get('manual_speaker_assignments')


def test_a_transaction_retry_reconsiders_a_removed_task_link(store):
    payload = prepare(store)
    source = payload['_reprocess_input']
    store.rows[PATH]['structured']['action_items'] = [{'description': 'Kept', 'target_task_id': 'link'}]
    assert save(deepcopy(payload) | {'_reprocess_input': source})
    assert source.retained['action_items'][0]['target_task_id'] == 'link'
    store.rows[PATH]['structured']['action_items'] = []
    payload['structured']['action_items'] = [{'description': 'New'}]
    assert save(payload)
    assert 'action_items' not in source.retained
    assert store.rows[PATH]['structured']['action_items'] == [{'description': 'New'}]


@pytest.mark.parametrize('change', ['append', 'replace'])
def test_unedited_speech_without_a_revision_or_speaker_receipt_is_still_fenced(store, change):
    row = store.rows[PATH]
    for key in ('has_transcript_corrections', 'transcript_correction_overlay', 'sync_content_revision'):
        row.pop(key, None)
    payload = prepare(store)
    payload.pop('speaker_resolution')
    payload.pop('sync_content_revision')
    original = deepcopy(row['transcript_segments'])
    if change == 'append':
        original.append(dict(id='two', start=7, end=9, text='fresh words', is_user=False))
    else:
        original[0]['text'] = 'fresh words'
    assert db.update_conversation_segments(UID, 'card', original, firestore_client=store, return_segments=True)
    before = deepcopy(store.rows[PATH])
    assert not before.get('sync_content_revision')
    with pytest.raises(ProcessingPersistenceFenced, match='reprocess_input_changed'):
        save(payload)
    assert store.rows[PATH] == before
