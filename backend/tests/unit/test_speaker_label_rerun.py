"""Background labels-only speaker run after a resolver that ran out of time."""

import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from config import speaker_label_rerun as config
from database import conversations as conversations_db
from database import speaker_resolution_updates as identity_updates_db
from models.conversation import ConversationSpeakers
from routers import sync
from tests.unit.test_conversation_speaker_resolution_stage import _conversation, empty_manual_receipt, env  # noqa: F401
from utils.conversations import speaker_budget
from utils.conversations import speaker_label_rerun as labels
from utils.conversations import speaker_resolution as stage
from utils.conversations.speaker_resolution_inputs import transcript_membership

UID = 'owner-1'
TAG = config.owner_tag(UID)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_ENABLED', 'true')
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_OWNERS', TAG)
    monkeypatch.setenv('SYNC_TASKS_QUEUE', 'sync-jobs-fresh')
    monkeypatch.setenv('SYNC_TASKS_HANDLER_URL', 'https://backend-sync.example/v2/sync-jobs/run')
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'invoker@example.iam')
    monkeypatch.setenv('CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS', '120')
    monkeypatch.setattr(labels, '_take_daily_slot', lambda counter, now: True)
    monkeypatch.setattr(labels, '_return_daily_slot', lambda counter, now: None)
    # The offer's Redis count and enqueue run on its executor; here they run at once so the tests can read them.
    monkeypatch.setattr(labels, 'submit_with_context', lambda executor, fn, *args: fn(*args))
    enqueued = []

    def enqueue(queue, url, name, payload, **kwargs):
        enqueued.append((queue, url, name, payload, kwargs))
        return True

    import utils.cloud_tasks as cloud_tasks

    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', enqueue)
    return enqueued


def _timed_out(**overrides):
    conversation = _conversation([0, 1, 2])
    conversation.speaker_resolution = ConversationSpeakers(status='unavailable', version=1)
    conversation.private_cloud_sync_enabled = True
    kwargs = {'elapsed': 45.3, 'limit': 45.0, 'budget_seconds': None, **overrides}
    return conversation, kwargs


def _offer(uid, conversation, path='summary', **kwargs):
    with speaker_budget.path(path):
        labels.offer(uid, conversation, **kwargs)


# Admission


def test_it_is_off_unless_switched_on_and_the_owner_is_listed(monkeypatch):
    monkeypatch.delenv('SPEAKER_LABEL_RERUN_ENABLED', raising=False)
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_OWNERS', '*')
    assert not config.owner_admitted(UID)
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_ENABLED', 'true')
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_OWNERS', '')
    assert not config.owner_admitted(UID)
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_OWNERS', f'none, {TAG.upper()} ')
    assert config.owner_admitted(UID) and not config.owner_admitted('someone-else')
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_OWNERS', '*')
    assert config.owner_admitted('someone-else')


def test_a_percent_admits_a_stable_share_and_bad_values_admit_nobody(monkeypatch):
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_ENABLED', 'true')
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_OWNERS', 'none')
    uids = [f'u{i}' for i in range(2000)]
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_PERCENT', '10')
    share = sum(config.owner_admitted(uid) for uid in uids) / len(uids)
    assert 0.07 < share < 0.13
    assert [config.owner_admitted(uid) for uid in uids[:50]] == [config.owner_admitted(uid) for uid in uids[:50]]
    for raw in ('abc', 'nan', '-5', '0'):
        monkeypatch.setenv('SPEAKER_LABEL_RERUN_PERCENT', raw)
        assert not any(config.owner_admitted(uid) for uid in uids[:200])


def test_limits_default_and_ignore_bad_values(monkeypatch):
    for name in (
        'SPEAKER_LABEL_RERUN_DAILY_CAP',
        'SPEAKER_LABEL_RERUN_DELAY_SECONDS',
        'SPEAKER_LABEL_RERUN_CONCURRENCY',
    ):
        monkeypatch.setenv(name, 'abc')
    assert (config.daily_cap(), config.delay_seconds(), config.concurrency()) == (5000, 300, 2)
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_DAILY_CAP', '-1')
    assert config.daily_cap() == 5000


# The labels path's time limit


def test_the_labels_path_gets_the_full_ceiling_and_keeps_no_notes_reserve(monkeypatch):
    from utils.other.request_deadline import reset_request_deadline, set_request_deadline

    monkeypatch.setenv('CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS', '120')
    with speaker_budget.path(speaker_budget.LABELS_PATH):
        assert speaker_budget.limit_seconds(time.monotonic()) == 120
        token = set_request_deadline(100)
        try:
            assert speaker_budget.limit_seconds(time.monotonic()) == pytest.approx(100, abs=0.5)
        finally:
            reset_request_deadline(token)
    monkeypatch.setenv('CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS', '45')
    with speaker_budget.path(speaker_budget.LABELS_PATH):
        assert speaker_budget.limit_seconds(time.monotonic()) == 45


# Offer at the resolver's exit


@pytest.mark.parametrize('path', ['end', 'summary'])
def test_a_timed_out_end_or_summary_queues_one_named_task_on_the_sync_jobs_queue(on, path):
    conversation, kwargs = _timed_out()
    before = time.time()
    _offer(UID, conversation, path, **kwargs)
    assert len(on) == 1
    queue, url, name, payload, options = on[0]
    membership = transcript_membership(conversation.transcript_segments)
    assert queue == 'sync-jobs-fresh' and url.endswith('/v2/sync-jobs/run')
    assert name == labels.task_name(UID, conversation.id, membership) and name.startswith('slr-')
    assert payload == {
        'kind': 'speaker_label_rerun',
        'uid': UID,
        'conversation_id': conversation.id,
        'membership': membership,
        'queued_at': payload['queued_at'],
    }
    assert options['schedule_at'] - payload['queued_at'] == 300 and payload['queued_at'] >= int(before)
    assert options['timeout'] == labels.ENQUEUE_TIMEOUT_SECONDS
    assert labels.parse_task(payload) == (UID, conversation.id, membership, payload['queued_at'])


def test_the_offer_makes_no_network_call_on_the_resolver_thread(on, monkeypatch):
    submitted, counted = [], []
    monkeypatch.setattr(
        labels, 'submit_with_context', lambda executor, fn, *args: submitted.append((executor, fn, args))
    )
    monkeypatch.setattr(labels, '_take_daily_slot', lambda counter, now: counted.append(counter) or True)
    conversation, kwargs = _timed_out()
    _offer(UID, conversation, **kwargs)
    assert on == [] and counted == []
    ((executor, fn, args),) = submitted
    assert executor is labels.speaker_label_offer_executor
    fn(*args)
    assert counted == ['offers'] and len(on) == 1


def test_a_full_offer_queue_drops_the_offer_without_failing_the_pass(on, monkeypatch):
    from utils.executors import ExecutorSaturatedError

    def full(executor, fn, *args):
        raise ExecutorSaturatedError('full')

    monkeypatch.setattr(labels, 'submit_with_context', full)
    saturated = labels.OUTCOMES.labels(stage='offer', outcome='saturated')
    failed = labels.OUTCOMES.labels(stage='offer', outcome='failed')
    before = saturated._value.get(), failed._value.get()
    conversation, kwargs = _timed_out()
    _offer(UID, conversation, **kwargs)
    assert on == []
    assert (saturated._value.get(), failed._value.get()) == (before[0] + 1, before[1])


@pytest.mark.parametrize(
    'elapsed, row, offered',
    [
        (44.6, {}, True),
        (43.0, {}, False),
        (43.0, {'reason': 'budget'}, True),
        (43.0, {'stop_reason': 'placement_deadline'}, True),
        (12.0, {'reason': 'read_budget', 'read_stop': 'deadline'}, True),
        (12.0, {'stop_reason': 'read_budget', 'read_stop': 'deadline'}, True),
        # A fixed read cap (30 s, objects, bytes, attempts, a failed listing) is not lifted by more time.
        (12.0, {'reason': 'read_budget', 'read_stop': 'cap'}, False),
        (12.0, {'stop_reason': 'read_budget'}, False),
        (43.0, {'reason': 'partial'}, False),
    ],
)
def test_out_of_time_is_the_limit_reached_or_a_recorded_time_stop(on, elapsed, row, offered):
    from utils.observability import owner_recognition_diagnostics as owner_diagnostics

    conversation, kwargs = _timed_out(elapsed=elapsed)
    token = owner_diagnostics._RESOLVER.set(dict(row))
    try:
        _offer(UID, conversation, **kwargs)
    finally:
        owner_diagnostics._RESOLVER.reset(token)
    assert len(on) == (1 if offered else 0)


@pytest.mark.parametrize(
    'case',
    [
        'not_out_of_time',
        'had_extra_time',
        'identity_retry',
        'rerun_itself',
        'resolved',
        'other_owner',
        'switched_off',
        'finalization',
        'backfill',
        'backlog',
        'untagged',
        'channel_source',
        'private_cloud_off',
        'split_by_final_pass',
    ],
)
def test_no_task_unless_an_end_or_summary_ran_out_of_time_below_the_ceiling(on, monkeypatch, case):
    conversation, kwargs = _timed_out()
    uid, path = UID, 'summary'
    skipped = Mock()
    monkeypatch.setattr(labels, '_count', skipped)
    if case == 'not_out_of_time':
        kwargs['elapsed'] = 30.0
    elif case == 'had_extra_time':
        kwargs.update(elapsed=120.2, limit=120.0)
    elif case == 'identity_retry':
        kwargs.update(elapsed=5.1, limit=5.0, budget_seconds=5.0)
    elif case == 'resolved':
        conversation.speaker_resolution = ConversationSpeakers(status='resolved', version=1)
    elif case == 'other_owner':
        uid = 'someone-else'
    elif case == 'switched_off':
        monkeypatch.setenv('SPEAKER_LABEL_RERUN_ENABLED', 'false')
    elif case in ('finalization', 'backfill', 'backlog'):
        path = case
    elif case == 'untagged':
        path = 'other'
    elif case == 'rerun_itself':
        path = speaker_budget.LABELS_PATH
    elif case == 'channel_source':
        conversation.source = 'desktop'
    elif case == 'private_cloud_off':
        conversation.private_cloud_sync_enabled = False
    elif case == 'split_by_final_pass':
        monkeypatch.setattr(labels, 'derived_piece_ids', lambda segments: {'piece-2'})
    _offer(uid, conversation, path, **kwargs)
    assert on == []
    counted = [call.args for call in skipped.call_args_list]
    if case in ('channel_source', 'private_cloud_off', 'split_by_final_pass'):
        assert counted == [('offer', 'skipped_' + {'private_cloud_off': 'private_cloud_disabled'}.get(case, case))]
    else:
        assert counted == []


def test_the_daily_cap_stops_new_tasks(on, monkeypatch):
    monkeypatch.setattr(labels, '_take_daily_slot', lambda counter, now: False)
    conversation, kwargs = _timed_out()
    _offer(UID, conversation, **kwargs)
    assert on == []


def test_a_duplicate_offer_gives_its_slot_back(on, monkeypatch):
    import utils.cloud_tasks as cloud_tasks

    returned = []
    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', lambda *a, **kw: False)
    monkeypatch.setattr(labels, '_return_daily_slot', lambda counter, now: returned.append(counter))
    assert labels._enqueue(UID, 'c1', 'a' * 64, now=time.time()) == 'duplicate'
    assert returned == ['offers']


def test_the_daily_cap_counts_per_utc_day_and_fails_closed(monkeypatch):
    counts = {}

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def incr(self, key):
            counts[key] = counts.get(key, 0) + 1
            return counts[key]

        def expire(self, key, seconds):
            assert seconds == 2 * 86400

        def decr(self, key):
            counts[key] -= 1

    import database.redis_db as redis_db

    monkeypatch.setattr(redis_db, 'create_bounded_redis_client', lambda timeout: Client())
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_DAILY_CAP', '2')
    day = datetime(2026, 12, 14, 1, tzinfo=timezone.utc).timestamp()
    assert [labels._take_daily_slot('offers', day) for _ in range(3)] == [True, True, False]
    labels._return_daily_slot('offers', day)
    assert counts['speaker-label-rerun:offers:20261214'] == 2
    assert labels._take_daily_slot('runs', day) and labels._take_daily_slot('offers', day + 86400)
    assert set(counts) == {
        'speaker-label-rerun:offers:20261214',
        'speaker-label-rerun:runs:20261214',
        'speaker-label-rerun:offers:20261215',
    }

    def broken(timeout):
        raise ConnectionError('redis down')

    monkeypatch.setattr(redis_db, 'create_bounded_redis_client', broken)
    with pytest.raises(ConnectionError):
        labels._take_daily_slot('offers', day)


def test_an_offer_never_fails_the_pass(on, monkeypatch):
    import utils.cloud_tasks as cloud_tasks

    fallbacks = Mock()
    monkeypatch.setattr(labels, 'record_fallback', fallbacks)
    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', Mock(side_effect=RuntimeError('tasks down')))
    conversation, kwargs = _timed_out()
    _offer(UID, conversation, **kwargs)
    assert fallbacks.call_args.kwargs['reason'] == 'enqueue_failed'
    monkeypatch.delenv('SYNC_TASKS_QUEUE')
    _offer(UID, conversation, **kwargs)
    assert fallbacks.call_args.kwargs['reason'] == 'config_incomplete'


def test_the_resolver_offers_a_run_after_its_own_time_ran_out(env, on, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stage.speaker_budget, 'limit_seconds', lambda began, budget_seconds=None: 0.6)
    monkeypatch.setattr(stage, '_resolve', lambda *a, **kw: time.sleep(0.7))
    conversation = _conversation([0, 1, 2])
    conversation.private_cloud_sync_enabled = True
    with speaker_budget.path('summary'):
        stage.resolve_speakers_for_processing(UID, conversation)
    assert len(on) == 1 and on[0][3]['conversation_id'] == conversation.id
    monkeypatch.setattr(stage, '_resolve', lambda *a, **kw: None)
    with speaker_budget.path('summary'):
        stage.resolve_speakers_for_processing(UID, conversation)
    assert len(on) == 1  # Finished in time: no second task.


def test_the_transcript_version_survives_the_stored_encoding():
    from database.conversations import decode_transcript_segments_blob, encode_conversation_for_write

    conversation = _conversation([0, 1, 2])
    data = encode_conversation_for_write(UID, conversation.model_dump(), allow_offload=False)
    stored = decode_transcript_segments_blob(
        UID, data['transcript_segments'], bool(data.get('transcript_segments_compressed'))
    )
    assert transcript_membership(stored) == transcript_membership(conversation.transcript_segments)


def test_two_offers_for_one_transcript_version_share_one_task_name():
    a = labels.task_name(UID, 'c1', 'a' * 64)
    assert a == labels.task_name(UID, 'c1', 'a' * 64)
    assert a != labels.task_name(UID, 'c1', 'b' * 64) and a != labels.task_name(UID, 'c2', 'a' * 64)


@pytest.mark.parametrize(
    'payload',
    [
        None,
        {'kind': 'batch_final_pass', 'uid': UID, 'conversation_id': 'c1', 'membership': 'a' * 64},
        {'kind': 'speaker_label_rerun', 'uid': UID, 'conversation_id': 'c1', 'membership': 'xyz'},
        {'kind': 'speaker_label_rerun', 'uid': '', 'conversation_id': 'c1', 'membership': 'a' * 64},
        {'kind': 'speaker_label_rerun', 'uid': UID, 'conversation_id': 'c1', 'membership': 'a' * 64, 'queued_at': 'x'},
    ],
)
def test_a_malformed_task_is_refused(payload):
    assert labels.parse_task(payload) is None


# The run


def _stored(**extra):
    conversation = _conversation([0, 1, 2])
    raw = conversation.model_dump()
    raw.update(
        status='completed',
        private_cloud_sync_enabled=True,
        updated_at=datetime(2026, 12, 13, 20, tzinfo=timezone.utc),
        speaker_resolution={'status': 'unavailable', 'version': 1},
        source='omi',
    )
    raw.update(extra)
    return raw


@pytest.fixture
def stored(on, monkeypatch):
    from database import conversation_markers

    monkeypatch.setattr(conversation_markers, 'deleted_ids', lambda *a, **kw: set())
    from utils.conversations import recording_intervals

    monkeypatch.setattr(recording_intervals, 'evidence', lambda *a, **kw: {})
    rows = {'c1': _stored()}
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, cid: rows.get(cid))
    writes = []

    def persist(uid, data, *, expected_updated_at, **kwargs):
        writes.append((uid, data, expected_updated_at))
        return rows['c1'].get('_cas', True)

    monkeypatch.setattr(identity_updates_db, 'persist_speaker_resolution_if_current', persist)
    seen = {}

    def resolve(uid, conversation, **kwargs):
        seen.update(
            path=speaker_budget.current_path(), limit=speaker_budget.limit_seconds(time.monotonic()), kwargs=kwargs
        )
        conversation.speaker_resolution = ConversationSpeakers(status=rows['c1'].get('_result', 'resolved'), version=1)
        return rows['c1'].get('_receipt', True)

    monkeypatch.setattr(stage, 'resolve_speakers_for_processing', resolve)
    return SimpleNamespace(rows=rows, writes=writes, seen=seen, enqueued=on)


def _run(stored, **row):
    stored.rows['c1'].update(row)
    membership = transcript_membership(stored.rows['c1']['transcript_segments'])
    return labels.run(UID, 'c1', membership, int(time.time()) - 300)['outcome']


def test_a_resolved_run_writes_only_through_the_speaker_cas_with_the_full_ceiling(stored):
    assert _run(stored) == 'committed'
    assert stored.seen['path'] == 'labels' and stored.seen['limit'] == 120
    assert stored.seen['kwargs']['allow_owner_audio_repair'] is False
    assert stored.seen['kwargs']['final_pass_runner']() is None
    assert 'budget_seconds' not in stored.seen['kwargs']
    ((uid, data, expected),) = stored.writes
    assert uid == UID and expected == stored.rows['c1']['updated_at']
    assert data['speaker_resolution']['status'] == 'resolved'
    assert speaker_budget.current_path() == 'other'


@pytest.mark.parametrize(
    'row, outcome',
    [
        ({'_result': 'unavailable'}, 'not_resolved'),
        ({'_receipt': False}, 'receipt_unavailable'),
        ({'_cas': False}, 'cas_refused'),
    ],
)
def test_only_a_resolved_run_with_a_current_row_is_written(stored, row, outcome):
    assert _run(stored, **row) == outcome
    assert len(stored.writes) == (1 if outcome == 'cas_refused' else 0)


@pytest.mark.parametrize(
    'row, outcome',
    [
        ({'status': 'processing'}, 'skipped_not_completed'),
        ({'deleted': True}, 'skipped_deleted'),
        ({'is_locked': True}, 'skipped_locked'),
        ({'source': 'desktop'}, 'skipped_channel_source'),
        ({'private_cloud_sync_enabled': False}, 'skipped_private_cloud_disabled'),
        ({'speaker_resolution': {'status': 'resolved', 'version': 1}}, 'skipped_already_resolved'),
    ],
)
def test_a_row_that_changed_or_is_not_eligible_is_skipped(stored, row, outcome):
    assert _run(stored, **row) == outcome
    assert stored.writes == [] and stored.seen == {}


def test_a_row_with_another_id_is_refused(stored):
    assert _run(stored, id='c9') == 'skipped_id_mismatch'
    assert stored.writes == [] and stored.seen == {}


def test_the_daily_cap_also_counts_started_runs_and_fails_closed(stored, monkeypatch):
    monkeypatch.setattr(labels, '_take_daily_slot', lambda counter, now: counter != 'runs')
    assert _run(stored) == 'skipped_cap'

    def broken(counter, now):
        raise ConnectionError('redis down')

    monkeypatch.setattr(labels, '_take_daily_slot', broken)
    assert _run(stored) == 'skipped_cap_unavailable'
    assert stored.writes == [] and stored.seen == {}


def test_a_newer_transcript_version_is_left_to_its_own_pass(stored):
    stale = transcript_membership(stored.rows['c1']['transcript_segments'])
    stored.rows['c1']['transcript_segments'][0]['text'] = 'hello again'
    assert labels.run(UID, 'c1', stale)['outcome'] == 'skipped_transcript_changed'
    assert labels.run(UID, 'missing', stale)['outcome'] == 'skipped_missing'
    assert stored.writes == []


def test_a_run_for_an_owner_taken_off_the_list_does_nothing(stored, monkeypatch):
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_OWNERS', 'none')
    assert _run(stored) == 'skipped_off'
    assert stored.writes == [] and stored.seen == {}


def test_a_failing_run_reports_failed_and_never_raises(stored, monkeypatch):
    monkeypatch.setattr(stage, 'resolve_speakers_for_processing', Mock(side_effect=RuntimeError('diarizer down')))
    assert _run(stored) == 'failed'
    assert stored.writes == []


# The task edge


def _client(monkeypatch, retry_count=0):
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('SYNC_LEDGER_FENCE_MODE', 'legacy')
    app = FastAPI()
    app.include_router(sync.router)
    app.dependency_overrides[sync.verify_cloud_tasks_oidc] = lambda: retry_count
    return TestClient(app)


def test_the_sync_jobs_edge_runs_the_task_and_answers_busy_past_its_slots(stored, monkeypatch):
    membership = transcript_membership(stored.rows['c1']['transcript_segments'])
    body = {'kind': 'speaker_label_rerun', 'uid': UID, 'conversation_id': 'c1', 'membership': membership}
    monkeypatch.setattr(labels, '_SLOTS', None)
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_CONCURRENCY', '1')
    with _client(monkeypatch) as client:
        response = client.post('/v2/sync-jobs/run', json=body)
        assert response.status_code == 200 and response.json() == {'outcome': 'committed'}
        assert labels.try_slot()
        try:
            busy = client.post('/v2/sync-jobs/run', json=body)
            assert busy.status_code == 409 and busy.json() == {'status': 'retry'}
        finally:
            labels.release_slot()
        assert client.post('/v2/sync-jobs/run', json={**body, 'membership': 'x'}).status_code == 400


def test_the_last_busy_attempt_is_counted_as_dropped(stored, monkeypatch):
    membership = transcript_membership(stored.rows['c1']['transcript_segments'])
    body = {'kind': 'speaker_label_rerun', 'uid': UID, 'conversation_id': 'c1', 'membership': membership}
    monkeypatch.setattr(labels, '_SLOTS', None)
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_CONCURRENCY', '1')
    dropped = Mock()
    monkeypatch.setattr(labels, 'count_dropped_busy', dropped)
    with _client(monkeypatch, retry_count=4) as client:
        assert labels.try_slot()
        try:
            last = client.post('/v2/sync-jobs/run', json=body)
        finally:
            labels.release_slot()
    assert last.status_code == 200 and last.json() == {'status': 'dropped_busy'} and dropped.call_count == 1


def test_a_busy_attempt_before_the_last_is_retried(stored, monkeypatch):
    membership = transcript_membership(stored.rows['c1']['transcript_segments'])
    body = {'kind': 'speaker_label_rerun', 'uid': UID, 'conversation_id': 'c1', 'membership': membership}
    monkeypatch.setattr(labels, '_SLOTS', None)
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_CONCURRENCY', '1')
    dropped = Mock()
    monkeypatch.setattr(labels, 'count_dropped_busy', dropped)
    with _client(monkeypatch, retry_count=3) as client:  # attempt 4 of 5: one more is coming
        assert labels.try_slot()
        try:
            busy = client.post('/v2/sync-jobs/run', json=body)
        finally:
            labels.release_slot()
    assert busy.status_code == 409 and busy.json() == {'status': 'retry'} and dropped.call_count == 0


def test_a_run_waits_out_a_cutover_standby(stored, monkeypatch):
    from database.sync_jobs import SyncLedgerFenceMode

    membership = transcript_membership(stored.rows['c1']['transcript_segments'])
    body = {'kind': 'speaker_label_rerun', 'uid': UID, 'conversation_id': 'c1', 'membership': membership}
    ran = Mock()
    monkeypatch.setattr(labels, 'run', ran)
    with _client(monkeypatch) as client:
        monkeypatch.setattr(sync, 'get_sync_ledger_fence_mode', lambda: SyncLedgerFenceMode.STANDBY)
        response = client.post('/v2/sync-jobs/run', json=body)
    assert response.status_code == 503 and response.json() == {'status': 'cutover_standby'}
    assert ran.call_count == 0 and stored.writes == []


def test_a_bounded_enqueue_passes_its_timeout_and_no_retry(monkeypatch):
    from utils import cloud_tasks

    calls = []

    class Client:
        def queue_path(self, *parts):
            return '/'.join(parts)

        def task_path(self, *parts):
            return '/'.join(parts)

        def create_task(self, **kwargs):
            calls.append({key: value for key, value in kwargs.items() if key not in ('parent', 'task')})

    monkeypatch.setenv('SYNC_TASKS_PROJECT', 'p')
    monkeypatch.setenv('SYNC_TASKS_LOCATION', 'l')
    monkeypatch.setattr(cloud_tasks, '_get_tasks_client', lambda: Client())
    common = dict(audience='https://a', invoker_sa='sa@x')
    assert cloud_tasks.enqueue_named_task('q', 'https://h', 't1', {}, timeout=5.0, **common)
    assert cloud_tasks.enqueue_named_task('q', 'https://h', 't2', {}, **common)
    assert calls == [{'timeout': 5.0, 'retry': None}, {}]


def test_a_failed_slot_return_after_a_duplicate_is_its_own_outcome(on, monkeypatch):
    monkeypatch.setattr(labels, '_binding', lambda: {'queue': 'q', 'handler': 'h', 'audience': 'a', 'invoker_sa': 's'})
    monkeypatch.setattr(labels, '_take_daily_slot', lambda counter, now: True)

    def broken(counter, now):
        raise RuntimeError('redis down')

    monkeypatch.setattr(labels, '_return_daily_slot', broken)
    import utils.cloud_tasks as cloud_tasks

    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', lambda *args, **kwargs: False)
    assert labels._enqueue(UID, 'c1', 'm', now=1_800_000_000) == 'duplicate_slot_kept'


@pytest.mark.parametrize(
    'now, deadline, stop',
    [(100.0, 100.5, 'deadline'), (100.0, 99.0, 'deadline'), (100.0, 110.0, 'cap'), (100.0, float('inf'), 'cap')],
)
def test_a_read_stop_is_a_deadline_only_at_the_deadline_it_was_given(monkeypatch, now, deadline, stop):
    from utils.observability import owner_recognition_diagnostics as owner_diagnostics

    token = owner_diagnostics._RESOLVER.set({})
    try:
        owner_diagnostics.read_stop(deadline, now)
        assert owner_diagnostics._RESOLVER.get()['read_stop'] == stop
    finally:
        owner_diagnostics._RESOLVER.reset(token)


@pytest.mark.parametrize('cap_left, resolver_left, stop', [(30.0, -0.1, 'deadline'), (-0.1, 100.0, 'cap')])
def test_the_audio_read_names_its_stop(monkeypatch, cap_left, resolver_left, stop):
    """A read session that ends at the resolver's deadline is out of time; at its own 30 s cap it is not."""
    from utils.conversations import speaker_resolution as stage
    from utils.observability import owner_recognition_diagnostics as owner_diagnostics

    class Session:
        def __init__(self, *args):
            self.deadline = time.monotonic() + cap_left
            self.limit_hit = True

        def in_budget(self):
            return False

    monkeypatch.setattr(stage, 'AudioChunkReadSession', Session)
    monkeypatch.setattr(stage, 'per_window_evidence', lambda *args: False)
    conversation = SimpleNamespace(id='c1', transcript_segments=[])
    token = owner_diagnostics._RESOLVER.set({})
    try:
        assert stage._verified_read_session(UID, conversation, [], [], {}, time.monotonic() + resolver_left) is None
        row = owner_diagnostics._RESOLVER.get()
        assert row['reason'] == 'read_budget' and row['read_stop'] == stop
    finally:
        owner_diagnostics._RESOLVER.reset(token)


@pytest.mark.parametrize('where', ['listing', 'download'])
@pytest.mark.parametrize('resolver_left, stop', [(-0.1, 'deadline'), (1000.0, 'cap')])
def test_a_read_stopped_while_listing_or_downloading_names_its_stop(
    env, monkeypatch, where, resolver_left, stop
):  # noqa: F811
    """The usual stops: the listing or a download hits the session's deadline (the resolver's) or a fixed cap."""
    from tests.unit.test_owner_identity_retry_telemetry import _capture_shifted_conversation
    from utils.observability import owner_recognition_diagnostics as owner_diagnostics

    conv = _capture_shifted_conversation([0])
    origin = conv.audio_files[0].chunk_timestamps[0]
    span = {'start': origin, 'samples': 4 * stage.SAMPLE_RATE, 'sample_rate': stage.SAMPLE_RATE}
    listed = [{'path': 'fixture', 'generation': 1, 'timestamp': origin, 'span': span}]
    pcm = b'\x00\x00' * (4 * stage.SAMPLE_RATE)
    fetched = []

    class Session:
        def __init__(self, *args):
            self.deadline = time.monotonic() + 30  # the fixed read cap
            self.limit_hit = False
            self.reason = 'none'
            self.cache = {}

        def in_budget(self):
            return True

        @property
        def chunks(self):
            if where == 'listing':
                self.limit_hit = True
                return []
            return listed

        def fetch(self, path):
            fetched.append(path)
            self.limit_hit = True
            self.cache[path] = (pcm, 'none')
            return pcm

    monkeypatch.setattr(stage, 'AudioChunkReadSession', Session)
    monkeypatch.setattr(stage, 'per_window_evidence', lambda *args: False)
    files = [f.model_dump() for f in conv.audio_files]
    placements = {'s0': stage.AudioPlacement((origin, origin + 3.8), 'capture_span')}
    token = owner_diagnostics._RESOLVER.set({})
    try:
        deadline = time.monotonic() + resolver_left
        assert stage._verified_read_session(UID, conv, files, conv.transcript_segments, placements, deadline) is None
        row = owner_diagnostics._RESOLVER.get()
    finally:
        owner_diagnostics._RESOLVER.reset(token)
    assert fetched == ([] if where == 'listing' else ['fixture'])
    assert row['reason'] == 'read_budget' and row['read_stop'] == stop


# Past conversations (built, not scheduled)


def test_past_conversations_are_only_counted_unless_executed(stored):
    timed_out = {'owner_recognition_diagnostics': {'current_resolver': {'elapsed_seconds': 47.0, 'limit_s': 45}}}
    stored.rows['c1'].update(timed_out)
    stored.rows['c2'] = _stored(id='c2', owner_recognition_diagnostics={'current_resolver': {'elapsed_seconds': 12.0}})
    ids = ['c1', 'c2', 'gone']
    assert labels.offer_past(UID, ids) == {'would_enqueue': 1, 'not_timed_out': 1, 'missing': 1}
    assert stored.writes == [] and stored.seen == {}
    assert labels.offer_past(UID, ids, execute=True) == {'enqueued': 1, 'not_timed_out': 1, 'missing': 1}


@pytest.mark.parametrize(
    'resolver, timed_out',
    [
        ({'elapsed_seconds': 47.0, 'limit_s': 45, 'path': 'summary'}, True),
        ({'elapsed_seconds': 12.0, 'limit_s': 45, 'stop_reason': 'read_budget', 'read_stop': 'deadline'}, True),
        ({'elapsed_seconds': 12.0, 'limit_s': 45, 'stop_reason': 'read_budget', 'read_stop': 'cap'}, False),
        ({'elapsed_seconds': 12.0, 'limit_s': 45, 'stop_reason': 'read_budget'}, False),
        ({'elapsed_seconds': 20.0, 'limit_s': 45, 'reason': 'budget'}, True),
        ({'elapsed_seconds': 20.0, 'limit_s': 45, 'stop_reason': 'placement_deadline'}, True),
        ({'elapsed_seconds': 5.2, 'limit_s': 5}, False),
        ({'elapsed_seconds': 121.0, 'limit_s': 120}, False),
        ({'elapsed_seconds': 47.0, 'limit_s': 45, 'path': 'backfill'}, False),
        ({'elapsed_seconds': 30.0, 'limit_s': 45, 'reason': 'partial'}, False),
    ],
)
def test_a_past_conversation_counts_only_a_timed_out_end_or_summary(stored, resolver, timed_out):
    stored.rows['c1']['owner_recognition_diagnostics'] = {'current_resolver': resolver}
    assert labels.offer_past(UID, ['c1']) == ({'would_enqueue': 1} if timed_out else {'not_timed_out': 1})


def test_past_runs_start_a_minute_apart(stored):
    resolver = {'current_resolver': {'elapsed_seconds': 47.0, 'limit_s': 45}}
    stored.rows['c1']['owner_recognition_diagnostics'] = resolver
    stored.rows['c2'] = _stored(id='c2', owner_recognition_diagnostics=resolver)
    assert labels.offer_past(UID, ['c1', 'c2'], execute=True) == {'enqueued': 2}
    starts = [payload['queued_at'] for _, _, _, payload, _ in stored.enqueued]
    assert starts[1] - starts[0] == labels.PAST_SPACING_SECONDS


# Memory arming (v3_memory_pending) on unknown -> known owner discovery


def _cas_world(monkeypatch, *, level='standard', extra=None, resolver=None):
    from database import conversations_v3_processing as v3_processing
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
    from utils.conversations.v3 import triggers

    from database import conversation_markers
    from utils.conversations import recording_intervals

    monkeypatch.setattr(conversation_markers, 'deleted_ids', lambda *a, **kw: set())
    monkeypatch.setattr(recording_intervals, 'evidence', lambda *a, **kw: {})
    store = StrictFirestore()
    updated_at = datetime(2026, 12, 13, 20, tzinfo=timezone.utc)
    revision = [updated_at]
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', property(lambda s: revision[0]), raising=False)
    monkeypatch.setattr(identity_updates_db, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(conversations_db, 'invalidate_people_stats_cache', lambda *a: None)
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_ENABLED', 'true')
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_OWNERS', TAG)
    monkeypatch.setattr(labels, '_take_daily_slot', lambda counter, now: True)

    wakes = []
    monkeypatch.setattr(triggers, 'enqueue_memory', lambda uid, **kw: wakes.append((uid, kw)) or True)

    raw = _stored(
        v3_derived=True,
        v3_notes_written=True,
        data_protection_level=level,
        finalization_engine='python',
        finalization_owner_epoch=1,
    )
    if extra:
        raw.update(extra)
    path = ('users', UID, conversations_db.conversations_collection, 'c1')
    encoded = conversations_db.encode_conversation_for_write(UID, dict(raw), level, allow_offload=False)
    # Preserve non-codec v3 metadata fields that encode_conversation_for_write omits when only coding payload.
    for key, value in raw.items():
        if key not in encoded:
            encoded[key] = value
    store.rows[path] = encoded

    def read_conv(uid, cid):
        if (uid, cid) != (UID, 'c1') or path not in store.rows:
            return None
        row = conversations_db.prepare_conversation_for_read(dict(store.rows[path]), uid)
        row['updated_at'] = updated_at
        return row

    monkeypatch.setattr(conversations_db, 'get_conversation', read_conv)

    def default_resolve(uid, conversation, **kwargs):
        conversation.speaker_resolution = ConversationSpeakers(status='resolved', version=1)
        conversation.transcript_segments[0].is_user = True
        conversation.transcript_segments[0].speaker_identity_status = 'user'
        conversation.transcript_segments[0].speaker_match_source = 'conversation_voice'
        conversation.transcript_segments[0].speaker_label_source = 'auto'
        return True

    monkeypatch.setattr(stage, 'resolve_speakers_for_processing', resolver or default_resolve)

    def run_now():
        decoded = read_conv(UID, 'c1')
        membership = transcript_membership(decoded['transcript_segments'])
        return labels.run(UID, 'c1', membership, int(time.time()) - 300)['outcome']

    def expected_hash(segments):
        row = read_conv(UID, 'c1')
        row['transcript_segments'] = segments
        return v3_processing.processing_hash(row)

    return SimpleNamespace(
        store=store,
        path=path,
        revision=revision,
        wakes=wakes,
        run_now=run_now,
        read_conv=read_conv,
        expected_hash=expected_hash,
    )


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_unknown_to_known_owner_on_eligible_v3_card_arms_memory_atomically_and_wakes(env, monkeypatch, level):
    world = _cas_world(monkeypatch, level=level)
    assert world.run_now() == 'committed'
    stored_row = world.store.rows[world.path]
    decoded = world.read_conv(UID, 'c1')
    assert decoded['speaker_resolution']['status'] == 'resolved'
    assert decoded['transcript_segments'][0]['is_user'] is True
    want_hash = world.expected_hash(decoded['transcript_segments'])
    assert stored_row['v3_memory_pending'] is True
    assert stored_row['v3_memory_hash'] == want_hash
    assert stored_row['v3_memory_attempts'] == 0
    assert stored_row['v3_memory_claim_until'] is None
    assert world.wakes == [(UID, {})]
    assert not stored_row.get('v3_created_pending')
    assert not stored_row.get('v3_process_pending')


def test_already_known_owner_before_rerun_does_not_arm_memory(env, monkeypatch):
    def resolve_more(uid, conversation, **kwargs):
        conversation.speaker_resolution = ConversationSpeakers(status='resolved', version=1)
        conversation.transcript_segments[1].is_user = True
        return True

    conv = _conversation([0, 1, 2])
    conv.transcript_segments[0].is_user = True
    conv.transcript_segments[0].speaker_identity_status = 'user'
    conv.transcript_segments[0].speaker_match_source = 'conversation_voice'
    world = _cas_world(
        monkeypatch,
        extra={'transcript_segments': [s.model_dump() for s in conv.transcript_segments]},
        resolver=resolve_more,
    )
    assert world.run_now() == 'committed'
    stored_row = world.store.rows[world.path]
    assert world.read_conv(UID, 'c1')['transcript_segments'][1]['is_user'] is True
    assert 'v3_memory_pending' not in stored_row
    assert world.wakes == []


def test_still_unknown_owner_after_rerun_does_not_arm_memory(env, monkeypatch):
    def resolve_other_person(uid, conversation, **kwargs):
        conversation.speaker_resolution = ConversationSpeakers(status='resolved', version=1)
        conversation.transcript_segments[0].is_user = False
        conversation.transcript_segments[0].person_id = 'person-1'
        conversation.transcript_segments[0].speaker_identity_status = 'not_user'
        return True

    world = _cas_world(monkeypatch, resolver=resolve_other_person)
    assert world.run_now() == 'committed'
    stored_row = world.store.rows[world.path]
    assert world.read_conv(UID, 'c1')['transcript_segments'][0]['person_id'] == 'person-1'
    assert 'v3_memory_pending' not in stored_row
    assert world.wakes == []


@pytest.mark.parametrize(
    'marker_kind',
    [
        'already_extracted_same_hash',
        'already_armed_same_hash',
        'already_armed_no_hash',
        'memory_done',
        'memories_extracted',
    ],
)
def test_memory_arm_is_idempotent_and_never_rearms_same_content(env, monkeypatch, marker_kind):
    from database import conversations_v3_processing as v3_processing

    base_world = _cas_world(monkeypatch)
    base_conv = base_world.read_conv(UID, 'c1')
    resolved_segments = [dict(s) for s in base_conv['transcript_segments']]
    resolved_segments[0].update(
        is_user=True,
        speaker_identity_status='user',
        speaker_match_source='conversation_voice',
        speaker_label_source='auto',
    )
    resolved_hash = v3_processing.processing_hash({**base_conv, 'transcript_segments': resolved_segments})

    if marker_kind == 'already_extracted_same_hash':
        extra = {'v3_memory_pending': False, 'v3_memory_hash': resolved_hash, 'v3_memory_attempts': 1}
    elif marker_kind == 'already_armed_same_hash':
        extra = {'v3_memory_pending': True, 'v3_memory_hash': resolved_hash, 'v3_memory_attempts': 2}
    elif marker_kind == 'already_armed_no_hash':
        extra = {'v3_memory_pending': True, 'v3_memory_attempts': 2}
    elif marker_kind == 'memory_done':
        extra = {'v3_memory_done': True}
    else:
        extra = {'v3_memories_extracted': True}

    world = _cas_world(monkeypatch, extra=extra)
    assert world.run_now() == 'committed'
    stored_row = world.store.rows[world.path]
    assert world.wakes == []
    assert stored_row.get('v3_memory_pending') is extra.get('v3_memory_pending')
    assert stored_row.get('v3_memory_attempts') == extra.get('v3_memory_attempts')


def test_prior_unknown_owner_extraction_is_rearmed_on_owner_discovery(env, monkeypatch):
    from database import conversations_v3_processing as v3_processing

    probe = _cas_world(monkeypatch)
    old_hash = v3_processing.processing_hash(probe.read_conv(UID, 'c1'))
    world = _cas_world(
        monkeypatch,
        extra={
            'v3_memory_pending': False,
            'v3_memory_hash': old_hash,
            'v3_memory_attempts': 1,
            'l1_llm_input_hash': 'prior-unknown-l1-digest',
        },
    )
    assert world.run_now() == 'committed'
    stored_row = world.store.rows[world.path]
    decoded = world.read_conv(UID, 'c1')
    assert stored_row['v3_memory_pending'] is True
    assert stored_row['v3_memory_hash'] == world.expected_hash(decoded['transcript_segments'])
    assert stored_row['v3_memory_hash'] != old_hash
    assert stored_row['v3_memory_attempts'] == 0
    assert world.wakes == [(UID, {})]


def test_inflight_old_hash_extraction_is_fenced_with_new_hash(env, monkeypatch):
    from datetime import timedelta
    from database import conversations_v3_processing as v3_processing

    probe = _cas_world(monkeypatch)
    old_hash = v3_processing.processing_hash(probe.read_conv(UID, 'c1'))
    world = _cas_world(
        monkeypatch,
        extra={
            'v3_memory_pending': True,
            'v3_memory_hash': old_hash,
            'v3_memory_attempts': 1,
            'v3_memory_claim_until': datetime(2026, 12, 13, 20, 5, tzinfo=timezone.utc) + timedelta(minutes=5),
        },
    )
    assert world.run_now() == 'committed'
    stored_row = world.store.rows[world.path]
    decoded = world.read_conv(UID, 'c1')
    new_hash = world.expected_hash(decoded['transcript_segments'])
    assert stored_row['v3_memory_pending'] is True
    assert stored_row['v3_memory_hash'] == new_hash
    assert stored_row['v3_memory_attempts'] == 0
    assert stored_row['v3_memory_claim_until'] is None
    assert world.wakes == [(UID, {})]


@pytest.mark.parametrize(
    'extra',
    [
        {'v3_derived': False},
        {'backfilled': True},
        {'processing_tier': 'historical'},
        {'home_hidden': True},
        {
            'home_hidden_reason': 'below_word_minimum',
            'transcript_segments': [
                {
                    'id': 's0',
                    'text': ' '.join(['word'] * 160),
                    'speaker': 'SPEAKER_0',
                    'speaker_id': 0,
                    'speaker_id_scope': 'sync:0',
                    'is_user': False,
                    'start': 0.0,
                    'end': 8.0,
                }
            ],
        },
        {'data_protection_level': 'private'},
        {'data_protection_level': 'e2ee'},
        {'terminal_no_derived_effects': True},
        {'v3_process_failed': True},
        {'v3_process_pending': True},
        {'v3_unopened': True},
        {'v3_unlocked': True},
        {'v3_end_record': True},
        {'kind': 'media'},
        {'content_kind': 'noise'},
        {'structured': {'title_provenance': 'server_minimum'}},
        {'relevance_decision': {'verdict': 'discard'}},
        {'finalization_engine': 'go', 'finalization_owner_epoch': 1},
    ],
)
def test_ineligible_rows_commit_labels_without_arming_memory(env, monkeypatch, extra):
    world = _cas_world(monkeypatch, extra=extra)
    assert world.run_now() == 'committed'
    stored_row = world.store.rows[world.path]
    assert world.read_conv(UID, 'c1')['transcript_segments'][0]['is_user'] is True
    assert 'v3_memory_pending' not in stored_row
    assert world.wakes == []


def test_cas_refusal_writes_neither_segments_nor_memory_pending_and_sends_no_wake(env, monkeypatch):
    from datetime import timedelta

    world = _cas_world(monkeypatch)

    # Concurrent edit advances the document revision after get_conversation read.
    def read_stale(uid, cid):
        row = conversations_db.prepare_conversation_for_read(dict(world.store.rows[world.path]), uid)
        row['updated_at'] = world.revision[0] - timedelta(seconds=10)
        return row

    monkeypatch.setattr(conversations_db, 'get_conversation', read_stale)
    membership = transcript_membership(read_stale(UID, 'c1')['transcript_segments'])
    assert labels.run(UID, 'c1', membership)['outcome'] == 'cas_refused'
    stored_row = world.store.rows[world.path]
    decoded = conversations_db.prepare_conversation_for_read(dict(stored_row), UID)
    assert decoded['transcript_segments'][0]['is_user'] is False
    assert 'v3_memory_pending' not in stored_row
    assert world.wakes == []


def test_cas_soft_deleted_in_store_refuses_both_segments_and_memory_pending(env, monkeypatch):
    world = _cas_world(monkeypatch)
    stale_row = world.read_conv(UID, 'c1')
    membership = transcript_membership(stale_row['transcript_segments'])
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, cid: stale_row)
    world.store.rows[world.path]['deleted'] = True
    assert labels.run(UID, 'c1', membership)['outcome'] == 'cas_refused'
    assert 'v3_memory_pending' not in world.store.rows[world.path]
    assert world.wakes == []


def test_memory_arm_and_drain_trigger_zero_notifications_webhooks_exports_or_summary_rewrites(env, monkeypatch):
    from database import conversations_v3_processing as v3_processing
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreSnapshot
    from utils.conversations import process_conversation as pc
    from utils.conversations.v3 import created, memory as v3_memory
    import utils.app_integrations as app_integrations
    import utils.notifications as notifications

    monkeypatch.setattr(
        StrictFirestoreSnapshot, 'id', property(lambda s: s.reference.id if s.reference else 'c1'), raising=False
    )
    world = _cas_world(
        monkeypatch,
        extra={
            'transcript_segments': [
                {
                    'id': 's0',
                    'text': 'My name is Sam and I design kitchens in Leeds for clients every week and keep detailed project notes.',
                    'speaker': 'SPEAKER_0',
                    'speaker_id': 0,
                    'speaker_id_scope': 'sync:0',
                    'is_user': False,
                    'start': 0.0,
                    'end': 8.0,
                }
            ]
        },
    )
    assert world.run_now() == 'committed'
    assert world.store.rows[world.path]['v3_memory_pending'] is True
    assert world.wakes == [(UID, {})]

    # Now drain the armed v3_memory_pending obligation and assert zero side-effects beyond memory extraction.
    monkeypatch.setattr(v3_processing.store, 'get_firestore_client', lambda: world.store)
    monkeypatch.setattr(v3_processing, 'acquire_memory_lock', lambda uid, token: True)
    monkeypatch.setattr(v3_processing, 'release_memory_lock', lambda uid, token: None)
    monkeypatch.setattr(v3_processing, 'require_memory_source_active', lambda *a, **kw: None)
    monkeypatch.setattr(
        v3_processing,
        'pending_memory',
        lambda uid, **kw: (
            [
                (
                    'c1',
                    world.store.rows[world.path].get('v3_memory_hash'),
                    int(world.store.rows[world.path].get('v3_memory_attempts') or 0),
                )
            ]
            if world.store.rows[world.path].get('v3_memory_pending')
            else []
        ),
    )
    monkeypatch.setattr(
        v3_processing.store,
        'user_conversations',
        lambda client, uid: client.collection('users')
        .document(uid)
        .collection(conversations_db.conversations_collection),
    )

    extracted_calls = []
    monkeypatch.setattr(v3_memory, 'extract_memories', lambda uid, conv, **kw: extracted_calls.append((uid, conv)))
    forbidden = Mock(side_effect=AssertionError('must never be called'))
    monkeypatch.setattr(app_integrations, 'trigger_external_integrations', forbidden)
    monkeypatch.setattr(notifications, 'send_notification', forbidden)
    monkeypatch.setattr(notifications, 'send_notification_async', forbidden)
    monkeypatch.setattr(created, 'deliver', forbidden)
    monkeypatch.setattr(pc, 'process_conversation', forbidden)
    monkeypatch.setattr(pc, '_save_action_items', forbidden)

    import asyncio

    assert asyncio.run(v3_memory.run_task(UID)) == 'done'
    assert len(extracted_calls) == 1
    assert extracted_calls[0][1].transcript_segments[0].is_user is True
    assert world.store.rows[world.path]['v3_memory_pending'] is False
    assert not world.store.rows[world.path].get('v3_created_pending')
    assert not world.store.rows[world.path].get('v3_process_pending')
    assert forbidden.call_count == 0


def test_memory_wake_failure_keeps_committed_labels_and_pending_marker(env, monkeypatch):
    from utils.conversations.v3 import triggers

    world = _cas_world(monkeypatch)
    fallbacks = Mock()
    monkeypatch.setattr(labels, 'record_fallback', fallbacks)
    monkeypatch.setattr(triggers, 'enqueue_memory', Mock(side_effect=RuntimeError('tasks down')))
    assert world.run_now() == 'committed'
    assert world.store.rows[world.path]['v3_memory_pending'] is True
    assert world.read_conv(UID, 'c1')['transcript_segments'][0]['is_user'] is True
    assert fallbacks.call_args.kwargs['from_mode'] == 'speaker_label_rerun_memory'


def test_manual_assignment_overlay_owner_is_hashed_and_armed_in_cas(env, monkeypatch):
    def resolve_non_owner_only(uid, conversation, **kwargs):
        conversation.speaker_resolution = ConversationSpeakers(status='resolved', version=1)
        return True

    world = _cas_world(
        monkeypatch,
        extra={'manual_speaker_assignments': {'speakers': {'0': {'is_user': True}}}},
        resolver=resolve_non_owner_only,
    )
    assert world.run_now() == 'committed'
    decoded = world.read_conv(UID, 'c1')
    assert decoded['transcript_segments'][0]['is_user'] is True
    assert world.store.rows[world.path]['v3_memory_pending'] is True
    assert world.store.rows[world.path]['v3_memory_hash'] == world.expected_hash(decoded['transcript_segments'])
    assert world.wakes == [(UID, {})]


def test_off_by_default_runs_nothing_and_arms_no_memory(env, monkeypatch):
    world = _cas_world(monkeypatch)
    monkeypatch.delenv('SPEAKER_LABEL_RERUN_ENABLED', raising=False)
    membership = transcript_membership(world.read_conv(UID, 'c1')['transcript_segments'])
    assert labels.run(UID, 'c1', membership)['outcome'] == 'skipped_off'
    assert 'v3_memory_pending' not in world.store.rows[world.path]
    assert world.wakes == []
