"""Every reader stops using the generated AI profile with the first deletion after its sources were read.

Loopback Firestore only. Every name and number is invented.
"""

import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import ai_profile_current, auth as auth_db, conversations_v3_context, live_sources, users as users_db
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


@pytest.fixture(autouse=True)
def another_server():
    """Each test starts without what earlier checks have read."""
    ai_profile_current._checked.clear()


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


@pytest.fixture
def no_shared_cache(monkeypatch):
    monkeypatch.setattr(users_db, 'get_or_fetch', lambda policy, uid, fetch: fetch())
    monkeypatch.setattr(users_db, 'invalidate', lambda policy, uid: None)


@pytest.fixture(params=READERS)
def read(request, db, monkeypatch, no_shared_cache):  # noqa: F811
    return lambda: SECRET in json.dumps(READERS[request.param](db, monkeypatch), default=str)


def test_every_reader_drops_the_profile_with_a_deletion(db, read):  # noqa: F811
    store(db, profile())
    assert read()
    delete(db, 'gone', at=NOW - timedelta(hours=2))
    assert read()
    delete(db, 'later')
    assert not read()
    assert user(db).get().to_dict()['ai_user_profile']['profile_text'] == TEXT  # Reading changes nothing.


def test_every_reader_drops_a_text_made_from_the_persons_own(db, read):  # noqa: F811
    store(db, profile(user_text='Likes tea'))
    assert read()
    delete(db, 'later')
    assert not read()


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
    ai_profile_current._checked.clear()  # The one with a time in the past was there before.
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
    read_at = users_db.get_ai_user_profile_and_time(UID)[1]
    stored = profile(written=datetime.now(timezone.utc), sources_read_at=read_at)
    store(db, stored)
    assert users_db.get_ai_user_profile(UID) == stored
    delete(db, 'after', at=datetime.now(timezone.utc) - timedelta(minutes=5))  # Its clock is behind.
    assert users_db.get_ai_user_profile(UID) is None


@pytest.fixture
def generate(db, monkeypatch):  # noqa: F811
    """One refresh. ``during`` runs while the model does; what ``refresh`` answers is returned."""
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

    def run(during=lambda: None, refresh=None):
        def synthesize(uid, sources, **options):
            seen.sources, seen.options = sources, options
            during()
            return ProfileSynthesis(profile_text='- Buys tape', data_sources_used=['tasks'], item_count=1)

        monkeypatch.setattr(ai_profile_refresh.profile_llm, 'synthesize_ai_user_profile', synthesize)
        if refresh:
            return refresh(UID)
        return ai_profile_refresh._generate(UID, ai_profile_refresh._read_previous(UID))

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
def test_a_refresh_that_came_second_returns_only_a_usable_profile(db, generate, monkeypatch, source):  # noqa: F811
    hold_locks(monkeypatch)
    delete(db, 'gone')

    def other_writer():
        store(db, profile(source))

    answer = generate(other_writer, ai_profile_refresh.refresh_now)
    assert answer == (profile(source) if source == 'user_edit' else {})


def test_saving_text_after_a_deletion_asks_for_a_new_profile(db, monkeypatch, no_shared_cache):  # noqa: F811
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
    store(db, profile(written=began))  # It stores its result after the deletion and knows nothing about it.
    assert users_db.get_ai_user_profile(UID) is None
    assert ai_profile_refresh.is_stale(users_db.get_ai_user_profile(UID))


def hold_locks(monkeypatch):
    for name, value in {
        'try_acquire_ai_profile_auto_cooldown': True,
        'try_acquire_ai_profile_refresh_lock': True,
        'release_ai_profile_refresh_lock': None,
    }.items():
        monkeypatch.setattr(ai_profile_refresh.redis_db, name, lambda *args, value=value, **kwargs: value)


def refresh_outcome(monkeypatch, *sources):
    """One refresh by the trigger, with a model that says it used ``sources``."""
    hold_locks(monkeypatch)
    new = ProfileSynthesis(profile_text='- Buys tape', data_sources_used=[*sources], item_count=1)
    monkeypatch.setattr(ai_profile_refresh.profile_llm, 'synthesize_ai_user_profile', lambda *args, **kwargs: new)
    monkeypatch.setattr(ai_profile_refresh, 'generated_compute_allowed', lambda *args: True)
    return ai_profile_refresh.refresh_if_stale(UID)


@pytest.fixture
def checks(monkeypatch):
    """Every look at the deletion records. The one with the number ``failing`` can't read them."""
    seen, check = SimpleNamespace(calls=[], failing=None), ai_profile_current.deleted_since

    def look(*args, **kwargs):
        seen.calls.append(args)
        if len(seen.calls) == seen.failing:
            raise TimeoutError
        return check(*args, **kwargs)

    monkeypatch.setattr(ai_profile_current, 'deleted_since', look)
    return seen


@pytest.mark.parametrize('failing', [1, 2, 3])
def test_a_failed_check_never_replaces_a_good_profile(db, generate, monkeypatch, checks, failing):  # noqa: F811
    """The first check decides whether a new one is due, the later ones what it is made from and whether it is stored."""
    good = profile(written=datetime.now(timezone.utc) - (timedelta() if failing == 1 else timedelta(days=2)))
    store(db, good)
    checks.failing = failing
    outcome = refresh_outcome(monkeypatch, 'tasks')
    assert len(checks.calls) >= failing and 'unavailable' in outcome, (outcome, len(checks.calls))
    assert user(db).get().to_dict()['ai_user_profile'] == good


CHECKS = {
    '_memories': (live_sources, 'get_all'),
    '_tasks': (live_sources, 'get_all'),
    '_messages': (live_sources, 'get_all'),
    '_conversations': (ai_profile_refresh.conversation_tombstones_db, 'is_deleted'),
}


@pytest.mark.parametrize('reader', CHECKS)
def test_a_source_that_cannot_be_checked_keeps_the_good_profile(db, generate, monkeypatch, reader):  # noqa: F811
    good = profile(written=datetime.now(timezone.utc) - timedelta(days=2))
    store(db, good)
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'kept')
    stored = {'title': 'x', 'structured': {'title': 'x'}, 'updated_at': NOW, 'created_at': NOW, 'started_at': NOW}
    user(db).collection('conversations').document('kept').set(
        {**stored, 'status': 'completed', 'discarded': False}, merge=True
    )
    read, failing = getattr(ai_profile_refresh, reader), []

    def fail(*args, **kwargs):
        failing.append(reader)
        raise TimeoutError

    def unchecked(*args):
        with monkeypatch.context() as patch:
            patch.setattr(*CHECKS[reader], fail)
            return read(*args)

    with monkeypatch.context() as patch:
        patch.setattr(ai_profile_refresh, reader, unchecked)
        assert refresh_outcome(patch, 'tasks') == 'ai_profile_refresh_unavailable' and failing
    assert user(db).get().to_dict()['ai_user_profile'] == good
    assert refresh_outcome(monkeypatch, 'tasks') == 'written'


@pytest.mark.parametrize('source', ['user_edit', 'backend'])
def test_a_refused_refresh_stores_nothing(db, generate, source):  # noqa: F811
    before = profile(source)
    store(db, before)
    with pytest.raises(ai_profile_refresh.RefreshError, match='ai_profile_refresh_superseded'):
        generate(lambda: delete(db, 'kept'))
    assert user(db).get().to_dict()['ai_user_profile'] == before


def test_a_deletion_during_the_write_itself_goes_through_and_ends_the_profile(db, generate, monkeypatch):  # noqa: F811
    check, took = users_db.require_current, []

    def deleted_right_after(*args, **kwargs):
        check(*args, **kwargs)
        started = time.monotonic()
        delete(db, 'kept')  # Between the last check and the commit.
        took.append(time.monotonic() - started)

    monkeypatch.setattr(users_db, 'require_current', deleted_right_after)
    hold_locks(monkeypatch)
    assert generate(refresh=ai_profile_refresh.refresh_now) == {}
    assert len(took) == 1 and took[0] < 2, 'the deletion waited for the profile'
    assert user(db).get().to_dict()['ai_user_profile']['profile_text'] == '- Buys tape'
    assert users_db.get_ai_user_profile(UID) is None


def test_the_persons_own_text_comes_back_when_the_text_made_from_it_ends(db, generate):  # noqa: F811
    store(db, profile('user_edit'))
    generate()
    current = users_db.get_ai_user_profile(UID)
    assert current['profile_text'] == '- Buys tape' and 'user_text' not in current
    delete(db, 'gone')
    current = users_db.get_ai_user_profile(UID)
    assert (current['profile_text'], current['source']) == (TEXT, 'user_edit')
    assert ai_profile_refresh.is_stale(current)
    generate()  # It is the correction of the next one again.
    assert generate.seen.options == {'past_profiles': [TEXT], 'latest_past_user_edited': True}
    generate()  # One later it has done its work, as before.
    assert 'user_text' not in user(db).get().to_dict()['ai_user_profile']


FILES = ai_profile_current.EXPLORATION_SEPARATOR + 'files'


def test_file_insights_keep_what_the_person_wrote(db):  # noqa: F811
    def explore(text):
        return users_db.update_ai_user_profile(UID, profile_text=text, source='exploration')

    delete(db, 'old', at=NOW - timedelta(days=90))
    store(db, profile('user_edit'))
    for text in (TEXT + FILES, TEXT + FILES + FILES):
        answer = explore(text)
        assert answer['profile_text'] == text and 'user_text' not in answer
        assert users_db.get_ai_user_profile(UID)['profile_text'] == text
    delete(db, 'new')
    assert users_db.get_ai_user_profile(UID)['profile_text'] == TEXT
    assert explore(TEXT + FILES)['profile_text'] == TEXT  # Found just before the deletion, so they can come from it.
    assert users_db.update_ai_user_profile(UID, profile_text='New words', source='user_edit')['source'] == 'user_edit'
    assert 'user_text' not in user(db).get().to_dict()['ai_user_profile']


@pytest.mark.parametrize(
    ('before', 'text', 'used'),
    [
        pytest.param(None, 'files', True, id='only files'),
        pytest.param(profile(sources_read_at=NOW.isoformat()), TEXT + FILES, True, id='added to the profile in use'),
        pytest.param(profile(), TEXT + FILES, True, id='added to a profile without a read time'),
        pytest.param(profile('client'), TEXT + FILES, False, id='added to an app text'),
        pytest.param(profile(sources_read_at=NOW.isoformat()), 'Old words' + FILES, False, id='added to another text'),
    ],
)
def test_file_insights_after_an_old_deletion(db, before, text, used):  # noqa: F811
    delete(db, 'old', at=NOW - timedelta(days=90))
    time.sleep(0.05)
    if before:
        if before.get('sources_read_at'):
            before = {**before, 'sources_read_at': datetime.now(timezone.utc).isoformat()}
        store(db, before)
    answer = users_db.update_ai_user_profile(UID, profile_text=text, source='exploration')
    assert (answer.get('profile_text') == text) is used


def test_file_insights_keep_the_earlier_read_time(db):  # noqa: F811
    """A deletion that concerns the text they were added to must still end the new one."""
    read = datetime.now(timezone.utc) - timedelta(days=2)
    store(db, profile(sources_read_at=read.isoformat()))
    users_db.update_ai_user_profile(UID, profile_text=TEXT + FILES, source='exploration')
    assert user(db).get().to_dict()['ai_user_profile']['sources_read_at'] == read.isoformat()


@pytest.mark.parametrize('read_at', [True, False])
def test_file_insights_survive_a_moment_without_the_check(db, monkeypatch, read_at):  # noqa: F811
    delete(db, 'old', at=NOW - timedelta(days=4))
    time.sleep(0.05)
    now = datetime.now(timezone.utc)
    store(db, profile(written=now, **({'sources_read_at': now.isoformat()} if read_at else {})))

    def fail(*args, **kwargs):
        raise TimeoutError

    with monkeypatch.context() as patch:
        patch.setattr(ai_profile_current, 'deleted_since', fail)
        assert users_db.update_ai_user_profile(UID, profile_text=TEXT + FILES, source='exploration') == {}
    assert users_db.get_ai_user_profile(UID)['profile_text'] == TEXT + FILES
    delete(db, 'new')
    assert users_db.get_ai_user_profile(UID) is None


def test_a_deletion_of_one_owner_leaves_the_others_profile(db):  # noqa: F811
    same = profile(sources_read_at=NOW.isoformat())
    delete(db, 'gone')
    assert ai_profile_current.current_profile(UID, same, client=db) is None
    assert ai_profile_current.current_profile('somebody else', same, client=db) == same


def test_a_deletion_stored_with_an_old_time_counts_within_the_hour(db):  # noqa: F811
    same = profile(sources_read_at=(NOW - timedelta(hours=2)).isoformat())
    assert ai_profile_current.current_profile(UID, same, client=db)
    delete(db, 'gone', at=NOW - timedelta(hours=1))
    assert ai_profile_current.current_profile(UID, same, client=db)
    ((key, (client, full, last, retired)),) = ai_profile_current._checked.items()
    ai_profile_current._checked[key] = (client, full - timedelta(hours=1), last, retired)
    assert ai_profile_current.current_profile(UID, same, client=db) is None


def test_only_asking_for_a_new_profile_takes_an_earlier_check(db, checks, no_shared_cache):  # noqa: F811
    store(db, profile(written=datetime.now(timezone.utc)))
    reads = checks.calls
    assert users_db.ai_user_profile_for_schedule(UID) and len(reads) == 1
    assert users_db.ai_user_profile_for_schedule(UID) and len(reads) == 1
    delete(db, 'gone')
    assert users_db.ai_user_profile_for_schedule(UID) and len(reads) == 1
    assert users_db.get_ai_user_profile(UID) is None and len(reads) == 2  # A reader looks now.
    assert users_db.ai_user_profile_for_schedule(UID) is None and len(reads) == 2

    ai_profile_current._checked.clear()
    store(db, profile(written=datetime.now(timezone.utc) + timedelta(seconds=30)))
    assert users_db.ai_user_profile_for_schedule(UID)
    ((key, (client, full, last, retired)),) = ai_profile_current._checked.items()
    ai_profile_current._checked[key] = (client, full, last - ai_profile_current.CHECKED_LATELY, retired)
    delete(db, 'later', at=datetime.now(timezone.utc) + timedelta(minutes=1))
    assert users_db.ai_user_profile_for_schedule(UID) is None  # Minutes later it looks again.


def test_a_check_reads_each_deletion_record_once(db):  # noqa: F811
    store(db, profile())
    for i in range(20):
        at = datetime.now(timezone.utc) - timedelta(minutes=30)
        user(db).collection('deleted_conversations').document(str(i)).set({'deleted_at': at, 'empty_recording': True})

    def cost():
        allowance = budget()
        assert conversations_v3_context.profile(UID, allowance)['profile_text'] == TEXT
        return allowance.max_documents - allowance.remaining_documents - 1  # The account itself.

    assert [cost(), cost(), cost()] == [20, 1, 1]
    delete(db, 'later')
    assert 'profile_text' not in conversations_v3_context.profile(UID, budget())
