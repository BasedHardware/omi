"""A merge keeps a Go-bound source as an empty redirect; only a deletion owes its purge."""

from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest
from google.cloud import firestore

from database import _client, go_conversation_purge as purge, legal_holds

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
            prior = self.store[ref.path].get(key) or []
            self.store[ref.path][key] = [*prior, *(v for v in value.values if v not in prior)]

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
        return [row['conversation_id'] for row in store.values() if 'go_waiting_since' in row]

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


@pytest.mark.parametrize('flag', [{}, {'private_cloud_sync_enabled': True}, {'private_cloud_sync_enabled': False}])
def test_a_deletion_owes_gos_purge_whatever_the_cloud_sync_flag_says(delete, flag):
    # The purge itself finds the audio in workerd, which stores no such flag.
    store = {SOURCE: _source(**flag)}
    assert delete(store, merged_into=None) == ['source']
    assert SOURCE not in store


def test_a_source_without_a_go_session_is_removed_as_before(delete):
    row = _source()
    del row[purge.GO_SESSION_BINDING]
    store = {SOURCE: row, MERGED: {}}
    assert delete(store) == []
    assert store == {MERGED: {}}


def _later(store):
    return [row for path, row in store.items() if path[0] == 'session_audio_purge_jobs']


@pytest.mark.parametrize('bound', [True, False])
def test_a_merge_owes_the_later_erasures_of_a_source_once(delete, bound):
    row = _source(sync_merged_from=['donor'])
    if not bound:
        del row[purge.GO_SESSION_BINDING]
    donor = (*SOURCE[:-1], 'donor')
    store = {SOURCE: row, MERGED: {}, donor: {'deleted': True, 'sync_merged_into': 'source'}}
    assert delete(store, erase_later=True) == []
    (owed,) = _later(store)
    assert (owed['uid'], owed['conversation_ids']) == ('u', ['donor', 'source'])
    assert (SOURCE in store) is bound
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
    merge._delete_document('u', 'source', 'merged')
    merge._delete_document('u', 'source', None)
    asked = {'erase_later': True} if configured else {}
    assert [call.kwargs for call in delete_row.call_args_list] == [{'merged_into': 'merged', **asked}, {}]


@pytest.mark.parametrize(
    'merged_into,bound,tombstoned', [('merged', True, False), ('merged', False, True), (None, True, True)]
)
def test_only_a_deletion_tombstones_a_go_bound_donor(monkeypatch, merged_into, bound, tombstoned):
    from utils.conversations import merge_conversations as merge

    monkeypatch.setattr(merge, '_purge_rederive_priors', MagicMock())
    monkeypatch.setattr(merge.merged_sources, 'claim', lambda uid, cid, listed, **_: list(listed))
    monkeypatch.setattr(merge, 'record_survivor_deleted', MagicMock())
    monkeypatch.setattr(merge, 'delete_voice_samples_taught_from', MagicMock())
    monkeypatch.setattr(merge.conversation_tombstones, 'erases_voice_samples', lambda *_a: True)
    cleanup, record, delete_row = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', cleanup)
    monkeypatch.setattr(merge.conversation_tombstones, 'record_deletion', record)
    monkeypatch.setattr(merge.conversations_db, 'delete_conversation', delete_row)
    row = {purge.GO_SESSION_BINDING: 'session'} if bound else {}
    monkeypatch.setattr(merge.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **k: row)

    merge.delete_conversation_with_sync_sources(
        'u', 'survivor', merged_into=merged_into, conversation_row={'sync_merged_from': ['donor']}
    )

    # Audio that Go holds for a donor still belongs to the survivor.
    kept = {'kept_by_merge': True} if merged_into else {}
    marked = [call('u', 'donor', voice_samples_too=None if merged_into else True, **kept)]
    assert record.call_args_list == (marked if tombstoned else [])
    cleanup.assert_called_once_with('u', 'donor', purge_sync_sources=False, merged_into=merged_into)
    delete_row.assert_called_once_with('u', 'survivor', **({'merged_into': merged_into} if merged_into else {}))


@pytest.mark.parametrize(
    'row,owner_deleted,url,owed',
    [
        ({}, True, 'https://workerd', True),
        ({}, False, 'https://workerd', False),
        ({}, True, '', False),
        ({purge.GO_SESSION_BINDING: 'session'}, False, '', True),
    ],
)
def test_an_owners_deletion_owes_the_notice_without_a_binding(monkeypatch, row, owner_deleted, url, owed):
    monkeypatch.setattr(purge, 'workerd_url', lambda: url)
    writer = MagicMock()
    purge.arm(
        writer,
        purge.prepare_notice(writer, MagicMock(), 'u', 'conversation', row, owner_deleted=owner_deleted, marker=None),
    )
    assert writer.set.called is owed


@pytest.mark.parametrize('conversation_id', [' padded', 'x' * 257, 'two\nlines'])
def test_an_id_go_refuses_owes_no_notice(monkeypatch, conversation_id):
    monkeypatch.setattr(purge, 'workerd_url', lambda: 'https://workerd')
    writer = MagicMock()
    purge.arm(
        writer, purge.prepare_notice(writer, MagicMock(), 'u', conversation_id, {}, owner_deleted=True, marker=None)
    )
    writer.set.assert_not_called()


@pytest.fixture
def notices(monkeypatch):
    """Three due notices, ``a`` to ``c``, each of an owner of the same name, and the IDs that workerd was sent."""
    sent, client = [], MagicMock()
    rows = [
        SimpleNamespace(
            to_dict=lambda n=n: {'go_owner': n, 'conversation_id': n, 'deleted_by_person': True},
            update_time=None,
            reference=MagicMock(),
        )
        for n in 'abc'
    ]
    client.collection.return_value.where.return_value.order_by.return_value.limit.return_value.stream.return_value = (
        rows
    )
    monkeypatch.setattr(purge, 'workerd_url', lambda: 'https://workerd')
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(legal_holds, 'assert_account_deletion_permitted', lambda uid: None)
    monkeypatch.setattr(
        'database.batch_go_privacy.push_conversation_deletion', lambda uid, cid, required: sent.append(cid) or True
    )
    return SimpleNamespace(rows=rows, sent=sent)


def test_a_notice_pass_stops_at_its_budget(monkeypatch, notices):
    clock = iter([0, 0, 15, 30])
    monkeypatch.setattr(purge, 'time', SimpleNamespace(monotonic=lambda: next(clock)))
    assert purge.reconcile() == 2
    assert notices.sent == ['a', 'b']


def test_an_unreadable_hold_delays_only_its_own_notice(monkeypatch, notices):
    def permitted(uid):
        if uid == 'a':
            raise legal_holds.LegalHoldAuthorityUnavailable('unreadable')

    monkeypatch.setattr(legal_holds, 'assert_account_deletion_permitted', permitted)
    assert purge.reconcile() == 2
    assert notices.sent == ['b', 'c']
    kept = notices.rows[0].reference
    kept.delete.assert_not_called()
    assert set(kept.update.call_args.args[0]) == {'go_notice_due_at'}


def test_notice_calls_precede_transaction_writes():
    """Keep all source reads before the first Firestore write, including after integrations."""
    import ast
    from pathlib import Path

    for path in Path(purge.__file__).parent.glob('*.py'):
        code = path.read_text()
        if 'go_conversation_purge' not in code and path.stem != 'go_conversation_purge':
            continue
        tree = ast.parse(code)
        names = {'arm', 'prepare_notice'} if path.stem == 'go_conversation_purge' else set()
        for stmt in ast.walk(tree):
            if isinstance(stmt, ast.ImportFrom) and stmt.module == 'database.go_conversation_purge':
                names.update(item.asname or item.name for item in stmt.names if item.name in {'arm', 'prepare_notice'})
        for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
            writes = set()
            for call in sorted((n for n in ast.walk(fn) if isinstance(n, ast.Call)), key=lambda n: n.lineno):
                f = call.func
                if isinstance(f, ast.Attribute) and f.attr in {'create', 'set', 'update', 'delete'}:
                    writes.add(ast.unparse(f.value))
                if (isinstance(f, ast.Name) and f.id in names) or (
                    isinstance(f, ast.Attribute) and f.attr in {'arm', 'prepare_notice'}
                ):
                    assert ast.unparse(call.args[0]) not in writes, (path, call.lineno)
