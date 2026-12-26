"""A delete and the upload of the same recording's text, committed at the same moment on a real database.

Run: firebase emulators:exec --only firestore --project demo-text-replay \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-text-replay ENCRYPTION_SECRET=<32 characters or more> \\
      .venv/bin/python -m pytest tests/integration/test_recording_text_replay_emulator.py"
"""

import os
import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from database import _client, conversation_tombstones
from database import conversations as conversations_db
from database.recording_text_replay import RecordingTextRefused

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
    rows.document('card').set({'id': 'card', 'v3_derived': True, 'v3_recording_ids': ['recording'], **times})
    try:
        yield user
    finally:
        client.recursive_delete(user)


def upload(user):
    return conversations_db.create_conversation_if_absent_with_lifecycle(
        user.id,
        {
            'id': 'upload',
            'status': 'processing',
            'created_at': START,
            'started_at': SPAN['start'],
            'finished_at': SPAN['end'],
            'data_protection_level': 'standard',
            'transcript_segments': [],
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


def test_the_text_is_stored_and_shown_while_nothing_was_deleted(user):
    assert upload(user)
    assert publish(user)
    assert stored(user)['status'] == 'completed'


def test_a_delete_before_the_upload_stores_nothing(user):
    delete_card(user)

    with pytest.raises(RecordingTextRefused):
        upload(user)
    assert stored(user) is None


def test_a_delete_after_the_upload_keeps_the_text_from_being_shown(user):
    assert upload(user)
    delete_card(user)

    assert not publish(user)
    assert stored(user)['status'] == 'processing'


def test_a_text_that_was_shown_stays_its_owners(user):
    assert upload(user) and publish(user)
    delete_card(user)

    assert publish(user)


@pytest.mark.parametrize('step', [upload, publish], ids=['store', 'show'])
def test_a_delete_between_the_check_and_the_write_is_never_missed(user, monkeypatch, step):
    """The delete starts once the step has read the recording, and either waits for it or makes it start over."""
    if step is publish:
        assert upload(user)
    real, deletes = conversations_db.require_upload_storable, []

    def checked(*args):
        real(*args)
        if not deletes:
            deletes.append(threading.Thread(target=delete_card, args=(user,)))
            deletes[0].start()
            deletes[0].join(2)

    monkeypatch.setattr(conversations_db, 'require_upload_storable', checked)
    try:
        written = step(user)
    except RecordingTextRefused:
        written = False
    deletes[0].join(60)
    assert not deletes[0].is_alive()

    recording, row = stored(user, 'recording'), stored(user)
    assert recording['send_blocked_spans']
    # Whichever committed first, no text is on show that was written after the delete.
    order = conversation_tombstones.db.collection('users').document(user.id)
    marked = order.collection('deleted_conversations').document('card').get().create_time
    if written:
        assert order.collection('conversations').document('upload').get().update_time <= marked
    else:
        assert row is None or row['status'] == 'processing'
