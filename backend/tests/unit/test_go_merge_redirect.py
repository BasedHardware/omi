"""A merge keeps a Go-bound source as an empty redirect; only a deletion owes its purge."""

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

    def set(self, ref, row):
        self.wrote = True
        self.store[ref.path] = row

    def update(self, ref, patch):
        self.wrote = True
        for key, value in patch.items():
            prior = self.store[ref.path].get(key) or []
            self.store[ref.path][key] = [*prior, *(v for v in value.values if v not in prior)]

    def delete(self, ref):
        self.wrote = True
        self.store.pop(ref.path, None)


@pytest.fixture
def delete(monkeypatch):
    monkeypatch.setattr(firestore, 'transactional', lambda body: body)
    monkeypatch.setattr(_client, 'run_transactional', lambda client, body, **_: body(_Transaction(client.store)))

    def run(store, merged_into='merged'):
        client = SimpleNamespace(
            store=store, collection=lambda name: SimpleNamespace(document=lambda key: _Ref(store, (name, key)))
        )
        purge.delete_document(client, _Ref(store, SOURCE), 'u', 'source', merged_into)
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


def test_a_source_without_a_go_session_is_removed_as_before(delete):
    row = _source()
    del row[purge.GO_SESSION_BINDING]
    store = {SOURCE: row, MERGED: {}}
    assert delete(store) == []
    assert store == {MERGED: {}}


@pytest.mark.parametrize(
    'merged_into,bound,tombstoned', [('merged', True, False), ('merged', False, True), (None, True, True)]
)
def test_only_a_deletion_tombstones_a_go_bound_donor(monkeypatch, merged_into, bound, tombstoned):
    from utils.conversations import merge_conversations as merge

    monkeypatch.setattr(merge, '_purge_rederive_priors', MagicMock())
    monkeypatch.setattr(merge, 'record_survivor_deleted', MagicMock())
    cleanup, record, delete_row = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', cleanup)
    monkeypatch.setattr(merge.conversation_tombstones, 'record_deletion', record)
    monkeypatch.setattr(merge.conversations_db, 'delete_conversation', delete_row)
    row = {purge.GO_SESSION_BINDING: 'session'} if bound else {}
    monkeypatch.setattr(merge.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **k: row)

    merge.delete_conversation_with_sync_sources(
        'u', 'survivor', merged_into=merged_into, conversation_row={'sync_merged_from': ['donor']}
    )

    assert record.called is tombstoned
    cleanup.assert_called_once_with('u', 'donor', purge_sync_sources=False, merged_into=merged_into)
    delete_row.assert_called_once_with('u', 'survivor', **({'merged_into': merged_into} if merged_into else {}))
