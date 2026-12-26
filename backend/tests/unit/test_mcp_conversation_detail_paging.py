"""Synthetic hosted detail paging, privacy, budget and Apps-schema contracts."""

import base64
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import jsonschema
import pytest
import yaml
from database import conversation_recorded_time
from database.conversation_markers import McpReadBudget
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import mcp_sse
from utils.mcp_server.constants import MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import conversations
from utils.mcp_server.payloads import tool_response_serialized_chars
from utils.mcp_server.registry import TOOLS_BY_NAME
from utils.mcp_server.transport import _tools_for_scopes
from utils.mcp_server import transport
from utils.mcp_server.auth import MCPAuthContext

pytestmark = pytest.mark.usefixtures('nothing_deleted')

OWNER = 'synthetic-owner'
CID = 'synthetic-conversation'


@pytest.fixture
def stored(monkeypatch):
    row = {
        'id': CID,
        'structured': {'title': 'Synthetic'},
        'transcript_segments': [{'id': f's{i}', 'text': f'line {i}', 'speaker_id': i % 3} for i in range(1200)],
    }
    fetch = MagicMock(side_effect=lambda uid, ids, **kw: [row] if uid == OWNER and CID in ids else [])
    monkeypatch.setattr(conversations.conversations_db, 'get_mcp_conversations_by_id', fetch)
    monkeypatch.delenv('MCP_CONVERSATION_FETCH_DEFAULT_MAX_SEGMENTS', raising=False)
    return row, fetch


def read(**options):
    # These tests page the per-segment JSON; the hosted default is format=lines.
    return mcp_sse.execute_tool(
        OWNER, 'get_conversation_by_id', {'conversation_id': CID, 'format': 'segments', **options}
    )


@pytest.fixture(scope='module')
def registry_and_budget():
    """Load the committed catalogs once, with the same safe YAML semantics."""
    root = Path(__file__).resolve().parents[3]
    budget = json.loads((root / 'backend/config/flag_budget.json').read_text())['names']
    registry = yaml.load(
        (root / 'config/feature-flags.yaml').read_text(), Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    )['flags']
    return {flag['key']: flag for flag in registry}, budget


@pytest.fixture(scope='module')
def output_validators():
    """Check immutable tool schemas once; validate every returned page as before."""
    validators = {}
    for name in ('get_conversation_by_id', 'get_conversations_by_ids'):
        schema = TOOLS_BY_NAME[name].output_schema
        validator_class = jsonschema.validators.validator_for(schema)
        validator_class.check_schema(schema)
        validators[name] = validator_class(schema)
    return validators


def test_output_validator_rejects_a_page_without_conversation(output_validators):
    with pytest.raises(jsonschema.ValidationError):
        output_validators['get_conversation_by_id'].validate(
            {'total_segments': 1200, 'truncated': False, 'next_cursor': None}
        )


def test_walk_1200_segments_once_with_one_existing_read_per_page(stored, output_validators):
    row, fetch = stored
    pages = []
    cursor = None
    for _ in range(10):
        page = read(**({'cursor': cursor} if cursor else {}))
        pages.append(page)
        assert page['total_segments'] == 1200
        assert page['truncated'] == (page['next_cursor'] is not None)
        output_validators['get_conversation_by_id'].validate(page)
        cursor = page['next_cursor']
        if cursor is None:
            break
    assert all(len(p['conversation']['transcript_segments']) <= 500 for p in pages)
    assert all(tool_response_serialized_chars(p) <= MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS for p in pages)
    segments = [s for p in pages for s in p['conversation']['transcript_segments']]
    assert [s['id'] for s in segments] == [s['id'] for s in row['transcript_segments']]
    assert [s['segment_index'] for s in segments] == list(range(1200))
    assert len({s['speaker_key'] for s in segments if s['segment_index'] % 3 == 1}) == 1
    assert fetch.call_count == len(pages)
    for index, call in enumerate(fetch.call_args_list):
        assert call.args == (OWNER, [CID])
        expected = {'include_transcript': True, 'include_discarded': False, 'extra_field_paths': None}
        if index:
            expected['expected_transcript_revision'] = ''
        assert isinstance(call.kwargs['budget'], McpReadBudget)
        assert call.kwargs == {**expected, 'budget': call.kwargs['budget']}
    assert len({call.kwargs['budget'] for call in fetch.call_args_list}) == len(pages)


def test_char_budget_keeps_whole_segments_when_possible(stored):
    stored[0]['transcript_segments'] = [{'id': str(i), 'text': 'abcdef'} for i in range(4)]
    cursor = None
    ids = []
    for _ in range(4):
        page = read(max_chars=10, **({'cursor': cursor} if cursor else {}))
        segments = page['conversation']['transcript_segments']
        assert sum(len(s['text']) for s in segments) <= 10
        ids += [s['id'] for s in segments]
        cursor = page['next_cursor']
    assert ids == ['0', '1', '2', '3'] and cursor is None


@pytest.mark.parametrize('max_chars', [1, 7, 100_000])
def test_oversized_text_and_original_are_losslessly_continued(stored, max_chars):
    text = 'αβγδε' if max_chars < 100_000 else 'α' * 100_001
    original = '原文😀abc'
    stored[0]['transcript_segments'] = [{'id': 'large', 'text': text, 'original_text': original}]
    fields = {'text': '', 'original_text': ''}
    cursor = None
    for _ in range(30):
        page = read(max_chars=max_chars, **({'cursor': cursor} if cursor else {}))
        segment = page['conversation']['transcript_segments'][0]
        assert segment['segment_index'] == 0
        assert sum(len(segment.get(key, '')) for key in fields) <= max_chars
        for key in fields:
            assert segment.get(key + '_offset', 0) == len(fields[key])
            fields[key] += segment.get(key, '')
        assert tool_response_serialized_chars(page) <= MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS
        cursor = page['next_cursor']
        if cursor is None:
            break
    assert cursor is None
    assert fields == {'text': text, 'original_text': original}


def test_cursor_contains_no_identity_or_content_and_detects_tampering(stored):
    token = read()['next_cursor']
    raw = base64.urlsafe_b64decode(token + '=' * (-len(token) % 4))
    for private in [OWNER, CID, 'line 0']:
        assert private.encode() not in raw
    with pytest.raises((ValueError, UnicodeDecodeError)):
        json.loads(raw)
    raw = bytes([raw[0] ^ 1]) + raw[1:]
    tampered = base64.urlsafe_b64encode(raw).decode().rstrip('=')
    stored[1].reset_mock()
    with pytest.raises(ToolExecutionError) as error:
        read(cursor=tampered)
    assert error.value.code == -32602
    stored[1].assert_not_called()


def test_multipart_cursor_restarts_after_revision_change(stored):
    row, _ = stored
    row['_mcp_multipart_revision'] = '2026-11-30T00:00:00+00:00'
    first = read(max_segments=1)
    continued = read(max_segments=1, cursor=first['next_cursor'])
    assert continued['conversation']['transcript_segments'][0]['id'] == 's1'

    row['_mcp_multipart_revision'] = '2026-11-30T00:00:01+00:00'
    row['transcript_segments'].insert(0, {'id': 'late', 'text': 'Late speech'})
    with pytest.raises(ToolExecutionError, match='Discard previous pages and restart') as error:
        read(max_segments=1, cursor=first['next_cursor'])
    assert error.value.code == -32602
    assert read(max_segments=1)['conversation']['transcript_segments'][0]['id'] == 'late'


@pytest.mark.parametrize('token', ['', '!', 'e30', 'x' * 4097, 1, {}, False])
def test_malformed_cursor_is_clean_tool_error_before_read(stored, token):
    with pytest.raises(ToolExecutionError) as error:
        read(cursor=token)
    assert error.value.code == -32602
    stored[1].assert_not_called()


@pytest.mark.parametrize(
    'change',
    [
        {'uid': 'other-owner'},
        {'conversation_id': 'other-conversation'},
        {'max_segments': 120},
        {'max_chars': 100},
        {'summary_only': True},
        {'fields': ['id']},
        {'include_participants': False},
    ],
)
def test_cursor_is_bound_to_owner_conversation_and_view(stored, change):
    token = read()['next_cursor']
    stored[1].reset_mock()
    arguments = {'conversation_id': CID, 'cursor': token, **change}
    uid = arguments.pop('uid', OWNER)
    with pytest.raises(ToolExecutionError) as error:
        conversations.get_conversation_by_id(uid, arguments)
    assert error.value.code == -32602
    stored[1].assert_not_called()


@pytest.mark.parametrize('mutation', ['delete', 'lock'])
def test_cursor_never_substitutes_for_current_ownership_or_entitlement(stored, mutation):
    token = read()['next_cursor']
    if mutation == 'delete':
        stored[1].side_effect = None
        stored[1].return_value = []
    else:
        stored[0]['is_locked'] = True
    with pytest.raises(ToolExecutionError) as error:
        read(cursor=token)
    assert error.value.code == (-32001 if mutation == 'delete' else -32002)


def test_no_unsigned_cursor_when_secret_missing(stored, monkeypatch):
    monkeypatch.delenv('ENCRYPTION_SECRET')
    with pytest.raises(ToolExecutionError) as error:
        read()
    assert error.value.code == -32603


def test_key_rotation_invalidates_old_cursor(stored, monkeypatch):
    token = read()['next_cursor']
    monkeypatch.setenv('ENCRYPTION_SECRET', 'different-synthetic-secret-key-123456')
    with pytest.raises(ToolExecutionError) as error:
        read(cursor=token)
    assert error.value.code == -32602


def test_summary_only_and_exact_boundary_do_not_offer_empty_continuation(stored):
    page = read(summary_only=True)
    assert 'transcript_segments' not in page['conversation']
    assert page['total_segments'] == 1200
    assert page['next_cursor'] is None and not page['truncated']
    stored[0]['transcript_segments'] = stored[0]['transcript_segments'][:2]
    assert read(max_segments=2)['next_cursor'] is None
    stored[0]['transcript_segments'] = [None, 'invalid', {}]
    assert read()['total_segments'] == 1
    stored[0]['transcript_segments'] = []
    assert read()['total_segments'] == 0


@pytest.mark.parametrize('env,expected', [('120', 120), ('500', 500), ('9999', 500), ('0', 1), ('invalid', 500)])
def test_request_time_default_and_advertised_schema_follow_env(stored, monkeypatch, env, expected):
    monkeypatch.setenv('MCP_CONVERSATION_FETCH_DEFAULT_MAX_SEGMENTS', env)
    assert conversations._conversation_fetch_bounds({})[0] == expected
    count = len(read()['conversation']['transcript_segments'])
    assert count == expected if expected <= 120 else 120 < count <= expected
    for name in ['get_conversation_by_id', 'get_conversations_by_ids']:
        spec = TOOLS_BY_NAME[name]
        assert spec.list_entry()['inputSchema']['properties']['max_segments']['default'] == expected
        assert spec.input_schema['properties']['max_segments']['default'] == 500
    advertised = {tool['name']: tool for tool in _tools_for_scopes(['conversations.read'])}
    assert advertised['get_conversation_by_id']['inputSchema']['properties']['max_segments']['default'] == expected
    assert len(read(max_segments=2)['conversation']['transcript_segments']) == 2


def test_batch_item_cursor_resumes_with_detail_tool_without_extra_reads(stored, output_validators):
    batch = mcp_sse.execute_tool(
        OWNER, 'get_conversations_by_ids', {'conversation_ids': [CID], 'max_segments': 100, 'format': 'segments'}
    )
    output_validators['get_conversations_by_ids'].validate(batch)
    item = batch['conversations'][0]
    assert item['total_segments'] == 1200 and item['truncated']
    assert 'next_cursor' not in batch
    assert stored[1].call_count == 1
    next_page = read(max_segments=100, cursor=item['next_cursor'])
    assert next_page['conversation']['transcript_segments'][0]['id'] == 's100'
    assert stored[1].call_count == 2


def test_single_and_batch_serialized_budget_returns_actionable_error(stored):
    # The overview alone exceeds the wire cap; transcript length is irrelevant
    # to this error/lean-projection contract (the 1,200-segment walk is separate).
    stored[0]['transcript_segments'] = [{'id': 's0', 'text': 'synthetic'}]
    stored[0]['structured']['overview'] = 'x' * 120_000
    for name, arguments in [
        ('get_conversation_by_id', {'conversation_id': CID}),
        ('get_conversations_by_ids', {'conversation_ids': [CID]}),
    ]:
        with pytest.raises(ToolExecutionError) as error:
            mcp_sse.execute_tool(OWNER, name, arguments)
        assert error.value.code == -32602
        assert '120000-character' in str(error.value)
    assert read(fields=['id'])['conversation'] == {'id': CID}


def test_hosted_schemas_and_challenge_remain_valid():
    for name in ['get_conversation_by_id', 'get_conversations_by_ids']:
        spec = TOOLS_BY_NAME[name]
        entry = spec.list_entry()
        jsonschema.Draft202012Validator.check_schema(entry['inputSchema'])
        jsonschema.Draft202012Validator.check_schema(entry['outputSchema'])
        assert 'cursor' in entry['inputSchema']['properties']
        assert 'next_cursor' in spec.description
    app = FastAPI()
    app.include_router(mcp_sse.router)
    with TestClient(app) as client:
        response = client.get('/.well-known/openai-apps-challenge')
    assert response.status_code == 200


def test_default_env_is_owned_in_registry_and_budget(registry_and_budget):
    registry, budgets = registry_and_budget
    key = 'MCP_CONVERSATION_FETCH_DEFAULT_MAX_SEGMENTS'
    budget = budgets[key]
    flag = registry[key]
    assert budget['review_by'] == '2026-12-15'
    assert budget['owner'] == flag['owner']
    assert flag['lifecycle'] == 'config_switch'


@pytest.mark.parametrize('path', ['/v1/mcp', '/v1/mcp/sse'])
def test_http_pages_and_bad_cursor_tool_error(stored, monkeypatch, path):
    stored[0]['transcript_segments'] = stored[0]['transcript_segments'][:3]

    async def inline(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(transport, 'run_blocking', inline)
    monkeypatch.setattr(
        transport,
        'authenticate_mcp_request',
        MagicMock(
            return_value=MCPAuthContext(
                uid=OWNER, auth_type='oauth', scopes=['conversations.read'], client_id='synthetic'
            )
        ),
    )
    for name in [
        'check_rate_limit_inline',
        'check_rate_limit_context',
        'log_mcp_request',
        'schedule_mcp_active',
        'schedule_mcp_tool_call',
    ]:
        monkeypatch.setattr(transport, name, MagicMock())
    app = FastAPI()
    app.include_router(mcp_sse.router)
    body = {
        'jsonrpc': '2.0',
        'id': 1,
        'method': 'tools/call',
        'params': {
            'name': 'get_conversation_by_id',
            'arguments': {'conversation_id': CID, 'max_segments': 1, 'format': 'segments'},
        },
    }
    with TestClient(app) as client:
        first = client.post(path, json=body)
        assert first.status_code == 200
        assert len(first.text) <= MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS
        page = first.json()['result']['structuredContent']
        end = page['conversation']['transcript_segments'][-1]['segment_index']
        body['params']['arguments']['cursor'] = page['next_cursor']
        second = client.post(path, json=body, headers={'Accept': 'text/event-stream'})
        assert second.status_code == 200
        assert len(second.text) <= MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS
        framed = json.loads(second.text.split('data: ', 1)[1].strip())
        assert (
            framed['result']['structuredContent']['conversation']['transcript_segments'][0]['segment_index'] == end + 1
        )
        stored[1].reset_mock()
        body['params']['arguments']['cursor'] = 'bad-cursor'
        bad = client.post(path, json=body)
        assert bad.status_code == 200
        assert bad.json()['result']['isError'] is True
        assert bad.json()['result']['structuredContent']['error']['code'] == 'invalid_arguments'
        stored[1].assert_not_called()

        stored[0]['structured']['overview'] = 'x' * 120_000
        body['params'] = {
            'name': 'get_conversations_by_ids',
            'arguments': {'conversation_ids': [CID], 'summary_only': True},
        }
        oversize = client.post(path, json=body).json()['result']
        assert oversize['isError'] is True
        assert '120000-character' in oversize['structuredContent']['error']['message']
        assert oversize['content'][0]['text'] == json.dumps(oversize['structuredContent'], separators=(',', ':'))


def test_batch_shrinks_only_an_oversized_first_item_and_its_detail_cursor_resumes(stored):
    stored[0]['transcript_segments'] = [{'id': 's0', 'text': '漢' * 20_000}]
    batch = mcp_sse.execute_tool(OWNER, 'get_conversations_by_ids', {'conversation_ids': [CID], 'format': 'segments'})
    item = batch['conversations'][0]
    text = item['conversation']['transcript_segments'][0]['text']
    assert item['truncated'] and 0 < len(text) < 10_000
    remaining = read(cursor=item['next_cursor'])
    assert remaining['conversation']['transcript_segments'][0]['id'] == 's0'
    assert remaining['conversation']['transcript_segments'][0]['text']
    assert stored[1].call_count == 2


def test_card_arrival_clock_and_revision_agree_between_list_and_detail(stored, monkeypatch):
    row = stored[0]
    stamp = datetime(2026, 12, 4, tzinfo=timezone.utc)
    row.update(created_at=stamp, started_at=stamp, arrival_at=stamp, updated_at=stamp, clock='estimated_device')
    monkeypatch.setattr(
        conversations.mcp_conversation_pages, 'get_mcp_conversation_cards_page', lambda *a, **k: ([row], None)
    )
    listed = conversations.get_conversations(OWNER, {})['conversations'][0]
    detail = read(summary_only=True)['conversation']
    for field in ('arrival_at', 'clock', 'updated_at', 'started_at'):
        expected = row[field].isoformat() if field != 'clock' else row[field]
        assert listed[field] == expected
        assert detail[field] == row[field]
    assert detail['clock'] == 'estimated_device'


def test_masked_card_hydration_keeps_stored_clock_and_only_stored_arrival():
    now = datetime(2026, 12, 4, tzinfo=timezone.utc)
    row = {
        'id': CID,
        'created_at': now,
        'started_at': now,
        'finished_at': now,
        'arrival_at': now,
        'clock': 'estimated_device',
    }
    prepared = conversations.conversations_db.prepare_mcp_card_for_read(row, OWNER)
    card = conversations.conversation_card(prepared)
    assert card['clock'] == 'estimated_device'
    assert card['started_at'] == card['arrival_at'] == now
    del row['arrival_at']
    prepared = conversations.conversations_db.prepare_mcp_card_for_read(row, OWNER)
    assert conversations.conversation_card(prepared)['arrival_at'] is None


def test_hydrated_legacy_arrival_is_not_exposed(stored):
    stamp = datetime(2026, 12, 4, tzinfo=timezone.utc)
    stored[0].update(created_at=stamp, started_at=stamp)
    hydrated = conversation_recorded_time.hydrate(stored[0])
    assert hydrated['arrival_at'] == stored[0]['created_at']
    result = conversations.conversation_card(hydrated)
    assert result['arrival_at'] is None
    assert 'clock' not in result


def test_detail_localization_matches_list_and_can_resume_a_utc_cursor(stored, monkeypatch):
    row, _ = stored
    stamp = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    row.update(created_at=stamp, started_at=stamp, arrival_at=stamp, updated_at=stamp, clock='frame')
    monkeypatch.setattr(
        conversations.mcp_conversation_pages, 'get_mcp_conversation_cards_page', lambda *a, **k: ([row], None)
    )
    zone = 'America/New_York'
    original = read(max_segments=1)
    assert original['conversation']['arrival_at'] == stamp
    resumed = read(max_segments=1, cursor=original['next_cursor'], timezone=zone)
    listed = conversations.get_conversations(OWNER, {'timezone': zone})['conversations'][0]
    assert resumed['conversation']['transcript_segments'][0]['id'] == 's1'
    for name in ('started_at', 'arrival_at', 'updated_at'):
        assert resumed['conversation'][name] == listed[name] == '2026-12-04T07:00:00-05:00'


def test_batch_timezone_preserves_detail_wire_budget_and_cursor(stored):
    row, _ = stored
    row['started_at'] = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    batch = mcp_sse.execute_tool(
        OWNER,
        'get_conversations_by_ids',
        {'conversation_ids': [CID], 'max_segments': 1, 'timezone': 'America/New_York', 'format': 'segments'},
    )
    item = batch['conversations'][0]
    assert item['conversation']['started_at'] == '2026-12-04T07:00:00-05:00'
    detail = read(max_segments=1, cursor=item['next_cursor'])
    assert detail['conversation']['transcript_segments'][0]['id'] == 's1'


def test_multipart_revision_passes_budget_to_overlay_and_propagates_exhaustion(monkeypatch):
    from utils.agent_capabilities import transcripts as agent_transcripts
    from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

    seen = {}

    def fake_load_overlay(uid, conversation_id, *, firestore_client=None, transaction=None, read_budget=None):
        seen['read_budget'] = read_budget
        raise ListReadBudgetExhausted('overlay budget exhausted')

    monkeypatch.setattr(agent_transcripts, 'load_overlay_document', fake_load_overlay)
    monkeypatch.setattr(
        conversations.conversations_db.transcript_multipart.Manifest,
        'parse',
        lambda raw: type('M', (), {'conversation_id': CID})(),
    )
    budget = ListReadBudget(deadline_monotonic=1.0, max_documents=10, route='mcp_conversations')
    with pytest.raises(ListReadBudgetExhausted):
        conversations.conversations_db._mcp_multipart_revision(
            OWNER,
            object(),
            CID,
            {'has_transcript_corrections': True},
            {'parts': []},
            budget=budget,
        )
    assert seen['read_budget'] is budget


def test_get_x_posts_schema_and_timezone_localization(monkeypatch):
    from utils.mcp_server.handlers import other as mcp_other
    from utils.mcp_server.registry import spec_for_tool

    spec = spec_for_tool('get_x_posts')
    assert spec is not None and 'timezone' in spec.input_schema['properties']
    stamp = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(
        mcp_other.x_posts_db,
        'get_x_posts',
        lambda uid, limit=50, kind=None: [{'id': 'p1', 'text': 'hi', 'kind': 'tweet', 'created_at': stamp}],
    )
    localized = mcp_other.get_x_posts(OWNER, {'timezone': 'America/New_York'})
    assert localized['posts'][0]['created_at'] == '2026-12-04T07:00:00-05:00'
    utc_default = mcp_other.get_x_posts(OWNER, {})
    assert utc_default['posts'][0]['created_at'] == stamp
