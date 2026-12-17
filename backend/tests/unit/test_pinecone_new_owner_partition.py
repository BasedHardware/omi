"""First-seen owners start in their partition only when the shared namespace holds nothing of theirs."""

import pytest

from database import pinecone_partition_index as adapter
from database import pinecone_partition_state as state
from tests.unit.test_pinecone_partition_index import harness as harness, record  # shared fixture


@pytest.fixture
def ns2(harness, monkeypatch):
    _, raw, _, db = harness
    monkeypatch.delenv(adapter.NEW_OWNER_PARTITION_FAMILIES_ENV, raising=False)
    key = state.PartitionKey('test-index', 'ns2', 'owner-a')
    scoped = adapter.owner_index(raw, key.uid, index_name=key.index_name, firestore_client=db)
    return scoped, raw, key, db


def ns2_record():
    return {'id': 'owner-a-memory', 'values': [0.5, 0.5], 'metadata': {'uid': 'owner-a'}}


def provider_namespaces(raw, method):
    return [call[2]['namespace'] for call in raw.calls if call[0] == method]


def probes(raw):
    return [call for call in raw.calls if call[0] == 'query' and call[2].get('top_k') == 1]


def stored_mode(key, db):
    return db.collection(state.COLLECTION).document(key.document_id).get().to_dict()['mode']


def test_brand_new_owner_search_goes_straight_to_partition(ns2):
    scoped, raw, key, db = ns2
    scoped.query(namespace='ns2', filter={'uid': key.uid}, vector=[1.0, 0.0], top_k=5)
    (probe,) = probes(raw)
    # One filtered top-1 probe of the shared namespace, constrained to this owner.
    assert probe[2]['namespace'] == 'ns2'
    assert probe[2]['filter'] == {'uid': {'$eq': key.uid}}
    assert probe[2]['include_values'] is False and probe[2]['include_metadata'] is False
    assert provider_namespaces(raw, 'query')[-1] == key.partition_namespace
    assert stored_mode(key, db) == 'partitioned'
    # Later searches read the committed route and never probe again.
    scoped.query(namespace='ns2', filter={'uid': key.uid}, vector=[1.0, 0.0], top_k=5)
    assert len(probes(raw)) == 1
    assert provider_namespaces(raw, 'query')[-1] == key.partition_namespace


def test_brand_new_owner_first_write_lands_in_partition(ns2):
    scoped, raw, key, db = ns2
    scoped.upsert(namespace='ns2', vectors=[ns2_record()])
    assert provider_namespaces(raw, 'upsert') == [key.partition_namespace]
    route = state.get_route(key, firestore_client=db)
    assert (route.mode, route.pending_count, route.uncertain_count) == ('partitioned', 0, 0)
    assert len(probes(raw)) == 1


def test_action_item_family_is_on_by_default(harness, monkeypatch):
    _, raw, _, db = harness
    monkeypatch.delenv(adapter.NEW_OWNER_PARTITION_FAMILIES_ENV, raising=False)
    key = state.PartitionKey('test-index', 'ns4', 'owner-a')
    scoped = adapter.owner_index(raw, key.uid, index_name=key.index_name, firestore_client=db)
    scoped.upsert(namespace='ns4', vectors=[ns2_record()])
    assert provider_namespaces(raw, 'upsert') == [key.partition_namespace]


def test_unmigrated_owner_with_shared_vectors_keeps_exact_legacy_behavior(ns2):
    scoped, raw, key, db = ns2
    raw.matches = [{'id': 'owner-a-old', 'score': 0.1}]
    scoped.query(namespace='ns2', filter={'uid': key.uid}, vector=[1.0, 0.0], top_k=5)
    scoped.upsert(namespace='ns2', vectors=[ns2_record()])
    assert stored_mode(key, db) == 'legacy'
    assert provider_namespaces(raw, 'query') == ['ns2', 'ns2']
    assert provider_namespaces(raw, 'upsert') == ['ns2']
    assert len(probes(raw)) == 1


@pytest.mark.parametrize('first_touch', ['query', 'upsert'])
def test_registered_legacy_owner_is_never_probed(ns2, first_touch):
    scoped, raw, key, db = ns2
    state.get_route(key, firestore_client=db)  # registered before this change shipped
    raw.calls.clear()
    if first_touch == 'query':
        scoped.query(namespace='ns2', filter={'uid': key.uid}, vector=[1.0, 0.0], top_k=5)
    else:
        scoped.upsert(namespace='ns2', vectors=[ns2_record()])
    assert probes(raw) == []
    assert [call[2]['namespace'] for call in raw.calls] == ['ns2']
    assert stored_mode(key, db) == 'legacy'


@pytest.mark.parametrize('value', ['off', '', 'none', 'false', '0', 'ns1'])
def test_kill_switch_registers_new_owners_as_legacy(ns2, monkeypatch, value):
    scoped, raw, key, db = ns2
    monkeypatch.setenv(adapter.NEW_OWNER_PARTITION_FAMILIES_ENV, value)
    scoped.upsert(namespace='ns2', vectors=[ns2_record()])
    assert probes(raw) == []
    assert provider_namespaces(raw, 'upsert') == ['ns2']
    assert stored_mode(key, db) == 'legacy'


def test_kill_switch_never_moves_an_owner_already_partitioned(ns2, monkeypatch):
    scoped, raw, key, _ = ns2
    scoped.upsert(namespace='ns2', vectors=[ns2_record()])
    monkeypatch.setenv(adapter.NEW_OWNER_PARTITION_FAMILIES_ENV, 'off')
    scoped.query(namespace='ns2', filter={'uid': key.uid}, vector=[1.0, 0.0], top_k=5)
    assert provider_namespaces(raw, 'query')[-1] == key.partition_namespace


def test_families_outside_the_default_keep_legacy(harness):
    scoped, raw, key, _ = harness  # ns1
    assert key.family not in adapter.new_owner_partition_families()
    scoped.upsert(namespace=key.family, vectors=[record()])
    assert probes(raw) == []
    assert provider_namespaces(raw, 'upsert') == [key.family]


@pytest.mark.parametrize('failure', ['stats', 'query', 'shape'])
def test_failed_or_unreadable_probe_keeps_legacy(ns2, monkeypatch, failure):
    scoped, raw, key, db = ns2
    if failure == 'stats':
        monkeypatch.setattr(raw, 'describe_index_stats', lambda: (_ for _ in ()).throw(TimeoutError('slow')))
    elif failure == 'query':
        original = raw.query

        def flaky(**kwargs):
            if kwargs.get('top_k') == 1:
                raise TimeoutError('slow')
            return original(**kwargs)

        monkeypatch.setattr(raw, 'query', flaky)
    else:
        monkeypatch.setattr(raw, 'query', lambda **kwargs: {'usage': {'read_units': 1}})
    scoped.query(namespace='ns2', filter={'uid': key.uid}, vector=[1.0, 0.0], top_k=5)
    assert stored_mode(key, db) == 'legacy'


def test_route_created_while_probing_wins(ns2, monkeypatch):
    scoped, raw, key, db = ns2
    original = raw.query

    def concurrent_legacy_writer(**kwargs):
        if kwargs.get('top_k') == 1:
            # Another process (e.g. an older image) registers the owner first.
            state.begin_mutation(key, affected_ids=['owner-a-other'], firestore_client=db)
        return original(**kwargs)

    monkeypatch.setattr(raw, 'query', concurrent_legacy_writer)
    scoped.query(namespace='ns2', filter={'uid': key.uid}, vector=[1.0, 0.0], top_k=5)
    assert stored_mode(key, db) == 'legacy'
    assert provider_namespaces(raw, 'query')[-1] == 'ns2'


def test_new_owner_purge_still_covers_both_copies(ns2):
    scoped, raw, key, _ = ns2
    scoped.upsert(namespace='ns2', vectors=[ns2_record()])
    raw.calls.clear()
    scoped.delete_all_copies(namespace='ns2', filter={'uid': key.uid})
    assert set(provider_namespaces(raw, 'delete')) == {'ns2', key.partition_namespace}


def test_owner_summary_first_touch_can_still_probe(ns2):
    """An owner whose first ns2 read is an owner-summary search must not be stranded in legacy."""
    from database.summary_vector_transport import SummaryVectorIndex

    _, raw, key, db = ns2
    summary = SummaryVectorIndex(raw)
    summary.query = lambda **kwargs: raw.query(**{k: v for k, v in kwargs.items() if k != '_request_timeout'})
    scoped = adapter.owner_index(summary, key.uid, index_name=key.index_name, firestore_client=db)
    scoped.query(namespace='ns2', filter={'uid': key.uid}, vector=[1.0, 0.0], top_k=5)
    assert stored_mode(key, db) == 'partitioned'
    assert provider_namespaces(raw, 'query') == ['ns2', key.partition_namespace]
