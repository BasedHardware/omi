"""A merge keeps its source as an empty redirect; only a deletion owes its purge."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.cloud import firestore

from database import _client, go_conversation_purge as purge

USER = ('users', 'u')
SOURCE = (*USER, 'conversations', 'source')
MERGED = (*USER, 'conversations', 'merged')


class _Ref:
    def __init__(self, store, path):
        self.store, self.path, self.id = store, path, path[-1]

    def collection(self, name):
        return SimpleNamespace(document=lambda key: _Ref(self.store, (*self.path, name, key)))

    def get(self, field_paths=None, transaction=None):
        assert not transaction.wrote, 'Firestore refuses a read after a write'
        row = self.store.get(self.path)
        kept = None if row is None else {k: v for k, v in row.items() if field_paths is None or k in field_paths}
        return SimpleNamespace(exists=row is not None, to_dict=lambda: kept)


class _Transaction:
    def __init__(self, store):
        self.store, self.wrote = store, False

    def set(self, ref, row, merge=False):
        self.wrote = True
        self.store[ref.path] = {**(self.store.get(ref.path) or {} if merge else {}), **row}

    def update(self, ref, patch):
        self.wrote = True
        for key, value in patch.items():
            *parents, leaf = key.split('.')
            row = self.store[ref.path]
            for parent in parents:
                row = row.setdefault(parent, {})
            if value is firestore.DELETE_FIELD:
                row.pop(leaf, None)
            elif isinstance(value, firestore.ArrayUnion):
                prior = row.get(leaf) or []
                row[leaf] = [*prior, *(v for v in value.values if v not in prior)]
            else:
                row[leaf] = value

    def delete(self, ref):
        self.wrote = True
        self.store.pop(ref.path, None)


@pytest.fixture
def delete(monkeypatch):
    monkeypatch.setattr(firestore, 'transactional', lambda body: body)
    monkeypatch.setattr(_client, 'run_transactional', lambda client, body, **_: body(_Transaction(client.store)))

    def run(store, merged_into='merged', **options):
        client = SimpleNamespace(
            store=store, collection=lambda name: SimpleNamespace(document=lambda key: _Ref(store, (name, key)))
        )
        purge.delete_document(client, _Ref(store, SOURCE), 'u', 'source', merged_into, **options)
        return [row['conversation_id'] for row in store.values() if 'go_notice_due_at' in row]

    return run


def _source(**fields):
    return {
        'id': 'source',
        'uid': 'u',
        purge.GO_SESSION_BINDING: 'session',
        'sync_content_revision': 4,
        'merge_job_id': 'job',
        'structured': {'title': 'private'},
        'transcript_segments': ['private'],
        'started_at': 1,
        **fields,
    }


@pytest.mark.parametrize('via', [None, 'next'])
def test_merge_keeps_an_empty_redirect_and_owes_no_purge(delete, via):
    store = {SOURCE: _source(), MERGED: {'deleted': False}}
    survivor = MERGED
    if via:
        survivor = (*USER, 'conversations', via)
        store[MERGED] = {'deleted': True, 'sync_merged_into': via}
        store[survivor] = {'sync_merged_from': ['merged']}
    redirect = {
        'id': 'source',
        'uid': 'u',
        purge.GO_SESSION_BINDING: 'session',
        'merge_job_id': 'job',
        'deleted': True,
        'discarded': True,
        'sync_merged_into': survivor[-1],
        'sync_content_revision': 5,
    }
    assert delete(store) == []
    assert store[SOURCE] == redirect
    assert store[survivor]['sync_merged_from'] == [*(['merged'] if via else []), 'source']
    # Resumed merge cleanup runs the same step again.
    assert delete(store) == []
    assert store[SOURCE] == {**redirect, 'sync_content_revision': 6}
    # Deleting the survivor deletes every row it lists, without naming a merge.
    assert delete(store, merged_into=None) == ['source']
    assert SOURCE not in store


@pytest.mark.parametrize(
    'rows',
    [
        {},
        {MERGED: {'deleted': True}},
        {MERGED: {}, (*USER, 'deleted_conversations', 'merged'): {}},
        {MERGED: {}, (*USER, 'deleted_conversations', 'source'): {}},
        {MERGED: {'deleted': True, 'sync_merged_into': 'merged'}},
    ],
    ids=['survivor missing', 'survivor deleted', 'survivor tombstoned', 'source deleted by its owner', 'loop'],
)
def test_a_deletion_during_the_merge_still_owes_the_purge(delete, rows):
    store = {SOURCE: _source(), **rows}
    assert delete(store) == ['source']
    assert SOURCE not in store


def test_a_source_without_a_go_session_also_leads_to_the_merged_conversation(delete):
    """The phone can still upload audio for it. Without a redirect Go refuses those words for ever."""
    row = _source()
    del row[purge.GO_SESSION_BINDING]
    store = {SOURCE: row, MERGED: {}}
    assert delete(store) == []
    assert (store[SOURCE]['sync_merged_into'], store[SOURCE]['deleted']) == ('merged', True)
    assert not {'structured', 'transcript_segments', 'started_at'} & store[SOURCE].keys()
    assert store[MERGED] == {'sync_merged_from': ['source']}


def test_a_merged_card_is_removed_because_its_words_belong_to_its_recording(delete):
    store = {SOURCE: {'id': 'source', 'v3_derived': True}, MERGED: {}}
    assert delete(store) == []
    assert store == {MERGED: {}}


EDITS = {
    'user_title': 'My title',
    'user_overview': 'My summary.',
    'starred': True,
    'folder_id': 'mine',
    'folder_user_set': True,
}


@pytest.mark.parametrize('card', [False, True])
def test_a_merge_keeps_what_a_person_set_on_a_source(delete, card):
    new = {'title': 'Generated', 'overview': 'Merged notes.', 'sections': [{'heading': 'Generated'}]}
    store = {SOURCE: _source(**EDITS), MERGED: {'structured': new, 'folder_id': 'automatic'}}
    if card:
        store[SOURCE] = {'id': 'source', 'v3_derived': True, **EDITS}
    delete(store)
    delete(store)  # A resumed cleanup adds nothing twice.
    merged = store[MERGED]
    merged.pop('sync_merged_from', None)
    assert merged == {
        **EDITS,
        'user_overview': 'Merged notes.\n\nMy summary.',
        'structured': {'title': 'My title', 'overview': 'Merged notes.\n\nMy summary.'},
    }


def test_the_first_title_stays_and_every_typed_summary_does(delete):
    own = {'user_title': 'Earlier title', 'user_overview': 'Earlier summary.', 'folder_user_set': True}
    store = {SOURCE: _source(**EDITS), MERGED: {**own, 'structured': {'overview': 'Earlier summary.'}}}
    delete(store)
    merged = store[MERGED]
    assert (merged['user_title'], merged['starred'], merged.get('folder_id')) == ('Earlier title', True, None)
    assert merged['user_overview'] == merged['structured']['overview'] == 'Earlier summary.\n\nMy summary.'


def test_edits_of_a_source_its_owner_deleted_go_with_it(delete):
    store = {SOURCE: _source(**EDITS), MERGED: {}, (*USER, 'deleted_conversations', 'source'): {}}
    delete(store)
    assert store[MERGED] == {}


def _later(store):
    return [row for path, row in store.items() if path[0] == 'session_audio_purge_jobs']


@pytest.mark.parametrize('bound', [True, False])
def test_a_merge_owes_the_later_erasures_of_a_source_once(delete, bound):
    row = _source(sync_merged_from=['donor'])
    if not bound:
        del row[purge.GO_SESSION_BINDING]
    store = {SOURCE: row, MERGED: {}}
    assert delete(store, erase_later=True) == []
    (owed,) = _later(store)
    assert (owed['uid'], owed['conversation_ids']) == ('u', ['donor', 'source'])
    assert store[SOURCE]['sync_merged_into'] == 'merged'
    before = dict(owed)
    delete(store, erase_later=True)
    assert _later(store) == [before]


def test_a_redirect_that_a_later_merge_repoints_owes_its_own(delete):
    store = {SOURCE: _source(deleted=True, sync_merged_into='earlier'), MERGED: {}}
    delete(store, erase_later=True)
    assert store[SOURCE]['sync_merged_into'] == 'merged' and len(_later(store)) == 1


def test_a_rolled_back_target_owes_its_own_later_erasures_only(delete):
    store = {SOURCE: {'id': 'source', 'sync_merged_from': ['donor']}}
    delete(store, merged_into=None, erase_later=True)
    (owed,) = _later(store)
    assert owed['conversation_ids'] == ['source'] and SOURCE not in store
    delete(store, merged_into=None, erase_later=True)
    assert _later(store) == [owed]


@pytest.mark.parametrize('merged_into', [None, 'merged'])
def test_a_removal_that_was_not_asked_to_owes_no_later_erasure(delete, merged_into):
    store = {SOURCE: _source(), MERGED: {}}
    delete(store, merged_into=merged_into)
    assert _later(store) == []


@pytest.mark.parametrize('configured', [True, False])
def test_a_merge_asks_for_later_erasures_only_where_they_are_dispatched(monkeypatch, configured):
    from utils.conversations import merge_conversations as merge

    delete_row = MagicMock()
    monkeypatch.setattr(merge.conversations_db, 'delete_conversation', delete_row)
    monkeypatch.setattr(merge, 'is_conversation_batch_purge_dispatch_configured', lambda: configured)
    monkeypatch.setattr(merge.conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    merge._delete_document('u', 'source', 'merged')
    merge._delete_document('u', 'source', None)
    asked = {'erase_later': True} if configured else {}
    assert [call.kwargs for call in delete_row.call_args_list] == [{'merged_into': 'merged', **asked}, {}]


@pytest.mark.parametrize(
    'merged_into,row,tombstoned',
    [
        ('merged', {purge.GO_SESSION_BINDING: 'session'}, False),
        ('merged', {}, False),
        ('merged', {'v3_derived': True}, True),
        ('merged', None, True),
        (None, {purge.GO_SESSION_BINDING: 'session'}, True),
    ],
    ids=['go session', 'any recording', 'card', 'already gone', 'deleted by its owner'],
)
def test_only_a_deletion_tombstones_the_donor_of_an_earlier_merge(monkeypatch, merged_into, row, tombstoned):
    """A tombstone tells the phone that its owner deleted the audio it still holds, and the phone drops it."""
    from utils.conversations import merge_conversations as merge

    monkeypatch.setattr(merge, '_purge_rederive_priors', MagicMock())
    monkeypatch.setattr(merge, 'record_survivor_deleted', MagicMock())
    cleanup, record, delete_row = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', cleanup)
    monkeypatch.setattr(merge.conversation_tombstones, 'record_deletion', record)
    monkeypatch.setattr(merge.conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    monkeypatch.setattr(merge.conversations_db, 'delete_conversation', delete_row)
    monkeypatch.setattr(merge.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **k: row)

    merge.delete_conversation_with_sync_sources(
        'u', 'survivor', merged_into=merged_into, conversation_row={'sync_merged_from': ['donor']}
    )

    assert record.called is tombstoned
    cleanup.assert_called_once_with('u', 'donor', purge_sync_sources=False, merged_into=merged_into)
    delete_row.assert_called_once_with('u', 'survivor', **({'merged_into': merged_into} if merged_into else {}))
