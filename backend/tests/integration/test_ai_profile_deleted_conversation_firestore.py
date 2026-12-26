"""Every reader stops using the generated AI profile with the first deletion after its sources were read.

Loopback Firestore only. Every name and number is invented.
"""

import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import ai_profile_current, auth as auth_db, conversations_v3_context, users as users_db
from database.conversation_markers import ConversationMarkersUnavailable
from models.memories import MemoryDB
from routers import users as users_router
from services.users import data_export
from tests.integration.test_chat_reuse_conversation_check_firestore import (  # noqa: F401 - fixture
    MERGES,
    NOW,
    SECRET,
    UID,
    db,
    delete,
    merge,
    say,
    user,
)
from utils import ai_profile_refresh
from utils.llm.ai_user_profile import ProfileSynthesis
from utils.mcp_server.handlers import profile as mcp_profile
from utils.other.list_budget import ListReadBudget
from utils.summary_context import composer_context_io

TEXT = f'- {SECRET} is a painter'


def profile(source='backend', written=NOW - timedelta(hours=1), **fields):
    return {'profile_text': TEXT, 'source': source, 'refreshed_at': written.isoformat(), **fields}


def store(db, stored):
    user(db).set({'ai_user_profile': stored})


def budget():
    return ListReadBudget(deadline_monotonic=time.monotonic() + 30)


def export(monkeypatch):
    memories = MagicMock(iter_portability_export_memories=MagicMock(return_value=iter([])))
    monkeypatch.setattr(data_export, 'MemoryService', MagicMock(return_value=memories))
    monkeypatch.setattr(data_export, 'export_plugin_user_state', MagicMock(return_value={}))
    return json.loads(''.join(data_export.iter_user_data_export(UID)))['profile'].get('ai_user_profile')


READERS = {
    'app, chat, apps': lambda db, patch: users_db.get_ai_user_profile(UID),
    'MCP': lambda db, patch: mcp_profile.get_user_profile(UID, {}),
    'name': lambda db, patch: auth_db._get_firestore_user_full_name(UID),
    'conversation processing': lambda db, patch: conversations_v3_context.profile(UID, budget()),
    'summary context': lambda db, patch: composer_context_io.profile(UID, budget()),
    'export': lambda db, patch: export(patch),
    'an edit of its details': lambda db, patch: users_db.update_ai_user_profile(UID, data_sources_used=3),
}


@pytest.fixture(params=READERS)
def read(request, db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(users_db, 'get_or_fetch', lambda policy, uid, fetch: fetch())
    monkeypatch.setattr(users_db, 'invalidate', lambda policy, uid: None)
    return lambda: SECRET in json.dumps(READERS[request.param](db, monkeypatch), default=str)


def test_every_reader_drops_the_profile_with_a_deletion(db, read):  # noqa: F811
    store(db, profile())
    assert read()
    delete(db, 'gone', at=NOW - timedelta(hours=2))
    assert read()
    delete(db, 'later')
    assert not read()
    assert user(db).get().to_dict()['ai_user_profile']['profile_text'] == TEXT  # Reading changes nothing.


def test_every_reader_keeps_what_the_person_wrote(db, read):  # noqa: F811
    store(db, profile('user_edit'))
    delete(db, 'gone')
    assert read()


@pytest.fixture
def unreadable(monkeypatch):
    def fail(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(ai_profile_current, 'deleted_since', fail)


def test_no_reader_uses_a_profile_it_could_not_check(db, read, unreadable, request):  # noqa: F811
    store(db, profile())
    if 'export' in request.node.name:  # An export must be complete, so it fails like its other reads.
        with pytest.raises(ConversationMarkersUnavailable):
            read()
    else:
        assert not read()


def test_only_the_check_is_added_to_the_document_allowance(db):  # noqa: F811
    store(db, profile())
    for i in range(3):
        marker = {'deleted_at': datetime.now(timezone.utc), 'empty_recording': True}
        user(db).collection('deleted_conversations').document(str(i)).set(marker)
    for reader in (conversations_v3_context.profile, composer_context_io.profile):
        allowance = budget()
        assert reader(UID, allowance)['profile_text'] == TEXT
        assert allowance.max_documents - allowance.remaining_documents == 4


@pytest.mark.parametrize(
    ('stored', 'deleted', 'used'),
    [
        pytest.param(profile('client'), {}, False, id='written by an app'),
        pytest.param(profile('client'), {'at': NOW - timedelta(hours=2)}, False, id='app text, any deletion'),
        pytest.param(profile('exploration'), {'at': NOW - timedelta(hours=2)}, False, id='exploration, any deletion'),
        pytest.param({'profile_text': SECRET}, {}, False, id='unknown age'),
        pytest.param(profile(), {'at': NOW - timedelta(hours=1, seconds=5)}, False, id="another server's clock"),
        pytest.param(profile(), {'at': NOW - timedelta(hours=1, seconds=15)}, True, id='clearly before'),
    ],
)
def test_which_profile_is_used_after_a_deletion(db, stored, deleted, used):  # noqa: F811
    store(db, stored)
    assert users_db.get_ai_user_profile(UID) == stored
    delete(db, 'gone', **deleted)
    assert users_db.get_ai_user_profile(UID) == (stored if used else None)


@MERGES
def test_a_merge_keeps_the_profile(db, how):  # noqa: F811
    store(db, profile())
    merge(db, 'source', 'kept', how)
    assert users_db.get_ai_user_profile(UID) == profile()
    delete(db, 'kept')
    assert users_db.get_ai_user_profile(UID) is None


def test_the_database_decides_whether_a_deletion_came_before_the_sources(db):  # noqa: F811
    """Two servers' clocks can differ, so the time of the commit counts, not the stamp."""
    delete(db, 'before', at=datetime.now(timezone.utc) + timedelta(seconds=30))  # Its clock is ahead.
    read_at = ai_profile_current.sources_read_from(UID)
    stored = profile(written=datetime.now(timezone.utc), sources_read_at=read_at)
    store(db, stored)
    assert users_db.get_ai_user_profile(UID) == stored
    delete(db, 'after', at=datetime.now(timezone.utc) - timedelta(minutes=5))  # Its clock is behind.
    assert users_db.get_ai_user_profile(UID) is None


@pytest.fixture
def generate(db, monkeypatch):  # noqa: F811
    """One refresh. ``during`` runs while the model does; the profile it wrote is returned."""
    seen = SimpleNamespace(sources=None, options=None)
    tasks = [{'description': SECRET, 'conversation_id': 'gone'}, {'description': 'Buy tape', 'conversation_id': 'kept'}]
    monkeypatch.setattr(
        ai_profile_refresh, 'action_items_db', SimpleNamespace(get_action_items=lambda *args, **kwargs: tasks)
    )
    monkeypatch.setattr(ai_profile_refresh.goals_db, 'get_all_goals', lambda *args, **kwargs: [])
    memories = [
        MemoryDB(
            id=key,
            uid=UID,
            content=text,
            category='interesting',
            created_at=NOW,
            updated_at=NOW,
            conversation_id=source,
        )
        for key, text, source in (('m1', f'{SECRET} paints', 'gone'), ('m2', 'Likes tea', 'kept'))
    ]
    service = SimpleNamespace(read=lambda *args, **kwargs: memories)
    monkeypatch.setattr(ai_profile_refresh, 'MemoryService', lambda **kwargs: service)

    def run(during=lambda: None):
        def synthesize(uid, sources, **options):
            seen.sources, seen.options = sources, options
            during()
            return ProfileSynthesis(profile_text='- Buys tape', data_sources_used=['tasks'], item_count=1)

        monkeypatch.setattr(ai_profile_refresh.profile_llm, 'synthesize_ai_user_profile', synthesize)
        return ai_profile_refresh._generate(UID)

    run.seen = seen
    return run


def test_a_new_profile_is_not_made_from_a_deleted_conversation(db, generate):  # noqa: F811
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'gone')
    delete(db, 'gone')
    generate()
    sources = str(generate.seen.sources)
    assert SECRET not in sources and 'Buy tape' in sources and 'Likes tea' in sources


@MERGES
def test_a_new_profile_follows_merges(db, generate, how):  # noqa: F811
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'gone')
    merge(db, 'gone', 'into', how)
    generate()
    assert str(generate.seen.sources).count(SECRET) == 3  # The answer, the task and the memory.
    delete(db, 'into')
    generate()
    assert SECRET not in str(generate.seen.sources)


def test_a_profile_written_right_after_a_deletion_is_used(db, generate):  # noqa: F811
    delete(db, 'gone', at=datetime.now(timezone.utc) + timedelta(seconds=4))
    written, stored = generate()
    assert stored and users_db.get_ai_user_profile(UID)['profile_text'] == '- Buys tape' == written['profile_text']


def test_a_deletion_while_the_profile_is_written_ends_it(db, generate):  # noqa: F811
    with pytest.raises(ai_profile_refresh.RefreshError, match='ai_profile_refresh_superseded'):
        generate(lambda: delete(db, 'kept'))
    assert users_db.get_ai_user_profile(UID) is None


def test_a_previous_profile_feeds_the_next_one_only_while_it_is_used(db, generate, monkeypatch):  # noqa: F811
    monkeypatch.setenv('AI_PROFILE_STRICT_MEMORY_GATE_ENABLED', 'false')
    store(db, profile())
    generate()
    assert generate.seen.options['past_profiles'] == [TEXT]
    store(db, profile())
    delete(db, 'gone')
    generate()
    assert generate.seen.options['past_profiles'] == []
    store(db, profile('user_edit'))
    generate()
    assert generate.seen.options['past_profiles'] == [TEXT]


@pytest.mark.parametrize('source', ['client', 'user_edit'])
def test_a_refresh_that_came_second_returns_only_a_usable_profile(db, generate, source):  # noqa: F811
    delete(db, 'gone')

    def other_writer():
        store(db, profile(source))

    answer = generate(other_writer)
    assert answer == ((profile(source) if source == 'user_edit' else {}), False)


def test_saving_text_after_a_deletion_asks_for_a_new_profile(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(users_db, 'invalidate', lambda policy, uid: None)
    asked = []
    monkeypatch.setattr(users_router.ai_profile_refresh, 'schedule_refresh', lambda *args, **kwargs: asked.append(args))
    store(db, profile(sources_read_at=NOW.isoformat()))

    def save(**fields):
        return users_router.update_ai_profile(users_router.UpdateAIUserProfileRequest(**fields), uid=UID)

    assert save(profile_text='An app wrote this')['profile_text'] == 'An app wrote this' and asked == []
    assert 'sources_read_at' not in user(db).get().to_dict()['ai_user_profile']
    delete(db, 'gone')
    assert save(profile_text='An app wrote this') == {} and asked == [(UID, None)]
    assert save(profile_text='My own words', source='user_edit')['profile_text'] == 'My own words'
    assert len(asked) == 1


def test_a_refresh_an_older_server_began_before_the_deletion_is_not_used(db):  # noqa: F811
    began = datetime.now(timezone.utc)
    delete(db, 'gone')
    # That server stores its result after the deletion and knows nothing about it.
    assert users_db.write_ai_user_profile_if_unchanged(UID, '', profile(written=began), firestore_client=db)
    assert users_db.get_ai_user_profile(UID) is None
    assert ai_profile_refresh.is_stale(users_db.get_ai_user_profile(UID))
