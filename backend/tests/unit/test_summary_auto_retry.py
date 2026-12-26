"""Automatic summary retry (SCA-6950): arming, the fenced claim, caps and one bounded pass."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from google.cloud.firestore_v1.transforms import DELETE_FIELD

from database import processing_attention as store
from database import summary_auto_retry as queue
from database import summary_auto_retry_arm as arm
from database.guarded_scan import LEGACY_ENV, GuardedScan
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.conversations import summary_auto_retry as sweep
from utils.llm import usage_tracker

UID = 'owner'
NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
FAILED_AT = NOW - timedelta(hours=1)
CONV_PATH = ('users', UID, 'conversations', 'c1')
QUEUE_PATH = ('users', UID, 'summary_auto_retry', 'c1')
OWNER_PATH = ('users', UID, 'summary_auto_retry', '_budget')
GLOBAL_PATH = ('summary_auto_retry_budget', '2026-12-05')
ROW = {
    'status': 'completed',
    'finalization_revision': 3,
    'summary_retryable': True,
    'started_at': NOW,
    'finished_at': NOW,
    'structured': {'title': 'Minimum title', 'overview': ''},
}
PRODUCT = {**ROW, 'id': 'c1', 'transcript_segments': [{'text': 'hello there', 'start': 0.0, 'end': 1.0}]}


@pytest.fixture(autouse=True)
def fresh_scan(monkeypatch):
    # The claim scan keeps a process-local resume cursor; each test starts at the head.
    monkeypatch.delenv(LEGACY_ENV, raising=False)
    sweep.CLAIM_SCAN.reset()
    yield
    sweep.CLAIM_SCAN.reset()


def queue_snapshot(cid, *, uid=UID, due=NOW):
    path = f'users/{uid}/{arm.QUEUE}/{cid}'
    reference = SimpleNamespace(path=path, parent=SimpleNamespace(parent=SimpleNamespace(id=uid)))
    return SimpleNamespace(id=cid, reference=reference, to_dict=lambda: {arm.DUE: due})


@pytest.fixture
def database(monkeypatch):
    client = StrictFirestore({CONV_PATH: dict(ROW)})
    monkeypatch.setattr(store, 'db', client)
    monkeypatch.setattr(store, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(queue, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(store.firestore, 'transactional', lambda fn: fn)

    def run(client, fn, *args, **kwargs):
        with client.lock:
            return fn(client.transaction(), *args, **kwargs)

    monkeypatch.setattr(store, 'run_transactional', run)
    for name in (
        arm.SUMMARY_AUTO_RETRY_ENABLED_ENV,
        arm.SUMMARY_AUTO_RETRY_SETTLE_SECONDS_ENV,
        queue.SUMMARY_AUTO_RETRY_OWNER_DAILY_CAP_ENV,
        queue.SUMMARY_AUTO_RETRY_GLOBAL_DAILY_CAP_ENV,
    ):
        monkeypatch.delenv(name, raising=False)
    return client


def cleared(document):
    """The strict fixture stores the DELETE_FIELD sentinel instead of removing the field."""
    return document.get('due_at', DELETE_FIELD) is DELETE_FIELD


def dead_letter(database, *, retryable=True, failure_code='processing_failed', now=FAILED_AT):
    row = database.rows[CONV_PATH]
    user_ref = database.collection('users').document(UID)
    ref = SimpleNamespace(id='c1', parent=SimpleNamespace(parent=user_ref))
    updates = {'summary_retryable': retryable}
    store.create_in_transaction(database.transaction(), UID, ref, row, updates, failure_code, now)
    return store.item_id('c1', row)


def claim(database, product=PRODUCT, *, now=NOW, reason=None):
    generation = store.generation(product)
    key = sweep.attempt_key(product)
    return queue.claim(UID, 'c1', generation, key, reason, now=now, firestore_client=database)


def test_dead_letter_arms_the_queue_in_the_same_transaction(database):
    item_id = dead_letter(database)
    armed = database.rows[QUEUE_PATH]
    assert armed['due_at'] == FAILED_AT + timedelta(minutes=30)
    assert armed['source'] == arm.SOURCE_DEAD_LETTER
    assert armed['attention_item_id'] == item_id
    assert database.rows[('users', UID, 'processing_attention_items', item_id)]['retryable'] is True


@pytest.mark.parametrize(
    'retryable,failure_code', [(False, 'processing_failed'), (True, 'recovery_structure_unavailable')]
)
def test_terminal_or_unretryable_dead_letters_are_not_armed(database, retryable, failure_code):
    dead_letter(database, retryable=retryable, failure_code=failure_code)
    assert QUEUE_PATH not in database.rows


def test_kill_switch_stops_arming_and_the_sweep(database, monkeypatch):
    monkeypatch.setenv(arm.SUMMARY_AUTO_RETRY_ENABLED_ENV, 'false')
    dead_letter(database)
    assert QUEUE_PATH not in database.rows
    assert not arm.arm_after_commit(UID, {'id': 'c1', 'summary_retryable': True})
    assert asyncio.run(sweep.run_pass(lambda *a, **k: None, now=NOW)) == {'disabled': 1}


def test_claim_reserves_budgets_marks_the_input_and_clears_the_due_clock(database):
    item_id = dead_letter(database)
    outcome, operation, claimed_item = claim(database)
    assert outcome == 'claimed' and claimed_item == item_id
    assert operation['state'] == 'in_progress' and operation['generation'] == store.generation(ROW)
    armed = database.rows[QUEUE_PATH]
    assert cleared(armed)
    assert armed['attempted_key'] == sweep.attempt_key(PRODUCT)
    assert database.rows[OWNER_PATH]['count'] == 1 and database.rows[GLOBAL_PATH]['count'] == 1
    item = database.rows[('users', UID, 'processing_attention_items', item_id)]
    assert item['retry'] == {'state': 'in_progress', 'operation_id': operation['operation_id']}
    # The user's Retry joins the automatic attempt instead of paying twice.
    joined, owned = store.claim(UID, 'c1', item_id)
    assert not owned and joined['operation_id'] == operation['operation_id']
    # Cleared, so the next pass cannot select or claim it again.
    assert claim(database)[0] == 'skipped_not_due'


def test_one_automatic_attempt_per_input(database):
    dead_letter(database)
    outcome, operation, item_id = claim(database)
    store.finish(UID, operation, 'failed', item_id)
    # The failed automatic retry re-arms (like any failure); the marker refuses a second attempt.
    arm.arm_after_commit(UID, {**ROW, 'id': 'c1'}, firestore_client=_merge_client(database))
    database.rows[QUEUE_PATH]['due_at'] = NOW - timedelta(minutes=1)
    assert claim(database)[0] == 'skipped_already_attempted'
    assert cleared(database.rows[QUEUE_PATH])
    # New content is a new input and earns one new attempt.
    database.rows[QUEUE_PATH]['due_at'] = NOW - timedelta(minutes=1)
    changed = {**PRODUCT, 'transcript_segments': [{'text': 'new words', 'start': 0.0, 'end': 1.0}]}
    assert claim(database, changed)[0] == 'claimed'


def _merge_client(database):
    """Route the non-transactional merge write through the strict fixture's merge model."""

    class Ref:
        def __init__(self, ref):
            self.ref = ref

        def collection(self, name):
            return Collection(self.ref.collection(name))

        def set(self, data, merge=False):
            database.transaction().set(self.ref, data, merge=merge)

    class Collection:
        def __init__(self, collection):
            self.collection_ref = collection

        def document(self, name):
            return Ref(self.collection_ref.document(name))

    return SimpleNamespace(collection=lambda name: Collection(database.collection(name)))


def test_owner_cap_defers_to_the_next_day_and_global_cap_stops_the_pass(database, monkeypatch):
    dead_letter(database)
    database.rows[OWNER_PATH] = {'day': '2026-12-05', 'count': 10}
    assert claim(database)[0] == 'capped_owner'
    assert database.rows[QUEUE_PATH]['due_at'] == datetime(2026, 12, 6, tzinfo=timezone.utc)
    database.rows[QUEUE_PATH]['due_at'] = NOW
    database.rows[OWNER_PATH] = {'day': '2026-12-04', 'count': 10}  # Yesterday's count does not carry over.
    database.rows[GLOBAL_PATH] = {'day': '2026-12-05', 'count': 500}
    assert claim(database)[0] == 'capped_global'
    assert database.rows[QUEUE_PATH]['due_at'] == NOW  # Still due; nothing was written.
    monkeypatch.setenv(queue.SUMMARY_AUTO_RETRY_GLOBAL_DAILY_CAP_ENV, '501')
    assert claim(database)[0] == 'claimed'


def test_a_live_user_retry_defers_the_automatic_attempt(database):
    item_id = dead_letter(database)
    store.claim(UID, 'c1', item_id)
    assert claim(database)[0] == 'deferred_busy'
    assert database.rows[QUEUE_PATH]['due_at'] == NOW + timedelta(minutes=30)
    assert OWNER_PATH not in database.rows  # No budget spent without an owned claim.


@pytest.mark.parametrize(
    'patch,outcome',
    [
        ({'structured': {'overview': 'A summary'}}, 'skipped_resolved'),
        ({'summary_retryable': False}, 'skipped_not_retryable'),
        ({'v3_process_failure_reason': 'transcription'}, 'skipped_terminal'),
        ({'discarded': True}, 'skipped_not_owned'),
        ({'deleted': True}, 'skipped_missing'),
        ({'finalization_engine': 'go', 'finalization_owner_epoch': 2}, 'skipped_not_owned'),
    ],
)
def test_stored_row_refusals_clear_the_due_clock(database, patch, outcome):
    dead_letter(database)
    database.rows[CONV_PATH].update(patch)
    assert claim(database)[0] == outcome
    if outcome in queue.FORGET_OUTCOMES:
        assert QUEUE_PATH not in database.rows  # Nothing left to retry: the queue document goes.
    else:
        assert cleared(database.rows[QUEUE_PATH])
    assert GLOBAL_PATH not in database.rows


def test_byok_and_deleting_accounts_are_skipped(database):
    dead_letter(database)
    database.rows[('users', UID)] = {'byok': {'active': True}}
    assert claim(database)[0] == 'skipped_byok'
    assert cleared(database.rows[QUEUE_PATH])
    database.rows[QUEUE_PATH]['due_at'] = NOW
    assert claim(database, reason='skipped_account')[0] == 'skipped_account'
    assert QUEUE_PATH not in database.rows


def test_aged_arms_and_product_refusals_are_skipped(database):
    dead_letter(database, now=NOW - timedelta(days=8))
    database.rows[QUEUE_PATH]['due_at'] = NOW
    assert claim(database)[0] == 'skipped_aged'
    database.rows[QUEUE_PATH].update(due_at=NOW, armed_at=NOW)
    assert claim(database, reason='skipped_transcription_pending')[0] == 'skipped_transcription_pending'


def test_v3_failure_without_attention_item_claims_and_restarts_a_stale_success(database):
    arm.arm_after_commit(
        UID, {**ROW, 'id': 'c1', 'v3_process_failure_reason': 'outline'}, firestore_client=_merge_client(database)
    )
    database.rows[QUEUE_PATH]['due_at'] = NOW
    # A past successful reprocess on the same generation is history once the row failed again.
    operation, owned = store.claim(UID, 'c1')
    store.finish(UID, operation, 'succeeded')
    outcome, operation, item_id = claim(database)
    assert outcome == 'claimed' and item_id is None and operation['attempt'] == 2


@pytest.mark.parametrize(
    'row,armable',
    [
        ({'summary_retryable': True, 'v3_process_failure_reason': 'outline'}, True),
        ({'summary_retryable': True, 'v3_process_failure_reason': 'attempts_exhausted'}, True),
        ({'summary_retryable': True, 'v3_process_failure_reason': 'transcription'}, False),
        ({'summary_retryable': False, 'v3_process_failure_reason': 'processing'}, False),
        ({'summary_retryable': True, 'backfilled': True}, False),
        ({'summary_retryable': True, 'processing_tier': 'historical'}, False),
    ],
)
def test_v3_armable(row, armable):
    assert arm.v3_armable(row, row) is armable


def test_arm_after_commit_is_fail_open():
    class Broken:
        def collection(self, name):
            raise RuntimeError('firestore down')

    assert arm.arm_after_commit(UID, {'id': 'c1', 'summary_retryable': True}, firestore_client=Broken()) is False


@pytest.mark.parametrize(
    'patch,reason',
    [
        ({'discarded': True}, 'skipped_not_owned'),
        ({'processing_tier': 'historical'}, 'skipped_historical'),
        ({'transcript_segments': []}, 'skipped_no_speech'),
        ({'deleted': True}, 'skipped_missing'),
        ({'client_processing': True}, 'skipped_not_owned'),
        ({'data_protection_level': 'e2ee'}, 'skipped_privacy'),
    ],
)
def test_product_refusals(patch, reason):
    assert sweep.product_skip_reason({**PRODUCT, **patch}) == reason
    assert sweep.product_skip_reason(PRODUCT) is None


def test_one_pass_runs_claimed_retries_first_party_and_meters_tokens(database, monkeypatch):
    now = datetime.now(timezone.utc)  # The pass claims on the wall clock.
    dead_letter(database, now=now - timedelta(hours=1))
    database.rows[QUEUE_PATH]['due_at'] = now - timedelta(minutes=1)
    snapshot = queue_snapshot('c1', due=now - timedelta(minutes=1))
    monkeypatch.setattr(queue, 'due_page', lambda now, limit, after=None: [snapshot])
    monkeypatch.setattr(sweep, 'read_product', lambda reader, uid, cid: dict(PRODUCT))
    monkeypatch.setattr(sweep, 'account_deletion_blocks_user_work', lambda uid, fresh: False)
    calls = []

    def runner(uid, item_id, operation, tasks, *, first_party_only, automatic):
        calls.append((uid, item_id, first_party_only, automatic))
        usage_tracker._token_meter.get().append(('gpt-6-luna', 1000, 200))
        store.finish(uid, operation, 'succeeded', item_id)
        operation['state'] = 'succeeded'

    before = sweep.SUMMARY_AUTO_RETRY_LLM_TOKENS_TOTAL.labels(model='gpt-6-luna', kind='input')._value.get()
    summary = asyncio.run(sweep.run_pass(runner, now=now))
    assert summary['candidates'] == 1 and summary['claimed'] == 1 and summary['succeeded'] == 1
    assert calls == [(UID, store.item_id('c1', ROW), True, True)]
    after = sweep.SUMMARY_AUTO_RETRY_LLM_TOKENS_TOTAL.labels(model='gpt-6-luna', kind='input')._value.get()
    assert after - before == 1000
    assert QUEUE_PATH not in database.rows  # Succeeded and not re-armed: the queue document is dropped.


def test_deletion_between_summary_effects_stops_the_next_effect(database, monkeypatch):
    now = datetime.now(timezone.utc)
    dead_letter(database, now=now - timedelta(hours=1))
    database.rows[QUEUE_PATH]['due_at'] = now - timedelta(minutes=1)
    snapshot = queue_snapshot('c1', due=now - timedelta(minutes=1))
    monkeypatch.setattr(queue, 'due_page', lambda now, limit, after=None: [snapshot])
    monkeypatch.setattr(sweep, 'read_product', lambda reader, uid, cid: dict(PRODUCT))
    deleting = False
    checked = []

    def deletion(uid, *, fresh):
        checked.append((uid, fresh))
        return deleting

    async def first_effect():
        nonlocal deleting
        deleting = True

    async def second_effect():
        pytest.fail('ran an effect after deletion began')

    def runner(uid, item_id, operation, tasks, **kwargs):
        store.finish(uid, operation, 'succeeded', item_id)
        operation['state'] = 'succeeded'
        tasks.add_task(first_effect)
        tasks.add_task(second_effect)

    monkeypatch.setattr(sweep, 'account_deletion_blocks_user_work', deletion)
    result = asyncio.run(sweep.run_pass(runner, now=now))
    assert result['succeeded'] == 1
    assert checked == [(UID, True)] * 4
    assert deleting


def test_a_deletion_marker_after_the_claim_stops_the_paid_retry(database, monkeypatch):
    item_id = dead_letter(database)
    outcome, operation, claimed_item = claim(database)
    assert outcome == 'claimed'
    monkeypatch.setattr(sweep, 'account_deletion_blocks_user_work', lambda uid, fresh: True)
    runner_calls = []
    result, _tasks, meter = sweep._run_one(UID, claimed_item, operation, lambda *a, **k: runner_calls.append(a))
    assert result == 'skipped_account' and meter == [] and runner_calls == []
    item = database.rows[('users', UID, 'processing_attention_items', item_id)]
    assert item['retry']['state'] == 'failed'  # The claim is released, not left in progress.


def test_pass_stops_at_the_per_pass_cap_and_on_the_global_cap(monkeypatch):
    snapshots = [queue_snapshot(f'c{i}') for i in range(10)]
    monkeypatch.setattr(queue, 'due_page', lambda now, limit, after=None: snapshots)
    outcomes = iter(['claimed'] * 10)
    monkeypatch.setattr(sweep, '_claim_one', lambda uid, cid: (next(outcomes), {'operation_id': cid}, None))
    ran = []

    async def no_tasks():
        return None

    monkeypatch.setattr(sweep, '_run_one', lambda uid, item_id, op, runner: (ran.append(op) or 'failed', no_tasks, []))
    summary = asyncio.run(sweep.run_pass(lambda *a, **k: None, now=NOW))
    assert summary['claimed'] == sweep.PER_PASS and len(ran) == sweep.PER_PASS
    outcomes = iter(['claimed', 'capped_global', 'claimed'])
    monkeypatch.setattr(sweep, '_claim_one', lambda uid, cid: (next(outcomes), {'operation_id': cid}, None))
    ran.clear()
    summary = asyncio.run(sweep.run_pass(lambda *a, **k: None, now=NOW))
    assert summary['claimed'] == 1 and summary['capped_global'] == 1 and len(ran) == 1


def test_rows_that_raise_at_the_head_never_stop_the_rows_behind_them(monkeypatch):
    """SCA-7909: one bad row plus a full page of rows that stay due at the head; the row behind is claimed."""
    monkeypatch.setattr(sweep, 'CLAIM_SCAN', GuardedScan('summary_auto_retry', page_size=3, max_pages=4))
    head = queue_snapshot('a0', due=NOW - timedelta(hours=2))
    head.reference.parent = None  # A malformed path: the uid lookup itself raises.
    stuck = [queue_snapshot(f'b{i}', due=NOW - timedelta(hours=1)) for i in range(3)]  # A full page.
    behind = queue_snapshot('c0', due=NOW - timedelta(minutes=1))
    rows = [head, *stuck, behind]
    reads = []

    def due_page(now, limit, after=None):
        reads.append(after)
        keys = [sweep._scan_key(row) for row in rows]
        return [row for key, row in zip(keys, rows) if after is None or key > after][:limit]

    def claim_one(uid, cid):
        if cid.startswith('b'):
            raise ValueError('PRIVATE undecryptable conversation')
        return 'claimed', {'operation_id': cid}, None

    ran = []

    async def no_tasks():
        return None

    monkeypatch.setattr(queue, 'due_page', due_page)
    monkeypatch.setattr(sweep, '_claim_one', claim_one)
    monkeypatch.setattr(sweep, '_run_one', lambda uid, item_id, op, runner: (ran.append(op) or 'failed', no_tasks, []))
    summary = asyncio.run(sweep.run_pass(lambda *a, **k: None, now=NOW))
    assert summary['error'] == 4 and summary['claimed'] == 1 and summary['candidates'] == 5
    assert ran == [{'operation_id': 'c0'}] and len(reads) == 2

    # Kill switch: one page from the head, no cursor; the per-row guard stays.
    monkeypatch.setenv(LEGACY_ENV, 'summary_auto_retry')
    reads.clear()
    ran.clear()
    summary = asyncio.run(sweep.run_pass(lambda *a, **k: None, now=NOW))
    assert summary['error'] == 3 and 'claimed' not in summary and reads == [None] and ran == []


def test_meter_tokens_scopes_records():
    with usage_tracker.meter_tokens() as meter:
        usage_tracker._token_meter.get().append(('m', 1, 2))
    assert meter == [('m', 1, 2)]
    assert usage_tracker._token_meter.get() is None


@pytest.mark.parametrize(
    'outcomes, expected', [(['error'], 503), (['failed'], 503), (['failed', 'succeeded'], 200), ([], 200)]
)
def test_scheduler_reports_no_progress_and_counts_only_real_work(monkeypatch, outcomes, expected):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from prometheus_client import REGISTRY
    from routers import summary_auto_retry as route

    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.verify_cloud_tasks_oidc] = lambda: 0
    monkeypatch.setattr(queue, 'forget', lambda *a: None)
    rows = [queue_snapshot(cid) for cid in outcomes]
    monkeypatch.setattr(queue, 'due_page', lambda *a, **kw: rows)

    def claim(uid, cid):
        if cid == 'error':
            raise RuntimeError('unreadable claim')
        return 'claimed', {'state': cid, 'conversation_id': cid}, None

    monkeypatch.setattr(sweep, '_claim_one', claim)
    monkeypatch.setattr(sweep, 'account_deletion_blocks_user_work', lambda *a, **kw: False)
    monkeypatch.setattr(route, 'run_claimed_retry', lambda *a, **kw: None)

    def value(name):
        return REGISTRY.get_sample_value('omi_recovery_' + name, {'component': 'summary_auto_retry'}) or 0

    names = ['attempted_total', 'succeeded_total', 'failed_total']
    before = [value(name) for name in names]
    success = value('last_success_timestamp_seconds')
    result = TestClient(app).post('/v2/summary-auto-retry/sweep')
    assert result.status_code == expected
    assert result.json()['candidates'] == len(rows)
    assert [value(name) - old for name, old in zip(names, before)] == [
        len(rows),
        outcomes.count('succeeded'),
        outcomes.count('failed') + outcomes.count('error'),
    ]
    if 'succeeded' in outcomes:
        assert value('last_success_timestamp_seconds') > 0
    elif outcomes:
        assert value('last_success_timestamp_seconds') == success


def test_scheduler_reports_a_failed_scan_as_503(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import summary_auto_retry as route

    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.verify_cloud_tasks_oidc] = lambda: 0

    def unreadable(*a, **kw):
        from google.api_core.exceptions import ServiceUnavailable

        raise ServiceUnavailable('firestore unavailable')

    monkeypatch.setattr(queue, 'due_page', unreadable)
    result = TestClient(app).post('/v2/summary-auto-retry/sweep')
    assert result.status_code == 503
    assert result.json() == {'error': 1}


@pytest.mark.parametrize('new_words', [True, False])
def test_edit_during_automatic_notes_only_spends_again_for_new_words(database, monkeypatch, caplog, new_words):
    """Use real claims, v3 leases, save refusal and re-arming. The model is synthetic."""
    from copy import deepcopy

    from database import conversations as db
    from routers import conversations as routes, pending_work
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument
    from utils.agent_capabilities.transcripts import project
    from utils.conversations.v3 import processing, service

    now = NOW
    row = database.rows[CONV_PATH]
    row.update(
        id='c1',
        created_at=NOW,
        v3_derived=True,
        sync_content_revision=1,
        data_protection_level='standard',
        transcript_segments=[dict(id='one', text='Friday', start=0, end=6, is_user=False)],
        has_transcript_corrections=True,
        transcript_correction_overlay={
            'source': [
                dict(
                    kind='transcript',
                    segment_id='one',
                    segment_index=0,
                    start=0,
                    before='Friday',
                    after='Monday',
                    undone=False,
                )
            ]
        },
    )
    monkeypatch.setattr(db, 'db', database)
    monkeypatch.setattr(processing.leases, 'get_firestore_client', lambda: database)
    monkeypatch.setattr(processing.writers.store, 'get_firestore_client', lambda: database)
    monkeypatch.setattr(arm, 'datetime', SimpleNamespace(now=lambda tz: now))
    monkeypatch.setattr(
        StrictFirestoreDocument,
        'set',
        lambda ref, data, merge=False: database.transaction().set(ref, data, merge=merge),
        raising=False,
    )
    monkeypatch.setattr(sweep, 'account_deletion_blocks_user_work', lambda *a, **kw: False)
    monkeypatch.setattr(db, '_delete_conversation_search_index', lambda *a: pytest.fail('deleted live search entry'))
    monkeypatch.setattr(db, 'get_conversation', lambda uid, cid: project(uid, deepcopy(database.rows[CONV_PATH])))
    dead_letter(database, now=now - timedelta(hours=1))
    calls = []

    @service.recording_short_path
    def generate(uid, language, conversation, *, persistence_observer, reprocess_input, **kwargs):
        assert kwargs['automatic_retry'] and kwargs['first_party_only']
        calls.append(conversation.transcript_segments[0].text)
        usage_tracker._token_meter.get().append(('synthetic', 100, 10))
        edit = database.rows[CONV_PATH]['transcript_correction_overlay']['source'][0]
        edit['change_id'] = str(len(calls))
        if new_words:
            edit['after'] = 'Tuesday'
        stored = db.persist_processing_result_with_lifecycle(
            uid,
            dict(
                id='c1',
                sync_content_revision=1,
                data_protection_level='standard',
                status='completed',
                structured={'overview': 'Obsolete'},
            ),
            reprocess_input=reprocess_input,
        )
        persistence_observer(stored)
        return conversation

    monkeypatch.setattr(routes, 'process_conversation', generate)
    product = db.get_conversation(UID, 'c1')
    expected = ['Monday', 'Tuesday'] if new_words else ['Monday']
    for attempt in range(1, len(expected) + 1):
        outcome, operation, item = claim(database, product, now=now)
        assert outcome == 'claimed'
        state, _, meter = sweep._run_one(UID, item, operation, pending_work.run_claimed_retry)
        assert state == 'failed' and meter == [('synthetic', 100, 10)]
        assert 'stage=reprocess_input_changed' in caplog.text
        assert database.rows[CONV_PATH]['structured']['overview'] == ''
        assert database.rows[OWNER_PATH]['count'] == attempt
        assert database.rows[GLOBAL_PATH]['count'] == attempt
        due = database.rows[QUEUE_PATH]['due_at']
        assert due == now + timedelta(minutes=30)
        product = db.get_conversation(UID, 'c1')
        assert claim(database, product, now=due - timedelta(seconds=1))[0] == 'skipped_not_due'
        now = due

    assert claim(database, product, now=now)[0] == 'skipped_already_attempted'
    assert cleared(database.rows[QUEUE_PATH])
    assert calls == expected
