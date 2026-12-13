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
    monkeypatch.setattr(labels, '_take_daily_slot', lambda now: True)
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
    kwargs = {'elapsed': 45.3, 'limit': 45.0, 'budget_seconds': None, **overrides}
    return conversation, kwargs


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
    assert (config.daily_cap(), config.delay_seconds(), config.concurrency()) == (14000, 300, 2)
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_DAILY_CAP', '-1')
    assert config.daily_cap() == 14000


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


def test_a_timed_out_run_queues_one_named_task_on_the_sync_jobs_queue(on, monkeypatch):
    conversation, kwargs = _timed_out()
    before = time.time()
    labels.offer(UID, conversation, **kwargs)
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
    assert labels.parse_task(payload) == (UID, conversation.id, membership, payload['queued_at'])


@pytest.mark.parametrize(
    'case',
    ['not_out_of_time', 'had_extra_time', 'identity_retry', 'rerun_itself', 'resolved', 'other_owner', 'switched_off'],
)
def test_no_task_unless_the_run_ran_out_of_time_below_the_ceiling(on, monkeypatch, case):
    conversation, kwargs = _timed_out()
    uid = UID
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
    if case == 'rerun_itself':
        with speaker_budget.path(speaker_budget.LABELS_PATH):
            labels.offer(uid, conversation, **kwargs)
    else:
        labels.offer(uid, conversation, **kwargs)
    assert on == []


def test_the_daily_cap_stops_new_tasks(on, monkeypatch):
    monkeypatch.setattr(labels, '_take_daily_slot', lambda now: False)
    conversation, kwargs = _timed_out()
    labels.offer(UID, conversation, **kwargs)
    assert on == []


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

    import database.redis_db as redis_db

    monkeypatch.setattr(redis_db, 'create_bounded_redis_client', lambda timeout: Client())
    monkeypatch.setenv('SPEAKER_LABEL_RERUN_DAILY_CAP', '2')
    day = datetime(2026, 12, 14, 1, tzinfo=timezone.utc).timestamp()
    assert [labels._take_daily_slot(day) for _ in range(3)] == [True, True, False]
    assert labels._take_daily_slot(day + 86400)
    assert set(counts) == {'speaker-label-rerun:day:20261214', 'speaker-label-rerun:day:20261215'}

    def broken(timeout):
        raise ConnectionError('redis down')

    monkeypatch.setattr(redis_db, 'create_bounded_redis_client', broken)
    with pytest.raises(ConnectionError):
        labels._take_daily_slot(day)


def test_an_offer_never_fails_the_pass(on, monkeypatch):
    import utils.cloud_tasks as cloud_tasks

    fallbacks = Mock()
    monkeypatch.setattr(labels, 'record_fallback', fallbacks)
    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', Mock(side_effect=RuntimeError('tasks down')))
    conversation, kwargs = _timed_out()
    labels.offer(UID, conversation, **kwargs)
    assert fallbacks.call_args.kwargs['reason'] == 'enqueue_failed'
    monkeypatch.delenv('SYNC_TASKS_QUEUE')
    labels.offer(UID, conversation, **kwargs)
    assert fallbacks.call_args.kwargs['reason'] == 'config_incomplete'


def test_the_resolver_offers_a_run_with_its_own_time_and_limit(env, monkeypatch):  # noqa: F811
    offers = []
    monkeypatch.setattr(stage.speaker_label_rerun, 'offer', lambda *a, **kw: offers.append((a, kw)))
    monkeypatch.setattr(stage, '_resolve', lambda *a, **kw: None)
    conversation = _conversation([0, 1, 2])
    conversation.private_cloud_sync_enabled = True
    stage.resolve_speakers_for_processing(UID, conversation)
    assert len(offers) == 1
    (uid, offered), kwargs = offers[0]
    assert uid == UID and offered is conversation
    assert kwargs['limit'] == 45 and kwargs['budget_seconds'] is None and 0 <= kwargs['elapsed'] < 5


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
    return SimpleNamespace(rows=rows, writes=writes, seen=seen)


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


def _client(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('SYNC_LEDGER_FENCE_MODE', 'legacy')
    app = FastAPI()
    app.include_router(sync.router)
    app.dependency_overrides[sync.verify_cloud_tasks_oidc] = lambda: 0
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
            assert client.post('/v2/sync-jobs/run', json=body).status_code == 429
        finally:
            labels.release_slot()
        assert client.post('/v2/sync-jobs/run', json={**body, 'membership': 'x'}).status_code == 400


# Past conversations (built, not scheduled)


def test_past_conversations_are_only_counted_unless_executed(stored):
    timed_out = {'owner_recognition_diagnostics': {'current_resolver': {'elapsed_seconds': 47.0, 'limit_s': 45}}}
    stored.rows['c1'].update(timed_out)
    stored.rows['c2'] = _stored(id='c2', owner_recognition_diagnostics={'current_resolver': {'elapsed_seconds': 12.0}})
    ids = ['c1', 'c2', 'gone']
    assert labels.offer_past(UID, ids) == {'would_enqueue': 1, 'not_timed_out': 1, 'missing': 1}
    assert stored.writes == [] and stored.seen == {}
    assert labels.offer_past(UID, ids, execute=True) == {'enqueued': 1, 'not_timed_out': 1, 'missing': 1}
