"""WQ7: billed missing-pair reads and suppression parity on all four callers."""

import json
from datetime import timedelta
from math import ceil
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from config import firestore_read_levers as levers
from tests.unit.test_memory_service_parity import _load_memory_service, _sample_memory_dict
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

UID = 'uid-test'
LEVER = 'canonical_statuses_dedupe'


class CountingStore:
    """Model billed documents, including one read for an empty query.

    This is deliberately not an RPC counter: get_all bills every requested
    missing document; an IN query bills returned documents, with a floor of one.
    """

    def __init__(self, docs=None):
        self.docs = dict(docs or {})
        self.reads = 0
        self.get_all_calls = []
        self.queries = []
        self.query_kwargs = []
        self.fail_collection = None
        self.extra_snapshot = None

    def document(self, path):
        return SimpleNamespace(path=path)

    def snapshot(self, path):
        return SimpleNamespace(
            reference=self.document(path),
            id=path.rsplit("/", 1)[1],
            exists=path in self.docs,
            to_dict=lambda: self.docs.get(path),
        )

    def get_all(self, refs, **kwargs):
        paths = [ref.path for ref in refs]
        self.get_all_calls.append(paths)
        self.reads += len(paths)
        return [self.snapshot(path) for path in reversed(paths)]

    def collection(self, path):
        store = self

        class Query:
            def where(self, *, filter):
                assert filter.field_path == '__name__'
                assert filter.op_string == 'in'
                self.paths = [ref.path for ref in filter.value]
                assert 1 <= len(self.paths) <= 30
                assert all(p.rsplit('/', 1)[0] == path for p in self.paths)
                return self

            def stream(self, **kwargs):
                store.queries.append((path, self.paths))
                store.query_kwargs.append(kwargs)
                if store.fail_collection == path:
                    raise RuntimeError('unavailable')
                found = [store.snapshot(p) for p in reversed(self.paths) if p in store.docs]
                store.reads += max(1, len(found))
                if store.extra_snapshot is not None:
                    found.append(store.extra_snapshot)
                return iter(found)

        return Query()


@pytest.fixture
def service_mod(monkeypatch):
    monkeypatch.setenv('MEMORY_ENABLED', 'on')
    monkeypatch.delenv('FIRESTORE_READ_LEVERS', raising=False)
    module = _load_memory_service(monkeypatch)
    from utils.memory import read_resilience

    monkeypatch.setenv('OMI_MEMORY_READ_RETRY_BURST', '64')
    monkeypatch.setattr(read_resilience, '_retry_allowance', read_resilience.RetryAllowance())
    return module


def enable(monkeypatch, on):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({LEVER: 100 if on else 0}))


def budget(*, max_documents=1000, clock=lambda: 0):
    return ListReadBudget(deadline_monotonic=24, max_documents=max_documents, clock=clock)


@pytest.mark.parametrize('count', [2, 30, 31, 100, 501])
def test_missing_pair_billed_reads_off_vs_on(service_mod, monkeypatch, count):
    ids = [f'm-{i}' for i in range(count)]
    off, on = CountingStore(), CountingStore()
    enable(monkeypatch, False)
    assert service_mod.MemoryService(db_client=off).canonical_statuses(UID, ids) == {}
    enable(monkeypatch, True)
    assert service_mod.MemoryService(db_client=on).canonical_statuses(UID, ids) == {}
    assert off.reads == 2 * count
    assert on.reads == 2 * ceil(count / 30)
    assert on.reads <= count
    assert not off.queries
    assert not on.get_all_calls


def test_unset_lever_preserves_exact_batch_lookup_path(service_mod):
    store = CountingStore({'users/uid-test/memory_items/a': {'status': 'active'}})
    service = service_mod.MemoryService(db_client=store)
    assert service.canonical_statuses(UID, ['a', '', 'a', 'b']) == {'a': service_mod.MemoryItemStatus.active}
    assert store.get_all_calls == [
        ['users/uid-test/memory_items/a', 'users/uid-test/memory_items/b'],
        ['users/uid-test/memory_historical_overrides/b'],
    ]
    assert store.reads == 3
    assert not store.queries


def test_singleton_still_checks_both_independent_authorities(service_mod, monkeypatch):
    enable(monkeypatch, True)
    store = CountingStore()
    service = service_mod.MemoryService(db_client=store)
    assert service.canonical_statuses(UID, ['', 'a', 'a']) == {}
    assert store.reads == 2  # No claim of a one-read guarantee for isolated IDs.
    assert service.canonical_statuses(UID, ['', '']) == {}
    assert store.reads == 2


def suppression_docs():
    docs = {}
    for status in ('active', 'hidden', 'tombstoned', 'superseded'):
        docs[f'users/{UID}/memory_items/item-{status}'] = {'status': status}
        docs[f'users/{UID}/memory_historical_overrides/item-{status}'] = {'status': 'hidden'}
        docs[f'users/{UID}/memory_historical_overrides/override-{status}'] = {'suppression': status}
    # A body ID is not identity, and another owner's matching ID is not authority.
    docs[f'users/{UID}/memory_items/item-active']['memory_id'] = 'visible-a'
    docs['users/another-user/memory_items/visible-a'] = {'status': 'tombstoned'}
    return docs


def records(module):
    ids = [
        f'{source}-{status}'
        for source in ('item', 'override')
        for status in ('active', 'hidden', 'tombstoned', 'superseded')
    ]
    return [
        module.HistoricalMemoryRecord(
            memory=module.MemoryDB.model_validate(_sample_memory_dict(memory_id)),
            locator=module.MemoryLocator(UID, 'legacy', memory_id),
        )
        for memory_id in [*ids, 'visible-a', 'visible-b']
    ]


def consume(module, service, rows, caller):
    if caller == 'list':
        service._canonical.read = MagicMock(return_value=[])
        service.history.read = MagicMock(return_value=rows)
        return [memory.id for memory in service.read(UID, limit=100)]
    if caller == 'search':
        service._canonical.search = MagicMock(return_value=[])
        service.history.search = MagicMock(
            return_value=[module.MemorySearchMatch(memory=row.memory, score=1) for row in rows]
        )
        return [match.memory.id for match in service.search(UID, 'hiking', limit=20)]
    if caller == 'export':
        service.history.iter_all_live = MagicMock(return_value=iter(rows))
        return [
            memory.id
            for memory in service._iter_export_memories(
                UID, include_archive=True, page_size=100, include_ledger_history=True
            )
        ]
    assert caller == 'cursor'
    service.history.read_updated_scan_page = MagicMock(
        return_value=([(row, (row.memory.updated_at, row.memory.id)) for row in rows], True)
    )
    stream = module._HistoricalRawStream(
        service=service,
        uid=UID,
        kind='updated',
        scan=None,
        exhausted=False,
        device_scope_request=None,
        page_limit=100,
    )
    visible = []
    while (memory := stream.peek()) is not None:
        visible.append(memory.id)
        stream.consume()
    return visible


@pytest.mark.parametrize('caller', ['list', 'search', 'export', 'cursor'])
def test_every_caller_preserves_visible_decisions(service_mod, monkeypatch, caller):
    monkeypatch.setenv('MEMORY_HISTORICAL_SEARCH_ENABLED', 'on')
    monkeypatch.setattr(service_mod, 'iter_authoritative_product_memory_items', lambda **kwargs: iter(()))
    rows = records(service_mod)
    observed = []
    billed_reads = []
    for on in (False, True):
        enable(monkeypatch, on)
        store = CountingStore(suppression_docs())
        service = service_mod.MemoryService(db_client=store)
        observed.append(consume(service_mod, service, rows, caller))
        billed_reads.append(store.reads)
        if on:
            # Present items are authoritative: their overrides are never queried.
            assert all(
                '/item-' not in path
                for collection, paths in store.queries
                if collection.endswith('overrides')
                for path in paths
            )
    assert observed == [['visible-a', 'visible-b'], ['visible-a', 'visible-b']]
    # Search checks ten aliases and the two unmasked IDs for receipts, independent of the list lever.
    assert billed_reads == ([20, 20] if caller == 'search' else [16, 8])


@pytest.mark.parametrize('collection', ['memory_items', 'memory_historical_overrides'])
@pytest.mark.parametrize('on', [False, True])
def test_malformed_present_authority_remains_503(service_mod, monkeypatch, collection, on):
    enable(monkeypatch, on)
    docs = {f'users/{UID}/{collection}/bad': {'status': 'invalid'}}
    if collection == 'memory_items':
        docs[f'users/{UID}/memory_historical_overrides/bad'] = {'status': 'tombstoned'}
    store = CountingStore(docs)
    with pytest.raises(service_mod.HTTPException) as error:
        service_mod.MemoryService(db_client=store).canonical_statuses(UID, ['bad', 'absent'])
    assert error.value.status_code == 503
    if collection == 'memory_items':
        assert len(store.queries if on else store.get_all_calls) == 1


def test_no_negative_state_survives_call_or_crosses_uid(service_mod, monkeypatch):
    enable(monkeypatch, True)
    store = CountingStore()
    service = service_mod.MemoryService(db_client=store)
    assert service.canonical_statuses(UID, ['a', 'b']) == {}
    store.docs[f'users/{UID}/memory_historical_overrides/a'] = {'status': 'tombstoned'}
    assert service.canonical_statuses(UID, ['a', 'b']) == {'a': service_mod.MemoryItemStatus.tombstoned}
    store.docs[f'users/{UID}/memory_items/a'] = {'status': 'active'}
    assert service.canonical_statuses(UID, ['a', 'b']) == {'a': service_mod.MemoryItemStatus.active}
    assert service.canonical_statuses('other', ['a', 'b']) == {}
    del store.docs[f'users/{UID}/memory_items/a']
    del store.docs[f'users/{UID}/memory_historical_overrides/a']
    assert service.canonical_statuses(UID, ['a', 'b']) == {}


@pytest.mark.parametrize('collection', ['memory_items', 'memory_historical_overrides'])
def test_query_failure_never_admits_historical(service_mod, monkeypatch, collection):
    enable(monkeypatch, True)
    store = CountingStore()
    store.fail_collection = f'users/{UID}/{collection}'
    with pytest.raises(service_mod.HTTPException) as error:
        service_mod.MemoryService(db_client=store).canonical_statuses(UID, ['a', 'b'])
    assert error.value.status_code == 503


def test_unmappable_query_result_never_admits_historical(service_mod, monkeypatch):
    enable(monkeypatch, True)
    store = CountingStore()
    store.extra_snapshot = store.snapshot('users/other/memory_items/a')
    with pytest.raises(service_mod.HTTPException) as error:
        service_mod.MemoryService(db_client=store).canonical_statuses(UID, ['a', 'b'])
    assert error.value.status_code == 503


def test_query_budget_accounts_for_hits_and_empty_floors(service_mod, monkeypatch):
    enable(monkeypatch, True)
    store = CountingStore({f'users/{UID}/memory_items/a': {'status': 'active'}})
    request_budget = budget()
    assert service_mod.MemoryService(db_client=store).canonical_statuses(UID, ['a', 'b'], budget=request_budget) == {
        'a': service_mod.MemoryItemStatus.active,
    }
    assert request_budget.docs_scanned == store.reads == 2
    assert all(0 < kwargs['timeout'] <= 24 and kwargs['retry'] is not None for kwargs in store.query_kwargs)


def test_query_document_budget_exhaustion_propagates(service_mod, monkeypatch):
    enable(monkeypatch, True)
    store = CountingStore()
    with pytest.raises(ListReadBudgetExhausted) as error:
        service_mod.MemoryService(db_client=store).canonical_statuses(UID, ['a', 'b'], budget=budget(max_documents=0))
    assert error.value.reason == 'documents'
    assert len(store.queries) == 1


def test_query_expired_budget_starts_no_rpc(service_mod, monkeypatch):
    enable(monkeypatch, True)
    store = CountingStore()
    with pytest.raises(ListReadBudgetExhausted) as error:
        service_mod.MemoryService(db_client=store).canonical_statuses(UID, ['a', 'b'], budget=budget(clock=lambda: 25))
    assert error.value.reason == 'deadline'
    assert not store.queries


def test_real_sdk_builds_owner_scoped_name_in_queries(service_mod, monkeypatch):
    from google.auth.credentials import AnonymousCredentials
    from google.cloud.firestore_v1 import Client, Query

    enable(monkeypatch, True)
    client = Client(project='wq7-hermetic', credentials=AnonymousCredentials())
    queries = []

    def empty_stream(query):
        queries.append(('/'.join(query._parent._path), query._to_protobuf()))
        return iter(())

    monkeypatch.setattr(Query, 'stream', empty_stream)
    ids = [f'm-{i}' for i in range(31)]
    assert service_mod.MemoryService(db_client=client).canonical_statuses(UID, ids) == {}
    assert len(queries) == 4
    for collection, query in queries:
        assert collection.startswith(f'users/{UID}/')
        assert len(query.from_) == 1
        clause = query.where.field_filter
        assert clause.field.field_path == '__name__'
        assert clause.op == 8  # StructuredQuery.FieldFilter.Operator.IN
        values = clause.value.array_value.values
        assert 1 <= len(values) <= 30
        assert {value.reference_value for value in values} <= {
            f'projects/wq7-hermetic/databases/(default)/documents/{collection}/{memory_id}' for memory_id in ids
        }


def test_new_lever_registered_and_default_off(service_mod):
    assert LEVER in levers.KNOWN_LEVERS
    assert not levers.lever_enabled(LEVER, UID)


@pytest.fixture
def keyword_search(service_mod, monkeypatch):
    from database.firestore_retry import FIRESTORE_NO_RETRY

    monkeypatch.setattr(service_mod.memories_db, "recent_search_memories", service_mod._prod_recent_search_memories)
    monkeypatch.delenv('MEMORY_HISTORICAL_SEARCH_ENABLED', raising=False)
    store = CountingStore()
    collections = store.collection
    root = Mock()
    owner = root.document.return_value
    scan = owner.collection.return_value.order_by.return_value.limit.return_value
    store.collection = lambda path: root if path == 'users' else collections(path)

    def stream(*, timeout, retry):
        root.document.assert_called_with(UID)
        owner.collection.assert_called_with('memories')
        owner.collection.return_value.order_by.assert_called_with('created_at', direction='DESCENDING')
        owner.collection.return_value.order_by.return_value.limit.assert_called_with(32)
        assert timeout > 0 and retry is FIRESTORE_NO_RETRY
        rows = [
            (data['created_at'], path) for path, data in store.docs.items() if path.startswith(f'users/{UID}/memories/')
        ]
        selected = sorted(rows, reverse=True)[:32]
        store.reads += max(1, len(selected))
        return [store.snapshot(path) for _, path in selected]

    def add(key, content, *, age=0, owner_id=UID, **values):
        data = _sample_memory_dict(key)
        data.pop('updated_at')
        data['created_at'] -= timedelta(seconds=age)
        store.docs[f'users/{owner_id}/memories/{key}'] = dict(data, content=content, **values)

    scan.stream.side_effect = stream
    repo = service_mod.MemoryService(db_client=store)
    repo._canonical.search = Mock(return_value=[])
    repo.history.search = Mock(side_effect=AssertionError('unexpected historical vector search'))
    counter = Mock()
    monkeypatch.setattr(service_mod, 'HISTORICAL_KEYWORD_SEARCHES', counter)
    return repo, store, scan, add, counter


@pytest.mark.parametrize(
    ('phrase', 'expected'), [('orchid', ['a', 'b']), ('red orchid', ['b', 'a']), ('a,red.orchid', ['a', 'b'])]
)
def test_unindexed_historical_word_and_phrase_order(keyword_search, phrase, expected):
    repo, store, scan, add, counter = keyword_search
    add('a', 'Orchid pots')
    add('b', 'a RED ORCHID', age=1)
    add('foreign', 'red orchid', owner_id='someone-else')
    result = repo.search(UID, phrase)
    assert [m.memory.id for m in result] == expected
    assert all('someone-else' not in str(c) for c in store.queries + store.get_all_calls)
    counter.labels.assert_called_once_with(outcome='match', window_full='false')
    repo.history.search.assert_not_called()


@pytest.mark.parametrize('stored, incomplete', [(31, False), (32, True)])
def test_a_full_window_is_reported_even_when_some_of_its_rows_are_hidden(
    service_mod, keyword_search, monkeypatch, stored, incomplete
):
    repo, store, scan, add, counter = keyword_search
    report = Mock()
    monkeypatch.setattr(service_mod, 'mark_search_incomplete', report)
    for index in range(stored):
        add(f'row-{index}', 'garden', age=index, hidden=index == 0)

    assert repo.search(UID, 'red orchid') == []
    assert report.called is incomplete


def test_full_page_reserves_only_one_whole_phrase_slot(service_mod, keyword_search):
    repo, store, scan, add, counter = keyword_search
    repo._canonical.search.return_value = [
        service_mod.MemorySearchMatch(service_mod.MemoryDB.model_validate(_sample_memory_dict(key)), score)
        for key, score in [('second', 0.3), ('first', 0.9)]
    ]
    add('loose', 'red leaves')
    assert [m.memory.id for m in repo.search(UID, 'red orchid', limit=2)] == ['first', 'second']
    counter.labels.assert_called_with(outcome='no_match', window_full='false')
    add('older', 'my red orchid', age=5)
    add('newer', 'a red orchid', age=1)
    assert [m.memory.id for m in repo.search(UID, 'red orchid', limit=2)] == ['first', 'newer']
    assert [m.memory.id for m in repo.search(UID, 'red orchid', limit=5)] == [
        'first',
        'second',
        'newer',
        'older',
        'loose',
    ]


def test_historical_archive_word_match_requires_owner_summary(keyword_search):
    repo, _, _, add, _ = keyword_search
    add('archived', 'red orchid', tier='archive')
    add('rejected', 'red orchid', tier='archive', user_review=False)

    assert repo.search(UID, 'red orchid') == []
    summary = repo.search(
        UID, 'red orchid', vector_only=True, owner_summary=True, budget=ListReadBudget.for_request(None, route='test')
    )
    assert [match.memory.id for match in summary] == ['archived']
    repo.history.search.assert_not_called()


def test_historical_window_and_suppression_read_ceiling(keyword_search):
    repo, store, scan, add, counter = keyword_search
    assert repo.search(UID, 'needle') == []
    counter.labels.assert_called_once_with(outcome='empty', window_full='false')
    for i in range(33):
        add(str(i), 'needle' if i == 32 else 'other', age=i)
    assert repo.search(UID, 'needle') == []
    counter.labels.assert_called_with(outcome='no_match', window_full='true')
    store.reads = 0
    assert len(repo.search(UID, 'other', limit=20)) == 10
    assert len(store.get_all_calls[-1]) == 20
    assert store.reads == 32 + 2 + 20 <= 72
    counter.labels.assert_called_with(outcome='match', window_full='true')


@pytest.mark.parametrize('deterministic', [False, True])
def test_unindexed_history_checks_all_suppression_authorities(service_mod, keyword_search, deterministic):
    repo, store, scan, add, counter = keyword_search
    for key, collection in [
        ('item', 'memory_items'),
        ('mask', 'memory_historical_overrides'),
        ('receipt', 'memory_deletion_receipts'),
    ]:
        add(key, 'match')
        identity = service_mod.legacy_backfill_memory_id(uid=UID, legacy_memory_id=key) if deterministic else key
        if key == 'receipt':
            identity = service_mod.privacy_deletion_receipt_id(UID, identity)
        store.docs[f'users/{UID}/{collection}/{identity}'] = {
            'status': 'superseded',
            'uid': UID,
            'receipt_id': identity,
            'schema_version': 'memory_deletion_receipt.v2',
        }
    time = _sample_memory_dict('time')['created_at']
    for key, fields in [
        ('locked', {'is_locked': True}),
        ('invalid', {'invalid_at': time}),
        ('rejected', {'user_review': False}),
        ('archive', {'tier': 'archive'}),
        ('deleted', {'deleted_at': time}),
        ('purged', {'source_state': 'purged'}),
        ('unknown', {'visibility': 'unknown'}),
    ]:
        add(key, 'match', **fields)
    add('visible', 'match')
    assert [m.memory.id for m in repo.search(UID, 'match', limit=20)] == ['visible']


def test_unindexed_skips_ineligible_searches_and_near_deadline(service_mod, keyword_search, monkeypatch):
    repo, store, scan, add, counter = keyword_search
    for query in ['', '  ', '., .']:
        assert repo.search(UID, query) == []
    assert repo.search(UID, 'word', ledger_kinds={'fact'}) == []
    assert repo.search(UID, 'word', vector_only=True) == []
    bounded = ListReadBudget(deadline_monotonic=1, clock=lambda: 0.9)
    assert repo.search(UID, 'word', budget=bounded, owner_summary=True, vector_only=True, single_attempt=True) == []
    monkeypatch.setenv('MEMORY_HISTORICAL_SEARCH_ENABLED', 'on')
    repo.history.search.side_effect = None
    repo.history.search.return_value = []
    repo.search(UID, 'word')
    repo.history.search.assert_called_once()
    scan.stream.assert_not_called()
    assert store.reads == 0


@pytest.mark.parametrize('failure_stage', ['source', 'receipts'])
def test_historical_read_error_preserves_canonical_results(service_mod, keyword_search, monkeypatch, failure_stage):
    from google.api_core.exceptions import ServiceUnavailable

    repo, store, scan, add, counter = keyword_search
    canonical = service_mod.MemorySearchMatch(
        service_mod.MemoryDB.model_validate(_sample_memory_dict('canonical')), 0.5
    )
    repo._canonical.search.return_value = [canonical]
    add('unchecked', 'word')
    failure = ServiceUnavailable('temporarily unavailable')
    if failure_stage == 'source':
        scan.stream.side_effect = failure
    else:
        monkeypatch.setattr(store, 'get_all', Mock(side_effect=failure))

    assert repo.search(UID, 'word', limit=1) == [canonical]
    scan.stream.assert_called_once()
    repo._canonical.search.assert_called_once()
    if failure_stage == 'receipts':
        store.get_all.assert_called_once()
    counter.labels.assert_called_once_with(
        outcome='error', window_full='unknown' if failure_stage == 'source' else 'false'
    )


def test_keyword_search_reuses_decryption_device_scope_and_result_filter(service_mod, keyword_search):
    repo, store, scan, add, counter = keyword_search
    ciphertext = service_mod.memories_db.encryption.encrypt('travel orchid', UID)
    add('protected', ciphertext, data_protection_level='enhanced')
    add('other-device', 'orchid', capture_device_ids=['device-b'])
    add('filtered', 'orchid')
    scope = service_mod.DeviceScopeRequest(device_scope='current', client_device_id='device-a')
    result = repo.search(UID, 'orchid', device_scope_request=scope, result_filter=lambda m: m.id != 'filtered')
    assert [(m.memory.id, m.memory.content) for m in result] == [('protected', 'travel orchid')]


def test_exhausted_owner_summary_deadline_never_opens_history(service_mod, keyword_search):
    repo, store, scan, add, counter = keyword_search
    ticks = [0.0]

    def finish_canonical(*args, **kwargs):
        ticks[0] = 2.0
        return []

    repo._canonical.search.side_effect = finish_canonical
    bounded = ListReadBudget(deadline_monotonic=1, clock=lambda: ticks[0])
    with pytest.raises(ListReadBudgetExhausted):
        repo.search(UID, 'word', budget=bounded, owner_summary=True, single_attempt=True)
    scan.stream.assert_not_called()


@pytest.mark.parametrize('alias', [False, True])
@pytest.mark.parametrize('bounded', [False, True])
def test_vector_search_checks_current_rows_and_both_identities(
    service_mod, keyword_search, monkeypatch, alias, bounded
):
    monkeypatch.setenv('MEMORY_HISTORICAL_SEARCH_ENABLED', 'on')
    repo, store, scan, add, _ = keyword_search
    del repo.history.search
    keys = ['gone', 'deleted', 'purged', 'item', 'override', 'receipt', 'visible']
    vectors = Mock(return_value=[{'memory_id': key, 'score': 0.8} for key in keys])
    monkeypatch.setattr(service_mod.vector_db, 'find_similar_memories', vectors)
    monkeypatch.setattr(service_mod.memories_db, 'get_memories_by_ids', service_mod._prod_get_memories_by_ids)
    refs = store.collection('users').document(UID).collection('memories')
    refs.document.side_effect = lambda key: store.document(f'users/{UID}/memories/{key}')
    add('deleted', 'match', deleted_at=_sample_memory_dict()['created_at'])
    add('purged', 'match', source_state='purged')
    add('visible', 'match')
    for key, collection in [
        ('item', 'memory_items'),
        ('override', 'memory_historical_overrides'),
        ('receipt', 'memory_deletion_receipts'),
    ]:
        add(key, 'match')
        identity = service_mod.legacy_backfill_memory_id(uid=UID, legacy_memory_id=key) if alias else key
        if key == 'receipt':
            identity = service_mod.privacy_deletion_receipt_id(UID, identity)
        store.docs[f'users/{UID}/{collection}/{identity}'] = {
            'status': 'tombstoned',
            'uid': UID,
            'receipt_id': identity,
            'schema_version': 'memory_deletion_receipt.v2',
        }

    hits = repo.search(UID, 'match', limit=10, budget=budget() if bounded else None, owner_summary=bounded)
    assert [hit.memory.id for hit in hits] == ['visible']
    vectors.assert_called_once()
    scan.stream.assert_not_called()
