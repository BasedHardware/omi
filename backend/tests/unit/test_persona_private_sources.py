"""The owner's stored answer decides what each persona is built from, on every path that builds one.

Memories, conversations, models and posts are fakes that carry recognizable text, so each test reads the
saved persona and checks which of them reached it. Writes go through the strict transaction fixture.
"""

import asyncio
import io
import json
from types import SimpleNamespace

import fakeredis
import pytest
from fastapi import HTTPException, UploadFile

from database import _client, auth, cache, redis_db
from database import apps as apps_db
from database.persona_sources import save_persona_edit
from models import persona_sources
from models.app import is_persona, redact_app_credentials
from routers import apps
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreCollection,
    StrictFirestoreDocument,
)
from utils import apps as utils_apps
from utils import social
from utils.llm import persona as persona_llm

PUBLIC, PRIVATE, LOCKED, TALK, LOCKED_TALK, POST = (
    'PUBLIC-MEMORY',
    'PRIVATE-MEMORY',
    'LOCKED-MEMORY',
    'RECENT-TALK',
    'LOCKED-TALK',
    'X-POST',
)
OLD_PROMPT = f'Personal Facts and Context: {PRIVATE} {TALK}'
OLD_DESCRIPTION = f'about {PRIVATE}'


class _Memory:
    def __init__(self, content, visibility, is_locked=False):
        self.content, self.visibility, self.is_locked = content, visibility, is_locked

    def dict(self):
        return {'content': self.content}


class _AppDocument(StrictFirestoreDocument):
    def update(self, fields):
        self._database.transaction().update(self, fields)

    def get(self, *args, **kwargs):
        snapshot = super().get(*args, **kwargs)
        snapshot.reference = self
        if self._database.after_read:
            act, self._database.after_read = self._database.after_read, None
            act()
        return snapshot


class _AppCollection(StrictFirestoreCollection):
    def document(self, name):
        return _AppDocument(self._database, (*self._path, name))

    def add(self, data, document_id):
        ref = self.document(document_id)
        ref.create(data)
        return None, ref

    def where(self, *, filter):
        assert filter.operator == 'AND'
        return _AppQuery(self, filter.filters)


class _AppQuery:
    def __init__(self, collection, conditions, count=None):
        self.collection = collection
        self.conditions = conditions
        self.count = count

    def limit(self, count):
        return _AppQuery(self.collection, self.conditions, count)

    @staticmethod
    def matches(row, condition):
        value = row
        for field in condition.field_path.split('.'):
            if not isinstance(value, dict) or field not in value:
                return False
            value = value[field]
        if condition.op_string == 'array_contains':
            return isinstance(value, list) and condition.value in value
        assert condition.op_string == '=='
        return value == condition.value

    def get(self):
        rows = self.collection._database.rows
        return [
            self.collection.document(key[1]).get()
            for key, row in rows.items()
            if len(key) == 2 and key[0] == self.collection.id and all(self.matches(row, c) for c in self.conditions)
        ][: self.count]


class _AppStore(StrictFirestore):
    after_read = None
    before_transaction = None

    def collection(self, name):
        if name == apps_db.apps_collection:
            return _AppCollection(self, (name,))
        return super().collection(name)

    def transaction(self, **kwargs):
        if self.before_transaction:
            act, self.before_transaction = self.before_transaction, None
            act()
        return super().transaction(**kwargs)


@pytest.fixture(scope='module')
def app_redis():
    """Use the same in-memory server for the cache, username script and catalog notifications."""
    commands = []

    class Connection(fakeredis.FakeRedisConnection):
        def send_command(self, *args, **kwargs):
            commands.append(args)
            return super().send_command(*args, **kwargs)

    server = fakeredis.FakeRedis(connection_class=Connection)
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(redis_db.r, 'connection_pool', server.connection_pool)
        try:
            yield server, commands
        finally:
            cache._shutdown()
            server.connection_pool.disconnect()


@pytest.fixture
def world(monkeypatch, app_redis):
    server, redis_commands = app_redis
    server.flushdb()
    redis_commands.clear()
    database = _AppStore()
    state = SimpleNamespace(
        database=database,
        rows=database.rows,
        key=('plugins_data', 'p'),
        jobs=[],
        memories=[
            _Memory(PUBLIC, 'public'),
            _Memory(PRIVATE, 'private'),
            _Memory(LOCKED, 'public', is_locked=True),
        ],
        during_build=lambda: None,
        during_description=lambda: None,
        commands=redis_commands,
        uploaded=[],
        timeline_error=False,
    )

    def invoke(prompt):
        # Echo the actual model input so every supplied memory, conversation and post is observable.
        if '\nFacts:\n' in prompt:
            state.during_build()
        return SimpleNamespace(content=prompt)

    def describe(memories, name):
        act, state.during_description = state.during_description, lambda: None
        act()
        return f"{name}: {' '.join(m['content'] for m in memories)}"

    async def timeline(_handle):
        if state.timeline_error:
            raise RuntimeError('API returned error status')
        return SimpleNamespace(timeline=[SimpleNamespace(text=POST, created_at='today')])

    async def profile(_handle):
        return SimpleNamespace(name='Ada', profile='ada', avatar='', desc='Bio.')

    def upload(app_id, contents):
        state.uploaded.append(app_id)
        return 'logo'

    user = SimpleNamespace(
        uid='owner',
        display_name='Ada',
        email='ada@example.com',
        email_verified=True,
        phone_number=None,
        photo_url=None,
        disabled=False,
    )
    conversations = [
        dict(
            id=text,
            created_at='2025-01-01T00:00:00Z',
            started_at=None,
            finished_at=None,
            structured={'title': text},
            is_locked=locked,
        )
        for text, locked in [(TALK, False), (LOCKED_TALK, True)]
    ]
    monkeypatch.setattr(_client, '_firestore_client', database)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', database)
    monkeypatch.setattr(auth, '_firebase_get_user', lambda _uid: user)
    monkeypatch.setattr(utils_apps.MemoryService, 'read', lambda *a, **k: state.memories)
    monkeypatch.setattr(utils_apps, 'get_conversations', lambda *a, **k: conversations)
    monkeypatch.setattr(persona_llm, 'get_llm', lambda *a, **k: SimpleNamespace(invoke=invoke))
    monkeypatch.setattr(utils_apps, 'generate_persona_description', describe)
    monkeypatch.setattr(utils_apps, 'get_twitter_timeline', timeline)
    monkeypatch.setattr(social, 'get_twitter_profile', profile)
    monkeypatch.setattr(social, 'get_twitter_timeline', timeline)
    monkeypatch.setattr(social, 'process_twitter_memories', lambda *_: None)
    monkeypatch.setattr(apps, 'submit_with_context', lambda _pool, fn, persona: state.jobs.append((fn, persona)))
    monkeypatch.setattr(apps, '_upload_logo', upload)
    return state


def _seed(world, **fields):
    world.rows[world.key] = {
        'id': 'p',
        'uid': 'owner',
        'name': 'Ada',
        'username': 'ada',
        'author': 'Ada',
        'email': 'ada@example.com',
        'image': '',
        'status': 'approved',
        'approved': True,
        'private': False,
        'category': 'personality-emulation',
        'capabilities': ['persona'],
        'connected_accounts': ['omi', 'twitter'],
        'twitter': {'username': 'ada'},
        'persona_prompt': OLD_PROMPT,
        'description': OLD_DESCRIPTION,
        **fields,
    }
    return world.rows[world.key]


def _run_jobs(world):
    while world.jobs:
        fn, persona = world.jobs.pop(0)
        fn(persona)


def _gate(world):
    return [
        'clear' if command == 'DEL' else 'set'
        for command, *args in world.commands
        if command in ('DEL', 'SET') and args[0] == 'users:owner:persona_updated'
    ]


def _refresh(world):
    asyncio.run(utils_apps.update_persona_prompt(dict(world.rows[world.key])))


def _answer(choice):
    return apps.set_persona_sources('p', apps.PersonaSourcesUpdate(private_sources=choice), uid='owner')


def _text(row):
    return f"{row['persona_prompt']} {row['description']}"


def _assert_public_only(row):
    text = _text(row)
    assert row['private_sources'] == 'public_only'
    for hidden in (PRIVATE, LOCKED, TALK, LOCKED_TALK):
        assert hidden not in text


def _upload():
    return UploadFile(filename='logo.png', file=io.BytesIO(b'logo'))


# ---------- Public personas without a recorded choice ----------


def test_daily_refresh_selects_public_memories_and_recent_conversations_without_a_choice(world):
    row = _seed(world)
    _refresh(world)
    prompt = row['persona_prompt']
    assert PUBLIC in prompt and TALK in prompt and POST in prompt
    assert LOCKED not in prompt and LOCKED_TALK not in prompt
    assert PRIVATE not in prompt
    assert row['description'] == OLD_DESCRIPTION
    assert 'private_sources' not in row


def test_setting_an_already_public_persona_public_changes_nothing(world):
    row = _seed(world)
    before = dict(row)
    apps.change_app_visibility('p', False, uid='owner')
    assert row == before and world.jobs == []


# ---------- The owner's answer ----------


def test_no_replaces_generated_text_at_once_then_rebuilds(world):
    row = _seed(world)
    view = _answer('public_only')
    _assert_public_only(row)
    assert (view.answered, view.rebuilding) == (True, True)

    _run_jobs(world)
    _assert_public_only(row)
    assert PUBLIC in row['persona_prompt'] and POST in row['persona_prompt']
    assert row['description'] == f'Ada: {PUBLIC}'
    assert row['persona_rebuild'] == [] and _gate(world) == ['clear', 'set']


def test_later_refreshes_keep_to_no(world):
    row = _seed(world)
    _answer('public_only')
    _run_jobs(world)
    _refresh(world)
    _assert_public_only(row)


def test_a_failed_rebuild_keeps_the_stand_in_and_is_retried(world):
    row = _seed(world)

    def fail(*_):
        raise RuntimeError('model unavailable')

    world.during_build = fail
    _answer('public_only')
    _run_jobs(world)
    world.during_build = lambda: None
    _assert_public_only(row)
    assert row['persona_rebuild'] == ['persona_prompt', 'description']
    # The once-a-day mark stays clear, so the next refresh runs today.
    assert _gate(world) == ['clear']

    _refresh(world)
    assert PUBLIC in row['persona_prompt'] and row['persona_rebuild'] == []


def test_no_with_nothing_public_invents_nothing(world):
    row = _seed(world, connected_accounts=['omi'])
    world.memories = [_Memory(PRIVATE, 'private')]
    _answer('public_only')
    _run_jobs(world)
    _assert_public_only(row)
    assert row['persona_prompt'].count('None shared.') == 2
    assert row['description'] == "Ada's AI persona."


def test_a_refresh_already_running_respects_a_new_no(world):
    row = _seed(world)
    world.during_build = lambda: _answer('public_only') if 'private_sources' not in row else None
    _refresh(world)
    _assert_public_only(row)


def test_yes_keeps_an_existing_persona_and_later_refreshes_use_private_data(world):
    row = _seed(world)
    _answer('allowed')
    assert row['persona_prompt'] == OLD_PROMPT and world.jobs == []
    _refresh(world)
    prompt = row['persona_prompt']
    assert PUBLIC in prompt and PRIVATE in prompt and TALK in prompt
    assert LOCKED not in prompt and LOCKED_TALK not in prompt


def test_changing_no_to_yes_rebuilds(world):
    row = _seed(world)
    _answer('public_only')
    _run_jobs(world)
    _answer('allowed')
    _run_jobs(world)
    assert PRIVATE in row['persona_prompt'] and row['persona_rebuild'] == []


@pytest.mark.parametrize(
    'answer,fields,locked',
    [
        pytest.param('public_only', {}, True, id='no'),
        pytest.param('allowed', {}, False, id='yes'),
        pytest.param(None, {}, False, id='unanswered'),
        pytest.param('public_only', {'connected_accounts': [], 'persona_prompt': 'Be Ada.'}, False, id='typed'),
        pytest.param('public_only', {'connected_accounts': []}, True, id='waiting-for-prompt'),
    ],
)
def test_prompt_lock_matches_prompt_edits(world, answer, fields, locked):
    row = _seed(world, **fields)
    if answer:
        updated = _answer(answer)
        assert updated.prompt_locked is locked
        assert updated.prompt_locked_if_public is locked
    if fields.get('connected_accounts') == [] and locked:
        assert 'persona_prompt' in row['persona_rebuild']
    else:
        _run_jobs(world)

    [sources] = apps.get_persona_sources(uid='owner')
    assert sources.prompt_locked is locked
    if locked:
        _refuse_prompt(_app_edit, 'I teach algebra.')
    else:
        _app_edit(persona_prompt='I teach algebra.')
        assert row['persona_prompt'] == 'I teach algebra.'


@pytest.mark.parametrize('choice', [None, 'allowed', 'public_only'])
@pytest.mark.parametrize('prompt', [OLD_PROMPT, 'Be Ada.'], ids=['generated', 'typed'])
def test_prompt_lock_if_public_matches_publishing_an_edit(world, choice, prompt):
    row = _seed(world, private=True, connected_accounts=[], persona_prompt=prompt)
    if choice:
        row['private_sources'] = choice

    [sources] = apps.get_persona_sources(uid='owner')
    if sources.prompt_locked_if_public:
        _refuse_prompt(_app_edit, 'I teach algebra.', private=False)
        assert row['private'] is True
        _app_edit(private=False)
    else:
        _app_edit(persona_prompt='I teach algebra.', private=False)
        assert row['persona_prompt'] == 'I teach algebra.'
    assert row['private'] is False


def test_only_the_owner_can_answer(world):
    _seed(world, uid='someone-else')
    with pytest.raises(HTTPException) as error:
        _answer('public_only')
    assert error.value.status_code == 404


def test_the_owner_sees_which_personas_are_answered(world):
    asked = _seed(world)
    answered = {**asked, 'id': 'answered', 'private_sources': 'allowed', 'private_sources_answered_at': 'then'}
    defaulted = {**asked, 'id': 'defaulted', 'private_sources': 'public_only'}
    private = {**asked, 'id': 'private', 'private': True}
    typed = {**asked, 'id': 'typed', 'connected_accounts': ['twitter'], 'persona_prompt': 'Be Ada.'}
    typed['safe_description'] = persona_sources.text_key(typed['description'])
    for row in (answered, defaulted, private, typed):
        world.rows[('plugins_data', row['id'])] = row
    listed = {row.id: (row.private, row.answered) for row in apps.get_persona_sources(uid='owner')}
    assert listed == {
        'p': (False, False),
        'answered': (False, True),
        'defaulted': (False, False),
        'private': (True, False),
    }


# ---------- Publishing a private persona ----------


def _publish_with_toggle(answer):
    apps.change_app_visibility('p', False, uid='owner', **({'private_sources': answer} if answer else {}))


def _publish_with_app_edit(answer):
    data = {'private': False, 'persona_prompt': OLD_PROMPT, 'description': OLD_DESCRIPTION}
    apps.update_app('p', json.dumps({**data, **({'private_sources': answer} if answer else {})}), None, uid='owner')


def _publish_with_persona_edit(answer):
    data = {'private': False, **({'private_sources': answer} if answer else {})}
    asyncio.run(apps.update_persona('p', json.dumps(data), None, uid='owner'))


publishers = pytest.mark.parametrize(
    'publish', [_publish_with_toggle, _publish_with_app_edit, _publish_with_persona_edit]
)


@publishers
@pytest.mark.parametrize('answer', [None, 'public_only'])
def test_publishing_without_yes_uses_public_data_only(world, publish, answer):
    row = _seed(world, private=True)
    publish(answer)
    assert row['private'] is False
    _assert_public_only(row)
    assert ('private_sources_answered_at' in row) is (answer is not None)
    _run_jobs(world)
    _assert_public_only(row)
    assert PUBLIC in row['persona_prompt']


@publishers
def test_publishing_with_yes_keeps_the_persona(world, publish):
    row = _seed(world, private=True)
    publish('allowed')
    assert row['private'] is False and row['private_sources'] == 'allowed'
    assert _text(row) == f'{OLD_PROMPT} {OLD_DESCRIPTION}' and world.jobs == []


def test_a_private_persona_is_not_restricted(world):
    row = _seed(world, private=True)
    _refresh(world)
    assert TALK in row['persona_prompt'] and 'private_sources' not in row


def test_a_description_typed_while_publishing_is_kept(world):
    row = _seed(world, private=True)
    apps.update_app('p', json.dumps({'private': False, 'description': 'Ada writes code.'}), None, uid='owner')
    _run_jobs(world)
    assert row['description'] == 'Ada writes code.'
    _assert_public_only(row)


def _refuse_prompt(save, prompt, **fields):
    with pytest.raises(HTTPException) as refused:
        save(persona_prompt=prompt, **fields)
    assert (refused.value.status_code, refused.value.detail) == (409, OMI_WRITES_IT)


def test_public_only_keeps_the_rebuilt_prompt_on_edit(world):
    row = _seed(world)
    _answer('public_only')
    _run_jobs(world)
    _refuse_prompt(_app_edit, OLD_PROMPT, private=False)
    _assert_public_only(row)


def test_text_the_owner_wrote_is_left_alone(world):
    row = _seed(world, private=True, connected_accounts=[], persona_prompt='Be Ada.')
    _app_edit(description='Mine.')
    _publish_with_toggle(None)
    assert _text(row) == 'Be Ada. Mine.' and world.jobs == []


# ---------- Creating, renaming, connecting ----------


@pytest.mark.parametrize('answer, uses_private_data', [(None, False), ('public_only', False), ('allowed', True)])
def test_a_persona_created_public_uses_only_what_was_allowed(world, answer, uses_private_data):
    data = {'name': 'Ada', 'username': 'ada', 'private': False, **({'private_sources': answer} if answer else {})}
    created = asyncio.run(apps.create_persona(json.dumps(data), _upload(), uid='owner'))
    row = world.rows[('plugins_data', created['app_id'])]
    assert PUBLIC in row['persona_prompt']
    assert (PRIVATE in _text(row)) is uses_private_data and (TALK in _text(row)) is uses_private_data
    assert row['private_sources'] == (answer or 'public_only')


def test_a_persona_app_created_public_starts_public_only(world):
    data = {
        'name': 'Ada',
        'description': 'Mine.',
        'category': 'personality-emulation',
        'capabilities': ['persona'],
        'author': 'Ada',
        'connected_accounts': ['omi'],
        'persona_prompt': 'Be Ada.',
    }
    created = apps.create_app(json.dumps(data), _upload(), uid='owner')
    row = world.rows[('plugins_data', created['app_id'])]
    assert row['private_sources'] == 'public_only' and _text(row) == 'Be Ada. Mine.'


def test_renaming_keeps_to_no(world):
    row = _seed(world)
    _answer('public_only')
    asyncio.run(apps.update_persona('p', json.dumps({'name': 'Ada L'}), None, uid='owner'))
    _run_jobs(world)
    _assert_public_only(row)
    assert row['description'] == f'Ada L: {PUBLIC}'
    # A rename keeps a description with a matching source record.
    asyncio.run(apps.update_persona('p', json.dumps({'name': 'Ada M'}), None, uid='owner'))
    assert (row['name'], row['description']) == ('Ada M', f'Ada L: {PUBLIC}')


def _connect_by_edit():
    asyncio.run(apps.update_persona('p', json.dumps({'connected_accounts': ['twitter', 'omi']}), None, uid='owner'))


def _connect_by_migration():
    asyncio.run(apps.update_omi_persona_connected_accounts('owner'))


@pytest.mark.parametrize('connect', [_connect_by_edit, _connect_by_migration])
def test_connecting_omi_to_a_public_persona_adds_only_public_data(world, connect):
    row = _seed(world, connected_accounts=['twitter'], persona_prompt='From posts.', description='From posts.')
    connect()
    assert 'omi' in row['connected_accounts'] and PUBLIC in row['persona_prompt']
    _assert_public_only(row)
    assert 'private_sources_answered_at' not in row


def _x_sign_up(world, monkeypatch, write_prompt=lambda *_: POST):
    monkeypatch.setattr(social, 'generate_twitter_persona_prompt', write_prompt)
    return asyncio.run(social.upsert_persona_from_twitter_profile('ada', 'ada', 'owner'))


def test_publishing_a_persona_from_an_x_profile_uses_the_profiles_description(world, monkeypatch):
    row = _seed(world, private=True)
    _x_sign_up(world, monkeypatch)
    assert row['private'] is False and _text(row) == f'{POST} Bio.'
    _refresh(world)
    _assert_public_only(row)


def test_an_unknown_answer_is_refused(world):
    _seed(world, private=True)
    with pytest.raises(HTTPException) as error:
        _publish_with_persona_edit('maybe')
    assert error.value.status_code == 422


# ---------- An answer given while an edit waits on a model ----------


def _edit(**fields):
    asyncio.run(apps.update_persona('p', json.dumps(fields), None, uid='owner'))


def _app_edit(**fields):
    apps.update_app('p', json.dumps(fields), None, uid='owner')


def _during_prompt(world, act):
    waiting = [act]
    world.during_build = lambda: waiting.pop()() if waiting else None


def _no_then_rebuild(world):
    _answer('public_only')
    _run_jobs(world)


def test_a_rename_respects_a_no_given_meanwhile(world):
    row = _seed(world)
    world.during_description = lambda: _no_then_rebuild(world)
    _edit(name='Ada L')
    _assert_public_only(row)
    _run_jobs(world)
    _assert_public_only(row)
    assert (row['name'], row['description']) == ('Ada L', f'Ada: {PUBLIC}')


def test_publishing_respects_an_answer_changed_meanwhile(world):
    row = _seed(world, private=True, private_sources='allowed', private_sources_answered_at='then')
    world.during_description = lambda: _no_then_rebuild(world)
    _edit(private=False, name='Ada L')
    _run_jobs(world)
    assert row['private'] is False
    _assert_public_only(row)


def test_a_no_given_after_a_yes_was_sent_stands(world):
    row = _seed(world, private=True)
    world.during_description = lambda: _no_then_rebuild(world)
    _edit(private=False, name='Ada L', private_sources='allowed')
    _run_jobs(world)
    assert row['private'] is False
    _assert_public_only(row)


def test_connecting_omi_to_a_persona_published_meanwhile_uses_public_data_only(world):
    row = _seed(world, private=True, connected_accounts=['twitter'])
    _during_prompt(world, lambda: _publish_with_toggle('public_only'))
    _edit(connected_accounts=['twitter', 'omi'])
    _assert_public_only(row)
    _run_jobs(world)
    _assert_public_only(row)
    assert PUBLIC in row['persona_prompt'] and 'omi' in row['connected_accounts']


def test_migrating_a_persona_published_meanwhile_uses_public_data_only(world):
    row = _seed(world, private=True, connected_accounts=['twitter'])
    _during_prompt(world, lambda: _publish_with_toggle('public_only'))
    _connect_by_migration()
    _run_jobs(world)
    _assert_public_only(row)
    assert PUBLIC in row['persona_prompt'] and 'omi' in row['connected_accounts']


def test_an_x_sign_up_respects_an_answer_changed_meanwhile(world, monkeypatch):
    row = _seed(world, private=True, private_sources='allowed', private_sources_answered_at='then')

    def write_prompt(*_):
        _no_then_rebuild(world)
        return POST

    _x_sign_up(world, monkeypatch, write_prompt)
    assert row['private'] is False
    _refresh(world)
    _assert_public_only(row)


# ---------- Replaced text, and text the owner typed ----------


@pytest.mark.parametrize('sent', [OLD_DESCRIPTION, f' {OLD_DESCRIPTION}\n', OLD_DESCRIPTION.replace(' ', '\r\n')])
@pytest.mark.parametrize('save', [_edit, _app_edit])
def test_a_replaced_description_is_left_out_of_an_edit(world, save, sent):
    row = _seed(world)
    _no_then_rebuild(world)
    save(private=False, author='B', description=sent)
    _run_jobs(world)
    _refresh(world)
    _assert_public_only(row)
    assert (row['author'], row['description']) == ('B', f'Ada: {PUBLIC}')


def test_public_only_keeps_the_rebuilt_description_after_a_rename(world):
    row = _seed(world)
    _edit(name='Ada L')
    _no_then_rebuild(world)
    _app_edit(description=OLD_DESCRIPTION)
    _assert_public_only(row)


def test_public_only_rebuild_stores_only_the_new_text(world):
    row = _seed(world)
    _no_then_rebuild(world)
    assert PRIVATE not in repr(row)


def test_publishing_from_a_form_that_trims_does_not_count_as_typing(world):
    row = _seed(world, private=True, description=f'{OLD_DESCRIPTION}\n')
    _app_edit(private=False, description=OLD_DESCRIPTION)
    _run_jobs(world)
    _assert_public_only(row)


@pytest.mark.parametrize('save', [_edit, _app_edit])
@pytest.mark.parametrize('rebuilt', [False, True])
def test_a_description_typed_after_no_is_kept(world, save, rebuilt):
    row = _seed(world)
    _answer('public_only')
    if rebuilt:
        _run_jobs(world)
    save(description='Mine.')
    _run_jobs(world)
    _refresh(world)
    assert row['description'] == 'Mine.'
    _assert_public_only(row)


def test_a_description_typed_while_the_rebuild_runs_is_kept(world):
    row = _seed(world)
    _answer('public_only')
    world.during_description = lambda: _app_edit(description='Mine.')
    _run_jobs(world)
    assert row['description'] == 'Mine.' and row['persona_rebuild'] == []


def test_a_form_sending_the_stand_in_back_still_gets_a_rebuilt_description(world):
    row = _seed(world)
    _answer('public_only')
    _app_edit(description=row['description'])
    _run_jobs(world)
    assert row['description'] == f'Ada: {PUBLIC}'


@pytest.mark.parametrize('save', [_edit, _app_edit])
def test_a_form_opened_before_the_rebuild_keeps_the_rebuilt_description(world, save):
    row = _seed(world)
    _answer('public_only')
    opened_with = row['description']
    _run_jobs(world)
    save(name='Ada L.', description=opened_with)
    _run_jobs(world)
    assert row['name'] == 'Ada L.' and row['description'] == f'Ada: {PUBLIC}'


def _change_visibility(private_sources=None, **_):
    apps.change_app_visibility('p', False, uid='owner', private_sources=private_sources)


@pytest.mark.parametrize('save', [_edit, _app_edit, _change_visibility])
def test_repeating_an_answer_while_a_rebuild_waits_starts_no_second_one(world, save):
    row = _seed(world)
    save(private_sources='public_only')
    save(private_sources='public_only')
    save(name='Ada')
    assert len(world.jobs) == 1
    # A different answer makes the waiting one useless, so it needs its own.
    save(private_sources='allowed')
    save(private_sources='public_only')
    assert len(world.jobs) == 3
    _run_jobs(world)
    _assert_public_only(row)
    assert row['persona_rebuild'] == [] and PUBLIC in row['persona_prompt']


def test_every_route_that_takes_an_answer_shares_one_hourly_limit(world):
    row = _seed(world)
    routes = [_edit, _app_edit, _change_visibility]
    for turn in range(20):
        routes[turn % 3](private_sources='public_only')
    for save in routes:
        with pytest.raises(HTTPException) as error:
            save(private_sources='allowed')
        assert error.value.status_code == 429
    assert row['private_sources'] == 'public_only'


def test_edit_after_x_sign_up_keeps_the_public_only_prompt(world, monkeypatch):
    row = _seed(world, private=True, connected_accounts=['twitter'])
    _x_sign_up(world, monkeypatch)
    _app_edit(persona_prompt=OLD_PROMPT)
    _assert_public_only(row)


# ---------- Personas built from Omi without 'omi' in their accounts ----------


@pytest.mark.parametrize('connect', [_connect_by_edit, _connect_by_migration])
def test_connecting_omi_to_an_unanswered_generated_persona_leaves_only_public_data(world, connect):
    row = _seed(world, connected_accounts=['twitter'])
    connect()
    _assert_public_only(row)
    _run_jobs(world)
    _assert_public_only(row)
    assert PUBLIC in row['persona_prompt'] and row['description'] == f'Ada: {PUBLIC}'
    assert 'private_sources_answered_at' not in row


def test_prompt_edits_respect_public_only_during_a_rebuild(world):
    row = _seed(world, connected_accounts=['twitter'])
    _answer('public_only')
    _refuse_prompt(_app_edit, OLD_PROMPT, private=False)
    _assert_public_only(row)


def test_a_persona_waiting_for_a_rebuild_stays_in_settings(world):
    _seed(world, connected_accounts=['twitter'])
    _answer('public_only')
    assert [(p.id, p.rebuilding) for p in apps.get_persona_sources(uid='owner')] == [('p', True)]


def test_no_also_covers_a_persona_whose_prompt_is_missing(world):
    row = _seed(world, persona_prompt=None)
    _answer('public_only')
    _assert_public_only(row)


# ---------- Odd values, caches ----------


def test_a_visibility_sent_as_text_still_publishes_public_data_only(world):
    row = _seed(world, private=True)
    _edit(private='false')
    assert row['private'] is False
    _assert_public_only(row)


@pytest.mark.parametrize('save', [_edit, _app_edit])
def test_a_null_visibility_leaves_the_persona_private(world, save):
    row = _seed(world, private=True)
    save(private=None, name='Ada')
    assert row['private'] is True


def test_an_answer_sent_with_an_edit_of_a_public_persona_counts(world):
    row = _seed(world)
    _app_edit(private=False, private_sources='public_only')
    _assert_public_only(row)
    assert 'private_sources_answered_at' in row


def test_no_clears_the_popular_list(world):
    _seed(world, is_popular=True)
    redis_db.set_generic_cache(redis_db.POPULAR_APPS_CACHE_KEY, ['p'], ttl=600)
    _answer('public_only')
    key = redis_db._generic_cache_key(redis_db.POPULAR_APPS_CACHE_KEY)
    cleared = [1 for command in world.commands if command == ('DEL', key)]
    assert redis_db.get_generic_cache(redis_db.POPULAR_APPS_CACHE_KEY) is None
    assert cleared == [1]


# ---------- Descriptions whose source is not recorded ----------


def _posts_persona(world, **fields):
    """An X profile with a description from posts and no source record."""
    row = _seed(world, connected_accounts=['twitter'], persona_prompt='From posts.', description='Bio.')
    del row['email']
    row.update(fields)
    return row


def _renamed_earlier(row):
    """Simulate a rename that generates a description without recording its source."""
    row.update(name='Ada L', description=OLD_DESCRIPTION, updated_at='then')


def _in_settings():
    return [persona.id for persona in apps.get_persona_sources(uid='owner')] == ['p']


@pytest.mark.parametrize('answer', [None, 'public_only'])
def test_publishing_after_a_rename_drops_the_description_it_generated(world, answer):
    row = _posts_persona(world, private=True)
    _renamed_earlier(row)
    _publish_with_toggle(answer)
    _assert_public_only(row)
    _run_jobs(world)
    _refresh(world)
    _assert_public_only(row)
    assert row['description'] == f'Ada L: {PUBLIC}'


def test_no_after_a_rename_drops_the_description_it_generated(world):
    row = _posts_persona(world)
    _renamed_earlier(row)
    assert _in_settings()
    _answer('public_only')
    _assert_public_only(row)
    _run_jobs(world)
    _assert_public_only(row)
    assert row['persona_prompt'] == 'From posts.' and _in_settings()


def test_an_x_sign_up_after_a_rename_uses_public_data_only(world, monkeypatch):
    row = _posts_persona(world, private=True)
    _renamed_earlier(row)
    _x_sign_up(world, monkeypatch)
    _assert_public_only(row)


@pytest.mark.parametrize('private', [True, False])
def test_public_only_rebuilds_the_description_with_an_owner_written_prompt(world, private):
    row = _seed(world, connected_accounts=['twitter'], private=private)
    _app_edit(persona_prompt='Be Ada.', description=OLD_DESCRIPTION, private=private)
    assert _in_settings()
    if private:
        _publish_with_toggle('public_only')
    else:
        _answer('public_only')
    _assert_public_only(row)
    _run_jobs(world)
    _assert_public_only(row)
    assert row['persona_prompt'] == 'Be Ada.' and _in_settings()


def test_an_x_sign_up_leaves_an_unanswered_public_persona_answerable(world, monkeypatch):
    row = _seed(world, connected_accounts=['twitter'])
    _x_sign_up(world, monkeypatch)
    assert _in_settings()
    _answer('public_only')
    _assert_public_only(row)
    _run_jobs(world)
    _assert_public_only(row)
    assert _in_settings()


def test_hiding_and_republishing_after_an_x_sign_up_uses_public_data_only(world, monkeypatch):
    row = _seed(world, connected_accounts=['twitter'])
    _x_sign_up(world, monkeypatch)
    row['private'] = True
    _publish_with_toggle(None)
    _run_jobs(world)
    _assert_public_only(row)
    assert _in_settings()


def test_answering_no_again_replaces_a_description_written_elsewhere(world):
    row = _seed(world)
    _no_then_rebuild(world)
    row['description'] = OLD_DESCRIPTION
    _answer('public_only')
    _assert_public_only(row)


def test_saving_an_earlier_description_does_not_count_as_typing_it(world):
    row = _posts_persona(world, description=OLD_DESCRIPTION, email='ada@example.com')
    _edit(name='Ada L')
    _app_edit(description=OLD_DESCRIPTION)
    _answer('public_only')
    _run_jobs(world)
    _assert_public_only(row)


def test_an_ordinary_app_in_the_persona_category_keeps_its_description(world):
    row = _seed(world, private=True, capabilities=['chat'], connected_accounts=[], persona_prompt=None)
    row['description'] = 'Talk to Ada.'
    _publish_with_toggle(None)
    assert row['description'] == 'Talk to Ada.' and world.jobs == []


@pytest.mark.parametrize('save', [_edit, _app_edit])
def test_a_description_the_owner_typed_outlives_every_generated_one(world, save):
    row = _seed(world, private=True, connected_accounts=['twitter'])
    save(description='I write compilers.')
    steps = [
        lambda: _edit(name='Ada L'),
        _connect_by_migration,
        lambda: _publish_with_toggle(None),
        lambda: _answer('public_only'),
        lambda: _answer('allowed'),
        lambda: _refresh(world),
        lambda: _answer('public_only'),
    ]
    for step in steps:
        step()
        _run_jobs(world)
        assert row['description'] == 'I write compilers.'
    _assert_public_only(row)


def test_publishing_from_an_x_profile_keeps_a_typed_description(world, monkeypatch):
    row = _seed(world, private=True)
    _app_edit(description='I write compilers.')
    _x_sign_up(world, monkeypatch)
    _run_jobs(world)
    assert _text(row) == f'{POST} I write compilers.'


def test_a_description_typed_while_another_is_generated_is_kept(world):
    row = _seed(world)
    world.during_description = lambda: _app_edit(description='Mine.')
    _edit(name='Ada L')
    assert (row['name'], row['description']) == ('Ada L', 'Mine.')


# ---------- Rebuilds that could not finish ----------


def test_an_x_account_that_does_not_load_leaves_public_facts_and_a_retry(world):
    row = _seed(world, connected_accounts=['twitter'])
    world.timeline_error = True
    _no_then_rebuild(world)
    world.timeline_error = False
    _assert_public_only(row)
    assert PUBLIC in row['persona_prompt'] and POST not in row['persona_prompt']
    # Still waiting, but with the once-a-day mark: an account that never loads costs one rebuild a day.
    assert row['persona_rebuild'] == ['persona_prompt'] and _gate(world) == ['clear', 'set']

    redis_db.clear_persona_update_timestamp('owner')
    utils_apps.update_personas_async('owner')
    _assert_public_only(row)
    assert POST in row['persona_prompt'] and row['persona_rebuild'] == []


def test_a_finished_prompt_keeps_its_posts_when_x_does_not_load(world):
    row = _seed(world)
    _no_then_rebuild(world)
    world.timeline_error = True
    with pytest.raises(RuntimeError):
        _refresh(world)
    assert POST in row['persona_prompt']


# ---------- Creation records where the description came from ----------


def test_a_typed_description_is_known_from_creation(world):
    data = {
        'name': 'Ada',
        'description': 'Mine.',
        'category': 'personality-emulation',
        'capabilities': ['persona'],
        'author': 'Ada',
        'private': True,
        'persona_prompt': 'Be Ada.',
    }
    app_id = apps.create_app(json.dumps(data), _upload(), uid='owner')['app_id']
    apps.change_app_visibility(app_id, False, uid='owner', private_sources='public_only')
    assert _text(world.rows[('plugins_data', app_id)]) == 'Be Ada. Mine.' and world.jobs == []


def test_a_persona_created_from_x_has_a_known_description(world, monkeypatch):
    persona = _x_sign_up(world, monkeypatch)
    created = world.rows[('plugins_data', persona['id'])]
    assert created['description'] == 'Bio.' and not persona_sources.built_from_omi(created)
    # Like every persona created public: public data only, and the owner can still be asked.
    assert created['private_sources'] == 'public_only' and 'private_sources_answered_at' not in created


# ---------- An app is a persona, or is not, from its creation ----------

NOT_A_PERSONA_YET = "This app can't be turned into a persona. Create a persona instead."
PERSONA, CATEGORY_ONLY, CAPABILITY_ONLY, ORDINARY = (
    (['persona'], 'personality-emulation'),
    (['chat'], 'personality-emulation'),
    (['persona'], 'other'),
    (['chat'], 'other'),
)


def _kind(kind):
    return {'capabilities': kind[0], 'category': kind[1]}


def _changes(before, after):
    """The fields a client could send to go from one kind to the other: both, or only the changed one."""
    changed = {name: value for name, value in _kind(after).items() if value != _kind(before)[name]}
    return [_kind(after), changed]


@pytest.mark.parametrize('save', [_edit, _app_edit])
@pytest.mark.parametrize('private_sources', [None, 'allowed', 'public_only'])
@pytest.mark.parametrize('before', [CATEGORY_ONLY, ORDINARY])
@pytest.mark.parametrize('after', [PERSONA, CAPABILITY_ONLY])
def test_an_edit_that_would_make_an_app_a_persona_saves_nothing(world, save, private_sources, before, after):
    row = _seed(world, private=True, private_sources=private_sources, **_kind(before))
    stored = dict(row)
    for fields in _changes(before, after):
        with pytest.raises(HTTPException) as refused:
            save(
                **fields,
                name='New',
                username='new',
                description='New.',
                persona_prompt='I teach algebra.',
                private=False,
            )
        assert (refused.value.status_code, refused.value.detail) == (409, NOT_A_PERSONA_YET)
    side_effects = world.uploaded + [
        args for args in world.commands if 'username:new:uid' in args or 'app_webhook_disabled:p' in args
    ]
    assert row == stored and world.jobs == [] and side_effects == []


@pytest.mark.parametrize('save', [_edit, _app_edit])
@pytest.mark.parametrize('sent, saved', [(['chat'], {'chat', 'persona'}), ([], {'persona'})])
@pytest.mark.parametrize('category', ['personality-emulation', 'other'])
def test_an_edit_that_leaves_out_the_persona_capability_keeps_it(world, save, sent, saved, category):
    row = _seed(world, capabilities=['chat', 'persona'], chat_prompt='Hi.')
    _no_then_rebuild(world)
    built = _text(row)
    save(name='Ada', author='B', category=category, private=False, capabilities=sent, chat_prompt='Hi.')
    assert set(row['capabilities']) == saved and (row['author'], row['category']) == ('B', category)
    assert _text(row) == built and world.jobs == []


def test_the_phone_app_can_save_a_persona(world):
    row = _seed(world, capabilities=['chat', 'persona'], chat_prompt='Hi.')
    offered = [option['id'] for option in apps.get_app_capabilities() if option['id'] in row['capabilities']]
    assert offered == ['chat']  # The phone app sends back only what this list offers.
    _app_edit(name='New', description=row['description'], capabilities=offered, chat_prompt='Hi.')
    assert row['name'] == 'New' and set(row['capabilities']) == {'chat', 'persona'}


def test_the_write_itself_keeps_the_capability_and_refuses_to_add_it(world):
    row = _seed(world)
    save_persona_edit('p', 'owner', {'capabilities': ['chat']})
    assert row['capabilities'] == ['persona']
    draft = world.rows[('marketplace_drafts', 'p')]
    assert draft['status'] == 'under-review'
    assert draft['fields']['capabilities'] == ['chat', 'persona']
    row = _seed(world, **_kind(CATEGORY_ONLY))
    with pytest.raises(persona_sources.EditRefused, match=NOT_A_PERSONA_YET):
        save_persona_edit('p', 'owner', {'capabilities': ['chat', 'persona']})
    assert row['capabilities'] == ['chat']


def test_a_refused_edit_uploads_no_logo(world):
    _seed(world, **_kind(CATEGORY_ONLY))
    uploaded = world.uploaded
    edits = [
        lambda data: apps.update_app('p', data, _upload(), uid='owner'),
        lambda data: asyncio.run(apps.update_persona('p', data, _upload(), uid='owner')),
    ]
    for edit in edits:
        with pytest.raises(HTTPException) as refused:
            edit(json.dumps({'capabilities': ['chat', 'persona']}))
        assert refused.value.status_code == 409
    assert uploaded == []


def test_an_app_edit_still_saves_a_new_logo(world):
    row = _seed(world)
    apps.update_app('p', json.dumps({'author': 'B'}), _upload(), uid='owner')
    assert (row['author'], row['image']) == ('B', 'logo')


@pytest.mark.parametrize('kind', [PERSONA, CATEGORY_ONLY, CAPABILITY_ONLY])
@pytest.mark.parametrize('save', [_edit, _app_edit])
@pytest.mark.parametrize('sent', ['nothing', 'nulls', 'the same'])
def test_an_edit_that_omits_or_repeats_the_kind_is_saved(world, kind, save, sent):
    row = _seed(world, **_kind(kind))
    fields = {'nothing': {}, 'nulls': {'capabilities': None, 'category': None}, 'the same': _kind(kind)}[sent]
    save(**fields, author='B', description='Mine.')
    assert (row['author'], row['description'], row['persona_prompt']) == ('B', 'Mine.', OLD_PROMPT)
    assert (list(row['capabilities']), row['category']) == kind


@pytest.mark.parametrize('save', [_edit, _app_edit])
@pytest.mark.parametrize(
    'before, after',
    [(PERSONA, CAPABILITY_ONLY), (CAPABILITY_ONLY, PERSONA), (CATEGORY_ONLY, ORDINARY)],
)
def test_the_category_can_change_without_the_capability(world, save, before, after):
    for fields in _changes(before, after):
        row = _seed(world, connected_accounts=[], persona_prompt=None, description='Mine.', **_kind(before))
        save(**fields)
        assert (list(row['capabilities']), row['category']) == after
        assert (row['description'], row['persona_prompt']) == ('Mine.', None) and world.jobs == []


def test_an_ordinary_app_may_enter_the_persona_category():
    edit = _kind(CATEGORY_ONLY)
    persona_sources.keep_kind(_kind(ORDINARY), edit)
    assert edit == _kind(CATEGORY_ONLY)


@pytest.mark.parametrize('save', [_edit, _app_edit])
def test_a_persona_keeps_its_answer_when_its_category_changes(world, save):
    row = _seed(world, **_kind(PERSONA))
    _answer('public_only')
    save(category='other')
    _refuse_prompt(save, OLD_PROMPT)
    assert (row['category'], row['private_sources']) == ('other', 'public_only')
    _assert_public_only(row)


def test_other_capabilities_and_categories_can_still_change(world):
    row = _seed(world, **_kind(CAPABILITY_ONLY))
    _app_edit(capabilities=['chat', 'persona'], category='health-and-wellness')
    assert row['category'] == 'health-and-wellness'
    assert row['capabilities'] == ['persona']
    assert set(world.rows[('marketplace_drafts', 'p')]['fields']['capabilities']) == {'chat', 'persona'}


@pytest.mark.parametrize('capabilities', ['persona', 'nonpersona', {'persona': True}, 1, True, [['persona']], [], None])
def test_only_a_list_that_names_the_capability_counts(capabilities):
    app = {'capabilities': capabilities, 'persona_prompt': OLD_PROMPT}
    assert not is_persona(app) and 'persona_prompt' not in redact_app_credentials(app)
    assert is_persona({**app, 'category': 'personality-emulation'})


# ---------- Apps in the persona category without the capability ----------


@pytest.mark.parametrize('save', [_edit, _app_edit])
def test_an_unrelated_edit_of_an_app_in_the_persona_category_changes_nothing_else(world, save):
    row = _seed(world, **_kind(CATEGORY_ONLY))
    save(author='B')
    assert _text(row) == f'{OLD_PROMPT} {OLD_DESCRIPTION}' and world.jobs == []


def test_an_app_in_the_persona_category_gets_no_generated_text(world):
    row = _seed(world, **_kind(CATEGORY_ONLY), connected_accounts=[], persona_prompt=None, description='Mine.')
    _edit(name='Ada L')
    _connect_by_migration()
    _connect_by_edit()
    assert (row['name'], row['description'], row['persona_prompt']) == ('Ada L', 'Mine.', None)
    assert world.jobs == []


def test_no_replaces_text_in_the_persona_category_without_a_rebuild(world):
    row = _seed(world, **_kind(CATEGORY_ONLY))
    assert not _answer('public_only').rebuilding
    _assert_public_only(row)
    assert row['description'] == "Ada's AI persona." and world.jobs == [] and _in_settings()
    _app_edit(description='Mine.')
    assert row['description'] == 'Mine.'


# ---------- A generated chat prompt ----------


def _assert_built_from_public_data(row):
    stored = repr(row)
    assert PRIVATE not in stored and TALK not in stored


@pytest.mark.parametrize('save', [_edit, _app_edit])
def test_a_generated_chat_prompt_sent_back_is_dropped_under_public_only(world, save):
    row = _seed(world, private=True, capabilities=['chat', 'persona'], chat_prompt=OLD_PROMPT)
    del row['persona_prompt']
    save(private=False, chat_prompt=OLD_PROMPT)
    save(chat_prompt=OLD_PROMPT)
    _run_jobs(world)
    _assert_built_from_public_data(row)
    save(chat_prompt='Hi')
    assert row['chat_prompt'] == 'Hi'


def test_no_clears_a_generated_chat_prompt(world):
    row = _seed(world, category='persona', capabilities=['chat', 'persona'], chat_prompt=OLD_PROMPT)
    del row['persona_prompt']
    _answer('public_only')
    _assert_built_from_public_data(row)
    _run_jobs(world)
    _assert_built_from_public_data(row)


# ---------- Descriptions the personas website or an X sign-up wrote ----------


def _website_persona(world, **fields):
    """Built from posts by the personas website, which stores the account's email and a top-level avatar."""
    return _posts_persona(world, avatar='ada.png', email='ada@example.com', **fields)


made_elsewhere = pytest.mark.parametrize('make', [_website_persona, _posts_persona])


@made_elsewhere
def test_no_keeps_a_public_profile_description(world, make):
    row = make(world)
    assert not _in_settings()
    _answer('public_only')
    _run_jobs(world)
    assert _text(row) == 'From posts. Bio.'
    # The same words can be saved, and Yes changes nothing either.
    _app_edit(description='Bio.')
    _answer('allowed')
    _run_jobs(world)
    assert _text(row) == 'From posts. Bio.'


@made_elsewhere
def test_republishing_keeps_a_public_profile_description(world, make):
    row = make(world, private=True)
    _publish_with_toggle(None)
    _run_jobs(world)
    assert _text(row) == 'From posts. Bio.'


@made_elsewhere
@pytest.mark.parametrize('save', [_edit, _app_edit])
def test_an_unrelated_edit_does_not_make_a_public_profile_description_unknown(world, make, save):
    row = make(world)
    save(description='Bio.', author='Ada B')
    assert row['updated_at'] and not _in_settings()
    _answer('public_only')
    assert row['description'] == 'Bio.'


@made_elsewhere
@pytest.mark.parametrize('signs_up', [False, True])
def test_a_rename_of_a_persona_made_elsewhere_is_still_covered(world, monkeypatch, make, signs_up):
    row = make(world)
    _renamed_earlier(row)
    if signs_up:
        _x_sign_up(world, monkeypatch)
    assert _in_settings()
    _answer('public_only')
    _run_jobs(world)
    _assert_public_only(row)


@pytest.mark.parametrize(
    'fields',
    [
        {'email': 'ada@example.com'},
        {'email': None},
        {'updated_at': 'then'},
        {'avatar': 'ada.png', 'updated_at': 'then'},
        {'avatar': {}, 'email': 'ada@example.com'},
        {'connected_accounts': ['twitter', 'omi']},
        {'persona_prompt': OLD_PROMPT},
    ],
)
def test_any_other_description_is_still_asked_about(world, fields):
    row = _posts_persona(world, **fields)
    assert _in_settings()
    _answer('public_only')
    assert row['description'] == "Ada's AI persona."


def test_an_app_made_persona_with_an_x_sign_up_over_it_is_still_covered(world, monkeypatch):
    row = _seed(world, connected_accounts=['twitter'])
    _x_sign_up(world, monkeypatch)
    assert _in_settings()
    _answer('public_only')
    _assert_public_only(row)


# ---------- Answering No again ----------


def test_answering_no_again_replaces_and_rebuilds_a_generated_prompt(world):
    row = _seed(world)
    _no_then_rebuild(world)
    _app_edit(description='Mine.')
    row['persona_prompt'] = OLD_PROMPT  # simulate an independent prompt update
    assert _answer('public_only').rebuilding
    _assert_public_only(row)
    _run_jobs(world)
    _assert_public_only(row)
    assert PUBLIC in row['persona_prompt'] and row['description'] == 'Mine.' and row['persona_rebuild'] == []


def test_answering_no_again_keeps_a_typed_prompt(world):
    row = _posts_persona(world, persona_prompt='Be Ada.', private_sources='public_only')
    _answer('public_only')
    assert _text(row) == 'Be Ada. Bio.' and world.jobs == []


# ---------- A build that finishes after a newer prompt ----------


def test_a_rebuild_keeps_a_prompt_saved_meanwhile(world, monkeypatch):
    row = _seed(world, connected_accounts=['twitter'], username='ada')
    _no_then_rebuild(world)
    _answer('public_only')

    def sign_up_and_type():
        _x_sign_up(world, monkeypatch)
        _app_edit(persona_prompt='My own words')
        assert row['persona_prompt'] == 'My own words' and row['persona_rebuild'] == []

    _during_prompt(world, sign_up_and_type)
    _run_jobs(world)
    assert row['persona_prompt'] == 'My own words'


def test_a_daily_refresh_replaces_only_the_prompt_it_started_from(world):
    row = _seed(world)
    _during_prompt(world, lambda: _app_edit(persona_prompt='Be Ada.'))
    _refresh(world)
    assert row['persona_prompt'] == 'Be Ada.'
    _refresh(world)
    assert PUBLIC in row['persona_prompt']


# ---------- Two answers at once ----------


def test_publishing_with_yes_does_not_replace_a_no_given_after_it_was_sent(world):
    row = _seed(world, private=True)
    world.database.after_read = lambda: _publish_with_toggle('public_only')
    _publish_with_toggle('allowed')
    _run_jobs(world)
    _assert_public_only(row)


def test_a_yes_in_settings_does_not_replace_a_no_given_after_it_was_sent(world):
    row = _seed(world)
    world.database.before_transaction = lambda: _answer('public_only')
    assert _answer('allowed').private_sources == 'public_only'
    _run_jobs(world)
    _assert_public_only(row)


# ---------- The cached copy of one app ----------


@pytest.mark.parametrize('kind', [PERSONA, CATEGORY_ONLY, CAPABILITY_ONLY])
def test_persona_lookups_skip_the_app_cache(world, kind):
    row = _seed(world, **_kind(kind))
    stale = dict(row)
    _no_then_rebuild(world)
    redis_db.set_app_cache_by_id('p', stale)
    assert utils_apps.get_available_app_by_id('p', 'viewer')['description'] == row['description']
    redis_db.delete_app_cache_by_id('p')
    utils_apps.get_available_app_by_id('p', 'viewer')
    app_cache = {key: redis_db.r.get(key) for key in redis_db.r.keys('apps:projection:*')}
    assert app_cache == {}
    assert redis_db.get_app_cache_by_id('p') is None


def test_an_ordinary_app_also_reads_the_current_parent(world):
    row = _seed(world, **_kind(ORDINARY))
    assert utils_apps.get_available_app_by_id('p', 'viewer')['description'] == OLD_DESCRIPTION
    row['description'] = 'Newer.'
    assert utils_apps.get_available_app_by_id('p', 'viewer')['description'] == 'Newer.'


# ---------- The settings list ----------


def test_a_persona_in_any_category_stays_in_settings(world):
    _seed(world, connected_accounts=['twitter'], category='other')
    assert [persona.id for persona in apps.get_persona_sources(uid='owner')] == ['p']
    assert apps_db.get_omi_personas_by_uid_db('owner') == []  # The daily refresh still passes it by.


# ---------- Editing a prompt that Omi writes ----------

OMI_WRITES_IT = "Omi writes this persona's prompt from public data, so it can't be edited here."


@pytest.mark.parametrize('save', [_edit, _app_edit])
def test_a_changed_prompt_is_refused_when_omi_writes_it_from_public_data(world, save):
    row = _seed(world)
    _no_then_rebuild(world)
    stored = dict(row)
    for sent in ('I teach algebra.', f'{row["persona_prompt"]} I teach algebra.', ''):
        _refuse_prompt(save, sent, name='New')
    assert row == stored and world.jobs == []


@pytest.mark.parametrize('save', [_edit, _app_edit])
@pytest.mark.parametrize('rebuilt', [False, True])
def test_a_prompt_sent_back_unchanged_does_not_stop_a_save(world, save, rebuilt):
    row = _seed(world)
    _answer('public_only')
    if rebuilt:
        _run_jobs(world)
    prompt = row['persona_prompt']
    for sent in (prompt, f'  {prompt.strip()}\r\n', None):
        save(author='B', persona_prompt=sent)
        assert (row['author'], row['persona_prompt']) == ('B', prompt)


def test_a_prompt_omi_does_not_write_can_still_be_edited(world):
    row = _posts_persona(world, private_sources='public_only')
    _app_edit(persona_prompt='I teach algebra.')
    assert row['persona_prompt'] == 'I teach algebra.'


@pytest.mark.parametrize('build', ['generate_persona_prompt', '_refreshed_prompt'])
def test_the_posts_guideline_names_the_person(monkeypatch, build):
    async def sources(uid, persona, **_):
        return [], 'talk'

    async def condensed(*args):
        return 'facts'

    async def timeline(username):
        return SimpleNamespace(timeline=[SimpleNamespace(text='hello', created_at='today')])

    monkeypatch.setattr(utils_apps, '_persona_sources', sources)
    monkeypatch.setattr(utils_apps, '_condensed_memories', condensed)
    monkeypatch.setattr(utils_apps, 'get_user_name', lambda uid: 'Ada')
    monkeypatch.setattr(utils_apps, 'get_twitter_timeline', timeline)
    monkeypatch.setattr(utils_apps, 'condense_tweets', lambda tweets, name: 'posts')
    persona = {'uid': 'owner', 'name': 'Ada', 'connected_accounts': ['twitter'], 'twitter': {'username': 'ada'}}

    built = (
        asyncio.run(utils_apps.generate_persona_prompt('owner', persona))
        if build == 'generate_persona_prompt'
        else asyncio.run(utils_apps._refreshed_prompt(persona))[0]
    )

    assert "phrasing from Ada's social media presence" in built
    assert '{user_name}' not in built
