"""Admission, on-demand deferral with no deadline, and explicit-open promotion for automatic V3 work."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database import agent_reader, mcp_conversation_pages
from routers import conversations as routes
from tests.unit.test_conversations_v3_review import builder, source  # noqa: F401
from tests.unit.test_conversations_v3_transactions import strict  # noqa: F401
from utils.conversations.v3 import policy, service, size_check, triggers, unopened
from utils.mcp_server import auth as mcp_auth

NOW = datetime.now(timezone.utc)
PATH = ('users', 'u', 'conversations', 'c')


@pytest.fixture
def account(monkeypatch):
    client = Mock()
    query = client.collection.return_value.where.return_value.select.return_value.limit.return_value
    query.stream.return_value = []
    monkeypatch.setattr(unopened.store, 'get_firestore_client', lambda: client)
    redis = Mock()
    redis.mget.return_value = [None]
    redis.get.return_value = None
    monkeypatch.setattr(unopened.redis_db, 'request_deadline_redis_client', lambda: redis)
    return query, redis


def candidate(**extra):
    return {
        'id': 'c',
        'status': 'processing',
        'v3_derived': True,
        'v3_process_pending': True,
        'finished_at': NOW,
        'sync_content_revision': 3,
        'transcript_segments': [{'text': 'hello there'}],
        **extra,
    }


@pytest.mark.parametrize('switch', ['off', 'on'])
@pytest.mark.asyncio
async def test_builder_commits_transcript_and_defers_with_no_deadline(builder, account, monkeypatch, switch):
    committed, _ = builder
    monkeypatch.setenv('OMI_V3_UNOPENED_DELAY', switch)
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://example.invalid')
    recording = source(
        started_at=NOW - timedelta(minutes=20),
        finished_at=NOW - timedelta(minutes=19),
        transcript_segments=[{'text': 'a detailed synthetic plan for tomorrow ' * 40, 'start': 0, 'end': 60}],
    )
    monkeypatch.setattr(unopened.store, 'load', lambda *a, **kw: ({'r': recording}, {}, []))
    queue = Mock(return_value=True)
    monkeypatch.setattr(triggers, 'enqueue_named_task', queue)
    await service.reconcile('u')
    (row,) = committed[0][4]
    queue.assert_not_called()
    if switch == 'off':
        account[0].stream.assert_not_called()
        assert row['v3_process_pending'] and not row.get('v3_unopened')
        return
    assert row['v3_unopened']
    encoded = row[size_check.CHECKED_ENCODING]
    assert encoded['status'] == 'completed' and encoded['transcript_segments']
    assert mcp_conversation_pages.is_listed_card(encoded)
    assert not encoded.get('processing_deferred')
    # No deadline: the row leaves the pending marker every scan and sweep queries, and no task is scheduled.
    assert encoded['v3_process_pending'] is False and not encoded.get('v3_process_retry_after')


@pytest.mark.parametrize('credential', [0, 1, 2, 'error', 'opened'])
def test_exempt_accounts_and_prior_opens_stay_eager(account, credential):
    query, redis = account
    if credential == 'error':
        query.stream.side_effect = TimeoutError()
    elif credential == 'opened':
        redis.mget.return_value = ['1']
    else:
        query.stream.side_effect = [[]] * credential + [[object()]]
    row = candidate()
    unopened.mark('u', [row], {}, NOW)
    assert row == candidate()


@pytest.mark.parametrize('cached', ['1', b'1', '0'], ids=['reader', 'reader_bytes', 'not_reader'])
def test_cached_reader_answer_costs_no_lookups(account, cached):
    query, redis = account
    redis.get.return_value = cached
    row = candidate()
    unopened.mark('u', [row], {}, NOW)
    query.stream.assert_not_called()
    redis.set.assert_not_called()
    assert row.get('v3_unopened') is (None if cached != '0' else True)


@pytest.mark.parametrize('reader', [False, True])
def test_unknown_reader_is_looked_up_once_and_cached(account, reader):
    query, redis = account
    query.stream.return_value = [object()] if reader else []
    row = candidate()
    unopened.mark('u', [row], {}, NOW)
    ttl = agent_reader.READER_SECONDS if reader else agent_reader.NON_READER_SECONDS
    redis.set.assert_called_once_with('v3:agent_reader:u', '1' if reader else '0', ex=ttl, nx=True)
    assert row.get('v3_unopened') is (None if reader else True)


def test_hosted_mcp_auth_stamps_reader_without_touching_conversations(monkeypatch):
    redis = Mock()
    monkeypatch.setattr(agent_reader.redis_db, 'request_deadline_redis_client', lambda: redis)
    context = SimpleNamespace(uid='u')
    monkeypatch.setattr(mcp_auth, '_authenticate_mcp_token', lambda token, request: context)
    assert mcp_auth.authenticate_mcp_request('Bearer oauth-token') is context
    redis.set.assert_called_once_with('v3:agent_reader:u', '1', ex=agent_reader.READER_SECONDS)
    redis.set.side_effect = ConnectionError()
    assert mcp_auth.authenticate_mcp_request('Bearer oauth-token') is context


def test_reader_stamp_then_admission_stays_eager(account, monkeypatch):
    query, redis = account
    store = {}

    def write(key, value, ex=None, nx=False):
        if nx:
            store.setdefault(key, value)
        else:
            store[key] = value

    redis.set.side_effect = write
    redis.get.side_effect = store.get
    agent_reader.note('u')
    row = candidate()
    unopened.mark('u', [row], {}, NOW)
    assert row == candidate()
    query.stream.assert_not_called()


@pytest.mark.parametrize(
    'change',
    [
        dict(manual_end=True),
        dict(backfilled=True),
        dict(is_locked=True),
        dict(finished_at=NOW - unopened.FRESH),
        dict(v3_rewrites=1),
    ],
)
def test_exclusions_cost_no_lookups(account, change):
    row = candidate(**change)
    unopened.mark('u', [row], {}, NOW)
    account[0].stream.assert_not_called()


def test_replanned_deferred_row_stays_deferred_after_fresh_window(account):
    row = candidate(finished_at=NOW - 10 * unopened.FRESH)
    unopened.mark('u', [row], {'c': {'v3_unopened': True, 'v3_process_pending': False}}, NOW)
    assert row['v3_unopened'] and row['v3_process_pending'] is False


class PendingScan:
    """The owner-scoped pending scan's query shape, filtering on the equality the real index serves."""

    def __init__(self, rows):
        self.rows = rows

    def where(self, *, filter):
        assert (filter.field_path, filter.op_string, filter.value) == ('v3_process_pending', '==', True)
        return PendingScan([row for row in self.rows if row.get('v3_process_pending') is True])

    def order_by(self, *_):
        return self

    def limit(self, _):
        return self

    def stream(self):
        return [
            SimpleNamespace(id=row['id'], exists=True, update_time=None, to_dict=lambda row=row: dict(row))
            for row in self.rows
        ]


def test_deferred_row_is_invisible_to_pending_scans_until_open(account):
    deferred, eager = candidate(), candidate(id='e')
    unopened.mark('u', [deferred], {}, NOW)
    # The account fixture already stubs the shared store client; route its owner collection to the scan.
    client = service.store.get_firestore_client()
    client.collection.return_value.document.return_value.collection.return_value = PendingScan([deferred, eager])
    assert [row['id'] for row in service.pending_processing('u')] == ['e']


@pytest.fixture
def enqueue_summary(strict, monkeypatch):
    monkeypatch.setattr(unopened.store, 'get_firestore_client', lambda: strict)
    enqueue = Mock()
    monkeypatch.setattr(triggers, 'enqueue_summary', enqueue)
    return enqueue


@pytest.mark.parametrize('change', [{}, {'sync_content_revision': 4}, {'deleted': True}, {'is_locked': True}])
def test_only_current_open_can_release_once(strict, enqueue_summary, change):
    row = candidate(status='completed', v3_unopened=True, v3_process_pending=False)
    strict.rows[PATH] = {**row, **change}
    unopened.promote('u', row)
    unopened.promote('u', row)
    if change:
        enqueue_summary.assert_not_called()
        assert strict.rows[PATH]['v3_unopened'] and not strict.rows[PATH]['v3_process_pending']
    else:
        enqueue_summary.assert_called_once_with('u', strict.rows[PATH], source='summary_open', user_ended=True)
        assert strict.rows[PATH]['v3_process_pending'] and not strict.rows[PATH]['v3_unopened']
        assert policy.processing_due(strict.rows[PATH], NOW)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'intent,poll,opens', [(None, False, False), ('0', False, False), ('1', True, False), ('1', False, True)]
)
async def test_only_explicit_gui_detail_and_stream_promote(monkeypatch, intent, poll, opens):
    row = candidate(status='completed', v3_unopened=True)
    request = SimpleNamespace(
        headers={'X-Omi-Recording-Detail': intent}, query_params={'status_poll': '1' if poll else '0'}
    )
    monkeypatch.setattr(routes, '_get_valid_conversation_by_id', lambda *a, **kw: row)
    monkeypatch.setattr(routes, 'require_generated_compute', lambda *a: None)
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    monkeypatch.setattr(routes.transcribing_hold, 'read_admissions', lambda *a: {})
    monkeypatch.setattr(routes.v3_first_open, 'note', Mock())
    promote = Mock()
    monkeypatch.setattr(unopened, 'promote', promote)
    prepare = AsyncMock(return_value=None)
    monkeypatch.setattr(routes.v3_summary, 'prepare', prepare)
    detail = routes.get_conversation_by_id('c', source=None, uid='u', request=request)
    assert detail['transcript_segments'] == row['transcript_segments']
    assert promote.call_count == int(opens)
    await routes.conversation_summary_stream('c', 'u', request=request)
    assert promote.call_count == 2 * int(opens)
    assert prepare.await_count == int(opens)


def test_open_dispatch_failure_leaves_the_sweep_backstop(strict, enqueue_summary):
    row = candidate(status='completed', v3_unopened=True, v3_process_pending=False)
    enqueue_summary.side_effect = TimeoutError()
    strict.rows[PATH] = row.copy()
    unopened.promote('u', row)
    assert strict.rows[PATH]['v3_process_pending'] is True and not strict.rows[PATH]['v3_unopened']
    assert policy.processing_due(strict.rows[PATH], NOW)
