"""Regression tests for GET /v1/dev/user/memories/{memory_id}.

Covers the direct single-memory read: the validated memory shape is returned,
the existing memory-read authorization/policy gates the route, missing or
malformed records fail closed with 404 (never a 500), and the literal
/memories/vector/search route still matches before the {memory_id} route.
"""

import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

BACKEND_DIR = Path(__file__).resolve().parents[2]


class _AutoMockModule(ModuleType):
    def __getattr__(self, name):
        if name.startswith('__') and name.endswith('__'):
            raise AttributeError(name)
        mock = MagicMock()
        setattr(self, name, mock)
        return mock


def _ensure_package_path(name: str, path: Path) -> ModuleType:
    module = sys.modules.get(name)
    if module is None or not hasattr(module, "__path__"):
        module = ModuleType(name)
        sys.modules[name] = module

    module.__path__ = [str(path)]

    if "." in name:
        parent_name, attr_name = name.rsplit(".", 1)
        parent = sys.modules.get(parent_name)
        if parent is not None:
            setattr(parent, attr_name, module)

    return module


def _drop_stale_module(name: str, expected_file: Path) -> None:
    module = sys.modules.get(name)
    if module is None:
        return

    module_file = getattr(module, "__file__", None)
    try:
        module_path = Path(module_file).resolve() if module_file else None
    except TypeError:
        module_path = None

    if module_path == expected_file.resolve():
        return

    sys.modules.pop(name, None)

    if "." in name:
        parent_name, attr_name = name.rsplit(".", 1)
        parent = sys.modules.get(parent_name)
        if parent is not None and getattr(parent, attr_name, None) is module:
            delattr(parent, attr_name)


_stubs = [
    'ulid',
    'google_crc32c',
    'pinecone',
    'typesense',
    'opuslib',
    'pydub',
    'pusher',
    'modal',
    'database._client',
    'database.redis_db',
    'database.conversations',
    'database.memories',
    'database.action_items',
    'database.folders',
    'database.users',
    'database.user_usage',
    'database.vector_db',
    'database.chat',
    'database.apps',
    'database.goals',
    'database.notifications',
    'database.mem_db',
    'database.mcp_api_key',
    'database.daily_summaries',
    'database.fair_use',
    'database.auth',
    'database.knowledge_graph',
    'database.dev_api_key',
    'firebase_admin',
    'firebase_admin.messaging',
    'firebase_admin.auth',
    'firebase_admin.credentials',
    'firebase_admin.firestore',
    'google',
    'google.cloud',
    'google.cloud.exceptions',
    'google.cloud.firestore',
    'google.cloud.firestore_v1',
    'google.cloud.storage',
    'utils.other.storage',
    'utils.stt.pre_recorded',
    'utils.stt.vad',
    'utils.fair_use',
    'utils.subscription',
    'utils.conversations.process_conversation',
    'utils.conversations.location',
    'utils.notifications',
    'utils.apps',
    'utils.llm.memories',
    'utils.llm.chat',
    'utils.llm.knowledge_graph',
]


def _install_stubs(monkeypatch):
    # Sanctioned Tier-2 seam (backend/docs/test_isolation.md): stubs are installed
    # per-test via monkeypatch and auto-restored at teardown. Nothing here runs at
    # module scope, so the module-scope sys.modules gate stays clean.
    for _mod_name in _stubs:
        if _mod_name not in sys.modules:
            monkeypatch.setitem(sys.modules, _mod_name, _AutoMockModule(_mod_name))

    monkeypatch.setattr(sys.modules['database._client'], 'document_id_from_seed', MagicMock(return_value='memory-id'))
    monkeypatch.setattr(sys.modules['database.vector_db'], 'upsert_memory_vectors_batch', MagicMock())
    monkeypatch.setattr(
        sys.modules['firebase_admin.auth'], 'InvalidIdTokenError', type('InvalidIdTokenError', (Exception,), {})
    )
    monkeypatch.setattr(sys.modules['utils.apps'], 'update_personas_async', MagicMock())

    # utils.other.endpoints must expose real callables (used in route signatures); provide stand-ins
    # without replacing an existing stub that another test may inspect later.
    _endpoints = sys.modules.get('utils.other.endpoints')
    if _endpoints is None:
        _endpoints = ModuleType('utils.other.endpoints')
        monkeypatch.setitem(sys.modules, 'utils.other.endpoints', _endpoints)
    if not hasattr(_endpoints, 'get_current_user_uid'):
        monkeypatch.setattr(_endpoints, 'get_current_user_uid', _fake_get_current_user_uid, raising=False)
    if not hasattr(_endpoints, 'with_rate_limit'):
        monkeypatch.setattr(_endpoints, 'with_rate_limit', _fake_with_rate_limit, raising=False)
    if not hasattr(_endpoints, 'with_rate_limit_context'):
        monkeypatch.setattr(_endpoints, 'with_rate_limit_context', _fake_with_rate_limit, raising=False)
    if not hasattr(_endpoints, 'check_api_key_rate_limit'):
        monkeypatch.setattr(_endpoints, 'check_api_key_rate_limit', MagicMock(), raising=False)
    if not hasattr(_endpoints, 'get_user'):
        monkeypatch.setattr(_endpoints, 'get_user', MagicMock(), raising=False)


def _fake_get_current_user_uid():  # pragma: no cover - dependency stand-in
    return 'uid1'


def _fake_with_rate_limit(dependency, _policy):  # pragma: no cover - returns wrapped dependency
    return dependency


@pytest.fixture(autouse=True)
def _router_under_test(monkeypatch):
    # Stubs must be present before the router is imported (they prevent google
    # init), so the stub-dependent imports happen here, after _install_stubs.
    # The router module stays cached across tests in this file's process; each
    # test re-binds the same module object and re-installs fresh stubs.
    _install_stubs(monkeypatch)
    _ensure_package_path("models", BACKEND_DIR / "models")
    _ensure_package_path("routers", BACKEND_DIR / "routers")
    _ensure_package_path("utils", BACKEND_DIR / "utils")
    _ensure_package_path("utils.conversations", BACKEND_DIR / "utils" / "conversations")
    _drop_stale_module("models.conversation", BACKEND_DIR / "models" / "conversation.py")
    _drop_stale_module("models.conversation_enums", BACKEND_DIR / "models" / "conversation_enums.py")
    _drop_stale_module("models.dev_api_key", BACKEND_DIR / "models" / "dev_api_key.py")
    _drop_stale_module("models.folder", BACKEND_DIR / "models" / "folder.py")
    _drop_stale_module("models.geolocation", BACKEND_DIR / "models" / "geolocation.py")
    _drop_stale_module("models.memories", BACKEND_DIR / "models" / "memories.py")
    _drop_stale_module("models.transcript_segment", BACKEND_DIR / "models" / "transcript_segment.py")
    _drop_stale_module("routers.developer", BACKEND_DIR / "routers" / "developer.py")
    _drop_stale_module("utils.conversations.render", BACKEND_DIR / "utils" / "conversations" / "render.py")

    import routers.developer as developer_module
    from dependencies import get_developer_memory_default_memory_read_context
    from models.memories import MemoryCategory  # real model; stubs prevent google init
    from routers.developer import router as developer_router
    from utils.memory.default_read_rollout import MemoryReadDecision
    from utils.memory.product_authorization import ProductAuthorizationDecision

    globals()["developer_module"] = developer_module
    globals()["developer_router"] = developer_router
    globals()["get_developer_memory_default_memory_read_context"] = get_developer_memory_default_memory_read_context
    globals()["ProductAuthorizationDecision"] = ProductAuthorizationDecision
    globals()["MemoryReadDecision"] = MemoryReadDecision
    globals()["_VALID_CATEGORY"] = next(iter(MemoryCategory)).value
    yield


def _valid_memory(mid):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return {
        'id': mid,
        'content': 'a memory',
        'category': _VALID_CATEGORY,
        'visibility': 'private',
        'tags': [],
        'created_at': now,
        'updated_at': now,
        'manually_added': False,
        'scoring': None,
        'reviewed': False,
        'user_review': None,
        'edited': False,
    }


def _grant(allowed, status_code=200, reason='universal_memory'):
    auth_context = developer_module.ProductAuthorizationContext(
        uid='uid1', consumer='developer_api', surface='developer_api', app_id='test-app', key_id='test-key'
    )
    return auth_context, ProductAuthorizationDecision(
        allowed=allowed,
        context=auth_context,
        db_client=None,
        read_decision=MemoryReadDecision.USE_MEMORY,
        reason=reason,
        observability={'enabled': allowed},
        status_code=status_code,
    )


def _build(fetch_result=None, fetch_error=None, grant_allowed=True, monkeypatch=None, service_cls=None):
    from fastapi import HTTPException  # noqa: E402

    auth_context, decision = _grant(grant_allowed, status_code=200 if grant_allowed else 403)
    developer_module.authorize_memory_external_default_memory_read = MagicMock(return_value=decision)
    fetch_mock = MagicMock()
    if fetch_error is not None:
        fetch_mock.side_effect = fetch_error
    else:
        model_obj = MagicMock()
        model_obj.model_dump.return_value = fetch_result
        fetch_mock.return_value = model_obj
    svc = MagicMock()
    svc.fetch = fetch_mock
    monkeypatch.setattr(developer_module, 'MemoryService', service_cls or MagicMock(return_value=svc))
    app = FastAPI()
    app.include_router(developer_router)
    app.dependency_overrides[get_developer_memory_default_memory_read_context] = lambda: auth_context
    return TestClient(app, raise_server_exceptions=False), fetch_mock


def test_get_by_id_returns_validated_memory(monkeypatch):
    client, fetch_mock = _build(fetch_result=_valid_memory('m1'), monkeypatch=monkeypatch)
    resp = client.get('/v1/dev/user/memories/m1')
    assert resp.status_code == 200
    body = resp.json()
    assert body['id'] == 'm1'
    assert body['content'] == 'a memory'
    assert body['visibility'] == 'private'
    assert fetch_mock.call_args.args[0] == 'uid1'
    assert fetch_mock.call_args.args[1] == 'm1'
    assert fetch_mock.call_args.kwargs.get('enforce_default_list_visibility') is True


def test_get_by_id_missing_returns_404(monkeypatch):
    from fastapi import HTTPException  # noqa: E402

    client, _ = _build(fetch_error=HTTPException(status_code=404, detail='Memory not found'), monkeypatch=monkeypatch)
    resp = client.get('/v1/dev/user/memories/does-not-exist')
    assert resp.status_code == 404


def test_get_by_id_malformed_record_returns_404_not_500(monkeypatch):
    # A record that cannot be represented in the current validated shape must
    # fail closed like the list endpoint's malformed-record hardening — 404,
    # never a 500 from response validation.
    bad = _valid_memory('bad1')
    del bad['id']
    client, _ = _build(fetch_result=bad, monkeypatch=monkeypatch)
    resp = client.get('/v1/dev/user/memories/bad1')
    assert resp.status_code == 404


def test_get_by_id_denied_grant_fails_closed_before_read(monkeypatch):
    client, fetch_mock = _build(fetch_result=_valid_memory('m1'), grant_allowed=False, monkeypatch=monkeypatch)
    resp = client.get('/v1/dev/user/memories/m1')
    assert resp.status_code == 403
    fetch_mock.assert_not_called()


def test_vector_search_route_still_matches_before_get_by_id():  # FastAPI matches routes in registration order: literal
    # /memories/vector/search and /memories/search (searchMemories) must stay
    # ahead of GET /memories/{memory_id} or they would be swallowed by the id parameter.
    routes = list(developer_router.routes)

    def _is_get(route, path):
        return getattr(route, 'path', None) == path and 'GET' in getattr(route, 'methods', set())

    vector_search = [r for r in routes if _is_get(r, '/v1/dev/user/memories/vector/search')]
    text_search = [r for r in routes if _is_get(r, '/v1/dev/user/memories/search')]
    get_by_id = [r for r in routes if _is_get(r, '/v1/dev/user/memories/{memory_id}')]
    assert len(vector_search) == 1, 'expected exactly one GET /memories/vector/search route'
    assert len(text_search) == 1, 'expected exactly one GET /memories/search route'
    assert getattr(text_search[0], 'operation_id', None) == 'searchMemories'
    assert len(get_by_id) == 1, 'expected exactly one GET /memories/{memory_id} route'
    assert routes.index(vector_search[0]) < routes.index(get_by_id[0])
    assert routes.index(text_search[0]) < routes.index(get_by_id[0])


def test_get_memory_operation_id_is_unique():
    # OpenAPI operation_ids must be unique across the developer router.
    from collections import Counter  # noqa: E402

    op_ids = [r.operation_id for r in developer_router.routes if getattr(r, 'operation_id', None)]
    dupes = [op for op, count in Counter(op_ids).items() if count > 1]
    assert dupes == []
    assert 'getMemory' in op_ids

@pytest.mark.parametrize(
    'case,overrides',
    [
        ('archived', {'tier': 'archive'}),
        ('rejected_by_user', {'promotion': {'user_review': False}}),
        ('hidden_status', {'status': 'hidden'}),
        ('hidden_promotion', {'promotion': {'hidden': True}}),
        ('restricted_sensitivity', {'sensitivity_labels': ['credential']}),
    ],
)
def test_get_by_id_hides_non_default_visible_memories_as_404(monkeypatch, case, overrides):
    """Archived, user-rejected, hidden, and restricted memories must return 404."""
    from datetime import datetime, timezone  # noqa: E402
    from fastapi import HTTPException  # noqa: E402
    from models.product_memory import (  # noqa: E402
        MemoryAccessPolicy,
        MemoryItem,
        MemoryItemStatus,
        MemoryLayer,
        ProcessingState,
        SourceState,
    )
    from utils.memory.canonical_memory_adapter import _canonical_scan_item_visible  # noqa: E402

    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    item_kwargs = dict(
        memory_id=f'm-{case}',
        uid='uid1',
        content='test memory content',
        category='core',
        tier=MemoryLayer.long_term,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        source_state=SourceState.active,
        visibility='private',
        captured_at=now,
        created_at=now,
        updated_at=now,
        promotion={},
        sensitivity_labels=[],
        version=1,
        user_asserted=True,
        ledger_commit_id='commit-1',
        ledger_sequence=1,
    )
    item_kwargs.update(overrides)
    item = MemoryItem(**item_kwargs)
    assert not _canonical_scan_item_visible(
        item,
        policy=MemoryAccessPolicy.for_omi_chat(archive_capability=False),
        now=now,
        include_pending_processing=True,
        include_archive=False,
        device_scope='all',
        client_device_id=None,
    ), f'{case} memory should be excluded by default list visibility'

    client, _ = _build(
        fetch_error=HTTPException(status_code=404, detail='Memory not found'),
        monkeypatch=monkeypatch,
    )
    resp = client.get(f'/v1/dev/user/memories/m-{case}')
    assert resp.status_code == 404

@pytest.mark.parametrize(
    'case,overrides,expect_404',
    [
        ('visible_default', {}, False),
        ('archived', {'tier': 'archive'}, True),
        ('rejected_by_user', {'promotion': {'user_review': False}}, True),
        ('hidden_status', {'status': 'hidden'}, True),
        ('hidden_promotion', {'promotion': {'hidden': True}}, True),
        ('restricted_sensitivity', {'sensitivity_labels': ['credential']}, True),
    ],
)
def test_memory_service_fetch_enforce_default_list_visibility_real_item(monkeypatch, case, overrides, expect_404):
    """Exercise MemoryService.fetch(enforce_default_list_visibility=True) on real canonical MemoryItem rows."""
    from fastapi import HTTPException  # noqa: E402
    from models.product_memory import (  # noqa: E402
        MemoryItem,
        MemoryItemStatus,
        MemoryLayer,
        ProcessingState,
        SourceState,
    )
    import utils.memory.memory_service as memory_service_module  # noqa: E402

    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    item_kwargs = dict(
        memory_id=f'm-fetch-{case}',
        uid='uid1',
        content='test memory content',
        category='core',
        tier=MemoryLayer.long_term,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        source_state=SourceState.active,
        visibility='private',
        captured_at=now,
        created_at=now,
        updated_at=now,
        promotion={},
        sensitivity_labels=[],
        version=1,
        user_asserted=True,
        ledger_commit_id='commit-1',
        ledger_sequence=1,
    )
    item_kwargs.update(overrides)
    item = MemoryItem(**item_kwargs)

    monkeypatch.setattr(memory_service_module, 'read_canonical_memory_item', lambda *a, **kw: item)
    monkeypatch.setattr(memory_service_module, 'visible_records', lambda uid, rows, **kw: rows)

    service = memory_service_module.MemoryService(db_client=MagicMock())
    if expect_404:
        with pytest.raises(HTTPException) as exc_info:
            service.fetch('uid1', item.memory_id, enforce_default_list_visibility=True)
        assert exc_info.value.status_code == 404
    else:
        result = service.fetch('uid1', item.memory_id, enforce_default_list_visibility=True)
        assert result.id == item.memory_id
        assert result.content == 'test memory content'
