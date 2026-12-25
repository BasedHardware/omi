"""What an AI saves, from the tool call to the app's list, through the Firestore SDK.

  backend-go/scripts/with-firestore.sh backend/.venv/bin/python -m pytest -q \
    backend/tests/integration/test_ai_saves_firestore.py

Search indexes and model calls are off; records are synthetic.
"""

import os
import uuid
from urllib.parse import urlparse

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import _client, mcp_api_key, memory_app_key_grants
from database import ai_saves as ai_saves_db
from routers import ai_saves as routes
from utils.mcp_memories import McpVerifiedAuth, build_mcp_default_memory_read_context
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import memories as memory_handlers
from utils.mcp_server.registry import execute_tool
from utils.memory import ai_saves
from utils.memory import canonical_memory_adapter as adapter
from utils.memory import required_intake
from utils.memory.canonical_required_processing import ProcessedRequiredMemory
from utils.memory.memory_service import MemoryService

READ, WRITE = 'memories.read', 'memories.write'


class World:
    def __init__(self, db, client, uid):
        self.db, self.client, self.uid = db, client, uid

    def connect(self, name='Claude (Omi app)', scopes=(READ,)):
        key_id = uuid.uuid4().hex
        self.db.collection('mcp_api_keys').document(key_id).set(
            {
                'id': key_id,
                'user_id': self.uid,
                'name': name,
                'key_prefix': 'omi_mcp_x',
                'created_at': firestore.SERVER_TIMESTAMP,
                'scopes': list(scopes),
                'hashed_key': 'x',
            }
        )
        memory_app_key_grants.seed_mcp_api_key_memory_grant(
            self.uid, key_id, default_read=READ in scopes, write=WRITE in scopes, db_client=self.db
        )
        return build_mcp_default_memory_read_context(
            McpVerifiedAuth(uid=self.uid, app_id='mcp-api', key_id=key_id, scopes=tuple(scopes), agent='claude')
        )

    def allow(self, context, can_save=True):
        response = self.client.put(f'/v1/ai-connections/{context.key_id}', json={'can_save': can_save})
        assert response.status_code == 200, response.text
        return response.json()['connections']

    def save(self, context, text, said_by='user', **more):
        return execute_tool(
            self.uid,
            'save_memory',
            {'text': text, 'said_by': said_by, 'quote': text, **more},
            auth_context=context,
        )

    def saves(self):
        return self.client.get('/v1/ai-saves').json()['saves']

    def act(self, save_id, verb, **body):
        response = self.client.post(f'/v1/ai-saves/{save_id}/{verb}', json=body)
        return response.json() if response.status_code == 200 else response.status_code

    def facts(self):
        """What every AI and Omi itself can read."""
        page = MemoryService(db_client=self.db).read_page(self.uid, limit=50)
        return sorted(memory.content for memory in page.memories)


@pytest.fixture
def world(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        pytest.skip('needs the Firestore emulator')
    if urlparse(f'//{host}').hostname not in {'localhost', '127.0.0.1', '::1'}:
        pytest.fail('This proof requires a loopback Firestore emulator')
    db = firestore.Client(project='demo-ai-saves', credentials=AnonymousCredentials())
    for module, name in ((_client, '_firestore_client'), (memory_handlers, 'db'), (adapter, 'default_db_client')):
        monkeypatch.setattr(module, name, db)
    monkeypatch.setattr(mcp_api_key, '_db', lambda: db)
    monkeypatch.setenv('MEMORY_V3_CURSOR_SECRET', 'x' * 32)
    monkeypatch.setenv('OMI_MEMORY_READ_RETRY_BURST', '64')
    # The model that tidies new memories answers with the text unchanged.
    monkeypatch.setattr(
        required_intake, 'normalize', lambda item, **_: ProcessedRequiredMemory(content=item.content or '')
    )
    monkeypatch.setattr(MemoryService, 'search', lambda *a, **k: [])
    monkeypatch.setattr(ai_saves.mcp_oauth_db, 'list_user_grants', lambda uid: [])
    monkeypatch.setattr(ai_saves_db, 'last_reads', lambda uid: {})
    uid = f'ai-saves-{uuid.uuid4().hex}'
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: uid
    with TestClient(app) as client:
        yield World(db, client, uid)
    db.close()


def test_saving_is_off_until_the_user_turns_it_on(world):
    claude = world.connect()
    with pytest.raises(ToolExecutionError) as refused:
        world.save(claude, 'Nora moved the studio to Porto in May.')
    assert 'turn it on' in refused.value.message
    assert world.facts() == [] and world.saves() == []

    (shown,) = world.allow(claude)
    assert shown['can_save'] is True and shown['name'] == 'Claude'
    assert world.save(claude, 'Nora moved the studio to Porto in May.')['status'] == 'saved'
    assert world.facts() == ['Nora moved the studio to Porto in May.']
    (row,) = world.saves()
    assert (row['agent'], row['state'], row['quote']) == ('claude', 'saved', 'Nora moved the studio to Porto in May.')


def test_undo_hides_it_everywhere_and_restore_brings_it_back(world):
    claude = world.connect()
    world.allow(claude)
    world.save(claude, 'Nora decided to charge 40 euros for a class.')
    (row,) = world.saves()

    assert world.act(row['id'], 'undo')['state'] == 'undone'
    assert world.facts() == []
    again = world.save(claude, 'Nora decided to charge 40 euros for a class.')
    assert again['status'] == 'removed_by_user' and world.facts() == []

    assert world.act(row['id'], 'restore')['state'] == 'saved'
    assert world.facts() == ['Nora decided to charge 40 euros for a class.']


def test_a_change_retires_the_older_save_and_undo_brings_it_back(world):
    claude = world.connect()
    world.allow(claude)
    old = world.save(claude, 'The studio rent is 900 euros a month.')
    near = world.save(claude, 'The studio rent is 1100 euros a month.')
    assert near['status'] == 'similar_exists' and near['similar'][0]['id'] == old['id']
    assert world.facts() == ['The studio rent is 900 euros a month.']

    new = world.save(claude, 'The studio rent is 1100 euros a month.', replaces=old['id'])
    assert new['status'] == 'saved' and world.facts() == ['The studio rent is 1100 euros a month.']
    (row,) = world.saves()
    world.act(row['id'], 'undo')
    assert world.facts() == ['The studio rent is 900 euros a month.']
    world.act(row['id'], 'restore')
    assert world.facts() == ['The studio rent is 1100 euros a month.']


def test_what_the_user_or_omi_recorded_is_never_retired(world):
    claude = world.connect(scopes=(READ, WRITE))
    mine = adapter.write_canonical_external_memory(
        world.uid,
        ai_saves.MemoryDB.from_memory(
            ai_saves.Memory(content='Elena lives in Denver.'), world.uid, None, True
        ).model_dump(mode='python'),
        db_client=world.db,
    )
    saved = world.save(claude, 'Elena moved to Lisbon in October.', replaces=mine)
    assert saved['status'] == 'saved' and 'older fact' in saved['message']
    assert world.facts() == ['Elena lives in Denver.', 'Elena moved to Lisbon in October.']
    # The same words are the user's own fact, so there is nothing for this AI to have saved or undo.
    assert world.save(claude, 'Elena lives in Denver.', keep_both=True)['status'] == 'already_known'
    assert [row['text'] for row in world.saves()] == ['Elena moved to Lisbon in October.']


def test_text_from_elsewhere_waits_for_the_user(world):
    claude = world.connect()
    world.allow(claude)
    waiting = world.save(claude, 'Nora prefers the Acme insurance plan.', said_by='other')
    assert waiting['status'] == 'waiting_for_user' and world.facts() == []
    (row,) = world.saves()
    assert row['state'] == 'waiting' and row['text'] == 'Nora prefers the Acme insurance plan.'
    stored = ai_saves_db.get_save(world.uid, row['id'])
    assert 'Acme' not in str(stored)

    approved = world.act(row['id'], 'approve', text='Nora compared two insurance plans.')
    assert approved['state'] == 'saved' and world.facts() == ['Nora compared two insurance plans.']
    assert world.act(row['id'], 'approve') == 409


def test_older_tools_obey_the_switch_and_show_in_the_list(world, monkeypatch):
    monkeypatch.setattr(memory_handlers, 'identify_category_for_memory', lambda text: 'interesting')
    claude = world.connect(scopes=(READ, WRITE))
    made = execute_tool(world.uid, 'create_memory', {'content': 'Nora fires on Mondays.'}, auth_context=claude)
    assert made['memory']['manually_added'] is False
    assert [row['text'] for row in world.saves()] == ['Nora fires on Mondays.']

    world.allow(claude, can_save=False)
    for tool, arguments in (
        ('create_memory', {'content': 'Nora fires on Tuesdays.'}),
        ('create_memories', {'items': [{'content': 'Nora fires on Tuesdays.'}]}),
        ('edit_memory', {'memory_id': made['memory']['id'], 'content': 'Changed.'}),
        ('delete_memory', {'memory_id': made['memory']['id']}),
        ('save_memory', {'text': 'Nora fires on Tuesdays.', 'said_by': 'user', 'quote': 'x'}),
    ):
        with pytest.raises(ToolExecutionError):
            execute_tool(world.uid, tool, arguments, auth_context=claude)
    assert world.facts() == ['Nora fires on Mondays.']


def test_one_user_cannot_reach_anothers_saves_or_switches(world):
    claude = world.connect()
    world.allow(claude)
    world.save(claude, 'Nora opens at nine on Saturdays.')
    (row,) = world.saves()
    world.client.app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: 'someone-else'
    assert world.act(row['id'], 'undo') == 404
    assert world.client.put(f'/v1/ai-connections/{claude.key_id}', json={'can_save': False}).status_code == 404
    assert world.saves() == []
    assert world.facts() == ['Nora opens at nine on Saturdays.']


def test_adding_a_memory_again_after_removing_it_in_chat_shows_it(world):
    def add():
        memory = ai_saves.MemoryDB.from_memory(
            ai_saves.Memory(content='Nora is allergic to walnuts.'), world.uid, None, True
        )
        return adapter.write_canonical_external_memory(world.uid, memory.model_dump(mode='python'), db_client=world.db)

    MemoryService(db_client=world.db).remove_chat_memory(world.uid, add())
    assert world.facts() == []
    add()
    assert world.facts() == ['Nora is allergic to walnuts.']
