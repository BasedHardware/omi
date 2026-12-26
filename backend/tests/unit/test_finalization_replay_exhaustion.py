"""Replay must close a silent-crash ladder without another worker delivery."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import ANY, Mock

import pytest

from database import conversation_finalization_jobs as jobs
from database import conversation_terminal_title
from database import finalization_due_marker_sweep as sweep
from services import conversation_finalization as service
from models.account_cutover import AccountCutoverRecord, AccountCutoverState
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from utils.batch_pipeline import live
from utils.conversations import lifecycle, typesense_index
from utils.conversations.relevance_rules import RULES_VERSION
from utils.conversations.v3 import policy

NOW = datetime(2026, 10, 31, tzinfo=timezone.utc)
JOB_PATH = (jobs.FINALIZATION_JOBS_COLLECTION, 'synthetic-job')
ROW_PATH = ('users', 'synthetic-owner', 'conversations', 'synthetic-recording')


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(jobs, '_now', lambda: NOW)
    monkeypatch.setattr(jobs, 'stop_quiet_checks_for_job', Mock())
    return StrictFirestore(
        {
            JOB_PATH: {
                'uid': ROW_PATH[1],
                'conversation_id': ROW_PATH[-1],
                'status': 'leased',
                'dispatch_generation': 52,
                'lease_epoch': 56,
                'lease_expires_at': NOW - timedelta(seconds=1),
                'attempt_count': 4,
                'worker_claim_count': 55,
                'fanout_status': 'pending',
                'finalization_revision': 3,
                'created_at': NOW - timedelta(hours=23),
            },
            ROW_PATH: {
                'status': 'processing',
                'discarded': False,
                'finalization_job_id': JOB_PATH[-1],
                'finalization_revision': 3,
                'transcript_segments': [{'text': 'Synthetic transcript.'}],
                'audio_files': [{'id': 'synthetic-audio'}],
                'photos': [{'description': 'Synthetic photo'}],
                'structured': {'title': '', 'overview': ''},
                'custom_field': {'untouched': True},
            },
        }
    )


def replay(store, *, max_attempts=5):
    return jobs.claim_finalization_replay(
        JOB_PATH[-1], stale_after=timedelta(minutes=5), max_attempts=max_attempts, firestore_client=store
    )


@pytest.mark.parametrize('status', ['queued', 'leased'])
@pytest.mark.parametrize('attempts,claims', [(4, 55), (0, 6), (5, 0)])
def test_stale_replay_terminalizes_only_exhausted_budget(store, status, attempts, claims):
    job = store.rows[JOB_PATH]
    job.update(status=status, attempt_count=attempts, worker_claim_count=claims)
    before_job = deepcopy(job)
    before_row = deepcopy(store.rows[ROW_PATH])

    intent = replay(store)

    assert intent['created'] is True
    assert intent['status'] == 'dead_letter'
    expected_job = {
        **before_job,
        'status': 'dead_letter',
        'updated_at': NOW,
        'terminal_at': NOW,
        'expires_at': NOW + timedelta(days=90),
        'terminal_outcome': 'failure',
        'lease_expires_at': NOW,
        'reconcile_after_at': jobs.firestore.DELETE_FIELD,
        'task_retry_count': max(attempts, claims - 1),
        'attempt_count': max(attempts, claims - 1),
        'last_failure_code': 'durable_attempts_exhausted',
    }
    assert store.rows[JOB_PATH] == expected_job
    assert store.rows[ROW_PATH] == {
        **before_row,
        'status': 'completed',
        'finalization_status': 'dead_letter',
        'structured': {'title': 'Synthetic transcript.', 'overview': ''},
        'summary_retryable': True,
        'terminal_family_at': ANY,
        # The discard-detection audit stamps an explicit policy keep on the
        # dead-letter terminal; the verdict itself stays keep.
        'relevance_decision': {
            'verdict': 'keep',
            'decided_by': 'policy',
            'reason': 'dead_letter_default',
            'trigger': 'dead_letter',
            'rules_version': RULES_VERSION,
        },
    }
    jobs.stop_quiet_checks_for_job.assert_called_once()
    # It cannot mint another Cloud Task or write another attention item.
    writes = sum(len(tx.updates) + len(tx.sets) for tx in store.transactions)
    assert replay(store)['created'] is False
    assert sum(len(tx.updates) + len(tx.sets) for tx in store.transactions) == writes + 1


@pytest.mark.parametrize('claims', [0, 4, 5])
def test_healthy_replays_do_not_consume_worker_budget_and_can_succeed(store, claims):
    store.rows[JOB_PATH].update(status='queued', worker_claim_count=claims, attempt_count=0)
    before_row = deepcopy(store.rows[ROW_PATH])
    # Transport failure never consumes a worker claim. Replay stops minting
    # generations at its separate transport budget; the last task stays valid.
    for _ in range(8):
        store.rows[JOB_PATH]['dispatch_requested_at'] = NOW - timedelta(minutes=6)
        assert replay(store)['status'] == 'queued'
        assert store.rows[JOB_PATH]['worker_claim_count'] == claims
    generation = store.rows[JOB_PATH]['dispatch_generation']
    claim = jobs.claim_finalization_job(JOB_PATH[-1], generation, count_worker_claim=True, firestore_client=store)
    assert claim['status'] == 'claimed'
    assert store.rows[JOB_PATH]['worker_claim_count'] == claims + 1
    # Below exhaustion, the real claimed lease can complete normally.
    if claims < 5:
        store.rows[JOB_PATH]['fanout_status'] = 'completed'
        assert jobs.mark_finalization_completed(JOB_PATH[-1], generation, claim['lease_epoch'], firestore_client=store)
    assert store.rows[ROW_PATH] == before_row


@pytest.mark.parametrize('enqueue_fails', [False, True])
def test_replay_transport_budget_holds_once_without_invalidating_latest_task(
    store, monkeypatch, inline_replay, enqueue_fails
):
    clock = [NOW]
    monkeypatch.setattr(jobs, '_now', lambda: clock[0])
    job = store.rows[JOB_PATH]
    job.update(status='queued', worker_claim_count=0, attempt_count=0)
    before_row = deepcopy(store.rows[ROW_PATH])
    if enqueue_fails:
        inline_replay.side_effect = RuntimeError('synthetic enqueue failure')
    outcome = 'enqueue_failed' if enqueue_fails else 'requeued'
    for expected in range(1, jobs.MAX_UNCLAIMED_REPLAY_DISPATCHES + 1):
        result = service.reconcile_listen_finalization_jobs(firestore_client=store)
        assert result[outcome] == 1
        assert result['dispatch_exhausted'] == 0
        assert job['replay_dispatches_without_claim'] == expected
        clock[0] += timedelta(minutes=6)
    before_hold = deepcopy(job)
    result = service.reconcile_listen_finalization_jobs(firestore_client=store)
    assert result['dispatch_exhausted'] == 1
    assert result['retired'] == result['requeued'] == result['enqueue_failed'] == 0
    assert job == before_hold | {
        'reconcile_after_at': jobs.firestore.DELETE_FIELD,
        'replay_dispatch_suspended_at': clock[0],
        'updated_at': clock[0],
    }
    writes = sum(len(tx.updates) + len(tx.sets) for tx in store.transactions)
    assert service.reconcile_listen_finalization_jobs(firestore_client=store)['dispatch_exhausted'] == 0
    assert sum(len(tx.updates) + len(tx.sets) for tx in store.transactions) == writes
    assert inline_replay.call_count == jobs.MAX_UNCLAIMED_REPLAY_DISPATCHES
    assert store.rows[ROW_PATH] == before_row
    service._record_dead_letter.assert_not_called()

    # A delayed task can still claim the held generation and restore its lease
    # marker. Once that lease expires, replay gets a new transport budget.
    claim = jobs.claim_finalization_job(
        JOB_PATH[-1], job['dispatch_generation'], count_worker_claim=True, firestore_client=store
    )
    assert claim['status'] == 'claimed'
    assert job['reconcile_after_at'] == job['lease_expires_at']
    clock[0] = job['lease_expires_at'] + timedelta(seconds=1)
    assert service.reconcile_listen_finalization_jobs(firestore_client=store)[outcome] == 1
    assert job['replay_dispatches_without_claim'] == 1
    assert job['worker_claim_count'] == 1
    assert job['replay_dispatch_suspended_at'] == jobs.firestore.DELETE_FIELD
    assert store.rows[ROW_PATH] == before_row


@pytest.mark.parametrize('guard', ['live_lease', 'fresh_queue', 'byok', 'disabled', 'committed_fanout'])
def test_replay_retains_existing_admission_guards(store, guard):
    job = store.rows[JOB_PATH]
    cap = 5
    if guard == 'live_lease':
        job['lease_expires_at'] = NOW + timedelta(seconds=1)
    elif guard == 'fresh_queue':
        job.update(status='queued', dispatch_requested_at=NOW)
    elif guard == 'byok':
        job['requires_byok'] = True
    elif guard == 'disabled':
        cap = None
    else:
        job['fanout_status'] = 'completed'
    before_row = deepcopy(store.rows[ROW_PATH])
    assert replay(store, max_attempts=cap)['status'] != 'dead_letter'
    assert store.rows[ROW_PATH] == before_row


def test_replay_does_not_mutate_a_newer_conversation_binding(store):
    store.rows[ROW_PATH]['finalization_revision'] = 4
    before_row = deepcopy(store.rows[ROW_PATH])
    assert replay(store)['status'] == 'dead_letter'
    assert store.rows[ROW_PATH] == before_row


@pytest.mark.parametrize('field', ['uid', 'conversation_id'])
@pytest.mark.parametrize('value', [None, '', 17, {}])
def test_exhausted_replay_without_valid_binding_closes_only_job(store, field, value):
    if value is None:
        store.rows[JOB_PATH].pop(field)
    else:
        store.rows[JOB_PATH][field] = value
    before = deepcopy(store.rows)

    intent = replay(store)

    assert intent['created'] is True
    assert intent['status'] == 'dead_letter'
    assert store.rows[JOB_PATH]['last_failure_code'] == 'durable_attempts_exhausted'
    assert store.rows[JOB_PATH]['dispatch_generation'] == before[JOB_PATH]['dispatch_generation']
    assert {path: row for path, row in store.rows.items() if path != JOB_PATH} == {
        path: row for path, row in before.items() if path != JOB_PATH
    }
    assert all(path == JOB_PATH for tx in store.transactions for path, _ in tx.updates)
    assert not any(tx.creates or tx.sets for tx in store.transactions)
    assert replay(store)['created'] is False


@pytest.mark.parametrize('guard', ['deleting', 'cutover', 'malformed_cutover'])
def test_replay_preserves_worker_account_admission_fences(store, monkeypatch, guard):
    if guard == 'deleting':
        store.rows[('account_deletions', ROW_PATH[1])] = {'wipe_status': 'pending_deletion'}
    else:
        monkeypatch.setenv('ACCOUNT_CUTOVER_ENFORCEMENT', 'on')
        store.rows[('users', ROW_PATH[1], 'account_cutover', 'state')] = (
            AccountCutoverRecord(uid=ROW_PATH[1], state=AccountCutoverState.new).persisted_payload()
            if guard == 'cutover'
            else {'state': 'invalid'}
        )
    before_row = deepcopy(store.rows[ROW_PATH])
    # Existing worker owns account fencing; replay cannot bypass it to write
    # a dead-letter update into a deleted or migrating account.
    assert replay(store)['status'] == 'queued'
    assert store.rows[ROW_PATH] == before_row


def test_real_reconciler_claim_path_retires_without_enqueue(store, monkeypatch):
    monkeypatch.setenv('LISTEN_FINALIZATION_DURABLE_ATTEMPT_CAP_ENABLED', 'true')
    monkeypatch.setattr(service, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(service, 'is_listen_finalization_tasks_configured', lambda: True)
    monkeypatch.setattr(service, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)
    monkeypatch.setattr(jobs, 'recover_stranded_byok_jobs', lambda **_: {'blocked': 0, 'errors': 0})
    monkeypatch.setattr(jobs, 'get_finalization_replay_oldest_overdue_age_seconds', lambda **_: 0)
    monkeypatch.setattr(jobs, 'get_finalization_replay_candidates', lambda **_: [{'job_id': JOB_PATH[-1]}])
    monkeypatch.setattr(jobs, 'defer_finalization_replay', Mock())
    monkeypatch.setattr(service, '_publish_job_metrics', Mock())
    recorded = Mock()
    enqueue = Mock()
    monkeypatch.setattr(service, '_record_dead_letter', recorded)
    monkeypatch.setattr(service, 'enqueue_listen_finalization_job', enqueue)

    result = service.reconcile_listen_finalization_jobs(firestore_client=store)

    assert result['retired'] == 1
    assert result['requeued'] == 0
    assert store.rows[JOB_PATH]['status'] == 'dead_letter'
    enqueue.assert_not_called()
    recorded.assert_called_once_with(JOB_PATH[-1], firestore_client=store)


@pytest.fixture
def exhausted_requeue(store, monkeypatch):
    store.rows[JOB_PATH].update(
        status='queued', attempt_count=5, budget_requeue_count=1, last_failure_code='donor_cleanup_deferred'
    )
    monkeypatch.setattr(service, 'replay_enabled', lambda: True)
    monkeypatch.setattr(service, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(service, 'is_listen_finalization_tasks_configured', lambda: True)
    monkeypatch.setattr(service, 'get_listen_finalization_tasks_max_attempts', lambda: 5)
    monkeypatch.setattr(jobs, 'recover_stranded_byok_jobs', lambda **_: {'blocked': 0, 'errors': 0})
    monkeypatch.setattr(jobs, 'get_finalization_replay_oldest_overdue_age_seconds', lambda **_: 0)
    monkeypatch.setattr(
        jobs,
        'get_finalization_replay_candidates',
        lambda **_: [deepcopy(store.rows[JOB_PATH]) | {'job_id': JOB_PATH[-1]}],
    )
    monkeypatch.setattr(service, '_publish_job_metrics', Mock())
    enqueue = Mock()
    monkeypatch.setattr(service, 'enqueue_listen_finalization_job', enqueue)
    return enqueue


def test_exhausted_requeue_probes_parked_survivor(store, monkeypatch, exhausted_requeue):
    survivor_path = (*ROW_PATH[:-1], 'synthetic-survivor')
    store.rows[survivor_path] = {'finalization_engine': 'go', 'finalization_owner_epoch': 1}
    store.rows[JOB_PATH].update(finalization_waiting_on_owner=survivor_path[-1], reconcile_after_at=NOW)
    before_job = deepcopy(store.rows[JOB_PATH])
    before_row = deepcopy(store.rows[ROW_PATH])
    record_dead_letter = Mock()
    monkeypatch.setattr(service, '_record_dead_letter', record_dead_letter)

    result = service.reconcile_listen_finalization_jobs(firestore_client=store)

    assert result['terminalized'] == result['retired'] == result['requeued'] == 0
    assert store.rows[JOB_PATH] == {**before_job, 'reconcile_after_at': NOW + jobs.OWNERSHIP_RECHECK_INTERVAL}
    assert store.rows[ROW_PATH] == before_row
    exhausted_requeue.assert_not_called()
    record_dead_letter.assert_not_called()


@pytest.mark.parametrize(
    ('failure_code', 'row_code'),
    [(code, 'processing_failed') for code in sorted(service.SMART_MERGE_INCOMPLETE_CODES)]
    + [('worker_failed', 'final_attempt_failed'), ('invalid_job', 'final_attempt_failed')],
)
def test_delivery_independent_terminal_folds_failure_and_keeps_usable_transcript_retryable(
    store, monkeypatch, exhausted_requeue, failure_code, row_code
):
    store.rows[JOB_PATH]['last_failure_code'] = failure_code
    before = deepcopy(store.rows[ROW_PATH])
    monkeypatch.setattr(service, '_record_dead_letter', Mock())

    assert service.reconcile_listen_finalization_jobs(firestore_client=store)['terminalized'] == 1

    assert store.rows[JOB_PATH]['last_failure_code'] == row_code
    assert store.rows[ROW_PATH]['summary_retryable'] is True
    assert store.rows[ROW_PATH]['status'] == 'completed'
    for key in ('transcript_segments', 'audio_files', 'photos', 'custom_field'):
        assert store.rows[ROW_PATH][key] == before[key]
    exhausted_requeue.assert_not_called()


def test_delivery_independent_terminal_runs_shared_post_commit_effects_once(store, monkeypatch, exhausted_requeue):
    terminal_metric = Mock()
    client_metric = Mock()

    def sync_after_commit(*_):
        assert store.rows[JOB_PATH]['status'] == 'dead_letter'

    index_sync = Mock(side_effect=sync_after_commit)
    monkeypatch.setattr(service, 'record_capture_finalization_terminal', terminal_metric)
    monkeypatch.setattr(service, 'record_conversation_finalization_client_terminal', client_metric)
    monkeypatch.setattr(typesense_index, 'sync_conversation_index_after_write', index_sync)
    before = service.LISTEN_FINALIZATION_DEAD_LETTER_TOTAL._value.get()

    assert service.reconcile_listen_finalization_jobs(firestore_client=store)['terminalized'] == 1

    terminal_metric.assert_called_once_with('failure', store.rows[JOB_PATH]['created_at'])
    client_metric.assert_called_once()
    index_sync.assert_called_once_with(ROW_PATH[1], ROW_PATH[-1])
    jobs.stop_quiet_checks_for_job.assert_called_once_with(JOB_PATH[-1], firestore_client=store)
    assert service.LISTEN_FINALIZATION_DEAD_LETTER_TOTAL._value.get() == before + 1
    # Discovery may race the terminal write; the transaction refuses a repeat.
    assert service.reconcile_listen_finalization_jobs(firestore_client=store)['terminalized'] == 0
    terminal_metric.assert_called_once()
    index_sync.assert_called_once()
    jobs.stop_quiet_checks_for_job.assert_called_once()
    exhausted_requeue.assert_not_called()


@pytest.fixture
def inline_replay(store, monkeypatch):
    """Listen's real inline admission mode with an independent worker binding."""
    monkeypatch.setenv('LISTEN_FINALIZATION_DISPATCH_MODE', 'inline')
    monkeypatch.delenv('LISTEN_FINALIZATION_REPLAY_ENABLED', raising=False)
    monkeypatch.setenv('LISTEN_FINALIZATION_DURABLE_ATTEMPT_CAP_ENABLED', 'true')
    for key, value in {
        'SYNC_TASKS_PROJECT': 'synthetic-project',
        'SYNC_TASKS_LOCATION': 'us-central1',
        'LISTEN_FINALIZATION_TASKS_QUEUE': 'conversation-finalization',
        'LISTEN_FINALIZATION_TASKS_HANDLER_URL': 'https://synthetic.invalid/finalize',
        'LISTEN_FINALIZATION_TASKS_INVOKER_SA': 'synthetic@synthetic-project.iam.gserviceaccount.com',
        'LISTEN_FINALIZATION_TASKS_MAX_ATTEMPTS': '5',
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(jobs, 'recover_stranded_byok_jobs', Mock(return_value={'blocked': 0, 'errors': 0}))
    monkeypatch.setattr(jobs, 'get_finalization_replay_oldest_overdue_age_seconds', lambda **_: 0)
    monkeypatch.setattr(
        jobs,
        'get_finalization_replay_candidates',
        Mock(side_effect=lambda **_: [deepcopy(store.rows[JOB_PATH]) | {'job_id': JOB_PATH[-1]}]),
    )
    monkeypatch.setattr(service, '_publish_job_metrics', Mock())
    monkeypatch.setattr(service, '_record_dead_letter', Mock())
    enqueue = Mock()
    monkeypatch.setattr(service, 'enqueue_listen_finalization_job', enqueue)
    return enqueue


def test_inline_replay_recovers_dead_workers_then_dead_letters(store, monkeypatch, inline_replay):
    clock = [NOW]
    monkeypatch.setattr(jobs, '_now', lambda: clock[0])
    store.rows[JOB_PATH].update(status='queued', worker_claim_count=0, attempt_count=0)
    before_row = deepcopy(store.rows[ROW_PATH])
    for _ in range(6):
        result = service.reconcile_listen_finalization_jobs(firestore_client=store)
        assert result['requeued'] == 1 and result['retired'] == 0
        generation = store.rows[JOB_PATH]['dispatch_generation']
        claim = jobs.claim_finalization_job(JOB_PATH[-1], generation, count_worker_claim=True, firestore_client=store)
        assert claim['status'] == 'claimed'
        # The worker dies without reporting failure. Let its real lease expire.
        clock[0] = store.rows[JOB_PATH]['lease_expires_at'] + timedelta(seconds=1)
    result = service.reconcile_listen_finalization_jobs(firestore_client=store)
    assert result['retired'] == 1 and result['requeued'] == 0
    assert inline_replay.call_count == 6
    assert store.rows[JOB_PATH]['status'] == 'dead_letter'
    assert store.rows[JOB_PATH]['last_failure_code'] == 'durable_attempts_exhausted'
    for key in ('transcript_segments', 'audio_files', 'photos', 'custom_field'):
        assert store.rows[ROW_PATH][key] == before_row[key]
    service.reconcile_listen_finalization_jobs(firestore_client=store)
    assert inline_replay.call_count == 6
    service._record_dead_letter.assert_called_once()


def test_inline_replay_live_lease_is_not_reclaimed(store, inline_replay):
    store.rows[JOB_PATH]['lease_expires_at'] = NOW + timedelta(minutes=10)
    store.rows[JOB_PATH]['reconcile_after_at'] = NOW - timedelta(minutes=1)
    before = deepcopy(store.rows)
    assert service.reconcile_listen_finalization_jobs(firestore_client=store)['skipped'] == 1
    # The existing backoff advances only scan bookkeeping, never the live lease,
    # dispatch generation, worker budget, fanout or conversation contents.
    assert store.rows[JOB_PATH] == before[JOB_PATH] | {
        'reconcile_after_at': NOW + timedelta(seconds=60),
        'updated_at': NOW,
    }
    assert store.rows[ROW_PATH] == before[ROW_PATH]
    inline_replay.assert_not_called()


def test_inline_replay_committed_effects_are_not_repeated(store, inline_replay):
    store.rows[JOB_PATH]['fanout_status'] = 'completed'
    before_row = deepcopy(store.rows[ROW_PATH])
    assert service.reconcile_listen_finalization_jobs(firestore_client=store)['requeued'] == 1
    generation = store.rows[JOB_PATH]['dispatch_generation']
    claim = jobs.claim_finalization_job(JOB_PATH[-1], generation, count_worker_claim=True, firestore_client=store)
    assert claim['status'] == 'claimed'
    # The existing worker short-circuits completed fanout into this completion;
    # the fanout CAS also refuses to claim those effects for a second execution.
    assert (
        jobs.claim_finalization_fanout(JOB_PATH[-1], generation, claim['lease_epoch'], firestore_client=store)['status']
        == 'completed'
    )
    assert jobs.mark_finalization_completed(JOB_PATH[-1], generation, claim['lease_epoch'], firestore_client=store)
    assert store.rows[JOB_PATH]['status'] == 'completed'
    assert store.rows[ROW_PATH] == before_row
    service._record_dead_letter.assert_not_called()


@pytest.mark.parametrize('mode', ['inline', 'cloud_tasks'])
@pytest.mark.parametrize('disabled_by', ['kill_switch', 'missing_binding', 'invalid_binding'])
def test_inline_replay_off_preserves_today_behavior(store, monkeypatch, inline_replay, disabled_by, mode):
    monkeypatch.setenv('LISTEN_FINALIZATION_DISPATCH_MODE', mode)
    if disabled_by == 'kill_switch':
        monkeypatch.setenv('LISTEN_FINALIZATION_REPLAY_ENABLED', 'false')
    elif disabled_by == 'missing_binding':
        monkeypatch.delenv('LISTEN_FINALIZATION_TASKS_QUEUE')
    else:
        monkeypatch.setenv('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'not a URL')
    before = deepcopy(store.rows)
    assert not any(service.reconcile_listen_finalization_jobs(firestore_client=store).values())
    assert store.rows == before
    jobs.get_finalization_replay_candidates.assert_not_called()
    jobs.recover_stranded_byok_jobs.assert_called_once()
    service._publish_job_metrics.assert_called_once()
    inline_replay.assert_not_called()


def test_inline_replay_binding_does_not_enable_stale_admission(store, monkeypatch, inline_replay):
    heal = Mock()
    monkeypatch.setattr(service, 'run_selfheal_tick', heal)
    for enabled in ('true', 'false'):
        monkeypatch.setenv('LISTEN_FINALIZATION_REPLAY_ENABLED', enabled)
        assert service.reconcile_stale_in_progress_conversations(firestore_client=store)['mode'] == 'off'
    heal.assert_not_called()


def test_replay_kill_switch_also_stops_cloud_tasks_host(store, monkeypatch, inline_replay):
    monkeypatch.setenv('LISTEN_FINALIZATION_DISPATCH_MODE', 'cloud_tasks')
    monkeypatch.setenv('LISTEN_FINALIZATION_REPLAY_ENABLED', 'false')
    before = deepcopy(store.rows)
    assert not any(service.reconcile_listen_finalization_jobs(firestore_client=store).values())
    assert store.rows == before
    inline_replay.assert_not_called()


@pytest.mark.parametrize('kind', ['listen_quiet_check', 'conversation_merge'])
def test_inline_replay_does_not_run_or_defer_other_job_kinds(store, monkeypatch, inline_replay, kind):
    store.rows[JOB_PATH].update(kind=kind, reconcile_after_at=NOW - timedelta(minutes=1))
    before = deepcopy(store.rows)
    quiet = Mock()
    merge = Mock()
    claim = Mock()
    defer = Mock()
    monkeypatch.setattr(service.quiet_finalization, 'run', quiet)
    monkeypatch.setattr(lifecycle.merge_jobs, 'reconcile', merge)
    monkeypatch.setattr(jobs, 'claim_finalization_replay', claim)
    monkeypatch.setattr(jobs, 'defer_finalization_replay', defer)

    assert service.reconcile_listen_finalization_jobs(firestore_client=store)['skipped'] == 1
    assert store.rows == before
    for effect in (quiet, merge, claim, defer, inline_replay):
        effect.assert_not_called()


@pytest.mark.parametrize('kind', [{}, []])
def test_inline_replay_unknown_kind_cannot_abort_the_page(store, inline_replay, kind):
    store.rows[JOB_PATH]['kind'] = kind
    assert service.reconcile_listen_finalization_jobs(firestore_client=store)['retired'] == 1
    assert store.rows[JOB_PATH]['last_failure_code'] == 'durable_attempts_exhausted'
    inline_replay.assert_not_called()


DUE_MARKER_SWEEP_NOW = NOW


def _due_marker_row(**overrides):
    row = {
        'uid': ROW_PATH[1],
        'conversation_id': ROW_PATH[-1],
        'status': 'queued',
        'kind': 'listen_finalization',
        'dispatch_generation': 7,
        'created_at': NOW - timedelta(hours=25),
        'updated_at': NOW - timedelta(hours=25),
    }
    row.update(overrides)
    return row


@pytest.mark.parametrize(
    'overrides,outcome,due_set',
    [
        ({'status': 'queued'}, 'remarked', True),
        ({'status': 'leased', 'lease_expires_at': NOW - timedelta(minutes=1)}, 'remarked', True),
        ({'reconcile_after_at': NOW + timedelta(hours=2)}, 'skipped', False),
        ({'created_at': NOW - timedelta(hours=23)}, 'skipped', False),
        ({'kind': 'listen_quiet_check'}, 'skipped', False),
        ({'kind': 'conversation_merge'}, 'skipped', False),
        ({'requires_byok': True}, 'skipped', False),
        ({'status': 'completed'}, 'skipped', False),
        ({'created_at': None}, 'skipped', False),
    ],
)
def test_due_marker_sweep_restores_only_old_unmarked_nonterminal_jobs(store, overrides, outcome, due_set):
    store.rows[JOB_PATH] = _due_marker_row(**overrides)
    before = deepcopy(store.rows[JOB_PATH])
    job_ref = store.collection(jobs.FINALIZATION_JOBS_COLLECTION).document('synthetic-job')

    result = jobs.firestore.transactional(sweep._restore_missing_due_marker_txn)(
        store.transaction(), job_ref, NOW - timedelta(hours=24), NOW
    )

    assert result == outcome
    if due_set:
        assert store.rows[JOB_PATH]['reconcile_after_at'] == NOW
        assert store.rows[JOB_PATH]['updated_at'] == NOW
    else:
        assert store.rows[JOB_PATH] == before


def test_due_marker_sweep_skips_a_missing_job_document(store):
    job_ref = store.collection(jobs.FINALIZATION_JOBS_COLLECTION).document('absent-job')

    result = jobs.firestore.transactional(sweep._restore_missing_due_marker_txn)(
        store.transaction(), job_ref, NOW - timedelta(hours=24), NOW
    )

    assert result == 'skipped'
    assert ('conversation_finalization_jobs', 'absent-job') not in store.rows


class _SweepSnapshot:
    def __init__(self, store, job_id, data):
        self._data = deepcopy(data)
        self.id = job_id
        self.reference = store.collection(jobs.FINALIZATION_JOBS_COLLECTION).document(job_id)

    def to_dict(self):
        return deepcopy(self._data)


class _SweepQuery:
    def __init__(self, calls, rows):
        self._calls = calls
        self._rows = rows

    def where(self, field, op, value):
        self._calls.append(('where', field, op, value))
        return self

    def order_by(self, field):
        self._calls.append(('order_by', field))
        return self

    def start_after(self, cursor):
        self._calls.append(('start_after', cursor.id))
        return self

    def limit(self, count):
        self._calls.append(('limit', count))
        self._limit = count
        return self

    def stream(self):
        return iter(self._rows[: getattr(self, '_limit', len(self._rows))])


class _SweepIndexStub:
    """Stands in for the status + created_at query; asserts its shape, not Firestore's ordering."""

    def __init__(self, store, rows_by_status):
        self._store = store
        self._rows_by_status = rows_by_status
        self.calls: list[tuple] = []

    def build(self, collection, filters, *, field_filter_factory):
        self.calls.append(('build', dict(filters)))
        status = filters['status']
        rows = [_SweepSnapshot(self._store, job_id, data) for job_id, data in self._rows_by_status.get(status, [])]
        return _SweepQuery(self.calls, rows)


def test_due_marker_sweep_pages_by_status_and_reports_each_outcome(store, monkeypatch):
    rows = {
        'queued': [
            ('old-unmarked', _due_marker_row(status='queued')),
            ('old-marked', _due_marker_row(status='queued', reconcile_after_at=NOW + timedelta(hours=1))),
            ('recent-unmarked', _due_marker_row(status='queued', created_at=NOW - timedelta(hours=1))),
            ('quiet-unmarked', _due_marker_row(status='queued', kind='listen_quiet_check')),
        ],
        'leased': [('old-leased', _due_marker_row(status='leased', lease_expires_at=NOW - timedelta(minutes=5)))],
    }
    for job_id, data in rows['queued'] + rows['leased']:
        store.rows[(jobs.FINALIZATION_JOBS_COLLECTION, job_id)] = deepcopy(data)
    index = _SweepIndexStub(store, rows)
    monkeypatch.setattr(sweep, 'FINALIZATION_OLDEST_NONTERMINAL_QUERY', index)

    result = sweep.remark_missing_due_markers(now=NOW, limit=50, firestore_client=store)

    assert result == {'remarked': 2, 'skipped': 3, 'error': 0}
    assert store.rows[(jobs.FINALIZATION_JOBS_COLLECTION, 'old-unmarked')]['reconcile_after_at'] == NOW
    assert store.rows[(jobs.FINALIZATION_JOBS_COLLECTION, 'old-leased')]['reconcile_after_at'] == NOW
    assert 'reconcile_after_at' not in store.rows[(jobs.FINALIZATION_JOBS_COLLECTION, 'recent-unmarked')]
    # The age bound lives in the query, on the existing status + created_at index.
    assert ('where', 'created_at', '<=', NOW - timedelta(hours=24)) in index.calls
    assert ('order_by', 'created_at') in index.calls
    cursor_state = store.rows[('conversation_recovery_state', 'due_marker_queued')]
    assert cursor_state['generation'] == 1
    assert cursor_state['resume_after_path'] is None


@pytest.fixture
def stored_audio(store, monkeypatch):
    # StrictFirestore supports the single-photo probe. There are no photos in this fixture.
    monkeypatch.setattr(conversation_terminal_title, 'PHOTO_DESCRIPTION_PROBE_LIMIT', 1)
    monkeypatch.setenv("OMI_ENV_STAGE", "dev")
    store.rows[ROW_PATH[:2]] = {'private_cloud_sync_enabled': True}
    store.rows[ROW_PATH].update(
        source='phone',
        transcript_segments=[],
        photos=[],
        structured={'title': 'Keep', 'overview': 'Notes'},
        record_lane_owner='batch_live_v1',
        server_batch_only=True,
        private_cloud_sync_enabled=True,
        server_batch_audio_start=1.0,
        server_batch_audio_end=9.0,
        server_batch_audio_closed=True,
        has_content=True,
    )
    monkeypatch.setattr(jobs, 'prepare_calendar_probe', lambda *_: lambda _: False)
    return store


def _fail(store):
    return jobs.mark_finalization_dead_letter(JOB_PATH[-1], 52, 56, 5, firestore_client=store)


def _records(store):
    return [row for row in store.rows.values() if row.get('record_content_id')]


@pytest.mark.parametrize('route', ['worker', 'replay', 'queued', 'completed'])
def test_stored_audio_atomic_handoff(stored_audio, route, monkeypatch):
    from utils.observability.recovery_metrics import AUDIO_HANDOFFS

    counts = []
    monkeypatch.setattr(AUDIO_HANDOFFS, 'inc', lambda: counts.append(1))
    store = stored_audio
    if route == 'queued':
        store.rows[JOB_PATH]['status'] = 'queued'
        assert jobs.terminalize_exhausted_requeued_job(
            JOB_PATH[-1],
            expected_status='queued',
            expected_dispatch_generation=52,
            expected_lease_epoch=56,
            firestore_client=store,
        )
    elif route == 'replay':
        assert replay(store)['status'] == 'dead_letter'
    else:
        if route == 'completed':
            store.rows[ROW_PATH]['status'] = 'completed'
        assert _fail(store)
    (record,) = _records(store)
    assert record['state'] == 'record_pending'
    assert record['conversation_id'] == ROW_PATH[-1]
    assert store.rows[ROW_PATH]['structured'] == {'title': 'Keep', 'overview': 'Notes'}
    assert not store.rows[ROW_PATH]['discarded']
    assert not _fail(store)
    record['state'] = 'completed'
    store.rows[JOB_PATH].update(status='leased', finalization_revision=4)
    store.rows[ROW_PATH].update(status='processing', finalization_revision=4)
    assert _fail(store)
    assert _records(store) == [record] and record['state'] == 'completed'
    assert counts == [1]


@pytest.mark.parametrize(
    'change',
    [
        {'deleted': True},
        {'private_cloud_sync_enabled': False},
        {'uses_custom_stt': True},
        {'discarded': True},
        {'sync_batch_session_id': 'live'},
        {'finalization_failure_code': jobs.BATCH_PRIVACY_BLOCKED},
        {'data_protection_level': 'e2ee'},
        {'sync_merged_into': 'other'},
        {'is_locked': True},
        {'finalization_revision': 4},
    ],
)
def test_stored_audio_fences(stored_audio, change):
    stored_audio.rows[ROW_PATH].update(change)
    assert _fail(stored_audio)
    assert not _records(stored_audio)
    if not change.get('discarded'):
        assert not stored_audio.rows[ROW_PATH]['discarded']


@pytest.mark.parametrize('marker', ['account', 'recording', 'opt_out'])
def test_stored_audio_privacy(stored_audio, marker):
    if marker == 'account':
        stored_audio.rows[('account_deletions', ROW_PATH[1])] = {'wipe_status': 'pending'}
    elif marker == 'recording':
        stored_audio.rows[(*ROW_PATH[:2], 'deleted_conversations', ROW_PATH[-1])] = {}
    else:
        stored_audio.rows[ROW_PATH[:2]]['private_cloud_sync_enabled'] = False
    assert _fail(stored_audio)
    assert not _records(stored_audio)
    assert not stored_audio.rows[ROW_PATH]['discarded']


def test_stored_audio_crash_before_commit(stored_audio, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(live, 'register_recording', Mock(side_effect=RuntimeError('interrupted')))
        with pytest.raises(RuntimeError, match='interrupted'):
            _fail(stored_audio)
    assert stored_audio.rows[JOB_PATH]['status'] == 'leased'
    assert replay(stored_audio)['status'] == 'dead_letter'
    assert len(_records(stored_audio)) == 1


@pytest.mark.parametrize('covered', [False, True])
def test_stored_audio_only_discard_after_silence(stored_audio, covered):
    stored_audio.rows[ROW_PATH].update(
        record_projection_revision=2,
        record_transcription_empty=dict(
            version=1,
            projection_revision=2,
            pending_generation=[None, None],
            spans=[dict(start=1, end=9 if covered else 5)],
        ),
    )
    assert _fail(stored_audio)
    row = stored_audio.rows[ROW_PATH]
    assert bool(_records(stored_audio)) is not covered
    assert row['discarded'] is covered
    assert (row['relevance_decision']['reason'] == 'empty_transcript') is covered


def test_stored_audio_read_budget(stored_audio, monkeypatch):
    reads = []
    original = StrictFirestoreDocument.get

    def count(ref, *args, **kwargs):
        reads.append(ref.path[:-1:2])
        return original(ref, *args, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', count)
    assert _fail(stored_audio)
    # Exclude the existing finalizer reads through the attention lookup.
    added = reads[reads.index(('users', 'processing_attention_items')) + 1 :]
    assert added[0] == ('batch_pipeline_dev_jobs',)
    assert len(added) <= 11  # job + registrar and flush privacy checks
    reads.clear()
    stored_audio.rows[JOB_PATH].update(status='leased', finalization_revision=4)
    stored_audio.rows[ROW_PATH].update(status='processing', finalization_revision=4)
    assert _fail(stored_audio)
    assert reads[reads.index(('users', 'processing_attention_items')) + 1 :] == [('batch_pipeline_dev_jobs',)]


def test_stored_audio_byok_abandonment_keeps_without_funding(stored_audio, monkeypatch):
    stored_audio.rows[JOB_PATH].update(requires_byok=True, status='blocked_byok')
    monkeypatch.setattr(conversation_terminal_title, 'calendar_retains', lambda *_: False)
    result = jobs.abandon_byok_finalization_job(
        JOB_PATH[-1],
        expected_status='blocked_byok',
        expected_dispatch_generation=52,
        expected_lease_epoch=56,
        abandoned_after=timedelta(hours=1),
        firestore_client=stored_audio,
    )
    assert result['status'] == 'abandoned'
    assert not stored_audio.rows[ROW_PATH]['discarded']
    assert not _records(stored_audio)


def test_stored_audio_registration_refusal_is_terminal(stored_audio, monkeypatch):
    refused = Mock(return_value=False)
    monkeypatch.setattr(live, 'register_recording', refused)
    assert _fail(stored_audio)
    assert not _fail(stored_audio)
    refused.assert_called_once()
    assert not _records(stored_audio)


def test_stored_audio_handoff_kill_switch(stored_audio, monkeypatch):
    monkeypatch.setenv('FINALIZATION_DEAD_LETTER_AUDIO_HANDOFF_ENABLED', 'false')
    assert _fail(stored_audio)
    assert stored_audio.rows[JOB_PATH]['status'] == 'dead_letter'
    assert not _records(stored_audio)
    assert not stored_audio.rows[ROW_PATH]['discarded']


@pytest.mark.parametrize('recording', [True, False])
def test_stored_audio_handoff_settles_a_recording_as_finished(stored_audio, recording):
    if recording:
        stored_audio.rows[ROW_PATH]['recording'] = True
    assert _fail(stored_audio)
    assert len(_records(stored_audio)) == 1
    row = stored_audio.rows[ROW_PATH]
    assert row['status'] == 'completed'
    assert policy.transcription_failed(row) is not recording
    assert not (recording and row.get('summary_retryable'))
    assert any('processing_attention_items' in path for path in stored_audio.rows) is not recording


def test_refused_recording_still_reads_as_failed(stored_audio):
    stored_audio.rows[ROW_PATH].update(recording=True)
    stored_audio.rows[ROW_PATH[:2]]['private_cloud_sync_enabled'] = False
    assert _fail(stored_audio)
    assert policy.transcription_failed(stored_audio.rows[ROW_PATH])


@pytest.mark.parametrize(
    ('landed', 'kept'),
    [
        ({}, True),
        ({'record_projection_revision': 1}, True),  # one unit, not all
        ({'record_units_landed_seal_at': 640.0}, True),  # an older seal
        ({'record_projection_revision': 2, 'record_units_landed_seal_at': 700.0}, False),
    ],
)
def test_filler_waits_until_every_stored_unit_has_landed(stored_audio, landed, kept):
    row = stored_audio.rows[ROW_PATH]
    row['transcript_segments'] = [{'text': 'Yeah.', 'start': 1, 'end': 2, 'is_user': True, 'speaker': 'SPEAKER_00'}]
    row.update(record_sealed_at=700.0, **landed)
    assert _fail(stored_audio)
    assert stored_audio.rows[ROW_PATH]['discarded'] is not kept
    assert len(_records(stored_audio)) == int(kept)
