"""Physical read and parity guards for Developer mixed canonical/legacy lists."""

import logging
from datetime import datetime, timedelta, timezone

import pytest
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable

from database import memories
from database.conversation_markers import ConversationMarkersUnavailable
from models.memories import MemoryDB
from models.product_memory import MemoryItem
from tests.unit.test_external_list_nested_budget import Store, budget
from utils.memory import read_resilience
from utils.memory.developer_memory_list import read_developer_memories
from utils.memory.memory_service import MemoryService
from utils.other.list_budget import ListReadBudget


@pytest.fixture(autouse=True)
def fresh_admission(monkeypatch):
    ticks = iter(range(10000))
    monkeypatch.setattr(read_resilience, '_retry_allowance', read_resilience.RetryAllowance(clock=lambda: next(ticks)))


def legacy_rows(count=360):
    now = datetime(2026, 10, 18, tzinfo=timezone.utc)
    return {
        f'users/owner/memories/h-{i:04}': {
            'id': f'h-{i:04}',
            'content': f'Legacy durable fact {i}',
            'category': 'work' if i % 19 == 0 else 'interesting',
            # Ties plus updated/created disagreement exercise both streams.
            'created_at': now - timedelta(seconds=i // 2),
            **({'updated_at': now - timedelta(seconds=i // 3)} if i % 3 else {}),
            **({'user_review': False} if i % 23 == 1 else {}),
            **({'invalid_at': now} if i % 29 == 2 else {}),
            'data_protection_level': 'standard',
            'reviewed': False,
        }
        for i in range(count)
    }


def canonical_row(memory_id, now):
    return MemoryItem(
        memory_id=memory_id,
        ledger_commit_id='test',
        ledger_sequence=1,
        uid='owner',
        version=1,
        tier='long_term',
        status='active',
        processing_state='processed',
        source_state='active',
        content='Canonical durable fact',
        sensitivity_labels=[],
        visibility='private',
        user_asserted=True,
        captured_at=now,
        updated_at=now,
    ).model_dump(mode='python')


def read(service, monkeypatch, *, enabled, limit=26, offset=0, allowed=None, documents=25000):
    if enabled:
        monkeypatch.delenv('OMI_DEV_MEMORY_REUSE_READ_WINDOWS_ENABLED', raising=False)
    else:
        monkeypatch.setenv('OMI_DEV_MEMORY_REUSE_READ_WINDOWS_ENABLED', 'false')
    allowance = budget(documents)
    allowance.route = 'developer-memories'
    page = read_developer_memories(
        service,
        'owner',
        limit=limit,
        offset=offset,
        allowed=allowed,
        budget=allowance,
        response_model=MemoryDB,
        logger=logging.getLogger(__name__),
    )
    return [row.model_dump(mode='json') for row in page], allowance


@pytest.mark.parametrize('offset,limit', [(0, 1000), (510, 5)])
def test_linked_history_filters_tombstones_before_offset_and_refills(monkeypatch, offset, limit):
    rows = legacy_rows(540)
    for i, row in enumerate(rows.values()):
        row.pop('invalid_at', None)
        row.pop('user_review', None)
        row.update(conversation_id=f'c-{i}', updated_at=row['created_at'])
    rows['users/owner/deleted_conversations/c-0'] = {}
    rows['users/owner/deleted_conversations/c-512'] = {}
    store = Store(rows)
    service = MemoryService(db_client=store)
    monkeypatch.setattr(service._canonical, 'read', lambda *a, **k: [])
    page, allowance = read(service, monkeypatch, enabled=True, limit=limit, offset=offset)
    expected = [f'h-{i:04}' for i in range(540) if i not in (0, 512)]
    assert [row['id'] for row in page] == expected[offset : offset + limit]
    assert not allowance.truncated


def linked_window(monkeypatch, store, sources):
    service = MemoryService(db_client=store)
    now = datetime(2026, 10, 18, tzinfo=timezone.utc)
    rows = [
        MemoryDB(id=str(i), uid='owner', content='fact', created_at=now, updated_at=now, conversation_id=source)
        for i, source in enumerate(sources)
    ]
    monkeypatch.setattr(service, '_read_merged_window', lambda uid, limit, offset, **kw: rows[offset : offset + limit])
    return service


@pytest.mark.parametrize('recovers', [True, False])
def test_marker_retry_shares_deadline_and_never_replays_scan(monkeypatch, recovers):
    store = Store({'users/owner/deleted_conversations/hidden': {}})
    service = linked_window(monkeypatch, store, ['hidden', 'visible'])
    clock = 23.0
    allowance = ListReadBudget(deadline_monotonic=24, route='developer-memories', clock=lambda: clock)
    timeouts = []
    get_all = store.get_all

    def timed_read(refs, *, timeout, **kwargs):
        nonlocal clock
        if all('/conversations/' in ref.path for ref in refs):
            assert timeout == 0.5
            return get_all(refs, **kwargs)
        timeouts.append(timeout)
        if recovers and len(timeouts) == 2:
            return get_all(refs, **kwargs)
        clock += timeout
        raise DeadlineExceeded('timeout')

    monkeypatch.setattr(store, 'get_all', timed_read)
    if recovers:
        page = service.read('owner', limit=2, budget=allowance)
        assert [row.id for row in page] == ['1']
        assert not allowance.truncated
    else:
        with pytest.raises(ConversationMarkersUnavailable):
            service.read('owner', limit=2, budget=allowance)
    assert timeouts == [0.5, 0.25]
    assert allowance.docs_scanned == (5 if recovers else 4)


@pytest.mark.parametrize('offset', [0, 1])
@pytest.mark.parametrize('failure', ['deadline', 'documents', 'timeout'])
def test_verification_stops_at_first_unchecked_link(monkeypatch, offset, failure):
    store = Store({})
    service = linked_window(monkeypatch, store, [None, 'unchecked', None])
    allowance = ListReadBudget(
        deadline_monotonic=24,
        route='developer-memories',
        clock=lambda: 24 if failure == 'deadline' else 0,
        max_documents=0 if failure == 'documents' else 100,
    )
    calls = []

    def timeout(refs, **kwargs):
        calls.append(kwargs['timeout'])
        raise DeadlineExceeded('timeout')

    monkeypatch.setattr(store, 'get_all', timeout)
    if offset:
        with pytest.raises(ConversationMarkersUnavailable):
            service.read('owner', limit=2, offset=offset, budget=allowance)
    else:
        page = service.read('owner', limit=3, budget=allowance)
        assert [row.id for row in page] == ['0']
    assert allowance.truncated
    assert calls == ([2.0, 2.0] if failure == 'timeout' else [])
    assert store.streams == 0


def test_failed_refill_keeps_verified_prefix_only(monkeypatch):
    store = Store({'users/owner/deleted_conversations/hidden': {}})
    service = linked_window(monkeypatch, store, ['hidden', 'visible', 'unchecked', None])
    get_all = store.get_all

    def read_markers(refs, **kwargs):
        if any(ref.path.endswith('/unchecked') for ref in refs):
            raise DeadlineExceeded('timeout')
        return get_all(refs, **kwargs)

    monkeypatch.setattr(store, 'get_all', read_markers)
    page, allowance = read(service, monkeypatch, enabled=True, limit=2)
    assert [row['id'] for row in page] == ['1']
    assert allowance.truncated


@pytest.mark.parametrize('allowed,offset', [(None, 0), (None, 180), ({'system'}, 0), ({'system'}, 6)])
def test_mixed_pages_keep_rows_and_order_and_reduce_repeated_reads(monkeypatch, allowed, offset):
    rows = legacy_rows()
    now = datetime(2026, 10, 19, tzinfo=timezone.utc)
    rows['users/owner/memory_items/canonical'] = canonical_row('canonical', now)
    for i in range(25):
        memory_id = f'h-{i:04}'
        rows[f'users/owner/memory_items/{memory_id}'] = canonical_row(memory_id, now - timedelta(seconds=i))
    for i in range(25, 45):
        rows[f'users/owner/memory_historical_overrides/h-{i:04}'] = {'status': 'tombstoned'}
    baseline_store = Store(rows)
    expected, old_budget = read(
        MemoryService(db_client=baseline_store),
        monkeypatch,
        enabled=False,
        offset=offset,
        allowed=allowed,
        limit=8 if allowed else 26,
    )
    store = Store(rows)
    actual, new_budget = read(
        MemoryService(db_client=store),
        monkeypatch,
        enabled=True,
        offset=offset,
        allowed=allowed,
        limit=8 if allowed else 26,
    )
    assert actual == expected and actual
    assert any(row['id'].startswith('h-') for row in actual)
    assert not new_budget.truncated and not old_budget.truncated
    assert store.physical == new_budget.docs_scanned <= baseline_store.physical == old_budget.docs_scanned
    if allowed:
        assert store.physical < baseline_store.physical * 0.7
    print(f'category={allowed} offset={offset}: old={baseline_store.physical} new={store.physical}')


def test_suppressed_history_expansion_seeks_once_and_keeps_legacy_tail(monkeypatch):
    rows = legacy_rows(600)
    for i in range(550):
        rows[f'users/owner/memory_historical_overrides/h-{i:04}'] = {'status': 'tombstoned'}
    old = Store(rows)
    old_service = MemoryService(db_client=old)
    monkeypatch.setattr(old_service._canonical, 'read', lambda *a, **k: [])
    expected, _ = read(old_service, monkeypatch, enabled=False)
    store = Store(rows)
    service = MemoryService(db_client=store)
    monkeypatch.setattr(service._canonical, 'read', lambda *a, **k: [])
    actual, allowance = read(service, monkeypatch, enabled=True)
    assert actual == expected and len(actual) == 26
    # Firestore omits missing updated_at, includes all created_at rows. Each
    # stream is consumed at most once even through repeated adapter expansions.
    query_docs = sum(window[3] for window in store.windows)
    assert query_docs == 600 + 400
    assert store.physical == allowance.docs_scanned < old.physical
    print(f'suppressed legacy: old={old.physical} new={store.physical}, index={query_docs}')


def test_read_state_does_not_survive_requests_or_share_status_results(monkeypatch):
    store = Store(legacy_rows(60))
    service = MemoryService(db_client=store)
    monkeypatch.setattr(service._canonical, 'read', lambda *a, **k: [])
    first, _ = read(service, monkeypatch, enabled=True, limit=1)
    victim = first[0]['id']
    store.rows[f'users/owner/memory_historical_overrides/{victim}'] = {'status': 'tombstoned'}
    second, _ = read(service, monkeypatch, enabled=True, limit=1)
    assert second and second[0]['id'] != victim
    now = datetime(2026, 10, 20, tzinfo=timezone.utc)
    store.rows['users/owner/memories/new'] = {
        'id': 'new',
        'content': 'New legacy fact',
        'category': 'work',
        'created_at': now,
        'data_protection_level': 'standard',
    }
    third, _ = read(service, monkeypatch, enabled=True, limit=1)
    assert third[0]['id'] == 'new'


def test_index_state_replays_exact_smaller_prefix_and_rejects_other_scope():
    store = Store(legacy_rows(60))
    state = memories.MemoryListIndexState('owner')
    memories.list_memory_updated_or_created_index('owner', 30, firestore_client=store, index_state=state)
    before = store.physical
    actual = memories.list_memory_updated_or_created_index('owner', 4, firestore_client=store, index_state=state)
    assert store.physical == before
    expected = memories.list_memory_updated_or_created_index('owner', 4, firestore_client=Store(store.rows))
    assert actual == expected
    with pytest.raises(ValueError, match='cannot cross'):
        memories.list_memory_updated_or_created_index('other', 4, firestore_client=store, index_state=state)
    with pytest.raises(ValueError, match='cannot cross'):
        memories.list_memory_updated_or_created_index('owner', 4, firestore_client=Store(store.rows), index_state=state)


def test_budget_exhaustion_preserves_truncation_without_4xx(monkeypatch):
    store = Store(legacy_rows())
    service = MemoryService(db_client=store)
    monkeypatch.setattr(service._canonical, 'read', lambda *a, **k: [])
    page, allowance = read(service, monkeypatch, enabled=True, allowed={'system'}, documents=400)
    assert allowance.truncated and store.physical == allowance.docs_scanned
    assert all(row['category'] == 'system' for row in page)


def test_provider_retry_drops_retained_prefix_and_sees_new_history(monkeypatch):
    class RetryStore(Store):
        failed = False

        def get_all(self, refs, **kwargs):
            if not self.failed:
                self.failed = True
                # The first attempt has already read metadata. A fresh attempt
                # must not trust those cursors or miss an intervening new row.
                assert self.windows
                self.rows['users/owner/memories/arrived'] = {
                    'id': 'arrived',
                    'content': 'New fact during provider recovery',
                    'category': 'interesting',
                    'created_at': datetime(2026, 10, 21, tzinfo=timezone.utc),
                    'data_protection_level': 'standard',
                }
                raise ServiceUnavailable('synthetic transient status read')
            return super().get_all(refs, **kwargs)

    store = RetryStore(legacy_rows(60))
    service = MemoryService(db_client=store)
    monkeypatch.setattr(service._canonical, 'read', lambda *a, **k: [])
    page, allowance = read(service, monkeypatch, enabled=True, limit=1)
    assert store.failed and page[0]['id'] == 'arrived'
    assert allowance.docs_scanned == store.physical and not allowance.truncated
