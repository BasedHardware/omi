"""A delete and the upload of the same recording's text, committed at the same moment on a real database.

Run: firebase emulators:exec --only firestore --project demo-text-replay \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-text-replay ENCRYPTION_SECRET=<32 characters or more> \\
      .venv/bin/python -m pytest tests/integration/test_recording_text_replay_emulator.py"
"""

import os
import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import zlib

from fastapi import HTTPException
from google.cloud import firestore
import pytest

from database import _client, conversation_tombstones, folders, legal_holds, review_store, review_transcript_changes
from database import conversations as conversations_db
from database.recording_text_replay import RecordingTextRefused, removed_speech
from models.agent_edit import HarnessEdit
from utils.agent_capabilities import tools
from utils.conversations import deleted_upload, lifecycle
from utils.metrics import OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL
from utils.speaker_assignment_teaching import commit_manual_assignment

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


OPENING = {'id': 'one', 'text': 'opening', 'start': 0.0, 'end': 5.0, 'is_user': False}
ENDING = {'id': 'two', 'text': 'ending', 'start': 70.0, 'end': 75.0, 'is_user': False}


def upload(user, *passages, status='processing', sent_as='recording', **fields):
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
            'external_data': {
                'from_segments_client_session_id': sent_as,
                'from_segments_claimed_at': datetime.now(timezone.utc),
            },
            **fields,
        },
    )


def publish(user):
    return conversations_db.persist_processing_result_with_lifecycle(
        user.id, {'id': 'upload', 'status': 'completed', 'structured': {'title': 'Synthetic', 'overview': ''}}
    )


def continue_recording(user, key='recording'):
    """The server went on with the client's ``session`` in this conversation."""
    external = {'external_data.recording_origin_id': 'session', 'external_data.recording_session_id': 'generated'}
    user.collection('conversations').document(key).update(external)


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
    assert deleted_upload.without_removed_words(user.id, row, 'recording') is row


@pytest.mark.parametrize('sent_as', ['recording', 'session'], ids=['same_id', 'continued'])
def test_a_delete_between_the_check_and_the_write_is_never_missed(user, monkeypatch, sent_as):
    """The delete starts once the upload has read the recording, and either waits for it or makes it start over."""
    continue_recording(user)
    real, deletes = conversations_db.require_untouched, []

    def checked(*args):
        real(*args)
        if not deletes:
            deletes.append(threading.Thread(target=delete_card, args=(user,)))
            deletes[0].start()
            deletes[0].join(2)

    monkeypatch.setattr(conversations_db, 'require_untouched', checked)
    try:
        written = upload(user, sent_as=sent_as)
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


def by_hand(user, change):
    """What a person can do to a conversation that the phone shows before its notes are written."""
    uid, client = user.id, _client.get_firestore_client()
    if change == 'title':
        conversations_db.update_conversation_title(uid, 'upload', 'Mine')
    elif change == 'word':
        edited = review_transcript_changes.edit_user_segment(uid, 'upload', 'two', 'Mine', firestore_client=client)
        assert edited == 'ok'
    elif change == 'speaker':
        assert commit_manual_assignment(uid, 'upload', person_id=None, is_user=True, segment_ids=['two'])
    elif change == 'folder':
        user.collection('folders').document('work').set({'id': 'work', 'name': 'Work'})
        assert folders.move_conversation_to_folder(uid, 'upload', 'work', firestore_client=client)
    elif change == 'star':
        conversations_db.set_conversation_starred(uid, 'upload', True)
    elif change == 'link':
        conversations_db.set_conversation_visibility(uid, 'upload', 'shared')
    elif change == 'task':
        conversations_db.update_conversation_action_items(uid, 'upload', [{'description': 'Mine', 'completed': False}])
    elif change == 'event':
        conversations_db.update_conversation_events(uid, 'upload', [])
    elif change == 'meeting':
        conversations_db.update_conversation(uid, 'upload', {'calendar_event': {'event_id': 'x', 'title': 'Mine'}})


CHANGES = ['title', 'word', 'speaker', 'folder', 'star', 'link', 'task', 'event', 'meeting']


@pytest.fixture
def quiet(monkeypatch):
    for name in ('_sync_search', 'sync_conversations', 'sync_transcript_chunks'):
        monkeypatch.setattr(review_transcript_changes, name, lambda *_, **__: None)
    monkeypatch.setattr(conversations_db, '_sync_conversation_search_index', lambda *_: None)
    monkeypatch.setattr(conversations_db, 'invalidate_people_stats_cache', lambda *_: None)


@pytest.mark.parametrize('deleted', ['part', 'whole', 'whole_before_marks_named_the_recording'])
def test_words_deleted_where_the_server_went_on_are_not_stored_again(user, deleted):
    continue_recording(user)
    assert upload(user, sent_as='session')
    user.collection('conversations').document('upload').delete()

    if deleted == 'part':
        delete_card(user)
    else:
        continue_recording(user, 'card')
        delete_card(user)
        user.collection('conversations').document('card').delete()
        user.collection('conversations').document('recording').delete()
        mark = user.collection('deleted_conversations').document('card')
        assert mark.get().get('recording_origin_id') == 'session'
        if deleted != 'whole':
            mark.update({'recording_origin_id': firestore.DELETE_FIELD})
            pointer = {'conversation_id': 'card', 'recording_session_id': 'generated'}
            user.collection('recording_sessions').document('session').set({'live_continuation': pointer})

    with pytest.raises(RecordingTextRefused):
        upload(user, sent_as='session')
    assert upload(user, sent_as='another-session')


def retry(user):
    """The next attempt at a text whose job didn't start."""
    row = conversations_db.get_conversation(user.id, 'upload')
    return row, deleted_upload.without_removed_words(user.id, row, 'recording')


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_a_text_nobody_used_yet_only_loses_the_words_removed_since(user, quiet, level):
    user.update({'data_protection_level': level})
    assert upload(user, status='in_progress', data_protection_level=level, language='en')
    before = stored(user)
    row, same = retry(user)
    assert same is row and stored(user) == before

    delete_card(user)
    row, left = retry(user)

    assert left['transcript_segments'] == [row['transcript_segments'][1]]
    assert words(user) == ['ending']
    after = stored(user)
    assert after['external_data'] == {**before['external_data'], 'from_segments_held_back': True}
    changed = {key for key in {*before, *after} if before.get(key) != after.get(key)}
    derived = {'recorded_start', 'has_content', 'home_source_version'}
    assert changed == {'transcript_segments', 'external_data', *derived}

    row, same = retry(user)
    assert same is row and stored(user) == after
    assert lifecycle.admit_processing(user.id, 'upload') and publish(user)
    assert (words(user), stored(user)['status']) == (['ending'], 'completed')


@pytest.mark.parametrize('change', CHANGES)
def test_a_text_its_owner_changed_stays_as_it_is(user, quiet, change):
    assert upload(user, status='in_progress')
    by_hand(user, change)
    changed = stored(user)
    delete_card(user)

    row, same = retry(user)

    assert same is row and stored(user) == changed
    assert words(user) == ['opening', 'Mine' if change == 'word' else 'ending']


@pytest.mark.parametrize('when', ['before', 'during_the_retry'])
def test_a_change_of_the_encryption_never_keeps_words_that_were_deleted(user, quiet, monkeypatch, when):
    """No person did that, so it doesn't make the conversation theirs."""
    assert upload(user, status='in_progress')

    def reencrypt():
        user.update({'data_protection_level': 'enhanced'})
        conversations_db.migrate_conversations_level_batch(user.id, ['upload'], 'enhanced')
        assert isinstance(stored(user)['transcript_segments'], str)

    delete_card(user)
    if when == 'before':
        reencrypt()
    else:
        with monkeypatch.context() as patched:
            real = conversations_db.update_conversation_segments
            patched.setattr(
                conversations_db, 'update_conversation_segments', lambda *a, **k: (reencrypt(), real(*a, **k))[1]
            )
            with pytest.raises(HTTPException) as answer:
                retry(user)
            assert (answer.value.status_code, words(user)) == (503, ['opening', 'ending'])

    retry(user)

    assert words(user) == ['ending']
    row = stored(user)
    assert (row['data_protection_level'], type(row['transcript_segments'])) == ('enhanced', str)


@pytest.mark.parametrize('status', ['in_progress', 'completed'])
def test_a_part_its_owner_cut_out_of_this_very_conversation_stays_cut(user, quiet, status):
    """The stored text is a recording itself. A card made from it was deleted, and then the Mac asks again."""
    middle = START + timedelta(seconds=30)
    claims = [
        {'conversation_id': 'first', 'start': SPAN['start'], 'end': middle},
        {'conversation_id': 'rest', 'start': middle, 'end': SPAN['end']},
    ]
    assert upload(user, status=status, recording=True, claims=claims)
    card = {
        'id': 'first',
        'status': 'completed',
        'v3_derived': True,
        'v3_recording_ids': ['upload'],
        'created_at': START,
    }
    user.collection('conversations').document('first').set(
        {**card, 'started_at': SPAN['start'], 'finished_at': middle, 'data_protection_level': 'standard'}
    )
    conversation_tombstones.accept_deletion(user.id, 'first')
    cut = stored(user)
    [removed] = [*(cut.get('deleted_spans') or []), *(cut.get('send_blocked_spans') or [])]
    assert (removed['start'], removed['end']) == (SPAN['start'], middle)
    delete_card(user)

    row, same = retry(user)

    assert same is row and stored(user) == cut


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_a_text_with_damaged_corrections_is_counted_and_its_owner_can_delete_it(user, quiet, level):
    assert upload(user, status='in_progress', data_protection_level=level)
    damaged = conversations_db._protect_json_value([{'type': 'title'}], user.id, level)[:-4]
    fields = {'user_corrections': damaged, 'user_corrections_compressed': True}
    user.collection('conversations').document('upload').update(fields)
    counter = OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='left_alone', reason='unreadable')
    before = counter._value.get()

    with pytest.raises((ValueError, zlib.error)), deleted_upload.counted_if_damaged('upload'):
        conversations_db.get_conversation(user.id, 'upload')

    assert counter._value.get() == before + 1
    conversations_db.delete_conversation(user.id, 'upload')
    assert stored(user) is None


@pytest.mark.parametrize('kept_by', ['title', 'word', 'start'])
def test_words_that_a_conversation_kept_go_when_its_owner_deletes_it(user, quiet, kept_by):
    """It kept words that they deleted in another conversation. Deleting this one takes them along for good."""
    assert upload(user, status='in_progress')
    if kept_by == 'start':
        user.collection('conversations').document('upload').update({'processing_admitted_at': START})
    else:
        by_hand(user, kept_by)
    delete_card(user)
    row, same = retry(user)
    assert same is row and 'opening' in words(user)

    conversation_tombstones.accept_deletion(user.id, 'upload')
    conversations_db.delete_conversation(user.id, 'upload')

    assert stored(user) is None
    assert [deleted_upload.deleted_or_merged(user.id, 'upload', 'recording') for _ in range(2)] == ['deleted'] * 2
    assert stored(user) is None


@pytest.mark.parametrize('change', CHANGES)
def test_a_change_between_the_retrys_read_and_its_write_wins(user, quiet, monkeypatch, change):
    assert upload(user, status='in_progress')
    delete_card(user)
    real = conversations_db.update_conversation_segments

    def later(*args, **kwargs):
        by_hand(user, change)
        return real(*args, **kwargs)

    monkeypatch.setattr(conversations_db, 'update_conversation_segments', later)
    with pytest.raises(HTTPException) as answer:
        retry(user)
    assert answer.value.status_code == 503
    assert words(user) == ['opening', 'Mine' if change == 'word' else 'ending']
    row, same = retry(user)
    assert same is row


@pytest.mark.parametrize('change', CHANGES)
def test_a_change_during_the_write_is_never_lost(user, quiet, monkeypatch, change):
    """It starts once the transaction has read the row, and either waits for it or makes it start over."""
    assert upload(user, status='in_progress')
    delete_card(user)
    real, changes = deleted_upload.removed_speech, []

    def checked(client, uid, recording_id, transaction=None):
        removed = real(client, uid, recording_id, transaction)
        if transaction is not None and not changes:
            changes.append(threading.Thread(target=by_hand, args=(user, change)))
            changes[0].start()
            changes[0].join(0.3)
        return removed

    monkeypatch.setattr(deleted_upload, 'removed_speech', checked)
    try:
        retry(user)
        trimmed = True
    except HTTPException as answer:
        assert answer.status_code == 503
        trimmed = False
    changes[0].join(60)
    assert not changes[0].is_alive()

    ending = 'Mine' if change == 'word' else 'ending'
    assert words(user) == ([ending] if trimmed else ['opening', ending])
    row = stored(user)
    kept_change = {
        'title': row.get('user_title') == 'Mine',
        'word': row.get('has_user_transcript_corrections') is True,
        'speaker': bool(row.get('manual_speaker_assignments')),
        'folder': row.get('folder_id') == 'work',
        'star': row.get('starred') is True,
        'link': row.get('visibility') == 'shared',
        'task': bool((row.get('structured') or {}).get('action_items')),
        'event': (row.get('structured') or {}).get('events') == [],
        'meeting': bool(row.get('calendar_event')),
    }
    assert kept_change[change]


@pytest.mark.parametrize('started', [{'status': 'processing'}, {'processing_admitted_at': START}])
def test_a_text_whose_job_started_since_it_was_read_stays(user, quiet, started):
    assert upload(user, status='in_progress')
    read_earlier = conversations_db.get_conversation(user.id, 'upload')
    delete_card(user)
    user.collection('conversations').document('upload').update(started)

    assert deleted_upload.without_removed_words(user.id, read_earlier, 'recording') is read_earlier
    assert words(user) == ['opening', 'ending']


def test_a_job_that_cannot_start_leaves_no_trace_on_the_row(user, quiet, monkeypatch):
    """So the row still counts as unused, and the retry takes out what was removed since."""
    monkeypatch.setenv('LISTEN_FINALIZATION_DISPATCH_MODE', 'cloud_tasks')
    assert upload(user, status='in_progress')
    with pytest.raises(lifecycle.FinalizationDispatchUnavailable):
        lifecycle.request_finalization(user.id, 'upload', has_byok_keys=False, require_cloud_tasks=True)
    row = user.collection('conversations').document('upload').get()
    assert row.create_time == row.update_time

    delete_card(user)
    retry(user)
    assert words(user) == ['ending']


def test_a_text_without_any_word_left_stays_empty_and_refused(user, quiet):
    assert upload(user, OPENING, status='in_progress')
    delete_card(user)
    for _attempt in range(2):
        with pytest.raises(deleted_upload.RecordingTextNotStored):
            retry(user)
        assert words(user) == []


def test_nothing_is_taken_out_during_a_legal_hold(user, quiet):
    assert upload(user, status='in_progress')
    delete_card(user)
    before = stored(user)
    legal_holds.place_legal_hold(user.id, issuer='admin', firestore_client=_client.get_firestore_client())
    with pytest.raises(deleted_upload.RecordingTextNotStored):
        retry(user)
    assert stored(user) == before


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
