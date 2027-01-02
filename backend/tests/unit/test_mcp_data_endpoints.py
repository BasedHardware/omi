"""Unit tests for the new MCP data endpoints/tools: action items, goals, chat,
people, screen activity, and daily summaries.

Tests both the REST handlers (routers/mcp.py) and the MCP tool dispatch
(routers/mcp_sse.py) with mocked database calls, following the heavy-dep
stubbing pattern in test_mcp_search_memories.py.
"""

from datetime import datetime, timezone
import asyncio
import json
from unittest.mock import AsyncMock, patch, MagicMock
import os
import sys
from types import ModuleType, SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

pytestmark = pytest.mark.usefixtures('nothing_deleted')

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))


class _AutoMockModule(ModuleType):
    def __getattr__(self, name):
        if name.startswith('__') and name.endswith('__'):
            raise AttributeError(name)
        mock = MagicMock()
        setattr(self, name, mock)
        return mock


def _ensure_package_path(name, path):
    module = sys.modules.get(name)
    if not isinstance(module, ModuleType):
        module = ModuleType(name)
        sys.modules[name] = module
    module.__path__ = [path]
    if '.' in name:
        parent_name, child_name = name.rsplit('.', 1)
        parent = sys.modules.setdefault(parent_name, ModuleType(parent_name))
        setattr(parent, child_name, module)
    return module


def _drop_stale_module(module_name, expected_file):
    module = sys.modules.get(module_name)
    if module is None:
        return
    module_file = getattr(module, '__file__', None)
    if isinstance(module_file, str) and os.path.abspath(module_file) == expected_file:
        return
    sys.modules.pop(module_name, None)
    parent_name, child_name = module_name.rsplit('.', 1)
    parent = sys.modules.get(parent_name)
    if isinstance(parent, ModuleType) and getattr(parent, child_name, None) is module:
        delattr(parent, child_name)


_ensure_package_path('utils', os.path.join(_BACKEND_DIR, 'utils'))
_ensure_package_path('utils.retrieval', os.path.join(_BACKEND_DIR, 'utils', 'retrieval'))
_ensure_package_path('models', os.path.join(_BACKEND_DIR, 'models'))
_drop_stale_module(
    'utils.retrieval.hybrid',
    os.path.join(_BACKEND_DIR, 'utils', 'retrieval', 'hybrid.py'),
)
_drop_stale_module('models.memories', os.path.join(_BACKEND_DIR, 'models', 'memories.py'))
_drop_stale_module('models.conversation_enums', os.path.join(_BACKEND_DIR, 'models', 'conversation_enums.py'))
_drop_stale_module('models.mcp_api_key', os.path.join(_BACKEND_DIR, 'models', 'mcp_api_key.py'))

_stubs = [
    'database._client',
    'database.redis_db',
    'database.conversations',
    'database.mcp_conversation_pages',
    'database.memories',
    'database.action_items',
    'database.action_item_sync',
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
    'database.mcp_oauth',
    'database.daily_summaries',
    'database.screen_activity',
    'database.x_posts',
    'database.fair_use',
    'database.auth',
    'database.dev_api_key',
    'firebase_admin',
    'firebase_admin.messaging',
    'firebase_admin.auth',
    'google.cloud.firestore',
    'google.cloud.firestore_v1',
    'google.cloud.firestore_v1.FieldFilter',
    'google',
    'google.cloud',
    # mcp_sse imports FailedPrecondition from google.api_core.exceptions; the
    # bare 'google' AutoMock is not a package unless __path__ is set below.
    'google.api_core',
    'google.api_core.exceptions',
    'pinecone',
    'typesense',
    'opuslib',
    'pydub',
    'pusher',
    'modal',
    'utils.other.storage',
    'utils.other.endpoints',
    'utils.stt.pre_recorded',
    'utils.stt.vad',
    'utils.fair_use',
    'utils.subscription',
    'utils.conversations.process_conversation',
    'utils.conversations.render',
    'utils.notifications',
    'utils.apps',
    'utils.llm.memories',
    'utils.llm.chat',
    'utils.log_sanitizer',
    'utils.executors',
    'dependencies',
]
for mod_name in _stubs:
    if mod_name not in sys.modules:
        sys.modules[mod_name] = _AutoMockModule(mod_name)

# Make stubbed google.* packages importable as packages (submodule imports).
for _pkg_name in ('google', 'google.cloud', 'google.api_core'):
    _pkg = sys.modules.get(_pkg_name)
    if isinstance(_pkg, ModuleType) and not hasattr(_pkg, '__path__'):
        _pkg.__path__ = []  # type: ignore[attr-defined]

if not isinstance(getattr(sys.modules['database._client'], '__file__', None), str):
    sys.modules['database._client'].document_id_from_seed = lambda seed: 'id-' + str(abs(hash(seed)) % (10**12))
sys.modules['dependencies'].get_uid_from_mcp_api_key = MagicMock(return_value='user-1')
sys.modules['dependencies'].get_current_user_id = MagicMock(return_value='user-1')
sys.modules['dependencies'].require_mcp_scope = MagicMock(
    side_effect=lambda scope, **kwargs: MagicMock(name=f"require_{scope}")
)
sys.modules['dependencies'].require_mcp_scope_auth = MagicMock(
    side_effect=lambda scope: MagicMock(name=f"require_auth_{scope}")
)
sys.modules['utils.other.endpoints'].with_rate_limit = MagicMock(side_effect=lambda dependency, _policy: dependency)
sys.modules['utils.other.endpoints'].with_rate_limit_context = MagicMock(
    side_effect=lambda dependency, _policy: dependency
)
sys.modules['utils.other.endpoints'].check_rate_limit_inline = MagicMock()
sys.modules['utils.other.endpoints'].check_api_key_rate_limit = MagicMock()
sys.modules['utils.apps'].update_personas_async = MagicMock()
sys.modules['utils.executors'].db_executor = MagicMock()
sys.modules['utils.executors'].postprocess_executor = MagicMock()
sys.modules['utils.executors'].ExecutorSaturatedError = type('ExecutorSaturatedError', (RuntimeError,), {})
sys.modules['utils.llm.memories'].identify_category_for_memory = MagicMock(return_value='other')
sys.modules['firebase_admin.auth'].InvalidIdTokenError = type('InvalidIdTokenError', (Exception,), {})
sys.modules['firebase_admin.auth'].ExpiredIdTokenError = type('ExpiredIdTokenError', (Exception,), {})
sys.modules['firebase_admin.auth'].RevokedIdTokenError = type('RevokedIdTokenError', (Exception,), {})
sys.modules['firebase_admin.auth'].CertificateFetchError = type('CertificateFetchError', (Exception,), {})
sys.modules['firebase_admin.auth'].UserNotFoundError = type('UserNotFoundError', (Exception,), {})
# AutoMockModule invents MagicMocks for missing attrs; those cannot be caught.
# Reuse an existing Exception subclass if another test already installed one.
_api_core_exc = sys.modules['google.api_core.exceptions']
_existing_fp = getattr(_api_core_exc, 'FailedPrecondition', None)
if not (isinstance(_existing_fp, type) and issubclass(_existing_fp, BaseException)):
    _api_core_exc.FailedPrecondition = type('FailedPrecondition', (Exception,), {})

from database import conversation_markers  # noqa: E402
from routers import mcp as rest  # noqa: E402
from routers import mcp_sse as sse  # noqa: E402
from utils.mcp_server import registry  # noqa: E402
from utils.mcp_server import auth as sse_auth  # noqa: E402
from utils.mcp_server import oauth as sse_oauth  # noqa: E402
from utils.mcp_server import transport as sse_transport  # noqa: E402
from utils.mcp_server.handlers import action_items as sse_action_items  # noqa: E402
from utils.mcp_server.handlers import conversations as sse_conversations  # noqa: E402
from utils.mcp_server.handlers import memories as sse_memories  # noqa: E402
from utils.mcp_server.handlers import other as sse_other  # noqa: E402

NOW = datetime(2026, 6, 11, tzinfo=timezone.utc)
UID = "user-1"


@pytest.mark.parametrize('budget_enabled', [True, False])
@pytest.mark.parametrize('sort', ['created_desc', 'scoring_desc'])
def test_memory_list_has_one_auth_dependency_and_uses_its_authorized_uid(monkeypatch, budget_enabled, sort):
    monkeypatch.setenv('OMI_MCP_MEMORY_LIST_BUDGET_ENABLED', 'true' if budget_enabled else 'false')
    route = next(
        route
        for route in rest.router.routes
        if getattr(route, "path", None) == "/v1/mcp/memories" and "GET" in getattr(route, "methods", set())
    )
    dependency_calls = [dependency.call for dependency in route.dependant.dependencies]
    assert dependency_calls == [rest.get_mcp_memory_default_memory_read_context]
    assert rest.get_uid_with_mcp_memories_read not in dependency_calls

    auth_context = SimpleNamespace(uid="auth-user")
    authorization = SimpleNamespace(allowed=True)
    memory_service = MagicMock()
    memory_service.read.return_value = []
    memory_service.read_mcp_filtered.return_value = ([], 0)
    memory_service.read_page.return_value = SimpleNamespace(memories=[], next_cursor=None, truncated=False)
    shared_budget = rest.list_read_budget_for_request(None, route='mcp-memories')
    with (
        patch.object(rest, 'list_read_budget_for_request', return_value=shared_budget) as make_budget,
        patch.object(rest, "authorize_memory_external_default_memory_read", return_value=authorization) as authorize,
        # The list now reads through the shared handler core, which binds
        # MemoryService in the handler module rather than the router.
        patch.object(sse_memories, "MemoryService", return_value=memory_service),
    ):
        assert (
            rest.get_memories(
                SimpleNamespace(headers={}),
                auth_context=auth_context,
                sort=sort,
                offset=1 if sort == 'scoring_desc' else 0,
            )
            == []
        )

    authorize.assert_called_once_with(auth_context, db_client=rest.db)
    reader = memory_service.read if sort == 'created_desc' else memory_service.read_page
    assert reader.call_args.args == ('auth-user',)
    if budget_enabled and sort == 'created_desc':
        make_budget.assert_called_once_with(None, route='mcp-memories', owner_uid='auth-user', context=auth_context)
        assert memory_service.read.call_args.kwargs['budget'] is shared_budget
    else:
        make_budget.assert_not_called()
        assert 'budget' not in reader.call_args.kwargs
    memory_service.read_mcp_filtered.assert_not_called()


async def _run_blocking_inline(_executor, func, *args, **kwargs):
    return func(*args, **kwargs)


class _JsonRequest:
    def __init__(self, body, path='/v1/mcp/sse'):
        self.headers = {"content-type": "application/json"}
        self.url = SimpleNamespace(path=path)
        self.body = body

    async def json(self):
        return self.body

    async def is_disconnected(self):
        return False


class _FormRequest:
    def __init__(self, body):
        self.headers = {"content-type": "application/x-www-form-urlencoded"}
        self.body = body

    async def form(self):
        return self.body


@pytest.mark.asyncio
async def test_token_request_parser_reads_json_body():
    body = {
        'grant_type': 'authorization_code',
        'client_id': 'omi-chatgpt-prod',
        'code': 'omi_code_test',
    }

    assert await sse._get_token_request_data(_JsonRequest(body)) == body


@pytest.mark.asyncio
async def test_token_request_parser_reads_form_body():
    body = {
        'grant_type': 'authorization_code',
        'client_id': 'omi-chatgpt-prod',
        'code': 'omi_code_test',
    }

    assert await sse._get_token_request_data(_FormRequest(body)) == body


def test_sse_tools_list_filters_by_oauth_scopes():
    auth_context = sse.MCPAuthContext(uid=UID, auth_type='oauth', scopes=['memories.read'])
    response = sse.handle_mcp_message(auth_context, {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})
    names = {tool['name'] for tool in response['result']['tools']}

    assert 'get_memories' in names
    assert 'search_memories' in names
    assert 'create_memory' not in names
    assert 'get_conversations' not in names


def test_sse_tools_list_hides_people_cleanup_without_opt_in_scope():
    default_context = sse.MCPAuthContext(
        uid=UID,
        auth_type='legacy_mcp_key',
        scopes=['people.read', 'people.rename'],
    )
    default_response = sse.handle_mcp_message(default_context, {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})
    default_names = {tool['name'] for tool in default_response['result']['tools']}

    opted_in_context = sse.MCPAuthContext(
        uid=UID,
        auth_type='legacy_mcp_key',
        scopes=['people.read', 'people.rename', 'people.cleanup'],
    )
    opted_in_response = sse.handle_mcp_message(opted_in_context, {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
    opted_in_names = {tool['name'] for tool in opted_in_response['result']['tools']}

    assert {'get_people', 'rename_person'}.issubset(default_names)
    assert 'dismiss_person' not in default_names
    assert 'dismiss_person' in opted_in_names


def test_oauth_authentication_carries_memory_identity_into_advertised_memory_tools():
    oauth_token_context = {
        'uid': UID,
        'scopes': ['memories.read'],
        'client_id': 'omi-chatgpt-prod',
        'resource': sse.MCP_RESOURCE_URL,
        'grant_id': 'oauth-grant-1',
    }
    service = MagicMock()
    service.read.return_value = []
    service.read_mcp_filtered.return_value = ([], 0)
    service.search_mcp.return_value = []
    grant_state = {
        'grants': {
            'mcp': {
                'apps': {
                    'omi-chatgpt-prod': {
                        'keys': {
                            'oauth-grant-1': {
                                'enabled': True,
                                'scopes': ['memories.read'],
                                'default_read': True,
                                'archive_read': False,
                                'write': False,
                            }
                        }
                    }
                }
            }
        }
    }
    snapshot = SimpleNamespace(exists=True, to_dict=lambda: grant_state)
    fake_db = MagicMock()
    fake_db.collection.return_value.document.return_value.get.return_value = snapshot

    with (
        patch.object(sse.mcp_oauth_db, 'validate_access_token', return_value=oauth_token_context),
        patch.object(sse_auth, 'enforce_account_deletion_http_access'),
        patch.object(sse_auth, '_enforce_mcp_cutover_access'),
        patch.object(sse_memories, 'db', fake_db),
        patch.object(sse_memories, 'MemoryService', return_value=service),
    ):
        auth_context = sse.authenticate_mcp_request('Bearer omi_oat_chatgpt')
        assert auth_context is not None
        get_response = sse.handle_mcp_message(
            auth_context,
            {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'get_memories', 'arguments': {}}},
        )
        search_response = sse.handle_mcp_message(
            auth_context,
            {
                'jsonrpc': '2.0',
                'id': 2,
                'method': 'tools/call',
                'params': {'name': 'search_memories', 'arguments': {'query': 'coffee'}},
            },
        )

    assert auth_context.memory_context.app_id == 'omi-chatgpt-prod'
    assert auth_context.memory_context.key_id == 'oauth-grant-1'
    assert 'error' not in get_response
    assert 'error' not in search_response


def test_oauth_memory_tool_execution_honors_a_disabled_persisted_grant():
    oauth_token_context = {
        'uid': UID,
        'scopes': ['memories.read'],
        'client_id': 'omi-chatgpt-prod',
        'resource': sse.MCP_RESOURCE_URL,
        'grant_id': 'oauth-disabled-grant',
    }
    grant_state = {
        'grants': {
            'mcp': {
                'apps': {
                    'omi-chatgpt-prod': {
                        'keys': {
                            'oauth-disabled-grant': {
                                'enabled': False,
                                'scopes': ['memories.read'],
                                'default_read': True,
                                'archive_read': False,
                                'write': False,
                            }
                        }
                    }
                }
            }
        }
    }
    snapshot = SimpleNamespace(exists=True, to_dict=lambda: grant_state)
    fake_db = MagicMock()
    fake_db.collection.return_value.document.return_value.get.return_value = snapshot
    service = MagicMock()

    with (
        patch.object(sse.mcp_oauth_db, 'validate_access_token', return_value=oauth_token_context),
        patch.object(sse_auth, 'enforce_account_deletion_http_access'),
        patch.object(sse_auth, '_enforce_mcp_cutover_access'),
        patch.object(sse_memories, 'db', fake_db),
        patch.object(sse_memories, 'MemoryService', return_value=service),
    ):
        auth_context = sse.authenticate_mcp_request('Bearer omi_oat_disabled')
        assert auth_context is not None
        response = sse.handle_mcp_message(
            auth_context,
            {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'get_memories', 'arguments': {}}},
        )

    assert response['result']['isError'] is True
    assert response['result']['structuredContent']['error']['code'] == 'authorization_denied'
    service.read.assert_not_called()


def test_sse_initialize_teaches_every_agent_to_retrieve_full_omi_context_safely():
    auth_context = sse.MCPAuthContext(uid=UID, auth_type='oauth', scopes=['memories.read'])
    response = sse.handle_mcp_message(auth_context, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize'})
    instructions = response['result']['instructions']

    assert response['result']['serverInfo']['name'] == 'omi-mcp-server'
    for tool in (
        'get_user_profile',
        'search_memories',
        'search_conversations',
        'get_people',
        'get_action_items',
        'get_screen_activity',
    ):
        assert f'`{tool}`' in instructions
    assert 'Use only tools exposed by `tools/list`' in instructions
    assert instructions.index('`get_conversations(start_date, end_date)`') < instructions.index('`get_memories`')
    # Stateless transport: instructions must not steer clients toward JSON-RPC
    # batches or parallel POSTs.
    assert 'batch' not in instructions
    assert 'parallel' not in instructions
    assert 'confirm important claims' in instructions
    assert 'user clearly asked' in instructions


def test_get_memories_advertises_and_executes_default_limit_20():
    tool = next(tool for tool in sse.MCP_TOOLS if tool['name'] == 'get_memories')
    assert tool['inputSchema']['properties']['limit']['default'] == 20

    service = MagicMock()
    service.read.return_value = []
    service.read_mcp_filtered.return_value = ([], 0)
    with (
        patch.object(
            sse_memories, 'authorize_memory_external_default_memory_read', return_value=_allowed_empty_result()
        ),
        patch.object(sse_memories, 'MemoryService', return_value=service),
    ):
        result = sse.execute_tool(UID, 'get_memories', {}, auth_context=_sse_auth_context())

    assert result['limit'] == 20
    assert result['scanned_count'] == 0


def test_get_memories_filtered_created_desc_never_trusts_an_incomplete_service_prefix():
    service = MagicMock()
    service.read.return_value = []
    service.read_mcp_filtered.side_effect = sse.ToolExecutionError(
        'memory_filter_window_exceeded: narrow the filter', code=-32009, http_status=413
    )
    with (
        patch.object(
            sse_memories, 'authorize_memory_external_default_memory_read', return_value=_allowed_empty_result()
        ),
        patch.object(sse_memories, 'MemoryService', return_value=service),
        pytest.raises(sse.ToolExecutionError, match='memory_filter_window_exceeded'),
    ):
        sse.execute_tool(
            UID, 'get_memories', {'updated_after': '2026-10-01T00:00:00Z'}, auth_context=_sse_auth_context()
        )
    service.read.assert_not_called()


def test_get_memories_locked_null_content_does_not_crash():
    service = MagicMock()
    service.read.return_value = [
        SimpleNamespace(
            model_dump=lambda mode: {
                'id': 'm1',
                'content': None,
                'is_locked': True,
            }
        )
    ]
    service.read_mcp_filtered.return_value = ([row.model_dump(mode='json') for row in service.read.return_value], 1)
    with (
        patch.object(
            sse_memories, 'authorize_memory_external_default_memory_read', return_value=_allowed_empty_result()
        ),
        patch.object(sse_memories, 'MemoryService', return_value=service),
    ):
        result = sse.execute_tool(UID, 'get_memories', {}, auth_context=_sse_auth_context())

    assert len(result['memories']) == 1
    assert result['memories'][0]['id'] == 'm1'
    assert result['memories'][0]['content'] == ''


def test_rest_get_memories_locked_null_content_does_not_crash():
    service = MagicMock()
    service.read.return_value = [
        SimpleNamespace(
            model_dump=lambda mode: {
                'id': 'm1',
                'content': None,
                'is_locked': True,
            }
        )
    ]
    service.read_mcp_filtered.return_value = ([row.model_dump(mode='json') for row in service.read.return_value], 1)
    with (
        patch.object(rest, 'authorize_memory_external_default_memory_read', return_value=_allowed_empty_result()),
        patch.object(sse_memories, 'MemoryService', return_value=service),
    ):
        result = rest.get_memories(response=SimpleNamespace(headers={}), auth_context=SimpleNamespace(uid=UID))

    assert len(result) == 1
    assert result[0]['id'] == 'm1'
    assert result[0]['content'] == ''


def _fat_conversation():
    return {
        'id': 'conv-1',
        'created_at': NOW,
        'started_at': NOW,
        'finished_at': NOW,
        'language': 'en',
        'structured': {
            'title': 'Bar job discussion',
            'overview': 'Discussed a job at a neighborhood bar.',
            'category': 'work',
            'emoji': '🍸',
            'action_items': [{'description': 'Apply'}],
            'events': [{'title': 'Interview'}],
        },
        'transcript_segments': [
            {
                'id': 'seg-1',
                'text': 'bar jobs ' + ('details ' * 80),
                'speaker_id': 1,
                'start': 1.0,
                'end': 3.0,
                'evidence': ['large-private-evidence'],
            },
            {'id': 'seg-2', 'text': 'second segment', 'speaker_id': 2},
        ],
        'photos': [{'base64': 'large-private-photo'}],
        'apps_results': [{'content': 'large-app-result'}],
    }


def test_conversation_list_and_search_return_cards_without_heavy_fields():
    with patch.object(
        sse_conversations.mcp_conversation_pages,
        'get_mcp_conversation_cards_page',
        return_value=([_fat_conversation()], None),
    ):
        listed = sse.execute_tool(UID, 'get_conversations', {})['conversations'][0]

    with (
        patch.object(sse_conversations, 'resolve_mcp_conversation_search_ids', return_value=['conv-1']),
        patch.object(sse.conversations_db, 'get_mcp_conversations_by_id', return_value=[_fat_conversation()]),
    ):
        searched = sse.execute_tool(
            UID,
            'search_conversations',
            {'query': 'bar jobs', 'start_date': '2026-06-11', 'end_date': '2026-06-11'},
        )['conversations'][0]

    for item in (listed, searched):
        assert set(item['structured']) == {'title', 'overview', 'category', 'emoji'}
        assert 'transcript_segments' not in item
        assert 'photos' not in item
        assert 'action_items' not in item
        assert 'action_items' not in item['structured']
        assert 'events' not in item['structured']
    assert searched['match_snippets']
    assert len(searched['match_snippets'][0]['text']) <= 240


def test_conversation_fetch_is_text_only_and_reports_truncation():
    with patch.object(sse.conversations_db, 'get_mcp_conversations_by_id', return_value=[_fat_conversation()]):
        result = sse.execute_tool(
            UID,
            'get_conversation_by_id',
            {'conversation_id': 'conv-1', 'max_segments': 1, 'max_chars': 24, 'format': 'segments'},
        )

    conversation = result['conversation']
    assert result['truncated'] is True
    assert len(conversation['transcript_segments']) == 1
    assert len(conversation['transcript_segments'][0]['text']) <= 24
    assert set(conversation['structured']) == {'title', 'overview', 'category', 'emoji'}
    assert 'evidence' not in conversation['transcript_segments'][0]
    assert 'photos' not in conversation


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('tool_name', 'arguments'),
    [
        ('get_conversations', {'start_date': '2026-06-11', 'end_date': '2026-06-11'}),
        ('search_conversations', {'query': 'bar jobs', 'start_date': '2026-06-11', 'end_date': '2026-06-11'}),
    ],
)
async def test_conversation_index_failure_is_json_rpc_http_200(tool_name, arguments):
    from google.api_core.exceptions import FailedPrecondition

    auth_context = sse.MCPAuthContext(uid=UID, auth_type='oauth', scopes=['conversations.read'])
    request = _JsonRequest(
        {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool_name, 'arguments': arguments}}
    )
    failure = FailedPrecondition('query requires an index')
    with (
        patch.object(sse_transport, 'run_blocking', side_effect=_run_blocking_inline),
        patch.object(sse_transport, 'authenticate_mcp_request', return_value=auth_context),
        patch.object(sse_conversations.mcp_conversation_pages, 'get_mcp_conversation_cards_page', side_effect=failure),
        patch.object(sse_conversations, 'resolve_mcp_conversation_search_ids', side_effect=failure),
        # A building vector index alone falls back to keyword search; with keyword down too it is the index error.
        patch.object(sse_conversations, 'keyword_search_conversation_ids', side_effect=RuntimeError('keyword down')),
    ):
        response = await sse.mcp_streamable_http(request, authorization='Bearer token', accept=None)

    payload = json.loads(response.body)
    assert response.status_code == 200
    assert payload['result']['isError'] is True
    assert payload['result']['structuredContent']['error']['code'] == 'unavailable'
    assert 'index' in payload['result']['structuredContent']['error']['message'].lower()


@pytest.mark.asyncio
async def test_unexpected_tool_exception_is_json_rpc_http_200_without_private_detail():
    auth_context = sse.MCPAuthContext(uid=UID, auth_type='oauth', scopes=['conversations.read'])
    request = _JsonRequest(
        {
            'jsonrpc': '2.0',
            'id': 1,
            'method': 'tools/call',
            'params': {'name': 'get_conversations', 'arguments': {}},
        }
    )
    with (
        patch.object(sse_transport, 'run_blocking', side_effect=_run_blocking_inline),
        patch.object(sse_transport, 'authenticate_mcp_request', return_value=auth_context),
        patch.object(sse_transport, 'execute_tool', side_effect=RuntimeError('private failure detail')),
        patch.object(sse_transport.logger, 'exception') as log_exception,
    ):
        response = await sse.mcp_streamable_http(request, authorization='Bearer token', accept=None)

    payload = json.loads(response.body)
    assert response.status_code == 200
    assert payload['result']['isError'] is True
    assert payload['result']['structuredContent']['error'] == {
        'code': 'internal',
        'message': 'Tool temporarily unavailable. Retry shortly.',
    }
    assert 'private failure detail' not in response.body.decode()
    # The stack trace is logged server-side via logger.exception; the log
    # message itself carries only the normalized tool name — never arguments.
    log_exception.assert_called_once_with('hosted MCP tool call failed tool=%s', 'get_conversations')


@pytest.mark.asyncio
async def test_sse_post_tools_list_accepts_missing_session_id():
    auth_context = sse.MCPAuthContext(uid=UID, auth_type='oauth', scopes=['memories.read'])
    request = _JsonRequest({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})

    with (
        patch.object(sse_transport, 'run_blocking', side_effect=_run_blocking_inline),
        patch.object(sse_transport, 'authenticate_mcp_request', return_value=auth_context),
    ):
        response = await sse.mcp_streamable_http(request, authorization='Bearer token', accept=None)

    payload = json.loads(response.body)
    names = {tool['name'] for tool in payload['result']['tools']}
    assert response.status_code == 200
    assert 'get_memories' in names


@pytest.mark.asyncio
async def test_sse_post_tools_list_ignores_stale_session_id():
    auth_context = sse.MCPAuthContext(uid=UID, auth_type='oauth', scopes=['memories.read'])
    request = _JsonRequest({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})

    with (
        patch.object(sse_transport, 'run_blocking', side_effect=_run_blocking_inline),
        patch.object(sse_transport, 'authenticate_mcp_request', return_value=auth_context),
    ):
        response = await sse.mcp_streamable_http(
            request,
            authorization='Bearer token',
            mcp_session_id='session-from-another-instance',
            accept=None,
        )

    payload = json.loads(response.body)
    names = {tool['name'] for tool in payload['result']['tools']}
    assert response.status_code == 200
    assert 'get_memories' in names


def test_sse_get_returns_405_without_holding_a_stream():
    # GET no longer serves a keepalive SSE stream (it exhausted Cloud Run
    # concurrency slots; see tests/unit/test_mcp_sse_get_no_stream.py). The
    # spec-mandated 405 must be immediate: no auth or rate-limit work either.
    response = sse.mcp_sse_get()

    assert response.status_code == 405
    assert response.headers.get('allow') == 'POST, HEAD, DELETE'


def test_sse_tool_security_schemes_match_runtime_scope_map():
    for tool in sse.MCP_TOOLS:
        advertised_scopes = tool['securitySchemes'][0]['scopes']
        assert advertised_scopes == [sse.TOOL_REQUIRED_SCOPE[tool['name']]]


def test_sse_tool_call_returns_mcp_auth_challenge_when_scope_missing():
    auth_context = sse.MCPAuthContext(uid=UID, auth_type='oauth', scopes=['memories.read'])
    response = sse.handle_mcp_message(
        auth_context,
        {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'create_memory', 'arguments': {}}},
    )

    assert response['error']['code'] == -32003
    assert 'memories.write' in response['error']['data']['_meta']['mcp/www_authenticate']


def test_authorize_redirect_builder_preserves_existing_query():
    redirect_uri = sse._redirect_with_code(
        'https://chatgpt.com/connector_platform_oauth_redirect?client=chatgpt', 'code-1', 's1'
    )
    assert redirect_uri == (
        'https://chatgpt.com/connector_platform_oauth_redirect?client=chatgpt&code=code-1&state=s1'
        '&iss=https%3A%2F%2Fapi.omi.me'
    )


def test_authorization_metadata_advertises_dynamic_registration():
    metadata = sse.oauth_authorization_server_metadata()

    assert metadata['registration_endpoint'] == f'{sse.MCP_AUTHORIZATION_SERVER_URL}/api/oauth/register'


def test_dynamic_registration_returns_public_pkce_client_over_http():
    created_at = datetime(2026, 8, 21, tzinfo=timezone.utc)
    registered = {
        'id': 'omi-dcr-test',
        'name': 'Gemini Spark',
        'allowed_redirect_uris': ['https://accounts.google.com/gemini-oauth-cb'],
        'created_at': created_at,
    }
    app = FastAPI()
    app.include_router(sse.router)

    with (
        patch.object(sse, 'run_blocking', new=AsyncMock(side_effect=[None, None, registered])) as run_blocking,
        patch.object(sse.mcp_oauth_db, 'register_dynamic_public_client'),
    ):
        response = TestClient(app).post(
            '/api/oauth/register',
            json={
                'redirect_uris': ['https://accounts.google.com/gemini-oauth-cb'],
                'client_name': 'Gemini Spark',
                'grant_types': ['authorization_code', 'refresh_token'],
            },
        )

    assert response.status_code == 201
    assert response.json() == {
        'client_id': 'omi-dcr-test',
        'client_id_issued_at': int(created_at.timestamp()),
        'redirect_uris': ['https://accounts.google.com/gemini-oauth-cb'],
        'client_name': 'Gemini Spark',
        'token_endpoint_auth_method': 'none',
        'grant_types': ['authorization_code', 'refresh_token'],
        'response_types': ['code'],
    }
    # Backstop first, then the per-redirect-host bucket; never the peer address.
    assert run_blocking.await_args_list[0].args[2:] == ('global', 'mcp:client_registration_global')
    assert run_blocking.await_args_list[1].args[2:] == ('host:accounts.google.com', 'mcp:client_registration')


@pytest.mark.parametrize(
    'redirect_uris, expected',
    [
        (['https://Accounts.Google.com/cb'], 'host:accounts.google.com'),
        (['https://bücher.example/cb'], 'host:xn--bcher-kva.example'),
        (['not a uri'], 'host:invalid'),
        ([], 'host:invalid'),
        ('https://x.example', 'host:invalid'),
        ([42], 'host:invalid'),
    ],
)
def test_registration_rate_limit_key_is_the_redirect_host(redirect_uris, expected):
    assert sse._registration_rate_limit_key(redirect_uris) == expected


@pytest.mark.asyncio
async def test_registration_budget_is_not_shared_between_callers_behind_the_balancer():
    # Two callers with the same load-balancer peer but different redirect hosts
    # must land in different buckets.
    keys = []

    async def fake_run_blocking(_executor, _fn, key, policy):
        keys.append((key, policy))

    request = SimpleNamespace(client=SimpleNamespace(host='10.0.0.1'))
    for host in ('a.example', 'b.example'):
        payload = sse.McpClientRegistrationRequest(
            redirect_uris=[f'https://{host}/cb'], token_endpoint_auth_method='client_secret_post'
        )
        with patch.object(sse, 'run_blocking', new=fake_run_blocking):
            await sse.mcp_register_client(request, payload)

    per_host = {key for key, policy in keys if policy == 'mcp:client_registration'}
    assert per_host == {'host:a.example', 'host:b.example'}


@pytest.mark.asyncio
async def test_dynamic_registration_rejects_confidential_clients_before_write():
    request = SimpleNamespace(client=SimpleNamespace(host='203.0.113.10'))
    payload = sse.McpClientRegistrationRequest(
        redirect_uris=['https://accounts.google.com/gemini-oauth-cb'],
        token_endpoint_auth_method='client_secret_post',
    )

    with patch.object(sse, 'run_blocking', new=AsyncMock(return_value=None)) as run_blocking:
        response = await sse.mcp_register_client(request, payload)

    assert response.status_code == 400
    assert json.loads(response.body)['error'] == 'invalid_client_metadata'
    assert run_blocking.await_count == 2


def test_authorize_request_accepts_chatgpt_public_client():
    client = {
        'id': 'omi-chatgpt-prod',
        'allowed_redirect_uris': ['https://chatgpt.com/connector_platform_oauth_redirect'],
        'allowed_resources': [sse.MCP_RESOURCE_URL],
        'allowed_scopes': ['memories.read'],
        'token_endpoint_auth_method': 'none',
    }
    with (
        patch('routers.mcp_sse.mcp_oauth_db.get_client', return_value=client),
        patch('routers.mcp_sse.mcp_oauth_db.validate_redirect_uri', return_value=True),
        patch('routers.mcp_sse.mcp_oauth_db.validate_resource', return_value=True),
        patch('routers.mcp_sse.mcp_oauth_db.validate_pkce_challenge', return_value=True),
        patch('routers.mcp_sse.mcp_oauth_db.normalize_scopes', return_value=['memories.read']),
    ):
        validated_client, scopes = sse._validate_authorize_request(
            'code',
            'omi-chatgpt-prod',
            'https://chatgpt.com/connector_platform_oauth_redirect',
            sse.MCP_RESOURCE_URL,
            'memories.read',
            'a' * 64,
            'S256',
        )

    assert validated_client == client
    assert scopes == ['memories.read']


def test_authorize_request_rejects_legacy_omi_client_id():
    with patch('routers.mcp_sse.mcp_oauth_db.get_client', return_value=None):
        with pytest.raises(ValueError, match='Unknown OAuth client'):
            sse._validate_authorize_request(
                'code',
                'omi',
                'https://chatgpt.com/connector_platform_oauth_redirect',
                sse.MCP_RESOURCE_URL,
                'memories.read',
                'a' * 64,
                'S256',
            )


def test_legacy_api_key_helper_rejects_oauth_tokens():
    # Keep this auth-shape test independent from the account-deletion Firestore
    # fence; the OAuth token must be rejected before any account state matters.
    with (
        patch('routers.mcp_sse.mcp_oauth_db.validate_access_token') as validate_access_token,
        patch.object(sse_auth, 'enforce_account_deletion_http_access'),
    ):
        validate_access_token.return_value = {
            'uid': UID,
            'scopes': ['memories.read'],
            'client_id': 'omi',
            'resource': sse.MCP_RESOURCE_URL,
            'grant_id': 'grant-1',
        }

        assert sse.authenticate_api_key('Bearer omi_oat_test') is None


def _action_item(item_id='a1', desc='Email Bob', completed=False, deleted=False, locked=False):
    return {
        'id': item_id,
        'description': desc,
        'completed': completed,
        'created_at': NOW,
        'due_at': NOW,
        'completed_at': None,
        'conversation_id': 'conv-1',
        'deleted': deleted,
        'is_locked': locked,
    }


class TestActionItems:
    @pytest.fixture(autouse=True)
    def _live_sources(self, monkeypatch, intact_conversation_sources):
        monkeypatch.setattr(conversation_markers, 'deleted_ids', lambda uid, ids, **kw: set())

    @patch('utils.mcp_server.handlers.action_items.action_items_db')
    def test_rest_returns_items_and_drops_deleted(self, mock_db):
        mock_db.get_action_items.return_value = [_action_item('a1'), _action_item('a2', deleted=True)]
        result = rest.get_action_items(SimpleNamespace(headers={}), uid=UID)
        assert [i['id'] for i in result] == ['a1']
        assert result[0]['description'] == 'Email Bob'

    @patch('utils.mcp_server.handlers.action_items.action_items_db')
    def test_rest_limit_clamped(self, mock_db):
        mock_db.get_action_items.return_value = []
        rest.get_action_items(SimpleNamespace(headers={}), limit=99999, uid=UID)
        _, kwargs = mock_db.get_action_items.call_args
        # REST clamps the page to 500; the shared core fetches limit+1 lookahead.
        assert kwargs['limit'] == 501

    @patch('utils.mcp_server.handlers.action_items.action_items_db')
    def test_tool_dispatch(self, mock_db):
        mock_db.get_action_items.return_value = [_action_item('a1'), _action_item('a2', deleted=True)]
        result = sse.execute_tool(UID, 'get_action_items', {'completed': False})
        assert [i['id'] for i in result['action_items']] == ['a1']

    @patch('utils.mcp_server.handlers.action_items.action_items_db')
    def test_tool_rejects_bad_date(self, mock_db):
        with pytest.raises(sse.ToolExecutionError):
            sse.execute_tool(UID, 'get_action_items', {'due_start_date': 'not-a-date'})

    @patch('utils.mcp_server.handlers.action_items.action_items_db')
    def test_locked_description_withheld_from_tool(self, mock_db):
        long_desc = 'x' * 200
        mock_db.get_action_items.return_value = [_action_item('a1', desc=long_desc, locked=True)]
        result = sse.execute_tool(UID, 'get_action_items', {})
        assert result['action_items'] == []
        assert long_desc[:70] not in str(result)


class TestGoals:
    @patch('utils.mcp_server.handlers.other.goals_db')
    def test_rest(self, mock_db):
        mock_db.get_all_goals.return_value = [{'id': 'g1', 'title': 'Ship MCP', 'is_active': True}]
        result = rest.get_goals(uid=UID)
        assert result[0]['title'] == 'Ship MCP'
        mock_db.get_all_goals.assert_called_once_with(UID, include_inactive=False)

    @patch('utils.mcp_server.handlers.other.goals_db')
    def test_tool(self, mock_db):
        mock_db.get_all_goals.return_value = [{'id': 'g1', 'title': 'Ship MCP'}]
        result = sse.execute_tool(UID, 'get_goals', {'include_inactive': True})
        assert result['goals'][0]['id'] == 'g1'
        mock_db.get_all_goals.assert_called_once_with(UID, include_inactive=True)


class TestChat:
    @patch('utils.mcp_server.handlers.other.chat_db')
    def test_rest_shapes_message(self, mock_db):
        mock_db.get_messages.return_value = [
            {'id': 'm1', 'text': 'hi', 'sender': 'human', 'type': 'text', 'created_at': NOW, 'files_id': []}
        ]
        result = rest.get_chat_messages(SimpleNamespace(headers={}), uid=UID)
        assert result == [{'id': 'm1', 'text': 'hi', 'sender': 'human', 'type': 'text', 'created_at': NOW}]

    @patch('utils.mcp_server.handlers.other.chat_db')
    def test_tool(self, mock_db):
        mock_db.get_messages.return_value = [
            {'id': 'm1', 'text': 'hi', 'sender': 'ai', 'type': 'text'},
            {'id': 'm2', 'text': 'hi', 'sender': 'human', 'type': 'text', 'server_input_source': 'voice_upload'},
        ]
        result = sse.execute_tool(UID, 'get_chat_messages', {'limit': 10})
        assert 'input_source' not in result['messages'][0]
        assert result['messages'][1]['input_source'] == 'voice_upload'


class TestPeople:
    @pytest.fixture(autouse=True)
    def prior_withdrawal(self, monkeypatch):
        # This fake has no per-sample provenance and cannot certify a clean account.
        monkeypatch.setattr('database.generation_sources.clean_account', lambda uid, **kwargs: False)

    def _person(self):
        return {
            'id': 'p1',
            'name': 'Bob',
            'created_at': NOW,
            'speech_sample_transcripts': ['hello there', 'how are you'],
            'speech_samples': ['gs://bucket/secret.wav'],
            'speaker_embedding': [0.1, 0.2, 0.3],
        }

    @patch('utils.mcp_server.handlers.other.users_db')
    def test_rest_drops_audio_and_embeddings(self, mock_db):
        mock_db.get_people.return_value = [self._person()]
        result = rest.get_people(uid=UID)
        assert result[0]['name'] == 'Bob'
        assert 'speech_samples' not in result[0]
        assert 'speaker_embedding' not in result[0]
        assert result[0]['speech_sample_transcripts'] == []

    @patch('utils.mcp_server.handlers.other.users_db')
    def test_tool(self, mock_db):
        mock_db.get_people.return_value = [self._person()]
        result = sse.execute_tool(UID, 'get_people', {})
        assert result['people'][0]['id'] == 'p1'
        assert 'speech_samples' not in result['people'][0]

    @patch('utils.mcp_server.handlers.other.users_db')
    def test_rename_tool_returns_no_read_only_person_data(self, mock_db):
        mock_db.update_person.return_value = True

        result = sse.execute_tool(UID, 'rename_person', {'person_id': 'p1', 'name': '  Robert   Jones  '})

        assert result == {'success': True, 'person': {'id': 'p1', 'name': 'Robert Jones'}}
        assert 'speech_sample_transcripts' not in result['person']
        mock_db.update_person.assert_called_once_with(UID, 'p1', 'Robert Jones')

    @patch('utils.mcp_server.handlers.other.users_db')
    def test_dismiss_tool_is_soft_and_minimal(self, mock_db):
        mock_db.dismiss_person.return_value = True

        result = sse.execute_tool(UID, 'dismiss_person', {'person_id': 'p1'})

        assert result == {'success': True, 'person_id': 'p1', 'dismissed': True}
        mock_db.dismiss_person.assert_called_once_with(UID, 'p1')
        mock_db.delete_person.assert_not_called()

    @pytest.mark.parametrize(
        ('tool_name', 'arguments'),
        [
            ('rename_person', {'person_id': '', 'name': 'Alice'}),
            ('rename_person', {'person_id': 'p1', 'name': '   '}),
            ('dismiss_person', {'person_id': ''}),
        ],
    )
    def test_people_write_tools_reject_invalid_arguments(self, tool_name, arguments):
        with pytest.raises(sse.ToolExecutionError) as caught:
            sse.execute_tool(UID, tool_name, arguments)
        assert caught.value.code == -32602

    @patch('utils.mcp_server.handlers.other.users_db')
    def test_people_write_tools_report_missing_person(self, mock_db):
        mock_db.update_person.return_value = False
        mock_db.dismiss_person.return_value = False

        for tool_name, arguments in (
            ('rename_person', {'person_id': 'missing', 'name': 'Alice'}),
            ('dismiss_person', {'person_id': 'missing'}),
        ):
            with pytest.raises(sse.ToolExecutionError) as caught:
                sse.execute_tool(UID, tool_name, arguments)
            assert caught.value.code == -32001

    @patch('routers.mcp.users_db')
    def test_rest_people_writes_match_tool_contract(self, mock_db):
        mock_db.update_person.return_value = True
        mock_db.dismiss_person.return_value = True

        renamed = rest.rename_person(
            'p1',
            rest.McpPersonRenameRequest(name='  Robert   Jones '),
            uid=UID,
        )
        dismissed = rest.dismiss_person('p1', uid=UID)

        assert renamed == {'success': True, 'person_id': 'p1', 'name': 'Robert Jones'}
        assert dismissed == {'success': True, 'person_id': 'p1', 'dismissed': True}
        mock_db.update_person.assert_called_once_with(UID, 'p1', 'Robert Jones')
        mock_db.dismiss_person.assert_called_once_with(UID, 'p1')

    def test_rest_people_routes_use_matching_scope_dependencies(self):
        expected = {
            ('/v1/mcp/people', 'GET'): rest.get_uid_with_mcp_people_read,
            ('/v1/mcp/people/{person_id}/name', 'PATCH'): rest.get_uid_with_mcp_people_rename,
            ('/v1/mcp/people/{person_id}/dismiss', 'POST'): rest.get_uid_with_mcp_people_cleanup,
        }
        actual = {}
        for route in rest.router.routes:
            key = (getattr(route, 'path', ''), next(iter(getattr(route, 'methods', set())), ''))
            if key in expected:
                actual[key] = route.dependant.dependencies[0].call

        assert actual == expected

    def test_rest_dismiss_person_declares_not_found_response(self):
        route = next(
            route
            for route in rest.router.routes
            if route.path == '/v1/mcp/people/{person_id}/dismiss' and 'POST' in route.methods
        )

        assert route.responses[404]['description'] == 'Person not found'

    def test_people_write_descriptors_match_safety_contract(self):
        tools = {tool['name']: tool for tool in sse.MCP_TOOLS}

        assert tools['rename_person']['securitySchemes'] == registry.PEOPLE_RENAME_SECURITY
        assert tools['rename_person']['annotations']['readOnlyHint'] is False
        assert tools['rename_person']['annotations']['destructiveHint'] is False
        assert tools['dismiss_person']['securitySchemes'] == registry.PEOPLE_CLEANUP_SECURITY
        # Dismissal is idempotent but must still advertise the destructive hint.
        assert tools['dismiss_person']['annotations']['readOnlyHint'] is False
        assert tools['dismiss_person']['annotations']['destructiveHint'] is True
        assert tools['dismiss_person']['annotations']['idempotentHint'] is True


def test_sse_people_write_scope_gate_allows_only_matching_capability():
    rename_context = sse.MCPAuthContext(uid=UID, auth_type='oauth', scopes=['people.rename'])
    cleanup_context = sse.MCPAuthContext(uid=UID, auth_type='oauth', scopes=['people.cleanup'])

    with patch.object(sse.users_db, 'update_person', return_value=True):
        response = sse.handle_mcp_message(
            rename_context,
            {
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {'name': 'rename_person', 'arguments': {'person_id': 'p1', 'name': 'Alice'}},
            },
        )
    denied = sse.handle_mcp_message(
        rename_context,
        {
            'jsonrpc': '2.0',
            'id': 2,
            'method': 'tools/call',
            'params': {'name': 'dismiss_person', 'arguments': {'person_id': 'p1'}},
        },
    )
    with patch.object(sse.users_db, 'dismiss_person', return_value=True):
        cleanup_response = sse.handle_mcp_message(
            cleanup_context,
            {
                'jsonrpc': '2.0',
                'id': 3,
                'method': 'tools/call',
                'params': {'name': 'dismiss_person', 'arguments': {'person_id': 'p1'}},
            },
        )

    assert 'result' in response
    assert denied['error']['code'] == -32003
    assert 'people.cleanup' in denied['error']['data']['_meta']['mcp/www_authenticate']
    assert 'result' in cleanup_response


class TestScreenActivity:
    def test_summary_coverage_survives_rest_serialization_and_sse_dispatch(self, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        coverage = {
            'source': 'synced_screen_activity',
            'row_limit': 5000,
            'truncated': True,
            'first_observed_at': '2026-07-03 01:00:00.000',
            'last_observed_at': '2026-07-03 12:00:00.000',
            'capture_completeness': 'unknown',
            'devices': [
                {
                    'device_id': 'synthetic-device',
                    'first_observed_at': '2026-07-03 01:00:00.000',
                    'last_observed_at': '2026-07-03 12:00:00.000',
                    'synced_through': None,
                }
            ],
        }
        summary = {'apps': {}, 'total_screenshots': 5000, 'coverage': coverage}
        monkeypatch.setattr(
            rest.mcp_other_handlers.screen_activity_db, 'get_screen_activity_summary', lambda *a, **k: summary
        )
        monkeypatch.setattr(sse_other.screen_activity_db, 'get_screen_activity_summary', lambda *a, **k: summary)
        app = FastAPI()
        app.include_router(rest.router)
        app.dependency_overrides[rest.get_uid_with_mcp_screen_activity_read] = lambda: UID
        with TestClient(app) as client:
            response = client.get('/v1/mcp/screen-activity?summary=true')
        assert response.status_code == 200
        expected = coverage
        assert response.json()['coverage'] == expected
        assert sse.execute_tool(UID, 'get_screen_activity', {'summary': True})['coverage'] == expected

    def _row(self):
        return {
            'id': 's1',
            'timestamp': '2026-06-11 10:00:00.000',
            'appName': 'Cursor',
            'windowTitle': 'mcp.py',
            'ocrText': 'def foo',
        }

    @patch('utils.mcp_server.handlers.other.screen_activity_db')
    def test_rest_rows(self, mock_db):
        mock_db.get_screen_activity_page.return_value = ([self._row()], False)
        result = rest.get_screen_activity(SimpleNamespace(headers={}), uid=UID)
        assert result == [
            {
                'id': 's1',
                'timestamp': '2026-06-11 10:00:00.000',
                'app_name': 'Cursor',
                'window_title': 'mcp.py',
                'ocr_text': 'def foo',
            }
        ]

    @patch('utils.mcp_server.handlers.other.screen_activity_db')
    def test_rest_summary_mode(self, mock_db):
        mock_db.get_screen_activity_summary.return_value = {'apps': {'Cursor': {'count': 1}}, 'total_screenshots': 1}
        result = rest.get_screen_activity(SimpleNamespace(headers={}), summary=True, uid=UID)
        assert result['total_screenshots'] == 1
        mock_db.get_screen_activity_page.assert_not_called()

    @patch('utils.mcp_server.handlers.other.screen_activity_db')
    def test_tool_rows(self, mock_db):
        mock_db.get_screen_activity_page.return_value = ([self._row()], False)
        result = sse.execute_tool(UID, 'get_screen_activity', {'limit': 5})
        assert result['screen_activity'][0]['app_name'] == 'Cursor'

    @patch('utils.mcp_server.handlers.other.screen_activity_db')
    def test_tool_summary(self, mock_db):
        mock_db.get_screen_activity_summary.return_value = {'apps': {}, 'total_screenshots': 0}
        result = sse.execute_tool(UID, 'get_screen_activity', {'summary': True})
        assert result['total_screenshots'] == 0

    @patch('utils.mcp_server.handlers.other.screen_activity_db')
    def test_tool_rows_missing_index_returns_typed_error(self, mock_db):
        # Regression for #9189: a missing Firestore index must surface as a typed,
        # actionable ToolExecutionError, not an opaque 500.
        from google.api_core.exceptions import FailedPrecondition

        mock_db.get_screen_activity_page.side_effect = FailedPrecondition('query requires an index')
        with pytest.raises(sse.ToolExecutionError) as exc_info:
            sse.execute_tool(UID, 'get_screen_activity', {'app': 'Cursor'})
        assert exc_info.value.code == -32009
        assert 'index' in exc_info.value.message.lower()

    @patch('utils.mcp_server.handlers.other.screen_activity_db')
    def test_tool_summary_missing_index_returns_typed_error(self, mock_db):
        from google.api_core.exceptions import FailedPrecondition

        mock_db.get_screen_activity_summary.side_effect = FailedPrecondition('query requires an index')
        with pytest.raises(sse.ToolExecutionError) as exc_info:
            sse.execute_tool(UID, 'get_screen_activity', {'summary': True})
        assert exc_info.value.code == -32009


class TestDailySummaries:
    @patch('utils.mcp_server.handlers.other.daily_summaries_db')
    def test_rest(self, mock_db):
        mock_db.get_daily_summaries.return_value = [{'date': '2026-06-11', 'content': 'Worked on MCP'}]
        auth = SimpleNamespace(uid=UID, app_id='mcp-app', key_id='mcp-key', scopes=['conversations.read'])
        result = rest.get_daily_summaries(SimpleNamespace(headers={}), auth=auth)
        assert result[0]['date'] == '2026-06-11'

    @patch('utils.mcp_server.handlers.other.daily_summaries_db')
    def test_tool(self, mock_db):
        mock_db.get_daily_summaries.return_value = [{'date': '2026-06-11', 'content': 'x'}]
        result = sse.execute_tool(UID, 'get_daily_summaries', {'limit': 5})
        assert result['daily_summaries'][0]['date'] == '2026-06-11'


class TestToolRegistry:
    def test_new_tools_registered(self):
        names = {t['name'] for t in sse.MCP_TOOLS}
        for expected in [
            'get_action_items',
            'get_goals',
            'get_chat_messages',
            'get_people',
            'rename_person',
            'dismiss_person',
            'get_screen_activity',
            'get_daily_summaries',
        ]:
            assert expected in names, f"{expected} missing from MCP_TOOLS"

    def test_every_tool_has_a_dispatch_branch(self):
        # Each declared read-only data tool must dispatch (not fall through to "Unknown tool").
        for name in ['get_action_items', 'get_goals', 'get_chat_messages', 'get_people', 'get_daily_summaries']:
            with (
                patch.object(sse_action_items, 'action_items_db'),
                patch.object(sse_other, 'goals_db'),
                patch.object(sse_other, 'chat_db'),
                patch.object(sse_other, 'users_db'),
                patch.object(sse_other, 'daily_summaries_db'),
            ):
                try:
                    sse.execute_tool(UID, name, {})
                except sse.ToolExecutionError as e:
                    assert 'Unknown tool' not in e.message


# --- denied memory reads are distinguishable from empty accounts (#10735) -----------------
# A denied default-memory read returned an empty result set with a success status on every
# MCP surface, so a client could not tell "this key is not authorized" from "you have no
# memories". That is the failure mode most likely to make a user believe their data was
# deleted, and support could not separate the two without a per-account Firestore trace.
#
# The issue named two sites (mcp_sse get_memories / search_memories). There are four: the
# REST surface in routers/mcp.py has the identical shape.
#
# An explicit denial returns the shared authorization error payload. An allowed
# empty account returns success through the same universal repository.

_DENY_REASONS_REPORTED = [
    'malformed_rollout_state',
    'rollout_read_failed',
    'missing_mcp_default_memory_grant',
    'uid_mismatch',
    'unsupported_consumer',
    'unsupported_rollout_schema',
    'memory_reads_disabled',
]


def _denied_result(reason, read_decision=None):
    del read_decision
    return SimpleNamespace(
        allowed=False,
        status_code=403,
        observability={
            'reason': reason,
            'enabled': False,
            'consumer': 'mcp',
        },
    )


def _allowed_empty_result():
    return SimpleNamespace(allowed=True, status_code=200, observability={'enabled': True})


def _rest_universal_patches(result):
    service = MagicMock()
    service.read.return_value = []
    service.read_mcp_filtered.return_value = ([], 0)
    service.search_mcp.return_value = []
    return (
        patch.object(rest, 'authorize_memory_external_default_memory_read', return_value=result),
        # REST memory reads delegate to the shared registry handler, whose own
        # grant check and MemoryService binding live in sse_memories.
        patch.object(sse_memories, 'authorize_memory_external_default_memory_read', return_value=result),
        patch.object(sse_memories, 'MemoryService', return_value=service),
        patch.object(rest, 'logger'),
    )


def _sse_universal_patches(result):
    service = MagicMock()
    service.read.return_value = []
    service.read_mcp_filtered.return_value = ([], 0)
    service.search_mcp.return_value = []
    return (
        patch.object(sse_memories, 'authorize_memory_external_default_memory_read', return_value=result),
        patch.object(sse_memories, 'MemoryService', return_value=service),
    )


def _run_rest_list(result):
    a, b, c, d = _rest_universal_patches(result)
    with a, b, c, d:
        return rest.get_memories(SimpleNamespace(headers={}), auth_context=SimpleNamespace(uid=UID))


def _run_rest_search(result):
    async def _inline(read, budget, *, executor):
        assert executor is rest.mcp_memory_search_executor
        return read()

    a, b, c, d = _rest_universal_patches(result)
    with a, b, c, d, patch.object(rest, '_read_within_budget', _inline):
        return asyncio.run(rest.search_memories(query='espresso', auth_context=SimpleNamespace(uid=UID)))


def _sse_auth_context():
    return SimpleNamespace(uid=UID, consumer='mcp', surface='mcp', app_id='app-1', key_id='key-1')


def _run_sse_list(result):
    a, b = _sse_universal_patches(result)
    with a, b:
        return sse.execute_tool(UID, 'get_memories', {}, auth_context=_sse_auth_context())


def _run_sse_search(result):
    a, b = _sse_universal_patches(result)
    with a, b:
        return sse.execute_tool(UID, 'search_memories', {'query': 'espresso'}, auth_context=_sse_auth_context())


_REST_SURFACES = [pytest.param(_run_rest_list, id='rest_list'), pytest.param(_run_rest_search, id='rest_search')]
_SSE_SURFACES = [pytest.param(_run_sse_list, id='sse_list'), pytest.param(_run_sse_search, id='sse_search')]


@pytest.mark.parametrize('reason', _DENY_REASONS_REPORTED)
@pytest.mark.parametrize('run_surface', _REST_SURFACES)
def test_rest_denied_memory_read_raises_with_reason_instead_of_empty_success(run_surface, reason):
    with pytest.raises(rest.HTTPException) as raised:
        run_surface(_denied_result(reason))

    assert raised.value.status_code == 403
    assert raised.value.detail['reason'] == reason
    assert raised.value.detail['enabled'] is False
    assert raised.value.detail['consumer'] == 'mcp'


@pytest.mark.parametrize('reason', _DENY_REASONS_REPORTED)
@pytest.mark.parametrize('run_surface', _SSE_SURFACES)
def test_sse_denied_memory_read_raises_instead_of_empty_success(run_surface, reason):
    with pytest.raises(sse.ToolExecutionError) as raised:
        run_surface(_denied_result(reason))

    assert raised.value.code == -32009
    # The tool-facing message is generic guidance; internal observability
    # reasons never reach the model-visible error.
    assert 'permission' in raised.value.message
    assert reason not in raised.value.message


@pytest.mark.parametrize('run_surface', _REST_SURFACES)
def test_rest_allowed_empty_account_returns_empty_without_error(run_surface):
    assert run_surface(_allowed_empty_result()) == []


@pytest.mark.parametrize('run_surface', _SSE_SURFACES)
def test_sse_allowed_empty_account_returns_empty_without_error(run_surface):
    assert run_surface(_allowed_empty_result())["memories"] == []


# --- Phase-2 corrections: id validation, status preservation, index mapping ---


@pytest.mark.parametrize("bad_id", [".", "..", "__name__", "has/slash", "a/b/c"])
def test_invalid_conversation_id_rejected_before_firestore(bad_id):
    """Ids Firestore refuses never reach a document read — invalid_arguments
    (-32602) instead of a lookup that could touch a reserved id."""
    with patch.object(
        sse.conversations_db, 'get_mcp_conversations_by_id', side_effect=AssertionError("firestore touched")
    ):
        with pytest.raises(sse.ToolExecutionError) as raised:
            sse.execute_tool(UID, 'get_conversation_by_id', {'conversation_id': bad_id})
    assert raised.value.code == -32602


def test_invalid_batch_conversation_id_rejected_before_firestore():
    with patch.object(
        sse.conversations_db, 'get_mcp_conversations_by_id', side_effect=AssertionError("firestore touched")
    ):
        with pytest.raises(sse.ToolExecutionError) as raised:
            sse.execute_tool(UID, 'get_conversations_by_ids', {'conversation_ids': ['ok-1', '../escape']})
    assert raised.value.code == -32602


def test_rest_detail_keeps_segment_json_while_the_hosted_tool_defaults_to_lines(monkeypatch):
    # The hosted tool's format default is lines; REST callers keep the per-segment JSON contract.
    row = _fat_conversation() | {'apps_results': []}
    row['transcript_segments'][1].update(start=3.0, end=4.0)
    monkeypatch.setattr(rest.mcp_conversation_handlers, 'fetch_conversation_for_detail', lambda *a, **k: row)
    monkeypatch.setattr(rest, 'populate_speaker_names', lambda *a, **k: None)

    async def _inline(read, budget):
        return read()

    monkeypatch.setattr(rest, '_read_within_budget', _inline)
    detail = asyncio.run(rest.get_conversation_by_id('conv-1', uid=UID))
    assert [segment.id for segment in detail.transcript_segments] == ['seg-1', 'seg-2']
    assert detail.truncated is False

    with patch.object(sse.conversations_db, 'get_mcp_conversations_by_id', return_value=[_fat_conversation()]):
        hosted = sse.execute_tool(UID, 'get_conversation_by_id', {'conversation_id': 'conv-1'})
    assert hosted['conversation']['transcript'].endswith(': second segment')
    assert 'transcript_segments' not in hosted['conversation']


@pytest.mark.parametrize("bad_id", ["..", "__stats__", "has/slash"])
def test_rest_invalid_conversation_id_returns_400_without_firestore(bad_id):
    with patch.object(
        sse.conversations_db, 'get_mcp_conversations_by_id', side_effect=AssertionError("firestore touched")
    ):
        with pytest.raises(HTTPException) as raised:
            asyncio.run(rest.get_conversation_by_id(bad_id, uid=UID))
    assert raised.value.status_code == 400


@pytest.mark.parametrize("status", [404, 409, 422])
def test_rest_tool_error_mapper_preserves_originating_http_status(status):
    """A handler failure that began life as an HTTP error keeps its exact
    status on the REST surface — 409/422/404 are never flattened to 500."""
    from utils.mcp_server.errors import tool_error_from_http

    exc = rest._http_error_from_tool_error(tool_error_from_http(HTTPException(status_code=status, detail="upstream")))
    assert exc.status_code == status
    assert "Retry-After" not in (exc.headers or {})


@pytest.mark.parametrize("status", [404, 409, 422])
def test_rest_delete_memory_preserves_handler_http_status(status):
    """End to end through a real route: the shared handler's HTTP-originating
    failure rethrows the exact status."""
    from utils.mcp_server.errors import tool_error_from_http

    write_grant = SimpleNamespace(allowed=True, status_code=200, observability={})

    def boom(uid, arguments, auth_context=None):
        raise tool_error_from_http(HTTPException(status_code=status, detail="upstream"))

    with (
        patch.object(rest, "authorize_memory_external_default_memory_write", return_value=write_grant),
        patch.object(rest, "spec_for_tool", return_value=SimpleNamespace(handler=boom)),
    ):
        with pytest.raises(HTTPException) as raised:
            rest.delete_memory("mem-1", auth_context=SimpleNamespace(uid=UID))
    assert raised.value.status_code == status


def test_action_item_index_building_maps_to_503_on_rest_list():
    """A still-building Firestore index is a retryable 503 — never a 500."""
    from google.api_core.exceptions import FailedPrecondition

    with patch.object(
        sse_action_items.action_items_db, 'get_action_items', side_effect=FailedPrecondition("index building")
    ):
        with pytest.raises(HTTPException) as raised:
            rest.get_action_items(SimpleNamespace(headers={}), uid=UID)
    assert raised.value.status_code == 503
    assert "Retry-After" in (raised.value.headers or {})


def test_action_item_index_building_maps_to_503_on_rest_sync():
    from google.api_core.exceptions import FailedPrecondition

    with patch.object(
        sse_action_items.action_item_sync_db,
        'get_action_items_sync_page',
        side_effect=FailedPrecondition("index building"),
    ):
        with pytest.raises(HTTPException) as raised:
            rest.get_action_items(SimpleNamespace(headers={}), updated_since="2026-06-01T00:00:00Z", uid=UID)
    assert raised.value.status_code == 503
    assert "Retry-After" in (raised.value.headers or {})


@pytest.mark.asyncio
async def test_action_item_index_failure_is_json_rpc_http_200():
    """The same index failure stays an ``isError`` tool result on the MCP
    JSON-RPC surface with the stable ``unavailable`` code."""
    from google.api_core.exceptions import FailedPrecondition

    auth_context = sse.MCPAuthContext(uid=UID, auth_type='oauth', scopes=['action_items.read'])
    request = _JsonRequest(
        {
            'jsonrpc': '2.0',
            'id': 1,
            'method': 'tools/call',
            'params': {'name': 'get_action_items', 'arguments': {}},
        }
    )
    with (
        patch.object(sse_transport, 'run_blocking', side_effect=_run_blocking_inline),
        patch.object(sse_transport, 'authenticate_mcp_request', return_value=auth_context),
        patch.object(
            sse_action_items.action_items_db, 'get_action_items', side_effect=FailedPrecondition("index building")
        ),
    ):
        response = await sse.mcp_streamable_http(request, authorization='Bearer token', accept=None)

    payload = json.loads(response.body)
    assert response.status_code == 200
    assert payload['result']['isError'] is True
    assert payload['result']['structuredContent']['error']['code'] == 'unavailable'


@pytest.mark.parametrize(
    'query,expected',
    [
        ('', '2026-10-22T02:15:00'),
        ('?timestamp_format=iso_offset', '2026-10-22T02:15:00Z'),
        ('?timezone=UTC', '2026-10-22T02:15:00Z'),
        ('?timezone=Asia%2FHo_Chi_Minh', '2026-10-22T09:15:00+07:00'),
    ],
)
def test_rest_screen_timestamp_opt_in_survives_response_model(monkeypatch, query, expected):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setattr(
        rest.mcp_other_handlers.screen_activity_db,
        'get_screen_activity_page',
        lambda *a, **k: ([{'timestamp': '2026-10-22 02:15:00.000'}], False),
    )
    app = FastAPI()
    app.include_router(rest.router)
    app.dependency_overrides[rest.get_uid_with_mcp_screen_activity_read] = lambda: UID
    with TestClient(app) as client:
        response = client.get('/v1/mcp/screen-activity' + query)
    assert response.status_code == 200
    # The released REST datetime model normalizes separators and zero fractions;
    # the MCP tool preserves the exact stored string. Neither adds an offset by default.
    assert response.json()[0]['timestamp'] == expected
