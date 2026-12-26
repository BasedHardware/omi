"""Fail-closed creator-app holdback during account deletion."""

from __future__ import annotations

import json
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

fakeredis = pytest.importorskip('fakeredis')

from database import account_deletion_transitions  # noqa: E402
from database import redis_db  # noqa: E402
from database import user_data_deletion  # noqa: E402
from database import users as users_db  # noqa: E402
from database.account_deletion_plugin_holdback import (  # noqa: E402
    PLUGIN_HOLDBACK_COLLECTION,
    PLUGIN_HOLDBACK_MANIFEST_DOC_ID,
    PRESERVE_PLUGIN_APP_IDS_FIELD,
    PluginHoldbackMarkerMissingError,
    PluginHoldbackReadError,
    build_global_plugin_holdback_documents,
    log_plugin_holdback_unavailable,
    read_preserved_plugin_app_ids,
    resolve_preserved_plugin_app_ids_for_account,
    validate_preserved_plugin_app_ids,
)
from services.users import account_deletion_recheck  # noqa: E402
from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules  # noqa: E402
from tests.support.account_deletion_import_stubs import (  # noqa: E402
    account_deletion_holds_stub,
    account_deletion_plugin_holdback_stub,
    account_deletion_policy_stub,
)

_BACKEND = Path(__file__).resolve().parents[2]
UID = 'owner-uid'
OTHER_UID = 'other-uid'


class _Snapshot:
    def __init__(self, ref, data):
        self.reference = ref
        self.id = ref.id
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _Query:
    def __init__(self, store, collection_name, field, value, op='=='):
        self._store = store
        self._collection_name = collection_name
        self._field = field
        self._value = value
        self._op = op

    def select(self, _fields):
        return self

    def limit(self, _n):
        return self

    def stream(self):
        results = []
        for path, data in sorted(self._store.docs.items()):
            if len(path) == 2 and path[0] == self._collection_name:
                val = data.get(self._field)
                matched = val in self._value if self._op == 'in' else val == self._value
                if matched:
                    results.append(_Snapshot(_DocRef(self._store, path), data))
        return results


class _CollectionRef:
    def __init__(self, store, path):
        self._store = store
        self.path = path
        self.id = path[-1]

    @property
    def parent(self):
        return _DocRef(self._store, self.path[:-1]) if len(self.path) > 1 else None

    def document(self, doc_id=None):
        if doc_id is None:
            self._store._auto_id += 1
            doc_id = f'auto-{self._store._auto_id}'
        return _DocRef(self._store, (*self.path, doc_id))

    def where(self, field=None, op=None, value=None, *, filter=None):
        if filter is not None:
            return _Query(self._store, self.path[0], filter.field_path, filter.value, filter.op_string)
        return _Query(self._store, self.path[0], field, value, op or '==')

    def list_documents(self, page_size=None):
        prefix_len = len(self.path)
        ids = sorted(
            {path[prefix_len] for path in self._store.docs if len(path) > prefix_len and path[:prefix_len] == self.path}
        )
        if page_size is not None:
            ids = ids[:page_size]
        return iter([self.document(doc_id) for doc_id in ids])

    def stream(self):
        return [doc.get() for doc in self.list_documents() if doc.get().exists]


class _DocRef:
    def __init__(self, store, path):
        self._store = store
        self.path = path
        self.id = path[-1]

    @property
    def parent(self):
        return _CollectionRef(self._store, self.path[:-1])

    def collection(self, name):
        return _CollectionRef(self._store, (*self.path, name))

    def collections(self):
        prefix_len = len(self.path)
        names = sorted(
            {
                path[prefix_len]
                for path in self._store.docs
                if len(path) > prefix_len + 1 and path[:prefix_len] == self.path
            }
        )
        return [self.collection(name) for name in names]

    def get(self, transaction=None):
        if self.path[0] == 'account_deletions' and self._store.marker_get_error is not None:
            raise self._store.marker_get_error
        return _Snapshot(self, self._store.docs.get(self.path))

    def set(self, data, merge=False):
        if merge and self.path in self._store.docs:
            self._store.docs[self.path].update(data)
        else:
            self._store.docs[self.path] = dict(data)

    def delete(self):
        self._store.deleted_paths.append(self.path)
        self._store.docs.pop(self.path, None)


class _Batch:
    def __init__(self, store):
        self._store = store
        self._ops = []

    def set(self, ref, data):
        self._ops.append(('set', ref, data))

    def delete(self, ref, option=None):
        self._ops.append(('delete', ref, option))

    def commit(self):
        for op, ref, payload in self._ops:
            if op == 'set':
                ref.set(payload)
            else:
                ref.delete()


class _FakeFirestore:
    def __init__(self):
        self.docs: dict[tuple[str, ...], dict] = {}
        self.deleted_paths: list[tuple[str, ...]] = []
        self.marker_get_error: Exception | None = None
        self._auto_id = 0

    def collection(self, name):
        return _CollectionRef(self, (name,))

    def get_all(self, refs, field_paths=None):
        return [ref.get() for ref in refs]

    def batch(self):
        return _Batch(self)

    def write_option(self, exists=True):
        return {'exists': exists}


def _delete_collection(col_ref, client=None):
    for doc_ref in list(col_ref.list_documents()):
        for sub in doc_ref.collections():
            _delete_collection(sub, client=client)
        doc_ref.delete()


def _pkg(name: str) -> AutoMockModule:
    mod = AutoMockModule(name)
    mod.__path__ = []
    return mod


def _seed_empty_global_holdback(store: _FakeFirestore) -> None:
    manifest_doc, shard_docs = build_global_plugin_holdback_documents(frozenset())
    store.docs[(PLUGIN_HOLDBACK_COLLECTION, PLUGIN_HOLDBACK_MANIFEST_DOC_ID)] = manifest_doc
    for doc_id, payload in shard_docs.items():
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, doc_id)] = payload


def _load_account_deletion_service(*, holdback_store: _FakeFirestore | None = None):
    if holdback_store is not None:
        holdback_mod = ModuleType('database.account_deletion_plugin_holdback')
        holdback_mod.PluginHoldbackReadError = PluginHoldbackReadError
        holdback_mod.PluginHoldbackMarkerMissingError = PluginHoldbackMarkerMissingError
        holdback_mod.log_plugin_holdback_unavailable = log_plugin_holdback_unavailable
        holdback_mod.resolve_preserved_plugin_app_ids_for_account = (
            lambda uid, *, require_marker=False, log_on_error=True: resolve_preserved_plugin_app_ids_for_account(
                uid,
                app_client=holdback_store,
                firestore_client=holdback_store,
                require_marker=require_marker,
                log_on_error=log_on_error,
            )
        )
    else:
        holdback_mod = account_deletion_plugin_holdback_stub()

    fakes = {
        'database': _pkg('database'),
        'database.directory': _pkg('database.directory'),
        'database.directory.wipe': AutoMockModule('database.directory.wipe'),
        'database.sync_jobs': AutoMockModule('database.sync_jobs'),
        'database._client': AutoMockModule('database._client'),
        'database.users': AutoMockModule('database.users'),
        'database.processing_backlog': AutoMockModule('database.processing_backlog'),
        'database.action_items': AutoMockModule('database.action_items'),
        'database.conversations': AutoMockModule('database.conversations'),
        'database.memories': AutoMockModule('database.memories'),
        'database.screen_activity': AutoMockModule('database.screen_activity'),
        'database.frame_requests': AutoMockModule('database.frame_requests'),
        'database.vector_db': AutoMockModule('database.vector_db'),
        'database.legal_holds': AutoMockModule('database.legal_holds'),
        'database.dev_api_key': AutoMockModule('database.dev_api_key'),
        'database.mcp_api_key': AutoMockModule('database.mcp_api_key'),
        'database.mcp_oauth': AutoMockModule('database.mcp_oauth'),
        'database.messaging': AutoMockModule('database.messaging'),
        'database.account_deletion_grace': AutoMockModule('database.account_deletion_grace'),
        'database.account_deletion_marker': AutoMockModule('database.account_deletion_marker'),
        'database.account_deletion_policy': account_deletion_policy_stub(),
        'database.account_deletion_operational_holds': account_deletion_holds_stub(),
        'database.account_deletion_plugin_holdback': holdback_mod,
        'database.guarded_scan': AutoMockModule('database.guarded_scan'),
        'services.users.account_deletion_recheck': AutoMockModule('services.users.account_deletion_recheck'),
        'services.users.agent_vm_account_cleanup': AutoMockModule('services.users.agent_vm_account_cleanup'),
        'utils': _pkg('utils'),
        'utils.sync': _pkg('utils.sync'),
        'utils.sync.cap_hold': AutoMockModule('utils.sync.cap_hold'),
        'utils.cloud_tasks': AutoMockModule('utils.cloud_tasks'),
        'utils.stripe': AutoMockModule('utils.stripe'),
        'utils.play_publisher': AutoMockModule('utils.play_publisher'),
        'utils.executors': AutoMockModule('utils.executors'),
        'utils.log_sanitizer': AutoMockModule('utils.log_sanitizer'),
        'utils.observability': _pkg('utils.observability'),
        'utils.observability.fallback': AutoMockModule('utils.observability.fallback'),
        'utils.integration_telemetry': AutoMockModule('utils.integration_telemetry'),
        'utils.other': _pkg('utils.other'),
        'utils.other.chat_file': AutoMockModule('utils.other.chat_file'),
        'utils.other.endpoints': AutoMockModule('utils.other.endpoints'),
        'utils.other.lake_wipe': AutoMockModule('utils.other.lake_wipe'),
        'utils.other.storage': AutoMockModule('utils.other.storage'),
        'utils.memory': _pkg('utils.memory'),
        'utils.memory.canonical_memory_adapter': AutoMockModule('utils.memory.canonical_memory_adapter'),
        'utils.memory.memory_service': AutoMockModule('utils.memory.memory_service'),
        'utils.memory.memory_system': AutoMockModule('utils.memory.memory_system'),
        'utils.retrieval': _pkg('utils.retrieval'),
        'utils.retrieval.frame_request_storage': AutoMockModule('utils.retrieval.frame_request_storage'),
        'utils.twilio_service': AutoMockModule('utils.twilio_service'),
    }
    with stub_modules(fakes):
        module = load_module_fresh(
            'services.users.account_deletion',
            str(_BACKEND / 'services' / 'users' / 'account_deletion.py'),
        )
    module._cancel_subscription_for_account_deletion = MagicMock()
    module.purge_user_conversation_index = MagicMock()
    module.delete_account_credentials = MagicMock()
    module._delete_memory_maintenance_registry = MagicMock()
    return module


def _patch_subtree(monkeypatch, store: _FakeFirestore, *, batch_purge=None, **overrides):
    attrs = {
        'get_data_plane_firestore_client': lambda: store,
        'account_authority_writer_enabled': lambda: False,
        'fenced_action_item_commit': lambda _uid: user_data_deletion.nullcontext(),
        **overrides,
    }
    for name, value in attrs.items():
        monkeypatch.setattr(user_data_deletion, name, value)
    if batch_purge is not None:
        monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', batch_purge)


def _assert_zero_background_deletions(service):
    for step in (
        service.users_db.mark_user_deletion_wipe_running,
        service.delete_agent_vm_for_account,
        service.MessagingStore,
        service.auth.delete_account,
        service.delete_user_caller_ids,
        service.purge_owner_planes,
        service.purge_owner_lake_content,
        service.play_publisher.purge_account_records,
        service.users_db.delete_user_data,
        service.purge_user_conversation_index,
        service.destroy_owner_lake_keys,
        service.delete_all_conversation_recordings,
        service.delete_all_user_storage_objects,
        service.stripe_utils.cancel_subscription_for_account_deletion,
    ):
        step.assert_not_called()


def test_read_preserved_plugin_app_ids_valid_and_missing_marker():
    store = _FakeFirestore()
    assert read_preserved_plugin_app_ids(UID, firestore_client=store) == frozenset()
    with pytest.raises(PluginHoldbackMarkerMissingError, match='missing'):
        read_preserved_plugin_app_ids(UID, firestore_client=store, require_marker=True)

    store.docs[('account_deletions', UID)] = {'wipe_status': 'running'}
    assert read_preserved_plugin_app_ids(UID, firestore_client=store, require_marker=True) == frozenset()

    store.docs[('account_deletions', UID)] = {PRESERVE_PLUGIN_APP_IDS_FIELD: []}
    assert read_preserved_plugin_app_ids(UID, firestore_client=store, require_marker=True) == frozenset()

    store.docs[('account_deletions', UID)] = {PRESERVE_PLUGIN_APP_IDS_FIELD: ['app-1', 'app-2', 'app-1']}
    assert read_preserved_plugin_app_ids(UID, firestore_client=store, require_marker=True) == frozenset(
        {'app-1', 'app-2'}
    )


@pytest.mark.parametrize(
    'bad_value',
    [
        None,
        'app-1',
        b'app-1',
        {'app-1': True},
        123,
        True,
        [''],
        ['   '],
        [' app-1'],
        ['app-1 '],
        ['.'],
        ['..'],
        ['__reserved__'],
        ['plugins_data/app-1'],
        ['app\x00id'],
        ['app\nid'],
        [None],
        [123],
    ],
)
def test_read_preserved_plugin_app_ids_rejects_malformed_values_fail_closed(bad_value):
    store = _FakeFirestore()
    store.docs[('account_deletions', UID)] = {PRESERVE_PLUGIN_APP_IDS_FIELD: bad_value}
    with pytest.raises(PluginHoldbackReadError):
        read_preserved_plugin_app_ids(UID, firestore_client=store, require_marker=True)


def test_read_preserved_plugin_app_ids_fails_closed_on_read_error_or_corrupt_snapshot():
    store = _FakeFirestore()
    store.marker_get_error = ConnectionError(f'firestore unreachable for {UID}')
    with pytest.raises(PluginHoldbackReadError) as err:
        read_preserved_plugin_app_ids(UID, firestore_client=store)
    assert UID not in str(err.value)
    assert 'ConnectionError' in str(err.value)

    bad_exists_client = MagicMock()
    bad_exists_client.collection.return_value.document.return_value.get.return_value = SimpleNamespace(
        exists='yes', to_dict=lambda: {}
    )
    with pytest.raises(PluginHoldbackReadError, match='unreadable'):
        read_preserved_plugin_app_ids(UID, firestore_client=bad_exists_client)

    bad_payload_client = MagicMock()
    bad_payload_client.collection.return_value.document.return_value.get.return_value = SimpleNamespace(
        exists=True, to_dict=lambda: 'not-a-dict'
    )
    with pytest.raises(PluginHoldbackReadError, match='malformed'):
        read_preserved_plugin_app_ids(UID, firestore_client=bad_payload_client)

    with pytest.raises(PluginHoldbackReadError, match='uid is required'):
        read_preserved_plugin_app_ids('   ', firestore_client=store)

    with pytest.raises(PluginHoldbackReadError):
        validate_preserved_plugin_app_ids('bare-string')


def test_background_wipe_missing_marker_fails_closed_without_fabricating_marker():
    store = _FakeFirestore()
    service = _load_account_deletion_service(holdback_store=store)
    service._cancel_subscription_for_account_deletion = MagicMock()

    assert service.background_wipe_user_data(UID) is False

    _assert_zero_background_deletions(service)
    service._cancel_subscription_for_account_deletion.assert_not_called()
    service.users_db.mark_user_deletion_wipe_failed.assert_not_called()
    service.finish_destructive_operation.assert_called_once()
    assert ('account_deletions', UID) not in store.docs


@pytest.mark.parametrize(
    'setup',
    [
        lambda store: setattr(store, 'marker_get_error', RuntimeError('firestore timeout')),
        lambda store: store.docs.__setitem__(('account_deletions', UID), {PRESERVE_PLUGIN_APP_IDS_FIELD: 'bare-str'}),
    ],
)
def test_background_wipe_unreadable_or_malformed_holdback_stops_before_running_or_deleting(setup):
    store = _FakeFirestore()
    setup(store)
    service = _load_account_deletion_service(holdback_store=store)
    service._cancel_subscription_for_account_deletion = MagicMock()

    assert service.background_wipe_user_data(UID) is False

    _assert_zero_background_deletions(service)
    service._cancel_subscription_for_account_deletion.assert_not_called()
    service.finish_destructive_operation.assert_called_once()
    service.users_db.mark_user_deletion_wipe_failed.assert_called_once_with(UID)


@pytest.mark.parametrize(
    'stored_ids,expected', [(None, frozenset()), (['app-preserved'], frozenset({'app-preserved'}))]
)
def test_background_wipe_unconditionally_forwards_preserved_ids_to_delete_user_data(stored_ids, expected):
    store = _FakeFirestore()
    marker = {'wipe_status': 'pending'}
    if stored_ids is not None:
        marker[PRESERVE_PLUGIN_APP_IDS_FIELD] = stored_ids
    store.docs[('account_deletions', UID)] = marker

    service = _load_account_deletion_service(holdback_store=store)
    service._cancel_subscription_for_account_deletion = MagicMock()
    service.purge_derived_user_data = MagicMock(
        return_value={
            'required_failures': [],
            'best_effort_failures': [],
            'vectors_deleted': 0,
            'recordings_deleted': 0,
        }
    )
    service.purge_user_conversation_index = MagicMock()
    service.delete_account_credentials = MagicMock()
    service._delete_memory_maintenance_registry = MagicMock()
    service.users_db.delete_user_data.return_value = {'status': 'ok'}
    service.users_db.mark_user_deletion_wipe_completed.return_value = True

    assert service.background_wipe_user_data(UID) is True

    service.users_db.delete_user_data.assert_called_once_with(UID, preserved_plugin_app_ids=expected)


def test_users_db_delete_user_data_forwards_preserved_plugin_app_ids(monkeypatch):
    seen = {}

    def fake_purge(uid, client, delete_collection, *, preserved_plugin_app_ids=None):
        seen['args'] = (uid, preserved_plugin_app_ids)
        return {'status': 'ok'}

    monkeypatch.setattr(users_db, 'account_authority_writer_enabled', lambda: False)
    monkeypatch.setattr(user_data_deletion, 'purge_user_subtree', fake_purge)

    result = users_db.delete_user_data(UID, preserved_plugin_app_ids=frozenset({'app-preserved'}))
    assert result == {'status': 'ok'}
    assert seen['args'] == (UID, frozenset({'app-preserved'}))


def test_purge_user_subtree_fails_closed_before_any_deletion_when_marker_unreadable(monkeypatch):
    store = _FakeFirestore()
    store.marker_get_error = RuntimeError('marker read failed')
    store.docs[('users', UID)] = {'email': 'synthetic'}
    store.docs[('plugins_data', 'app-preserved')] = {'id': 'app-preserved', 'uid': UID, 'private': True}
    store.docs[('rollout_cohorts', UID)] = {'cohort': 'a'}

    batch_purge = MagicMock()
    plugin_state_purge = MagicMock()
    erase_registry = MagicMock()
    delete_app_cache = MagicMock()
    _patch_subtree(
        monkeypatch,
        store,
        batch_purge=batch_purge,
        purge_plugin_user_state=plugin_state_purge,
        erase_owner_records=erase_registry,
        delete_app_cache_by_id=delete_app_cache,
    )

    with pytest.raises(PluginHoldbackReadError):
        user_data_deletion.purge_user_subtree(UID, store, _delete_collection)

    batch_purge.assert_not_called()
    plugin_state_purge.assert_not_called()
    erase_registry.assert_not_called()
    delete_app_cache.assert_not_called()
    assert store.deleted_paths == []
    assert ('plugins_data', 'app-preserved') in store.docs
    assert ('users', UID) in store.docs


@pytest.mark.parametrize('passed_ids', [frozenset(), frozenset({'app-preserved'})])
def test_purge_user_subtree_fails_closed_if_marker_vanishes_when_called_from_wipe(monkeypatch, passed_ids):
    store = _FakeFirestore()
    _seed_empty_global_holdback(store)
    store.docs[('plugins_data', 'app-preserved')] = {'id': 'app-preserved', 'uid': UID, 'private': True}

    batch_purge = MagicMock()
    _patch_subtree(monkeypatch, store, batch_purge=batch_purge)

    with pytest.raises(PluginHoldbackMarkerMissingError, match='missing'):
        user_data_deletion.purge_user_subtree(
            UID,
            store,
            _delete_collection,
            preserved_plugin_app_ids=passed_ids,
        )

    batch_purge.assert_not_called()
    assert store.deleted_paths == []
    assert ('plugins_data', 'app-preserved') in store.docs


def test_purge_user_subtree_preserves_held_app_subcollections_and_redis_while_erasing_everything_else(monkeypatch):
    fake_redis = fakeredis.FakeRedis()
    try:
        fake_redis.eval('return cjson.encode({})', 0)
    except Exception:
        pytest.skip('fakeredis with Lua support unavailable under this runner')

    monkeypatch.setattr(redis_db, 'r', fake_redis)
    lua_remove = fake_redis.register_script(redis_db._REMOVE_APP_REVIEW_UID_LUA.script)
    monkeypatch.setattr(redis_db, '_REMOVE_APP_REVIEW_UID_LUA', lua_remove)

    store = _FakeFirestore()
    _seed_empty_global_holdback(store)
    # Deletion marker holds back two creator apps and (mistakenly) names one third-party app.
    store.docs[('account_deletions', UID)] = {
        'wipe_status': 'running',
        PRESERVE_PLUGIN_APP_IDS_FIELD: ['app-preserved', 'app-preserved-no-body-id', 'app-third-party'],
    }
    store.docs[('marketplace_drafts', 'app-preserved')] = {'uid': UID}
    store.docs[('marketplace_drafts', 'orphan')] = {'uid': UID}
    store.docs[('marketplace_drafts', 'other')] = {'uid': OTHER_UID}
    # 1. Preserved private creator app + nested subcollections + owner's own review + Redis caches.
    store.docs[('plugins_data', 'app-preserved')] = {'id': 'app-preserved', 'uid': UID, 'private': True}
    store.docs[('plugins_data', 'app-preserved', 'api_keys', 'k-keep')] = {'label': 'keep'}
    store.docs[('plugins_data', 'app-preserved', 'reviews', UID)] = {'uid': UID, 'score': 5}
    store.docs[('plugins_data', 'app-preserved', 'reviews', OTHER_UID)] = {'uid': OTHER_UID, 'score': 4}
    store.docs[('plugins_data', 'app-preserved', 'usage_history', 'u-keep')] = {'count': 1}
    fake_redis.set('apps:projection:v2:app-preserved', json.dumps({'id': 'app-preserved', 'private': True}))
    fake_redis.set(
        'plugins:app-preserved:reviews',
        json.dumps({UID: {'uid': UID, 'score': 5}, OTHER_UID: {'uid': OTHER_UID, 'score': 4}}),
    )

    # 2. Preserved creator app missing its body 'id' field (must still be preserved by doc.id).
    store.docs[('plugins_data', 'app-preserved-no-body-id')] = {'uid': UID, 'private': True}

    # 3. Non-preserved creator app whose body 'id' spoofs the preserved app ID (must be erased by doc.id,
    #    without touching app-preserved or its Redis cache).
    store.docs[('plugins_data', 'app-spoof')] = {'id': 'app-preserved', 'uid': UID, 'private': True}
    store.docs[('plugins_data', 'app-spoof', 'api_keys', 'k-spoof')] = {'label': 'spoof'}
    fake_redis.set('apps:projection:v2:app-spoof', json.dumps({'id': 'app-spoof'}))

    # 4. Another app owned by the same user (must be fully erased along with its subcollections & Redis cache).
    store.docs[('plugins_data', 'app-erase-me')] = {
        'id': 'app-erase-me',
        'uid': UID,
        'private': False,
        'is_popular': True,
    }
    store.docs[('plugins_data', 'app-erase-me', 'api_keys', 'k-drop')] = {'label': 'drop'}
    store.docs[('plugins_data', 'app-erase-me', 'reviews', OTHER_UID)] = {'uid': OTHER_UID, 'score': 3}
    fake_redis.set('apps:projection:v2:app-erase-me', json.dumps({'id': 'app-erase-me'}))

    # 5. Third-party app reviewed by the user (even though listed in preserve_plugin_app_ids, uid is NOT its
    #    creator, so uid's review MUST still be erased from Firestore and Redis while other-user's review stays).
    store.docs[('plugins_data', 'app-third-party')] = {'id': 'app-third-party', 'uid': OTHER_UID}
    store.docs[('plugins_data', 'app-third-party', 'reviews', UID)] = {'uid': UID, 'score': 2}
    store.docs[('plugins_data', 'app-third-party', 'reviews', OTHER_UID)] = {'uid': OTHER_UID, 'score': 5}
    fake_redis.set(
        'plugins:app-third-party:reviews',
        json.dumps({UID: {'uid': UID, 'score': 2}, OTHER_UID: {'uid': OTHER_UID, 'score': 5}}),
    )

    # 6. Every other Firestore record of the owner.
    store.docs[('users', UID)] = {'email': 'synthetic'}
    store.docs[('users', UID, 'conversations', 'c1')] = {'title': 'conv'}
    store.docs[('users', UID, 'memories', 'm1')] = {'content': 'mem'}
    store.docs[('users', UID, 'action_items', 'a1')] = {'description': 'todo'}
    store.docs[('rollout_cohorts', UID)] = {'cohort': 'alpha'}
    store.docs[('rollout_cohorts', UID, 'go_finalization_audit', 'aud1')] = {'ok': True}
    store.docs[('dream_users', UID)] = {'tier': 'free'}
    store.docs[('dream_users', UID, 'reviews', 'r1')] = {'deferred_until': 1}
    store.docs[('plugin_user_state', UID)] = {'notion_database_id': 'db-1'}
    fake_redis.set(f'notion_database_id:{UID}', 'db-1')

    batch_purge = MagicMock()
    invalidate_public = MagicMock()
    invalidate_popular = MagicMock()
    _patch_subtree(
        monkeypatch,
        store,
        batch_purge=batch_purge,
        invalidate_public_approved_apps_cache=invalidate_public,
        invalidate_popular_apps_cache_db=invalidate_popular,
    )

    result = user_data_deletion.purge_user_subtree(
        UID,
        store,
        _delete_collection,
        preserved_plugin_app_ids=frozenset({'app-preserved'}),
    )
    assert result == {'status': 'ok', 'message': 'Account deleted successfully'}

    assert ('marketplace_drafts', 'app-preserved') in store.docs
    assert ('marketplace_drafts', 'orphan') not in store.docs
    assert ('marketplace_drafts', 'other') in store.docs
    # Preserved apps and ALL their subcollections remain untouched in Firestore;
    # their volatile Redis serving projection is dropped so no cached copy lingers.
    assert ('plugins_data', 'app-preserved') in store.docs
    assert ('plugins_data', 'app-preserved', 'api_keys', 'k-keep') in store.docs
    assert ('plugins_data', 'app-preserved', 'reviews', UID) in store.docs
    assert ('plugins_data', 'app-preserved', 'reviews', OTHER_UID) in store.docs
    assert ('plugins_data', 'app-preserved', 'usage_history', 'u-keep') in store.docs
    assert ('plugins_data', 'app-preserved-no-body-id') in store.docs
    assert fake_redis.get('apps:projection:v2:app-preserved') is None
    assert json.loads(fake_redis.get('plugins:app-preserved:reviews')) == {
        UID: {'uid': UID, 'score': 5},
        OTHER_UID: {'uid': OTHER_UID, 'score': 4},
    }
    assert fake_redis.get('plugins:app-preserved:reviews:erasing') is None

    # Spoofed and other creator-owned apps, their subcollections, and their Redis caches are erased.
    assert ('plugins_data', 'app-spoof') not in store.docs
    assert ('plugins_data', 'app-spoof', 'api_keys', 'k-spoof') not in store.docs
    assert fake_redis.get('apps:projection:v2:app-spoof') is None
    assert ('plugins_data', 'app-erase-me') not in store.docs
    assert ('plugins_data', 'app-erase-me', 'api_keys', 'k-drop') not in store.docs
    assert ('plugins_data', 'app-erase-me', 'reviews', OTHER_UID) not in store.docs
    assert fake_redis.get('apps:projection:v2:app-erase-me') is None
    invalidate_public.assert_called_once()
    invalidate_popular.assert_called_once()

    # User's review on third-party app is erased despite being named in preserve_plugin_app_ids.
    assert ('plugins_data', 'app-third-party', 'reviews', UID) not in store.docs
    assert ('plugins_data', 'app-third-party', 'reviews', OTHER_UID) in store.docs
    assert json.loads(fake_redis.get('plugins:app-third-party:reviews')) == {OTHER_UID: {'uid': OTHER_UID, 'score': 5}}

    # Every other record of the owner is erased.
    assert ('users', UID) not in store.docs
    assert ('users', UID, 'conversations', 'c1') not in store.docs
    assert ('users', UID, 'memories', 'm1') not in store.docs
    assert ('users', UID, 'action_items', 'a1') not in store.docs
    assert ('rollout_cohorts', UID) not in store.docs
    assert ('rollout_cohorts', UID, 'go_finalization_audit', 'aud1') not in store.docs
    assert ('dream_users', UID) not in store.docs
    assert ('dream_users', UID, 'reviews', 'r1') not in store.docs
    assert ('plugin_user_state', UID) not in store.docs
    assert fake_redis.get(f'notion_database_id:{UID}') is None
    batch_purge.assert_called_once_with(UID)

    # T+0 / T+7 recheck reports clean=True even though preserved plugins_data docs remain.
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    recheck = account_deletion_recheck.verify_account_deletion(UID, include_expiring=True, firestore_client=store)
    assert recheck['clean'] is True
    assert recheck['residual'] is False


def test_purge_user_subtree_rereads_holdback_after_batch_purge_and_invalidates_popular(monkeypatch):
    store = _FakeFirestore()
    _seed_empty_global_holdback(store)
    store.docs[('account_deletions', UID)] = {
        'wipe_status': 'running',
        PRESERVE_PLUGIN_APP_IDS_FIELD: ['app-initial'],
    }
    store.docs[('plugins_data', 'app-initial')] = {'id': 'app-initial', 'uid': UID, 'is_popular': True}
    store.docs[('plugins_data', 'app-added-mid-subtree')] = {'id': 'app-added-mid-subtree', 'uid': UID, 'private': True}
    store.docs[('plugins_data', 'app-erased')] = {'id': 'app-erased', 'uid': UID, 'private': False}

    def add_holdback_during_batch_purge(_uid):
        store.docs[('account_deletions', UID)][PRESERVE_PLUGIN_APP_IDS_FIELD] = [
            'app-initial',
            'app-added-mid-subtree',
        ]

    invalidate_popular = MagicMock()
    delete_app_cache = MagicMock()
    _patch_subtree(
        monkeypatch,
        store,
        batch_purge=add_holdback_during_batch_purge,
        purge_plugin_user_state=lambda *_a: None,
        delete_generic_cache=MagicMock(),
        invalidate_public_approved_apps_cache=MagicMock(),
        invalidate_popular_apps_cache_db=invalidate_popular,
        delete_app_cache_by_id=delete_app_cache,
    )

    result = user_data_deletion.purge_user_subtree(
        UID,
        store,
        _delete_collection,
        preserved_plugin_app_ids=frozenset({'app-initial'}),
    )
    assert result['status'] == 'ok'
    assert ('plugins_data', 'app-initial') in store.docs
    assert ('plugins_data', 'app-added-mid-subtree') in store.docs
    assert ('plugins_data', 'app-erased') not in store.docs
    assert {call.args[0] for call in delete_app_cache.call_args_list} == {
        'app-initial',
        'app-added-mid-subtree',
        'app-erased',
    }
    invalidate_popular.assert_called_once()


def test_mark_wipe_completed_preserves_plugin_holdback_field(monkeypatch):
    store = _FakeFirestore()
    store.docs[('account_deletions', UID)] = {
        'wipe_status': 'running',
        PRESERVE_PLUGIN_APP_IDS_FIELD: ['app-preserved'],
    }
    marker_ref = store.collection('account_deletions').document(UID)

    def fake_write(_txn, doc_ref, data, *, merge=False, **_kw):
        doc_ref.set(data, merge=bool(merge))

    monkeypatch.setattr(account_deletion_transitions, 'write_account_authority', fake_write)
    assert account_deletion_transitions.mark_wipe_completed.to_wrap(None, marker_ref, operation_id='op-1') is True
    assert store.docs[('account_deletions', UID)]['wipe_status'] == 'completed'
    assert store.docs[('account_deletions', UID)][PRESERVE_PLUGIN_APP_IDS_FIELD] == ['app-preserved']


def test_deleting_a_creators_account_orders_the_end_of_every_app_subscription(monkeypatch):
    """The apps that go and the ones whose record is kept: both are gone for their payers."""
    store = _FakeFirestore()
    _seed_empty_global_holdback(store)
    store.docs[('account_deletions', UID)] = {'wipe_status': 'running', PRESERVE_PLUGIN_APP_IDS_FIELD: ['app-kept']}
    for app_id, owner, product in (
        ('app-gone', UID, 'product-1'),
        ('app-kept', UID, 'product-2'),
        ('app-free', UID, None),
        ('app-other', OTHER_UID, 'product-3'),
    ):
        store.docs[('plugins_data', app_id)] = {'id': app_id, 'uid': owner, 'payment_product_id': product}
    _patch_subtree(monkeypatch, store, batch_purge=MagicMock(), delete_app_cache_by_id=MagicMock())
    for name in ('purge_plugin_user_state', 'erase_owner_records', 'delete_app_review_cache_for_uid'):
        if hasattr(user_data_deletion, name):
            monkeypatch.setattr(user_data_deletion, name, MagicMock())

    user_data_deletion.purge_user_subtree(
        UID, store, _delete_collection, preserved_plugin_app_ids=frozenset({'app-kept'})
    )

    orders = {path[1]: doc for path, doc in store.docs.items() if path[0] == 'app_subscription_stops'}
    assert {app_id: (order['reason'], order['product_id']) for app_id, order in orders.items()} == {
        'app-gone': ('deleted', 'product-1'),
        'app-kept': ('deleted', 'product-2'),
    }
    assert ('plugins_data', 'app-kept') in store.docs and ('plugins_data', 'app-gone') not in store.docs
