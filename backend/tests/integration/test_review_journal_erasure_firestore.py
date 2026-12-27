"""Edit-journal entries go with their conversation, on the real delete route and a real Firestore. Invented data only."""

from datetime import datetime, timezone
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import NAMESPACE_URL, uuid5

from google.api_core.exceptions import InvalidArgument, ServiceUnavailable
from google.cloud import firestore
import pytest

from database import batch_pipeline_purge, conversation_tombstones, conversations, legal_holds, review_changes
from database import review_store
from database import review_transcript_changes, user_data_deletion
from database import users as users_db
from database.review_overlay_merge import transfer
from models.dream_edit import Term
from models.review import ReviewChange
from tests.integration.test_card_delete_atomic_firestore import _delete, _hold
from tests.integration.test_conversation_batch_purge_emulator import (  # noqa: F401
    _drain_erasures,
    plane,
    route,
)
from utils import encryption
from utils.agent_capabilities import change_view, tools
from utils.conversations import merge_conversations, merge_conversations_job
from utils.other import storage
from utils.other.local_storage import LocalStorageClient

pytestmark = pytest.mark.integration


@pytest.fixture
def owner(plane, monkeypatch, tmp_path):
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr(review_store, 'require_enabled', lambda uid: None)
    monkeypatch.setattr(storage, 'storage_client', LocalStorageClient(tmp_path / 'audio'))
    monkeypatch.setattr(merge_conversations, 'delete_vector', MagicMock())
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


def _go_edit(owner, cid):
    """The rows of a line edit by backend-go (convwritestore/correction.go), which names no conversation in clear."""
    now = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
    stamp, line = {'__review_datetime__': '2026-12-21T12:00:00.123456789Z'}, 'line-' + cid
    change_id = str(uuid5(NAMESPACE_URL, 'go-edit-' + cid))
    texts = {'before': 'Invented line of ' + cid, 'after': 'Changed line.', 'created_at': stamp, 'undone': False}
    correction = {
        **texts,
        **{'segment_id': line, 'legacy_anchor': False, 'conversation_id': cid, 'segment_index': 0, 'start': 0},
        **{'kind': 'transcript', 'source': 'user', 'change_id': change_id, 'depends_on': []},
    }
    change = {
        **texts,
        **{'change_id': change_id, 'kind': 'other', 'edit_kind': 'transcript', 'title': 'Edit transcript'},
        'refs': [{'type': 'conversation', 'id': cid, 'label': None}],
    }
    overlay = {
        **{'conversation_id': cid, 'original_anchor_indices': [0], 'original_fingerprint': '0' * 64},
        **{'corrections': [correction], 'before': {}, 'after': {}},
    }

    def sealed(value):
        return {'review_encrypted_v1': encryption.encrypt(json.dumps(value), owner.uid)}

    source = {'source': sealed([correction])}
    _user(owner).collection('transcript_corrections').document(cid).set(source)
    _user(owner).collection('conversations').document(cid).update(
        {'transcript_correction_overlay': source, 'has_transcript_corrections': True}
    )
    entry = _user(owner).collection('review_changes').document(hashlib.sha256(change_id.encode()).hexdigest())
    row = {'change': sealed(change), 'transcript_overlay': sealed(overlay)}
    entry.create({**row, 'created_at': now, 'edit_key': 'user:transcript:' + change_id})


def _merged_row(owner):
    lines = [
        {'id': 'line-' + cid, 'start': start, 'end': start + 4, 'text': 'Invented line of ' + cid}
        for cid, start in (('gone', 0), ('kept', 60))
    ]
    _conversation(owner, 'merged', lines)
    assert transfer(owner.uid, ['gone', 'kept'], 'merged', firestore_client=owner.client)


def _merge(owner):
    _merged_row(owner)
    for cid in ('gone', 'kept'):
        conversations.delete_conversation(owner.uid, cid, merged_into='merged')


def _without_ids(owner):
    """Entries as they were stored before they named their conversation."""
    for snapshot in _user(owner).collection('review_changes').stream():
        snapshot.reference.update({'conversation_ids': firestore.DELETE_FIELD})


def _retitle(owner, cid, *, cited=()):
    change = ReviewChange(
        change_id='title-' + cid, kind='title_conversation', title='Title', created_at=datetime.now(timezone.utc)
    )
    change.set_evidence_conversations(cited)
    edit = review_changes.AgentEdit(
        collection='conversations', document_id=cid, patch={'structured.title': 'Invented title'}
    )
    review_changes.record_agent_change(owner.uid, change, [edit], edit_key='agent:title:' + cid)


def _learn(owner, *cited):
    """A word that Omi learned from conversations. The entry quotes the first one."""
    records = {'conversations/' + cid: conversations.get_conversation(owner.uid, cid) for cid in cited}
    term = Term(kind='jargon', spelling='Zorblat', evidence=[f'conversations/{cid}#line-{cid}' for cid in cited])
    assert tools.apply_vocabulary(owner.uid, [term], verified=True, records=records) == 'applied'


def _words(owner):
    rows = [row.to_dict() for row in _user(owner).collection('dream_vocabulary').stream()]
    return [term['spelling'] for row in rows for term in review_store.require_doc(owner.uid, row).get('source', [])]


def _says_nothing_about_voice_samples(owner, cid):
    """The merged conversation took over the voice samples of its source. Only its own delete decides about them."""
    mark = _user(owner).collection('deleted_conversations').document(cid).get()
    return mark.exists and conversation_tombstones.ERASES_VOICE_SAMPLES not in mark.to_dict()


def _entries(owner):
    return [row.to_dict() for row in _user(owner).collection('review_changes').stream()]


def _entry_id(owner):
    (snapshot,) = _user(owner).collection('review_changes').stream()
    return snapshot.id


def _fail_once(monkeypatch, *, call):
    """The n-th removal finds the database unavailable. The next ones work."""
    module = conversations.review_journal_erasure
    release, calls = module.release_conversation, []

    def unavailable(*args, **kwargs):
        calls.append(args[1])
        if len(calls) == call:
            raise RuntimeError('store unavailable')
        return release(*args, **kwargs)

    monkeypatch.setattr(module, 'release_conversation', unavailable)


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


def test_a_line_edit_written_by_go_goes_too(owner, route):
    for cid in ('gone', 'kept'):
        _go_edit(owner, cid)
        assert _line(owner, cid) == 'Changed line.'
    assert _delete(route).status_code == 204
    assert set(_journal(owner)[0]) == {'kept'}
    assert not _user(owner).collection('transcript_corrections').document('gone').get().exists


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


@pytest.mark.parametrize('cascade', [True, False])
@pytest.mark.parametrize('call', [1, 2])
def test_a_failed_removal_is_finished_by_the_next_attempt(owner, route, monkeypatch, cascade, call):
    _edit(owner, 'gone')
    _retitle(owner, 'gone')
    _fail_once(monkeypatch, call=call)  # The first removal runs before the conversation row goes, the second after.
    assert _delete(route, cascade=cascade).status_code == 500
    assert _delete(route, cascade=cascade).status_code == 204
    assert _entries(owner) == []
    assert not _user(owner).collection('transcript_corrections').document('gone').get().exists
    assert not _user(owner).collection('conversations').document('gone').get().exists


def test_a_failed_removal_at_a_joined_recording_stops_the_delete(owner, route, monkeypatch):
    _retitle(owner, 'gone')
    rows = _user(owner).collection('conversations')
    rows.document('gone').update({'deleted': True, 'sync_merged_into': 'kept'})
    rows.document('kept').update({'sync_merged_from': ['gone']})
    _fail_once(monkeypatch, call=1)
    assert _delete(route, 'kept').status_code == 500
    assert _delete(route, 'kept').status_code == 204
    assert _entries(owner) == []


def test_a_joined_recording_that_moved_on_keeps_its_entries(owner, route):
    """A merge that stopped half way has pointed it at another conversation, and the old list stays."""
    _retitle(owner, 'gone')
    before = _entries(owner)
    _conversation(owner, 'elsewhere')
    rows = _user(owner).collection('conversations')
    rows.document('gone').update({'deleted': True, 'sync_merged_into': 'elsewhere'})
    for cid in ('kept', 'elsewhere'):
        rows.document(cid).update({'sync_merged_from': ['gone']})
    assert _delete(route, 'kept').status_code == 204
    assert before and _entries(owner) == before
    assert _delete(route, 'elsewhere').status_code == 204
    assert _entries(owner) == []


def _clean_up(owner, monkeypatch, *cited):
    """A merge of both conversations, edited before, that still has to remove its sources."""
    _edit(owner, 'gone')
    _retitle(owner, 'gone')
    _learn(owner, 'gone', *cited)
    _merged_row(owner)
    for cid in ('gone', 'kept'):
        _user(owner).collection('conversations').document(cid).update({'merge_job_id': 'job'})
    monkeypatch.setattr(merge_conversations_job, 'checkpoint', lambda *_args: None)
    monkeypatch.setattr('utils.notification_dispatch.dispatch_merge_completed', lambda *_args: None)
    monkeypatch.setattr(
        merge_conversations,
        'delete_merged_source',
        lambda uid, cid, target, merge_claim=None: conversations.delete_conversation(uid, cid, merged_into=target),
    )
    job = {
        'uid': owner.uid,
        'merge_target_id': 'merged',
        'job_id': 'job',
        'lease_epoch': 1,
        'conversation_ids': ['gone', 'kept'],
    }
    return lambda: merge_conversations_job.resume_source_cleanup(job)


def _interrupted(monkeypatch, resume):
    """The first source is gone, and its entries were not moved."""
    with monkeypatch.context() as lost:
        _fail_once(lost, call=1)
        with pytest.raises(RuntimeError, match='store unavailable'):
            resume()
    return resume


@pytest.mark.parametrize('held', [False, True])
def test_deleting_the_merged_conversation_takes_the_entries_an_interrupted_clean_up_left(
    owner, route, monkeypatch, held
):
    resume = _interrupted(monkeypatch, _clean_up(owner, monkeypatch))
    assert not _user(owner).collection('conversations').document('gone').get().exists
    assert _delete(route, 'merged').status_code == 204
    left = _entries(owner)
    assert any('gone' in row['conversation_ids'] for row in left)
    if held:
        _hold(owner)
    assert resume() and _says_nothing_about_voice_samples(owner, 'gone')
    if held:
        assert set(_drain_erasures(monkeypatch, route, passes=2)) == {'held'}
        assert _entries(owner) == left
        _hold(owner, active=False)
    assert 'erased' in _drain_erasures(monkeypatch, route)
    (entry,) = _entries(owner)
    assert not entry.get('conversation_ids') and 'Invented' not in str(review_store.require_doc(owner.uid, entry))
    assert _words(owner) == ['Zorblat']


@pytest.mark.parametrize('stored_id', [True, False])
def test_a_merged_conversation_deleted_while_the_clean_up_runs_takes_the_entries(owner, route, monkeypatch, stored_id):
    resume = _clean_up(owner, monkeypatch)
    corrections = _user(owner).collection('transcript_corrections').document('gone')
    stored = corrections.get().to_dict()
    if not stored_id:
        _without_ids(owner)
    _interrupted(monkeypatch, resume)
    if not stored_id:
        corrections.set(stored)  # The worker stopped before it removed them.
    read, deleted = conversations.get_conversation, []

    def delete_after_the_read(uid, cid, *args, **kwargs):
        row = read(uid, cid, *args, **kwargs)
        if cid == 'merged' and not deleted:
            deleted.append(cid)
            assert _delete(route, 'merged').status_code == 204
        return row

    monkeypatch.setattr(conversations, 'get_conversation', delete_after_the_read)
    assert resume() and deleted
    _drain_erasures(monkeypatch, route)
    assert not _journal(owner)[0]
    if stored_id:
        assert _says_nothing_about_voice_samples(owner, 'gone')
        (entry,) = _entries(owner)
        assert not entry.get('conversation_ids') and 'Invented' not in str(review_store.require_doc(owner.uid, entry))
    assert _words(owner) == ['Zorblat']


def test_entries_stay_when_the_merged_conversation_is_missing_and_nobody_deleted_it(owner, monkeypatch):
    _interrupted(monkeypatch, _clean_up(owner, monkeypatch))
    before = _entries(owner)
    _user(owner).collection('conversations').document('merged').delete()
    erasure = conversations.review_journal_erasure
    with pytest.raises(erasure.MergedCardGone):
        erasure.release_conversation(owner.uid, 'gone', merged_into='merged', client=owner.client)
    assert _entries(owner) == before


def test_a_line_edit_without_a_stored_id_is_not_given_to_a_merged_conversation_that_is_missing(owner):
    _edit(owner, 'gone')
    _without_ids(owner)
    before = _entries(owner)
    erasure = conversations.review_journal_erasure
    with pytest.raises(erasure.MergedCardGone):
        erasure.release_conversation(owner.uid, 'gone', merged_into='merged', client=owner.client)
    assert _entries(owner) == before


def test_a_legal_hold_stops_a_resumed_clean_up_until_its_release(owner, monkeypatch):
    resume = _interrupted(monkeypatch, _clean_up(owner, monkeypatch))
    entries, rows = _entries(owner), _user(owner).collection('conversations')
    source = rows.document('kept').get().to_dict()
    _hold(owner)
    with pytest.raises(legal_holds.LegalHoldActive):
        resume()
    assert _entries(owner) == entries and rows.document('kept').get().to_dict() == source
    _hold(owner, active=False)
    assert resume()
    assert {tuple(row['conversation_ids']) for row in _entries(owner)} == {('merged',)}
    assert {row.id for row in rows.stream()} == {'merged'}


def test_a_merge_moves_more_entries_than_one_page(owner):
    _many(owner, 'gone', 805)
    _merge(owner)
    assert [row['conversation_ids'] for row in _entries(owner)] == [['merged']] * 805


@pytest.mark.parametrize('deleted', ['other', 'merged'])
def test_an_excerpt_of_a_source_goes_with_the_merged_conversation_only(owner, route, deleted):
    _conversation(owner, 'other')
    _learn(owner, 'gone', 'other')
    _merge(owner)
    assert _delete(route, deleted).status_code == 204
    (entry,) = _entries(owner)
    assert entry['conversation_ids'] == list({'other', 'merged'} - {deleted})
    change = review_store.require_doc(owner.uid, entry)['change']
    assert ('Invented line of gone' in str(change)) is (deleted == 'other')


def test_a_line_edit_without_a_stored_id_goes_after_an_interrupted_clean_up_too(owner, route, monkeypatch):
    resume = _clean_up(owner, monkeypatch)
    corrections = _user(owner).collection('transcript_corrections').document('gone')
    stored = corrections.get().to_dict()
    _without_ids(owner)
    _interrupted(monkeypatch, resume)
    corrections.set(stored)  # The worker stopped before it removed them.
    assert _journal(owner)[0]
    assert _delete(route, 'merged').status_code == 204
    assert resume()
    _drain_erasures(monkeypatch, route)
    assert not _journal(owner)[0]


@pytest.mark.parametrize('deleted', [False, True])
def test_a_resumed_clean_up_leaves_no_entry_at_a_source_that_is_a_redirect(owner, route, monkeypatch, deleted):
    resume = _clean_up(owner, monkeypatch)
    _user(owner).collection('conversations').document('gone').update({'sync_batch_session_id': 'session'})
    _interrupted(monkeypatch, resume)
    assert _user(owner).collection('conversations').document('gone').get().to_dict()['sync_merged_into'] == 'merged'
    if deleted:
        assert _delete(route, 'merged').status_code == 204
        assert resume()
        _drain_erasures(monkeypatch, route)
        (entry,) = _entries(owner)
        assert not entry.get('conversation_ids') and 'Invented' not in str(review_store.require_doc(owner.uid, entry))
        return
    assert resume()
    assert {tuple(row['conversation_ids']) for row in _entries(owner)} == {('merged',)}


def test_an_interrupted_merge_clean_up_moves_the_entries_when_it_resumes(owner, monkeypatch):
    resume = _clean_up(owner, monkeypatch)
    assert _interrupted(monkeypatch, resume)()
    assert {tuple(row['conversation_ids']) for row in _entries(owner)} == {('merged',)}

    conversations.delete_conversation(owner.uid, 'merged')
    (entry,) = _entries(owner)
    assert 'conversation_ids' not in entry or entry['conversation_ids'] == []
    assert 'Invented' not in str(review_store.require_doc(owner.uid, entry))


@pytest.mark.parametrize('edit', [_retitle, _edit])
def test_deleting_a_limitless_import_takes_the_entries(owner, edit):
    _user(owner).collection('conversations').document('gone').update({'imported': True, 'source': 'limitless'})
    edit(owner, 'gone')
    _learn(owner, 'gone')
    edit(owner, 'kept')
    conversations.delete_imported_limitless_conversations(owner.uid, firestore_client=owner.client)
    assert sorted(tuple(row['conversation_ids']) for row in _entries(owner)) == [(), ('kept',)]
    assert 'Invented line of gone' not in str([review_store.require_doc(owner.uid, row) for row in _entries(owner)])


@pytest.mark.parametrize('quoted', ['gone', 'kept'])
def test_an_import_that_is_deleted_in_part_keeps_the_undo_and_the_quotes_of_the_rest(owner, monkeypatch, quoted):
    rows = _user(owner).collection('conversations')
    for cid in ('gone', 'kept'):
        rows.document(cid).update({'imported': True, 'source': 'limitless'})
        _retitle(owner, cid)
    _learn(owner, quoted)
    commit = firestore.Transaction._commit

    def unavailable(self):
        if any(write.delete.endswith('/conversations/kept') for write in self._write_pbs):
            raise ServiceUnavailable('store unavailable')
        return commit(self)

    def delete():
        return conversations.delete_imported_limitless_conversations(
            owner.uid, firestore_client=owner.client, batch_size=1
        )['deleted_ids']

    with monkeypatch.context() as lost:
        lost.setattr(firestore.Transaction, '_commit', unavailable)
        with pytest.raises(ServiceUnavailable):
            delete()
    assert not rows.document('gone').get().exists and rows.document('kept').get().exists
    assert _journal(owner)[1] > {'title-kept'} and 'title-gone' not in _journal(owner)[1]
    text = str([review_store.require_doc(owner.uid, row) for row in _entries(owner)])
    assert 'Invented line of gone' not in text and ('Invented line of kept' in text) is (quoted == 'kept')
    review_changes.set_undone(owner.uid, 'title-kept', True)

    assert delete() == ['kept']
    (entry,) = _entries(owner)
    assert 'Invented' not in str(review_store.require_doc(owner.uid, entry))


def _many(owner, cid, count):
    for start in range(0, count, 400):
        batch = owner.client.batch()
        for i in range(start, min(start + 400, count)):
            ref = _user(owner).collection('review_changes').document(f'{cid}-{i}')
            batch.set(ref, {'conversation_ids': [cid]})
        batch.commit()


def _refuse_a_large_commit(monkeypatch, *, writes):
    """Firestore limits the size of a commit. The emulator takes any."""
    commit = firestore.Transaction._commit

    def limited(self):
        if len(self._write_pbs) > writes:
            raise InvalidArgument('Transaction too big. Decrease transaction size.')
        return commit(self)

    monkeypatch.setattr(firestore.Transaction, '_commit', limited)


@pytest.mark.parametrize('counts', [{'gone': 260, 'kept': 260}, {'gone': 510}])
@pytest.mark.parametrize('limit', [None, 300])
def test_more_entries_than_one_commit_takes_go_with_an_import(owner, monkeypatch, counts, limit):
    rows = _user(owner).collection('conversations')
    for cid, count in counts.items():
        rows.document(cid).update({'imported': True, 'source': 'limitless'})
        _many(owner, cid, count)
    if limit:
        _refuse_a_large_commit(monkeypatch, writes=limit)
    result = conversations.delete_imported_limitless_conversations(owner.uid, firestore_client=owner.client)
    assert set(result['deleted_ids']) == set(counts) and _entries(owner) == []
    assert {row.id for row in rows.stream()} == {'gone', 'kept'} - set(counts)


@pytest.mark.parametrize(
    'too_big, error',
    [
        (False, ServiceUnavailable('store unavailable')),
        (False, InvalidArgument('synthetic refusal')),  # Not about the size.
        (True, ServiceUnavailable('store unavailable')),
    ],
)
def test_a_failed_import_delete_never_leaves_a_shown_conversation_without_its_entries(
    owner, monkeypatch, too_big, error
):
    kept = _user(owner).collection('conversations').document('kept')
    kept.update({'imported': True, 'source': 'limitless'})
    _retitle(owner, 'kept')
    _many(owner, 'kept', 510)

    def fails(original):
        def delete(self, *args, **kwargs):
            paths = [write.delete for write in self._write_pbs] if hasattr(self, '_write_pbs') else [self.path]
            if any(path.endswith('/conversations/kept') for path in paths):
                raise error
            return original(self, *args, **kwargs)

        return delete

    def delete():
        return conversations.delete_imported_limitless_conversations(owner.uid, firestore_client=owner.client)

    with monkeypatch.context() as lost:
        for kind, name in (
            (firestore.Transaction, '_commit'),
            (firestore.WriteBatch, 'commit'),
            (firestore.DocumentReference, 'delete'),
        ):
            lost.setattr(kind, name, fails(getattr(kind, name)))
        if too_big:
            _refuse_a_large_commit(lost, writes=300)
        with pytest.raises(type(error)):
            delete()
    if too_big:
        assert kept.get().to_dict()['deleted'] is True
    else:
        assert not kept.get().to_dict().get('deleted') and len(_entries(owner)) == 511
        assert review_changes.set_undone(owner.uid, 'title-kept', True).undone
    assert delete()['deleted_ids'] == ['kept']
    assert _entries(owner) == [] and not kept.get().exists


def test_an_edit_saved_while_an_import_is_deleted_goes_too(owner, monkeypatch):
    for cid in ('gone', 'kept'):
        _user(owner).collection('conversations').document(cid).update({'imported': True, 'source': 'limitless'})
    erasure = conversations.review_journal_erasure
    delete = erasure.delete_with_entries

    def saved_after_it(uid, batch, **kwargs):
        delete(uid, batch, **kwargs)
        for ref in batch:
            _many(owner, ref.id, 1)

    monkeypatch.setattr(erasure, 'delete_with_entries', saved_after_it)
    conversations.delete_imported_limitless_conversations(owner.uid, firestore_client=owner.client, batch_size=1)
    assert _entries(owner) == []


def test_an_import_of_more_conversations_than_one_query_takes_loses_every_entry(owner):
    batch = owner.client.batch()
    for i in range(35):
        row = {'id': f'c{i}', 'status': 'completed', 'imported': True, 'source': 'limitless'}
        batch.set(_user(owner).collection('conversations').document(f'c{i}'), row)
        batch.set(_user(owner).collection('review_changes').document(f'c{i}'), {'conversation_ids': [f'c{i}']})
    batch.commit()
    result = conversations.delete_imported_limitless_conversations(owner.uid, firestore_client=owner.client)
    assert len(result['deleted_ids']) == 35 and _entries(owner) == []


def test_more_entries_than_two_batches_go_with_a_conversation(owner, route):
    _many(owner, 'gone', 805)  # The deletion looks twice, so a lost second batch shows only here.
    assert _delete(route).status_code == 204
    assert _entries(owner) == []


def test_a_correction_that_names_an_entry_of_another_conversation_leaves_it(owner, route):
    for cid in ('gone', 'kept'):
        _edit(owner, cid)
    _without_ids(owner)
    corrections = _user(owner).collection('transcript_corrections')
    both = [review_store.require_doc(owner.uid, corrections.document(c).get().to_dict()) for c in ('gone', 'kept')]
    mixed = {**both[0], 'source': [{}, *both[0]['source'], *both[1]['source']]}  # The first names no entry at all.
    corrections.document('gone').set(review_store.encode_doc(owner.uid, mixed))
    assert _delete(route).status_code == 204
    lines = _journal(owner)[0]
    assert set(lines) == {'kept'}
    review_changes.set_undone(owner.uid, lines['kept'], True)
    assert _line(owner, 'kept') == 'Invented line of kept'


@pytest.mark.parametrize('field', ['quoted_conversation_ids', 'overlay_merged_from'])
def test_an_entry_with_a_damaged_field_does_not_stop_the_deletion(owner, route, field):
    _retitle(owner, 'gone')
    _user(owner).collection('review_changes').document(_entry_id(owner)).update({field: 5})
    assert _delete(route).status_code == 204
    assert _entries(owner) == []


def test_a_damaged_list_of_quotes_costs_the_quote_and_not_the_undo(owner, route):
    _learn(owner, 'gone')
    _retitle(owner, 'kept', cited=['gone'])
    for snapshot in _user(owner).collection('review_changes').stream():
        snapshot.reference.update({'quoted_conversation_ids': 5})
    assert _delete(route).status_code == 204
    entries = {tuple(row['conversation_ids']): row for row in _entries(owner)}
    assert set(entries) == {(), ('kept',)} and entries[('kept',)]['quoted_conversation_ids'] == []
    assert 'Invented line' not in str([review_store.require_doc(owner.uid, row) for row in entries.values()])
    word = review_store.require_doc(owner.uid, entries[()])['change']['change_id']
    assert review_changes.set_undone(owner.uid, word, True).undone and _words(owner) == []
    assert _delete(route, 'kept').status_code == 204
    assert [row['conversation_ids'] for row in _entries(owner)] == [[]]


def test_an_entry_that_quotes_the_conversation_loses_the_quote_and_keeps_its_undo(owner, route, monkeypatch):
    monkeypatch.setattr(review_changes, 'eligible', lambda *_args: True)
    _learn(owner, 'gone')
    (shown,) = review_changes.list_changes(owner.uid).changes
    assert shown.context and shown.context.segments[0].text == 'Invented line of gone' and shown.refs

    assert _delete(route).status_code == 204
    (entry,) = _entries(owner)
    assert 'gone' not in str(review_store.require_doc(owner.uid, {**entry, 'edits': []}))
    (shown,) = review_changes.list_changes(owner.uid).changes
    assert shown.after == 'Zorblat' and shown.context is None and shown.refs == []
    assert _words(owner) == ['Zorblat']
    review_changes.set_undone(owner.uid, shown.change_id, True)
    assert _words(owner) == []


@pytest.mark.parametrize('edited, quoted', [('gone', 'kept'), ('kept', 'gone')])
def test_an_edit_that_quotes_the_other_source_of_a_merge_goes_with_the_merged_conversation(owner, edited, quoted):
    _retitle(owner, edited, cited=[quoted])
    _merge(owner)
    (entry,) = _entries(owner)
    assert entry['conversation_ids'] == ['merged'] and 'quoted_conversation_ids' not in entry
    conversations.delete_conversation(owner.uid, 'merged')
    assert _entries(owner) == []


@pytest.mark.parametrize('deleted', ['gone', 'kept'])
@pytest.mark.parametrize('known_source', [True, False])
def test_an_excerpt_goes_with_the_conversation_that_it_comes_from(owner, route, deleted, known_source):
    _learn(owner, 'gone', 'kept')
    if not known_source:  # Then any of them can be its source.
        _user(owner).collection('review_changes').document(_entry_id(owner)).update(
            {'excerpt_conversation_id': firestore.DELETE_FIELD}
        )
    assert _delete(route, deleted).status_code == 204
    (entry,) = _entries(owner)
    left = {'gone', 'kept'} - {deleted}
    assert set(entry['conversation_ids']) == set(entry['quoted_conversation_ids']) == left
    change = review_store.require_doc(owner.uid, entry)['change']
    assert {ref['id'] for ref in change['refs']} == {'gone'} - {deleted}  # It shows a link to the first one only.
    assert ('Invented line of gone' in str(change)) is (deleted == 'kept' and known_source)
    assert _delete(route, *left).status_code == 204
    assert 'Invented' not in str(review_store.require_doc(owner.uid, _entries(owner)[0]))


def test_a_same_conversation_mark_loses_the_other_title_and_goes_with_its_own_conversation(owner, route):
    records = {'conversations/' + cid: conversations.get_conversation(owner.uid, cid) for cid in ('gone', 'kept')}
    for cid in ('gone', 'kept'):
        records['conversations/' + cid]['structured'] = {'title': 'Invented title of ' + cid}
    edit = SimpleNamespace(
        kind='merge_conversations',
        target='conversations/kept',
        other='conversations/gone',
        before='',
        after='',
        reason='Invented reason',
        evidence=['conversations/kept', 'conversations/gone'],
    )
    patch = {'dream_duplicate': True, 'dream_duplicate_of': 'gone'}
    review_changes.record_agent_change(
        owner.uid,
        change_view.edit_change(owner.uid, edit, records, 'same'),
        [review_changes.AgentEdit(collection='conversations', document_id='kept', patch=patch)],
        edit_key='agent:merge_conversations:same',
    )
    assert 'Invented title of gone' in str(review_store.require_doc(owner.uid, _entries(owner)[0]))
    assert _delete(route, 'gone').status_code == 204
    (entry,) = _entries(owner)
    change = review_store.require_doc(owner.uid, entry)['change']
    assert change['before'] == 'Invented title of kept'
    assert 'of gone' not in str(change) and 'reason' not in str(change['reason'])
    assert _delete(route, 'kept').status_code == 204
    assert _entries(owner) == []


def test_an_entry_that_moved_to_a_living_conversation_stays(owner, monkeypatch):
    _edit(owner, 'gone')
    _without_ids(owner)
    _merged_row(owner)
    moved = _user(owner).collection('review_changes')
    (snapshot,) = moved.stream()
    for ids in (['gone'], firestore.DELETE_FIELD):  # Left by a merge on a server that does not know the id.
        snapshot.reference.update({'conversation_ids': ids})
        conversations.delete_conversation(owner.uid, 'gone')
        review_changes.set_undone(owner.uid, _journal(owner)[0]['merged'], True)
        assert _line(owner, 'merged') == 'Invented line of gone'
        review_changes.set_undone(owner.uid, _journal(owner)[0]['merged'], False)
    conversations.delete_conversation(owner.uid, 'merged')
    assert _entries(owner) == []


def test_one_unreadable_entry_does_not_keep_the_others(owner, route):
    for text in ('First.', 'Second.', 'Third.'):
        _edit(owner, 'gone', text)
    _without_ids(owner)
    names = sorted(row.id for row in _user(owner).collection('review_changes').stream())
    unreadable = _user(owner).collection('review_changes').document(names[0])
    unreadable.update({'transcript_overlay': {'review_encrypted_v1': 'unreadable'}})
    assert _delete(route).status_code == 204
    assert [row.id for row in _user(owner).collection('review_changes').stream()] == [names[0]]


def test_an_unreadable_entry_with_a_quote_goes(owner, route):
    _learn(owner, 'gone')
    (snapshot,) = _user(owner).collection('review_changes').stream()
    snapshot.reference.update({'change': {'review_encrypted_v1': 'unreadable'}})
    assert _delete(route).status_code == 204
    assert _entries(owner) == [] and _words(owner) == ['Zorblat']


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
