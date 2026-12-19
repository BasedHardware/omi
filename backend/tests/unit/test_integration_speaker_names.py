from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel

from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules

BACKEND = Path(__file__).resolve().parents[2]


def _module(name: str, **attrs) -> ModuleType:
    mod = ModuleType(name)
    mod.__dict__.update(attrs)
    return mod


def _pkg(name: str) -> AutoMockModule:
    mod = AutoMockModule(name)
    mod.__path__ = []
    return mod


def _sample_conversation(
    *,
    conversation_id: str = 'conv-1',
    is_locked: bool = False,
    segments: list[dict] | None = None,
) -> dict:
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    default_segments = [
        {
            'id': 'seg-1',
            'text': 'Hey Maya, did you move to Austin?',
            'speaker': 'SPEAKER_00',
            'speaker_id': 0,
            'is_user': True,
            'start': 0.0,
            'end': 2.0,
        },
        {
            'id': 'seg-2',
            'text': 'Yes, just last month.',
            'speaker': 'SPEAKER_01',
            'speaker_id': 1,
            'is_user': False,
            'person_id': 'person-maya',
            'start': 2.5,
            'end': 4.0,
        },
        {
            'id': 'seg-3',
            'text': 'Welcome to Texas.',
            'speaker': 'SPEAKER_02',
            'speaker_id': 2,
            'is_user': False,
            'start': 4.5,
            'end': 6.0,
        },
    ]
    return {
        'id': conversation_id,
        'created_at': now,
        'started_at': now,
        'finished_at': now,
        'source': 'omi',
        'status': 'completed',
        'discarded': False,
        'is_locked': is_locked,
        'structured': {
            'title': 'Catch-up with Maya',
            'overview': 'Talked about moving to Austin.',
            'category': 'personal',
        },
        'transcript_segments': deepcopy(default_segments if segments is None else segments),
    }


@pytest.fixture
def integration_env():
    people_lookup = MagicMock(return_value=[{'id': 'person-maya', 'name': 'Maya Lin'}])
    owner_lookup = MagicMock(return_value='Alex')
    get_conversations = MagicMock(return_value=[])
    get_conversations_by_id = MagicMock(return_value=[])
    search_conversations = MagicMock(
        return_value={'items': [], 'total_pages': 1, 'current_page': 1, 'per_page': 10}
    )

    conversations_pkg = _module('utils.conversations')
    conversations_pkg.__path__ = [str(BACKEND / 'utils/conversations')]
    models_pkg = _module('models')
    models_pkg.__path__ = [str(BACKEND / 'models')]

    stubs = {
        'database': _pkg('database'),
        'database._client': _module('database._client', db=object()),
        'database.apps': _module('database.apps', get_app_by_id_db=lambda app_id: {'id': app_id, 'name': 'Test App'}),
        'database.conversations': _module(
            'database.conversations',
            get_conversations=get_conversations,
            get_conversations_by_id=get_conversations_by_id,
        ),
        'database.redis_db': _module('database.redis_db', get_enabled_apps=lambda uid: ['app-1']),
        'database.action_items': AutoMockModule('database.action_items'),
        'database.folders': _module('database.folders', get_folders=lambda uid: []),
        'database.users': _module('database.users', get_people_by_ids=people_lookup),
        'database.auth': _module('database.auth', get_user_name=owner_lookup),
        'utils.apps': _module(
            'utils.apps',
            verify_api_key=lambda app_id, api_key: True,
            app_can_read_conversations=lambda app: True,
        ),
        'utils.memory': _pkg('utils.memory'),
        'utils.memory.memory_service': _module(
            'utils.memory.memory_service',
            MemoryService=MagicMock(),
            truncate_locked_memory_preview=lambda m: m,
        ),
        'utils.product_metrics': _module('utils.product_metrics', record_product_event=MagicMock()),
        'utils.app_integrations': _module('utils.app_integrations', trigger_external_integrations=MagicMock()),
        'utils.notification_dispatch': AutoMockModule('utils.notification_dispatch'),
        'utils.conversations.location': _module(
            'utils.conversations.location', get_google_maps_location=MagicMock(return_value=None)
        ),
        'utils.conversations.memories': _module(
            'utils.conversations.memories', process_external_integration_memory=MagicMock()
        ),
        'utils.conversations.process_conversation': _module(
            'utils.conversations.process_conversation', process_conversation=MagicMock()
        ),
        'utils.conversations.search': _module(
            'utils.conversations.search', search_conversations=search_conversations
        ),
        'utils.conversations.transcribing_hold': _module(
            'utils.conversations.transcribing_hold', project=lambda conv: conv
        ),
        'utils.conversations.summary_selection': _module(
            'utils.conversations.summary_selection',
            render_sections_markdown=MagicMock(return_value=''),
            select_primary_summary=MagicMock(),
        ),
        'utils.conversations.owner_attribution': _module(
            'utils.conversations.owner_attribution', speaker_role_projection=MagicMock(return_value=None)
        ),
        'utils.conversations.transcript_for_llm': _module(
            'utils.conversations.transcript_for_llm', owner_safe_transcript_segments=MagicMock(return_value=([], ''))
        ),
        'utils.other': _pkg('utils.other'),
        'utils.other.endpoints': _module('utils.other.endpoints', check_rate_limit_inline=MagicMock()),
        'utils.executors': AutoMockModule('utils.executors'),
        'utils.speakers.display_metrics': _module('utils.speakers.display_metrics', record_count_guard=MagicMock()),
        'models.memories': _module('models.memories', MemoryDB=type('MemoryDB', (BaseModel,), {})),
        'models.conversation': _module(
            'models.conversation',
            Conversation=type('Conversation', (BaseModel,), {}),
            SearchRequest=type('SearchRequest', (BaseModel,), {}),
            ExternalIntegrationCreateConversation=type('ExternalIntegrationCreateConversation', (BaseModel,), {}),
        ),
        'models.shared': _module('models.shared', EmptyResponse=type('EmptyResponse', (BaseModel,), {})),
        'models.app': _module('models.app', App=type('App', (BaseModel,), {})),
        'models.geolocation': _module('models.geolocation', Geolocation=type('Geolocation', (BaseModel,), {})),
        'models.other': _module('models.other', Person=object),
        'models.client_processing': _module('models.client_processing', PROJECTION_FAMILY_FIELDS=()),
        'models.note_claims': _module('models.note_claims', current_note_claims=lambda s: []),
        'models.transcript_segment': _module(
            'models.transcript_segment',
            TranscriptSegment=object,
            strip_grouping_internal_fields=lambda seg: seg,
        ),
        'models.conversation_photo': _module('models.conversation_photo', ConversationPhoto=object),
    }

    with stub_modules(stubs):
        load_module_fresh('utils.conversations.render', str(BACKEND / 'utils/conversations/render.py'))
        integration = load_module_fresh('routers.integration', str(BACKEND / 'routers/integration.py'))
        yield integration, get_conversations, get_conversations_by_id, search_conversations, people_lookup, owner_lookup


def test_list_conversations_populates_speaker_name(integration_env):
    integration, get_conversations, _, _, people_lookup, owner_lookup = integration_env
    get_conversations.return_value = [_sample_conversation()]

    result = integration.get_conversations_via_integration(
        request=MagicMock(),
        app_id='app-1',
        uid='uid-1',
        limit=10,
        offset=0,
        include_discarded=False,
        statuses=['completed'],
        start_date=None,
        end_date=None,
        max_transcript_segments=100,
        authorization='Bearer key',
    )

    segments = result['conversations'][0]['transcript_segments']
    assert [seg['speaker_name'] for seg in segments] == ['Alex', 'Maya Lin', 'Speaker A']
    assert segments[1]['person_id'] == 'person-maya'
    people_lookup.assert_called_once_with('uid-1', ['person-maya'])
    owner_lookup.assert_called_once_with('uid-1', use_default=False)


def test_search_conversations_populates_speaker_name(integration_env):
    integration, _, get_conversations_by_id, search_conversations, people_lookup, _ = integration_env
    search_conversations.return_value = {
        'items': [{'id': 'conv-1'}],
        'total_pages': 1,
        'current_page': 1,
        'per_page': 10,
    }
    get_conversations_by_id.return_value = [_sample_conversation()]

    result = integration.search_conversations_via_integration(
        request=MagicMock(),
        app_id='app-1',
        uid='uid-1',
        search_request=MagicMock(
            query='Austin',
            page=1,
            per_page=10,
            include_discarded=False,
            start_date=None,
            end_date=None,
        ),
        max_transcript_segments=100,
        authorization='Bearer key',
    )

    segments = result['conversations'][0]['transcript_segments']
    assert [seg['speaker_name'] for seg in segments] == ['Alex', 'Maya Lin', 'Speaker A']
    people_lookup.assert_called_once_with('uid-1', ['person-maya'])


def test_locked_conversation_does_not_lookup_or_leak_speaker_names(integration_env):
    integration, get_conversations, _, _, people_lookup, owner_lookup = integration_env
    get_conversations.return_value = [_sample_conversation(is_locked=True)]

    result = integration.get_conversations_via_integration(
        request=MagicMock(),
        app_id='app-1',
        uid='uid-1',
        limit=10,
        offset=0,
        include_discarded=False,
        statuses=['completed'],
        start_date=None,
        end_date=None,
        max_transcript_segments=100,
        authorization='Bearer key',
    )

    assert result['conversations'][0]['transcript_segments'] == []
    people_lookup.assert_not_called()
    owner_lookup.assert_not_called()


def test_max_transcript_segments_zero_skips_speaker_lookup(integration_env):
    integration, get_conversations, _, _, people_lookup, owner_lookup = integration_env
    get_conversations.return_value = [_sample_conversation()]

    result = integration.get_conversations_via_integration(
        request=MagicMock(),
        app_id='app-1',
        uid='uid-1',
        limit=10,
        offset=0,
        include_discarded=False,
        statuses=['completed'],
        start_date=None,
        end_date=None,
        max_transcript_segments=0,
        authorization='Bearer key',
    )

    assert result['conversations'][0]['transcript_segments'] == []
    people_lookup.assert_not_called()
    owner_lookup.assert_not_called()


def test_malformed_transcript_segment_skips_bad_conversation(integration_env):
    integration, get_conversations, _, _, people_lookup, _ = integration_env
    malformed = _sample_conversation(conversation_id='conv-bad')
    malformed['transcript_segments'] = ['not-a-dict']
    valid = _sample_conversation(conversation_id='conv-good')
    get_conversations.return_value = [malformed, valid]

    result = integration.get_conversations_via_integration(
        request=MagicMock(),
        app_id='app-1',
        uid='uid-1',
        limit=10,
        offset=0,
        include_discarded=False,
        statuses=['completed'],
        start_date=None,
        end_date=None,
        max_transcript_segments=100,
        authorization='Bearer key',
    )

    assert [conv['id'] for conv in result['conversations']] == ['conv-good']
    segments = result['conversations'][0]['transcript_segments']
    assert [seg['speaker_name'] for seg in segments] == ['Alex', 'Maya Lin', 'Speaker A']
    people_lookup.assert_called_once_with('uid-1', ['person-maya'])


def test_max_transcript_segments_truncates_before_people_lookup(integration_env):
    integration, get_conversations, _, _, people_lookup, owner_lookup = integration_env
    get_conversations.return_value = [_sample_conversation()]

    result = integration.get_conversations_via_integration(
        request=MagicMock(),
        app_id='app-1',
        uid='uid-1',
        limit=10,
        offset=0,
        include_discarded=False,
        statuses=['completed'],
        start_date=None,
        end_date=None,
        max_transcript_segments=1,
        authorization='Bearer key',
    )

    segments = result['conversations'][0]['transcript_segments']
    assert len(segments) == 1
    assert segments[0]['speaker_name'] == 'Alex'
    people_lookup.assert_not_called()
    owner_lookup.assert_called_once_with('uid-1', use_default=False)


def test_preserve_api_values_uses_developer_api_fallbacks(integration_env):
    integration, get_conversations, _, _, people_lookup, owner_lookup = integration_env
    owner_lookup.return_value = None
    get_conversations.return_value = [
        _sample_conversation(
            segments=[
                {
                    'id': 'seg-1',
                    'text': 'Hello',
                    'is_user': True,
                    'speaker_id': 0,
                    'start': 0.0,
                    'end': 1.0,
                },
                {
                    'id': 'seg-2',
                    'text': 'Who is there?',
                    'is_user': False,
                    'start': 1.0,
                    'end': 2.0,
                },
            ]
        )
    ]

    result = integration.get_conversations_via_integration(
        request=MagicMock(),
        app_id='app-1',
        uid='uid-1',
        limit=10,
        offset=0,
        include_discarded=False,
        statuses=['completed'],
        start_date=None,
        end_date=None,
        max_transcript_segments=100,
        authorization='Bearer key',
    )

    segments = result['conversations'][0]['transcript_segments']
    assert [seg['speaker_name'] for seg in segments] == ['User', 'Unknown speaker']
    people_lookup.assert_not_called()
