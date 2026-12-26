"""Edit-journal entries go with their conversation, on the real delete route and a real Firestore. Invented data only."""

from datetime import datetime, timezone

from google.cloud import firestore
import pytest

from database import batch_pipeline_purge, conversations, legal_holds, review_changes, review_store
from database import review_transcript_changes, user_data_deletion
from database import users as users_db
from database.review_overlay_merge import transfer
from models.review import ReviewChange
from tests.integration.test_card_delete_atomic_firestore import _delete, _hold
from tests.integration.test_conversation_batch_purge_emulator import (  # noqa: F401
    _drain_erasures,
    plane,
    route,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def owner(plane, monkeypatch):
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr(review_store, 'require_enabled', lambda uid: None)
    for cid in ('gone', 'kept'):
        _conversation(plane, cid)
    return plane


def _user(owner):
    return owner.client.collection('users').document(owner.uid)


def _conversation(owner, cid, segments=None):
    row = {
        'id': cid,
        'status': 'completed',
        'data_protection_level': 'enhanced',
        'started_at': datetime(2026, 12, 20, 12, tzinfo=timezone.utc),
        'transcript_segments': segments
        or [{'id': 'line-' + cid, 'start': 0, 'end': 4, 'text': 'Invented line of ' + cid}],
    }
    encoded = conversations.encode_conversation_for_write(owner.uid, row, 'enhanced')
    _user(owner).collection('conversations').document(cid).set(encoded)


def _edit(owner, cid, text='Changed line.'):
    assert review_transcript_changes.edit_user_segment(owner.uid, cid, 'line-' + cid, text) == 'ok'


def _merge(owner):
    lines = [
        {'id': 'line-' + cid, 'start': start, 'end': start + 4, 'text': 'Invented line of ' + cid}
        for cid, start in (('gone', 0), ('kept', 60))
    ]
    _conversation(owner, 'merged', lines)
    assert transfer(owner.uid, ['gone', 'kept'], 'merged', firestore_client=owner.client)
    for cid in ('gone', 'kept'):
        conversations.delete_conversation(owner.uid, cid, merged_into='merged')


def _without_ids(owner):
    """Entries as they were stored before they named their conversation."""
    for snapshot in _user(owner).collection('review_changes').stream():
        snapshot.reference.update({'conversation_ids': firestore.DELETE_FIELD})


def _retitle(owner, cid):
    change = ReviewChange(
        change_id='title-' + cid, kind='title_conversation', title='Title', created_at=datetime.now(timezone.utc)
    )
    edit = review_changes.AgentEdit(
        collection='conversations', document_id=cid, patch={'structured.title': 'Invented title'}
    )
    review_changes.record_agent_change(owner.uid, change, [edit], edit_key='agent:title:' + cid)


def _journal(owner):
    """The conversation and the change id of each transcript entry, and the change id of each other entry."""
    lines, others = {}, set()
    for snapshot in _user(owner).collection('review_changes').stream():
        row = review_store.require_doc(owner.uid, snapshot.to_dict())
        if 'transcript_overlay' in row:
            lines[row['transcript_overlay']['conversation_id']] = row['change']['change_id']
        else:
            others.add(row['change']['change_id'])
    return lines, others


def _line(owner, cid, index=0):
    return conversations.get_conversation(owner.uid, cid)['transcript_segments'][index]['text']


@pytest.mark.parametrize('cascade', [True, False])
def test_a_deleted_conversation_takes_its_entries_and_leaves_the_others(owner, route, cascade):
    for cid in ('gone', 'kept'):
        _edit(owner, cid)
        _retitle(owner, cid)

    assert _delete(route, cascade=cascade).status_code == 204

    lines, others = _journal(owner)
    assert set(lines) == {'kept'} and others == {'title-kept'}
    assert not _user(owner).collection('transcript_corrections').document('gone').get().exists
    review_changes.set_undone(owner.uid, lines['kept'], True)
    assert _line(owner, 'kept') == 'Invented line of kept'


def test_a_line_edit_without_a_stored_id_goes_too(owner, route):
    for cid in ('gone', 'kept'):
        _edit(owner, cid)
    _without_ids(owner)
    assert _delete(route).status_code == 204
    assert set(_journal(owner)[0]) == {'kept'}


@pytest.mark.parametrize('stored_id', [True, False])
def test_a_line_edit_moves_with_a_merge(owner, stored_id):
    _edit(owner, 'gone')
    if not stored_id:
        _without_ids(owner)
    _merge(owner)
    rows = [row.to_dict() for row in _user(owner).collection('review_changes').stream()]
    assert [row['conversation_ids'] for row in rows] == [['merged']]


def test_an_undone_edit_goes_too(owner, route):
    _edit(owner, 'gone')
    review_changes.set_undone(owner.uid, _journal(owner)[0]['gone'], True)
    assert _delete(route).status_code == 204
    assert _journal(owner) == ({}, set())


def test_a_legal_hold_keeps_the_entries_until_its_release(owner, route, monkeypatch):
    _edit(owner, 'gone')
    _retitle(owner, 'gone')
    before = [row.to_dict() for row in _user(owner).collection('review_changes').stream()]
    _hold(owner)
    assert _delete(route).headers['X-Omi-Delete-Outcome'] == 'held_deferred'
    assert set(_drain_erasures(monkeypatch, route, passes=2)) == {'held'}
    assert [row.to_dict() for row in _user(owner).collection('review_changes').stream()] == before

    _hold(owner, active=False)
    assert 'erased' in _drain_erasures(monkeypatch, route)
    assert _journal(owner) == ({}, set())


def test_a_merge_moves_the_entries_and_undo_still_works(owner):
    _edit(owner, 'gone')
    _retitle(owner, 'gone')
    _merge(owner)

    entries, others = _journal(owner)
    assert set(entries) == {'merged'} and others == {'title-gone'}
    assert _line(owner, 'merged') == 'Changed line.'
    review_changes.set_undone(owner.uid, entries['merged'], True)
    assert _line(owner, 'merged') == 'Invented line of gone'

    conversations.delete_conversation(owner.uid, 'merged')
    assert _journal(owner) == ({}, set())


def test_a_failed_removal_is_finished_by_the_next_attempt(owner, monkeypatch):
    _edit(owner, 'gone')
    release = conversations.review_journal_erasure.release_conversation

    def unavailable(*_args, **_kwargs):
        raise RuntimeError('store unavailable')

    monkeypatch.setattr(conversations.review_journal_erasure, 'release_conversation', unavailable)
    with pytest.raises(RuntimeError, match='store unavailable'):
        conversations.delete_conversation(owner.uid, 'gone')
    assert set(_journal(owner)[0]) == {'gone'}

    monkeypatch.setattr(conversations.review_journal_erasure, 'release_conversation', release)
    conversations.delete_conversation(owner.uid, 'gone')
    assert _journal(owner) == ({}, set())


def test_unreadable_corrections_do_not_stop_the_deletion(owner, route):
    _edit(owner, 'gone')
    corrections = _user(owner).collection('transcript_corrections').document('gone')
    corrections.set({'source': {'review_encrypted_v1': 'unreadable'}})
    assert _delete(route).status_code == 204
    assert not corrections.get().exists
    assert _journal(owner) == ({}, set())
    assert not _user(owner).collection('conversations').document('gone').get().exists


def test_deleting_the_account_removes_every_entry(owner, monkeypatch):
    # Cloud Storage and Redis steps of the wipe; this owner has nothing there.
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda _uid: None)
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_args: None)
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda *_args: None)
    _edit(owner, 'gone')
    _retitle(owner, 'kept')
    assert users_db.delete_user_data(owner.uid, preserved_plugin_app_ids=None)['status'] == 'ok'
    assert list(_user(owner).collections()) == []


def test_a_legal_hold_stops_the_account_deletion_before_the_entries(owner):
    from services.users import account_deletion

    _edit(owner, 'gone')
    _hold(owner)
    with pytest.raises(legal_holds.LegalHoldActive):
        account_deletion.start_account_deletion(owner.uid)
    assert set(_journal(owner)[0]) == {'gone'}
