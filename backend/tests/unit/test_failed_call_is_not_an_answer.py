"""An outage must not be told to a person as an answer: "no such contact", "nothing found", "link expired"."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

import database.chat as chat_db
import database.redis_db as redis_db
import routers.conversations as conversations_router
import routers.payment as payment
import utils.chat as chat_utils
import utils.imports.transcript_files as transcript_files
import utils.media.video_upload as video_upload
import utils.memory.vector_search_service as memory_search
import utils.other.storage as storage
import utils.retrieval.tool_services.conversations as conversation_search
import utils.retrieval.tools.calendar_tools as calendar_tools
import utils.sync.playback as playback
import utils.task_integrations_ops as task_ops
import utils.wrapped.generate_2025 as wrapped
from utils.messaging.adapters import media
from utils.retrieval.google_transport import GoogleAPIError

UID = 'user-1'


# --- calendar contacts ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_expired_token_is_refreshed_before_a_contact_is_called_missing(monkeypatch):
    used = []

    async def resolve(token, _attendee):
        used.append(token)
        if token == 'expired':
            raise GoogleAPIError(401, 'expired')
        return 'sam@example.com'

    monkeypatch.setattr(calendar_tools, 'resolve_attendee_to_email', resolve)
    monkeypatch.setattr(calendar_tools, 'refresh_google_token', AsyncMock(return_value='fresh'))

    assert await calendar_tools._resolve_attendees(UID, {}, 'expired', ['Sam']) == ('fresh', ['sam@example.com'])
    assert used == ['expired', 'fresh']


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [401, 500, 503])
async def test_a_failed_contacts_search_is_not_an_unknown_contact(monkeypatch, status):
    response = SimpleNamespace(status_code=status, text='down', json=lambda: {})
    monkeypatch.setattr(
        calendar_tools, 'get_auth_client', lambda: SimpleNamespace(get=AsyncMock(return_value=response))
    )

    with pytest.raises(GoogleAPIError):
        await calendar_tools.search_google_contacts('token', 'Sam')


@pytest.mark.asyncio
async def test_no_match_in_either_search_is_still_an_unknown_contact(monkeypatch):
    response = SimpleNamespace(status_code=200, text='', json=lambda: {'results': []})
    monkeypatch.setattr(
        calendar_tools, 'get_auth_client', lambda: SimpleNamespace(get=AsyncMock(return_value=response))
    )

    assert await calendar_tools.search_google_contacts('token', 'Sam') is None


# --- search with the keyword index as the only source -----------------------------------------


def _index_down(*_args, raise_on_error=False, **_kwargs):
    if raise_on_error:
        raise TimeoutError('index did not answer')
    return []


def test_a_conversation_search_outage_is_not_no_conversations_found(monkeypatch):
    monkeypatch.setattr(conversation_search, 'keyword_search_conversation_ids', _index_down)
    monkeypatch.setattr(conversation_search, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(conversation_search.vector_db, 'query_vectors', lambda **_k: [])
    monkeypatch.setattr(
        conversation_search,
        'search_chat_transcript_chunks',
        lambda *_a, **_k: SimpleNamespace(conversation_ids=[], searched=False),
    )

    answer = conversation_search.search_conversations_text(uid=UID, query='harbour')

    assert answer.startswith('Error')
    assert 'No conversations found' not in answer


def test_a_memory_search_outage_is_not_no_memories(monkeypatch):
    monkeypatch.setattr(memory_search, 'keyword_search_memory_ids', _index_down)
    query = memory_search._lexical_memory_candidate_query(db_client=None, required_projection_commit_id='p-1')

    with pytest.raises(TimeoutError):
        query(UID, 'harbour', mode=memory_search.SearchMode.default, limit=5)


# --- recordings -------------------------------------------------------------------------------


@pytest.fixture
def two_chunks(monkeypatch):
    """Two stored chunks; the second is whatever the test says."""
    second = {}
    bucket = MagicMock()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda *_a: bucket))
    monkeypatch.setattr(
        storage,
        'list_audio_chunks',
        lambda *_a, **_k: [
            {'timestamp': ts, 'path': f'chunks/{UID}/c1/{ts:.3f}.bin', 'size': 32000} for ts in (100.0, 101.0)
        ],
    )

    def download(_bucket, path, *_a, **_k):
        if '101.000' not in path:
            return b'\x01\x01' * 16000 if path.endswith('.bin') else None
        if isinstance(second['pcm'], Exception):
            raise second['pcm']
        return second['pcm']

    monkeypatch.setattr(storage, 'download_and_decode_chunk_blob', download)
    return second


def test_words_storage_did_not_return_are_not_stored_as_silence(two_chunks):
    two_chunks['pcm'] = TimeoutError('storage did not answer')
    with pytest.raises(TimeoutError):
        playback._merge_playback_sources(UID, 'c1', [100.0, 101.0], None)


def test_a_chunk_that_is_gone_still_plays_the_rest(two_chunks):
    two_chunks['pcm'] = None
    assert b'\x01\x01' * 16000 in playback._merge_playback_sources(UID, 'c1', [100.0, 101.0], None)


# --- video speech -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    'provider, expected',
    [
        (MagicMock(side_effect=TimeoutError('no reply')), media.SPEECH_UNAVAILABLE),
        (MagicMock(return_value=('', 'en')), ''),
    ],
    ids=['outage', 'silent-clip'],
)
def test_a_clip_nobody_transcribed_is_not_a_silent_clip(monkeypatch, provider, expected):
    monkeypatch.setattr(chat_utils, 'resolve_voice_message_language', lambda *_a: 'en')
    monkeypatch.setattr(chat_utils, 'transcribe_pcm_bytes', provider)
    monkeypatch.setattr(media, 'decode_audio_file', lambda _path: b'\x00\x00' * 1600)

    assert video_upload._transcribe_file('clip.mp4', UID) == expected


# --- year in review, imports, tasks -----------------------------------------------------------


def test_an_ai_outage_is_not_a_made_up_year(monkeypatch):
    monkeypatch.setattr(wrapped, '_build_conversations_context', lambda *_a, **_k: 'context')
    down = MagicMock(side_effect=TimeoutError('no reply'))
    monkeypatch.setattr(wrapped, 'get_llm', lambda *_a, **_k: SimpleNamespace(invoke=down, stream=down))
    helpers = [name for name in vars(wrapped) if name.endswith('_with_llm')]
    assert len(helpers) == 9

    for name in helpers:
        helper = getattr(wrapped, name)
        with pytest.raises(TimeoutError):
            helper([], {}) if name == '_determine_archetype_with_llm' else helper([])


def test_an_import_does_not_go_ahead_without_the_names_it_could_not_read(monkeypatch):
    monkeypatch.setattr(transcript_files.users_db, 'get_people', MagicMock(side_effect=TimeoutError('no answer')))
    with pytest.raises(TimeoutError):
        transcript_files.load_people_names(UID)


@pytest.mark.asyncio
async def test_google_tasks_connected_without_a_list_uses_the_default_one(monkeypatch):
    response = SimpleNamespace(status_code=200, text='', json=lambda: {'id': 'g-1'})
    client = SimpleNamespace(post=AsyncMock(return_value=response))

    async def with_token(_uid, _app, integration, post, client, **_kwargs):
        return await post(client, integration['access_token']), integration, None

    monkeypatch.setattr(task_ops, 'perform_request_with_token_retry', with_token)
    result = await task_ops.create_task_internal(
        uid=UID,
        app_key='google_tasks',
        integration={'connected': True, 'access_token': 'token', 'expires_at': '2999-01-01T00:00:00+00:00'},
        title='Book the table',
        description=None,
        due_date=None,
        client=client,
    )

    assert result['success'] is True
    assert '/lists/@default/tasks' in client.post.await_args.args[0]


# --- links, sign-in, chat, subscriptions ------------------------------------------------------


@pytest.mark.parametrize(
    'call',
    [
        lambda: redis_db.set_auth_session('s', {}),
        lambda: redis_db.consume_auth_session('s'),
        lambda: redis_db.set_auth_code('c', 't'),
        lambda: redis_db.consume_auth_code('c'),
        lambda: redis_db.get_task_share('t'),
        lambda: redis_db.get_chat_share('t'),
    ],
    ids=['save-session', 'take-session', 'save-code', 'take-code', 'task-link', 'chat-link'],
)
def test_a_store_outage_is_not_an_expired_link(monkeypatch, call):
    down = MagicMock(side_effect=ConnectionError('store down'))
    monkeypatch.setattr(redis_db, 'r', SimpleNamespace(get=down, set=down, getdel=down))
    with pytest.raises(ConnectionError):
        call()


def test_an_unknown_subscription_is_not_no_subscription(monkeypatch):
    monkeypatch.setattr(payment, 'find_app_subscription', lambda *_a, **_k: None)
    monkeypatch.setattr(payment.apps_db, 'get_paid_app_subscription_ids', lambda *_a: [])
    monkeypatch.setattr(
        payment.stripe_utils, 'find_app_subscription_ids', MagicMock(side_effect=TimeoutError('stripe down'))
    )
    with pytest.raises(HTTPException) as error:
        payment.get_app_subscription('app', uid=UID)
    assert error.value.status_code == 503


# --- chat and tasks of a conversation ---------------------------------------------------------


class _Refusing:
    """A document store whose reads work and whose writes do not."""

    def __init__(self, row):
        snapshot = SimpleNamespace(id='m1', exists=True, to_dict=lambda: dict(row))
        self.get = lambda *_a, **_k: snapshot
        self.stream = lambda *_a, **_k: iter([snapshot])
        self.update = self.commit = MagicMock(side_effect=TimeoutError('write refused'))
        self.set = lambda *_a, **_k: None

    def __getattr__(self, _name):
        return lambda *_a, **_k: self


@pytest.mark.parametrize(
    'write',
    [lambda: chat_db.report_message(UID, 'm1'), lambda: chat_db.update_message_rating(UID, 'm1', 1)],
    ids=['report', 'rating'],
)
def test_a_refused_chat_write_is_not_reported_as_done_or_missing(monkeypatch, write):
    monkeypatch.setattr(chat_db, 'db', _Refusing({'id': 'm1', 'chat_session_id': 's1'}))
    monkeypatch.setattr(chat_db, 'invalidate_sessions', lambda *_a: None)
    with pytest.raises(TimeoutError):
        write()


@pytest.fixture
def conversation_tasks(monkeypatch):
    stored = {'id': 'c1', 'structured': {'action_items': [{'description': 'Old', 'completed': False}]}}
    item = SimpleNamespace(description='Old', completed=False, target_task_id=None, created_at='2026-01-01')
    item.model_dump = lambda: dict(description=item.description, completed=item.completed)
    embedded = MagicMock()
    down = MagicMock(side_effect=TimeoutError('write refused'))
    monkeypatch.setattr(conversations_router, '_get_valid_conversation_by_id', lambda *_a: stored)
    monkeypatch.setattr(
        conversations_router,
        'deserialize_conversation',
        lambda _c: SimpleNamespace(structured=SimpleNamespace(action_items=[item])),
    )
    monkeypatch.setattr(conversations_router.conversations_db, 'update_conversation_action_items', embedded)
    tasks = conversations_router.action_items_db
    monkeypatch.setattr(
        tasks, 'get_action_items_by_conversation', lambda *_a: [{'id': 't1', 'description': 'Old', 'due_at': None}]
    )
    for name in ('update_action_item', 'mark_action_item_completed', 'delete_action_item'):
        monkeypatch.setattr(tasks, name, down)
    return embedded


@pytest.mark.parametrize('change', ['complete', 'rename', 'delete'])
def test_a_task_that_did_not_change_is_not_reported_as_changed(conversation_tasks, change):
    routes = conversations_router
    calls = {
        'complete': lambda: routes.set_action_item_status(SimpleNamespace(items_idx=[0], values=[True]), 'c1', uid=UID),
        'rename': lambda: routes.update_action_item_description(
            'c1', SimpleNamespace(old_description='Old', description='New'), uid=UID
        ),
        'delete': lambda: routes.delete_action_item(SimpleNamespace(description='Old'), 'c1', uid=UID),
    }
    with pytest.raises(TimeoutError):
        calls[change]()
    if change == 'rename':
        conversation_tasks.assert_not_called()  # a repeat can still find the old wording
