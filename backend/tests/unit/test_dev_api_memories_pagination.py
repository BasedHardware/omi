"""Regression tests for universal GET /v1/dev/user/memories resilience.

MemoryService owns canonical plus historical reads.  These tests keep the HTTP
compatibility boundary honest: malformed historical rows are discarded before
the route, tolerated legacy optionals retain their released defaults, and the
route passes only bounded pagination to the universal service.
"""

import os
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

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
    'google.cloud.firestore',
    'google.cloud.firestore_v1',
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
for _mod_name in _stubs:
    if _mod_name not in sys.modules:
        sys.modules[_mod_name] = _AutoMockModule(_mod_name)

sys.modules['database._client'].document_id_from_seed = MagicMock(return_value='memory-id')
sys.modules['database.vector_db'].upsert_memory_vectors_batch = MagicMock()
sys.modules['firebase_admin.auth'].InvalidIdTokenError = type('InvalidIdTokenError', (Exception,), {})
sys.modules['utils.apps'].update_personas_async = MagicMock()

# utils.other.endpoints must expose real callables (used in route signatures); provide stand-ins
# without replacing an existing stub that another test may inspect later.
_endpoints = sys.modules.get('utils.other.endpoints')
if _endpoints is None:
    _endpoints = ModuleType('utils.other.endpoints')
    sys.modules['utils.other.endpoints'] = _endpoints


def _fake_get_current_user_uid():  # pragma: no cover - dependency stand-in
    return 'uid1'


def _fake_with_rate_limit(dependency, _policy):  # pragma: no cover - returns wrapped dependency
    return dependency


if not hasattr(_endpoints, 'get_current_user_uid'):
    _endpoints.get_current_user_uid = _fake_get_current_user_uid
if not hasattr(_endpoints, 'with_rate_limit'):
    _endpoints.with_rate_limit = _fake_with_rate_limit
if not hasattr(_endpoints, 'with_rate_limit_context'):
    setattr(_endpoints, 'with_rate_limit_context', _fake_with_rate_limit)
if not hasattr(_endpoints, 'check_api_key_rate_limit'):
    _endpoints.check_api_key_rate_limit = MagicMock()
if not hasattr(_endpoints, 'get_user'):
    _endpoints.get_user = MagicMock()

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

from datetime import datetime, timezone  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402
from models.memories import MemoryCategory  # noqa: E402  (real model; stubs prevent google init)

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from routers.developer import router as developer_router  # noqa: E402
import routers.developer as developer_module  # noqa: E402
from dependencies import get_developer_memory_default_memory_read_context  # noqa: E402
from utils.memory.product_authorization import ProductAuthorizationDecision  # noqa: E402
from utils.memory.default_read_rollout import MemoryReadDecision  # noqa: E402
from utils.memory.category_reads import read_category_window  # noqa: E402
from utils.other.list_budget import (  # noqa: E402
    REQUEST_STARTED_MONOTONIC_STATE_KEY,
    ListReadBudget,
    ListReadBudgetExhausted,
    list_read_budget_for_request,
)

_VALID_CATEGORY = next(iter(MemoryCategory)).value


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


def _missing_id_memory(mid):
    # Malformed record missing the required identity field.
    m = _valid_memory(mid)
    del m['id']
    return m


def _legacy_memory(mid):
    # Legacy record with missing/invalid optional fields that should be coerced.
    m = _valid_memory(mid)
    m['category'] = 'old-category'
    m['visibility'] = None
    m['tags'] = None
    m['created_at'] = 'not-a-date'
    m['updated_at'] = {'bad': 'date'}
    m['manually_added'] = ''
    m['reviewed'] = None
    m['user_review'] = 'yes'
    del m['edited']
    return m


class _ServiceMemory:
    """Minimal MemoryService row that leaves compatibility normalization to the route."""

    def __init__(self, raw):
        self._raw = raw
        self.category = raw.get('category')

    def model_dump(self, **_kwargs):
        return dict(self._raw)


def _build(page, monkeypatch):
    auth_context = developer_module.ProductAuthorizationContext(
        uid='uid1', consumer='developer_api', surface='developer_api', app_id='test-app', key_id='test-key'
    )
    developer_module.authorize_memory_external_default_memory_read = MagicMock(
        return_value=ProductAuthorizationDecision(
            allowed=True,
            context=auth_context,
            db_client=None,
            read_decision=MemoryReadDecision.USE_MEMORY,
            reason='universal_memory',
            observability={'enabled': True},
            status_code=200,
        )
    )
    memory_service = MagicMock()
    memory_service._read_window.return_value = [_ServiceMemory(raw) for raw in page]

    def read(uid, *, category_filter=None, reuse_compatibility_reads=False, **kwargs):
        if category_filter is None:
            return memory_service._read_window(uid, **kwargs)
        return read_category_window(
            memory_service._read_window, uid, category_filter=category_filter, max_window=5000, **kwargs
        )

    memory_service.read.side_effect = read
    monkeypatch.setattr(developer_module, 'MemoryService', MagicMock(return_value=memory_service))
    app = FastAPI()
    app.include_router(developer_router)
    app.dependency_overrides[get_developer_memory_default_memory_read_context] = lambda: auth_context
    return TestClient(app, raise_server_exceptions=False), memory_service


def test_invalid_record_is_skipped_not_500(monkeypatch):
    page = [_valid_memory('good1'), _missing_id_memory('bad1'), _valid_memory('good2')]
    client, _ = _build(page, monkeypatch)
    resp = client.get('/v1/dev/user/memories')
    assert resp.status_code == 200
    assert [m['id'] for m in resp.json()] == ['good1', 'good2']


def test_legacy_optional_fields_are_defaulted_not_500(monkeypatch):
    page = [_legacy_memory('legacy1')]
    client, _ = _build(page, monkeypatch)
    resp = client.get('/v1/dev/user/memories')
    assert resp.status_code == 200
    [memory] = resp.json()
    assert memory['id'] == 'legacy1'
    assert memory['category'] == 'interesting'
    assert memory['visibility'] == 'private'
    assert memory['tags'] == []
    assert memory['created_at'] is None
    assert memory['updated_at'] is None
    assert memory['manually_added'] is False
    assert memory['reviewed'] is False
    assert memory['user_review'] is True
    assert memory['edited'] is False


def test_all_valid_records_returned(monkeypatch):
    page = [_valid_memory('a'), _valid_memory('b')]
    client, _ = _build(page, monkeypatch)
    resp = client.get('/v1/dev/user/memories')
    assert resp.status_code == 200
    assert len(resp.json()) == 2


def test_pagination_is_clamped_before_firestore(monkeypatch):
    # Clamp before MemoryService so neither canonical nor historical storage
    # can receive an unbounded or negative page request. The extra row is a
    # bounded lookahead used to report whether the additive page contract has
    # another result.
    client, memory_service = _build([], monkeypatch)
    assert client.get('/v1/dev/user/memories?limit=99999&offset=-1').status_code == 200
    assert client.get('/v1/dev/user/memories?limit=0&offset=5').status_code == 200
    assert memory_service.read.call_args_list[0].args == ('uid1',)
    first_kwargs = dict(memory_service.read.call_args_list[0].kwargs)
    second_kwargs = dict(memory_service.read.call_args_list[1].kwargs)
    assert isinstance(first_kwargs.pop('budget'), ListReadBudget)
    assert isinstance(second_kwargs.pop('budget'), ListReadBudget)
    assert first_kwargs.pop('reuse_compatibility_reads') is True
    assert second_kwargs.pop('reuse_compatibility_reads') is True
    assert first_kwargs == {
        'limit': 1001,
        'offset': 0,
        'include_pending_processing': True,
    }
    assert second_kwargs == {'limit': 2, 'offset': 5, 'include_pending_processing': True}


def test_unfiltered_read_attaches_the_request_budget(monkeypatch):
    client, memory_service = _build([_valid_memory('m1')], monkeypatch)

    resp = client.get('/v1/dev/user/memories?limit=50')

    assert resp.status_code == 200
    budget = memory_service.read.call_args.kwargs['budget']
    assert isinstance(budget, ListReadBudget)
    assert budget.route == 'developer-memories'
    assert 'x-omi-list-truncated' not in resp.headers


def test_deadline_exhaustion_returns_empty_prefix_with_truncation_header(monkeypatch):
    budget = ListReadBudget(deadline_monotonic=-1.0, route='developer-memories', clock=lambda: 0.0)

    def read(*args, **kwargs):
        kwargs['budget'].check()

    client, memory_service = _build([_valid_memory('m1')], monkeypatch)
    memory_service.read.side_effect = read
    monkeypatch.setattr(developer_module, 'list_read_budget_for_request', lambda *a, **k: budget)

    resp = client.get('/v1/dev/user/memories')

    assert resp.status_code == 200
    assert resp.json() == []
    assert resp.headers['x-omi-list-truncated'] == 'true'


@pytest.mark.parametrize('query', ['', f'?categories={_VALID_CATEGORY}'])
def test_unverified_first_window_is_retryable(monkeypatch, query):
    client, service = _build([], monkeypatch)
    service._read_window.side_effect = developer_module.ConversationMarkersUnavailable('private provider detail')
    resp = client.get('/v1/dev/user/memories' + query)
    assert resp.status_code == 503
    assert resp.headers['retry-after'] == '1'
    assert resp.json() == {'detail': 'Memories temporarily unavailable'}


@pytest.mark.parametrize('adaptive', [True, False])
def test_category_marker_failure_keeps_only_verified_matches(monkeypatch, adaptive):
    monkeypatch.setenv('OMI_DEV_MEMORY_ADAPTIVE_CATEGORY_SCAN_ENABLED', str(adaptive))
    client, service = _build([], monkeypatch)

    def read(uid, *, limit, offset, **kwargs):
        if offset:
            raise developer_module.ConversationMarkersUnavailable()
        return [
            _ServiceMemory({**_valid_memory(str(i)), 'category': _VALID_CATEGORY if i < 2 else 'other'})
            for i in range(limit)
        ]

    service._read_window.side_effect = read
    resp = client.get(f'/v1/dev/user/memories?categories={_VALID_CATEGORY}&limit=2&offset=1')
    assert resp.status_code == 200
    assert [row['id'] for row in resp.json()] == ['1']
    assert resp.headers['x-omi-list-truncated'] == 'true'
    assert resp.headers['x-omi-has-more'] == 'true'
    assert resp.headers['x-omi-next-offset'] == '2'


@pytest.mark.parametrize('exhaust_via', ['read', 'check'])
def test_category_scan_stops_on_exhaustion_and_keeps_matched_prefix(monkeypatch, exhaust_via):
    category = _VALID_CATEGORY
    batch = [_valid_memory(f'm{i}') for i in range(500)]
    for index, raw in enumerate(batch):
        raw['category'] = category if index < 5 else 'other-category'
    calls = []

    def read(uid, *, limit, offset, include_pending_processing, budget):
        calls.append(offset)
        if exhaust_via == 'read' and len(calls) > 1:
            raise ListReadBudgetExhausted('documents')
        result = [_ServiceMemory(raw) for raw in batch[:limit]]
        if exhaust_via == 'check':
            budget.mark_exhausted('documents')
        return result

    client, memory_service = _build([], monkeypatch)
    memory_service._read_window.side_effect = read

    resp = client.get(f'/v1/dev/user/memories?categories={category}&limit=10')

    assert resp.status_code == 200
    assert [m['id'] for m in resp.json()] == [f'm{i}' for i in range(5)]
    assert resp.headers['x-omi-list-truncated'] == 'true'
    assert calls == ([0, 25] if exhaust_via == 'read' else [0])


def test_category_reads_share_one_budget_and_consume_allowance(monkeypatch):
    category = _VALID_CATEGORY
    first = [_valid_memory(f'm{i}') for i in range(500)]
    for index, raw in enumerate(first):
        raw['category'] = category if index < 5 else 'other-category'
    tail = _valid_memory('x1')
    tail['category'] = category
    seen = []

    def read(uid, *, limit, offset, include_pending_processing, budget):
        seen.append((id(budget), budget.remaining_documents))
        batch = first[:limit] if offset == 0 else [tail]
        budget.charge(len(batch))
        return [_ServiceMemory(raw) for raw in batch]

    client, memory_service = _build([], monkeypatch)
    memory_service._read_window.side_effect = read

    resp = client.get(f'/v1/dev/user/memories?categories={category}&limit=10')

    assert resp.status_code == 200
    assert [m['id'] for m in resp.json()] == [f'm{i}' for i in range(5)] + ['x1']
    assert len(seen) == 2
    assert seen[0][0] == seen[1][0]
    assert seen[1][1] < seen[0][1]
    assert 'x-omi-list-truncated' not in resp.headers


def test_category_scan_cap_marks_truncation_when_page_unsatisfied(monkeypatch):
    category = _VALID_CATEGORY
    batch = [_valid_memory(f'm{i}') for i in range(500)]
    for raw in batch:
        raw['category'] = 'other-category'
    calls = []

    def read(uid, *, limit, offset, include_pending_processing, budget):
        calls.append(offset)
        return [_ServiceMemory(raw) for raw in batch[:limit]]

    client, memory_service = _build([], monkeypatch)
    memory_service._read_window.side_effect = read

    resp = client.get(f'/v1/dev/user/memories?categories={category}&limit=10')

    assert resp.status_code == 200
    assert resp.json() == []
    assert resp.headers['x-omi-list-truncated'] == 'true'
    assert calls[:4] == [0, 25, 75, 175]
    assert calls[-1] == 4775
    assert len(calls) == 14


def test_request_budget_deadline_starts_from_middleware_stamp():
    request = SimpleNamespace(state=SimpleNamespace(**{REQUEST_STARTED_MONOTONIC_STATE_KEY: 100.0}))
    budget = list_read_budget_for_request(request, route='developer-memories', seconds=30.0, clock=lambda: 120.0)
    assert budget.remaining_seconds == 10.0


def test_service_503_is_not_converted_into_truncation(monkeypatch):
    def read(*args, **kwargs):
        raise HTTPException(status_code=503, detail='Canonical memory unavailable')

    client, memory_service = _build([], monkeypatch)
    memory_service._read_window.side_effect = read

    resp = client.get('/v1/dev/user/memories')

    assert resp.status_code == 503
    assert 'x-omi-list-truncated' not in resp.headers


def test_grant_denial_is_unchanged(monkeypatch):
    auth_context = developer_module.ProductAuthorizationContext(
        uid='uid1', consumer='developer_api', surface='developer_api', app_id='test-app', key_id='test-key'
    )
    monkeypatch.setattr(
        developer_module,
        'authorize_memory_external_default_memory_read',
        MagicMock(
            return_value=ProductAuthorizationDecision(
                allowed=False,
                context=auth_context,
                db_client=None,
                read_decision=MemoryReadDecision.USE_MEMORY,
                reason='key_revoked',
                observability={'enabled': True},
                status_code=403,
            )
        ),
    )
    app = FastAPI()
    app.include_router(developer_router)
    app.dependency_overrides[get_developer_memory_default_memory_read_context] = lambda: auth_context
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.get('/v1/dev/user/memories')

    assert resp.status_code == 403
    assert 'x-omi-list-truncated' not in resp.headers


@pytest.mark.parametrize('enabled', [True, False])
def test_tail_read_exhaustion_keeps_existing_page_continuation(monkeypatch, enabled):
    monkeypatch.setenv('OMI_DEV_MEMORY_REUSE_READ_WINDOWS_ENABLED', 'true' if enabled else 'false')
    client, memory_service = _build([], monkeypatch)

    def read(uid, **kwargs):
        assert kwargs.get('reuse_compatibility_reads', False) is enabled
        kwargs['budget'].mark_exhausted('documents')
        return [_ServiceMemory(_valid_memory('legacy-visible'))]

    memory_service.read.side_effect = read
    resp = client.get('/v1/dev/user/memories?limit=10&offset=2')
    assert resp.status_code == 200
    assert [row['id'] for row in resp.json()] == ['legacy-visible']
    assert resp.headers['x-omi-list-truncated'] == 'true'
    assert resp.headers['x-omi-has-more'] == 'true'
    assert resp.headers['x-omi-next-offset'] == '3'
