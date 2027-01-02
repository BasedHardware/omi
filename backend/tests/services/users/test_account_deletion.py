import importlib.abc
import importlib.machinery
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import pytest
import stripe


class _AutoMockModule(types.ModuleType):
    __path__ = []

    def __getattr__(self, name):
        if name.startswith('__') and name.endswith('__'):
            raise AttributeError(name)
        mock = MagicMock()
        setattr(self, name, mock)
        return mock


_STUB_PREFIXES = (
    'database',
    'firebase_admin',
    'google.cloud',
    'google.api_core',
    'pinecone',
    'typesense',
    'utils',
)


def _should_stub(name: str) -> bool:
    return any(name == prefix or name.startswith(prefix + '.') for prefix in _STUB_PREFIXES)


class _StubFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self):
        self._created: set[str] = set()

    def find_spec(self, name, path=None, target=None):
        if _should_stub(name):
            return importlib.machinery.ModuleSpec(name, self, is_package=True)
        return None

    def create_module(self, spec):
        self._created.add(spec.name)
        return _AutoMockModule(spec.name)

    def exec_module(self, module):
        pass


_finder = _StubFinder()
_existing_services = set(sys.modules)
sys.meta_path.insert(0, _finder)
try:
    from services.users import agent_vm_account_cleanup  # noqa: E402
    from services.users import account_deletion  # noqa: E402
finally:
    # Remove the meta-path finder and clear *only* the modules that the
    # stub finder actually created. Broadly deleting every module matching
    # _STUB_PREFIXES (database, utils, …) would also evict real project
    # modules imported by other tests collected in the same pytest process.
    sys.meta_path.remove(_finder)
    for _name in list(_finder._created):
        sys.modules.pop(_name, None)
    # The imported service module itself was loaded against the MagicMock
    # stubs (its globals hold MagicMock objects for users_db, stripe_utils,
    # etc.). Pop it — along with its parent packages — so a later test that
    # imports the real service reloads it with production dependencies
    # instead of reusing this mock-backed copy.
    for _svc_name in (
        'services.users.account_deletion',
        'services.users.agent_vm_account_cleanup',
        'services.users.account_deletion_recheck',
        'services.users.go_queue_erase',
        'services.users',
        'services',
    ):
        if _svc_name not in _existing_services:
            sys.modules.pop(_svc_name, None)

# The reconciler's per-record guard is real logic; the stubbed import above left a MagicMock in its place.
from database.guarded_scan import GuardedScan as _RealGuardedScan  # noqa: E402


def _new_wipe_intent(job_id='job-1'):
    return {'wipe_job_id': job_id, 'dispatch_claimed': True}


@pytest.fixture(autouse=True)
def _default_to_no_legal_hold(monkeypatch):
    """Keep this isolated service suite independent of test import order.

    The module is intentionally loaded against stubs, but another collected
    test may already have imported the real legal-hold module.  Default every
    account-deletion test to the permitted boundary; the dedicated hold tests
    below override this patch explicitly.
    """

    monkeypatch.setattr(account_deletion, 'assert_account_deletion_permitted', MagicMock())
    monkeypatch.setattr(
        account_deletion,
        'DELETION_RECONCILE_SCAN',
        _RealGuardedScan('account_deletion_reconcile', page_size=100, max_pages=1),
    )
    # Existing cases below exercise the immediate kill-switch path. Grace
    # behavior is covered separately with the flag explicitly enabled.
    monkeypatch.setenv('DIRECTORY_ROUTING_MODE', 'off')
    for suffix in ('DSN', 'HOST', 'DATABASE', 'USER'):
        monkeypatch.delenv(f'DIRECTORY_PG_{suffix}', raising=False)
    monkeypatch.setattr(account_deletion, 'purge_owner_planes', lambda uid: {'status': 'noop'})
    monkeypatch.setattr(account_deletion, 'purge_owner_lake_content', MagicMock())
    monkeypatch.setattr(account_deletion, 'destroy_owner_lake_keys', MagicMock())
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_ENABLED', 'false')
    monkeypatch.setattr(account_deletion.deletion_grace_db, 'promote_grace_to_immediate', lambda _uid: None)

    class _PluginHoldbackReadError(RuntimeError):
        pass

    class _PluginHoldbackMarkerMissingError(_PluginHoldbackReadError):
        pass

    monkeypatch.setattr(account_deletion, 'acquire_destructive_operation', MagicMock())
    monkeypatch.setattr(account_deletion, 'finish_destructive_operation', MagicMock())
    monkeypatch.setattr(account_deletion, 'PluginHoldbackReadError', _PluginHoldbackReadError)
    monkeypatch.setattr(account_deletion, 'PluginHoldbackMarkerMissingError', _PluginHoldbackMarkerMissingError)
    monkeypatch.setattr(
        account_deletion, 'resolve_preserved_plugin_app_ids_for_account', MagicMock(return_value=frozenset())
    )
    monkeypatch.setattr(account_deletion, 'log_plugin_holdback_unavailable', MagicMock())
    # A previously collected test may have imported the real users module
    # before this suite installs its stub finder. Never let a default worker
    # path perform a real Firestore subscription read; billing-specific tests
    # replace this boundary explicitly.
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_user_subscription',
        MagicMock(side_effect=AssertionError('must not create a subscription')),
    )
    monkeypatch.setattr(account_deletion.users_db, 'heartbeat_user_deletion_wipe', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_auth_deleted', MagicMock())
    monkeypatch.setattr(account_deletion.firebase_auth, 'get_user', MagicMock(return_value=SimpleNamespace(uid='uid1')))
    monkeypatch.setattr(account_deletion.firebase_auth, 'revoke_refresh_tokens', MagicMock())
    monkeypatch.setattr(
        account_deletion.firebase_auth, 'UserNotFoundError', type('UserNotFoundError', (Exception,), {})
    )
    monkeypatch.setattr(account_deletion.stripe_utils, 'find_billable_subscription_ids', MagicMock(return_value=[]))


def test_start_account_deletion_fails_closed_when_legal_hold_is_active(monkeypatch):
    hold_error = RuntimeError('legal hold active')
    monkeypatch.setattr(account_deletion, 'assert_account_deletion_permitted', MagicMock(side_effect=hold_error))
    marker = MagicMock()
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_intent', marker)

    with pytest.raises(RuntimeError, match='legal hold active'):
        account_deletion.start_account_deletion('uid1')

    marker.assert_not_called()


def test_background_wipe_acquires_legal_hold_gate_before_running_marker(monkeypatch):
    hold_error = RuntimeError('legal hold active')
    acquire = MagicMock(side_effect=hold_error)
    monkeypatch.setattr(account_deletion, 'acquire_destructive_operation', acquire)
    running_marker = MagicMock()
    failed_marker = MagicMock()
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', running_marker)
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', failed_marker)

    assert account_deletion.background_wipe_user_data('uid1') is False

    acquire.assert_called_once()
    running_marker.assert_not_called()
    failed_marker.assert_called_once_with('uid1')


class _ComputeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')


class _ComputeClient:
    def __init__(self, *, instances=None, disks=None, delete_statuses=None, post_statuses=None, no_operation=False):
        self.instances = dict(instances or {})
        self.disks = dict(disks or {})
        self.delete_statuses = dict(delete_statuses or {})
        self.post_statuses = dict(post_statuses or {})
        self.no_operation = no_operation
        self.get_calls = []
        self.delete_calls = []
        self.post_calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def get(self, url, **_kwargs):
        self.get_calls.append(url)
        if '/operations/' in url:
            return _ComputeResponse(payload={'status': 'DONE'})
        if '/instances/' in url:
            name = url.rsplit('/', 1)[-1]
            payload = self.instances.get(name)
        elif '/disks/' in url:
            name = url.rsplit('/', 1)[-1]
            payload = self.disks.get(name)
        else:
            raise AssertionError(f'unexpected GET {url}')
        return _ComputeResponse(200, payload) if payload is not None else _ComputeResponse(404)

    def delete(self, url, **_kwargs):
        self.delete_calls.append(url)
        status_code = next(
            (status for suffix, status in self.delete_statuses.items() if url.endswith(suffix)),
            200,
        )
        if status_code != 404:
            if '/instances/' in url:
                instance_name = url.rsplit('/', 1)[-1]
                self.instances.pop(instance_name, None)
                for disk in self.disks.values():
                    users = disk.get('users')
                    if isinstance(users, list):
                        disk['users'] = [
                            user for user in users if not str(user).endswith(f'/instances/{instance_name}')
                        ]
            elif '/disks/' in url:
                self.disks.pop(url.rsplit('/', 1)[-1], None)
        payload = {} if self.no_operation else {'name': 'cleanup-operation'}
        return _ComputeResponse(status_code, payload)

    def post(self, url, *, json=None, **_kwargs):
        self.post_calls.append((url, json))
        status_code = next(
            (status for suffix, status in self.post_statuses.items() if url.endswith(suffix)),
            200,
        )
        if status_code == 200 and url.endswith('/setLabels'):
            name = url.split('/instances/', 1)[-1].split('/', 1)[0]
            if name in self.instances and isinstance(json, dict):
                self.instances[name]['labels'] = dict(json.get('labels') or {})
        payload = {} if self.no_operation else {'name': 'label-operation'}
        return _ComputeResponse(status_code, payload)


def _migration_journal(*, reused_state_disk=True, with_source_clone=False, missing_resource_ids=False):
    migration_id = 'a' * 24
    journal = {
        'migrationId': migration_id,
        'oldVmName': 'omi-agent-old',
        'oldZone': 'us-central1-a',
        'oldInstanceId': '101',
        'candidateVmName': 'omi-agent-old-m-' + migration_id[:12],
        'candidateInstanceId': '202',
        'stateDiskName': 'omi-agent-state-' + migration_id[:16],
        'stateDiskId': '303',
        'stateDiskReused': reused_state_disk,
        'sourceCloneDiskName': '',
        'sourceCloneDiskId': '',
    }
    if with_source_clone:
        journal.update(
            {
                'stateDiskReused': False,
                'sourceCloneDiskName': 'omi-agent-source-' + migration_id[:16],
                'sourceCloneDiskId': '404',
            }
        )
    if missing_resource_ids:
        journal.pop('candidateInstanceId')
        journal.pop('stateDiskId')
        if with_source_clone:
            journal.pop('sourceCloneDiskId')
    return journal


def _configure_compute_cleanup(monkeypatch, client):
    credentials = SimpleNamespace(token='test-token', refresh=lambda _request: None)
    monkeypatch.setenv('GCE_PROJECT_ID', 'test-project')
    monkeypatch.setattr(agent_vm_account_cleanup.google.auth, 'default', lambda **_kwargs: (credentials, None))
    monkeypatch.setattr(agent_vm_account_cleanup.httpx, 'Client', lambda **_kwargs: client)
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'clear_late_agent_vm_cleanup', MagicMock())


@pytest.fixture(autouse=True)
def _stub_new_external_cleanup_boundaries(monkeypatch):
    monkeypatch.setattr(account_deletion.vector_db, 'delete_all_user_vector_copies', MagicMock())
    monkeypatch.setattr(account_deletion.vector_db, 'index', object())
    monkeypatch.setattr(account_deletion, 'delete_all_chat_files', MagicMock(return_value=0))
    monkeypatch.setattr(account_deletion, 'get_conversation_ids', MagicMock(return_value=[]))
    monkeypatch.setattr(account_deletion, 'get_conversation_photos', MagicMock(return_value=[]))
    monkeypatch.setattr(account_deletion, '_historical_memory_ids', MagicMock(return_value=[]))
    monkeypatch.setattr(account_deletion, 'get_action_item_ids', MagicMock(return_value=[]))
    monkeypatch.setattr(account_deletion, 'get_screen_activity_ids', MagicMock(return_value=[]))
    monkeypatch.setattr(
        account_deletion.frame_requests_db,
        'list_all_frame_request_storage_ids',
        MagicMock(return_value=[]),
    )
    monkeypatch.setattr(
        account_deletion.frame_requests_db,
        'list_all_frame_upload_orphan_storage_ids',
        MagicMock(return_value=[]),
    )
    monkeypatch.setattr(
        account_deletion.frame_requests_db,
        'list_all_frame_deletion_outbox_storage_ids',
        MagicMock(return_value=[]),
    )
    monkeypatch.setattr(account_deletion, 'delete_frame_request_pixels_for_user', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_all_frame_request_pixels_for_user', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_all_conversation_recordings', MagicMock(return_value=0))
    monkeypatch.setattr(account_deletion, 'delete_all_user_storage_objects', MagicMock(return_value=0))
    monkeypatch.setattr(
        account_deletion, 'purge_canonical_derived_user_data', MagicMock(return_value={'vector_ids': []})
    )
    monkeypatch.setattr(account_deletion, 'delete_agent_vm_for_account', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_account_credentials', MagicMock())
    monkeypatch.setattr(account_deletion, '_delete_memory_maintenance_registry', MagicMock())


def test_agent_vm_account_cleanup_deletes_mid_migration_candidate_and_reused_state_disk(monkeypatch):
    uid = 'migration-owner'
    journal = _migration_journal()
    owner_label = agent_vm_account_cleanup._owner_disk_label(uid)
    client = _ComputeClient(
        instances={
            journal['oldVmName']: {
                'id': journal['oldInstanceId'],
                'labels': {
                    'omi-agent-owner': owner_label,
                    'omi-agent-migration': journal['migrationId'],
                },
            },
            journal['candidateVmName']: {
                'id': journal['candidateInstanceId'],
                'labels': {
                    'omi-agent-migration': journal['migrationId'],
                    'omi-agent-predecessor': journal['oldInstanceId'],
                },
            },
        },
        disks={
            journal['stateDiskName']: {
                'id': journal['stateDiskId'],
                'labels': {'omi-agent-role': 'state', 'omi-agent-owner': owner_label},
                'users': [],
            }
        },
    )
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [journal])
    monkeypatch.setattr(
        agent_vm_account_cleanup.users_db,
        'get_agent_vm',
        lambda _uid: {'vmName': journal['oldVmName'], 'zone': journal['oldZone']},
    )
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.delete_calls == [
        f"https://compute.googleapis.com/compute/v1/projects/test-project/zones/{journal['oldZone']}/instances/{journal['oldVmName']}",
        f"https://compute.googleapis.com/compute/v1/projects/test-project/zones/{journal['oldZone']}/instances/{journal['candidateVmName']}",
        f"https://compute.googleapis.com/compute/v1/projects/test-project/zones/{journal['oldZone']}/disks/{journal['stateDiskName']}",
    ]


def test_agent_vm_account_cleanup_accepts_relabelled_candidate_from_completed_journal(monkeypatch):
    uid = 'migration-owner'
    owner_label = agent_vm_account_cleanup._owner_disk_label(uid)
    completed = _migration_journal()
    completed.update(
        {
            'migrationId': 'a' * 24,
            'oldVmName': 'omi-agent-original',
            'oldInstanceId': '101',
            'candidateVmName': 'omi-agent-current',
            'candidateInstanceId': '202',
            'state': 'completed',
        }
    )
    in_progress = _migration_journal()
    in_progress.update(
        {
            'migrationId': 'b' * 24,
            'oldVmName': 'omi-agent-current',
            'oldInstanceId': '202',
            'candidateVmName': 'omi-agent-next',
            'candidateInstanceId': '404',
            'state': 'candidate_creating',
        }
    )
    client = _ComputeClient(
        instances={
            completed['candidateVmName']: {
                'id': completed['candidateInstanceId'],
                'labels': {
                    'omi-agent-owner': owner_label,
                    'omi-agent-migration': in_progress['migrationId'],
                    'omi-agent-predecessor': in_progress['oldInstanceId'],
                },
            },
            in_progress['candidateVmName']: {
                'id': in_progress['candidateInstanceId'],
                'labels': {
                    'omi-agent-owner': owner_label,
                    'omi-agent-migration': in_progress['migrationId'],
                    'omi-agent-predecessor': in_progress['oldInstanceId'],
                },
            },
        },
        disks={
            completed['stateDiskName']: {
                'id': completed['stateDiskId'],
                'labels': {'omi-agent-role': 'state', 'omi-agent-owner': owner_label},
                'users': [
                    f"projects/test-project/zones/{completed['oldZone']}/instances/{in_progress['candidateVmName']}"
                ],
            }
        },
    )
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(
        agent_vm_account_cleanup,
        'read_agent_vm_migration_journals',
        lambda _uid: [completed, in_progress],
    )
    monkeypatch.setattr(
        agent_vm_account_cleanup.users_db,
        'get_agent_vm',
        lambda _uid: {
            'vmName': in_progress['candidateVmName'],
            'zone': completed['oldZone'],
            'instanceId': in_progress['candidateInstanceId'],
        },
    )
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.delete_calls == [
        f"https://compute.googleapis.com/compute/v1/projects/test-project/zones/{completed['oldZone']}/instances/{in_progress['candidateVmName']}",
        f"https://compute.googleapis.com/compute/v1/projects/test-project/zones/{completed['oldZone']}/instances/{completed['candidateVmName']}",
        f"https://compute.googleapis.com/compute/v1/projects/test-project/zones/{completed['oldZone']}/disks/{completed['stateDiskName']}",
    ]


def test_agent_vm_account_cleanup_refuses_foreign_candidate_identity(monkeypatch):
    uid = 'migration-owner'
    journal = _migration_journal()
    client = _ComputeClient(
        instances={
            journal['candidateVmName']: {
                'id': '999',
                'labels': {
                    'omi-agent-migration': journal['migrationId'],
                    'omi-agent-predecessor': journal['oldInstanceId'],
                },
            }
        }
    )
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [journal])
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_agent_vm', lambda _uid: None)
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    with pytest.raises(RuntimeError, match='identity is ambiguous'):
        agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.delete_calls == []


def test_agent_vm_account_cleanup_treats_provider_404s_as_idempotent(monkeypatch):
    uid = 'migration-owner'
    journal = _migration_journal(with_source_clone=True)
    owner_label = agent_vm_account_cleanup._owner_disk_label(uid)
    client = _ComputeClient(
        instances={
            journal['candidateVmName']: {
                'id': journal['candidateInstanceId'],
                'labels': {
                    'omi-agent-migration': journal['migrationId'],
                    'omi-agent-predecessor': journal['oldInstanceId'],
                },
            }
        },
        disks={
            journal['stateDiskName']: {
                'id': journal['stateDiskId'],
                'labels': {
                    'omi-agent-migration': journal['migrationId'],
                    'omi-agent-role': 'state',
                    'omi-agent-owner': owner_label,
                },
                'users': [],
            },
            journal['sourceCloneDiskName']: {
                'id': journal['sourceCloneDiskId'],
                'labels': {
                    'omi-agent-migration': journal['migrationId'],
                    'omi-agent-role': 'source',
                    'omi-agent-owner': owner_label,
                },
                'users': [],
            },
        },
        delete_statuses={
            f"/instances/{journal['oldVmName']}": 404,
            f"/instances/{journal['candidateVmName']}": 404,
            f"/disks/{journal['stateDiskName']}": 404,
            f"/disks/{journal['sourceCloneDiskName']}": 404,
        },
    )
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [journal])
    monkeypatch.setattr(
        agent_vm_account_cleanup.users_db,
        'get_agent_vm',
        lambda _uid: {'vmName': journal['oldVmName'], 'zone': journal['oldZone']},
    )
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert len(client.delete_calls) == 3


def test_agent_vm_account_cleanup_keeps_normal_auto_delete_vm_path(monkeypatch):
    uid = 'normal-owner'
    vm_name = 'omi-agent-normal'
    zone = 'us-central1-a'
    instance_url = f'https://compute.googleapis.com/compute/v1/projects/test-project/zones/{zone}/instances/{vm_name}'
    client = _ComputeClient(
        instances={
            vm_name: {
                'id': '505',
                'labels': {'omi-agent-owner': agent_vm_account_cleanup._owner_disk_label(uid)},
            }
        }
    )
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [])
    monkeypatch.setattr(
        agent_vm_account_cleanup.users_db,
        'get_agent_vm',
        lambda _uid: {'vmName': vm_name, 'zone': zone, 'instanceId': '505', 'stateDisk': {'autoDelete': True}},
    )
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.get_calls == [
        instance_url,
        'https://compute.googleapis.com/compute/v1/projects/test-project/zones/us-central1-a/operations/cleanup-operation',
    ]
    assert client.delete_calls == [instance_url]


@pytest.mark.parametrize(
    ('vm_update', 'instance'),
    [
        ({'instanceId': '505'}, {'id': '506', 'labels': {'omi-agent-owner': 'owner'}}),
        ({}, {'id': '505', 'labels': {'omi-agent-owner': 'owner'}}),
        ({'instanceId': '505'}, {'id': '505', 'labels': {}}),
    ],
)
def test_agent_vm_account_cleanup_refuses_stale_or_missing_current_identity(monkeypatch, vm_update, instance):
    uid = 'normal-owner'
    vm_name = 'omi-agent-normal'
    zone = 'us-central1-a'
    client = _ComputeClient(instances={vm_name: instance})
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [])
    monkeypatch.setattr(
        agent_vm_account_cleanup.users_db,
        'get_agent_vm',
        lambda _uid: {'vmName': vm_name, 'zone': zone, **vm_update},
    )
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    with pytest.raises(RuntimeError, match='identity is ambiguous'):
        agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.delete_calls == []


def test_agent_vm_account_cleanup_treats_current_vm_404_as_idempotent(monkeypatch):
    uid = 'normal-owner'
    vm_name = 'omi-agent-normal'
    client = _ComputeClient()
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [])
    monkeypatch.setattr(
        agent_vm_account_cleanup.users_db,
        'get_agent_vm',
        lambda _uid: {'vmName': vm_name, 'zone': 'us-central1-a', 'instanceId': '505'},
    )
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.delete_calls == []


def test_agent_vm_account_cleanup_retries_late_vm_from_durable_instance_id_after_user_purge(monkeypatch):
    uid = 'late-owner'
    vm_name = 'omi-agent-late'
    zone = 'us-central1-a'
    instance_url = f'https://compute.googleapis.com/compute/v1/projects/test-project/zones/{zone}/instances/{vm_name}'
    owner_label = agent_vm_account_cleanup._owner_disk_label(uid)
    client = _ComputeClient(
        instances={
            vm_name: {
                'id': '707',
                'labels': {'omi-agent-owner': owner_label},
            }
        }
    )
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [])
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_agent_vm', lambda _uid: None)
    monkeypatch.setattr(
        agent_vm_account_cleanup.users_db,
        'get_late_agent_vm_cleanup',
        lambda _uid: {'vmName': vm_name, 'zone': zone, 'instanceId': '707'},
    )

    agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.delete_calls == [instance_url]


def test_agent_vm_account_cleanup_upgrades_pre_fence_late_record_after_user_purge(monkeypatch):
    uid = 'LegacyOwnerUid'
    vm_name = f'omi-agent-{uid[:12].lower()}'
    zone = 'us-central1-a'
    instance_url = f'https://compute.googleapis.com/compute/v1/projects/test-project/zones/{zone}/instances/{vm_name}'
    client = _ComputeClient(instances={vm_name: {'id': '808'}})
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [])
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_agent_vm', lambda _uid: None)
    reads = iter(
        [
            {'vmName': vm_name, 'zone': zone},
            {'vmName': vm_name, 'zone': zone, 'expectedInstanceId': '808'},
        ]
    )
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: next(reads))
    adopted = MagicMock(return_value=True)
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'adopt_legacy_late_agent_vm_cleanup', adopted)

    agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    adopted.assert_called_once_with(uid, vm_name, zone, '808')
    assert client.delete_calls == [instance_url]


def test_agent_vm_account_cleanup_deletes_legacy_vm_from_exact_firestore_token(monkeypatch):
    uid = 'legacy-owner'
    vm_name = 'omi-agent-legacy'
    zone = 'us-central1-a'
    instance_url = f'https://compute.googleapis.com/compute/v1/projects/test-project/zones/{zone}/instances/{vm_name}'
    vm = {'vmName': vm_name, 'zone': zone, 'authToken': 'legacy-token'}
    client = _ComputeClient(
        instances={
            vm_name: {
                'id': '606',
                'metadata': {'items': [{'key': 'auth-token', 'value': 'legacy-token'}]},
            }
        }
    )
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [])
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_agent_vm', lambda _uid: vm)
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.post_calls == []
    assert client.delete_calls == [instance_url]


def test_agent_vm_account_cleanup_rejects_legacy_vm_with_foreign_owner_label(monkeypatch):
    uid = 'legacy-owner'
    vm_name = 'omi-agent-legacy'
    zone = 'us-central1-a'
    client = _ComputeClient(
        instances={
            vm_name: {
                'id': '606',
                'labels': {'omi-agent-owner': 'foreign-owner'},
                'metadata': {'items': [{'key': 'auth-token', 'value': 'legacy-token'}]},
            }
        }
    )
    vm = {'vmName': vm_name, 'zone': zone, 'authToken': 'legacy-token'}
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [])
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_agent_vm', lambda _uid: vm)
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    with pytest.raises(RuntimeError, match='owner identity is ambiguous'):
        agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.delete_calls == []


def test_agent_vm_account_cleanup_refuses_legacy_vm_with_mismatched_metadata_token(monkeypatch):
    uid = 'legacy-owner'
    vm_name = 'omi-agent-legacy'
    zone = 'us-central1-a'
    client = _ComputeClient(
        instances={
            vm_name: {
                'id': '606',
                'labels': {},
                'labelFingerprint': 'legacy-fingerprint',
                'metadata': {'items': [{'key': 'auth-token', 'value': 'foreign-token'}]},
            }
        }
    )
    vm = {'vmName': vm_name, 'zone': zone, 'authToken': 'legacy-token'}
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [])
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_agent_vm', lambda _uid: vm)
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    with pytest.raises(RuntimeError, match='auth-token identity is ambiguous'):
        agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.post_calls == []
    assert client.delete_calls == []


def test_agent_vm_account_cleanup_refuses_legacy_firestore_identity_race(monkeypatch):
    uid = 'legacy-owner'
    vm_name = 'omi-agent-legacy'
    zone = 'us-central1-a'
    initial_vm = {'vmName': vm_name, 'zone': zone, 'authToken': 'legacy-token'}
    raced_vm = {'vmName': vm_name, 'zone': zone, 'authToken': 'replacement-token'}
    client = _ComputeClient(
        instances={
            vm_name: {
                'id': '606',
                'labels': {},
                'labelFingerprint': 'legacy-fingerprint',
                'metadata': {'items': [{'key': 'auth-token', 'value': 'legacy-token'}]},
            }
        }
    )
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [])
    get_agent_vm = iter([initial_vm, raced_vm])
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_agent_vm', lambda _uid: next(get_agent_vm))
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    with pytest.raises(RuntimeError, match='identity changed during cleanup'):
        agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.post_calls == []
    assert client.delete_calls == []


def test_agent_vm_account_cleanup_refuses_legacy_provider_identity_race(monkeypatch):
    uid = 'legacy-owner'
    vm_name = 'omi-agent-legacy'
    zone = 'us-central1-a'
    vm = {'vmName': vm_name, 'zone': zone, 'authToken': 'legacy-token'}
    client = _ComputeClient(
        instances={
            vm_name: {
                'id': '606',
                'labels': {},
                'metadata': {'items': [{'key': 'auth-token', 'value': 'legacy-token'}]},
            }
        }
    )
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [])
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_agent_vm', lambda _uid: vm)
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    original_get = client.get
    instance_reads = 0

    def raced_get(url, **kwargs):
        nonlocal instance_reads
        response = original_get(url, **kwargs)
        if url.endswith(f'/instances/{vm_name}'):
            instance_reads += 1
            if instance_reads == 1:
                client.instances[vm_name] = {
                    'id': '607',
                    'labels': {},
                    'metadata': {'items': [{'key': 'auth-token', 'value': 'legacy-token'}]},
                }
        return response

    monkeypatch.setattr(client, 'get', raced_get)

    with pytest.raises(RuntimeError, match='identity changed during cleanup'):
        agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.post_calls == []
    assert client.delete_calls == []


def test_agent_vm_account_cleanup_blocks_active_migration_lease(monkeypatch):
    uid = 'migration-owner'
    journal = _migration_journal(missing_resource_ids=True, with_source_clone=True)
    client = _ComputeClient()
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [journal])
    monkeypatch.setattr(
        agent_vm_account_cleanup.users_db,
        'get_agent_vm',
        lambda _uid: {
            'vmName': journal['oldVmName'],
            'zone': journal['oldZone'],
            'reconcile': {
                'migration': {'migrationId': journal['migrationId']},
                'lease': {'owner': 'migration-worker', 'expiresAt': 2_000_000_001},
            },
        },
    )
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)
    monkeypatch.setattr(agent_vm_account_cleanup.time, 'time', lambda: 2_000_000_000)

    with pytest.raises(RuntimeError, match='reconcile lease is active'):
        agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.get_calls == []
    assert client.delete_calls == []


def test_agent_vm_account_cleanup_adopts_expired_incomplete_resource_ids(monkeypatch):
    uid = 'migration-owner'
    journal = _migration_journal(missing_resource_ids=True, with_source_clone=True)
    owner_label = agent_vm_account_cleanup._owner_disk_label(uid)
    client = _ComputeClient(
        instances={
            journal['candidateVmName']: {
                'id': '202',
                'labels': {
                    'omi-agent-migration': journal['migrationId'],
                    'omi-agent-predecessor': journal['oldInstanceId'],
                },
            }
        },
        disks={
            journal['stateDiskName']: {
                'id': '303',
                'labels': {
                    'omi-agent-migration': journal['migrationId'],
                    'omi-agent-role': 'state',
                    'omi-agent-owner': owner_label,
                },
                'users': [],
            },
            journal['sourceCloneDiskName']: {
                'id': '404',
                'labels': {
                    'omi-agent-migration': journal['migrationId'],
                    'omi-agent-role': 'source',
                    'omi-agent-owner': owner_label,
                },
                'users': [],
            },
        },
    )
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [journal])
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_agent_vm', lambda _uid: None)
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.delete_calls == [
        f"https://compute.googleapis.com/compute/v1/projects/test-project/zones/{journal['oldZone']}/instances/{journal['candidateVmName']}",
        f"https://compute.googleapis.com/compute/v1/projects/test-project/zones/{journal['oldZone']}/disks/{journal['stateDiskName']}",
        f"https://compute.googleapis.com/compute/v1/projects/test-project/zones/{journal['oldZone']}/disks/{journal['sourceCloneDiskName']}",
    ]


def test_agent_vm_account_cleanup_accepts_absent_incomplete_resources(monkeypatch):
    uid = 'migration-owner'
    journal = _migration_journal(missing_resource_ids=True, with_source_clone=True)
    client = _ComputeClient()
    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [journal])
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_agent_vm', lambda _uid: None)
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.delete_calls == []


def test_agent_vm_account_cleanup_accepts_active_predecessor_before_migration_label_update(monkeypatch):
    uid = 'migration-owner'
    journal = _migration_journal()
    journal.pop('candidateInstanceId')
    journal.pop('stateDiskId')
    old_vm_name = journal['oldVmName']
    state_disk_name = journal['stateDiskName']
    old_instance = {
        'id': journal['oldInstanceId'],
        'labels': {'omi-agent-owner': agent_vm_account_cleanup._owner_disk_label(uid)},
        'metadata': {'items': [{'key': 'auth-token', 'value': 'active-token'}]},
        'disks': [
            {
                'source': f"projects/test-project/zones/{journal['oldZone']}/disks/{state_disk_name}",
                'autoDelete': True,
            }
        ],
    }
    client = _ComputeClient(
        instances={old_vm_name: old_instance},
        disks={
            state_disk_name: {
                'id': '303',
                'labels': {
                    'omi-agent-role': 'state',
                    'omi-agent-owner': agent_vm_account_cleanup._owner_disk_label(uid),
                },
                'users': [],
            }
        },
    )

    _configure_compute_cleanup(monkeypatch, client)
    monkeypatch.setattr(agent_vm_account_cleanup, 'read_agent_vm_migration_journals', lambda _uid: [journal])
    monkeypatch.setattr(
        agent_vm_account_cleanup.users_db,
        'get_agent_vm',
        lambda _uid: {
            'vmName': old_vm_name,
            'zone': journal['oldZone'],
            'instanceId': journal['oldInstanceId'],
            'authToken': 'active-token',
        },
    )
    monkeypatch.setattr(agent_vm_account_cleanup.users_db, 'get_late_agent_vm_cleanup', lambda _uid: None)

    agent_vm_account_cleanup._delete_agent_vm_for_account_impl(uid)

    assert client.delete_calls == [
        f"https://compute.googleapis.com/compute/v1/projects/test-project/zones/{journal['oldZone']}/instances/{old_vm_name}",
        f"https://compute.googleapis.com/compute/v1/projects/test-project/zones/{journal['oldZone']}/disks/{state_disk_name}",
    ]


def test_background_wipe_blocks_user_data_purge_when_agent_vm_cleanup_fails(monkeypatch):
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock())
    monkeypatch.setattr(
        account_deletion, 'delete_agent_vm_for_account', MagicMock(side_effect=RuntimeError('identity is ambiguous'))
    )
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    delete_user_data = MagicMock()
    monkeypatch.setattr(account_deletion.users_db, 'delete_user_data', delete_user_data)

    assert account_deletion.background_wipe_user_data('uid1') is False

    delete_user_data.assert_not_called()
    account_deletion.auth.delete_account.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')


def test_start_account_deletion_preserves_order_and_enqueues_background_wipe(monkeypatch):
    calls = []
    monkeypatch.setattr(
        account_deletion.users_db,
        'set_user_deletion_feedback',
        lambda uid, reason, details: calls.append(('feedback', uid, reason, details)),
    )
    monkeypatch.setattr(
        account_deletion.users_db,
        'mark_user_deletion_wipe_intent',
        lambda uid: calls.append(('wipe_intent', uid)) or _new_wipe_intent(),
    )
    monkeypatch.setattr(
        account_deletion,
        'submit_with_context',
        lambda executor, target, uid: calls.append(('enqueue', executor, target, uid)),
    )

    result = account_deletion.start_account_deletion('uid1', reason='unused', reason_details='details')

    assert result == {
        'status': 'ok',
        'message': 'Account deletion started',
        'pending_deletion': False,
        'wipe_at': None,
    }
    assert calls == [
        ('wipe_intent', 'uid1'),
        ('feedback', 'uid1', 'unused', 'details'),
        ('enqueue', account_deletion.cleanup_executor, account_deletion.background_wipe_user_data, 'uid1'),
    ]


def test_start_account_deletion_enqueues_cloud_task_when_enabled(monkeypatch):
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_intent', MagicMock(return_value=_new_wipe_intent())
    )
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_started', MagicMock(return_value=True))
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    monkeypatch.setattr(account_deletion, 'is_account_deletion_dispatch_enabled', MagicMock(return_value=True))
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_account_deletion_wipe', enqueue)
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)

    result = account_deletion.start_account_deletion('uid1')

    assert result == {
        'status': 'ok',
        'message': 'Account deletion started',
        'pending_deletion': False,
        'wipe_at': None,
    }
    enqueue.assert_called_once_with('job-1')
    submit.assert_not_called()


def test_start_account_deletion_accepts_durable_intent_when_cloud_task_enqueue_fails(monkeypatch):
    """A queue NotFound retains the durable marker for reconciliation."""
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_intent', MagicMock(return_value=_new_wipe_intent())
    )
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_started', MagicMock(return_value=True))
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    monkeypatch.setattr(account_deletion, 'is_account_deletion_dispatch_enabled', MagicMock(return_value=True))
    monkeypatch.setattr(
        account_deletion, 'enqueue_account_deletion_wipe', MagicMock(side_effect=Exception('tasks down'))
    )
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)

    result = account_deletion.start_account_deletion('uid1')

    assert result == {
        'status': 'ok',
        'message': 'Account deletion started',
        'pending_deletion': False,
        'wipe_at': None,
    }
    account_deletion.users_db.mark_user_deletion_wipe_started.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')
    account_deletion.auth.delete_account.assert_not_called()
    account_deletion.users_db.get_user_subscription.assert_not_called()
    submit.assert_not_called()


def test_start_account_deletion_tolerates_feedback_failure_and_missing_firebase_user(monkeypatch):
    """Feedback failures are tolerated, but marker and billing checks must succeed."""
    monkeypatch.setattr(
        account_deletion.users_db, 'set_user_deletion_feedback', MagicMock(side_effect=Exception('db down'))
    )
    monkeypatch.setattr(
        account_deletion.users_db,
        'mark_user_deletion_wipe_intent',
        MagicMock(return_value=_new_wipe_intent()),
    )
    monkeypatch.setattr(
        account_deletion.users_db,
        'mark_user_deletion_wipe_started',
        MagicMock(return_value=True),
    )
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    monkeypatch.setattr(account_deletion.stripe_utils, 'cancel_subscription_for_account_deletion', MagicMock())
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock(side_effect=Exception('USER_NOT_FOUND')))
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)
    monkeypatch.setattr(account_deletion.time, 'sleep', lambda *_: None)

    result = account_deletion.start_account_deletion('uid1', reason='reason')

    assert result['status'] == 'ok'
    account_deletion.stripe_utils.cancel_subscription_for_account_deletion.assert_not_called()
    submit.assert_called_once_with(
        account_deletion.cleanup_executor, account_deletion.background_wipe_user_data, 'uid1'
    )


def test_start_account_deletion_blocks_when_subscription_lookup_fails(monkeypatch):
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_intent', MagicMock(return_value=_new_wipe_intent())
    )
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_started', MagicMock(return_value=True))
    monkeypatch.setattr(
        account_deletion.users_db, 'get_existing_user_subscription', MagicMock(side_effect=Exception('read down'))
    )
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_billing_failed', MagicMock(return_value=True))
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)
    monkeypatch.setattr(account_deletion.time, 'sleep', lambda *_: None)

    with pytest.raises(account_deletion.DeletionBillingError):
        account_deletion.start_account_deletion('uid1')

    account_deletion.users_db.mark_user_deletion_billing_failed.assert_not_called()
    account_deletion.users_db.get_user_subscription.assert_not_called()
    account_deletion.auth.delete_account.assert_not_called()
    submit.assert_not_called()


def test_start_account_deletion_blocks_when_stripe_cancel_returns_none(monkeypatch):
    sub = types.SimpleNamespace(stripe_subscription_id='sub_123')
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_intent', MagicMock(return_value=_new_wipe_intent())
    )
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_started', MagicMock(return_value=True))
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=sub))
    monkeypatch.setattr(
        account_deletion.stripe_utils, 'cancel_subscription_for_account_deletion', MagicMock(return_value=None)
    )
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_billing_failed', MagicMock(return_value=True))
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)
    monkeypatch.setattr(account_deletion.time, 'sleep', lambda *_: None)

    result = account_deletion.start_account_deletion('uid1')

    assert result['status'] == 'ok'
    account_deletion.users_db.mark_user_deletion_billing_failed.assert_not_called()
    account_deletion.users_db.get_user_subscription.assert_not_called()
    account_deletion.stripe_utils.cancel_subscription_for_account_deletion.assert_called_once_with('sub_123')
    account_deletion.auth.delete_account.assert_not_called()
    submit.assert_called_once()


def test_start_account_deletion_raises_when_marker_persist_fails(monkeypatch):
    """If the durable intent cannot be written, the deletion must NOT proceed."""
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_intent', MagicMock(side_effect=Exception('firestore down'))
    )
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    feedback = MagicMock()
    monkeypatch.setattr(account_deletion.users_db, 'set_user_deletion_feedback', feedback)
    monkeypatch.setattr(account_deletion.time, 'sleep', lambda *_: None)
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)

    try:
        account_deletion.start_account_deletion('uid1', reason='unused')
    except Exception as exc:
        assert 'intent' in str(exc).lower() or 'deletion-wipe' in str(exc).lower()
    else:
        raise AssertionError('expected intent failure to raise')

    # Firebase user must NOT be deleted if the intent failed.
    account_deletion.auth.delete_account.assert_not_called()
    feedback.assert_not_called()
    submit.assert_not_called()


def test_start_account_deletion_raises_when_atomic_pending_intent_fails_before_auth(monkeypatch):
    """Do not enqueue or report success unless the atomic pending marker exists."""
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_intent', MagicMock(side_effect=Exception('db down'))
    )
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)
    monkeypatch.setattr(account_deletion.time, 'sleep', lambda *_: None)

    try:
        account_deletion.start_account_deletion('uid1')
    except Exception as exc:
        assert 'intent' in str(exc).lower()
    else:
        raise AssertionError('expected pending marker failure to raise')

    account_deletion.auth.delete_account.assert_not_called()
    submit.assert_not_called()


def test_start_account_deletion_never_deletes_firebase_in_the_request_thread(monkeypatch):
    """Firebase Auth deletion belongs only to the claimed durable worker."""
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_intent', MagicMock(return_value=_new_wipe_intent())
    )
    mark_started = MagicMock(return_value=True)
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_started', mark_started)
    cancel_wipe = MagicMock()
    monkeypatch.setattr(account_deletion.users_db, 'cancel_user_deletion_wipe', cancel_wipe)
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock(side_effect=Exception('permission denied')))
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)
    monkeypatch.setattr(account_deletion.time, 'sleep', lambda *_: None)

    result = account_deletion.start_account_deletion('uid1')

    assert result['status'] == 'ok'
    submit.assert_called_once()
    account_deletion.users_db.mark_user_deletion_wipe_intent.assert_called_once_with('uid1')
    cancel_wipe.assert_not_called()
    mark_started.assert_not_called()
    account_deletion.auth.delete_account.assert_not_called()


def test_start_account_deletion_writes_pending_authority_before_dispatch(monkeypatch):
    """The durable marker exists before the queue acceleration attempt."""
    call_log = []
    intent_mock = MagicMock(side_effect=lambda uid: call_log.append('intent') or _new_wipe_intent())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_intent', intent_mock)
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    monkeypatch.setattr(
        account_deletion,
        'submit_with_context',
        MagicMock(side_effect=lambda *_args: call_log.append('enqueue')),
    )
    monkeypatch.setattr(account_deletion.time, 'sleep', lambda *_: None)

    account_deletion.start_account_deletion('uid1')

    assert call_log == ['intent', 'enqueue']
    intent_mock.assert_called_once_with('uid1')


def test_start_account_deletion_joins_existing_wipe_without_dispatch(monkeypatch):
    """A retry joins the durable authority without resetting or re-enqueueing it."""
    monkeypatch.setattr(
        account_deletion.users_db,
        'mark_user_deletion_wipe_intent',
        MagicMock(return_value={'wipe_job_id': 'job-running', 'dispatch_claimed': False}),
    )
    mark_started = MagicMock()
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_started', mark_started)
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_deletion_wipe', enqueue)

    result = account_deletion.start_account_deletion('uid1')

    assert result == {
        'status': 'ok',
        'message': 'Account deletion started',
        'pending_deletion': False,
        'wipe_at': None,
    }
    mark_started.assert_not_called()
    enqueue.assert_not_called()


def test_start_account_deletion_does_not_dispatch_when_atomic_claim_loses(monkeypatch):
    """Only the atomic intent transaction winner dispatches."""
    monkeypatch.setattr(
        account_deletion.users_db,
        'mark_user_deletion_wipe_intent',
        MagicMock(return_value={'wipe_job_id': 'job-new', 'dispatch_claimed': False}),
    )
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_started', MagicMock(return_value=False))
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_deletion_wipe', enqueue)

    result = account_deletion.start_account_deletion('uid1')

    assert result == {
        'status': 'ok',
        'message': 'Account deletion started',
        'pending_deletion': False,
        'wipe_at': None,
    }
    enqueue.assert_not_called()


def test_start_account_deletion_uses_opted_in_grace_without_dispatch(monkeypatch):
    from datetime import datetime, timedelta, timezone

    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_ENABLED', 'true')
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_WINDOW_DAYS', '14')
    monkeypatch.setattr(account_deletion, 'account_deletion_grace_window', lambda: timedelta(days=14))
    monkeypatch.setattr(
        account_deletion.deletion_grace_db,
        'mark_user_deletion_grace_intent',
        lambda uid, due: {
            'wipe_job_id': 'grace-job',
            'dispatch_claimed': True,
            'mode': 'created',
            'wipe_status': 'pending_deletion',
            'wipe_due_at': due,
        },
    )
    monkeypatch.delenv('GO_QUEUE_ERASE_REQUIRED', raising=False)
    cancel, revoke = MagicMock(), MagicMock()
    monkeypatch.setattr(account_deletion, '_cancel_subscription_for_account_deletion', cancel)
    monkeypatch.setattr(account_deletion.firebase_auth, 'revoke_refresh_tokens', revoke)
    monkeypatch.setattr(
        account_deletion.deletion_grace_db, 'mark_user_deletion_grace_actions_complete', MagicMock(return_value=True)
    )
    marker = {
        'wipe_job_id': 'grace-job',
        'wipe_status': 'pending_deletion',
        'wipe_due_at': datetime.now(timezone.utc) + timedelta(days=14),
        'grace_actions_complete': True,
    }
    monkeypatch.setattr(account_deletion.deletion_marker_db, 'read_account_deletion_marker', lambda _uid: marker)
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_deletion_wipe', enqueue)
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)

    result = account_deletion.start_account_deletion('uid1', grace=True)

    assert result['pending_deletion'] is True
    assert result['wipe_at'] is not None
    cancel.assert_called_once_with('uid1')
    revoke.assert_called_once_with('uid1')
    account_deletion.delete_account_credentials.assert_not_called()
    enqueue.assert_not_called()
    submit.assert_not_called()


@pytest.mark.parametrize('mode', ['created', 'joined'])
@pytest.mark.parametrize(
    ('status', 'job_id', 'held', 'stands'),
    [
        ('pending_deletion', 'grace-job', False, True),
        ('pending_deletion', 'grace-job', True, False),
        ('pending', 'grace-job', False, False),
        ('blocked_operational_hold', 'grace-job', False, False),
        ('billing_failed', 'grace-job', False, False),
        ('cancelled', 'grace-job', False, False),
        ('pending_deletion', 'later-job', False, False),
        ('cancelled', 'later-job', False, False),
        ('pending_deletion', None, False, False),
        (None, None, False, False),
    ],
)
def test_deletion_request_answers_only_while_it_stands(monkeypatch, mode, status, job_id, held, stands):
    from datetime import datetime, timedelta, timezone

    own_date = datetime.now(timezone.utc) + timedelta(days=14)
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_ENABLED', 'true')
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_WINDOW_DAYS', '14')
    marker, permitted = {'wipe_status': 'pending_deletion', 'wipe_job_id': 'grace-job', 'wipe_due_at': own_date}, []

    def meanwhile(*_args):
        """What happens while the request runs: when it stores the feedback, its last step for a joined one."""
        due = own_date if job_id == 'grace-job' else own_date + timedelta(minutes=3)
        marker.update({'wipe_status': status, 'wipe_job_id': job_id, 'wipe_due_at': due})
        if held:
            permitted.append(RuntimeError('held'))

    def permit(_uid):
        if permitted:
            raise permitted[0]

    monkeypatch.setattr(account_deletion, 'assert_account_deletion_permitted', permit)
    monkeypatch.setattr(
        account_deletion.deletion_grace_db,
        'mark_user_deletion_grace_intent',
        lambda *_: {
            'wipe_job_id': 'grace-job',
            'mode': mode,
            'wipe_status': 'pending_deletion',
            'wipe_due_at': own_date,
        },
    )
    monkeypatch.setattr(account_deletion.users_db, 'set_user_deletion_feedback', meanwhile)
    monkeypatch.setattr(account_deletion, '_run_immediate_deletion_steps', MagicMock())
    monkeypatch.setattr(
        account_deletion.deletion_grace_db, 'mark_user_deletion_grace_actions_complete', lambda *_: True
    )
    monkeypatch.setattr(account_deletion.deletion_marker_db, 'read_account_deletion_marker', lambda _uid: dict(marker))

    if stands:
        result = account_deletion.start_account_deletion('uid1', reason='other', grace=True)
        assert (result['pending_deletion'], result['wipe_at']) == (True, own_date)
    else:
        with pytest.raises(RuntimeError):
            account_deletion.start_account_deletion('uid1', reason='other', grace=True)


def test_deletion_request_fails_when_its_first_steps_are_not_stored(monkeypatch):
    from datetime import datetime, timedelta, timezone

    due = datetime.now(timezone.utc) + timedelta(days=14)
    marker = {'wipe_status': 'pending_deletion', 'wipe_job_id': 'grace-job', 'wipe_due_at': due}
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_ENABLED', 'true')
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_WINDOW_DAYS', '14')
    monkeypatch.setattr(
        account_deletion.deletion_grace_db, 'mark_user_deletion_grace_intent', lambda *_: {**marker, 'mode': 'created'}
    )
    monkeypatch.setattr(account_deletion, '_run_immediate_deletion_steps', MagicMock())
    monkeypatch.setattr(
        account_deletion.deletion_grace_db, 'mark_user_deletion_grace_actions_complete', lambda *_: False
    )
    monkeypatch.setattr(account_deletion.deletion_marker_db, 'read_account_deletion_marker', lambda _uid: marker)
    with pytest.raises(RuntimeError, match='could not be committed'):
        account_deletion.start_account_deletion('uid1', grace=True)


def test_start_account_deletion_erase_now_overrides_enabled_grace(monkeypatch):
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_ENABLED', 'true')
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_intent', MagicMock(return_value=_new_wipe_intent())
    )
    actions = MagicMock()
    monkeypatch.setattr(account_deletion, '_run_immediate_deletion_steps', actions)
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_deletion_wipe', enqueue)

    result = account_deletion.start_account_deletion('uid1', erase_now=True)

    assert result['pending_deletion'] is False
    assert result['wipe_at'] is None
    actions.assert_called_once_with('uid1')
    enqueue.assert_called_once_with('uid1', 'job-1')


@pytest.mark.parametrize(('grace_enabled', 'grace_opt_in'), [('true', False), ('false', True)])
def test_start_account_deletion_uses_immediate_path_without_opt_in_or_when_killed(
    monkeypatch, grace_enabled, grace_opt_in
):
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_ENABLED', grace_enabled)
    mark_wipe_intent = MagicMock(return_value=_new_wipe_intent())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_intent', mark_wipe_intent)
    mark_grace_intent = MagicMock()
    monkeypatch.setattr(account_deletion.deletion_grace_db, 'mark_user_deletion_grace_intent', mark_grace_intent)
    promote_grace = MagicMock(return_value=None)
    monkeypatch.setattr(account_deletion.deletion_grace_db, 'promote_grace_to_immediate', promote_grace)
    actions = MagicMock()
    monkeypatch.setattr(account_deletion, '_run_immediate_deletion_steps', actions)
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_deletion_wipe', enqueue)

    result = account_deletion.start_account_deletion('uid1', grace=grace_opt_in)

    assert result['pending_deletion'] is False
    assert result['wipe_at'] is None
    mark_wipe_intent.assert_called_once_with('uid1')
    mark_grace_intent.assert_not_called()
    promote_grace.assert_called_once_with('uid1')
    actions.assert_called_once_with('uid1')
    enqueue.assert_called_once_with('uid1', 'job-1')


def test_immediate_deletion_marker_cannot_be_restored(monkeypatch):
    monkeypatch.setattr(
        account_deletion.deletion_marker_db, 'read_account_deletion_marker', lambda _uid: {'wipe_status': 'pending'}
    )
    restore = MagicMock()
    monkeypatch.setattr(account_deletion.deletion_grace_db, 'restore_user_deletion', restore)

    result = account_deletion.restore_account_deletion('uid1')

    assert result == {'status': 'not_pending', 'restored': False}
    restore.assert_not_called()


def test_erase_now_promotes_existing_grace_intent(monkeypatch):
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_ENABLED', 'true')
    promoted = _new_wipe_intent('grace-job')
    promote = MagicMock(return_value=promoted)
    monkeypatch.setattr(account_deletion.deletion_grace_db, 'promote_grace_to_immediate', promote)
    mark_new_intent = MagicMock()
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_intent', mark_new_intent)
    monkeypatch.setattr(account_deletion, '_run_immediate_deletion_steps', MagicMock())
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_deletion_wipe', enqueue)

    result = account_deletion.start_account_deletion('uid1', erase_now=True)

    assert result['pending_deletion'] is False
    promote.assert_called_once_with('uid1')
    mark_new_intent.assert_not_called()
    enqueue.assert_called_once_with('uid1', 'grace-job')


def test_grace_actions_failure_keeps_the_fence_and_does_not_dispatch(monkeypatch):
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_ENABLED', 'true')
    monkeypatch.setattr(
        account_deletion.deletion_grace_db,
        'mark_user_deletion_grace_intent',
        MagicMock(
            return_value={
                'wipe_job_id': 'grace-job',
                'dispatch_claimed': True,
                'mode': 'created',
                'wipe_status': 'pending_deletion',
                'wipe_due_at': None,
            }
        ),
    )
    monkeypatch.setattr(
        account_deletion,
        '_run_immediate_deletion_steps',
        MagicMock(side_effect=RuntimeError('Stripe unavailable')),
    )
    mark_complete = MagicMock()
    monkeypatch.setattr(account_deletion.deletion_grace_db, 'mark_user_deletion_grace_actions_complete', mark_complete)
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_deletion_wipe', enqueue)

    with pytest.raises(RuntimeError, match='Stripe unavailable'):
        account_deletion.start_account_deletion('uid1', grace=True)

    mark_complete.assert_not_called()
    enqueue.assert_not_called()


@pytest.mark.parametrize(('due_delta', 'expected_requeued'), [(1, 0), (-1, 1)])
def test_reconciler_retries_incomplete_grace_actions_and_waits_for_due_time(monkeypatch, due_delta, expected_requeued):
    from datetime import datetime, timedelta, timezone

    record = {
        'uid': 'uid1',
        'wipe_status': 'pending_deletion',
        'wipe_job_id': 'grace-job',
        'wipe_due_at': datetime.now(timezone.utc) + timedelta(seconds=due_delta),
        'grace_actions_complete': False,
    }
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda **_kwargs: [record])
    actions = MagicMock()
    monkeypatch.setattr(account_deletion, '_run_immediate_deletion_steps', actions)
    mark_complete = MagicMock(return_value=True)
    monkeypatch.setattr(account_deletion.deletion_grace_db, 'mark_user_deletion_grace_actions_complete', mark_complete)
    claim = MagicMock(return_value='uid1')
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', claim)
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_account_deletion_wipe', enqueue)

    result = account_deletion.reconcile_pending_deletion_wipes()

    actions.assert_called_once_with('uid1', restorable=True)
    mark_complete.assert_called_once_with('uid1', 'grace-job')
    assert result['requeued'] == expected_requeued
    assert claim.call_count == expected_requeued
    assert enqueue.call_count == expected_requeued


@pytest.mark.parametrize('complete', [True, False])
def test_restore_grace_deletion_keeps_billing_cancelled_and_restores_access(monkeypatch, complete):
    from datetime import datetime, timedelta, timezone

    monkeypatch.delenv('GO_QUEUE_ERASE_REQUIRED', raising=False)
    monkeypatch.setattr(account_deletion, '_cancel_subscription_for_account_deletion', MagicMock())
    monkeypatch.setattr(account_deletion.firebase_auth, 'revoke_refresh_tokens', MagicMock())
    mark = MagicMock()
    monkeypatch.setattr(account_deletion.deletion_grace_db, 'mark_user_deletion_grace_actions_complete', mark)
    marker = {
        'wipe_status': 'pending_deletion',
        'wipe_due_at': datetime.now(timezone.utc) + timedelta(days=2),
        'grace_actions_complete': complete,
    }
    monkeypatch.setattr(account_deletion.deletion_marker_db, 'read_account_deletion_marker', lambda _uid: marker)
    restore = MagicMock(return_value='restored')
    monkeypatch.setattr(account_deletion.deletion_grace_db, 'restore_user_deletion', restore)
    enable_auth_user = MagicMock()
    monkeypatch.setattr(account_deletion.firebase_auth, 'update_user', enable_auth_user)

    result = account_deletion.restore_account_deletion('uid1')

    assert result == {'status': 'restored', 'restored': True, 'billing_cancelled': True}
    account_deletion.delete_account_credentials.assert_not_called()
    assert mark.call_count == int(not complete)
    restore.assert_called_once_with('uid1')
    enable_auth_user.assert_not_called()


def test_account_deletion_status_includes_pending_deadline_and_loss_counts(monkeypatch):
    from datetime import datetime, timedelta, timezone

    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_ENABLED', 'true')
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_WINDOW_DAYS', '14')
    wipe_at = datetime.now(timezone.utc) + timedelta(days=4)
    monkeypatch.setattr(
        account_deletion.deletion_marker_db,
        'read_account_deletion_marker',
        lambda _uid: {'wipe_status': 'pending_deletion', 'wipe_due_at': wipe_at},
    )
    monkeypatch.setattr(account_deletion, 'read_held_audio_summary', lambda _uid: {'count': 3, 'seconds': 120.5})
    monkeypatch.setattr(
        account_deletion.processing_backlog_db,
        'read_processing_backlog_summary',
        lambda _uid: {'count': 2, 'seconds': 50},
    )

    result = account_deletion.account_deletion_status('uid1')

    assert result == {
        'status': 'pending_deletion',
        'pending_deletion': True,
        'wipe_at': wipe_at,
        'grace_period_days': 14,
        'loss_summary': {
            'held_recordings': 3,
            'held_audio_seconds': 120,
            'backlog_conversations': 2,
            'backlog_seconds': 50,
        },
    }


@pytest.mark.parametrize('error', ['LegalHoldActive', 'LegalHoldAuthorityUnavailable'])
@pytest.mark.parametrize(
    ('status', 'shown'),
    [
        ('pending_deletion', 'failed'),
        ('pending', 'failed'),
        ('failed', 'failed'),
        ('blocked_operational_hold', 'failed'),
        ('completed', 'completed'),
        ('cancelled', 'cancelled'),
        ('billing_failed', 'billing_failed'),
        (None, None),
    ],
)
def test_account_deletion_status_during_a_hold_names_none_and_keeps_what_released_apps_read(
    monkeypatch, error, status, shown
):
    from datetime import datetime, timedelta, timezone
    from database import account_deletion_policy, legal_holds

    # The service was loaded against stubs; these two are what this is about.
    monkeypatch.setattr(account_deletion, 'account_deletion_policy', account_deletion_policy)
    for name in ('LegalHoldActive', 'LegalHoldAuthorityUnavailable'):
        monkeypatch.setattr(account_deletion, name, getattr(legal_holds, name))
    wipe_at = datetime.now(timezone.utc) + timedelta(days=4)
    marker = {'wipe_status': status, 'wipe_due_at': wipe_at} if status else None
    monkeypatch.setattr(account_deletion.deletion_marker_db, 'read_account_deletion_marker', lambda _uid: marker)
    monkeypatch.setattr(account_deletion, 'read_held_audio_summary', lambda _uid: {})
    monkeypatch.setattr(account_deletion.processing_backlog_db, 'read_processing_backlog_summary', lambda _uid: {})
    before = account_deletion.account_deletion_status('uid1')
    refusal = getattr(legal_holds, error)('held')
    monkeypatch.setattr(account_deletion, 'assert_account_deletion_permitted', MagicMock(side_effect=refusal))

    during = account_deletion.account_deletion_status('uid1')

    # A stored hold is never named, also without a legal hold.
    assert before == {**during, 'status': 'failed' if status == 'blocked_operational_hold' else status}
    assert 'hold' not in str(during['status'])
    assert during['status'] == shown
    assert during['pending_deletion'] is (status == 'pending_deletion')
    assert during['wipe_at'] == (wipe_at if status == 'pending_deletion' else None)


@pytest.mark.parametrize(('enabled', 'expected_days'), [(True, 14), (False, 0)])
def test_account_deletion_status_reports_pre_delete_policy(monkeypatch, enabled, expected_days):
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_ENABLED', str(enabled).lower())
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_WINDOW_DAYS', '14')
    monkeypatch.setattr(account_deletion.deletion_marker_db, 'read_account_deletion_marker', lambda _uid: {})
    monkeypatch.setattr(account_deletion, 'read_held_audio_summary', lambda _uid: {})
    monkeypatch.setattr(account_deletion.processing_backlog_db, 'read_processing_backlog_summary', lambda _uid: {})

    result = account_deletion.account_deletion_status('uid1')

    assert result['pending_deletion'] is False
    assert result['wipe_at'] is None
    assert result['grace_period_days'] == expected_days


@pytest.mark.parametrize('routing_on', [False, True])
def test_background_wipe_user_data_preserves_order(monkeypatch, routing_on):
    calls = []
    monkeypatch.setenv('DIRECTORY_ROUTING_MODE', 'new_owners' if routing_on else 'off')

    monkeypatch.setattr(account_deletion, 'purge_owner_lake_content', lambda uid: calls.append(('lake_prefix', uid)))
    monkeypatch.setattr(account_deletion, 'destroy_owner_lake_keys', lambda uid: calls.append(('lake_keys', uid)))
    if routing_on:
        monkeypatch.setenv('DIRECTORY_PG_DSN', 'synthetic-configured-directory')
        monkeypatch.setattr(account_deletion, 'purge_owner_planes', lambda uid: calls.append(('cell', uid)))
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_running', lambda uid: calls.append(('running', uid))
    )
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', lambda uid: None)
    monkeypatch.setattr(account_deletion, 'delete_agent_vm_for_account', lambda uid: calls.append(('agent_vm', uid)))
    monkeypatch.setattr(account_deletion, 'delete_account_credentials', lambda uid: calls.append(('credentials', uid)))
    monkeypatch.setattr(account_deletion.auth, 'delete_account', lambda uid: calls.append(('auth', uid)))
    monkeypatch.setattr(account_deletion, 'delete_user_caller_ids', lambda uid: calls.append(('twilio', uid)))
    monkeypatch.setattr(
        account_deletion,
        'purge_derived_user_data',
        lambda uid, **_kw: calls.append(('purge', uid))
        or {
            'required_failures': [],
            'best_effort_failures': [],
            'vectors_deleted': 0,
            'recordings_deleted': 0,
        },
    )
    monkeypatch.setattr(account_deletion, 'purge_user_conversation_index', lambda uid: calls.append(('typesense', uid)))
    monkeypatch.setattr(
        account_deletion.users_db,
        'delete_user_data',
        lambda uid, **_kw: calls.append(('firestore', uid)) or {'status': 'ok'},
    )
    monkeypatch.setattr(
        account_deletion,
        '_delete_memory_maintenance_registry',
        lambda uid: calls.append(('memory_registry', uid)),
    )
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_completed', lambda uid: calls.append(('wipe_done', uid))
    )

    account_deletion.background_wipe_user_data('uid1')

    assert calls == [
        ('running', 'uid1'),
        ('agent_vm', 'uid1'),
        ('credentials', 'uid1'),
        ('auth', 'uid1'),
        ('twilio', 'uid1'),
        ('purge', 'uid1'),
        *([('cell', 'uid1')] if routing_on else []),
        ('lake_prefix', 'uid1'),
        ('firestore', 'uid1'),
        ('typesense', 'uid1'),
        ('memory_registry', 'uid1'),
        ('lake_keys', 'uid1'),
        ('wipe_done', 'uid1'),
    ]


def test_background_wipe_defers_completion_for_late_vm_cleanup(monkeypatch):
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_user_caller_ids', MagicMock())
    monkeypatch.setattr(
        account_deletion,
        'purge_derived_user_data',
        MagicMock(
            return_value={
                'required_failures': [],
                'best_effort_failures': [],
                'vectors_deleted': 0,
                'recordings_deleted': 0,
            }
        ),
    )
    monkeypatch.setattr(account_deletion.users_db, 'delete_user_data', MagicMock(return_value={'status': 'ok'}))
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_completed', MagicMock(return_value=False))

    assert account_deletion.background_wipe_user_data('uid1') is False


def _stub_wipe_steps_after_billing(monkeypatch):
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock())
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_user_caller_ids', MagicMock())
    monkeypatch.setattr(
        account_deletion,
        'purge_derived_user_data',
        MagicMock(
            return_value={
                'required_failures': [],
                'best_effort_failures': [],
                'vectors_deleted': 0,
                'recordings_deleted': 0,
            }
        ),
    )
    monkeypatch.setattr(account_deletion.users_db, 'delete_user_data', MagicMock(return_value={'status': 'ok'}))
    monkeypatch.setattr(account_deletion, 'purge_user_conversation_index', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_completed', MagicMock(return_value=True))
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_billing_failed', MagicMock(return_value=True))
    monkeypatch.setattr(account_deletion.time, 'sleep', lambda *_: None)


def test_background_wipe_defers_t0_until_session_cleanup_is_verified(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    account_deletion.users_db.mark_user_deletion_wipe_completed.return_value = False
    t0 = MagicMock()
    monkeypatch.setattr(account_deletion.account_deletion_recheck, 'run_t0_check', t0)

    assert account_deletion.background_wipe_user_data('uid1') is False
    account_deletion.users_db.mark_user_deletion_wipe_completed.assert_called_once_with('uid1')
    t0.assert_not_called()


def test_background_wipe_finishes_the_rest_and_reports_chat_files_left_at_the_provider(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    left = {'operation': 'chat_provider_files', 'error': '2 files left'}
    account_deletion.purge_derived_user_data.return_value['best_effort_failures'] = [left]
    account_deletion.users_db.mark_user_deletion_wipe_completed.return_value = False
    reported = MagicMock()
    monkeypatch.setattr(account_deletion, '_emit_deletion_telemetry', reported)

    assert account_deletion.background_wipe_user_data('uid1', retry_count=1) is False

    account_deletion.users_db.delete_user_data.assert_called_once_with('uid1', preserved_plugin_app_ids=frozenset())
    account_deletion.purge_user_conversation_index.assert_called_once_with('uid1')
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_not_called()
    [(_uid, event, properties)] = [call.args for call in reported.call_args_list]
    assert event == account_deletion.ACCOUNT_DELETION_WIPE_FAILED
    assert properties == {'failed_operations': ['chat_provider_files'], 'retry_count': 1, 'terminal': False}


def test_background_wipe_proceeds_when_subscription_is_already_canceled(monkeypatch):
    """#11289: Stripe rejects cancel_at_period_end on a canceled subscription.

    The billing step owns the goal state (not billing), so an already-canceled subscription
    must satisfy it. Otherwise the wipe fails, the reconciler re-enqueues it every 5 minutes,
    and the user's data is never deleted.
    """
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_existing_user_subscription',
        MagicMock(return_value=SimpleNamespace(stripe_subscription_id='sub_123')),
    )
    monkeypatch.setattr(
        account_deletion.stripe_utils, 'cancel_subscription_for_account_deletion', MagicMock(return_value=None)
    )
    monkeypatch.setattr(account_deletion.stripe_utils, 'is_subscription_terminal', MagicMock(return_value=True))

    assert account_deletion.background_wipe_user_data('uid1') is True

    account_deletion.stripe_utils.cancel_subscription_for_account_deletion.assert_called_once_with('sub_123')
    account_deletion.users_db.delete_user_data.assert_called_once_with('uid1', preserved_plugin_app_ids=frozenset())
    account_deletion.users_db.mark_user_deletion_billing_failed.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_not_called()


def test_background_wipe_purges_conversation_typesense_index_after_firestore_wipe(monkeypatch):
    """Typesense owner purge runs after Firestore deletion and gates completion."""
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_existing_user_subscription',
        MagicMock(return_value=SimpleNamespace(stripe_subscription_id='sub_123')),
    )
    monkeypatch.setattr(
        account_deletion.stripe_utils, 'cancel_subscription_for_account_deletion', MagicMock(return_value=None)
    )
    monkeypatch.setattr(account_deletion.stripe_utils, 'is_subscription_terminal', MagicMock(return_value=True))

    purge = MagicMock(return_value=7)
    calls = []
    account_deletion.users_db.delete_user_data.side_effect = lambda uid, **_kw: calls.append('firestore') or {
        'status': 'ok'
    }
    purge.side_effect = lambda uid: calls.append('typesense') or 7
    monkeypatch.setattr(account_deletion, 'purge_user_conversation_index', purge)
    assert account_deletion.background_wipe_user_data('uid1') is True

    purge.assert_called_once_with('uid1')
    assert calls == ['firestore', 'typesense']
    account_deletion.users_db.delete_user_data.assert_called_once_with('uid1', preserved_plugin_app_ids=frozenset())
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_not_called()


def test_background_wipe_retries_after_conversation_typesense_purge_failure(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_existing_user_subscription',
        MagicMock(return_value=SimpleNamespace(stripe_subscription_id='sub_123')),
    )
    monkeypatch.setattr(
        account_deletion.stripe_utils, 'cancel_subscription_for_account_deletion', MagicMock(return_value=None)
    )
    monkeypatch.setattr(account_deletion.stripe_utils, 'is_subscription_terminal', MagicMock(return_value=True))

    purge = MagicMock(side_effect=Exception('down'))
    monkeypatch.setattr(account_deletion, 'purge_user_conversation_index', purge)
    assert account_deletion.background_wipe_user_data('uid1') is False

    account_deletion.users_db.delete_user_data.assert_called_once_with('uid1', preserved_plugin_app_ids=frozenset())
    purge.assert_called_once_with('uid1')
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')
    account_deletion.users_db.mark_user_deletion_wipe_completed.assert_not_called()


def test_background_wipe_parks_transient_billing_failure_before_auth(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(account_deletion, 'sanitize', lambda value: value)
    marker = {'wipe_status': 'running'}

    def park(_uid, _subscription_id, error):
        marker.update(wipe_status='billing_failed', billing_error=error)
        return True

    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_billing_failed', MagicMock(side_effect=park))
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_existing_user_subscription',
        MagicMock(return_value=SimpleNamespace(stripe_subscription_id='sub_123')),
    )
    monkeypatch.setattr(
        account_deletion.stripe_utils,
        'cancel_subscription_for_account_deletion',
        MagicMock(side_effect=ConnectionError('Stripe timeout')),
    )

    assert account_deletion.background_wipe_user_data('uid1') is False
    account_deletion.auth.delete_account.assert_not_called()
    account_deletion.users_db.delete_user_data.assert_not_called()
    assert marker['wipe_status'] == 'billing_failed'
    from database.account_deletion_policy import account_deletion_blocks_access

    assert not account_deletion_blocks_access(marker['wipe_status'])
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_not_called()


def test_background_wipe_skips_stripe_cancel_without_plan_or_app_subscription_ids(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_existing_user_subscription',
        MagicMock(return_value=SimpleNamespace(stripe_subscription_id=None)),
    )
    cancel = MagicMock()
    monkeypatch.setattr(account_deletion.stripe_utils, 'cancel_subscription_for_account_deletion', cancel)
    assert account_deletion.background_wipe_user_data('uid1') is True
    cancel.assert_not_called()
    account_deletion.stripe_utils.find_billable_subscription_ids.assert_called_once_with('uid1')
    account_deletion.auth.delete_account.assert_called_once_with('uid1')
    account_deletion.users_db.get_user_subscription.assert_not_called()


@pytest.mark.parametrize('plan_id', [None, 'sub_plan', 'sub_app_1'])
def test_background_wipe_immediately_cancels_apps_before_plan_without_duplicate_cancel(monkeypatch, plan_id):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_existing_user_subscription',
        MagicMock(return_value=SimpleNamespace(stripe_subscription_id=plan_id)),
    )
    monkeypatch.setattr(
        account_deletion.stripe_utils,
        'find_billable_subscription_ids',
        MagicMock(return_value=['sub_app_1', 'sub_app_2']),
    )
    cancel = MagicMock()
    period_end_cancel = MagicMock()
    monkeypatch.setattr(account_deletion.stripe_utils, 'cancel_subscription_for_account_deletion', cancel)
    monkeypatch.setattr(account_deletion.stripe_utils, 'cancel_subscription', period_end_cancel)

    assert account_deletion.background_wipe_user_data('uid1') is True

    expected = [call('sub_app_1'), call('sub_app_2')]
    if plan_id == 'sub_plan':
        expected.append(call('sub_plan'))
    assert cancel.call_args_list == expected
    period_end_cancel.assert_not_called()
    account_deletion.stripe_utils.find_billable_subscription_ids.assert_called_once_with('uid1')
    account_deletion.users_db.get_user_subscription.assert_not_called()
    account_deletion.auth.delete_account.assert_called_once_with('uid1')


def test_background_wipe_cancels_a_second_plan_the_user_document_does_not_name(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_existing_user_subscription',
        MagicMock(return_value=SimpleNamespace(stripe_subscription_id='sub_plan')),
    )
    monkeypatch.setattr(
        account_deletion.stripe_utils,
        'find_billable_subscription_ids',
        MagicMock(return_value=['sub_plan', 'sub_second_plan']),
    )
    cancel = MagicMock()
    monkeypatch.setattr(account_deletion.stripe_utils, 'cancel_subscription_for_account_deletion', cancel)

    assert account_deletion.background_wipe_user_data('uid1') is True

    assert cancel.call_args_list == [call('sub_plan'), call('sub_second_plan')]


def test_background_wipe_attempts_every_subscription_even_if_first_cancel_fails(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(account_deletion, 'sanitize', lambda value: value)
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_existing_user_subscription',
        MagicMock(return_value=SimpleNamespace(stripe_subscription_id='sub_stored_plan')),
    )
    monkeypatch.setattr(
        account_deletion.stripe_utils,
        'find_billable_subscription_ids',
        MagicMock(return_value=['sub_fail_first', 'sub_ok_second']),
    )
    error = ConnectionError('Stripe error on first sub')

    def _cancel(sub_id):
        if sub_id == 'sub_fail_first':
            raise error

    cancel = MagicMock(side_effect=_cancel)
    monkeypatch.setattr(account_deletion.stripe_utils, 'cancel_subscription_for_account_deletion', cancel)

    assert account_deletion.background_wipe_user_data('uid1') is False
    assert cancel.call_args_list == [call('sub_fail_first'), call('sub_ok_second'), call('sub_stored_plan')]
    account_deletion.users_db.mark_user_deletion_billing_failed.assert_called_once_with(
        'uid1', 'sub_fail_first', str(error)
    )


@pytest.mark.parametrize('failure_at', ['search', 'app_cancel'])
def test_background_wipe_parks_app_billing_transport_errors_without_deleting_auth(monkeypatch, failure_at):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(account_deletion, 'sanitize', lambda value: value)
    error = ConnectionError('Stripe transport unavailable')
    search = MagicMock(return_value=['sub_app_1'])
    cancel = MagicMock()
    if failure_at == 'search':
        search.side_effect = error
    else:
        cancel.side_effect = error
    monkeypatch.setattr(account_deletion.stripe_utils, 'find_billable_subscription_ids', search)
    monkeypatch.setattr(account_deletion.stripe_utils, 'cancel_subscription_for_account_deletion', cancel)

    assert account_deletion.background_wipe_user_data('uid1') is False

    account_deletion.auth.delete_account.assert_not_called()
    account_deletion.users_db.delete_user_data.assert_not_called()
    account_deletion.users_db.mark_user_deletion_billing_failed.assert_called_once_with(
        'uid1', None if failure_at == 'search' else 'sub_app_1', str(error)
    )
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_not_called()
    account_deletion.users_db.get_user_subscription.assert_not_called()
    if failure_at == 'search':
        cancel.assert_not_called()


def test_billing_failure_on_retry_after_auth_deletion_stays_fenced(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_existing_user_subscription',
        MagicMock(return_value=SimpleNamespace(stripe_subscription_id='sub_123')),
    )
    monkeypatch.setattr(
        account_deletion.stripe_utils,
        'cancel_subscription_for_account_deletion',
        MagicMock(side_effect=ConnectionError('Stripe timeout')),
    )
    monkeypatch.setattr(
        account_deletion.firebase_auth,
        'get_user',
        MagicMock(side_effect=account_deletion.firebase_auth.UserNotFoundError('gone')),
    )
    assert account_deletion.background_wipe_user_data('uid1') is False
    account_deletion.users_db.mark_user_deletion_billing_failed.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')


@pytest.fixture(scope='module')
def real_stripe_utils():
    """Load shared billing dependencies in setup, outside the per-call CPU budget."""
    from utils import stripe as stripe_utils

    return stripe_utils


@pytest.mark.parametrize(
    'outcome', ['resource_missing', 'no such subscription', 'canceled', 'incomplete_expired', 'active']
)
def test_background_wipe_uses_immediate_idempotent_stripe_cancellation(monkeypatch, outcome, real_stripe_utils):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_existing_user_subscription',
        MagicMock(return_value=SimpleNamespace(stripe_subscription_id='sub_123')),
    )
    monkeypatch.setattr(
        account_deletion.stripe_utils,
        'cancel_subscription_for_account_deletion',
        real_stripe_utils.cancel_subscription_for_account_deletion,
    )
    if outcome in ('resource_missing', 'no such subscription'):
        retrieve = MagicMock(
            side_effect=stripe.InvalidRequestError(
                'No such subscription: sub_123',
                'id',
                code='resource_missing' if outcome == 'resource_missing' else None,
            )
        )
        delete = MagicMock()
    else:
        delete = MagicMock(return_value={'status': 'canceled'})
        subscription = MagicMock()
        subscription.get.side_effect = lambda key, default=None: outcome if key == 'status' else default
        subscription.delete = delete
        retrieve = MagicMock(return_value=subscription)
    monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    modify = MagicMock()
    monkeypatch.setattr(stripe.Subscription, 'modify', modify)
    assert account_deletion.background_wipe_user_data('uid1') is True
    account_deletion.auth.delete_account.assert_called_once_with('uid1')
    account_deletion.users_db.get_user_subscription.assert_not_called()
    modify.assert_not_called()
    if outcome == 'active':
        delete.assert_called_once_with()
    else:
        delete.assert_not_called()


def test_gce_project_uses_deployed_google_cloud_project(monkeypatch):
    for name in ('GCE_PROJECT_ID', 'FIREBASE_PROJECT_ID', 'GCP_PROJECT_ID'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'deployed-project')

    assert agent_vm_account_cleanup._gce_project_id() == 'deployed-project'


def test_background_wipe_user_data_swallows_failures(monkeypatch):
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_user_caller_ids', MagicMock(side_effect=Exception('twilio down')))
    monkeypatch.setattr(account_deletion, 'purge_derived_user_data', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'delete_user_data', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_completed', MagicMock())

    account_deletion.background_wipe_user_data('uid1')

    account_deletion.purge_derived_user_data.assert_not_called()
    account_deletion.users_db.delete_user_data.assert_not_called()
    # On failure, mark as failed (not completed) so a reconciliation worker can retry.
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')
    account_deletion.users_db.mark_user_deletion_wipe_completed.assert_not_called()


def test_background_wipe_fails_closed_when_running_marker_persist_fails(monkeypatch):
    """Without a running marker, a second worker could not be fenced safely."""
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock(side_effect=Exception('firestore down'))
    )
    monkeypatch.setattr(account_deletion, 'delete_user_caller_ids', MagicMock())
    monkeypatch.setattr(account_deletion, 'purge_derived_user_data', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'delete_user_data', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_completed', MagicMock())

    assert account_deletion.background_wipe_user_data('uid1') is False

    account_deletion.delete_user_caller_ids.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_completed.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')


def test_purge_derived_user_data_isolates_backends_and_reloads_conversation_ids(monkeypatch):
    calls = []
    conversation_calls = iter([['c1'], ['c2'], ['c3']])
    monkeypatch.setattr(
        account_deletion,
        'get_conversation_ids',
        lambda uid: calls.append(('get_conversations', uid)) or next(conversation_calls),
    )
    monkeypatch.setattr(
        account_deletion, '_historical_memory_ids', lambda uid: calls.append(('get_memories', uid)) or ['m1']
    )
    monkeypatch.setattr(
        account_deletion, 'get_action_item_ids', lambda uid: calls.append(('get_actions', uid)) or ['a1']
    )
    monkeypatch.setattr(
        account_deletion, 'get_screen_activity_ids', lambda uid: calls.append(('get_screen', uid)) or ['s1']
    )
    monkeypatch.setattr(
        account_deletion,
        'delete_conversation_vectors_batch',
        lambda uid, ids, **kwargs: calls.append(('delete_conversation_vectors', uid, ids)),
    )
    monkeypatch.setattr(
        account_deletion,
        'delete_transcript_chunk_vectors_batch',
        lambda uid, ids, **kwargs: calls.append(('delete_transcript_vectors', uid, ids, kwargs)) or 2,
    )
    monkeypatch.setattr(
        account_deletion,
        'delete_memory_vectors_batch',
        lambda uid, ids, **kwargs: calls.append(('delete_memory_vectors', uid, ids)) or 1,
    )
    monkeypatch.setattr(
        account_deletion,
        'delete_action_item_vectors_batch',
        lambda uid, ids, **kwargs: calls.append(('delete_action_vectors', uid, ids)),
    )
    monkeypatch.setattr(
        account_deletion,
        'delete_screen_activity_vectors',
        lambda uid, ids, **kwargs: calls.append(('delete_screen_vectors', uid, ids)),
    )
    monkeypatch.setattr(
        account_deletion, 'delete_all_conversation_recordings', lambda uid: calls.append(('recordings', uid)) or 3
    )
    monkeypatch.setattr(
        account_deletion,
        'purge_canonical_derived_user_data',
        MagicMock(return_value={'vector_ids': ['canonical-1', 'canonical-2']}),
    )
    list_photos = MagicMock(return_value=[])
    monkeypatch.setattr(account_deletion, 'get_conversation_photos', list_photos)
    monkeypatch.setattr(
        account_deletion.frame_requests_db, 'list_all_frame_request_storage_ids', lambda uid: ['request-object']
    )
    monkeypatch.setattr(
        account_deletion.frame_requests_db,
        'list_all_frame_upload_orphan_storage_ids',
        lambda uid: ['orphan-object'],
    )
    monkeypatch.setattr(
        account_deletion.frame_requests_db,
        'list_all_frame_deletion_outbox_storage_ids',
        lambda uid: ['deferred-object'],
    )
    delete_frame_pixels = MagicMock()
    monkeypatch.setattr(account_deletion, 'delete_frame_request_pixels_for_user', delete_frame_pixels)

    result = account_deletion.purge_derived_user_data('uid1', before_storage_page=MagicMock())

    assert calls == [
        ('get_conversations', 'uid1'),
        ('delete_conversation_vectors', 'uid1', ['c1']),
        ('get_conversations', 'uid1'),
        ('delete_transcript_vectors', 'uid1', ['c2'], {'raise_on_failure': True, 'bypass_kill_switch': True}),
        ('get_memories', 'uid1'),
        ('delete_memory_vectors', 'uid1', ['m1']),
        ('get_actions', 'uid1'),
        ('delete_action_vectors', 'uid1', ['a1']),
        ('get_screen', 'uid1'),
        ('delete_screen_vectors', 'uid1', ['s1']),
        ('recordings', 'uid1'),
        ('get_conversations', 'uid1'),
    ]
    assert result == {
        'required_failures': [],
        'best_effort_failures': [],
        'vectors_deleted': 8,
        'recordings_deleted': 3,
    }
    list_photos.assert_called_once_with('uid1', 'c3', include_pixels=False)
    delete_frame_pixels.assert_called_once_with('uid1', ['request-object', 'orphan-object', 'deferred-object'])


def test_purge_derived_user_data_continues_after_each_failure(monkeypatch):
    monkeypatch.setattr(account_deletion, 'get_conversation_ids', MagicMock(side_effect=Exception('read down')))
    monkeypatch.setattr(account_deletion, 'delete_conversation_vectors_batch', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_transcript_chunk_vectors_batch', MagicMock())
    monkeypatch.setattr(account_deletion, '_historical_memory_ids', MagicMock(return_value=['m1']))
    monkeypatch.setattr(
        account_deletion, 'delete_memory_vectors_batch', MagicMock(side_effect=Exception('pinecone down'))
    )
    monkeypatch.setattr(account_deletion, 'get_action_item_ids', MagicMock(return_value=['a1']))
    monkeypatch.setattr(account_deletion, 'delete_action_item_vectors_batch', MagicMock())
    monkeypatch.setattr(account_deletion, 'get_screen_activity_ids', MagicMock(return_value=['s1']))
    monkeypatch.setattr(account_deletion, 'delete_screen_activity_vectors', MagicMock())
    monkeypatch.setattr(
        account_deletion, 'delete_all_conversation_recordings', MagicMock(side_effect=Exception('gcs down'))
    )
    monkeypatch.setattr(
        account_deletion, 'purge_canonical_derived_user_data', MagicMock(side_effect=Exception('canonical down'))
    )

    result = account_deletion.purge_derived_user_data('uid1', before_storage_page=MagicMock())

    assert account_deletion.get_conversation_ids.call_count == 3
    account_deletion.delete_conversation_vectors_batch.assert_not_called()
    account_deletion.delete_transcript_chunk_vectors_batch.assert_not_called()
    account_deletion.delete_memory_vectors_batch.assert_called_once_with('uid1', ['m1'], bypass_kill_switch=True)
    account_deletion.delete_action_item_vectors_batch.assert_called_once_with('uid1', ['a1'], bypass_kill_switch=True)
    account_deletion.delete_screen_activity_vectors.assert_called_once_with('uid1', ['s1'], bypass_kill_switch=True)
    account_deletion.delete_all_conversation_recordings.assert_called_once_with('uid1')
    account_deletion.purge_canonical_derived_user_data.assert_called_once()
    purge_args, purge_kwargs = account_deletion.purge_canonical_derived_user_data.call_args
    assert purge_args == ('uid1',)
    assert 'db_client' in purge_kwargs
    assert [failure['operation'] for failure in result['required_failures']] == [
        'conversation_vectors',
        'transcript_chunk_vectors',
        'memory_vectors',
        'conversation_recordings',
        'frame_request_pixels',
        'canonical_derived_data',
    ]
    assert result['best_effort_failures'] == []


def test_purge_derived_user_data_skips_vectors_when_switch_off_and_pinecone_unconfigured(monkeypatch):
    """OMI_PINECONE_ENABLED=false with no Pinecone key: no ID enumeration, no provider delete, no required failure."""
    monkeypatch.setenv('OMI_PINECONE_ENABLED', 'false')
    monkeypatch.setattr(account_deletion.vector_db, 'pinecone_configured', MagicMock(return_value=False))
    for name in (
        'get_action_item_ids',
        'get_screen_activity_ids',
        '_historical_memory_ids',
        'delete_conversation_vectors_batch',
        'delete_transcript_chunk_vectors_batch',
        'delete_memory_vectors_batch',
        'delete_action_item_vectors_batch',
        'delete_screen_activity_vectors',
    ):
        monkeypatch.setattr(account_deletion, name, MagicMock(side_effect=AssertionError(name)))
    monkeypatch.setattr(
        account_deletion.vector_db,
        'delete_all_user_vector_copies',
        MagicMock(side_effect=AssertionError('delete_all_user_vector_copies')),
    )
    # The only remaining conversation-id read is the frame-pixel inventory.
    monkeypatch.setattr(account_deletion, 'get_conversation_ids', MagicMock(return_value=[]))
    monkeypatch.setattr(account_deletion, 'delete_all_conversation_recordings', MagicMock(return_value=0))
    monkeypatch.setattr(account_deletion, 'purge_canonical_derived_user_data', MagicMock(return_value={}))

    result = account_deletion.purge_derived_user_data('uid1', before_storage_page=MagicMock())

    assert result['required_failures'] == []
    assert result['vectors_deleted'] == 0
    assert account_deletion.get_conversation_ids.call_count == 1


def test_purge_derived_user_data_still_purges_vectors_when_switch_off_and_pinecone_configured(monkeypatch):
    """OMI_PINECONE_ENABLED=false with PINECONE_API_KEY set: the account wipe still purges every
    pre-flip vector, passing bypass_kill_switch=True to each purge helper (exercised for real in
    tests/unit/test_pinecone_exit_vector_db_gate.py)."""
    monkeypatch.setenv('OMI_PINECONE_ENABLED', 'false')
    vdb = account_deletion.vector_db
    monkeypatch.setattr(vdb, 'pinecone_configured', MagicMock(return_value=True))
    monkeypatch.setattr(vdb, 'ensure_account_purge_index', MagicMock(return_value=object()))
    monkeypatch.setattr(vdb, 'delete_all_user_vector_copies', MagicMock())
    monkeypatch.setattr(account_deletion, 'get_conversation_ids', MagicMock(return_value=['c1']))
    monkeypatch.setattr(account_deletion, '_historical_memory_ids', MagicMock(return_value=['m1']))
    monkeypatch.setattr(account_deletion, 'get_action_item_ids', MagicMock(return_value=['a1']))
    monkeypatch.setattr(account_deletion, 'get_screen_activity_ids', MagicMock(return_value=['s1']))
    monkeypatch.setattr(account_deletion, 'delete_conversation_vectors_batch', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_transcript_chunk_vectors_batch', MagicMock(return_value=1))
    monkeypatch.setattr(account_deletion, 'delete_memory_vectors_batch', MagicMock(return_value=1))
    monkeypatch.setattr(account_deletion, 'delete_action_item_vectors_batch', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_screen_activity_vectors', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_all_conversation_recordings', MagicMock(return_value=0))
    monkeypatch.setattr(account_deletion, 'purge_canonical_derived_user_data', MagicMock(return_value={}))

    result = account_deletion.purge_derived_user_data('uid1', before_storage_page=MagicMock())

    assert [f for f in result['required_failures'] if 'vector' in f['operation']] == []
    assert result['vectors_deleted'] == 5
    account_deletion.delete_conversation_vectors_batch.assert_called_once_with('uid1', ['c1'], bypass_kill_switch=True)
    account_deletion.delete_transcript_chunk_vectors_batch.assert_called_once_with(
        'uid1', ['c1'], raise_on_failure=True, bypass_kill_switch=True
    )
    account_deletion.delete_memory_vectors_batch.assert_called_once_with('uid1', ['m1'], bypass_kill_switch=True)
    account_deletion.delete_action_item_vectors_batch.assert_called_once_with('uid1', ['a1'], bypass_kill_switch=True)
    account_deletion.delete_screen_activity_vectors.assert_called_once_with('uid1', ['s1'], bypass_kill_switch=True)
    vdb.delete_all_user_vector_copies.assert_called_once_with('uid1', bypass_kill_switch=True)


def test_purge_derived_user_data_fails_required_vectors_when_index_missing(monkeypatch):
    monkeypatch.setattr(account_deletion.vector_db, 'ensure_account_purge_index', MagicMock(return_value=None))
    monkeypatch.setattr(account_deletion, 'get_conversation_ids', MagicMock(return_value=['c1']))
    monkeypatch.setattr(account_deletion, '_historical_memory_ids', MagicMock(return_value=['m1']))
    monkeypatch.setattr(account_deletion, 'get_action_item_ids', MagicMock(return_value=['a1']))
    monkeypatch.setattr(account_deletion, 'get_screen_activity_ids', MagicMock(return_value=['s1']))
    monkeypatch.setattr(account_deletion, 'delete_conversation_vectors_batch', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_transcript_chunk_vectors_batch', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_memory_vectors_batch', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_action_item_vectors_batch', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_screen_activity_vectors', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_all_conversation_recordings', MagicMock())
    monkeypatch.setattr(account_deletion, 'purge_canonical_derived_user_data', MagicMock())

    result = account_deletion.purge_derived_user_data('uid1', before_storage_page=MagicMock())

    assert [failure['operation'] for failure in result['required_failures']] == [
        'conversation_vectors',
        'transcript_chunk_vectors',
        'memory_vectors',
        'action_item_vectors',
        'screen_activity_vectors',
    ]
    account_deletion.delete_conversation_vectors_batch.assert_not_called()
    account_deletion.delete_transcript_chunk_vectors_batch.assert_not_called()
    account_deletion.delete_memory_vectors_batch.assert_not_called()
    account_deletion.delete_action_item_vectors_batch.assert_not_called()
    account_deletion.delete_screen_activity_vectors.assert_not_called()


def test_background_wipe_user_data_does_not_complete_when_required_derived_purge_fails(monkeypatch):
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_user_caller_ids', MagicMock())
    monkeypatch.setattr(
        account_deletion,
        'purge_derived_user_data',
        MagicMock(return_value={'required_failures': [{'operation': 'memory_vectors', 'error': 'down'}]}),
    )
    monkeypatch.setattr(account_deletion.users_db, 'delete_user_data', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_completed', MagicMock())

    account_deletion.background_wipe_user_data('uid1')

    account_deletion.users_db.delete_user_data.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')
    account_deletion.users_db.mark_user_deletion_wipe_completed.assert_not_called()


def test_background_wipe_user_data_does_not_complete_when_firestore_wipe_returns_error(monkeypatch):
    """A normal structured wipe failure is terminally unsafe, not success."""
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_user_caller_ids', MagicMock())
    monkeypatch.setattr(
        account_deletion,
        'purge_derived_user_data',
        MagicMock(return_value={'required_failures': [], 'best_effort_failures': []}),
    )
    monkeypatch.setattr(
        account_deletion.users_db,
        'delete_user_data',
        MagicMock(return_value={'status': 'error', 'message': 'root user document missing'}),
    )
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_completed', MagicMock())

    assert account_deletion.background_wipe_user_data('uid1') is False

    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')
    account_deletion.users_db.mark_user_deletion_wipe_completed.assert_not_called()


def test_background_wipe_emits_bounded_completion_telemetry(monkeypatch):
    emit = MagicMock()
    monotonic = MagicMock(side_effect=[100.0, 102.3456])
    monkeypatch.setattr(account_deletion.time, 'monotonic', monotonic)
    monkeypatch.setattr(account_deletion, 'emit_posthog_event', emit)
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_user_caller_ids', MagicMock())
    monkeypatch.setattr(
        account_deletion,
        'purge_derived_user_data',
        MagicMock(
            return_value={
                'required_failures': [],
                'best_effort_failures': [],
                'vectors_deleted': 7,
                'recordings_deleted': 2,
            }
        ),
    )
    monkeypatch.setattr(account_deletion.users_db, 'delete_user_data', MagicMock(return_value={'status': 'ok'}))
    monkeypatch.setattr(account_deletion, 'purge_user_conversation_index', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_completed', MagicMock())

    assert account_deletion.background_wipe_user_data('uid1') is True

    emit.assert_called_once_with(
        'omi-service:account-deletion',
        'Account Deletion Wipe Completed',
        {
            'duration_seconds': 2.346,
            'vectors_deleted': 7,
            'recordings_deleted': 2,
            'required_failure_count': 0,
            'best_effort_failure_count': 0,
            'failed_operations': [],
            '$process_person_profile': False,
        },
    )
    props = emit.call_args.args[2]
    assert 'uid' not in props
    assert 'uid1' not in str(props)
    assert emit.call_args.args[0] != 'uid1'


def test_deletion_telemetry_never_uses_deleted_uid_as_distinct_id(monkeypatch):
    """Account-deletion completion must not re-identify the wiped Firebase UID in PostHog."""
    emit = MagicMock()
    monkeypatch.setattr(account_deletion, 'emit_posthog_event', emit)
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_user_caller_ids', MagicMock())
    monkeypatch.setattr(
        account_deletion,
        'purge_derived_user_data',
        MagicMock(return_value={'required_failures': [], 'best_effort_failures': []}),
    )
    monkeypatch.setattr(account_deletion.users_db, 'delete_user_data', MagicMock(return_value={'status': 'ok'}))
    monkeypatch.setattr(account_deletion, 'purge_user_conversation_index', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_completed', MagicMock())

    deleted_uid = 'firebase-user-to-wipe'
    assert account_deletion.background_wipe_user_data(deleted_uid) is True

    distinct_id, event, properties = emit.call_args.args
    assert distinct_id == 'omi-service:account-deletion'
    assert distinct_id != deleted_uid
    assert event == 'Account Deletion Wipe Completed'
    assert properties.get('$process_person_profile') is False
    assert deleted_uid not in str(properties)
    assert 'uid' not in properties
    assert 'user_id' not in properties


def test_background_wipe_emits_failed_operations_and_attempt_context(monkeypatch):
    emit = MagicMock()
    monkeypatch.setattr(account_deletion, 'emit_posthog_event', emit)
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_user_caller_ids', MagicMock())
    monkeypatch.setattr(
        account_deletion,
        'purge_derived_user_data',
        MagicMock(
            return_value={
                'required_failures': [{'operation': 'memory_vectors', 'error': 'secret provider body'}],
                'best_effort_failures': [],
                'vectors_deleted': 0,
                'recordings_deleted': 0,
            }
        ),
    )
    monkeypatch.setattr(account_deletion.users_db, 'delete_user_data', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())

    assert account_deletion.background_wipe_user_data('uid1', retry_count=2, terminal=True) is False

    emit.assert_called_once_with(
        'omi-service:account-deletion',
        'Account Deletion Wipe Failed',
        {
            'failed_operations': ['memory_vectors'],
            'retry_count': 2,
            'terminal': True,
            '$process_person_profile': False,
        },
    )
    assert 'secret provider body' not in str(emit.call_args)
    assert emit.call_args.args[0] != 'uid1'
    assert 'uid1' not in str(emit.call_args.args[2])


def test_reconcile_pending_deletion_wipes_re_enqueues(monkeypatch):
    pending = [
        {'uid': 'uid1', 'wipe_status': 'pending', 'wipe_job_id': 'job-1'},
        {'uid': 'uid2', 'wipe_status': 'failed', 'wipe_job_id': 'job-2'},
    ]
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', lambda uid: uid)
    enqueued = []
    monkeypatch.setattr(account_deletion, 'enqueue_account_deletion_wipe', lambda job_id: enqueued.append(job_id))
    monkeypatch.setattr(
        account_deletion,
        'submit_with_context',
        lambda *args, **kwargs: pytest.fail('reconciliation re-dispatches; the OIDC handler executes'),
    )

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 2, 'skipped': 0}
    assert enqueued == ['job-1', 'job-2']


def test_reconcile_emits_failure_when_stale_running_wipe_is_reclaimed(monkeypatch):
    pending = [{'uid': 'uid1', 'wipe_status': 'running', 'wipe_job_id': 'job-1'}]
    emit = MagicMock()
    monkeypatch.setattr(account_deletion, 'emit_posthog_event', emit)
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', lambda uid: uid)
    monkeypatch.setattr(account_deletion, 'submit_with_context', MagicMock())

    assert account_deletion.reconcile_pending_deletion_wipes() == {'requeued': 1, 'skipped': 0}

    emit.assert_called_once_with(
        'omi-service:account-deletion',
        'Account Deletion Wipe Failed',
        {
            'failed_operations': ['stale_running_wipe'],
            'retry_count': 0,
            'terminal': False,
            '$process_person_profile': False,
        },
    )
    assert emit.call_args.args[0] != 'uid1'


def test_reconcile_pending_deletion_wipes_enqueues_cloud_tasks(monkeypatch):
    pending = [{'uid': 'uid1', 'wipe_status': 'failed', 'wipe_job_id': 'job-1'}]
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', lambda uid: uid)
    monkeypatch.setattr(account_deletion, 'is_account_deletion_dispatch_enabled', MagicMock(return_value=True))
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_account_deletion_wipe', enqueue)
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 1, 'skipped': 0}
    enqueue.assert_called_once_with('job-1')
    submit.assert_not_called()


def test_reconcile_pending_deletion_wipes_backfills_missing_job_id(monkeypatch):
    pending = [{'uid': 'uid1', 'wipe_status': 'pending'}]
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', lambda uid: uid)
    ensure = MagicMock(return_value='job-recovered')
    monkeypatch.setattr(account_deletion.users_db, 'ensure_deletion_wipe_job_id', ensure)
    monkeypatch.setattr(account_deletion, 'is_account_deletion_dispatch_enabled', MagicMock(return_value=True))
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_account_deletion_wipe', enqueue)
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 1, 'skipped': 0}
    ensure.assert_called_once_with('uid1')
    enqueue.assert_called_once_with('job-recovered')
    submit.assert_not_called()


def test_reconcile_pending_deletion_wipes_marks_failed_when_job_id_recovery_fails(monkeypatch):
    pending = [{'uid': 'uid1', 'wipe_status': 'pending'}]
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', lambda uid: uid)
    monkeypatch.setattr(
        account_deletion.users_db,
        'ensure_deletion_wipe_job_id',
        MagicMock(side_effect=Exception('job id backfill down')),
    )
    monkeypatch.setattr(account_deletion, 'is_account_deletion_dispatch_enabled', MagicMock(return_value=True))
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())
    enqueue = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_account_deletion_wipe', enqueue)
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 0, 'skipped': 1}
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')
    enqueue.assert_not_called()
    submit.assert_not_called()


def test_reconcile_pending_deletion_wipes_skips_cloud_enqueue_failure(monkeypatch):
    pending = [{'uid': 'uid1', 'wipe_status': 'failed', 'wipe_job_id': 'job-1'}]
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', lambda uid: uid)
    monkeypatch.setattr(account_deletion, 'is_account_deletion_dispatch_enabled', MagicMock(return_value=True))
    monkeypatch.setattr(
        account_deletion, 'enqueue_account_deletion_wipe', MagicMock(side_effect=Exception('tasks down'))
    )
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 0, 'skipped': 1}
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')
    submit.assert_not_called()


def test_reconcile_pending_deletion_wipes_skips_already_claimed(monkeypatch):
    """Wipes already claimed by another worker are skipped (no double-enqueue)."""
    pending = [
        {'uid': 'uid1', 'wipe_status': 'pending', 'wipe_job_id': 'job-1'},
        {'uid': 'uid2', 'wipe_status': 'failed', 'wipe_job_id': 'job-2'},
    ]
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    # uid1 claimable, uid2 already claimed by another worker.
    monkeypatch.setattr(
        account_deletion.users_db,
        'claim_deletion_wipe',
        lambda uid: uid if uid == 'uid1' else None,
    )
    enqueued = []
    monkeypatch.setattr(account_deletion, 'enqueue_account_deletion_wipe', lambda job_id: enqueued.append(job_id))

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 1, 'skipped': 1}
    assert enqueued == ['job-1']


def test_reconcile_pending_deletion_wipes_skips_claim_exception(monkeypatch):
    """Claim exceptions are logged and skipped, not propagated."""
    pending = [{'uid': 'uid1', 'wipe_status': 'pending'}]
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    monkeypatch.setattr(
        account_deletion.users_db,
        'claim_deletion_wipe',
        MagicMock(side_effect=Exception('txn conflict')),
    )
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 0, 'skipped': 1}
    submit.assert_not_called()


def test_reconcile_pending_deletion_wipes_skips_missing_uid(monkeypatch):
    pending = [{'uid': 'uid1', 'wipe_job_id': 'job-1'}, {'wipe_status': 'pending'}]  # second record has no uid
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', lambda uid: uid)
    enqueued = []
    monkeypatch.setattr(account_deletion, 'enqueue_account_deletion_wipe', lambda job_id: enqueued.append(job_id))

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 1, 'skipped': 1}
    assert enqueued == ['job-1']


def test_reconcile_pending_deletion_wipes_handles_query_error(monkeypatch):
    monkeypatch.setattr(
        account_deletion.users_db,
        'get_pending_deletion_wipes',
        MagicMock(side_effect=Exception('firestore down')),
    )
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 0, 'skipped': 0, 'error': 1}
    submit.assert_not_called()


def test_reconcile_recovers_deleting_auth_when_user_gone(monkeypatch):
    """Stale 'deleting_auth' record with Firebase user deleted → recovered."""
    pending = [{'uid': 'uid1', 'wipe_status': 'deleting_auth', 'wipe_job_id': 'job-1'}]
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', lambda uid: uid)
    monkeypatch.setattr(account_deletion.auth, 'get_user', MagicMock(side_effect=Exception('USER_NOT_FOUND')))
    enqueued = []
    monkeypatch.setattr(
        account_deletion,
        'enqueue_account_deletion_wipe',
        lambda job_id: enqueued.append(job_id),
    )

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 1, 'skipped': 0}
    assert enqueued == ['job-1']


def test_reconcile_recovers_deleting_auth_when_user_exists(monkeypatch):
    """Legacy durable intent is recovered even while Firebase auth still exists."""
    pending = [{'uid': 'uid1', 'wipe_status': 'deleting_auth', 'wipe_job_id': 'job-1'}]
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    # get_user succeeds → user exists
    monkeypatch.setattr(account_deletion.auth, 'get_user', MagicMock(return_value=object()))
    claim = MagicMock(return_value='uid1')
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', claim)
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_account_deletion_wipe', submit)

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 1, 'skipped': 0}
    claim.assert_called_once_with('uid1')
    submit.assert_called_once_with('job-1')


def test_reconcile_does_not_query_auth_for_legacy_durable_intent(monkeypatch):
    """Recovery authority is the marker, not an indeterminate Auth lookup."""
    pending = [{'uid': 'uid1', 'wipe_status': 'deleting_auth', 'wipe_job_id': 'job-1'}]
    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', lambda limit=100: pending)
    # Indeterminate error — not USER_NOT_FOUND
    monkeypatch.setattr(account_deletion.auth, 'get_user', MagicMock(side_effect=Exception('internal error')))
    claim = MagicMock(return_value='uid1')
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', claim)
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'enqueue_account_deletion_wipe', submit)

    result = account_deletion.reconcile_pending_deletion_wipes()

    assert result == {'requeued': 1, 'skipped': 0}
    claim.assert_called_once_with('uid1')
    submit.assert_called_once_with('job-1')
    account_deletion.auth.get_user.assert_not_called()


def test_worker_heartbeats_at_major_operation_boundaries(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    calls = []
    monkeypatch.setattr(
        account_deletion.users_db, 'heartbeat_user_deletion_wipe', lambda uid: calls.append('heartbeat')
    )
    for name, operation in (
        ('_cancel_subscription_for_account_deletion', 'billing'),
        ('delete_agent_vm_for_account', 'agent_vm'),
        ('delete_account_credentials', 'credentials'),
        ('purge_derived_user_data', 'derived'),
    ):
        monkeypatch.setattr(
            account_deletion, name, lambda uid, operation=operation, **_kw: calls.append(operation) or {}
        )
    monkeypatch.setattr(account_deletion.auth, 'delete_account', lambda uid: calls.append('auth'))
    monkeypatch.setattr(
        account_deletion.users_db, 'delete_user_data', lambda uid, **_kw: calls.append('firestore') or {'status': 'ok'}
    )
    assert account_deletion.background_wipe_user_data('uid1') is True
    for operation in ('billing', 'agent_vm', 'credentials', 'auth', 'derived', 'firestore'):
        assert calls[calls.index(operation) - 1] == 'heartbeat'
    # Lake purge, Play billing records and Firestore each heartbeat.
    assert calls[calls.index('derived') + 1 : calls.index('firestore')] == ['heartbeat'] * 3
    account_deletion.users_db.mark_user_deletion_auth_deleted.assert_called_once_with('uid1')


@pytest.mark.parametrize('cancel_handler', [False, True])
def test_lease_renews_until_worker_finishes_even_after_http_cancellation(monkeypatch, cancel_handler):
    import asyncio

    async def scenario():
        started = asyncio.Event()
        finish = asyncio.Event()
        renewed = asyncio.Event()
        worker_finished = asyncio.Event()
        renewals = []

        async def run_blocking(_executor, fn, *args):
            if fn is account_deletion.background_wipe_user_data:
                started.set()
                await finish.wait()
                worker_finished.set()
                return True
            if fn is account_deletion.renew_job_run_lock:
                renewals.append(args)
                if len(renewals) >= 2:
                    renewed.set()
                return True
            if fn is account_deletion.users_db.heartbeat_user_deletion_wipe:
                return None
            raise AssertionError(fn)

        tasks = []

        def start_task(coro, name):
            task = asyncio.create_task(coro, name=name)
            tasks.append(task)
            return task

        monkeypatch.setattr(account_deletion, 'run_blocking', run_blocking)
        monkeypatch.setattr(account_deletion, 'start_background_task', start_task)
        monkeypatch.setattr(account_deletion, '_DELETION_HEARTBEAT_INTERVAL_SECONDS', 0.001)
        handler = asyncio.create_task(account_deletion.run_deletion_wipe_with_lease('uid1', 0, False, 'token'))
        await started.wait()
        if cancel_handler:
            handler.cancel()
            with pytest.raises(asyncio.CancelledError):
                await handler
        await asyncio.wait_for(renewed.wait(), timeout=1)
        assert not worker_finished.is_set()
        finish.set()
        if not cancel_handler:
            assert await handler is True
        await asyncio.gather(*tasks)
        assert worker_finished.is_set()
        assert all(args == ('account-deletion:uid1', 'token') for args in renewals)
        count = len(renewals)
        await asyncio.sleep(0.005)
        assert len(renewals) == count

    asyncio.run(scenario())


def test_worker_stops_at_boundary_after_run_lock_is_lost(monkeypatch):
    from threading import Event

    _stub_wipe_steps_after_billing(monkeypatch)
    lost = Event()
    monkeypatch.setattr(account_deletion, '_cancel_subscription_for_account_deletion', lambda uid: lost.set())
    agent_vm = MagicMock()
    monkeypatch.setattr(account_deletion, 'delete_agent_vm_for_account', agent_vm)
    assert account_deletion.background_wipe_user_data('uid1', lease_lost=lost) is False
    agent_vm.assert_not_called()
    account_deletion.auth.delete_account.assert_not_called()


def _wipe_with_one_storage_page(monkeypatch, *, renew=lambda *_: True):
    """Run a real derived purge whose storage sweep asks for one page; returns the outcome and what was erased."""
    derived = account_deletion.purge_derived_user_data
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(account_deletion, 'purge_derived_user_data', derived)
    erased = []

    def sweep(_uid, *, before_page):
        before_page()
        erased.append('storage')

    monkeypatch.setattr(account_deletion, 'delete_all_user_storage_objects', sweep)
    monkeypatch.setattr(
        account_deletion.account_redis_keys, 'delete_account_keys', lambda *_a, **_kw: erased.append('redis')
    )
    monkeypatch.setattr(account_deletion, 'get_conversation_ids', MagicMock(return_value=[]))
    monkeypatch.setattr(
        account_deletion, 'purge_canonical_derived_user_data', lambda *_a, **_kw: erased.append('canonical') or {}
    )
    monkeypatch.setattr(account_deletion, 'renew_job_run_lock', renew)
    monkeypatch.setattr(account_deletion, 'require_committed_erase', MagicMock())
    monkeypatch.setattr(account_deletion, 'OperationalStorageHoldBlocked', type('Blocked', (RuntimeError,), {}))
    return account_deletion.background_wipe_user_data('uid1', erase_claim=('job-1', 'token')), erased


@pytest.mark.parametrize('refusal', ['assert_account_deletion_permitted', 'assert_destructive_gate_still_ours'])
def test_a_refusal_between_storage_pages_ends_the_whole_wipe(monkeypatch, refusal):
    """A hold placed, or a gate taken over, while files are being deleted: nothing after that page is erased."""
    monkeypatch.setattr(account_deletion, 'assert_destructive_gate_still_ours', MagicMock())
    monkeypatch.setattr(account_deletion, refusal, MagicMock(side_effect=RuntimeError('refused')))

    outcome, erased = _wipe_with_one_storage_page(monkeypatch)

    assert outcome is False and erased == []
    account_deletion.users_db.delete_user_data.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_completed.assert_not_called()
    account_deletion.finish_destructive_operation.assert_called_once()
    assert account_deletion.finish_destructive_operation.call_args.kwargs['outcome'] == 'failed'
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')


def test_a_storage_page_without_the_run_lock_leaves_the_wipe_to_its_new_owner(monkeypatch):
    monkeypatch.setattr(account_deletion, 'assert_destructive_gate_still_ours', MagicMock())
    renewals = iter([True])  # The claim is ours when the wipe starts and somebody else's at the first page.

    outcome, erased = _wipe_with_one_storage_page(monkeypatch, renew=lambda *_: next(renewals, False))

    assert outcome is False and erased == []
    account_deletion.finish_destructive_operation.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_not_called()
    account_deletion.users_db.delete_user_data.assert_not_called()


def test_a_storage_page_that_may_continue_lets_the_wipe_finish(monkeypatch):
    permitted = account_deletion.assert_account_deletion_permitted
    steps = []

    def step(name):
        return lambda *_args, **_kwargs: steps.append(name) or True

    monkeypatch.setattr(account_deletion.users_db, 'heartbeat_user_deletion_wipe', step('heartbeat'))
    monkeypatch.setattr(account_deletion, 'assert_destructive_gate_still_ours', step('gate'))

    outcome, erased = _wipe_with_one_storage_page(monkeypatch, renew=step('renew'))

    assert outcome is True and erased == ['storage', 'redis', 'canonical']
    assert permitted.mock_calls == [call('uid1')] * 2  # the storage page, and after the chat files
    page = steps.index('gate')
    assert steps[page - 2 : page] == ['renew', 'heartbeat']


def test_account_wipe_requires_all_retained_vector_copies_to_be_removed(monkeypatch):
    purge = MagicMock(side_effect=RuntimeError('retained partition still contains data'))
    monkeypatch.setattr(account_deletion.vector_db, 'delete_all_user_vector_copies', purge)

    result = account_deletion.purge_derived_user_data('uid1', before_storage_page=MagicMock())

    purge.assert_called_once_with('uid1', bypass_kill_switch=True)
    assert any(failure['operation'] == 'all_vector_copies' for failure in result['required_failures'])
    assert result['best_effort_failures'] == []


@pytest.mark.parametrize(
    ('step', 'kind'),
    [
        (MagicMock(return_value=2), 'best_effort_failures'),
        (MagicMock(side_effect=RuntimeError('list not kept')), 'required_failures'),
    ],
)
def test_chat_files_left_at_the_provider_do_not_stop_the_wipe_once_listed(monkeypatch, step, kind):
    monkeypatch.setattr(account_deletion, 'delete_all_chat_files', step)

    result = account_deletion.purge_derived_user_data('uid1', before_storage_page=MagicMock())

    step.assert_called_once()
    for name in ('required_failures', 'best_effort_failures'):
        listed = any(failure['operation'] == 'chat_provider_files' for failure in result[name])
        assert listed is (name == kind)


@pytest.mark.parametrize('step', [lambda uid, *, keep_claim: keep_claim(), lambda uid, *, keep_claim: 0])
def test_a_claim_lost_by_the_end_of_the_chat_files_ends_the_wipe(monkeypatch, step):
    monkeypatch.setattr(account_deletion, 'delete_all_user_storage_objects', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_all_chat_files', step)

    with pytest.raises(RuntimeError, match='claim lost'):
        account_deletion.purge_derived_user_data(
            'uid1', before_storage_page=MagicMock(side_effect=RuntimeError('claim lost'))
        )


@pytest.mark.parametrize('routing_mode', ['off', 'new_owners'])
def test_required_cell_purge_failure_retries_before_firestore(monkeypatch, routing_mode):
    monkeypatch.setenv('DIRECTORY_ROUTING_MODE', routing_mode)
    monkeypatch.setenv('DIRECTORY_PG_DSN', 'synthetic-configured-directory')
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(account_deletion, 'purge_owner_planes', MagicMock(side_effect=RuntimeError('directory down')))
    monkeypatch.setattr(account_deletion.users_db, 'delete_user_data', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_completed', MagicMock())
    assert account_deletion.background_wipe_user_data('uid1') is False
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')
    account_deletion.users_db.delete_user_data.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_completed.assert_not_called()


def test_off_wipe_never_enters_cell_step(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setenv('DIRECTORY_ROUTING_MODE', 'off')
    events = []
    monkeypatch.setattr(
        account_deletion.users_db, 'heartbeat_user_deletion_wipe', lambda uid: events.append('heartbeat')
    )
    monkeypatch.setattr(account_deletion, 'purge_derived_user_data', lambda uid, **_kw: events.append('derived') or {})
    monkeypatch.setattr(
        account_deletion.users_db, 'delete_user_data', lambda uid, **_kw: events.append('firestore') or {'status': 'ok'}
    )
    purge = MagicMock(side_effect=AssertionError('off-mode cell wipe'))
    monkeypatch.setattr(account_deletion, 'purge_owner_planes', purge)
    assert account_deletion.background_wipe_user_data('uid1') is True
    purge.assert_not_called()
    # Lake purge, Play billing records and Firestore each heartbeat; the unconfigured cell is skipped.
    assert events[events.index('derived') + 1 : events.index('firestore')] == ['heartbeat'] * 3


@pytest.mark.parametrize('routing_mode', ['off', 'new_owners'])
def test_configured_purge_precedes_firestore_in_every_mode(monkeypatch, routing_mode):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setenv('DIRECTORY_ROUTING_MODE', routing_mode)
    monkeypatch.setenv('DIRECTORY_PG_HOST', 'synthetic-binding')
    events = []
    monkeypatch.setattr(account_deletion, 'purge_owner_planes', lambda uid: events.append('cell'))
    monkeypatch.setattr(
        account_deletion.users_db, 'delete_user_data', lambda uid, **_kw: events.append('firestore') or {'status': 'ok'}
    )
    assert account_deletion.background_wipe_user_data('uid1') is True
    assert events == ['cell', 'firestore']


@pytest.mark.parametrize('step', ['purge_owner_lake_content', 'destroy_owner_lake_keys'])
def test_required_lake_step_failure_retries(monkeypatch, step):
    from utils.other.object_lake import LakeFetchError

    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setattr(account_deletion, step, MagicMock(side_effect=LakeFetchError('lake down')))
    assert account_deletion.background_wipe_user_data('uid1') is False
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')
    account_deletion.users_db.mark_user_deletion_wipe_completed.assert_not_called()
    if step == 'purge_owner_lake_content':
        account_deletion.users_db.delete_user_data.assert_not_called()
        account_deletion.destroy_owner_lake_keys.assert_not_called()


@pytest.mark.parametrize('setting', [None, 'false'])
def test_flag_off_admission_keeps_legacy_steps_without_a_setting_read(monkeypatch, setting):
    monkeypatch.setenv('K_SERVICE', 'backend')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    if setting is None:
        monkeypatch.delenv('GO_QUEUE_ERASE_REQUIRED', raising=False)
    else:
        monkeypatch.setenv('GO_QUEUE_ERASE_REQUIRED', setting)
    failed_setting_store = MagicMock(side_effect=RuntimeError('Firestore setting unavailable'))
    monkeypatch.setattr(account_deletion.go_erase_db, 'account_deletion_firestore_client', failed_setting_store)
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_intent', MagicMock(return_value=_new_wipe_intent())
    )
    order = MagicMock()
    monkeypatch.setattr(account_deletion, '_cancel_subscription_for_account_deletion', order.billing)
    monkeypatch.setattr(account_deletion.firebase_auth, 'revoke_refresh_tokens', order.revoke)
    monkeypatch.setattr(account_deletion, 'delete_account_credentials', order.credentials)
    monkeypatch.setattr(account_deletion, 'enqueue_deletion_wipe', order.enqueue)

    assert account_deletion.start_account_deletion('uid1')['status'] == 'ok'

    assert [(call[0], call.args) for call in order.mock_calls] == [
        ('billing', ('uid1',)),
        ('revoke', ('uid1',)),
        ('credentials', ('uid1',)),
        ('enqueue', ('uid1', 'job-1')),
    ]
    failed_setting_store.assert_not_called()


@pytest.mark.parametrize('grace', [False, True])
def test_protected_admission_retains_credentials_during_workerd_outage(monkeypatch, grace):
    from services.users.go_queue_erase import EraseUnavailable

    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setenv('GO_QUEUE_ERASE_REQUIRED', 'true')
    monkeypatch.setenv('ACCOUNT_DELETION_GRACE_ENABLED', 'true' if grace else 'false')
    monkeypatch.setattr(
        account_deletion.users_db, 'mark_user_deletion_wipe_intent', MagicMock(return_value=_new_wipe_intent())
    )
    monkeypatch.setattr(
        account_deletion.deletion_grace_db,
        'mark_user_deletion_grace_intent',
        lambda uid, due: {
            **_new_wipe_intent(),
            'mode': 'created',
            'wipe_status': 'pending_deletion',
            'wipe_due_at': due,
        },
    )
    monkeypatch.setattr(
        account_deletion.deletion_grace_db, 'mark_user_deletion_grace_actions_complete', MagicMock(return_value=True)
    )
    marker = {'wipe_job_id': 'job-1', 'wipe_status': 'pending_deletion'} if grace else None
    monkeypatch.setattr(account_deletion.deletion_marker_db, 'read_account_deletion_marker', lambda _: marker)
    monkeypatch.setattr(account_deletion.deletion_marker_db, 'account_deletion_firestore_client', lambda: object())
    monkeypatch.setattr(account_deletion, 'enqueue_deletion_wipe', MagicMock())
    monkeypatch.setattr(account_deletion, 'renew_job_run_lock', MagicMock(return_value=True))
    monkeypatch.setattr(account_deletion, 'assert_destructive_gate_still_ours', MagicMock())
    monkeypatch.setattr(account_deletion, 'mark_remote_erasure', MagicMock())
    credentials = MagicMock()
    monkeypatch.setattr(account_deletion, 'delete_account_credentials', credentials)
    barrier = MagicMock(side_effect=EraseUnavailable('workerd unavailable'))
    monkeypatch.setattr(account_deletion, 'require_committed_erase', barrier)

    result = account_deletion.start_account_deletion('uid1', grace=grace)

    assert result['pending_deletion'] is grace
    account_deletion.firebase_auth.revoke_refresh_tokens.assert_called_once_with('uid1')
    credentials.assert_not_called()
    barrier.assert_not_called()

    # For grace admission this represents the later, due wipe.
    assert not account_deletion.background_wipe_user_data('uid1', erase_claim=('job-1', 'token'))
    barrier.assert_called_once()
    credentials.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_completed.assert_not_called()


@pytest.mark.parametrize(
    ('workerd_down', 'already_armed'),
    [(False, False), (True, False), (True, True)],
)
def test_go_queue_erase_gates_data_wipe_after_billing(monkeypatch, workerd_down, already_armed):
    _stub_wipe_steps_after_billing(monkeypatch)
    seen = []
    monkeypatch.setenv('GO_QUEUE_ERASE_REQUIRED', 'false' if already_armed else 'true')
    if already_armed:
        monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', lambda *args, **kwargs: True)
    monkeypatch.setattr(account_deletion, 'renew_job_run_lock', lambda _key, _token, *_ttl: True)
    monkeypatch.setattr(account_deletion, 'assert_destructive_gate_still_ours', MagicMock())
    mark_remote = MagicMock()
    monkeypatch.setattr(account_deletion, 'mark_remote_erasure', mark_remote)
    monkeypatch.setattr(account_deletion.deletion_marker_db, 'account_deletion_firestore_client', lambda: object())
    monkeypatch.setattr(
        account_deletion, '_cancel_subscription_for_account_deletion', lambda uid: seen.append('billing')
    )
    monkeypatch.setattr(account_deletion, 'delete_agent_vm_for_account', lambda uid: seen.append('agent_vm'))

    def barrier(uid, job_id, token, owns_claim, remote_inflight):
        assert (uid, job_id, token) == ('uid1', 'opaque-job-id', 'current-token')
        owns_claim()
        seen.append('erase')
        if workerd_down:
            remote_inflight(True)
            raise RuntimeError('unknown remote outcome')

    monkeypatch.setattr(account_deletion, 'require_committed_erase', barrier)
    result = account_deletion.background_wipe_user_data('uid1', erase_claim=('opaque-job-id', 'current-token'))
    assert result is (not workerd_down)
    assert seen == (['billing', 'erase'] if workerd_down else ['billing', 'erase', 'agent_vm'])
    if workerd_down:
        assert mark_remote.call_args is not None
        assert mark_remote.call_args.kwargs['inflight'] is True
        account_deletion.finish_destructive_operation.assert_not_called()
        account_deletion.auth.delete_account.assert_not_called()
        account_deletion.users_db.delete_user_data.assert_not_called()
        account_deletion.users_db.mark_user_deletion_wipe_completed.assert_not_called()


def test_unarmed_flag_off_task_records_lake_failure_for_retry(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setenv('GO_QUEUE_ERASE_REQUIRED', 'false')
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock(return_value=False))
    renew = MagicMock(side_effect=RuntimeError('unexpected synchronous renewal'))
    monkeypatch.setattr(account_deletion, 'renew_job_run_lock', renew)
    require_erase = MagicMock()
    monkeypatch.setattr(account_deletion, 'require_committed_erase', require_erase)
    monkeypatch.setattr(
        account_deletion, 'destroy_owner_lake_keys', MagicMock(side_effect=RuntimeError('final lake purge failed'))
    )
    assert not account_deletion.background_wipe_user_data('uid1')

    renew.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_running.assert_called_once_with('uid1')
    require_erase.assert_not_called()
    account_deletion.destroy_owner_lake_keys.assert_called_once_with('uid1')
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')
    account_deletion.users_db.mark_user_deletion_wipe_completed.assert_not_called()


def test_required_go_erase_refuses_inline_dispatch_and_execution(monkeypatch):
    monkeypatch.setenv('GO_QUEUE_ERASE_REQUIRED', 'true')
    monkeypatch.setattr(account_deletion, 'is_account_deletion_dispatch_enabled', lambda: False)
    submit = MagicMock()
    monkeypatch.setattr(account_deletion, 'submit_with_context', submit)

    with pytest.raises(RuntimeError, match='requires Cloud Tasks'):
        account_deletion.enqueue_deletion_wipe('uid1', 'opaque-job-id')
    with pytest.raises(RuntimeError, match='requires an authenticated wipe task'):
        account_deletion.background_wipe_user_data('uid1')

    submit.assert_not_called()
    account_deletion.acquire_destructive_operation.assert_not_called()


def test_billing_failure_does_not_arm_the_go_queue_barrier(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setenv('GO_QUEUE_ERASE_REQUIRED', 'true')
    monkeypatch.setattr(account_deletion, 'renew_job_run_lock', lambda _key, _token, *_ttl: True)
    monkeypatch.setattr(
        account_deletion,
        '_cancel_subscription_for_account_deletion',
        MagicMock(side_effect=account_deletion.DeletionBillingError(None, RuntimeError('billing unavailable'))),
    )
    require = MagicMock()
    monkeypatch.setattr(account_deletion, 'require_committed_erase', require)
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_billing_failed', MagicMock(return_value=True))
    assert account_deletion.background_wipe_user_data('uid1', erase_claim=('opaque-job-id', 'current-token')) is False
    require.assert_not_called()
    account_deletion.users_db.mark_user_deletion_billing_failed.assert_called_once()


def test_delayed_inline_wipe_stops_when_existing_heartbeat_finds_an_armed_marker(monkeypatch):
    _stub_wipe_steps_after_billing(monkeypatch)
    monkeypatch.setenv('GO_QUEUE_ERASE_REQUIRED', 'false')
    monkeypatch.setattr(account_deletion, 'is_account_deletion_dispatch_enabled', lambda: False)
    monkeypatch.setattr(account_deletion, 'assert_inline_account_deletion_permitted', lambda: None)
    tasks = []
    monkeypatch.setattr(account_deletion, 'submit_with_context', lambda _executor, fn, uid: tasks.append((fn, uid)))
    account_deletion.enqueue_deletion_wipe('uid1', 'job')
    monkeypatch.setattr(account_deletion.users_db, 'heartbeat_user_deletion_wipe', lambda _uid: False)

    fn, uid = tasks.pop()
    assert fn(uid) is False
    account_deletion.auth.delete_account.assert_not_called()
    account_deletion.users_db.delete_user_data.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_not_called()
    account_deletion.finish_destructive_operation.assert_not_called()


def test_a_wipe_failing_at_the_play_records_step_names_it_in_failure_telemetry(monkeypatch):
    """The Play-records step is never hidden behind best-effort failures the derived purge recorded earlier."""
    emit = MagicMock()
    monkeypatch.setattr(account_deletion, 'emit_posthog_event', emit)
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_running', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'get_existing_user_subscription', MagicMock(return_value=None))
    monkeypatch.setattr(account_deletion.auth, 'delete_account', MagicMock())
    monkeypatch.setattr(account_deletion, 'delete_user_caller_ids', MagicMock())
    monkeypatch.setattr(
        account_deletion,
        'purge_derived_user_data',
        MagicMock(
            return_value={
                'required_failures': [],
                'best_effort_failures': [{'operation': 'speech_profile_audio', 'error': 'x'}],
            }
        ),
    )

    def refuse(uid, since):
        raise account_deletion.play_publisher.PlayCancelPending(None, 'a' * 64)

    monkeypatch.setattr(account_deletion.play_publisher, 'purge_account_records', refuse)
    monkeypatch.setattr(account_deletion.users_db, 'delete_user_data', MagicMock(return_value={'status': 'ok'}))
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_failed', MagicMock())
    monkeypatch.setattr(account_deletion.users_db, 'mark_user_deletion_wipe_completed', MagicMock())

    assert account_deletion.background_wipe_user_data('uid1') is False

    account_deletion.users_db.delete_user_data.assert_not_called()
    account_deletion.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')
    distinct_id, event, props = emit.call_args.args
    assert event == 'Account Deletion Wipe Failed'
    assert props['failed_operations'] == ['speech_profile_audio', 'play_billing_records']
    assert 'uid1' not in str(props)
