"""Every place an owner reads notes: free hides the old one, paying shows it again unchanged. A shared link never hides.

Each surface runs its real route or tool over stored rows held in ``world.rows``. The database functions under it
return copies, as Firestore does, so a change to a stored row would fail the final comparison.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable
from unittest.mock import MagicMock

from fastapi import HTTPException, Request, Response
from langchain_core.runnables import RunnableConfig
import pytest

from database import conversations as conversations_db
from database import (
    conversation_tombstones,
    free_history as free_history_db,
    home_feed as compact_home,
    legal_holds,
    redis_db,
    users as users_db,
    vector_db,
)
from dependencies import ApiKeyAuth
from models.conversation import SearchRequest
from models.conversation_enums import ConversationVisibility
from routers import (
    conversation_tasks,
    conversations as app_routes,
    developer,
    episodes,
    folders,
    integration,
    mcp_sse,
    screen_frames,
    sync,
)
from tests.unit.test_data_export_cursor_pagination import _Firestore  # pyright: ignore[reportPrivateUsage]
from utils import developer_item_reads, omi_flags
from utils.conversations import history_gate, media_disclosure, paid_lock_recovery, shared_chat, transcript_chunks
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import conversations as mcp_handlers, transcripts as mcp_transcripts
from utils.retrieval.tool_services import transcript_search
from utils.retrieval.tools import conversation_tools

UID = 'owner-1'
NOW = datetime.now(timezone.utc)
FREE = {'subscription': {'plan': 'basic', 'status': 'active'}}
PAID = {
    'subscription': {
        'plan': 'unlimited',
        'status': 'active',
        'current_period_end': int((NOW + timedelta(days=30)).timestamp()),
    }
}
TRIAL = {'subscription': {**PAID['subscription'], 'plan': 'plus', 'trial_end': int(NOW.timestamp()) + 86400}}
GRANT = {**FREE, 'subscription_promo': {'plan': 'plus', 'status': 'active', 'expires_at': NOW + timedelta(days=90)}}


def stored(cid, days, word) -> dict[str, Any]:
    at = NOW - timedelta(days=days)
    return {
        'id': cid,
        'created_at': at,
        'started_at': at,
        'finished_at': at + timedelta(minutes=5),
        'updated_at': at,
        'status': 'completed',
        'source': 'omi',
        'language': 'en',
        'visibility': 'shared',
        'discarded': False,
        'screenshot_sharing_enabled': True,
        'structured': {
            'title': f'{word} title',
            'overview': f'{word} overview',
            'emoji': '🧠',
            'category': 'work',
            'action_items': [{'description': f'{word} task', 'completed': False}],
            'events': [],
        },
        'transcript_segments': [
            {
                'id': 's1',
                'text': f'{word} words zebra',
                'speaker': 'SPEAKER_00',
                'speaker_id': 0,
                'is_user': True,
                'person_id': None,
                'start': 0.0,
                'end': 4.0,
            }
        ],
        'apps_results': [{'app_id': 'a', 'content': f'{word} app'}],
        'audio_files': [
            {'id': 'audio-1', 'uid': UID, 'conversation_id': cid, 'chunk_timestamps': [1.0], 'duration': 4}
        ],
        'photos': [],
        'geolocation': None,
    }


class World:
    patch: Callable[..., None]

    def __init__(self):
        self.rows = {'old': stored('old', 40, 'Ancient'), 'new': stored('new', 2, 'Fresh')}
        self.user = FREE
        self.rule = True
        self.told = NOW - timedelta(days=8)
        self.starts = NOW - timedelta(days=1)
        self.stage = 'hide'
        self.devices = [('ios', '1.0.700+1')]
        self.account_reads = 0

    def list(self, *_args, start_date=None, **_kwargs):
        rows = sorted(self.rows.values(), key=lambda row: row['created_at'], reverse=True)
        return deepcopy([row for row in rows if start_date is None or row['created_at'] >= start_date])

    def by_ids(self, _uid, ids, *_args, **_kwargs):
        return deepcopy([self.rows[cid] for cid in ids if cid in self.rows])

    def one(self, _uid, cid, *_args, **_kwargs):
        return deepcopy(self.rows.get(cid))

    def index(self, start=None):
        """A keyword or vector index: it knows both notes and honours the date filter it is given."""
        return [row['id'] for row in self.list() if start is None or row['created_at'].timestamp() >= start]


@pytest.fixture
def world(monkeypatch, nothing_deleted):
    state = World()

    def snapshot():
        rule = omi_flags.FlagRule(
            history_gate.FLAG_KEY,
            active=True,
            rollout_percentage=100,
            payload='{"days":30,"audience":"all_free","stage":"hide","starts_on":"2026-12-01","min_version":{"ios":"1.0.700"}}'.replace(
                'hide', state.stage
            ),
        )
        return omi_flags.Snapshot(rules={history_gate.FLAG_KEY: rule} if state.rule else {})

    def account(uid, fields, **_kwargs):
        state.account_reads += 1
        doc: dict[str, Any] = {
            'free_history_notice_at': state.told,
            'free_history_starts_at': state.starts,
            **deepcopy(state.user),
        }
        sub = users_db.Subscription(**doc['subscription']) if 'subscription' in doc else None
        return sub, {name: doc.get(name) for name in fields}

    def patch(target, **values):
        for name, value in values.items():
            monkeypatch.setattr(target, name, value)

    patch(omi_flags, snapshot=snapshot, snapshot_age_seconds=lambda: 1.0)
    patch(users_db, get_existing_user_subscription_and_fields=account, get_people_by_ids=lambda *_a, **_k: [])
    patch(free_history_db, get_app_versions=lambda _uid: state.devices)
    patch(
        conversations_db,
        get_conversations=state.list,
        get_conversations_without_photos=state.list,
        get_conversations_by_id=state.by_ids,
        get_conversations_by_id_without_photos=state.by_ids,
        get_mcp_conversations_by_id=state.by_ids,
        get_conversation=state.one,
        prepare_conversation_for_read=lambda row, *_a, **_k: row,
    )
    patch(conversation_tombstones, is_deleted=lambda *_a, **_k: False)
    patch(media_disclosure, is_visible=lambda *_a, **_k: True, pairing_allows=lambda *_a, **_k: True)
    patch(media_disclosure, project_card=lambda _uid, _cid, row, **_k: row)
    patch(redis_db, get_conversation_uid=lambda _cid: UID)
    patch(paid_lock_recovery.PaidLockRecovery, heal=lambda *_a, **_k: None)
    state.patch = patch
    return state


def text(value):
    if hasattr(value, 'model_dump'):
        value = value.model_dump()
    elif isinstance(value, list):
        value = [item.model_dump() if hasattr(item, 'model_dump') else item for item in value]
    elif isinstance(value, dict):
        value = {key: json.loads(text(item)) if isinstance(item, list) else item for key, item in value.items()}
    return json.dumps(value, default=str, sort_keys=True)


def refused(call):
    try:
        return text(call())
    except HTTPException as error:
        return f'refused {error.status_code} {error.headers and error.headers.get("X-Omi-Lock-Reason")}'
    except (ToolExecutionError, shared_chat.SharedConversationUnavailable) as error:
        return f'refused {error}'


def app_list(world):
    return app_routes.get_conversations(
        limit=100, offset=0, statuses='completed', include_discarded=False, sources=None, start_date=None,
        end_date=None, folder_id=None, starred=None, uid=UID,
    )  # fmt: skip


def app_folder(world):
    world.patch(folders.folders_db, get_folder=lambda *_a: {'id': 'f'}, get_conversations_in_folder=world.list)
    return folders.get_folder_conversations(folder_id='f', limit=100, offset=0, include_discarded=False, uid=UID)


def app_home(world):
    cards = [
        {
            'id': row['id'], 'title': row['structured']['title'], 'preview': row['structured']['overview'],
            'emoji': '🧠', 'created_at': row['created_at'], 'is_locked': False, 'summary_available': True,
        }
        for row in world.list()
    ]  # fmt: skip
    world.patch(episodes, home_feed_enabled=lambda *_a: True)
    world.patch(compact_home, feed=lambda *_a, **_k: {'items': cards, 'next_cursor': None})
    items = compact_home.feed(UID)['items']
    assert isinstance(items, list)
    return episodes.history_gate.home_cards(UID, items)


def app_detail(world):
    return app_routes._get_valid_conversation_by_id(  # pyright: ignore[reportPrivateUsage]
        UID, 'old', follow_sync_bridge=True
    )


def app_search(world, query='zebra'):
    def index(**kwargs):
        ids = world.index(kwargs['start_date'])
        return {'items': [{'id': cid} for cid in ids], 'total_pages': 1, 'current_page': 1, 'per_page': 10}

    world.patch(app_routes, search_conversations=index)
    world.patch(vector_db, index=None)
    page = app_routes._search_conversation_page(  # pyright: ignore[reportPrivateUsage]
        SearchRequest(query=query), UID, None, None
    )
    return asyncio.run(page)['items']


def app_tasks_page(world):
    async def run(_uid, _data, *, browse_page, **_kwargs):
        rows, more = await browse_page(None, 'scope')
        assert more is (len(rows) == len(world.rows)), 'the readable list ends at the first hidden note'
        return {'items': [row for _, row in rows], 'partial': False}

    links = SimpleNamespace(browse_candidate_page=lambda *_a, **_k: ([(row['id'], row) for row in world.list()], True))
    world.patch(conversation_tasks, task_conversation_page=run, conversation_task_links=links)
    data = conversation_tasks.TaskConversationPageRequest()
    request = Request({'type': 'http', 'path': '/x', 'headers': []})
    return asyncio.run(conversation_tasks.conversations_with_tasks(data, request, uid=UID))['items']


def audio(world):
    world.patch(sync, audio_allowed=lambda *_a: True)
    world.patch(sync.sync_playback, get_audio_signed_urls=lambda *_a, **_k: {'audio_files': ['Ancient']})
    world.patch(sync.sync_playback, precache_audio_files=lambda *_a, **_k: {'status': 'Ancient'})
    calls = (sync.precache_conversation_audio_endpoint, sync.get_audio_signed_urls_endpoint)
    answers = [refused(lambda: call('old', uid=UID)) for call in calls]
    assert len({'Ancient' in answer for answer in answers}) == 1
    return answers


def shared_link(world):
    world.patch(app_routes, account_deletion_blocks_user_work=lambda _uid: False, deleted_ids=lambda *_a: set())
    return app_routes.get_shared_conversation_by_id('old', Response())


def shared_link_chat(world):
    return shared_chat.resolve_shared_public_conversation(
        'old', owner_lookup=lambda _cid: UID, conversation_lookup=world.one
    ).conversation


def shared_link_screenshots(world):
    world.patch(screen_frames, account_deletion_blocks_user_work=lambda _uid: False)
    world.patch(screen_frames.users_db, get_meeting_note_screenshots_enabled=lambda _uid: True)
    world.patch(screen_frames.conversation_tombstones, is_deleted=lambda *_a: False)
    frames = screen_frames.EMPTY_FRAME_SET.model_copy(update={'revision': 7})
    world.patch(screen_frames.enforcement, build_frame_set_response=lambda *_a, **_k: frames)
    revision = screen_frames.get_shared_conversation_screenshots('old').revision
    return 'Ancient' if revision == 7 else 'empty'


def mcp_list(world):
    pages = mcp_handlers.mcp_conversation_pages
    world.patch(pages, get_mcp_conversation_cards_page=lambda *_a, **_k: (world.list(), None))
    return mcp_sse.execute_tool(UID, 'get_conversations', {'include_transcript': True})


def mcp_detail(world):
    return mcp_sse.execute_tool(UID, 'get_conversation_by_id', {'conversation_id': 'old'})


def mcp_search(world):
    world.patch(mcp_handlers, pinecone_enabled=lambda: False)
    world.patch(mcp_handlers, keyword_search_conversation_ids=lambda *_a, **kwargs: world.index(kwargs['start_date']))
    return mcp_sse.execute_tool(UID, 'search_conversations', {'query': 'zebra'})


def scan(world):
    def read(_uid, _query, *, not_before=None, start_date=None, **_kwargs):
        rows = world.list(start_date=not_before or start_date)
        return transcript_search.TranscriptScanPage(
            [transcript_search.TranscriptScanRow(row, 'cursor') for row in rows], exhausted=True
        )

    return read


def mcp_transcript_search(world):
    world.patch(mcp_transcripts, read_transcript_search_page=scan(world))
    return mcp_sse.execute_tool(UID, 'search_transcripts', {'query': 'zebra'})


CONFIG: RunnableConfig = {'configurable': {'user_id': UID, 'user_timezone': 'UTC', 'conversations_collected': []}}


def chat_list(world):
    return conversation_tools.get_conversations_tool.invoke({'limit': 10, 'include_transcript': True}, config=CONFIG)


def chat_search(world):
    def vectors(*_args, starts_at=None, **_kwargs):
        return world.index(starts_at)

    world.patch(vector_db, query_vectors=vectors)
    return conversation_tools.search_conversations_tool.invoke({'query': 'zebra'}, config=CONFIG)


def chat_transcript_search(world):
    world.patch(transcript_search, read_transcript_search_page=scan(world))
    return transcript_search.search_saved_transcripts_text(UID, 'zebra')


def chat_transcript_chunks(world):
    rows = [{'conversation_id': cid, 'chunk_index': 0} for cid in world.rows]
    return transcript_chunks.hydrate_chunk_texts(UID, rows)


def developer_list(world):
    auth = ApiKeyAuth(UID, scopes=None)
    world.patch(developer, check_conversation_transcript_read_limit=lambda *_a, **_k: None)
    world.patch(developer, _audit_developer_read=lambda **_k: None, populate_folder_names=lambda *_a, **_k: None)
    return developer.get_conversations(include_transcript=True, folder_id=None, starred=None, uid=auth)


def developer_detail(world):
    return developer_item_reads.read_conversation_item(
        'old', True, SimpleNamespace(uid=UID), None, conversations_db=conversations_db, cache_client=MagicMock(),
        check_transcript=MagicMock(), populate_speaker_names=MagicMock(), populate_folder_names=MagicMock(),
        audit=MagicMock(),
    )  # fmt: skip


def developer_ask(world):
    def index(*_args, start_date=None, **_kwargs):
        return {'items': [{'id': cid} for cid in world.index(start_date)]}

    world.patch(developer, search_conversations=index, qa_rag=lambda _uid, _q, context, **_k: context)
    return developer.ask_conversations(developer.DeveloperAskRequest(question='zebra'), uid=UID)


def integration_access(world):
    world.patch(integration, verify_api_key=lambda *_a: True)
    world.patch(
        integration.redis_db,
        get_enabled_apps=lambda _uid: ['app'],
        get_app_grants=lambda _uid, ids: {app_id: set() for app_id in ids},
    )
    world.patch(
        integration.apps_utils,
        get_available_app_by_id=lambda _app, _uid, fresh=False: {'id': 'app'},
        app_can_read_conversations=lambda _app: True,
    )
    world.patch(integration, require_account_open_to_apps=lambda _uid: None)
    world.patch(integration, check_rate_limit_inline=lambda *_a, **_kw: None)
    world.patch(integration.media_disclosure, visible_cards=lambda _uid, rows, *, for_search=False: rows)


def integration_list(world):
    integration_access(world)
    return integration.get_conversations_via_integration(
        request=MagicMock(), app_id='app', uid=UID, limit=100, offset=0, include_discarded=False, statuses=[],
        start_date=None, end_date=None, max_transcript_segments=100, authorization='Bearer k',
    )['conversations']  # fmt: skip


def integration_search(world):
    integration_access(world)
    world.patch(
        integration,
        search_conversations=lambda **kwargs: {
            'items': [{'id': cid} for cid in world.index(kwargs['start_date'])],
            'total_pages': 1,
            'current_page': 1,
            'per_page': 10,
        },
    )
    return integration.search_conversations_via_integration(
        MagicMock(), 'app', UID, integration.SearchRequest(query='zebra'), 100, 'Bearer k'
    )['conversations']


SURFACES = [
    app_list, app_folder, app_home, app_detail, app_search, app_tasks_page, audio,
    mcp_list, mcp_detail, mcp_search, mcp_transcript_search,
    chat_list, chat_search, chat_transcript_search, chat_transcript_chunks,
    developer_list, developer_detail, developer_ask, integration_list, integration_search,
]  # fmt: skip


@pytest.mark.parametrize('surface', SURFACES, ids=lambda surface: surface.__name__)
def test_hidden_while_free_and_back_unchanged_after_paying(surface, world):
    before = deepcopy(world.rows)

    world.rule = False
    original = refused(lambda: surface(world))
    assert 'Ancient' in original, 'the surface must show the old note today'
    assert world.account_reads == 0, 'without the rule nothing extra is read'

    world.rule = True
    hidden = refused(lambda: surface(world))
    assert 'Ancient' not in hidden
    assert ('Fresh' in hidden) == ('Fresh' in original), 'recent notes stay'
    assert world.rows == before

    for user in (PAID, TRIAL, GRANT):
        world.user = user
        assert refused(lambda: surface(world)) == original
    assert world.rows == before


@pytest.mark.parametrize('surface', [shared_link, shared_link_chat, shared_link_screenshots], ids=lambda s: s.__name__)
def test_a_shared_link_stays_open_in_full_for_everyone_who_has_it(surface, world):
    world.rule = False
    original = refused(lambda: surface(world))
    assert 'Ancient' in original
    world.rule = True
    assert 'refused 402' in refused(lambda: app_detail(world)), 'the owner’s own read of the same note is hidden'
    reads = world.account_reads
    assert refused(lambda: surface(world)) == original
    assert world.account_reads == reads


@pytest.mark.parametrize('surface', SURFACES, ids=lambda surface: surface.__name__)
@pytest.mark.parametrize(
    'change',
    [
        {'stage': 'notice'},
        {'told': None},
        {'starts': NOW + timedelta(days=1)},
        {'devices': [('ios', '1.0.699+9')]},
        {'devices': []},
    ],
)
def test_shown_until_told_and_on_a_new_enough_app(surface, change, world):
    world.rule = False
    original = refused(lambda: surface(world))
    world.rule = True
    vars(world).update(change)
    assert refused(lambda: surface(world)) == original


def test_the_legal_export_returns_every_hidden_note_in_full(world):
    client = _Firestore(len(world.rows))
    for doc, row in zip(client.query.docs, world.rows.values()):
        doc.id, doc.fields = row['id'], row
    world.patch(conversations_db, db=client)
    exported = list(conversations_db.iter_all_conversations(UID, include_discarded=True))
    assert {row['id']: row for row in exported} == world.rows
    assert world.account_reads == 0


def test_history_hidden_conversation_cannot_be_edited(world):
    write = MagicMock()
    world.patch(conversations_db, update_conversation_title=write)
    with pytest.raises(HTTPException) as refusal:
        developer.update_conversation_endpoint('old', developer.UpdateConversationRequest(title='new'), uid=UID)
    assert refusal.value.status_code == 402
    write.assert_not_called()


def test_a_hidden_note_can_be_deleted_by_a_developer_key(world):
    class Reached(Exception):
        pass

    def gate(*_args, **_kwargs):
        raise Reached

    world.patch(legal_holds, destructive_operation_gate=gate)
    auth = ApiKeyAuth(UID, scopes=None)
    with pytest.raises(Reached):
        developer.delete_conversation_endpoint('old', uid=auth)
    world.rows['old']['is_locked'] = True
    with pytest.raises(HTTPException) as refusal:
        developer.delete_conversation_endpoint('old', uid=auth)
    assert refusal.value.status_code == 402, 'a stored quota lock keeps today’s answer'


def test_a_hidden_note_can_be_unshared_but_not_shared(world):
    write = MagicMock()
    world.patch(app_routes, deleted_ids=lambda *_a: set())
    world.patch(conversations_db, set_conversation_visibility=write)
    world.patch(redis_db, remove_conversation_to_uid=write, remove_public_conversation=write)
    with pytest.raises(HTTPException) as refusal:
        app_routes.set_conversation_visibility('old', ConversationVisibility.shared, uid=UID)
    assert refusal.value.status_code == 402
    write.assert_not_called()
    assert app_routes.set_conversation_visibility('old', ConversationVisibility.private, uid=UID) == {'status': 'Ok'}
    assert write.call_count == 3


def test_only_user_facing_reads_know_the_gate():
    """A job that loaded a withheld copy could save it over the note. Add a reader here only if it never writes one."""
    root = Path(__file__).parents[2]
    users = {
        str(path.relative_to(root))
        for folder in ('routers', 'utils', 'database', 'services', 'jobs', 'models')
        for path in (root / folder).rglob('*.py')
        if path.name != 'history_gate.py' and b'history_gate' in path.read_bytes()
    }
    assert users == {
        'models/conversation.py',
        'routers/chat_first.py',
        'routers/conversation_tasks.py',
        'routers/conversations.py',
        'routers/developer.py',
        'routers/episodes.py',
        'routers/folders.py',
        'routers/integration.py',
        'routers/screen_frames.py',
        'routers/speaker_tag_prompts.py',
        'routers/sync.py',
        'utils/app_integrations.py',
        'utils/conversations/historical_summary.py',
        'utils/conversations/transcript_chunks.py',
        'utils/developer_item_reads.py',
        'utils/entity_pages.py',
        'utils/free_history_notice.py',
        'utils/mcp_server/handlers/conversations.py',
        'utils/mcp_server/handlers/transcripts.py',
        'utils/recording_speakers.py',
        'utils/retrieval/tool_services/conversations.py',
        'utils/retrieval/tool_services/transcript_search.py',
        'utils/retrieval/tools/conversation_tools.py',
        'utils/retrieval/tools/edit_tools.py',
        'utils/speaker_tag_prompts/service.py',
    }


def test_an_answer_without_a_hidden_note_does_not_gain_a_field(world):
    world.rule = False
    assert 'lock_reason' not in text(app_list(world))
