"""Every conversation read surface must retain and decay stamped batch captures."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import conversations, mcp_conversation_pages
from database.firestore_retry import FIRESTORE_NO_RETRY
from routers import developer, integration
from tests.unit.test_external_list_routes import routes
from tests.unit.test_sync_donor_tombstone_visibility import _install_listing
from utils.conversations import transcribing_hold
from utils.mcp_server.handlers import conversations as tools

_LIST_WITH_TRANSCRIPT = conversations.get_conversations_without_photos


def capture(overdue=False):
    now = datetime.now(timezone.utc)
    return {
        'id': 'capture',
        'created_at': now - timedelta(minutes=3),
        'started_at': now - timedelta(hours=25 if overdue else 0, seconds=45),
        'finished_at': now - timedelta(hours=25 if overdue else 0, seconds=20),
        'source': 'desktop',
        'status': 'completed',
        'discarded': False,
        'deleted': False,
        'has_content': True,
        'has_photos': False,
        'record_lane_owner': 'batch_live_v1',
        'home_transcription_pending_at': now - timedelta(hours=25 if overdue else 0),
        'home_transcription_deadline_at': now + timedelta(seconds=-1 if overdue else 7200),
        'transcript_segments': [],
        'structured': {'title': '', 'overview': '', 'category': 'other'},
    }


@pytest.mark.parametrize('overdue', [False, True])
@pytest.mark.parametrize('gate', ['on', 'off'])
def test_developer_transcript_list_uses_presentation_collector(routes, monkeypatch, overdue, gate):
    client, _, _, _ = routes
    row = capture(overdue)
    monkeypatch.setenv('HOME_TRANSCRIPTION_PRESENTATION_GATE', gate)
    monkeypatch.setattr(conversations, 'get_conversations_without_photos', _LIST_WITH_TRANSCRIPT)
    _install_listing(monkeypatch, {'capture': row})
    assert conversations.is_visible_conversation(row) is overdue
    result = client.get('/v1/dev/user/conversations?include_transcript=true')
    assert result.status_code == 200, result.text
    if gate == 'off':
        assert bool(result.json()) is overdue
        if overdue:
            assert result.json()[0]['structured']['title'] == ''
    else:
        assert result.json()[0]['structured']['title'] == ("Couldn't transcribe" if overdue else 'Transcribing…')
        assert result.json()[0]['transcript_included'] is True
    assert row['status'] == 'completed' and row['structured']['title'] == ''


@pytest.mark.parametrize('overdue', [False, True])
@pytest.mark.parametrize('gate', ['on', 'off'])
def test_integration_list_uses_presentation_collector(monkeypatch, overdue, gate):
    row = capture(overdue)
    monkeypatch.setenv('HOME_TRANSCRIPTION_PRESENTATION_GATE', gate)
    _install_listing(monkeypatch, {'capture': row})
    monkeypatch.setattr(integration, 'verify_api_key', lambda *a: True)
    monkeypatch.setattr(
        integration.apps_utils, 'get_available_app_by_id', lambda app_id, uid, **kw: {'id': app_id, 'name': 'test'}
    )
    monkeypatch.setattr(integration.redis_db, 'get_enabled_apps', lambda uid: ['app'])
    monkeypatch.setattr(integration.apps_utils, 'app_can_read_conversations', lambda app: True)
    monkeypatch.setattr(integration.media_disclosure, 'get_firestore_client', MagicMock())
    monkeypatch.setattr(integration.media_disclosure, 'deleted_ids', lambda *a, **kw: set())
    result = integration.get_conversations_via_integration(
        request=MagicMock(),
        app_id='app',
        uid='u',
        limit=10,
        offset=0,
        include_discarded=False,
        statuses=['completed'],
        start_date=None,
        end_date=None,
        max_transcript_segments=100,
        authorization='Bearer synthetic',
    )
    if gate == 'off':
        assert bool(result['conversations']) is overdue
        if overdue:
            assert result['conversations'][0]['structured']['title'] == ''
    else:
        wire = result['conversations'][0]
        assert wire['structured']['title'] == ("Couldn't transcribe" if overdue else 'Transcribing…')
        assert wire['status'] == ('completed' if overdue else 'processing')
    assert row['status'] == 'completed' and row['structured']['title'] == ''


def mcp_store(monkeypatch, row):
    monkeypatch.setattr(conversations.conversation_markers, 'deleted_ids', lambda uid, ids, **kwargs: set())
    monkeypatch.setattr(mcp_conversation_pages, 'deleted_ids', lambda uid, ids, **kwargs: set())
    monkeypatch.setattr(integration.media_disclosure, 'get_firestore_client', MagicMock())
    monkeypatch.setattr(integration.media_disclosure, 'has_markers', lambda *a, **k: False)
    monkeypatch.setattr(integration.media_disclosure, 'deleted_ids', lambda *a, **k: set())
    query = MagicMock()
    markers = MagicMock()
    owner = query.collection.return_value.document.return_value
    owner.collection.side_effect = {'conversations': query, 'deleted_conversations': markers}.__getitem__
    query.document.side_effect = lambda cid: SimpleNamespace(id=cid, path=f'users/u/conversations/{cid}')
    markers.document.side_effect = lambda cid: SimpleNamespace(id=cid, path=f'users/u/deleted_conversations/{cid}')
    for name in ('where', 'order_by', 'select', 'limit', 'offset', 'start_after'):
        getattr(query, name).return_value = query

    def document(fields):
        payload = {}
        for path in fields:
            value = row
            for part in path.split('.'):
                if not isinstance(value, dict) or part not in value:
                    break
                value = value[part]
            else:
                target = payload
                parts = path.split('.')
                for part in parts[:-1]:
                    target = target.setdefault(part, {})
                target[parts[-1]] = deepcopy(value)
        return SimpleNamespace(id='capture', exists=True, update_time=None, to_dict=lambda: deepcopy(payload))

    def get_all(refs, *, field_paths, retry, timeout):
        assert retry is FIRESTORE_NO_RETRY and timeout > 0
        card, marker = sorted(refs, key=lambda ref: ref.path)
        assert card.path == 'users/u/conversations/capture'
        assert marker.path == 'users/u/deleted_conversations/capture'
        snapshot = document(field_paths)
        snapshot.reference = card
        # BatchGet can return the missing marker before the card with the same ID.
        return [SimpleNamespace(id=marker.id, reference=marker, exists=False), snapshot]

    query.stream.side_effect = lambda **kwargs: [document(query.select.call_args.args[0])]
    query.get_all.side_effect = get_all
    monkeypatch.setattr(conversations, 'get_firestore_client', lambda: query)
    monkeypatch.setattr(mcp_conversation_pages, 'get_firestore_client', lambda: query)
    monkeypatch.setattr(mcp_conversation_pages, 'lever_enabled', lambda *a: False)
    return query


@pytest.mark.parametrize('overdue', [False, True])
@pytest.mark.parametrize('surface', ['list', 'offset', 'detail', 'batch', 'search'])
@pytest.mark.parametrize('gate', ['on', 'off'])
def test_hosted_mcp_projects_pending_and_overdue_captures(monkeypatch, overdue, surface, gate):
    row = capture(overdue)
    monkeypatch.setenv('HOME_TRANSCRIPTION_PRESENTATION_GATE', gate)
    query = mcp_store(monkeypatch, row)
    monkeypatch.setattr(tools, 'local_date_window', lambda *a, **k: (None, None, timezone.utc))
    if surface in ('list', 'offset'):
        # This store ignores Firestore offset, so the offset surface lists hidden rows too: the
        # Home filter otherwise counts the offset in listed rows and would skip the only card.
        offset = {'offset': 1, 'include_hidden': True} if surface == 'offset' else {}
        result = tools.get_conversations('u', {'limit': 2, **offset})
        wire = result['conversations'][0]
        fields = query.select.call_args.args[0]
    elif surface == 'detail':
        result = tools.get_conversation_by_id('u', {'conversation_id': 'capture'})
        wire = result['conversation']
        fields = query.get_all.call_args.kwargs['field_paths']
    elif surface == 'batch':
        result = tools.get_conversations_by_ids('u', {'conversation_ids': ['capture']})
        wire = result['conversations'][0]['conversation']
        fields = query.get_all.call_args.kwargs['field_paths']
    else:
        monkeypatch.setattr(tools, 'resolve_mcp_conversation_search_ids', lambda *a, **k: ['capture'])
        result = tools.search_conversations('u', {'query': 'topic'})
        wire = result['conversations'][0]
        fields = query.get_all.call_args.kwargs['field_paths']
    if gate == 'on':
        assert set(transcribing_hold.READ_FIELDS) <= set(fields)
        assert wire['structured']['title'] == ("Couldn't transcribe" if overdue else 'Transcribing…')
    else:
        assert 'home_transcription_deadline_at' not in fields
        assert wire['structured']['title'] == ''
    assert 'home_transcription_deadline_at' not in wire
    assert row['status'] == 'completed' and row['structured']['title'] == ''


@pytest.mark.parametrize('surface', ['list', 'detail'])
def test_hosted_mcp_heals_old_deadline_using_loaded_row(monkeypatch, surface):
    row = capture()
    now = datetime.now(timezone.utc)
    row.update(finished_at=now - timedelta(hours=3), home_transcription_deadline_at=now - timedelta(hours=1))
    query = mcp_store(monkeypatch, row)
    monkeypatch.setattr(tools, 'local_date_window', lambda *a, **k: (None, None, timezone.utc))
    if surface == 'list':
        wire = tools.get_conversations('u', {'limit': 2})['conversations'][0]
        assert query.stream.call_count == 1
        assert query.get_all.call_count == 0
    else:
        wire = tools.get_conversation_by_id('u', {'conversation_id': 'capture'})['conversation']
        assert query.get_all.call_count == 1
        assert query.stream.call_count == 0
    assert wire['structured']['title'] == 'Transcribing…'
