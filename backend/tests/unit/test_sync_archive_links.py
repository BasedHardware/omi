from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, call

import pytest
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import firestore

from database import archive_links as links, audio_purge, batch_pipeline_coalescing_completion, owner_data_registry
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from utils.batch_pipeline import archive_followup as follow

USER = ('users', 'owner')
SOURCE = (*USER, 'conversations', 'source')
TARGET = (*USER, 'conversations', 'target')
PATH = 'raw-mobile-batch/owner/synthetic'
MARK = (*USER, 'deleted_conversations')
VALID = {'total_segments': 1, 'failed_segments': 0, 'errors': [], 'outcome': 'success'}
EMPTY = {**VALID, 'outcome': 'expected_silence'}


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
    blob.time_created = follow._FIRST_CREATION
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
    owed = Mock()
    monkeypatch.setattr(follow.jobs, 'owe_originals', owed)
    monkeypatch.setattr(follow, '_OWES_SINCE', 1)

    deleted = {'deleted_at': datetime.now(timezone.utc)}

    def mutate(**kwargs):
        if event == 'delete':
            store.rows[(*MARK, 'source')] = deleted
        else:
            if event.startswith('merge'):
                store.rows[SOURCE] = {'deleted': True, 'sync_merged_into': 'target'}
            else:
                store.rows.pop(SOURCE)
            if event.endswith('delete'):
                store.rows[(*MARK, 'target')] = deleted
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
    end = 'source' if event == 'delete' else 'target'
    due = [call('owner', end, 'open', firestore_client=store)] if event.endswith('delete') else []
    # A repeated delivery owes the same again, which changes nothing.
    assert owed.call_args_list[:1] == due and all(again in due for again in owed.call_args_list)
    assert blob.metadata['conversation_id'] == 'hint'
    assert blob.patch.call_args.kwargs['if_generation_match'] == 4
    assert blob.patch.call_args.kwargs['if_metageneration_match'] == 7
    assert not any(r.get('state') == 'missed' for r in store.rows.values())
    blob.delete.assert_not_called()


def test_failed_cas_keeps_work(store):
    ref = waiting(store, state='ready', ids=['source'])
    b, blob = bucket()
    blob.patch.side_effect = PreconditionFailed('conflict')
    with pytest.raises(PreconditionFailed):
        follow.deliver(store, b, snapshot(ref))
    assert ref.path in store.rows


@pytest.mark.parametrize('partial', [True, False])
def test_missing_generation_and_account_wipe(store, partial, monkeypatch):
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', 'false')
    ref = waiting(store, state='ready', ids=['source'], partial=partial)
    ref.delete = Mock(side_effect=lambda *, option: store.rows.pop(ref.path))
    b, blob = bucket()
    blob.reload.side_effect = NotFound('gone')
    follow.deliver(store, b, snapshot(ref))
    assert ref.path not in store.rows
    blob.patch.assert_not_called()
    blob.delete.assert_not_called()
    assert ('sync_archive_links', 'owner', ()) in owner_data_registry.owner_stores()

    client = Mock()
    links.register('owner', 'bundle', PATH, None, firestore_client=client)
    collection = client.collection.return_value
    collection.document.assert_called_once_with(ref.id)
    registration = collection.document.return_value.create.call_args.args[0]
    assert registration['state'] == 'waiting'
    assert list(registration['paths'].values) == [PATH]


def test_missing_partial_path_preserves_and_labels_sibling(store):
    sibling = PATH + '-new'
    ref = waiting(store, state='ready', ids=['source'], partial=True, paths=[sibling, PATH], offset=1)
    ref.update = Mock(side_effect=lambda fields, *, option: store.rows[ref.path].update(fields))
    b, blob = bucket()
    blob.reload.side_effect = NotFound('gone')
    follow.deliver(store, b, snapshot(ref))
    assert store.rows[ref.path]['paths'] == [sibling]
    assert store.rows[ref.path]['offset'] == 0
    assert store.rows[ref.path]['due'] <= follow.time.time()
    blob.patch.assert_not_called()
    b, present = bucket()
    present.name = sibling
    follow.deliver(store, b, snapshot(ref))
    b.blob.assert_called_once_with(sibling, generation=None)
    assert links.final_ids(present.metadata) == {'source'}
    present.patch.assert_called_once()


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
        'result': {**VALID, 'updated_memories': ['source']},
    }
    snap = snapshot(ref)
    snap.reference = Mock()
    follow.deliver(store, bucket()[0], snap)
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
        'result': {**VALID, 'new_memories': ['target']},
        'job_id': 'record',
    }
    snap = snapshot(ref)
    snap.reference = Mock()
    follow.deliver(store, bucket()[0], snap)
    assert snap.reference.update.call_args.args[0]['ids'] == ['target']


def test_suppressed_without_ids_still_records_generation(store):
    ref = waiting(store, state='ready', suppressed=True)
    b, blob = bucket()
    follow.deliver(store, b, snapshot(ref))
    assert blob.metadata[links.UNCERTAIN] == links.INCOMPLETE and links.FINAL not in blob.metadata
    blob.delete.assert_not_called()
    debt = next(row for row in store.rows.values() if row.get('state') == 'missed')
    assert debt['path'] == PATH and debt['generation'] == 4 and debt['uncertain']


@pytest.mark.asyncio
async def test_switch_pauses_all_writers_and_resumes_queue(store, monkeypatch):
    ref = waiting(store, state='ready', ids=['source'])
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', 'false')
    links.register('owner', 'bundle', PATH, 'hint')
    assert links.prepare(None, None, None, None) == []
    assert not await follow.sweep()
    assert ref.path in store.rows
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', 'true')
    monkeypatch.setattr(follow, '_next_counts', float('inf'))
    monkeypatch.setattr(follow, 'due', lambda *_: [snapshot(ref)])
    b, blob = bucket()
    monkeypatch.setattr(
        follow, 'reconcile', lambda snap, *, firestore_client: follow.deliver(firestore_client, b, snap)
    )
    assert await follow.sweep(firestore_client=store)
    assert ref.path not in store.rows
    assert links.final_ids(blob.metadata) == {'source'}


def test_archive_metadata_leaves_existing_routes_unchanged(monkeypatch):

    b, blob = bucket()
    blob.metadata = {links.FINAL: 'invalid'}
    b.list_blobs.side_effect = [[blob], []]
    audio_purge.delete_linked_originals(b, 'owner', 'source', real_gcs=True)
    blob.delete.assert_not_called()


def test_registration_reuses_content_without_replacing_result(monkeypatch):
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', 'false')
    ref = Mock()
    ref.create.side_effect = links.AlreadyExists('exists')
    monkeypatch.setattr(links, 'pending', lambda *_: ref)
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', 'true')
    links.register('owner', 'bundle', PATH, 'hint', firestore_client=Mock())
    patch = ref.update.call_args.args[0]
    assert 'state' not in patch and 'ids' not in patch and 'since' not in patch
    assert list(patch['paths'].values) == [PATH]


def test_provisional_expiry_replaced_at_completion(store, monkeypatch):
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', 'false')
    ref = Mock()
    monkeypatch.setattr(links, 'pending', lambda *a: ref)
    links.register('owner', 'bundle', PATH, None, firestore_client=store)
    initial = ref.create.call_args.args[0]
    duration = links.LEDGER_RETENTION_DAYS * 86400
    assert initial['expiry'] == initial['waiting_expiry'] == initial['since'] + duration
    ref.create.side_effect = links.AlreadyExists('exists')
    links.register('owner', 'bundle', PATH, None, firestore_client=store)
    assert not {'waiting_expiry', 'expiry'}.intersection(ref.update.call_args.args[0])
    tx = Mock()
    links.publish(tx, [(ref, False, initial)], EMPTY, completed_at=initial['since'] + 300)
    patch = tx.update.call_args.args[1]
    assert patch['ready_expiry'] == patch['expiry'] == initial['expiry'] + 300
    assert patch['waiting_expiry'] is firestore.DELETE_FIELD


def test_completed_empty_is_distinct_from_unknown_and_later_linkable(store):
    ref = waiting(store, state='ready', ids=[], empty=True)
    b, blob = bucket()
    blob.metadata = {}
    follow.deliver(store, b, snapshot(ref))
    assert blob.metadata[links.FINAL] == '[]'
    assert follow.storage._archive_linked(blob.metadata) is False
    assert ref.path not in store.rows
    ref = waiting(store, state='ready', ids=['source'])
    follow.deliver(store, b, snapshot(ref))
    assert links.final_ids(blob.metadata) == {'source'}
    assert follow.storage._archive_linked(blob.metadata) is True


def test_alias_empty_requires_completed_authority(store):
    ref = waiting(store, hint='source')
    canonical = follow.record_identity('owner', 'source')[0]
    store.rows[(*USER, 'sync_content_ledger', 'bundle')] = {
        'record_content_id': canonical,
        'job_id': 'job',
        'status': 'completed',
        'result': EMPTY,
    }
    b, blob = bucket()
    for status in ('processing', 'completed'):
        store.rows[(*USER, 'sync_content_ledger', canonical)] = {'job_id': 'job', 'status': status, 'result': EMPTY}
        snap = snapshot(ref)
        snap.reference = Mock()
        follow.deliver(store, b, snap)
        patch = snap.reference.update.call_args.args[0]
        assert patch.get('state', 'waiting') == ('ready' if status == 'completed' else 'waiting')
    blob.patch.assert_not_called()


def test_redirect_cycle_is_counted_daily(store, monkeypatch):
    ref = waiting(store, state='ready', ids=['source'])
    store.rows[SOURCE] = {'sync_merged_into': 'source'}
    b, blob = bucket()
    snap = snapshot(ref)
    snap.reference = Mock()
    monkeypatch.setattr(follow.storage, 'get_private_cloud_sync_bucket', lambda: b)
    start = follow.time.time()
    follow.reconcile(snap, firestore_client=store)
    change = snap.reference.update.call_args.args[0]
    assert change['state'] == 'unresolved' and change['due'] >= start + 86400
    blob.patch.assert_not_called()


@pytest.mark.parametrize('status', [None, 'processing', 'abandoned'])
def test_no_completion_keeps_waiter_while_object_exists(store, status):
    ref = waiting(store, attempts=20)
    if status:
        store.rows[(*USER, 'sync_content_ledger', 'bundle')] = {'status': status}
    snap = snapshot(ref)
    snap.reference = Mock()
    b, blob = bucket()
    blob.exists.return_value = True
    start = follow.time.time()
    follow.deliver(store, b, snap)
    change = snap.reference.update.call_args.args[0]
    assert 'state' not in change and change['due'] >= start + 86400
    snap.reference.delete.assert_not_called()
    blob.patch.assert_not_called()


def test_registration_grace_uses_latest_attempt(store):
    ref = waiting(store, registered=follow.time.time())
    snap = snapshot(ref)
    snap.reference = Mock()
    b, blob = bucket()
    blob.exists.return_value = False
    follow.deliver(store, b, snap)
    snap.reference.delete.assert_not_called()
    blob.exists.assert_not_called()


@pytest.mark.asyncio
async def test_lost_lease_during_counts_clears_gauges(monkeypatch, store):
    monkeypatch.setattr(follow, '_next_counts', 0)
    monkeypatch.setattr(follow, 'due', lambda *_: [])
    monkeypatch.setattr(follow, 'report', lambda *_: [('waiting', 4, 7, 1)])
    await follow.sweep(SimpleNamespace(seconds_left=lambda: 0), firestore_client=store)
    assert not next(iter(follow.WAITING.collect())).samples


def test_positive_empty_proof_only():
    assert links.evidence(VALID) == 'unknown'
    assert links.evidence({**VALID, 'no_recoverable_speech_segments': 1}) == 'empty'
    assert links.evidence({**EMPTY, 'reason_code': 'other'}) == 'unknown'
    assert links.evidence({**EMPTY, 'held_audio': True}) == 'unknown'


def test_incomplete_is_sticky_and_unknown_stays_counted(store):
    ref = waiting(store)
    links.publish(store.transaction(), [(ref, False, store.rows[ref.path])], VALID)
    assert store.rows[ref.path]['state'] == 'waiting'
    b, blob = bucket()
    blob.metadata = {links.UNCERTAIN: links.INCOMPLETE}
    follow.patch(blob, 'owner', {'source'}, True)
    assert blob.metadata[links.UNCERTAIN] == links.INCOMPLETE
    assert links.final_ids(blob.metadata) == {'source'}


@pytest.mark.parametrize('ids', [[], ['source']])
def test_full_coverage_without_ledger(store, ids):
    from database.batch_pipeline_store import FirestoreStore

    ref = waiting(store)
    FirestoreStore('batch_pipeline_prod', firestore_client=store).run(
        lambda tx: links.covered(tx, 'owner', 'bundle', ids)
    )
    b, blob = bucket()
    follow.deliver(store, b, snapshot(ref))
    assert blob.metadata[links.UNCERTAIN] == links.INCOMPLETE
    assert blob.metadata.get(links.FINAL) != '[]'
    assert links.final_ids(blob.metadata) == set(ids)
    assert any(r.get('state') == ('missed' if ids else 'covered') for r in store.rows.values())


@pytest.mark.parametrize('state', ['unresolved', 'waiting'])
def test_unresolved_registration_grace(store, state):
    ref = waiting(store, state=state, registered=follow.time.time(), ids=['source'], partial=True)
    before = ref.get().to_dict()
    b, blob = bucket()
    blob.reload.side_effect = NotFound('registration in progress')
    with pytest.raises(NotFound):
        follow.deliver(store, b, snapshot(ref))
    assert store.rows[ref.path] == before
    blob.patch.assert_not_called()


@pytest.mark.parametrize('version,expected', [(None, links.LEGACY), (1, 'true')])
def test_cached_multipart_marker(store, version, expected):
    ref = waiting(store)
    store.rows[(*USER, 'sync_content_ledger', 'bundle')] = {
        'status': 'completed',
        'result': {**VALID, 'updated_memories': ['source'], 'total_segments': 2, 'archive_evidence_version': version},
    }
    b, blob = bucket()
    snap = snapshot(ref)
    snap.reference = Mock()
    follow.deliver(store, b, snap)
    store.transaction().update(ref, snap.reference.update.call_args.args[0])
    follow.deliver(store, b, snapshot(ref))
    follow.patch(blob, 'owner', {'source'}, True)
    assert blob.metadata[links.UNCERTAIN] == expected
    follow.patch(blob, 'owner', {'source'}, True, incomplete=True)
    follow.patch(blob, 'owner', {'source'}, True, legacy=True)
    assert blob.metadata[links.UNCERTAIN] == links.INCOMPLETE


@pytest.mark.parametrize('repair', [True, False])
def test_old_admission_checks_server_intake(store, repair):
    ref = waiting(store)
    store.rows[(*USER, 'sync_content_ledger', 'bundle')] = {
        'status': 'completed',
        'dispatch_protocol': 'batch_v1',
        'job_id': 'job',
        'result': EMPTY if repair else {**VALID, 'new_memories': ['source']},
    }
    store.rows[('batch_pipeline_prod_intakes', 'job')] = {
        'owner_id': 'owner',
        'content_id': 'bundle',
        **({'wal_overlap_repair': {'cuts': {'0': []}}} if repair else {'coalesce_target': 'joined'}),
    }
    b, blob = bucket()
    snap = snapshot(ref)
    snap.reference = Mock()
    follow.deliver(store, b, snap)
    store.transaction().update(ref, snap.reference.update.call_args.args[0])
    follow.deliver(store, b, snapshot(ref))
    assert blob.metadata.get(links.FINAL) != '[]'
    assert blob.metadata[links.UNCERTAIN] == (links.INCOMPLETE if repair else links.LEGACY)


def test_joined_silence_uses_job_counts_for_member_replay():
    tx = Mock()
    result = {**VALID, 'total_segments': 2, 'silent_segments': 1, 'no_recoverable_speech_segments': 1}
    prepared = [(Mock(), Mock(), {'original_units': 1}, 'target') for _ in range(2)]
    batch_pipeline_coalescing_completion.write(tx, prepared, result, 1)
    for call in tx.update.call_args_list[1::2]:
        receipt = call.args[1]['result']
        assert receipt['total_segments'] == 1
        assert links.evidence(receipt) == 'empty'
        assert links.evidence({**receipt, 'silent_segments': 0}) == 'unknown'


@pytest.mark.parametrize('state', ['waiting', 'ready', 'unresolved'])
@pytest.mark.parametrize('created', [None, follow._FIRST_CREATION - timedelta(microseconds=1)])
def test_replayed_old_original_retires_before_ledger_or_patch(store, state, created):
    ref = waiting(store, state=state, ids=['source'], waiting_expiry=1, partial=True)
    b, blob = bucket()
    blob.time_created = created
    snap = snapshot(ref)
    snap.reference = Mock()
    follow.deliver(store, b, snap)
    snap.reference.delete.assert_called_once_with(option=None)
    snap.reference.update.assert_not_called()
    blob.patch.assert_not_called()
    blob.delete.assert_not_called()


def test_new_original_replayed_after_delivery_keeps_label(store):
    b, blob = bucket()
    for _ in range(2):
        ref = waiting(store, state='ready', ids=['source'], since=follow._FIRST_CREATION.timestamp() + 3600)
        follow.deliver(store, b, snapshot(ref))
        assert ref.path not in store.rows
        assert links.final_ids(blob.metadata) == {'source'}
    blob.patch.assert_called_once()


def test_old_original_does_not_drop_new_sibling(store):
    ref = waiting(store, paths=[PATH, PATH + '-new'], state='ready', ids=['source'])
    b, blob = bucket()
    blob.time_created = None
    snap = snapshot(ref)
    snap.reference = Mock()
    follow.deliver(store, b, snap)
    assert snap.reference.update.call_args.args[0]['paths'] == [PATH + '-new']
    snap.reference.delete.assert_not_called()
    blob.patch.assert_not_called()
