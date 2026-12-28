"""D's deletion hook, storage scope and TTL declaration contracts."""

from types import SimpleNamespace
from unittest.mock import MagicMock
from datetime import datetime, timedelta, timezone

import pytest
from google.api_core.exceptions import NotFound

from database import batch_pipeline_purge as purge, conversation_tombstones
from database.batch_pipeline_privacy import privacy_owner_key
from database.user_data_deletion import purge_user_subtree
from scripts.batch_pipeline_ttl import ttl_resources
from utils.batch_pipeline.retention import delete_batch_object, purge_batch_storage_owner
from database import owner_data_registry


@pytest.fixture(autouse=True)
def _no_declared_root_stores(monkeypatch):
    # The fakes here model users/{uid} only; test_owner_data_registry_emulator covers the declared stores.
    monkeypatch.setattr(owner_data_registry, 'owner_stores', lambda: ())


def test_pending_privacy_artifact_repairs_identity_only_after_object_erasure(monkeypatch):
    monkeypatch.setattr(purge, 'mirror_refresh', MagicMock())
    reference = MagicMock()
    snapshot = SimpleNamespace(id='receipt', reference=reference)
    pending = datetime.now(timezone.utc) + timedelta(minutes=5)
    data = {'uri': 'gs://synthetic/owned-object', 'write_pending_until': pending, 'owner_key': 'mismatched'}

    def erase(owner, uri):
        assert owner == 'synthetic-owner' and uri == data['uri']
        reference.update.assert_not_called()

    assert purge._erase_artifact('synthetic-owner', 'batch_pipeline_prod', snapshot, data, erase) is True
    update = reference.update.call_args.args[0]
    assert update['owner_id'] == 'synthetic-owner'
    assert update['owner_key'] == privacy_owner_key('synthetic-owner')
    assert update['erasure_requested'] is True and update['cleanup_after'] == pending
    assert update['expires_at'] is purge.firestore.DELETE_FIELD
    reference.delete.assert_not_called()


def test_privacy_artifact_foreign_uri_cannot_repair_or_ack_erasure(monkeypatch):
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch')
    factory = MagicMock()
    monkeypatch.setattr('utils.other.local_storage.create_storage_client', factory)
    reference = MagicMock()
    snapshot = SimpleNamespace(id='receipt', reference=reference)
    foreign = f'gs://synthetic-batch/batch-pipeline/batch_pipeline_prod/owners/{privacy_owner_key("other")}/audio/x'
    with pytest.raises(ValueError, match='outside configured owner storage'):
        purge._erase_artifact('synthetic-owner', 'batch_pipeline_prod', snapshot, {'uri': foreign}, delete_batch_object)
    factory.assert_not_called()
    reference.update.assert_not_called()
    reference.delete.assert_not_called()


class Ref:
    def __init__(self, rows, path):
        self.rows, self.path = rows, path

    def collection(self, key):
        return Ref(self.rows, f'{self.path}/{key}')

    document = collection

    def get(self, transaction=None):
        data = self.rows.get(self.path)
        return SimpleNamespace(exists=data is not None, to_dict=lambda: data)

    def create(self, data):
        from google.api_core.exceptions import AlreadyExists

        if self.path in self.rows:
            raise AlreadyExists('synthetic existing tombstone')
        self.rows[self.path] = data

    def update(self, data):
        self.rows[self.path].update(data)

    def delete(self):
        self.rows.pop(self.path, None)


@pytest.mark.parametrize('retry', [False, True])
def test_tombstone_precedes_batch_cleanup_and_failure_is_retryable(monkeypatch, retry):
    rows = {'users/u/conversations/c': {'created_at': 'synthetic'}}
    if retry:
        rows['users/u/deleted_conversations/c'] = {'conversation_id': 'c', 'created_at': 'original'}
    staged = []
    batch = SimpleNamespace(delete=staged.append, commit=lambda: [ref.delete() for ref in staged])
    client = SimpleNamespace(collection=lambda key: Ref(rows, key), batch=lambda: batch)
    monkeypatch.setattr(conversation_tombstones, 'db', client)
    transaction = SimpleNamespace(create=Ref.create, update=Ref.update)
    monkeypatch.setattr(conversation_tombstones, '_in_transaction', lambda _client, body: body(transaction))

    def reject(uid, **kwargs):
        assert kwargs == {'conversation_id': 'c'}
        assert 'users/u/deleted_conversations/c' in rows
        assert rows['users/u/conversations/c']['deleted'] is True
        raise RuntimeError('synthetic cleanup failure')

    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', reject)
    with pytest.raises(RuntimeError, match='cleanup failure'):
        conversation_tombstones.record_deletion('u', 'c')
    assert rows['users/u/deleted_conversations/c']['created_at'] == ('original' if retry else 'synthetic')


def test_account_purge_stops_before_recursive_wipe_if_batch_erasure_fails(monkeypatch):
    client, recursive = MagicMock(), MagicMock()
    monkeypatch.setattr('database.user_data_deletion.get_data_plane_firestore_client', lambda: MagicMock())
    monkeypatch.setattr('database.user_data_deletion._creator_owned_apps', lambda _uid, _client: [])
    monkeypatch.setattr('database.user_data_deletion.read_preserved_plugin_app_ids', lambda *_a, **_kw: frozenset())
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', MagicMock(side_effect=RuntimeError('retry')))
    with pytest.raises(RuntimeError, match='retry'):
        purge_user_subtree('synthetic', client, recursive)
    client.collection.assert_not_called()
    recursive.assert_not_called()


@pytest.mark.parametrize(
    'uri',
    [
        'https://foreign.example/result',
        'gs://foreign-bucket/syncing/u/a',
        'gs://synthetic-batch/syncing/other/a',
        'gs://synthetic-batch/syncing/u/../other/a',
    ],
)
def test_artifact_erasure_rejects_foreign_scope_without_storage_io(monkeypatch, uri):
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch')
    factory = MagicMock()
    monkeypatch.setattr('utils.other.local_storage.create_storage_client', factory)
    with pytest.raises(ValueError, match='outside configured owner storage'):
        delete_batch_object('u', uri)
    factory.assert_not_called()


def test_artifact_erasure_pins_generation_and_missing_object_is_idempotent(monkeypatch):
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch')
    client = MagicMock()
    monkeypatch.setattr('utils.other.local_storage.create_storage_client', lambda: client)
    path = f'batch-pipeline/batch_pipeline_prod/owners/{privacy_owner_key("u")}/results/a/object.enc'
    blob = client.bucket.return_value.blob.return_value
    blob.delete.side_effect = NotFound('synthetic missing')
    delete_batch_object('u', f'gs://synthetic-batch/{path}#42')
    client.bucket.assert_called_once_with('synthetic-batch')
    client.bucket.return_value.blob.assert_called_once_with(path, generation=42)
    blob.delete.assert_called_once_with(if_generation_match=42)


def test_owner_orphan_sweep_stays_inside_owner_namespace_and_checks_versions(monkeypatch):
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch')
    blob = MagicMock(generation='42')
    client = MagicMock()
    client.bucket.return_value.list_blobs.side_effect = [[blob], []]
    monkeypatch.setattr('utils.other.local_storage.create_storage_client', lambda: client)
    purge_batch_storage_owner('u', 'batch_pipeline_prod')
    prefix = f'batch-pipeline/batch_pipeline_prod/owners/{privacy_owner_key("u")}/'
    client.bucket.return_value.list_blobs.assert_any_call(prefix=prefix, versions=True)
    blob.delete.assert_called_once_with(if_generation_match=42)


@pytest.mark.parametrize('prefix', ['wal', 'batch'])
def test_owner_storage_yields_before_deleting_the_next_generation(monkeypatch, prefix):
    from database import account_wipe_budget
    from utils.batch_pipeline.record_wal_erasure import purge_wal_prefix

    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch')
    client = MagicMock()
    bucket = client.bucket.return_value
    first, second = MagicMock(generation='42'), MagicMock(generation='43')
    bucket.list_blobs.return_value = [first, second]
    monkeypatch.setattr('utils.other.local_storage.create_storage_client', lambda: client)
    check = MagicMock(side_effect=[None, account_wipe_budget.ContinueWipe()])
    with account_wipe_budget.file_walks(check), pytest.raises(account_wipe_budget.ContinueWipe):
        if prefix == 'wal':
            purge_wal_prefix(bucket, 'record-wal/synthetic/')
        else:
            purge_batch_storage_owner('synthetic', 'batch_pipeline_prod')
    first.delete.assert_called_once()
    second.delete.assert_not_called()


@pytest.mark.parametrize('reason', ['deleted', 'data_protection'])
def test_only_an_account_wipe_sweeps_the_go_staging_prefix(monkeypatch, reason):
    # Erasing the owner's Go queue drops the rows that name these objects, so the wipe lists the prefix itself.
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch')
    key = privacy_owner_key('synthetic-owner')
    stored = {
        f'batch-pipeline/{namespace}/{root}/{owner}/chunk/audio'
        for namespace in purge.NAMESPACES
        for root in ('owners', 'session-staging/owners')
        for owner in (key, privacy_owner_key('other-owner'))
    }

    def list_blobs(prefix, versions, max_results=None):
        assert versions is True
        return [
            SimpleNamespace(generation='7', delete=lambda if_generation_match, name=name: stored.remove(name))
            for name in sorted(stored)
            if name.startswith(prefix)
        ]

    client = MagicMock()
    client.bucket.return_value.list_blobs.side_effect = list_blobs
    monkeypatch.setattr('utils.other.local_storage.create_storage_client', lambda: client)
    monkeypatch.setattr(purge, 'purge_record_wal_owner', lambda *a: None)
    monkeypatch.setattr(purge.queries, 'owner_documents', lambda *a, **k: [])
    monkeypatch.setattr(purge.queries, 'artifacts_by_owner_id', lambda *a, **k: [])
    monkeypatch.setattr(purge, 'begin_privacy_purge', lambda *a, **k: (1, None))
    monkeypatch.setattr(purge, 'finish_privacy_purge', lambda *a, **k: None)
    monkeypatch.setattr(purge, '_purge_owner_fairness', lambda *a, **k: None)
    monkeypatch.setattr(purge, 'purge_jobstore_owner', lambda *a, **k: 0)

    purge.purge_batch_owner('synthetic-owner', firestore_client=MagicMock(), reason=reason)

    left = {name for name in stored if key in name}
    assert all('/session-staging/' in name for name in left)
    assert bool(left) is (reason != 'deleted')
    assert sum(key not in name for name in stored) == 2 * len(purge.NAMESPACES)


def test_completion_ttl_targets_the_production_database(monkeypatch):
    monkeypatch.delenv('FIRESTORE_DATABASE_ID', raising=False)
    assert all('/databases/omi-uc1/' in resource for resource in ttl_resources('based-hardware'))
    assert all('/databases/(default)/' in resource for resource in ttl_resources('based-hardware-dev'))
    with pytest.raises(ValueError, match='requires a named Firestore database'):
        ttl_resources('based-hardware', '(default)')


def test_completion_ttl_manifest_is_stage_bounded_and_has_no_privacy_authorities():
    resources = ttl_resources('demo-synthetic', 'synthetic-db')
    assert len(resources) == len(set(resources)) == 19
    assert all(resource.endswith('/fields/expires_at') for resource in resources)
    assert {resource.split('/collectionGroups/')[1].split('/')[0] for resource in resources} == {
        f'batch_pipeline_{stage}_{table}'
        for stage in ('prod', 'dev')
        for table in (
            'jobs',
            'results',
            'artifacts',
            'projections',
            'intakes',
            'shadow_jobs',
            'shadow_spend',
            'shadow_lid_probes',
            'shadow_lid_spend',
        )
    } | {'pipeline_ledger'}
    with pytest.raises(ValueError):
        ttl_resources('foreign/path')


def test_account_purge_erases_cohort_membership_and_retries_failures(monkeypatch):
    client, recursive = MagicMock(), MagicMock()
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda uid: None)
    monkeypatch.setattr('database.user_data_deletion._creator_owned_apps', lambda _uid, _client: [])
    data_plane = MagicMock(name='data_plane_client')
    monkeypatch.setattr('database.user_data_deletion.get_data_plane_firestore_client', lambda: data_plane)
    monkeypatch.setattr('database.user_data_deletion.read_preserved_plugin_app_ids', lambda *_a, **_kw: frozenset())
    monkeypatch.setattr(
        'database.user_data_deletion.read_global_preserved_plugin_app_ids', lambda *_a, **_kw: frozenset()
    )
    monkeypatch.setattr('database.user_data_deletion.purge_plugin_user_state', lambda *_a: None)
    client.collection.return_value.document.return_value.get.return_value.exists = False
    audit = MagicMock(name='go_finalization_audit')
    cohort_doc = data_plane.collection.return_value.document.return_value
    cohort_doc.collections.return_value = [audit]
    assert purge_user_subtree('synthetic', client, recursive)['status'] == 'ok'
    data_plane.collection.assert_any_call('rollout_cohorts')
    # Child audit rows are erased on the data-plane client before the parent document.
    recursive.assert_any_call(audit, client=data_plane)
    cohort_doc.delete.assert_called_once_with()
    client.collection.assert_any_call('users')
    data_plane.collection.return_value.document.return_value.delete.side_effect = RuntimeError('retry')
    with pytest.raises(RuntimeError, match='retry'):
        purge_user_subtree('synthetic', client, recursive)


def test_account_purge_removes_creator_owned_public_apps_and_nested_data(monkeypatch):
    client = MagicMock()
    plugins = MagicMock()
    users = MagicMock()
    user_ref = MagicMock()
    user_ref.get.return_value.exists = False
    user_ref.collections.return_value = []
    drafts = MagicMock()
    collections = {'plugins_data': plugins, 'users': users, 'marketplace_drafts': drafts}
    client.collection.side_effect = collections.__getitem__
    users.document.return_value = user_ref

    app_ref = MagicMock()
    api_keys = SimpleNamespace(id='api_keys')
    reviews = SimpleNamespace(id='reviews')
    app_ref.collections.return_value = [api_keys, reviews]
    plugins.document.return_value = app_ref

    recursive = MagicMock()
    data_plane = MagicMock(name='data_plane_client')
    delete_generic_cache = MagicMock()
    delete_app_cache = MagicMock()
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda _uid: None)
    app = MagicMock(id='creator-app', reference=app_ref)
    app.to_dict.return_value = {}
    plugins.where.return_value.stream.return_value = [app]
    orphan = MagicMock()
    drafts.where.return_value.stream.return_value = [orphan]
    monkeypatch.setattr('database.user_data_deletion.get_data_plane_firestore_client', lambda: data_plane)
    monkeypatch.setattr('database.user_data_deletion.read_preserved_plugin_app_ids', lambda *_a, **_kw: frozenset())
    monkeypatch.setattr(
        'database.user_data_deletion.read_global_preserved_plugin_app_ids', lambda *_a, **_kw: frozenset()
    )
    monkeypatch.setattr('database.user_data_deletion.purge_plugin_user_state', lambda *_a: None)
    monkeypatch.setattr('database.user_data_deletion.delete_generic_cache', delete_generic_cache)
    monkeypatch.setattr('database.user_data_deletion.delete_app_cache_by_id', delete_app_cache)
    monkeypatch.setattr('database.user_data_deletion.purge_finalization_jobs', lambda *_a, **_kw: None)
    invalidated_after_app_delete = []
    monkeypatch.setattr(
        'database.user_data_deletion.invalidate_public_approved_apps_cache',
        lambda: invalidated_after_app_delete.append(app_ref.delete.called),
    )

    assert purge_user_subtree('creator', client, recursive)['status'] == 'ok'

    drafts.document.assert_called_once_with('creator-app')
    drafts.document.return_value.delete.assert_called_once_with()
    assert drafts.where.call_args.kwargs['filter'].value == 'creator'
    orphan.reference.delete.assert_called_once_with()
    assert [call.args[0] for call in recursive.call_args_list] == [api_keys, reviews]
    assert all(call.kwargs == {'client': client} for call in recursive.call_args_list)
    app_ref.delete.assert_called_once_with()
    delete_app_cache.assert_called_once_with('creator-app')
    delete_generic_cache.assert_called_once()
    # Every instance drops its catalog copy, and only after the creator's apps are gone.
    assert invalidated_after_app_delete == [True]
    drafts.document.return_value.delete.side_effect = RuntimeError('retry draft')
    with pytest.raises(RuntimeError, match='retry draft'):
        purge_user_subtree('creator', client, recursive)
    app_ref.delete.assert_called_once_with()


def test_from_segments_ttl_policy_is_separately_reviewable_and_defaults_do_not_expand_batch_scope():
    from pathlib import Path

    policy = Path(__file__).resolve().parents[2] / 'deploy' / 'from-segments-retention.json'
    assert ttl_resources('demo-synthetic', policy_path=policy) == [
        'projects/demo-synthetic/databases/(default)/collectionGroups/from_segments_chunks/fields/expires_at'
    ]
    assert len(ttl_resources('demo-synthetic')) == 19


def test_account_operation_ttl_targets_only_replay_receipts():
    import json
    from pathlib import Path

    from database.batch_account_authority import ACCOUNT_OPERATION_RETENTION

    policy = (
        Path(__file__).resolve().parents[2] / 'deploy' / 'batch-pipeline' / 'account-privacy-receipt-retention.json'
    )
    assert json.loads(policy.read_text())['receipt_retention_days'] == ACCOUNT_OPERATION_RETENTION.days == 90
    assert ttl_resources('demo-synthetic', policy_path=policy) == [
        'projects/demo-synthetic/databases/(default)/collectionGroups/account_operations/fields/expires_at'
    ]


class _PathRef:
    """A path-addressed fake Firestore document/collection over one dict."""

    def __init__(self, rows, path):
        self.rows, self.path = rows, path
        self.id = path.rsplit('/', 1)[-1]

    def collection(self, name):
        return _PathRef(self.rows, f'{self.path}/{name}' if self.path else name)

    document = collection

    def get(self, **_):
        data = self.rows.get(self.path)
        return SimpleNamespace(exists=data is not None, to_dict=lambda: data, id=self.id, reference=self)

    def create(self, data, **_):
        self.rows[self.path] = dict(data)

    set = create

    def delete(self):
        self.rows.pop(self.path, None)


@pytest.mark.parametrize(('conversation', 'interrupt'), [(None, False), (None, True), ('c1', False)])
def test_account_and_conversation_purge_erase_sticky_language_decisions(monkeypatch, conversation, interrupt):
    """F1: the per-conversation LID decision carries the owner/conversation keys both erasure scans match."""
    from database import batch_pipeline_language_decisions as decisions

    rows: dict[str, dict] = {}
    client = _PathRef(rows, '')
    decision = decisions.StoredDecision('ja', 0.97, 'audio_lid', 30.0)
    now = datetime.now(timezone.utc)
    for uid, cid in (('synthetic-owner', 'c1'), ('synthetic-owner', 'c2'), ('other-owner', 'c1')):
        for namespace in purge.NAMESPACES:
            # The exact document the fenced memo write stores.
            rows[f'{namespace}_{decisions.TABLE}/{decisions.document_id(uid, cid)}'] = decisions.row(
                uid, cid, decision, now
            )
    rows['users/synthetic-owner/deleted_conversations/c1'] = {'conversation_id': 'c1'}

    def owner_documents(_client, namespace, table, key, *, after=None, existence_only=False, transaction=None):
        if after is not None:
            return []
        prefix = f'{namespace}_{table}/'
        return [
            _PathRef(rows, path).get()
            for path, row in sorted(rows.items())
            if path.startswith(prefix) and row.get('owner_key') == key
        ]

    monkeypatch.setattr(purge.queries, 'owner_documents', owner_documents)
    monkeypatch.setattr(purge.queries, 'artifacts_by_owner_id', lambda *a, **k: [])
    monkeypatch.setattr(purge, 'begin_privacy_purge', lambda *a, **k: (1, None))
    monkeypatch.setattr(purge, 'finish_privacy_purge', lambda *a, **k: None)
    monkeypatch.setattr(purge, '_purge_owner_fairness', lambda *a, **k: None)
    monkeypatch.setattr(purge, 'purge_jobstore_owner', lambda *a, **k: 0)
    monkeypatch.setattr(purge, 'mirror_refresh', lambda *a, **k: None)

    def remaining(uid):
        return sorted(
            (namespace, cid)
            for namespace in purge.NAMESPACES
            for cid in ('c1', 'c2')
            if f'{namespace}_{decisions.TABLE}/{decisions.document_id(uid, cid)}' in rows
        )

    finished = []
    if interrupt:
        monkeypatch.setattr(purge, 'finish_privacy_purge', lambda *a, **k: finished.append(True))

        def stop_after_first_row():
            if len(remaining('synthetic-owner')) < 4:
                raise TimeoutError('yield')

        with pytest.raises(TimeoutError, match='yield'):
            purge.purge_batch_owner(
                'synthetic-owner',
                firestore_client=client,
                delete_uri=lambda *a: None,
                check_budget=stop_after_first_row,
            )
        assert len(remaining('synthetic-owner')) == 3 and not finished

    erased = purge.purge_batch_owner(
        'synthetic-owner', firestore_client=client, conversation_id=conversation, delete_uri=lambda *a: None
    )
    if interrupt:
        assert finished == [True]
    if conversation is None:
        assert erased == (3 if interrupt else 4) and remaining('synthetic-owner') == []
    else:
        assert erased == 2 and remaining('synthetic-owner') == sorted((ns, 'c2') for ns in purge.NAMESPACES)
    # Another owner's decision for a same-named conversation is never touched.
    assert remaining('other-owner') == sorted((ns, 'c1') for ns in purge.NAMESPACES)


@pytest.mark.parametrize(
    'target,lever',
    [
        ('/v2/sync-local-files', 'sync_upload_transaction_reads'),
        ('/v2/sync-local-files/{job_id}', 'sync_status_transaction_reads'),
    ],
)
def test_sync_store_reuses_only_the_current_transaction_snapshots(monkeypatch, target, lever):
    import json
    from collections import Counter
    from database import batch_pipeline_store as store
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from database.firestore_read_origin import bind_read_scope, reset_read_scope

    class CountingRef:
        def __init__(self, client, path):
            self._client, self.path = client, path

        def collection(self, key):
            return CountingRef(self._client, f'{self.path}/{key}')

        document = collection

        def get(self, *, transaction):
            reads[self.path] += 1
            doc = data.get(self.path)
            return SimpleNamespace(exists=doc is not None, to_dict=lambda: dict(doc or {}))

    uid, cid = 'u', 'c'
    conversation = f'users/{uid}/conversations/{cid}'
    tombstone = f'users/{uid}/deleted_conversations/{cid}'
    data = {f'users/{uid}': {'data_protection_level': 'enhanced'}, conversation: {'deleted': False}}
    reads = Counter()
    raw_transaction = object()
    client = SimpleNamespace(transaction=lambda: raw_transaction)
    client.collection = lambda key: CountingRef(client, key)
    monkeypatch.setattr(store.firestore, 'transactional', lambda function: function)
    monkeypatch.setattr(store, 'contention_retry_enabled', lambda: False)
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    batch_store = store.FirestoreStore('batch_pipeline_prod', firestore_client=client)

    def body(tx):
        assert tx.get('conversations', f'{uid}/{cid}') == {'deleted': False}
        assert tx.check_privacy(uid, [cid], expected_generation=0) == 0
        return tx.check_privacy(uid, [cid], expected_generation=0)

    scope = bind_read_scope({'type': 'http', 'route': SimpleNamespace(path=target)})
    try:
        # Each privacy check reads afresh when killed. Shadow also reads an independent candidate.
        for overrides, expected in (({lever: 0}, (3, 2)), ({'privacy_checks_shadow': 100}, (5, 4))):
            reads.clear()
            monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps(overrides))
            assert batch_store.run(body) == 0
            assert (reads[conversation], reads[tombstone]) == expected

        reads.clear()
        monkeypatch.delenv('FIRESTORE_READ_LEVERS', raising=False)
        assert batch_store.run(body) == 0
        assert reads[conversation] == reads[tombstone] == 1
        assert reads[f'batch_pipeline_privacy/{privacy_owner_key(uid)}'] == 2
        assert reads[f'account_deletions/{uid}'] == 2

        # Even if the SDK reuses its Transaction object for a callback retry,
        # the old negative snapshot cannot authorize the next attempt.
        data[tombstone] = {'deleted': True}
        with pytest.raises(BatchPrivacyBlocked, match='conversation_deleted'):
            batch_store.run(body)
        assert reads[tombstone] == 2
    finally:
        reset_read_scope(scope)


@pytest.mark.parametrize('step', ['begin', 'job', 'group', 'fairness', 'finish'])
def test_owner_erase_replaces_expired_transaction_and_preserves_other_owner(monkeypatch, step):
    from google.api_core.exceptions import InvalidArgument
    from database import _client, batch_pipeline_coalescing as coalescing, batch_pipeline_privacy as privacy
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument

    owner, ns = 'synthetic', purge.NAMESPACES[0]
    key = privacy_owner_key(owner)
    privacy_path = (privacy.PRIVACY_COLLECTION, key)
    job = (ns + '_jobs', 'part')
    queue = (ns + '_queues', '0_' + key)
    group = (ns + '_coalesce_groups', 'group')
    other = (ns + '_queues', '0_' + privacy_owner_key('other'))
    db = StrictFirestore(
        {
            privacy_path: {'generation': 7, 'purging': True, 'blocked': True},
            job: {'owner_key': key, 'priority': 0},
            queue: {'head': 'part', 'tail': 'part'},
            group: {'owner_id': owner, 'quota_released': True},
            other: {'head': 'other'},
        },
        require_begun=True,
    )
    get = StrictFirestoreDocument.get
    revision = datetime.now(timezone.utc)

    def expire_first(ref, *, transaction):
        if len(db.transactions) == 1:
            raise InvalidArgument('The referenced transaction has expired or is no longer valid.')
        transaction.write_results = [SimpleNamespace(update_time=revision)]
        # This fixture supports flat updates but not the privacy generation merge.
        if step == 'begin':

            def merge_existing(reference, patch, *, merge):
                assert merge and reference.path == privacy_path
                transaction.update(reference, patch)

            transaction.set = merge_existing
        return get(ref, transaction=transaction)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', expire_first)
    monkeypatch.setattr(_client, 'equal_jitter_delay', lambda *args: 0)
    monkeypatch.setattr(purge.queries, 'predecessor_documents', lambda *args: [])
    monkeypatch.setattr(purge, 'mirror_refresh', MagicMock())
    monkeypatch.setattr(privacy, 'push_owner_privacy', MagicMock())
    if step == 'begin':
        assert privacy.begin_privacy_purge(db, owner, blocked=True) == (8, revision)
        assert db.rows[privacy_path]['generation'] == 8
        privacy.push_owner_privacy.assert_called_once()
    elif step == 'job':
        snapshot = SimpleNamespace(reference=db.document('/'.join(job)), id='part')
        purge._delete_job(db, ns, snapshot, retain_ordering=False)
        assert job not in db.rows and queue not in db.rows
        purge.mirror_refresh.assert_called_once()
    elif step == 'group':
        coalescing.purge_group(db, ns, 'group', owner)
        assert group not in db.rows
    elif step == 'fairness':
        purge._purge_owner_fairness(db, ns, key)
        assert queue not in db.rows
        purge.mirror_refresh.assert_called_once()
    else:
        privacy.finish_privacy_purge(db, owner, 7)
        assert db.rows[privacy_path]['purging'] is False
        privacy.push_owner_privacy.assert_called_once()
    assert len(db.transactions) == 2 and db.transactions[0] is not db.transactions[1]
    assert db.rows[other] == {'head': 'other'} and db.rows[privacy_path]['blocked'] is True
