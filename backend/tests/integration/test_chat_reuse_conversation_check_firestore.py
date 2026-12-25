"""Chat context and the AI profile follow the shared conversation check when they reuse stored text.

Loopback Firestore only. Every name and number is invented.
"""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import ai_profile_deletion, chat as chat_db, chat_context_reads, conversation_markers, users as users_db
from database.chat_context import ChatContextStore
from database.conversation_tombstones import deletion_metadata
from database.messaging import MessagingStore
from utils import ai_profile_refresh
from utils.messaging import history
from utils.messaging.context import digest_text, refresh

if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
    pytest.skip('Local Firestore emulator not requested', allow_module_level=True)

UID = 'u'
SECRET = 'Quillmarsh'
NOW = datetime.now(timezone.utc)


@pytest.fixture
def db(monkeypatch):
    client = firestore.Client(project='demo-reuse-' + uuid4().hex[:10], credentials=AnonymousCredentials())
    for module in (chat_db, users_db):
        monkeypatch.setattr(module, 'db', client)
    monkeypatch.setattr(ai_profile_deletion, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(ai_profile_refresh, 'get_firestore_client', lambda: client)
    client.collection('users').document(UID).set({'name': 'x'})
    yield client
    client.close()


def user(db):
    return db.collection('users').document(UID)


def delete(db, conversation_id, *, at=None, created_at=None, **row):
    created_at = created_at or NOW - timedelta(hours=3)
    marker = deletion_metadata(
        conversation_id, {'created_at': created_at, 'started_at': created_at, **row}, at or datetime.now(timezone.utc)
    )
    user(db).collection('deleted_conversations').document(conversation_id).set(marker)


def say(db, key, sender, text, *cited, session='s', minute=0, **fields):
    row = {
        'id': key,
        'chat_session_id': session,
        'plugin_id': None,
        'text': text,
        'sender': sender,
        'memories_id': list(cited),
        'created_at': NOW - timedelta(hours=2) + timedelta(minutes=minute),
        **fields,
    }
    user(db).collection('messages').document(key).set(row)


@pytest.fixture
def chats(db):
    say(db, 'q', 'human', 'Who sells the paint?', minute=1)
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'gone', minute=2)
    say(db, 'b', 'ai', 'The paint shed opens at nine.', 'kept', minute=3)
    say(db, 'c', 'ai', 'I can help with the paint.', minute=4)
    # Six conversations cited, five cards stored: the deleted one is only in the full list.
    cards = [f'k{i}' for i in range(5)]
    say(db, 'd', 'ai', f'Paint: {SECRET} and five others.', *cards, minute=5, cited_conversation_ids=[*cards, 'gone'])
    # The Mac app keeps its source cards in the message and leaves memories_id empty.
    card = {'type': 'citation', 'kind': 'conversation', 'sourceId': 'gone'}
    say(db, 'e', 'ai', f'The paint comes from {SECRET}.', minute=6, content_blocks=[card])
    delete(db, 'gone')
    return db


def texts(rows):
    return ' '.join(row['text'] for row in rows)


def unreadable(monkeypatch):
    from database import conversation_sources

    def fail(*args, **kwargs):
        raise conversation_markers.ConversationMarkersUnavailable('unreadable')

    monkeypatch.setattr(conversation_sources, 'deleted_ids', fail)


def reused(db):
    """Everything a new answer or the profile can read from old chats."""
    return {
        'this chat': texts(chat_context_reads.get_cache_aligned_messages(UID, chat_session_id='s')),
        'other chats': digest_text(chat_context_reads.get_recent_activity(UID, exclude_session='another')),
        'search': texts(history.search_history(UID, 'paint')),
        'profile': ' '.join(ai_profile_refresh._messages(UID)),
    }


def test_reuse_follows_the_shared_conversation_check(chats):
    for reader, text in reused(chats).items():
        assert SECRET not in text, reader
        assert 'opens at nine' in text and 'I can help' in text and 'Who sells' in text, reader


def test_the_chat_screen_does_not_change(chats):
    rows = chat_db.get_messages(UID, limit=20, chat_session_id='s')
    assert SECRET in texts(rows) and len(rows) == 6


def test_a_failed_check_leaves_answers_with_a_source_out(chats, monkeypatch):
    unreadable(monkeypatch)
    for reader, text in reused(chats).items():
        assert SECRET not in text and 'opens at nine' not in text, reader
        assert 'I can help' in text and 'Who sells' in text, reader


def test_search_looks_further_when_answers_drop_out(db):
    for i in range(30):
        say(db, f'old{i}', 'ai', f'paint {i}', 'kept', minute=i)
        say(db, f'new{i}', 'ai', f'paint {SECRET}', 'gone', minute=60 + i)
    delete(db, 'gone')
    rows = history.search_history(UID, 'paint')
    assert len(rows) == 20 and SECRET not in texts(rows)


def test_a_summary_is_written_again_when_a_source_changes(db):
    user(db).collection('chat_sessions').document('s').set({'id': 's'})
    say(db, '0', 'ai', f'{SECRET} sells the paint.', 'gone', minute=1)
    say(db, '1', 'ai', 'The shed opens at nine.', 'kept', minute=2)
    say(db, '2', 'human', 'Thanks', minute=3)
    store = ChatContextStore(messaging=MessagingStore(firestore_client=db))

    async def summary(uid, text):
        return text[-2000:]

    asyncio.run(refresh(UID, 's', ['2'], store=store, summary=summary))
    assert SECRET in store.load(UID, 's')['summary'] and SECRET in store.load_for_turn(UID, 's')['summary']

    delete(db, 'unrelated')
    assert SECRET in store.load_for_turn(UID, 's')['summary']

    delete(db, 'gone')
    assert 'summary' not in store.load(UID, 's') and 'summary' not in store.load_for_turn(UID, 's')

    asyncio.run(refresh(UID, 's', ['2'], store=store, summary=summary))
    written = store.load_for_turn(UID, 's')['summary']
    assert SECRET not in written and 'opens at nine' in written

    # One stored before sources were kept can't be checked, so it isn't used.
    state = store.load(UID, 's')
    revision = state['revision']
    store.save(UID, 's', {'generation': state['generation'], 'summary': SECRET}, revision)
    assert 'summary' not in store.load_for_turn(UID, 's')


def profile(source='backend', written=NOW - timedelta(hours=1)):
    return {'profile_text': f'- Buys paint from {SECRET}', 'source': source, 'refreshed_at': written.isoformat()}


@pytest.mark.parametrize(
    ('stored', 'deleted', 'kept', 'owed'),
    [
        pytest.param(profile(), {}, False, True, id='written while the conversation was there'),
        pytest.param(profile('client'), {}, False, True, id='written by an old app'),
        pytest.param({'profile_text': SECRET}, {}, False, True, id='unknown age'),
        pytest.param(profile(), {'created_at': NOW - timedelta(minutes=5)}, True, False, id='conversation began later'),
        pytest.param(
            profile(),
            {'created_at': NOW - timedelta(minutes=5), 'sync_merged_from': ['older']},
            False,
            True,
            id='began later but holds an older one',
        ),
        pytest.param(
            profile(written=NOW + timedelta(minutes=5)), {'at': NOW}, True, False, id='written after the deletion'
        ),
        pytest.param(profile('user_edit'), {}, True, False, id="the person's own text"),
    ],
)
def test_which_profile_a_deletion_removes(db, stored, deleted, kept, owed):
    user(db).update({'ai_user_profile': stored})
    delete(db, 'gone', **deleted)
    assert users_db.forget_ai_user_profile(UID, 'gone') is owed
    row = user(db).get().to_dict()
    assert row.get('ai_user_profile') == (stored if kept else None)
    assert row['name'] == 'x'
    # The two readers of the stored field, one of them behind the short cache.
    assert users_db.get_ai_user_profile_fresh(UID) == (stored if kept else None)
    assert users_db.get_ai_user_profile(UID) == (stored if kept else None)


def test_a_refresh_that_started_before_the_deletion_stores_nothing(db):
    mark = ai_profile_deletion.deletion_mark(UID)
    delete(db, 'gone')
    users_db.forget_ai_user_profile(UID, 'gone')
    late = profile()
    assert not users_db.write_ai_user_profile_if_unchanged(UID, '', late, deletion_mark=mark, firestore_client=db)
    assert 'ai_user_profile' not in user(db).get().to_dict()
    mark = ai_profile_deletion.deletion_mark(UID)
    assert users_db.write_ai_user_profile_if_unchanged(UID, '', late, deletion_mark=mark, firestore_client=db)


def test_profile_tasks_follow_the_shared_conversation_check(db, monkeypatch):
    delete(db, 'gone')
    rows = [{'description': SECRET, 'conversation_id': 'gone'}, {'description': 'Buy tape', 'conversation_id': 'kept'}]
    monkeypatch.setattr(ai_profile_refresh, 'action_items_db', SimpleNamespace(get_action_items=lambda *a, **k: rows))
    assert ai_profile_refresh._tasks(UID) == ['[todo/medium] Buy tape']


def test_deletions_in_a_row_make_one_refresh(db, monkeypatch):
    user(db).update({'ai_user_profile': profile()})
    waits, runs, start = [], [], datetime.now(timezone.utc)
    clock = [start]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(ai_profile_refresh, 'datetime', Clock)
    monkeypatch.setattr(ai_profile_deletion, 'datetime', Clock)
    monkeypatch.setattr(ai_profile_refresh._after_deletion, 'schedule', lambda item, delay: waits.append((item, delay)))
    monkeypatch.setattr(
        ai_profile_refresh, '_refresh_under_cooldown', lambda uid, source: runs.append(uid) or 'written'
    )

    for i in range(4):  # At 0, 40, 80 and 120 s.
        clock[0] = start + timedelta(seconds=40 * i)
        delete(db, f'gone{i}')
        ai_profile_refresh.forget_profile_after_deletion(UID, f'gone{i}')
    assert waits == [((UID, 1), 60.0)] * 4

    outcomes = []
    for i in range(4):  # Each wait ends a minute after its own deletion.
        clock[0] = start + timedelta(seconds=40 * i + 61)
        outcomes.append(ai_profile_refresh._refresh_after_deletion(UID, 1))
    assert outcomes == ['later_deletion'] * 3 + ['written'] and runs == [UID]
