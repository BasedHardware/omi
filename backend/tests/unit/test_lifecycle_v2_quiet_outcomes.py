"""SCA-5312 ramp readback: one arm-labelled count per committed terminal quiet-check decision.

The single counting point is the committed transition of the quiet check into
``quiet_done``: whichever write wins it counts, when its caller names the outcome.
"""

from copy import deepcopy
from unittest.mock import MagicMock

import pytest
from google.api_core import exceptions
from prometheus_client import CollectorRegistry, Counter

from config import refactor_modes
from config.policy.batch import cohort_bucket
from database import quiet_check_retirement as retirement
from tests.unit import test_conversation_quiet_finalization as quiet_tests

checks = quiet_tests.checks
jobs = quiet_tests.jobs
lifecycle = quiet_tests.lifecycle
quiet = quiet_tests.quiet
quiet_store = quiet_tests.store
JOB_ID = checks.quiet_check_id('synthetic', 'old')
SALT = refactor_modes.WAVE2_COHORT_SALT


@pytest.fixture
def outcomes(monkeypatch):
    registry = CollectorRegistry()
    counter = Counter(
        'omi_lifecycle_v2_quiet_outcomes_total', 'test copy', ['arm', 'outcome', 'reader'], registry=registry
    )
    monkeypatch.setattr(retirement, 'LIFECYCLE_V2_QUIET_OUTCOMES', counter)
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
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    store.rows[quiet_tests.ROW]['status'] = 'completed'
    quiet_tests._advance(monkeypatch, 361)


def _empty_row(store):
    store.rows[quiet_tests.ROW].update(
        has_content=False, transcript_segments=[], record_lane_owner='batch_live_v1', server_batch_audio_received=None
    )


def _contended(store, monkeypatch, *, aborts, attempts=2):
    """Only the first transaction is contended; an aborted commit applies nothing."""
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
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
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
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)
    result = checks.evaluate_quiet_check(JOB_ID, 1, firestore_client=quiet_store)
    assert result == {'status': 'done', 'reason': 'operator_review', 'exit': 'record_orphan_repair'}
    assert outcomes() == {(_arm(), 'empty', 'backend-sync'): 1.0}


def test_non_terminal_outcomes_are_not_counted(quiet_store, monkeypatch, outcomes):
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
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

    monkeypatch.setattr(retirement, 'planned_cohort', broken)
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
    checks.record_quiet_outcome('synthetic', 'empty')
    assert outcomes() == {(_arm(), 'empty', reader): 1.0}


def test_labels_carry_no_identity(monkeypatch, outcomes):
    monkeypatch.setenv('LIFECYCLE_V2_MODE_SERVE_PERCENT', '100')
    for index in range(50):
        checks.record_quiet_outcome(f'synthetic-{index}', 'empty' if index % 2 else 'content')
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
# the SERVER_RECOVERY intent's post-commit retirement or the empty deletion's.
# Both arms must count them, once, at whichever retirement wins the transition.


def _with_post_commit_retirement(store, monkeypatch):
    """The quiet fixture skips the intent's post-commit retirement; restore the production one."""
    create = jobs.create_or_get_finalization_intent

    def create_and_retire(uid, conversation_id, **kwargs):
        intent = create(uid, conversation_id, **kwargs)
        jobs.retire_quiet_check_after_intent(
            uid, conversation_id, intent, quiet_outcome=kwargs.get('quiet_outcome'), firestore_client=store
        )
        return intent

    monkeypatch.setattr(jobs, 'create_or_get_finalization_intent', create_and_retire)


def test_committed_content_admission_counts_once(quiet_store, monkeypatch, outcomes):
    _with_post_commit_retirement(quiet_store, monkeypatch)
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)
    assert quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'queued'
    assert quiet_store.rows[quiet_tests.ROW]['status'] == 'processing'
    # The intent's own retirement took the transition and counted it.
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {(_arm(), 'content', 'backend-sync'): 1.0}
    # A Cloud Tasks redelivery of either generation is stale and adds nothing.
    assert quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'stale'
    assert quiet.run(JOB_ID, 2, firestore_client=quiet_store) == 'stale'
    assert outcomes() == {(_arm(), 'content', 'backend-sync'): 1.0}


def test_failed_admission_retirement_counts_at_the_successor(quiet_store, monkeypatch, outcomes):
    # The bare fixture skips the post-commit retirement, as a failed
    # stop_quiet_check_for_conversation would: nothing has taken the transition
    # yet, so nothing is counted until the successor retires the processing row.
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)
    assert quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'queued'
    assert quiet_tests._job(quiet_store)['status'] == 'waiting_quiet'
    assert outcomes() == {}
    successor = quiet_tests._job(quiet_store)['dispatch_generation']
    assert quiet.run(JOB_ID, successor, firestore_client=quiet_store) == 'done'
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {(_arm(), 'content', 'backend-sync'): 1.0}
    assert quiet.run(JOB_ID, successor, firestore_client=quiet_store) == 'stale'
    assert outcomes() == {(_arm(), 'content', 'backend-sync'): 1.0}


def test_refused_admission_is_not_terminal(quiet_store, monkeypatch, outcomes):
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)
    monkeypatch.setattr(
        lifecycle,
        'request_finalization',
        lambda *a, **k: {'status': 'deferred', 'job_id': None, 'route': 'noop'},
    )
    assert quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'deferred'
    assert outcomes() == {}


@pytest.mark.parametrize(
    ('intent', 'counted'),
    [
        ({'job_id': 'synthetic-job', 'status': 'queued'}, True),
        ({'job_id': 'synthetic-job', 'status': 'completed'}, False),
        ({'job_id': None, 'status': 'missing'}, False),
        ({'job_id': None, 'status': 'refused_active_recording_session'}, False),
    ],
)
def test_only_an_admitted_intent_counts_its_retirement(quiet_store, outcomes, intent, counted):
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_store.rows[quiet_tests.ROW]['status'] = 'processing'
    jobs.retire_quiet_check_after_intent(
        'synthetic', 'old', intent, quiet_outcome='content', firestore_client=quiet_store
    )
    # The retirement write happens either way; only the count is gated.
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == ({(_arm(), 'content', 'backend-sync'): 1.0} if counted else {})
    jobs.retire_quiet_check_after_intent(
        'synthetic', 'old', intent, quiet_outcome='content', firestore_client=quiet_store
    )
    assert outcomes() == ({(_arm(), 'content', 'backend-sync'): 1.0} if counted else {})


def test_intent_commit_hands_its_outcome_to_the_retirement(monkeypatch):
    intent = {'job_id': 'synthetic-job', 'status': 'queued', 'created': False}
    monkeypatch.setattr(jobs.transcript_pointer, 'run_preloaded_operation', lambda *a, **k: intent)
    retired = []
    monkeypatch.setattr(jobs, 'retire_quiet_check_after_intent', lambda *a, **k: retired.append((a, k)))
    client = MagicMock()
    for outcome in ('content', None):
        assert (
            jobs.create_or_get_finalization_intent(
                'synthetic',
                'old',
                requires_byok=False,
                finalization_admission=lambda row: {},
                firestore_client=client,
                **({'quiet_outcome': outcome} if outcome else {}),
            )
            is intent
        )
    assert retired == [
        (('synthetic', 'old', intent), {'quiet_outcome': 'content', 'firestore_client': client}),
        (('synthetic', 'old', intent), {'quiet_outcome': None, 'firestore_client': client}),
    ]


@pytest.mark.parametrize(
    ('deleted', 'exit_enabled', 'counted'), [(True, False, 1.0), (False, True, 1.0), (False, False, None)]
)
def test_run_retirement_counts_empty_when_it_takes_the_transition(
    quiet_store, monkeypatch, outcomes, deleted, exit_enabled, counted
):
    # The deletion is stubbed, so its internal retirement never runs (as if it
    # failed after the delete committed): run()'s own fenced retirement takes
    # the transition, after a deletion or as the repair handoff.
    _empty_row(quiet_store)
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', str(exit_enabled).lower())
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)
    calls = []

    def delete(*a, **k):
        calls.append(k)
        return deleted

    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', delete)
    result = quiet.run(JOB_ID, 1, firestore_client=quiet_store)
    assert result == ('empty_deleted' if deleted else 'deferred')
    assert calls[0]['quiet_outcome'] == 'empty'
    assert outcomes() == ({(_arm(), 'empty', 'backend-sync'): counted} if counted else {})


@pytest.fixture
def real_deletion(quiet_store, monkeypatch):
    """Drive the production deletion and retirement; stub only external cleanup."""
    from database import recording_sessions
    from utils.conversations import typesense_index

    quiet_store.rows[quiet_tests.ROW].update(has_content=False, transcript_segments=[])
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    monkeypatch.setattr(recording_sessions, 'invalidate_people_stats_cache', lambda *a, **k: None)
    monkeypatch.setattr(typesense_index, 'delete_conversation_index_doc', lambda *a, **k: None)
    monkeypatch.setattr(lifecycle, 'count_retained_raw_conversation_objects', lambda *a, **k: 0)
    photos = []
    monkeypatch.setattr(lifecycle.conversations_db, 'delete_conversation_photos', lambda *a: photos.append(a))
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)
    return photos


def test_real_empty_deletion_counts_once(quiet_store, outcomes, real_deletion):
    assert quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'empty_deleted'
    assert quiet_tests.ROW not in quiet_store.rows
    assert real_deletion == [('synthetic', 'old')]
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {(_arm(), 'empty', 'backend-sync'): 1.0}
    # The reserved successor and a redelivery are stale.
    assert quiet.run(JOB_ID, 2, firestore_client=quiet_store) == 'stale'
    assert quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'stale'
    assert outcomes() == {(_arm(), 'empty', 'backend-sync'): 1.0}


def test_post_delete_cleanup_raising_still_counts_once(quiet_store, monkeypatch, outcomes, real_deletion):
    def broken(*a):
        raise RuntimeError('synthetic photo cleanup failure')

    monkeypatch.setattr(lifecycle.conversations_db, 'delete_conversation_photos', broken)
    with pytest.raises(RuntimeError):
        quiet.run(JOB_ID, 1, firestore_client=quiet_store)
    # The delete and its retirement committed before cleanup raised.
    assert quiet_tests.ROW not in quiet_store.rows
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {(_arm(), 'empty', 'backend-sync'): 1.0}
    # The task retries: its redelivery and the successor find quiet_done.
    assert quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'stale'
    assert quiet.run(JOB_ID, 2, firestore_client=quiet_store) == 'stale'
    assert outcomes() == {(_arm(), 'empty', 'backend-sync'): 1.0}


@pytest.mark.parametrize('deleter_retires_first', [True, False])
def test_successor_repair_handoff_racing_a_deletion_counts_once(
    quiet_store, monkeypatch, outcomes, real_deletion, deleter_retires_first
):
    # Worker A (generation 1) dispatches its successor B (generation 2) and
    # starts a slow deletion. B evaluates the still-present row, then A's delete
    # commits, so B's deletion finds no row and B takes the repair handoff.
    # Either A's post-commit retirement or B's handoff wins the transition.
    from database import recording_sessions

    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    real_delete = lifecycle.delete_empty_recording_conversation
    real_retire = recording_sessions.stop_quiet_check_for_conversation
    late_retirements = []

    def late_retire(*a, **k):
        late_retirements.append((a, k))  # A's retirement lands after B's handoff.
        return False

    def worker_b_deletes(*b_args, **b_kwargs):
        # A's delete commits now, between B's evaluation and B's own deletion.
        if not deleter_retires_first:
            monkeypatch.setattr(recording_sessions, 'stop_quiet_check_for_conversation', late_retire)
        assert real_delete(*a_call['args'], **a_call['kwargs']) is True
        monkeypatch.setattr(recording_sessions, 'stop_quiet_check_for_conversation', real_retire)
        return real_delete(*b_args, **b_kwargs)  # The row is gone: False, so B hands off.

    a_call = {}

    def worker_a_deletes(*a_args, **a_kwargs):
        a_call.update(args=a_args, kwargs=a_kwargs)
        monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', worker_b_deletes)
        assert quiet.run(JOB_ID, 2, firestore_client=quiet_store) == 'deferred'  # B, the dispatched successor
        for args, kwargs in late_retirements:
            assert real_retire(*args, **kwargs)  # It writes, but the check was already quiet_done.
        return True

    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', worker_a_deletes)
    assert quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'empty_deleted'
    assert len(late_retirements) == (0 if deleter_retires_first else 1)
    assert quiet_tests.ROW not in quiet_store.rows
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {(_arm(), 'empty', 'backend-sync'): 1.0}


@pytest.mark.parametrize('changed', [False, True])
def test_repair_handoff_lost_to_a_successor_is_not_counted(quiet_store, monkeypatch, outcomes, changed):
    # A slow empty-deletion attempt overlaps its dispatched successor: the
    # successor advances dispatch_generation first, so this worker's fenced
    # retirement is a no-op and it must not count a terminal it did not take.
    _empty_row(quiet_store)
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)

    def slow_delete(*a, **k):
        job = quiet_tests._job(quiet_store)
        job['dispatch_generation'] = int(job['dispatch_generation']) + 1
        if changed:
            raise quiet.EmptyExitChanged()
        return False

    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', slow_delete)
    assert quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'deferred'
    assert quiet_tests._job(quiet_store)['status'] != 'quiet_done'
    assert outcomes() == {}


@pytest.mark.parametrize('generation_matches', [True, False])
def test_stop_quiet_check_reports_whether_it_retired(quiet_store, outcomes, generation_matches):
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    generation = quiet_tests._job(quiet_store)['dispatch_generation']
    retired = checks.stop_quiet_check(
        JOB_ID,
        generation if generation_matches else generation + 1,
        firestore_client=quiet_store,
        quiet_outcome='empty',
    )
    assert retired is generation_matches
    assert (quiet_tests._job(quiet_store)['status'] == 'quiet_done') is generation_matches
    assert outcomes() == ({(_arm(), 'empty', 'backend-sync'): 1.0} if generation_matches else {})


def test_repair_handoff_after_a_concurrent_deletion_is_not_counted(quiet_store, monkeypatch, outcomes):
    # Two overlapping workers evaluate the same empty row. The first deletes it
    # and its retirement takes (and counts) the transition, simulated here by
    # setting quiet_done; the second finds no row and takes the repair handoff.
    # The generation fence passes, but the check is already quiet_done.
    _empty_row(quiet_store)
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_tests._advance(monkeypatch, 301)

    def deleted_by_the_other_worker(*a, **k):
        quiet_tests._job(quiet_store)['status'] = 'quiet_done'
        return False

    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', deleted_by_the_other_worker)
    assert quiet.run(JOB_ID, 1, firestore_client=quiet_store) == 'deferred'
    assert outcomes() == {}


def test_stop_quiet_check_on_an_already_retired_check_reports_no_transition(quiet_store, outcomes):
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    generation = quiet_tests._job(quiet_store)['dispatch_generation']
    assert checks.stop_quiet_check(JOB_ID, generation, firestore_client=quiet_store, quiet_outcome='empty') is True
    assert checks.stop_quiet_check(JOB_ID, generation, firestore_client=quiet_store, quiet_outcome='empty') is False
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {(_arm(), 'empty', 'backend-sync'): 1.0}


def test_unlabelled_retirements_are_not_counted(quiet_store, outcomes):
    # Lifecycle commits that are not a quiet decision (merges, user deletes,
    # account fences, size holds) retire without naming an outcome.
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_store.rows[quiet_tests.ROW]['status'] = 'completed'
    assert retirement.stop_quiet_check_for_conversation('synthetic', 'old', firestore_client=quiet_store)
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {}


def test_conversation_retirement_counts_only_a_real_transition(quiet_store, outcomes):
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_store.rows[quiet_tests.ROW]['status'] = 'processing'
    # A malformed quiet_done that still carries its due index is re-retired, not counted.
    quiet_tests._job(quiet_store)['status'] = 'quiet_done'
    assert retirement.stop_quiet_check_for_conversation(
        'synthetic', 'old', firestore_client=quiet_store, quiet_outcome='content'
    )
    assert outcomes() == {}


@pytest.mark.parametrize('retirement_kind', ['conversation', 'generation'])
def test_retried_retirement_counts_the_committed_attempt_once(quiet_store, monkeypatch, outcomes, retirement_kind):
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_store.rows[quiet_tests.ROW]['status'] = 'processing'
    generation = quiet_tests._job(quiet_store)['dispatch_generation']
    created = _contended(quiet_store, monkeypatch, aborts=1)
    if retirement_kind == 'conversation':
        assert retirement.stop_quiet_check_for_conversation(
            'synthetic', 'old', firestore_client=quiet_store, quiet_outcome='content'
        )
    else:
        assert checks.stop_quiet_check(JOB_ID, generation, firestore_client=quiet_store, quiet_outcome='content')
    assert len(created) == 1  # one transaction, two attempts
    assert quiet_tests._job(quiet_store)['status'] == 'quiet_done'
    assert outcomes() == {(_arm(), 'content', 'backend-sync'): 1.0}


def test_uncommitted_retirement_is_not_counted(quiet_store, monkeypatch, outcomes):
    quiet.arm('synthetic', 'old', 120, firestore_client=quiet_store)
    quiet_store.rows[quiet_tests.ROW]['status'] = 'processing'
    _contended(quiet_store, monkeypatch, aborts=2)
    # The post-commit cleanup swallows the failure and leaves the replay backstop.
    assert not retirement.stop_quiet_check_for_conversation(
        'synthetic', 'old', firestore_client=quiet_store, quiet_outcome='content'
    )
    assert quiet_tests._job(quiet_store)['status'] == 'waiting_quiet'
    assert outcomes() == {}
