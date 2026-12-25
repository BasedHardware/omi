from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import firestore

from database import archive_links as links, owner_data_registry
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from utils.batch_pipeline import archive_followup as follow

USER = ('users', 'owner')
SOURCE = (*USER, 'conversations', 'source')
TARGET = (*USER, 'conversations', 'target')
PATH = 'raw-mobile-batch/owner/synthetic'
MARK = (*USER, 'deleted_conversations')


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', 1, raising=False)
    client = StrictFirestore({SOURCE: {'deleted': False}})
    client.write_option = Mock(return_value=None)
    return client


def waiting(client, content='bundle', **extra):
    ref = links.pending(client, 'owner', content)
    client.rows[ref.path] = {
        'owner': 'owner',
        'content': content,
        'paths': [PATH],
        'since': 1,
        'waiting_since': 1,
        'state': 'waiting',
        **extra,
    }
    return ref


def snapshot(ref):
    snap = ref.get()
    snap.reference = ref
    return snap


def bucket():
    blob = Mock(generation=4, metageneration=7, metadata={'conversation_id': 'hint'})
    blob.name = PATH
    return Mock(blob=Mock(return_value=blob)), blob


def test_joined_completion_is_atomic_and_uncertain(store):
    binding = SimpleNamespace(owner_id='owner', content_id='joined')
    originals = [waiting(store, content) for content in ('first', 'second')]
    ledger = {'coalescing': {'members': [{'content_id': c} for c in ('first', 'second')]}}
    tx = store.transaction()
    prepared = links.prepare(store, tx, binding, ledger)
    links.publish(tx, prepared, {'new_memories': ['source']})
    assert len(tx.updates) == 2
    for ref in originals:
        row = store.rows[ref.path]
        assert row['ids'] == ['source'] and row['uncertain'] and row['state'] == 'ready'


def test_suppression_keeps_historical_ids(store):
    ref = waiting(store)
    tx = store.transaction()
    rows = links.prepare(store, tx, SimpleNamespace(owner_id='owner', content_id='bundle'), {})
    links.publish(tx, rows, {'reason_code': 'source_deleted'}, {'updated_memories': ['source']})
    assert store.rows[ref.path]['ids'] == ['source']
    assert store.rows[ref.path]['suppressed']


@pytest.mark.parametrize('when', ['before', 'during', 'after'])
@pytest.mark.parametrize('event', ['delete', 'merge', 'merge_delete', 'manual', 'manual_delete', 'gone'])
def test_delivery_interleavings(store, monkeypatch, when, event):
    ref = waiting(store, state='ready', ids=['source'])
    b, blob = bucket()
    monkeypatch.setattr(links, 'manual_target', lambda *a: 'target' if event.startswith('manual') else None)

    def mutate(**kwargs):
        if event == 'delete':
            store.rows[(*MARK, 'source')] = {'deleted': True}
        else:
            if event.startswith('merge'):
                store.rows[SOURCE] = {'deleted': True, 'sync_merged_into': 'target'}
            else:
                store.rows.pop(SOURCE)
            if event.endswith('delete'):
                store.rows[(*MARK, 'target')] = {'deleted': True}
            elif event != 'gone':
                store.rows[TARGET] = {'deleted': False}

    if when == 'before':
        mutate()
    elif when == 'during':
        blob.patch.side_effect = mutate
    else:
        original = follow.settle

        def after(*args):
            mutate()
            original(*args)

        monkeypatch.setattr(follow, 'settle', after)
    follow.deliver(store, b, snapshot(ref))
    if event == 'gone':
        assert store.rows[ref.path]['state'] == 'unresolved'
        return
    if ref.path in store.rows:
        assert store.rows[ref.path]['edges']['source'] == 'target'
        blob.patch.side_effect = None
        if when == 'after':
            monkeypatch.setattr(follow, 'settle', original)
        follow.deliver(store, b, snapshot(ref))
    assert ref.path not in store.rows
    assert links.final_ids(blob.metadata) == ({'source'} if event == 'delete' else {'source', 'target'})
    assert blob.metadata['conversation_id'] == 'hint'
    assert blob.patch.call_args.kwargs['if_generation_match'] == 4
    assert blob.patch.call_args.kwargs['if_metageneration_match'] == 7
    missed = [r for r in store.rows.values() if r.get('state') == 'missed']
    assert len(missed) == int(event.endswith('delete'))
    blob.delete.assert_not_called()


def test_failed_cas_keeps_work(store):
    ref = waiting(store, state='ready', ids=['source'])
    b, blob = bucket()
    blob.patch.side_effect = PreconditionFailed('conflict')
    with pytest.raises(PreconditionFailed):
        follow.deliver(store, b, snapshot(ref))
    assert ref.path in store.rows


def test_missing_generation_and_account_wipe(store):
    ref = waiting(store, state='ready', ids=['source'])
    b, blob = bucket()
    blob.reload.side_effect = NotFound('gone')
    follow.deliver(store, b, snapshot(ref))
    assert ref.path not in store.rows
    assert ('sync_archive_links', 'owner', ()) in owner_data_registry.owner_stores()


@pytest.mark.parametrize(
    'phase, status, expected',
    [
        ('source_cleanup', 'leased', 'target'),
        ('source_cleanup', 'completed', 'target'),
        ('rolled_back', 'dead_letter', None),
        ('preparing', 'leased', None),
    ],
)
def test_manual_evidence(phase, status, expected):
    client = Mock()
    stream = client.collection.return_value.where.return_value.select.return_value.limit.return_value.stream
    row = dict(phase=phase, status=status, uid='owner', kind='conversation_merge', merge_target_id='target')
    stream.return_value = [Mock(to_dict=lambda: row), Mock(to_dict=lambda: dict(row, uid='other'))]
    assert links.manual_target(client, 'owner', 'source', None) == expected


def test_cached_result_is_queued_without_trusting_hint(store, monkeypatch):
    ref = waiting(store, hint='hint')
    store.rows[(*USER, 'sync_content_ledger', 'bundle')] = {
        'status': 'completed',
        'result': {'updated_memories': ['source']},
    }
    snap = snapshot(ref)
    snap.reference = Mock()
    follow.deliver(store, Mock(), snap)
    fields = snap.reference.update.call_args.args[0]
    assert fields['ids'] == ['source'] and fields['state'] == 'ready'


def test_replayed_completion_cannot_clear_concurrent_registration(store):
    ref = waiting(store, state='ready', ids=['source'])
    old = snapshot(ref)
    old.update_time = 0
    b, blob = bucket()
    follow.deliver(store, b, old)
    assert ref.path in store.rows
    follow.deliver(store, b, snapshot(ref))
    assert ref.path not in store.rows


def test_missing_original_retires_missed_row(store):
    ref = waiting(store, state='missed', path=PATH, generation=4)
    old = snapshot(ref)
    old.reference = Mock()
    b, blob = bucket()
    blob.exists.return_value = False
    follow.deliver(store, b, old)
    old.reference.delete.assert_called_once()
    blob.delete.assert_not_called()


def test_owner_erasure_uses_registered_field(monkeypatch):
    registry = [row for row in owner_data_registry.owner_stores() if row[0] == 'sync_archive_links']
    assert registry == [('sync_archive_links', 'owner', ())]
    monkeypatch.setattr(owner_data_registry, 'owner_stores', lambda: registry)
    pending_row, missed_row = Mock(), Mock()
    client = Mock()
    page = Mock(side_effect=[[pending_row, missed_row], []])
    monkeypatch.setattr(owner_data_registry, '_matches', page)
    owner_data_registry.erase_owner_records('owner', client, Mock())
    assert page.call_args.args[1:4] == ('sync_archive_links', 'owner', 'owner')
    assert client.batch.return_value.delete.call_count == 2
    client.batch.return_value.commit.assert_called_once()


def test_live_alias_uses_authoritative_result(store):
    ref = waiting(store, hint='source')
    canonical = follow.record_identity('owner', 'source')[0]
    store.rows[(*USER, 'sync_content_ledger', 'bundle')] = {'record_content_id': canonical, 'job_id': 'record'}
    store.rows[(*USER, 'sync_content_ledger', canonical)] = {
        'status': 'completed',
        'result': {'new_memories': ['target']},
        'job_id': 'record',
    }
    snap = snapshot(ref)
    snap.reference = Mock()
    follow.deliver(store, Mock(), snap)
    assert snap.reference.update.call_args.args[0]['ids'] == ['target']


def test_suppressed_without_ids_still_records_generation(store):
    ref = waiting(store, state='ready', suppressed=True)
    b, blob = bucket()
    follow.deliver(store, b, snapshot(ref))
    blob.patch.assert_not_called()
    blob.delete.assert_not_called()
    debt = next(row for row in store.rows.values() if row.get('state') == 'missed')
    assert debt['path'] == PATH and debt['generation'] == 4 and debt['uncertain']
