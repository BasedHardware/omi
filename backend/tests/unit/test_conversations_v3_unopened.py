"""Admission, on-demand deferral with no deadline, and explicit-open promotion for automatic V3 work."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database import agent_reader, mcp_conversation_pages
from database import conversations_v3_leases as leases, conversations_v3_processing as writers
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


@pytest.mark.parametrize(
    'switch',
    ['off', 'on', 'rollback', 'rollback_unlocked', 'rollback_custom', 'rollback_custom_stale', 'rollback_no_cohesion'],
)
@pytest.mark.asyncio
async def test_builder_commits_transcript_and_defers_with_no_deadline(builder, account, strict, monkeypatch, switch):
    committed, outlines = builder
    monkeypatch.setenv('OMI_V3_UNOPENED_DELAY', 'off' if switch == 'off' else 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://example.invalid')
    recording = source(
        started_at=NOW - timedelta(minutes=20),
        finished_at=NOW - timedelta(minutes=19),
        transcript_segments=[{'text': 'a detailed synthetic plan for tomorrow ' * 40, 'start': 0, 'end': 60}],
    )
    existing, cache = {}, []
    monkeypatch.setattr(unopened.store, 'load', lambda *a, **kw: ({'r': recording}, existing, cache))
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

    # Rebuild this published card with late speech large enough to count as a rewrite.
    if switch.startswith('rollback'):
        monkeypatch.setenv('OMI_V3_UNOPENED_DELAY', 'off')
    if switch == 'rollback_unlocked':
        row['title_locked'] = False
    if switch in ('rollback_custom', 'rollback_custom_stale'):
        monkeypatch.setenv('CONVERSATIONS_V3_SILENCE_GAP_SECONDS', '240')
        monkeypatch.setenv('CONVERSATIONS_V3_LOCK_SECONDS', '240')
    if switch == 'rollback_custom_stale':
        row['structured']['title'] = 'Unclear speech'
    if switch == 'rollback_no_cohesion':
        monkeypatch.setattr(service, 'stretch_cohesion_enabled', lambda: False)
    sections = [{'heading': 'Next steps', 'body_markdown': ''}]
    participants = [{'name': 'Sam', 'source': 'transcript'}]
    row['structured'].update(sections=sections, participants=participants)
    outlines.clear()
    existing[row['id']] = row
    cache[:] = committed[-1][5]
    # Custom timing skips late_absorb, but tripling the speech still triggers a stale-title rewrite.
    repeats = 280 if switch == 'rollback_custom_stale' else 80
    recording['transcript_segments'].append({'text': 'late detail ' * repeats, 'start': 4, 'end': 8})
    await service.reconcile('u')
    rebuilt = committed[-1][4][0]
    assert rebuilt['v3_rewrites'] == (0 if switch == 'rollback_custom' else 1)
    assert any('late detail' in segment['text'] for segment in rebuilt['transcript_segments'])
    assert rebuilt['status'] == 'completed' and rebuilt['tile_state'] == 'done'
    assert rebuilt['v3_unopened'] and not rebuilt['v3_process_pending']
    queue.assert_not_called()

    assert not outlines
    assert rebuilt['structured']['sections'] == sections
    assert rebuilt['structured']['participants'] == participants
    assert rebuilt['structured']['title'] == row['structured']['title']
    client = service.store.get_firestore_client()
    client.collection.return_value.document.return_value.collection.return_value = PendingScan([rebuilt])
    assert service.pending_processing('u') == []
    assert not rebuilt.get('v3_memory_pending')

    # A stale detail and its stream race to release the latest transcript.
    cid = rebuilt['id']
    path = ('users', 'u', 'conversations', cid)
    strict.rows[path] = rebuilt[size_check.CHECKED_ENCODING]
    monkeypatch.setattr(unopened.store, 'get_firestore_client', lambda: strict)
    dispatch = Mock()
    monkeypatch.setattr(triggers, 'enqueue_summary', dispatch)
    assert unopened.promote('u', row)
    assert unopened.promote('u', rebuilt)
    dispatch.assert_called_once_with('u', strict.rows[path], source='summary_open', user_ended=True)
    assert strict.rows[path]['v3_process_pending'] and not strict.rows[path]['v3_unopened']
    strict.rows['users', 'u', leases.LEASE_COLLECTION, 'summary-' + cid] = {
        'token': 'writer',
        'until': NOW + timedelta(hours=1),
    }
    notes = {'title': 'Plan', 'sections': [{'heading': 'Update', 'body_markdown': 'Late detail.'}]}
    writers.store_summary('u', cid, 'writer', 1, notes, rebuilt['finished_at'])
    assert strict.rows[path]['structured']['sections'] == notes['sections']
    assert strict.rows[path]['summary_covers_through'] == rebuilt['finished_at']


def test_outline_reuse_never_claims_unowned_or_neighboring_speech():
    owner = candidate(v3_unopened=True, v3_process_pending=False)
    group = {'lines': ['first', 'second']}
    for neighbor in (None, {**owner, 'id': 'other'}):
        ownership = Mock()
        ownership.owner_of.side_effect = [owner, neighbor]
        assert unopened.stored_outline(group, ownership) is None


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


@pytest.mark.parametrize('cached', ['1', b'1'])
def test_cached_reader_answer_costs_no_lookups(account, cached):
    query, redis = account
    redis.get.return_value = cached
    row = candidate()
    unopened.mark('u', [row], {}, NOW)
    query.stream.assert_not_called()
    redis.set.assert_not_called()
    assert row == candidate()


def test_new_developer_key_overrides_legacy_negative(account):
    query, redis = account
    redis.get.return_value = b'0'
    query.stream.side_effect = [[], [], [object()]]
    row = candidate()
    unopened.mark('u', [row], {}, NOW)
    assert row == candidate()
    redis.set.assert_called_once_with('v3:agent_reader:u', '1', ex=agent_reader.READER_SECONDS)


@pytest.mark.parametrize('reader', [False, True])
def test_only_positive_credential_results_are_cached(account, reader):
    query, redis = account
    query.stream.return_value = [object()] if reader else []
    row = candidate()
    unopened.mark('u', [row], {}, NOW)
    if reader:
        redis.set.assert_called_once_with('v3:agent_reader:u', '1', ex=agent_reader.READER_SECONDS)
    else:
        redis.set.assert_not_called()
    assert row.get('v3_unopened') is (None if reader else True)


def test_hosted_mcp_auth_stamps_reader_without_touching_conversations(account, monkeypatch):
    query, redis = account
    context = SimpleNamespace(uid='u')
    monkeypatch.setattr(mcp_auth, '_authenticate_mcp_token', lambda token, request: context)
    assert mcp_auth.authenticate_mcp_request('Bearer oauth-token') is context
    redis.set.assert_called_once_with('v3:agent_reader:u', '1', ex=agent_reader.READER_SECONDS)
    query.stream.assert_not_called()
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
def test_open_releases_latest_eligible_revision_once(strict, enqueue_summary, change):
    row = candidate(status='completed', v3_unopened=True, v3_process_pending=False)
    strict.rows[PATH] = {**row, **change}
    blocked = 'deleted' in change or 'is_locked' in change
    assert unopened.promote('u', row) is not blocked
    assert unopened.promote('u', row) is not blocked
    if blocked:
        enqueue_summary.assert_not_called()
        assert strict.rows[PATH]['v3_unopened'] and not strict.rows[PATH]['v3_process_pending']
    else:
        enqueue_summary.assert_called_once_with('u', strict.rows[PATH], source='summary_open', user_ended=True)
        assert strict.rows[PATH]['v3_process_pending'] and not strict.rows[PATH]['v3_unopened']
        assert strict.rows[PATH]['tile_state'] == 'writing'
        assert policy.processing_due(strict.rows[PATH], NOW)


@pytest.fixture
def deferred_route(monkeypatch):
    row = candidate(status='completed', tile_state='done', v3_unopened=True, v3_process_pending=False)
    prepare = AsyncMock(return_value=None)
    monkeypatch.delenv('CONVERSATIONS_V3_LIVE_RECAP_COHORT', raising=False)
    monkeypatch.setattr(routes, '_get_valid_conversation_by_id', lambda *a, **kw: row)
    monkeypatch.setattr(routes, 'require_generated_compute', lambda *a: None)
    monkeypatch.setattr(routes.v3_first_open, 'note', Mock())
    monkeypatch.setattr(routes.v3_summary, 'prepare', prepare)
    return row, prepare


@pytest.mark.asyncio
@pytest.mark.parametrize('entry', ['detail', 'stream'])
@pytest.mark.parametrize(
    'intent,platform,poll,opens',
    [
        (None, 'ios', False, False),
        (None, 'Android', False, False),
        ('0', None, False, False),
        ('1', 'ios', True, False),
        ('1', 'ios', False, True),
        # SCA-3655 F1: only iOS/Android mark opens; any other client's read releases, so none strands a row.
        (None, None, False, True),
        (None, 'macos', False, True),
        (None, 'windows', False, True),
        (None, None, True, False),
    ],
)
async def test_only_explicit_gui_detail_and_stream_promote(
    deferred_route, strict, enqueue_summary, entry, intent, platform, poll, opens
):
    row, prepare = deferred_route
    strict.rows[PATH] = row.copy()
    headers = {k: v for k, v in {'X-Omi-Recording-Detail': intent, 'X-App-Platform': platform}.items() if v}
    request = SimpleNamespace(headers=headers, query_params={'status_poll': '1' if poll else '0'})
    if entry == 'detail':
        tasks = routes.BackgroundTasks()
        detail = routes.get_conversation_by_id('c', source=None, uid='u', request=request, background_tasks=tasks)
        assert detail['transcript_segments'] == row['transcript_segments']
        assert detail['tile_state'] == ('writing' if opens else 'done')
        assert row['tile_state'] == 'done'
        assert strict.rows[PATH]['v3_unopened']
        enqueue_summary.assert_not_called()
        await tasks()
    else:
        await routes.conversation_summary_stream('c', 'u', request=request)
        assert prepare.await_count == int(opens)

    stored = strict.rows[PATH]
    assert stored['v3_unopened'] is not opens
    assert stored['v3_process_pending'] is opens
    if opens:
        enqueue_summary.assert_called_once_with('u', stored, source='summary_open', user_ended=True)
    else:
        enqueue_summary.assert_not_called()


def test_open_dispatch_failure_leaves_the_sweep_backstop(strict, enqueue_summary):
    row = candidate(status='completed', v3_unopened=True, v3_process_pending=False)
    enqueue_summary.side_effect = TimeoutError()
    strict.rows[PATH] = row.copy()
    assert unopened.promote('u', row)
    assert strict.rows[PATH]['v3_process_pending'] is True and not strict.rows[PATH]['v3_unopened']
    assert policy.processing_due(strict.rows[PATH], NOW)


@pytest.mark.asyncio
async def test_failed_promotion_releases_writer_and_stops_stream(deferred_route, monkeypatch):
    _, prepare = deferred_route
    prepare.return_value = 'token'
    request = SimpleNamespace(headers={'X-Omi-Recording-Detail': '1'}, query_params={})
    monkeypatch.setattr(unopened.store, 'get_firestore_client', Mock(side_effect=TimeoutError()))
    release, stream = Mock(), Mock()
    monkeypatch.setattr(routes.v3_summary.leases, 'release', release)
    monkeypatch.setattr(routes.v3_summary, 'stream', stream)
    with pytest.raises(routes.HTTPException) as error:
        await routes.conversation_summary_stream('c', 'u', request=request)
    assert error.value.status_code == 409
    release.assert_called_once_with('u', 'summary-c', 'token')
    stream.assert_not_called()


@pytest.mark.parametrize(
    'platform, intent, poll, invite',
    [
        ('ios', '1', False, True),
        ('Android', '1', False, True),
        ('macos', '1', False, False),
        ('windows', '1', False, False),
        ('ios', '1', True, False),
        ('ios', '0', False, False),
        ('ios', None, False, False),
    ],
)
@pytest.mark.parametrize('tile', ['done', 'failed'])
def test_detail_only_invites_mobile_stream_without_scheduling_or_charging(
    deferred_route, monkeypatch, platform, intent, poll, invite, tile
):
    row, prepare = deferred_route
    row.update(
        v3_unopened=False,
        manual_end=True,
        tile_state=tile,
        summary_retryable=True,
        structured={'title': 'Title'},
        summary_covers_through=NOW,
    )
    monkeypatch.setattr(routes.transcribing_hold, 'read_admissions', lambda *a: {})
    headers = {'X-App-Platform': platform}
    if intent:
        headers['X-Omi-Recording-Detail'] = intent
    request = SimpleNamespace(headers=headers, query_params={'status_poll': '1' if poll else '0'})
    tasks = routes.BackgroundTasks()
    response = routes.get_conversation_by_id('c', source=None, uid='u', request=request, background_tasks=tasks)
    assert response['tile_state'] == ('writing' if invite else tile)
    assert row['tile_state'] == tile and not tasks.tasks and 'v3_process_attempts' not in row
    prepare.assert_not_called()


@pytest.mark.parametrize(
    'field',
    [
        'discarded',
        'home_hidden',
        'deleted',
        'is_locked',
        'recording',
        'v3_process_pending',
        'backfilled',
        'v3_unopened',
        'v3_backfill_process_pending',
        'user_overview',
    ],
)
def test_detail_does_not_offer_repair_for_ineligible_rows(field):
    row = candidate(status='completed', tile_state='done', manual_end=True, v3_process_pending=False)
    row[field] = True
    assert not routes.v3_summary.detail_needs_summary('u', row)


def test_detail_does_not_restart_exhausted_or_already_fresh_notes(monkeypatch):
    from database import summary_attempts

    row = candidate(
        status='completed',
        tile_state='done',
        manual_end=True,
        v3_process_pending=False,
        structured={'overview': 'Earlier'},
        summary_covers_through=NOW,
    )
    assert not routes.v3_summary.detail_needs_summary('u', row)
    row['summary_covers_through'] -= timedelta(minutes=8)
    assert routes.v3_summary.detail_needs_summary('u', row)
    row.update(summary_attempts.charge(summary_attempts.fingerprint(row), 1))
    for held in (False, True):
        monkeypatch.setattr(leases, 'held', lambda *a: held)
        assert routes.v3_summary.detail_needs_summary('u', row) is held
