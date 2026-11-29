"""SCA-5312 ramp readback: one arm-labelled count per committed terminal quiet-check decision."""

from copy import deepcopy

import pytest
from google.api_core import exceptions
from prometheus_client import CollectorRegistry, Counter

from config import refactor_modes
from config.policy.batch import cohort_bucket
from tests.unit import test_conversation_quiet_finalization as quiet_tests

checks = quiet_tests.checks
quiet_store = quiet_tests.store
JOB_ID = checks.quiet_check_id('synthetic', 'old')
SALT = refactor_modes.WAVE2_COHORT_SALT


@pytest.fixture
def outcomes(monkeypatch):
    registry = CollectorRegistry()
    counter = Counter(
        'omi_lifecycle_v2_quiet_outcomes_total', 'test copy', ['arm', 'outcome', 'reader'], registry=registry
    )
    monkeypatch.setattr(checks, 'LIFECYCLE_V2_QUIET_OUTCOMES', counter)
    monkeypatch.delenv('LIFECYCLE_V2_MODE_SERVE_PERCENT', raising=False)
    monkeypatch.setenv('K_SERVICE', 'backend-sync')

    def samples():
        return {
            (s.labels['arm'], s.labels['outcome'], s.labels['reader']): s.value
            for metric in registry.collect()
            for s in metric.samples
            if s.name.endswith('_total')
        }

    return samples


def _arm(uid='synthetic', percent=1.0):
    return 'cohort' if cohort_bucket(uid, SALT) < percent else 'control'


def _content_terminal(store, monkeypatch):
    quiet_tests.quiet.arm('synthetic', 'old', 120, firestore_client=store)
    store.rows[quiet_tests.ROW]['status'] = 'completed'
    quiet_tests._advance(monkeypatch, 361)


def _empty_row(store):
    store.rows[quiet_tests.ROW].update(
        has_content=False, transcript_segments=[], record_lane_owner='batch_live_v1', server_batch_audio_received=None
    )


def _contended(store, monkeypatch, *, aborts, attempts=2):
    """Only the evaluator's transaction is contended; an aborted commit applies nothing."""
    original = store.transaction
    created = []

    def transaction(*args, **kwargs):
        tx = original(*args, **kwargs)
        created.append(tx)
        if len(created) > 1:
            return tx
        tx._max_attempts = attempts
        state = {'aborts': aborts, 'rows': None}
        begin = tx._begin

        def _begin(retry_id=None):
            state['rows'] = deepcopy(store.rows)
            begin(retry_id)

        def _commit():
            if state['aborts']:
                state['aborts'] -= 1
                store.rows.clear()
                store.rows.update(state['rows'])
                tx.has_written = False
                raise exceptions.Aborted('synthetic contention')

        tx._begin = _begin
        tx._commit = _commit
        return tx

    monkeypatch.setattr(store, 'transaction', transaction)
    return created


def test_content_retirement_counts_once(quiet_store, monkeypatch, outcomes):
    _content_terminal(quiet_store, monkeypatch)
    result = checks.evaluate_quiet_check(JOB_ID, 1, firestore_client=quiet_store)
    assert result['status'] == 'done' and result['reason'] != 'no_content'
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {(_arm(), 'content', 'backend-sync'): 1.0}


def test_empty_retirement_counts_empty(quiet_store, monkeypatch, outcomes):
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'off')
    _empty_row(quiet_store)
    quiet_tests.quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)
    assert checks.evaluate_quiet_check(JOB_ID, 1, firestore_client=quiet_store) == {
        'status': 'done',
        'reason': 'no_content',
    }
    # LIFECYCLE_V2_MODE=off still carries the planned arm.
    assert outcomes() == {(_arm(), 'empty', 'backend-sync'): 1.0}


def test_empty_park_exit_counts_empty(quiet_store, monkeypatch, outcomes):
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    quiet_store.rows[quiet_tests.ROW].update(
        has_content=False,
        transcript_segments=[],
        record_lane_owner='batch_live_v1',
        server_batch_only=True,
        server_batch_audio_closed=True,
        server_batch_audio_received=False,
    )
    del quiet_store.rows[quiet_tests.SESSION]
    quiet_tests.quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)
    result = checks.evaluate_quiet_check(JOB_ID, 1, firestore_client=quiet_store)
    assert result == {'status': 'done', 'reason': 'operator_review', 'exit': 'record_orphan_repair'}
    assert outcomes() == {(_arm(), 'empty', 'backend-sync'): 1.0}


def test_non_terminal_outcomes_are_not_counted(quiet_store, monkeypatch, outcomes):
    quiet_tests.quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 120)
    assert checks.evaluate_quiet_check(JOB_ID, 1, firestore_client=quiet_store)['status'] == 'deferred'
    assert checks.evaluate_quiet_check(JOB_ID, 1, firestore_client=quiet_store) == {'status': 'stale'}
    quiet_store.rows[quiet_tests.ROW].update(finalization_engine='go', finalization_owner_epoch=1)
    quiet_tests._advance(monkeypatch, 361)
    result = checks.evaluate_quiet_check(
        JOB_ID, quiet_tests._job(quiet_store)['dispatch_generation'], firestore_client=quiet_store
    )
    assert result == {'status': 'done', 'reason': 'finalization_owned_elsewhere'}
    assert outcomes() == {}


def test_retried_transaction_counts_the_committed_attempt_once(quiet_store, monkeypatch, outcomes):
    _content_terminal(quiet_store, monkeypatch)
    created = _contended(quiet_store, monkeypatch, aborts=1)
    result = checks.evaluate_quiet_check(JOB_ID, 1, firestore_client=quiet_store)
    assert result['status'] == 'done'
    assert len(created) == 1  # one transaction, two attempts, no repair transaction
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {(_arm(), 'content', 'backend-sync'): 1.0}


def test_uncommitted_transaction_is_not_counted(quiet_store, monkeypatch, outcomes):
    _content_terminal(quiet_store, monkeypatch)
    _contended(quiet_store, monkeypatch, aborts=2)
    with pytest.raises(ValueError):
        checks.evaluate_quiet_check(JOB_ID, 1, firestore_client=quiet_store)
    assert outcomes() == {}


def test_telemetry_failure_never_changes_the_decision(quiet_store, monkeypatch, outcomes):
    _content_terminal(quiet_store, monkeypatch)

    def broken(*args, **kwargs):
        raise RuntimeError('synthetic telemetry failure')

    monkeypatch.setattr(checks, 'planned_cohort', broken)
    result = checks.evaluate_quiet_check(JOB_ID, 1, firestore_client=quiet_store)
    assert result['status'] == 'done'
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {}


@pytest.mark.parametrize(
    ('env', 'reader'),
    [
        ({'K_SERVICE': 'backend'}, 'backend'),
        ({'K_SERVICE': 'backend-sync-backfill'}, 'backend-sync-backfill'),
        ({'K_SERVICE': 'backend-integration'}, 'backend-integration'),
        ({'DD_SERVICE': 'pusher'}, 'pusher'),
        ({'DD_SERVICE': 'backend-listen'}, 'backend-listen'),
        ({'K_SERVICE': 'synthetic-unknown-service'}, 'other'),
        ({}, 'other'),
    ],
)
def test_reader_is_a_closed_set(monkeypatch, outcomes, env, reader):
    monkeypatch.delenv('K_SERVICE', raising=False)
    monkeypatch.delenv('DD_SERVICE', raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    checks.record_quiet_outcome('synthetic', 'no_content')
    assert outcomes() == {(_arm(), 'empty', reader): 1.0}


def test_labels_carry_no_identity(monkeypatch, outcomes):
    monkeypatch.setenv('LIFECYCLE_V2_MODE_SERVE_PERCENT', '100')
    for index in range(50):
        checks.record_quiet_outcome(f'synthetic-{index}', 'no_content' if index % 2 else 'not_in_progress')
    assert outcomes() == {('cohort', 'empty', 'backend-sync'): 25.0, ('cohort', 'content', 'backend-sync'): 25.0}


UIDS = [f'synthetic-uid-{index}' for index in range(2000)]


@pytest.mark.parametrize('raw', [None, '', '0', '-1', '101', 'nan', 'inf', 'bad'])
def test_planned_cohort_falls_back_to_the_first_step(raw):
    env = {} if raw is None else {'LIFECYCLE_V2_MODE_SERVE_PERCENT': raw}
    planned = [
        refactor_modes.planned_cohort('LIFECYCLE_V2_MODE', uid, planned_percent=1.0, environ=env) for uid in UIDS
    ]
    assert planned == [cohort_bucket(uid, SALT) < 1.0 for uid in UIDS]
    assert 0 < sum(planned) < 100


@pytest.mark.parametrize('percent', ['1', '10', '100'])
def test_planned_cohort_is_the_serving_cohort_at_every_step(percent):
    env = {'LIFECYCLE_V2_MODE': 'shadow', 'LIFECYCLE_V2_MODE_SERVE_PERCENT': percent}
    for uid in UIDS:
        assert refactor_modes.planned_cohort(
            'LIFECYCLE_V2_MODE', uid, planned_percent=1.0, environ=env
        ) == refactor_modes.serving_for('LIFECYCLE_V2_MODE', uid, environ=env)


def test_planned_cohort_ignores_mode_and_missing_uid():
    env = {'LIFECYCLE_V2_MODE': 'off', 'LIFECYCLE_V2_MODE_SERVE_PERCENT': '100'}
    assert refactor_modes.planned_cohort('LIFECYCLE_V2_MODE', 'synthetic', planned_percent=1.0, environ=env)
    assert not refactor_modes.planned_cohort('LIFECYCLE_V2_MODE', '', planned_percent=100.0, environ=env)


# Most terminal decisions leave evaluate() as ready/empty_ready and retire in run():
# the SERVER_RECOVERY intent commit or the empty deletion. Both arms must count them.


def test_committed_content_admission_counts_once(quiet_store, monkeypatch, outcomes):
    quiet_tests.quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)
    assert quiet_tests.quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'queued'
    assert quiet_store.rows[quiet_tests.ROW]['status'] == 'processing'
    assert outcomes() == {(_arm(), 'content', 'backend-sync'): 1.0}
    # A Cloud Tasks redelivery of the same generation is stale and adds nothing.
    assert quiet_tests.quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'stale'
    assert outcomes() == {(_arm(), 'content', 'backend-sync'): 1.0}
    # This fixture skips the post-commit retirement, as a failed
    # stop_quiet_check_for_conversation would: the successor still waits. It
    # retires on the processing row's refusal and must not count it again.
    successor = quiet_tests._job(quiet_store)['dispatch_generation']
    assert quiet_tests._job(quiet_store)['status'] == 'waiting_quiet'
    assert quiet_tests.quiet.run(JOB_ID, successor, firestore_client=quiet_store) == 'done'
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {(_arm(), 'content', 'backend-sync'): 1.0}


def test_refused_admission_is_not_terminal(quiet_store, monkeypatch, outcomes):
    quiet_tests.quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)
    monkeypatch.setattr(
        quiet_tests.lifecycle,
        'request_finalization',
        lambda *a, **k: {'status': 'deferred', 'job_id': None, 'route': 'noop'},
    )
    assert quiet_tests.quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'deferred'
    assert outcomes() == {}


@pytest.mark.parametrize(
    ('deleted', 'exit_enabled', 'counted'), [(True, False, 1.0), (False, True, 1.0), (False, False, None)]
)
def test_empty_deletion_counts_empty(quiet_store, monkeypatch, outcomes, deleted, exit_enabled, counted):
    _empty_row(quiet_store)
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', str(exit_enabled).lower())
    quiet_tests.quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)
    monkeypatch.setattr(quiet_tests.lifecycle, 'delete_empty_recording_conversation', lambda *a, **k: deleted)
    result = quiet_tests.quiet.run(JOB_ID, 1, firestore_client=quiet_store)
    assert result == ('empty_deleted' if deleted else 'deferred')
    assert outcomes() == ({(_arm(), 'empty', 'backend-sync'): counted} if counted else {})


@pytest.mark.parametrize('changed', [False, True])
def test_repair_handoff_lost_to_a_successor_is_not_counted(quiet_store, monkeypatch, outcomes, changed):
    # A slow empty-deletion attempt overlaps its dispatched successor: the
    # successor advances dispatch_generation first, so this worker's fenced
    # retirement is a no-op and it must not count a terminal it did not take.
    _empty_row(quiet_store)
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    quiet_tests.quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)

    def slow_delete(*a, **k):
        job = quiet_tests._job(quiet_store)
        job['dispatch_generation'] = int(job['dispatch_generation']) + 1
        if changed:
            raise quiet_tests.quiet.EmptyExitChanged()
        return False

    monkeypatch.setattr(quiet_tests.lifecycle, 'delete_empty_recording_conversation', slow_delete)
    assert quiet_tests.quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'deferred'
    assert quiet_tests._job(quiet_store)['status'] != 'quiet_done'
    assert outcomes() == {}


@pytest.mark.parametrize('generation_matches', [True, False])
def test_stop_quiet_check_reports_whether_it_retired(quiet_store, monkeypatch, generation_matches):
    quiet_tests.quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    generation = quiet_tests._job(quiet_store)['dispatch_generation']
    retired = checks.stop_quiet_check(
        JOB_ID, generation if generation_matches else generation + 1, firestore_client=quiet_store
    )
    assert retired is generation_matches
    assert (quiet_tests._job(quiet_store)['status'] == 'quiet_done') is generation_matches


def test_repair_handoff_after_a_concurrent_deletion_is_not_counted(quiet_store, monkeypatch, outcomes):
    # Two overlapping workers evaluate the same empty row. The first deletes it,
    # which retires the latest generation; the second finds no row and takes
    # the repair handoff. The generation fence passes, but the check is already
    # quiet_done, so only the deletion counts.
    _empty_row(quiet_store)
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    quiet_tests.quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)

    def deleted_by_the_other_worker(*a, **k):
        quiet_tests._job(quiet_store)['status'] = 'quiet_done'
        return False

    monkeypatch.setattr(quiet_tests.lifecycle, 'delete_empty_recording_conversation', deleted_by_the_other_worker)
    assert quiet_tests.quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'deferred'
    assert outcomes() == {}


def test_stop_quiet_check_on_an_already_retired_check_reports_no_transition(quiet_store):
    quiet_tests.quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    generation = quiet_tests._job(quiet_store)['dispatch_generation']
    assert checks.stop_quiet_check(JOB_ID, generation, firestore_client=quiet_store) is True
    assert checks.stop_quiet_check(JOB_ID, generation, firestore_client=quiet_store) is False
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
