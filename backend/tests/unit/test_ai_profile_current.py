"""The generated AI profile stops being used with the deletion record, which every delete writes first.

The delete itself does nothing for the profile, so nothing about the profile can fail or delay it.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient

from database import ai_profile_current as current, conversation_sources, live_sources
from database import users as users_db
from routers import mcp as mcp_router
from tests.unit.test_ai_profile_refresh import wired  # noqa: F401 - fixture
from tests.unit.test_conversation_delete_accept import (  # noqa: F401 - fixtures
    GATE_PATH,
    UID,
    _conversation_path,
    _erasure,
    _gate_doc,
    _hidden,
    _hold,
    _tombstone,
    cascade,
    gate_client,
    plane,
)
from utils import ai_profile_refresh as refresh
from utils.mcp_server.handlers import other as mcp_other

REAL = {'usable_profile': current.usable_profile, 'current_profile': current.current_profile}
WRITTEN = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
LATER = WRITTEN + timedelta(hours=1)


class Records:
    """``users/{uid}/deleted_conversations`` as Firestore answers a range query: other types never match."""

    def __init__(self, rows):
        self.rows, self.since, self.count, self.fail = rows, None, None, None

    def collection(self, name):
        assert name in ('users', current.TOMBSTONES)
        return self

    def document(self, uid):
        return Records(self.rows)

    def where(self, *, filter):
        assert (filter.field_path, filter.op_string) == ('deleted_at', '>=')
        self.since = filter.value
        return self

    def select(self, fields):
        return self

    def limit(self, count):
        self.count = count
        return self

    def stream(self, **kwargs):
        rows = self.rows() if callable(self.rows) else self.rows
        if self.since is not None:
            rows = [r for r in rows if isinstance(r.get('deleted_at'), datetime) and r['deleted_at'] >= self.since]
        return [
            SimpleNamespace(
                to_dict=lambda row=row: dict(row), create_time=row.get('deleted_at') or datetime.now(timezone.utc)
            )
            for row in rows[: self.count]
        ]


def profile(source='backend', written=WRITTEN):
    return {'profile_text': '- Collects maps', 'source': source, 'refreshed_at': written.isoformat()}


@pytest.mark.parametrize(
    ('stored', 'records', 'used'),
    [
        pytest.param(profile(), [], True, id='nothing deleted'),
        pytest.param(profile(), [{'deleted_at': LATER}], False, id='deleted later'),
        pytest.param(profile('client'), [{}], False, id='an app text and any deletion'),
        pytest.param(profile('client'), [{'deleted_at': LATER}], False, id='written by an old app'),
        pytest.param(profile(), [{'deleted_at': WRITTEN - timedelta(minutes=1)}], True, id='deleted before'),
        pytest.param(profile(), [{'deleted_at': WRITTEN - timedelta(seconds=1)}], False, id="another server's clock"),
        pytest.param(profile(), [{'deleted_at': LATER, 'legal_hold_deferred': True}], False, id='legal hold'),
        pytest.param(profile(), [{'deleted_at': LATER, 'sync_merged_into': 'c2'}], True, id='merged, words kept'),
        pytest.param(profile(), [{'deleted_at': LATER, 'empty_recording': True}], True, id='empty recording'),
        pytest.param(
            profile(), [{'deleted_at': LATER, 'empty_recording': True}] * current.MAX_RECORDS, False, id='too many'
        ),
        pytest.param(
            profile(),
            [{'deleted_at': LATER, 'empty_recording': True}, {'deleted_at': LATER}],
            False,
            id='a deletion among empty recordings',
        ),
        pytest.param(profile('user_edit'), [{'deleted_at': LATER}], True, id="the person's own edit"),
        pytest.param({'profile_text': 'x'}, [{'deleted_at': WRITTEN}], False, id='unknown age'),
        pytest.param({'profile_text': 'x', 'refreshed_at': 7}, [{}], False, id='unreadable age'),
        pytest.param({'profile_text': 'x'}, [], True, id='unknown age, nothing deleted'),
        pytest.param(profile(written=WRITTEN.replace(tzinfo=None)), [{'deleted_at': LATER}], False, id='no offset'),
        pytest.param(None, [{'deleted_at': LATER}], True, id='no profile'),
    ],
)
def test_which_stored_profile_is_used(stored, records, used):
    assert current.usable_profile(UID, stored, client=Records(records)) == (stored if used else None)


def test_an_unreadable_check_means_no_profile():
    def unreadable():
        raise TimeoutError

    assert current.usable_profile(UID, profile(), client=Records(unreadable)) is None
    assert current.usable_profile(UID, profile('user_edit'), client=Records(unreadable)) is not None


@pytest.fixture
def stored(monkeypatch, plane):  # noqa: F811
    """The real reader, cache included, over the same store the real delete route writes."""
    prefix = f'users/{UID}/{current.TOMBSTONES}/'
    records = Records(lambda: [row for path, row in list(plane.docs.items()) if path.startswith(prefix)])
    state = SimpleNamespace(profile=profile(), records=records)
    monkeypatch.setattr(users_db, 'db', records)
    monkeypatch.setattr(users_db, 'get_or_fetch', lambda policy, uid, fetch: state.profile)
    return state


def delete(cascade, conversation_id='c1'):  # noqa: F811
    with TestClient(cascade.app) as client:
        return client.delete(f'/v1/conversations/{conversation_id}?cascade=true')


def test_a_delete_retires_the_profile_at_once(plane, cascade, stored):  # noqa: F811
    assert users_db.get_ai_user_profile(UID) == stored.profile
    assert delete(cascade).status_code == 204
    assert users_db.get_ai_user_profile(UID) is None
    assert f'users/{UID}' not in plane.docs, 'the delete does not write the account for the profile'


@pytest.mark.parametrize('busy', [False, True])
def test_a_broken_profile_check_changes_nothing_about_the_delete(plane, cascade, stored, busy):  # noqa: F811
    def broken():
        raise ConnectionError

    stored.records.rows = broken
    if busy:
        plane.docs[GATE_PATH] = _gate_doc()  # Another delete runs, so this one is accepted and owed.
    assert delete(cascade).status_code == 204
    assert _tombstone(plane, 'c1') and _hidden(plane, 'c1')
    assert bool(_erasure(plane, 'c1')) is busy and (cascade.erased == ['c1']) is not busy
    assert users_db.get_ai_user_profile(UID) is None


def test_a_legal_hold_erases_nothing_but_retires_the_profile(plane, cascade, stored):  # noqa: F811
    _hold(plane)
    assert delete(cascade).status_code == 204
    assert cascade.erased == [] and plane.docs[_conversation_path('c1')]['deleted'] is True
    assert stored.profile['profile_text'] and users_db.get_ai_user_profile(UID) is None


@pytest.mark.parametrize('odd', ['31/02/1970', -1, datetime.min, datetime(9999, 12, 31), None, {'seconds': 'x'}])
def test_an_odd_recording_date_never_blocks_a_delete(plane, cascade, stored, odd):  # noqa: F811
    plane.docs[_conversation_path('c1')] = {'created_at': odd, 'started_at': odd, 'sync_merged_from': []}
    assert delete(cascade).status_code == 204
    assert _tombstone(plane, 'c1') and users_db.get_ai_user_profile(UID) is None


def test_a_refresh_an_older_server_began_before_the_delete_is_not_used(plane, cascade, stored):  # noqa: F811
    began = datetime.now(timezone.utc) - timedelta(seconds=20)
    assert delete(cascade).status_code == 204
    stored.profile = profile(written=began)  # It stores its result after the delete, unaware of it.
    assert users_db.get_ai_user_profile(UID) is None
    stored.profile = profile(written=datetime.now(timezone.utc) + timedelta(minutes=2))
    assert users_db.get_ai_user_profile(UID) == stored.profile


def test_many_deletions_make_one_new_profile(wired, monkeypatch):  # noqa: F811
    store, lock, _calls = wired
    start, clock, rows, held = WRITTEN + timedelta(hours=2), [None], [], [None]
    records = Records(rows)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    def cooldown(uid, ttl, token=None):
        if held[0] and clock[0] < held[0]:
            return False
        held[0] = clock[0] + timedelta(seconds=ttl)
        return True

    monkeypatch.setattr(refresh, 'datetime', Clock)
    monkeypatch.setattr(refresh, 'deleted_since', lambda uid, since: current.deleted_since(uid, since, client=records))
    monkeypatch.setattr(
        refresh.users_db, 'get_ai_user_profile_and_time', lambda uid: (store.profile, clock[0].isoformat())
    )
    monkeypatch.setattr(current, 'datetime', Clock)
    for name in ('usable_profile', 'current_profile'):
        check = REAL[name]
        monkeypatch.setattr(refresh, name, lambda uid, p, check=check: check(uid, p, client=records))
    monkeypatch.setattr(refresh.users_db, 'get_ai_user_profile', lambda uid: refresh.usable_profile(uid, store.profile))
    monkeypatch.setattr(
        refresh.users_db, 'get_checked_ai_user_profile', lambda uid: refresh.current_profile(uid, store.profile)
    )
    monkeypatch.setattr(refresh.redis_db, 'try_acquire_ai_profile_auto_cooldown', cooldown)
    store.profile = profile(written=start - timedelta(minutes=5))

    outcomes = []
    for i in range(40):  # One deletion every 40 s, and something asks for the profile after each.
        clock[0] = start + timedelta(seconds=40 * i)
        rows.append({'deleted_at': clock[0]})
        outcomes.append(refresh.refresh_if_stale(UID))
    assert set(outcomes) == {'recent_deletion'} and store.writes == []

    for minutes in (2, 3, 4):
        clock[0] = start + timedelta(seconds=40 * 39, minutes=minutes)
        outcomes.append(refresh.refresh_if_stale(UID))
    assert outcomes[-3:] == ['written', 'fresh', 'fresh'] and len(store.writes) == 1

    rows.append({'deleted_at': clock[0]})
    clock[0] += timedelta(minutes=2)
    assert refresh.refresh_if_stale(UID) == 'cooldown'  # At most one an hour, however the deletions fall.
    assert refresh.users_db.get_ai_user_profile(UID) is None


ROWS = [
    {'id': 'a', 'sender': 'ai', 'text': 'answer a', 'memories_id': ['gone']},
    {'id': 'b', 'sender': 'human', 'text': 'question b', 'memories_id': ['gone']},
    {'id': 'c', 'sender': 'ai', 'text': 'answer c', 'memories_id': ['kept']},
    {'id': 'd', 'sender': 'ai', 'text': 'answer d', 'memories_id': ['gone', 'kept']},
    {'id': 'e', 'sender': 'ai', 'text': 'answer e', 'memories_id': []},
    {'id': 'f', 'sender': 'human', 'text': 'question f', 'memories_id': []},
]


@pytest.fixture
def mcp_chat(monkeypatch):
    """A stored chat of six, two of them answers from a deleted conversation."""

    def page(uid, *, limit, offset, caller_checks_sources, budget):
        assert caller_checks_sources
        return [dict(row) for row in ROWS[offset : offset + limit]]

    def read(uid, ids, **options):
        return {
            key: live_sources.Source(live_sources.State.gone if key == 'gone' else live_sources.State.live, key)
            for key in ids
        }

    def batches(uid, first, *, budget):
        yield [dict(row) for row in ROWS[:first]]
        yield [dict(row) for row in ROWS[first:]]

    monkeypatch.setattr(mcp_other.chat_db, 'get_messages', page)
    monkeypatch.setattr(mcp_other.chat_db, 'iter_main_chat_batches', batches)
    monkeypatch.setattr(conversation_sources, 'has_markers', lambda uid, **options: True)
    monkeypatch.setattr(live_sources, 'read', read)
    return monkeypatch


def unreadable_sources(monkeypatch):
    def fail(uid, ids, **options):
        return {key: live_sources.Source(live_sources.State.unread, key) for key in ids}

    monkeypatch.setattr(live_sources, 'read', fail)


def test_the_mcp_chat_tool_leaves_out_answers_from_deleted_conversations(mcp_chat):
    def read(**arguments):
        result = mcp_other.get_chat_messages(UID, arguments)
        return [message['id'] for message in result['messages']], result.get('next_cursor')

    assert read() == (['b', 'c', 'e', 'f'], None)
    seen, cursor = read(limit=1)
    assert seen == []
    for _ in range(8):  # The answer left out keeps its place, so no message is skipped or repeated.
        if not cursor:
            break
        ids, cursor = read(limit=1, cursor=cursor)
        seen += ids
    assert seen == ['b', 'c', 'e', 'f'] and not cursor

    unreadable_sources(mcp_chat)
    with pytest.raises(mcp_other.ToolExecutionError) as error:  # The client can ask for the same page again.
        read()
    assert error.value.http_status == 503


@pytest.fixture
def rest_chat(mcp_chat):
    """``GET /v1/mcp/chat``, which a released client pages by how many messages it has received."""

    def read(**arguments):
        response = Response()
        try:
            rows = mcp_router.get_chat_messages(
                response, **{'limit': 2, 'offset': 0, 'cursor': None, **arguments}, uid=UID
            )
        except HTTPException as error:
            return error.status_code
        return [row['id'] for row in rows], response.headers.get('X-Next-Cursor')

    return read


@pytest.mark.parametrize('limit', [1, 2, 3, 10])
def test_an_older_mcp_client_reads_every_message_once(rest_chat, limit):
    seen = []
    while True:  # It stops at the first short page.
        rows, _ = rest_chat(limit=limit, offset=len(seen))
        seen += rows
        if len(rows) < limit:
            break
    assert seen == ['b', 'c', 'e', 'f']


def test_an_older_mcp_client_can_go_on_with_the_cursor(rest_chat):
    rows, cursor = rest_chat(limit=2)
    assert rows == ['b', 'c'] and cursor
    rows, cursor = rest_chat(limit=2, cursor=cursor)
    assert rows == ['e', 'f'] and not cursor


def test_an_older_mcp_client_gets_a_retryable_error_for_a_failed_check(rest_chat, mcp_chat):
    unreadable_sources(mcp_chat)
    assert rest_chat() == 503


def test_an_owner_without_deletions_pages_as_before(rest_chat, mcp_chat):
    everything = lambda uid, ids, **options: {key: live_sources.Source(live_sources.State.live, key) for key in ids}
    mcp_chat.setattr(conversation_sources, 'has_markers', lambda uid, **options: False)
    mcp_chat.setattr(live_sources, 'read', everything)
    assert rest_chat(limit=2, offset=1)[0] == ['b', 'c']


def test_an_answer_keeps_every_conversation_it_cites():
    from utils.chat_citations import cited_conversations

    few, many = [{'id': str(i)} for i in range(5)], [SimpleNamespace(id=str(i)) for i in range(7)]
    assert cited_conversations(few) == {}
    assert cited_conversations(many) == {'cited_conversation_ids': [str(i) for i in range(7)]}
