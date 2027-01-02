"""HTTP list reads over synthetic source documents, including the historical-deletion path."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable

from database import _client, conversation_sources, generation_sources, rpc_deadline, transcript_multipart
from database.conversation_markers import ConversationMarkersUnavailable
from database.firestore_retry import FIRESTORE_NO_RETRY
from routers import action_items, memories, users
from tests.unit.test_external_list_nested_budget import Snapshot, Store
from utils.log_sanitizer import hash_log_identifier
from utils.memory import read_resilience
from utils.other import object_lake
from utils.other.account_gate_app import register_account_gate_handlers
from utils.other.list_budget import ListReadBudget

AT = datetime(2026, 10, 18, tzinfo=timezone.utc)
TASKS = '/v1/action-items?limit=100&completed=false'
IDS = '/v1/action-items/ids?completed=false'
SUMMARIES = '/v1/users/daily-summaries?limit=30&offset=0'
MEMORIES = '/v3/memories?limit='
CID = '01234567-0000-4000-8000-0123456789ab'


def diagnostics(caplog):
    return [r.getMessage() for r in caplog.records if r.name == 'database.memory_source_diagnostics']


class SourceStore(Store):
    def __init__(self):
        super().__init__({'users/owner/deleted_conversations/c000': {}})
        self.batches = []
        self.transcript_reads = []
        self.failure = 'slow'

    def get_all(self, refs, **kwargs):
        if '/conversations/' not in refs[0].path or kwargs.get('field_paths') == ['id']:
            return super().get_all(refs, **kwargs)
        fields = kwargs['field_paths']
        self.batches.append([ref.path for ref in refs])
        if 'transcript_segments' in fields:
            self.transcript_reads.extend(self.batches[-1])
        assert kwargs['retry'] is FIRESTORE_NO_RETRY
        assert 0 < kwargs['timeout'] <= 2
        remaining = rpc_deadline.remaining()
        assert remaining is not None and 0 < remaining <= 24
        assert transcript_multipart.current_read_deadline() is not None
        if self.failure == 'slow' and len(self.batches) == 1:
            raise DeadlineExceeded('slow source batch')
        if self.failure == 'missing' or (self.failure == 'once' and len(self.batches) == 1):
            return []
        return [
            Snapshot(ref.path, {k: row[k] for k in fields if k in row} if (row := self.rows.get(ref.path)) else None)
            for ref in reversed(refs)
        ]


@pytest.fixture
def store(monkeypatch):
    db = SourceStore()
    monkeypatch.setattr(read_resilience, '_retry_allowance', read_resilience.RetryAllowance())
    monkeypatch.setattr(_client, '_firestore_client', db)
    monkeypatch.setenv('MEMORY_V3_CURSOR_SECRET', 'synthetic')
    monkeypatch.setattr(action_items, 'list_cache_ttl_seconds', lambda *args: 0)
    monkeypatch.setattr(action_items, 'lever_enabled', lambda *args: False)
    monkeypatch.setattr(users, 'refresh_recap_learning_refs', lambda uid, rows: rows)
    for i in range(500):
        cid = f'c{i:03}'
        at = AT - timedelta(seconds=i)
        common = dict(id=cid, conversation_id=cid, created_at=at, updated_at=at)
        db.rows[f'users/owner/memories/{cid}'] = dict(
            common, content='Synthetic fact', category='work', data_protection_level='standard', reviewed=False
        )
        if i < 100:
            db.rows[f'users/owner/action_items/{cid}'] = dict(common, completed=False, description='Task')
        if i < 34:
            refs = [{'id': cid}, *[{'id': f'c{j:03}'} for j in range(100 + 10 * i, 110 + 10 * i)]]
            db.rows[f'users/owner/daily_summaries/{cid}'] = dict(
                id=cid, date=(AT - timedelta(days=i)).date().isoformat(), conversation_refs=refs
            )
        if i != 4:  # An explicit absent snapshot still permits the released legacy record.
            db.rows[f'users/owner/conversations/{cid}'] = dict(id=cid, transcript_segments=[])
        if i >= 5:
            # Clocked conversations and the current negative sync hint can be
            # verified from a projection. Keep the legacy rows above unclocked.
            db.rows[f'users/owner/conversations/{cid}'].update(
                started_at=at,
                finished_at=at + timedelta(seconds=1),
                has_sync_speech=False,
                sync_content_revision=1,
                has_sync_speech_revision=1,
            )
    db.rows['users/owner/conversations/c001']['v3_text_erased'] = AT
    db.rows['users/owner/conversations/c002']['transcript_segments'] = b'broken'
    db.rows['users/owner/conversations/c003']['pre_pairing_quarantined'] = True
    return db


@pytest.fixture(scope='module')
def api():
    app = FastAPI()
    register_account_gate_handlers(app)
    for module in (action_items, users, memories):
        app.include_router(module.router)
    for route in app.routes:
        for dep in getattr(getattr(route, 'dependant', None), 'dependencies', []):
            if dep.name == 'uid':
                app.dependency_overrides[dep.call] = lambda: 'owner'
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize(
    'path,count',
    [(IDS, 100), (TASKS, 100), (SUMMARIES, 34), (MEMORIES + '8', 8), (MEMORIES + '200', 200), (MEMORIES + '5000', 500)],
)
def test_owner_pages_retry_a_slow_batch_and_only_serve_verified_rows(store, api, path, count, caplog):
    response = api.get(path)
    assert response.status_code == 200, response.text[:200]
    assert 'X-Omi-List-Truncated' not in response.headers
    body = response.json()
    if path == IDS:
        keys = body['ids']
    elif path == TASKS:
        keys = [row['id'] for row in body['action_items']]
    elif path == SUMMARIES:
        keys = [row['id'] for row in body['summaries']]
    else:
        keys = [row['id'] for row in body]
    assert sorted(keys) == [f'c{i:03}' for i in range(4, count)]
    if path == IDS:
        assert list(map(len, store.batches)) == [99, 50, 49]
        assert store.batches[0] == store.batches[1] + store.batches[2]
    else:
        assert store.batches[0] == store.batches[1]
        assert max(map(len, store.batches)) <= 50
    assert len(store.batches) <= 11
    assert not diagnostics(caplog)


def test_task_id_census_withholds_clocked_source_with_bad_inline_speech(store, api):
    store.failure = None
    store.rows['users/owner/conversations/c099'].update(
        transcript_segments=b'broken', transcript_segments_compressed=True
    )
    response = api.get(IDS)
    assert response.status_code == 200
    assert response.json()['ids'] == [f'c{i:03}' for i in range(4, 99)]


def test_task_id_census_refuses_missing_clocked_transcript_object(store, api, monkeypatch, caplog):
    store.failure = None
    monkeypatch.setenv('OBJECT_LAKE_READ_ENABLED', 'true')
    monkeypatch.setenv('BUCKET_OBJECT_LAKE', 'test-transcripts')
    digest = 'a' * 64
    pointer = object_lake.LakeObjectRef(
        'test-transcripts', f'v1/spaces/owner/transcript/c099/{digest}', digest, 512, 'transcript', 1
    )
    store.rows['users/owner/conversations/c099']['transcript_segments'] = pointer.to_pointer_dict()
    fetch = Mock(side_effect=object_lake.LakeObjectAbsent('private provider message'))
    monkeypatch.setattr(object_lake, 'get_space_object', fetch)
    response = api.get(IDS)
    assert response.status_code == 503
    assert 'ids' not in response.json()
    fetch.assert_called_once_with(pointer)
    assert 'reason=TranscriptBlobAbsent' in caplog.text
    assert 'private provider message' not in caplog.text and 'c099' not in caplog.text


def test_task_id_census_logs_when_marker_spends_last_document(store, api, monkeypatch, caplog):
    store.rows = {
        'users/owner/action_items/one': dict(completed=False, conversation_id='c005'),
        'users/owner/conversations/c005': dict(id='c005', transcript_segments=[]),
    }
    budget = ListReadBudget.for_request(None, route='action-item-ids', max_documents=2, clock=lambda: 0)
    monkeypatch.setattr(ListReadBudget, 'for_request', lambda *args, **kwargs: budget)
    response = api.get(IDS)
    assert response.status_code == 503
    assert not store.batches
    assert (
        caplog.messages.count(
            'action item ID verification failed phase=markers sources=1 documents=2 elapsed=0.00 reason=documents'
        )
        == 1
    )


def test_task_id_census_keeps_slow_transcripts_inside_the_deadline(store, api, monkeypatch):
    # One marker rules out the account shortcut. Twenty full 50-card reads at
    # 1.25s each would exceed 24s even though each is below the RPC timeout.
    for i in range(100, 1000):
        key = f'c{i:03}'
        store.rows[f'users/owner/action_items/{key}'] = dict(id=key, conversation_id=key, completed=False)
        if i >= 500:
            store.rows[f'users/owner/conversations/{key}'] = dict(store.rows['users/owner/conversations/c005'], id=key)
    store.rows['users/owner/conversations/c999']['v3_text_erased'] = AT
    store.failure = None
    now = 0.0
    budget = ListReadBudget.for_request(None, route='action-item-ids', seconds=24, clock=lambda: now)
    monkeypatch.setattr(ListReadBudget, 'for_request', lambda *args, **kwargs: budget)
    original = store.get_all

    def read(refs, **kwargs):
        nonlocal now
        now += 1.25 if 'transcript_segments' in kwargs['field_paths'] else 0.04
        return original(refs, **kwargs)

    monkeypatch.setattr(store, 'get_all', read)
    response = api.get(IDS)
    assert response.status_code == 200
    assert response.json()['ids'] == [f'c{i:03}' for i in range(4, 999)]
    assert sorted(store.transcript_reads) == [f'users/owner/conversations/c{i:03}' for i in range(1, 1000)]
    assert list(map(len, store.batches)) == [100] * 9 + [99]
    assert budget.elapsed_seconds == 12.5
    assert not budget.truncated


@pytest.mark.parametrize('overflow', [False, True])
def test_task_id_marker_probe_keeps_merge_evidence_and_checks_overflow(store, api, overflow):
    if overflow:
        store.rows = {**{f'users/owner/deleted_conversations/old{i}': {} for i in range(4)}, **store.rows}
    # A retained merge can authorize a secondary reference, never a deleted primary.
    store.rows['users/owner/deleted_conversations/c000'] = {'kept_by_merge': True}
    store.rows['users/owner/action_items/merged'] = dict(completed=False, source_conversation_id='c000')
    response = api.get(IDS)
    assert response.status_code == 200
    assert response.json()['ids'] == [f'c{i:03}' for i in range(4, 100)] + ['merged']
    markers = [limit for path, _, limit, _ in store.windows if path.endswith('/deleted_conversations')]
    assert markers[:2] == [1, 4]
    assert len(markers) == (6 if overflow else 2)


def test_cached_tasks_recheck_live_sources(store, api, monkeypatch):
    store.failure = 'once'
    rows = [dict(id=f'c{i:03}', conversation_id=f'c{i:03}', description='Task') for i in range(100)]
    entry = {'body': {'action_items': rows, 'truncated': False, 'has_more': False}, 'etag': '"stale"'}
    monkeypatch.setattr(action_items, 'list_cache_ttl_seconds', lambda: 30)
    monkeypatch.setattr(action_items, 'get_action_items_list_version', lambda uid: 'v1')
    monkeypatch.setattr(action_items, 'read_cached_list', lambda key: entry)
    monkeypatch.setattr(action_items.action_items_db, 'get_action_items', Mock(side_effect=AssertionError))
    response = api.get(TASKS, headers={'If-None-Match': '"stale"'})
    assert response.status_code == 200
    assert [row['id'] for row in response.json()['action_items']] == [f'c{i:03}' for i in range(4, 100)]


def test_recap_page_retries_only_affected_sources_before_refilling(store, api, monkeypatch):
    # The first 30 recaps name 330 IDs. With only one lock, recheck that ID
    # and the replacement recap, even after an incomplete first source read.
    del store.rows['users/owner/deleted_conversations/c000']
    store.rows['users/owner/conversations/c000']['is_locked'] = True
    store.rows['users/owner/conversations/c001'].pop('v3_text_erased')
    store.rows['users/owner/conversations/c002']['transcript_segments'] = []
    store.rows['users/owner/conversations/c003'].pop('pre_pairing_quarantined')
    store.failure = 'once'
    probe = Mock(return_value={'c000'})
    monkeypatch.setattr(generation_sources, 'sparse_sources', probe)
    budget = ListReadBudget.for_request(None, route='daily_summaries', max_documents=64)
    monkeypatch.setattr(ListReadBudget, 'for_request', lambda *args, **kwargs: budget)
    response = api.get(SUMMARIES)
    assert response.status_code == 200
    assert [s['id'] for s in response.json()['summaries']] == [f'c{i:03}' for i in range(1, 31)]
    probe.assert_called_once()
    assert store.batches[:2] == [['users/owner/conversations/c000']] * 2
    assert list(map(len, store.batches)) == [1, 1, 11]


@pytest.mark.parametrize('overflow', [False, True])
def test_recap_marker_window_must_be_complete(store, api, overflow):
    # A saturated probe can miss the actual deletion and must fall through to ID queries.
    if overflow:
        store.rows = {**{f'users/owner/deleted_conversations/old{i}': {} for i in range(11)}, **store.rows}
    response = api.get(SUMMARIES)
    assert response.status_code == 200
    assert [row['id'] for row in response.json()['summaries']] == [f'c{i:03}' for i in range(4, 34)]
    marker_reads = [limit for path, _, limit, _ in store.windows if path.endswith('/deleted_conversations')]
    assert marker_reads[:2] == [1, 11]
    assert sorted(store.transcript_reads) == [f'users/owner/conversations/c{i:03}' for i in (1, 2, 3)]
    if overflow:
        assert len(marker_reads) >= 2 + 11  # All 11 groups of 30 IDs must be checked.
    else:
        assert marker_reads == [1, 11, 1, 2]  # One probe and one complete window per page and refill.


@pytest.mark.parametrize('path', [IDS, TASKS, SUMMARIES, MEMORIES + '8'])
def test_persistently_incomplete_batch_cannot_authorize_a_page(store, api, path):
    store.failure = 'missing'
    response = api.get(path)
    assert response.status_code == 503
    assert len(store.batches) == 2


def test_retry_charged_and_bounded_by_the_same_clock(store, monkeypatch, caplog):
    now = 0
    budget = ListReadBudget.for_request(None, route='action-item-ids', seconds=2.5, clock=lambda: now)
    timeouts = []

    def slow(refs, *, timeout, **kwargs):
        nonlocal now
        timeouts.append(timeout)
        now += timeout
        raise DeadlineExceeded('slow')

    # A prior request may have bound the shared SDK client to the RPC deadline.
    monkeypatch.setattr(rpc_deadline, 'now', lambda: now)
    monkeypatch.setattr(transcript_multipart, 'monotonic', lambda: now)
    store._firestore_api = SimpleNamespace(batch_get_documents=slow)
    rpc_deadline.bind_firestore_client(store)
    monkeypatch.setattr(store, 'get_all', store._firestore_api.batch_get_documents)
    with pytest.raises(ConversationMarkersUnavailable):
        conversation_sources.withheld_sources('owner', {f'c{i:03}' for i in range(100)}, client=store, budget=budget)
    assert timeouts == [2, 0.5]
    assert budget.docs_scanned == 150  # First 100, then time ran out on the first half of the retry.
    assert 'action item ID verification failed phase=transcripts sources=100 documents=150 elapsed=2.50' in caplog.text


@pytest.mark.parametrize('path', [MEMORIES + '8', MEMORIES + '5000', SUMMARIES, IDS])
def test_unreadable_source_cannot_replace_cached_records_or_reconcile_ids(store, api, path, caplog):
    store.failure = None
    store.rows['users/owner/conversations/c005'].update(
        _recovery_transcript_decoded=False, claims=[{'conversation_id': 'c006'}]
    )
    response = api.get(path)
    assert response.status_code == 503
    assert 'X-Omi-List-Truncated' not in response.headers
    assert 'c005' not in response.text
    assert 'conversation source verification reason=unreadable count=1' in caplog.messages
    if path == IDS:
        assert 'action item ID verification failed phase=transcripts sources=99' in caplog.text
        assert 'c005' not in caplog.text
    assert bool(diagnostics(caplog)) == path.startswith(MEMORIES)


@pytest.mark.parametrize('cid', [CID, 'legacy-key@example.invalid\nforged=1'])
def test_unreadable_redirect_target_on_plain_memory_page(store, api, caplog, cid):
    store.failure = None
    store.rows['users/owner/conversations/c005']['sync_merged_into'] = cid
    store.rows[f'users/owner/conversations/{cid}'] = dict(
        id=cid, _recovery_transcript_decoded=False, structured={'title': 'private title'}
    )
    response = api.get(MEMORIES + '8')
    assert response.status_code == 503
    assert cid not in response.text
    identifier = f'conversation_id={CID}' if cid == CID else f'conversation_id_hash={hash_log_identifier(cid)}'
    assert diagnostics(caplog) == [f'memory source verification failure=undecodable_transcript {identifier}']


@pytest.mark.parametrize('limit', [8, 5000])
def test_invalid_memory_reference_is_distinct_from_an_unavailable_marker(store, api, caplog, limit):
    invalid = 'private/path'
    store.rows['users/owner/memories/c005']['conversation_id'] = invalid
    response = api.get(MEMORIES + str(limit))
    assert response.status_code == 503
    assert not store.batches
    assert invalid not in response.text and invalid not in caplog.text
    assert 'conversation check unavailable: GET /v3/memories InvalidConversationReference' in caplog.messages
    assert diagnostics(caplog) == [
        'memory source verification failure=read_unavailable conversation_id=unknown '
        'exception_class=InvalidConversationReference'
    ]


@pytest.mark.parametrize('expected', ['MarkerReadUnavailable', 'ServiceUnavailable'])
def test_unavailable_marker_reports_typed_cause_without_provider_text(store, api, caplog, monkeypatch, expected):
    real = store.get_all

    def fail(refs, **kwargs):
        if '/deleted_conversations/' not in refs[0].path:
            return real(refs, **kwargs)
        if expected == 'ServiceUnavailable':
            raise ServiceUnavailable('private provider message')
        return [Snapshot(refs[0].path, None)] * 2  # Duplicate markers cannot prove absence.

    monkeypatch.setattr(store, 'get_all', fail)
    response = api.get(MEMORIES + '8')
    assert response.status_code == 503
    # A transient store error can cause a second whole-page attempt.
    assert set(diagnostics(caplog)) == {
        f'memory source verification failure=read_unavailable conversation_id=unknown exception_class={expected}'
    }


@pytest.mark.parametrize('failure', ['short_read', 'marker', 'timeout'])
def test_terminal_source_read_failure_has_no_payload_or_guessed_id(store, monkeypatch, caplog, failure):
    real = store.get_all

    def fail(refs, **kwargs):
        if ('/deleted_conversations/' in refs[0].path) != (failure == 'marker'):
            return real(refs, **kwargs)
        if failure == 'timeout':
            raise DeadlineExceeded('private provider message')
        return [Snapshot(ref.path, None) for ref in refs if not ref.path.endswith(CID)]

    monkeypatch.setattr(store, 'get_all', fail)
    budget = ListReadBudget.for_request(None, route='memories')
    with pytest.raises(ConversationMarkersUnavailable):
        conversation_sources.visible_records(
            'owner', [{'conversation_id': CID}, {'conversation_id': 'second'}], client=store, budget=budget
        )
    expected = 'timeout conversation_id=unknown' if failure == 'timeout' else f'short_read conversation_id={CID}'
    assert diagnostics(caplog) == [f'memory source verification failure={expected}']


def test_task_list_withholds_unreadable_sources_and_their_redirects(store, api):
    store.failure = None
    store.rows['users/owner/conversations/c005']['sync_merged_into'] = 'c006'
    store.rows['users/owner/conversations/c006']['_recovery_transcript_decoded'] = False
    response = api.get(TASKS)
    assert response.status_code == 200
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    body = response.json()
    assert body['truncated'] and body['has_more']
    assert {row['id'] for row in body['action_items']} == {f'c{i:03}' for i in range(4, 100) if i not in (5, 6)}


def test_recap_never_reports_a_partial_source_check_as_a_complete_page(store, api, monkeypatch):
    # One recap and one marker read use the entire allowance before the source can be checked.
    store.rows = {
        'users/owner/daily_summaries/one': dict(id='one', date='2026-10-18', conversation_refs=[{'id': 'c005'}]),
        'users/owner/conversations/c005': dict(id='c005', transcript_segments=[]),
    }
    budget = ListReadBudget.for_request(None, route='daily_summaries', max_documents=2)
    monkeypatch.setattr(ListReadBudget, 'for_request', lambda *args, **kwargs: budget)
    response = api.get(SUMMARIES)
    assert budget.docs_scanned == 2
    assert not store.batches
    assert response.status_code == 503


def test_memory_marker_using_last_document_cannot_authorize_a_short_page(store, caplog):
    budget = ListReadBudget.for_request(None, route='memories', max_documents=1)
    with pytest.raises(ConversationMarkersUnavailable):
        conversation_sources.visible_records('owner', [{'conversation_id': 'c005'}, {}], client=store, budget=budget)
    assert budget.docs_scanned == 1
    assert not store.batches
    assert diagnostics(caplog) == ['memory source verification failure=budget_exhausted conversation_id=unknown']


def test_recap_refuses_a_scan_that_stops_without_raising(store, api, monkeypatch):
    budget = ListReadBudget.for_request(None, route='daily_summaries')
    budget.enable_scan_cap(1)
    store.rows['users/owner/daily_summaries/c000']['conversation_refs'] = []
    monkeypatch.setattr(ListReadBudget, 'for_request', lambda *args, **kwargs: budget)
    response = api.get(SUMMARIES)
    assert budget.truncated
    assert response.status_code == 503
