"""A delete and the upload of the same recording's text, committed at the same moment on a real database.

Run: firebase emulators:exec --only firestore --project demo-text-replay \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-text-replay ENCRYPTION_SECRET=<32 characters or more> \\
      .venv/bin/python -m pytest tests/integration/test_recording_text_replay_emulator.py"
"""

import os
import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException
import pytest

from database import _client, conversation_tombstones, review_store, review_transcript_changes
from database import conversations as conversations_db
from database.recording_text_replay import RecordingTextRefused, removed_speech
from models.agent_edit import HarnessEdit
from utils.agent_capabilities import tools
from utils.conversations import deleted_upload

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
SPAN = {'start': START, 'end': START + timedelta(seconds=60)}


@pytest.fixture
def user():
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('requires a loopback Firestore emulator')
    client = _client.get_firestore_client()
    user = client.collection('users').document('text-replay-' + uuid4().hex[:12])
    user.set({'time_zone': 'UTC', 'data_protection_level': 'standard'})
    times = {'started_at': SPAN['start'], 'finished_at': SPAN['end'], 'created_at': START, 'status': 'completed'}
    rows = user.collection('conversations')
    rows.document('recording').set(
        {'id': 'recording', 'recording': True, 'claims': [{'conversation_id': 'card', **SPAN}], **times}
    )
    segments = [{'id': 'first', 'text': 'Hi Jon', 'start': 0.0, 'end': 1.0, 'speaker': 'SPEAKER_00', 'is_user': True}]
    card = {'id': 'card', 'v3_derived': True, 'v3_recording_ids': ['recording'], 'transcript_segments': segments}
    rows.document('card').set({**card, **times})
    try:
        yield user
    finally:
        client.recursive_delete(user)


OPENING = {'id': 'one', 'text': 'opening', 'start': 0.0, 'end': 5.0}
ENDING = {'id': 'two', 'text': 'ending', 'start': 70.0, 'end': 75.0}


def upload(user, *passages, status='processing'):
    return conversations_db.create_conversation_if_absent_with_lifecycle(
        user.id,
        {
            'id': 'upload',
            'status': status,
            'created_at': START,
            'started_at': SPAN['start'],
            'finished_at': SPAN['end'],
            'data_protection_level': 'standard',
            'transcript_segments': [dict(passage) for passage in passages or (OPENING, ENDING)],
            'external_data': {'from_segments_client_session_id': 'recording'},
        },
    )


def publish(user):
    return conversations_db.persist_processing_result_with_lifecycle(
        user.id, {'id': 'upload', 'status': 'completed', 'structured': {'title': 'Synthetic', 'overview': ''}}
    )


def delete_card(user):
    conversation_tombstones.accept_deletion(user.id, 'card')


def stored(user, key='upload'):
    return user.collection('conversations').document(key).get().to_dict()


def kept(user):
    client = _client.get_firestore_client()
    return [passage for passage in (OPENING, ENDING) if removed_speech(client, user.id, 'recording').spares(passage)]


def words(user):
    row = conversations_db.get_conversation(user.id, 'upload')
    return row and [passage['text'] for passage in row['transcript_segments']]


def test_the_whole_text_is_stored_while_nothing_was_deleted(user):
    assert kept(user) == [OPENING, ENDING]
    assert upload(user) and publish(user)
    assert words(user) == ['opening', 'ending']


def test_after_a_delete_only_the_other_words_can_be_stored(user):
    delete_card(user)

    assert kept(user) == [ENDING]
    with pytest.raises(RecordingTextRefused):
        upload(user)
    assert stored(user) is None
    assert upload(user, ENDING)
    assert words(user) == ['ending']


def test_deleting_one_card_never_touches_the_other_card_of_the_same_sound(user):
    """The upload is in the list from the moment it is stored, also while its notes are written."""
    assert upload(user)
    conversations_db.update_conversation(user.id, 'upload', {'user_title': 'Edited'})
    delete_card(user)

    assert publish(user)
    row = stored(user)
    assert (row['status'], row['user_title'], row.get('deleted')) == ('completed', 'Edited', None)
    assert words(user) == ['opening', 'ending']
    assert deleted_upload.forget_outdated_text(user.id, row, 'recording') is False


def test_a_delete_between_the_check_and_the_write_is_never_missed(user, monkeypatch):
    """The delete starts once the upload has read the recording, and either waits for it or makes it start over."""
    real, deletes = conversations_db.require_untouched, []

    def checked(*args):
        real(*args)
        if not deletes:
            deletes.append(threading.Thread(target=delete_card, args=(user,)))
            deletes[0].start()
            deletes[0].join(2)

    monkeypatch.setattr(conversations_db, 'require_untouched', checked)
    try:
        written = upload(user)
    except RecordingTextRefused:
        written = False
    deletes[0].join(60)
    assert not deletes[0].is_alive()

    assert stored(user, 'recording')['send_blocked_spans']
    row = user.collection('conversations').document('upload').get()
    marked = user.collection('deleted_conversations').document('card').get().create_time
    assert row.exists is bool(written)
    # Whichever committed first, no text was written after the delete.
    assert not written or row.update_time <= marked


@pytest.fixture
def no_hold(monkeypatch):
    monkeypatch.setattr(deleted_upload, 'assert_account_deletion_permitted', lambda _uid: None)
    monkeypatch.setattr(deleted_upload, 'sync_conversation_index_after_write', lambda *_: None)


def test_a_text_that_never_came_into_the_list_is_erased_once_it_is_outdated(user, no_hold):
    assert upload(user, status='in_progress')
    row = conversations_db.get_conversation(user.id, 'upload')
    assert deleted_upload.forget_outdated_text(user.id, row, 'recording') is False

    delete_card(user)
    assert deleted_upload.forget_outdated_text(user.id, row, 'recording') is True
    assert stored(user) is None


@pytest.mark.parametrize('started', [{'status': 'processing'}, {'processing_admitted_at': START}])
def test_a_text_whose_job_started_since_it_was_read_is_not_erased(user, no_hold, started):
    assert upload(user, status='in_progress')
    read_earlier = conversations_db.get_conversation(user.id, 'upload')
    delete_card(user)
    user.collection('conversations').document('upload').update(started)

    with pytest.raises(HTTPException) as answer:
        deleted_upload.forget_outdated_text(user.id, read_earlier, 'recording')
    assert answer.value.status_code == 503
    assert words(user) == ['opening', 'ending']


def test_a_text_sent_long_after_its_recording_changes_nothing_its_owner_did(user, monkeypatch):
    """One conversation of the recording was deleted since, one corrected, and one left alone."""
    for name in ('_sync_search', 'sync_conversations', 'sync_transcript_chunks'):
        monkeypatch.setattr(review_transcript_changes, name, lambda *_, **__: None)
    client, rows = _client.get_firestore_client(), user.collection('conversations')
    parts = {'card': 0, 'corrected': 60, 'kept': 120}
    spans = {
        key: {'start': START + timedelta(seconds=at), 'end': START + timedelta(seconds=at + 60)}
        for key, at in parts.items()
    }
    claims = [{'conversation_id': key, **span} for key, span in spans.items()]
    rows.document('recording').update({'claims': claims, 'finished_at': spans['kept']['end']})
    for key in ('corrected', 'kept'):
        times = {'started_at': spans[key]['start'], 'finished_at': spans[key]['end']}
        rows.document(key).set({**stored(user, 'card'), 'id': key, **times})
    delete_card(user)
    edited = review_transcript_changes.edit_user_segment(
        user.id, 'corrected', 'first', 'Hi John', firestore_client=client
    )
    assert edited == 'ok'
    heard = [{'id': key, 'text': key, 'start': at + 5.0, 'end': at + 9.0} for key, at in parts.items()]

    removed = removed_speech(client, user.id, 'recording')
    untouched = [passage for passage in heard if removed.spares(passage)]
    assert [passage['text'] for passage in untouched] == ['kept']
    with pytest.raises(RecordingTextRefused):
        upload(user, *heard)
    assert upload(user, *untouched) and not upload(user, *untouched)
    assert words(user) == ['kept']
    [line] = conversations_db.get_conversation(user.id, 'corrected')['transcript_segments']
    assert line['text'] == 'Hi John'


def test_a_respelled_word_counts_until_its_owner_takes_it_back(user, monkeypatch):
    for name in ('_sync_search', 'sync_conversations', 'sync_transcript_chunks'):
        monkeypatch.setattr(review_transcript_changes, name, lambda *_, **__: None)
    ref = 'conversations/card'
    spelling = {'kind': 'spelling', 'before': 'Jon', 'after': 'John', 'reason': 'Synthetic', 'value': 4}
    edit = HarnessEdit.model_validate({'target': f'{ref}#first', 'evidence': [ref], **spelling})
    card = conversations_db.get_conversation(user.id, 'card')
    assert tools.apply_edit(user.id, edit, {ref: card}, authority='user') == 'applied'
    assert kept(user) == [ENDING]

    [journal] = user.collection('review_changes').stream()
    change = review_store.decode_doc(user.id, journal.to_dict())['change']
    review_transcript_changes.set_undone(user.id, change['change_id'], True)
    assert kept(user) == [OPENING, ENDING]
