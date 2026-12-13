"""Speaker resolution's time limit: a ceiling that never takes time from notes or slows an End."""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.unit.test_conversation_speaker_resolution_stage import _conversation, empty_manual_receipt, env  # noqa: F401
from tests.unit.test_reliability_experiment_fast_end_feedback import passes, row  # noqa: F401
from tests.unit import test_duplicate_capture_policy as finalization
from tests.unit.test_duplicate_capture_policy import harness  # noqa: F401
from utils import processing_backlog_worker as worker
from utils.conversations import speaker_budget
from utils.conversations import speaker_resolution as stage
from utils.conversations import summary_auto_retry as sweep
from utils.conversations import finalizer
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.v3 import pass_budget, service
from utils.other.request_deadline import reset_request_deadline, set_request_deadline

ENV = 'CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS'


@pytest.mark.parametrize(
    'raw, expected',
    [
        (None, 45.0),
        ('', 45.0),
        ('  ', 45.0),
        ('abc', 45.0),
        ('nan', 45.0),
        ('inf', 45.0),
        ('-1', 45.0),
        ('301', 45.0),
        ('1200', 45.0),
        ('1e9', 45.0),
        ('0', 0.0),
        ('120', 120.0),
        (' 120 ', 120.0),
        ('300', 300.0),
    ],
)
def test_an_empty_broken_or_out_of_range_value_falls_back_to_45_instead_of_failing(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, raw)
    assert speaker_budget.configured_seconds() == expected


def test_a_bad_value_is_recorded_as_a_fallback_on_every_run(monkeypatch):
    recorded = Mock()
    monkeypatch.setattr(speaker_budget, 'record_fallback', recorded)
    monkeypatch.setenv(ENV, '120')
    speaker_budget.configured_seconds()
    assert recorded.call_count == 0
    monkeypatch.setenv(ENV, 'abc')
    speaker_budget.configured_seconds()
    speaker_budget.configured_seconds()
    assert recorded.call_count == 2
    assert recorded.call_args.kwargs['reason'] == 'config_incomplete'


def limit(monkeypatch, configured, path='other', pass_left=None, request_left=None, budget_seconds=None):
    monkeypatch.setenv(ENV, configured)
    now = time.monotonic()
    tokens = []
    with speaker_budget.path(path):
        if request_left is not None:
            tokens.append(set_request_deadline(request_left))
        try:
            if pass_left is None:
                return speaker_budget.limit_seconds(now, budget_seconds)
            with pass_budget.limit():
                pass_budget._budget.get().deadline = now + pass_left  # pyright: ignore[reportPrivateUsage]
                return speaker_budget.limit_seconds(now, budget_seconds)
        finally:
            for token in tokens:
                reset_request_deadline(token)


def test_without_the_setting_every_path_keeps_45(monkeypatch):
    for path in ('end', 'summary', 'finalization', 'other'):
        assert limit(monkeypatch, '45', path, pass_left=115) == 45
        assert limit(monkeypatch, '45', path) == 45


def test_120_applies_only_to_work_nobody_waits_on(monkeypatch):
    assert limit(monkeypatch, '120', 'backfill') == 120
    # A summary someone may be waiting on, untagged or unknown work and an End keep today's 45 s, also with no
    # v3 pass (CONVERSATIONS_V3_PASS_BUDGET=off) and no request deadline around them.
    for path in ('end', 'summary', 'finalization', 'backlog', 'auto_retry', 'other', 'somewhere'):
        assert limit(monkeypatch, '120', path) == 45


def test_an_end_never_gets_more_than_45(monkeypatch):
    assert limit(monkeypatch, '120', 'end') == 45
    assert limit(monkeypatch, '120', 'end', pass_left=115) == 45
    assert limit(monkeypatch, '120', 'end', pass_left=60) == 45  # Never less than before either.


def test_extra_time_inside_a_v3_pass_keeps_the_notes_timeout(monkeypatch):
    assert speaker_budget.NOTES_RESERVE_SECONDS == service.models.SUMMARY_REQUEST_TIMEOUT_SECONDS
    # A pass is 120 s and leaves at most 30 s above the notes reserve: no room above 45 s.
    for left in (pass_budget.PASS_SECONDS, 115, 90, 60, 0, -5):
        assert limit(monkeypatch, '120', 'backfill', pass_left=left) == 45
        assert limit(monkeypatch, '120', 'summary', pass_left=left) == 45
    assert limit(monkeypatch, '120', 'backfill', pass_left=180) == pytest.approx(90, abs=0.5)
    assert limit(monkeypatch, '120', 'backfill', pass_left=500) == 120
    assert limit(monkeypatch, '120', 'summary', pass_left=500) == 45


def test_a_request_deadline_keeps_the_notes_timeout_for_the_rest_of_the_request(monkeypatch):
    assert limit(monkeypatch, '120', 'backfill', request_left=165) == pytest.approx(75, abs=0.5)
    assert limit(monkeypatch, '120', 'backfill', request_left=120) == 45
    assert limit(monkeypatch, '120', 'backfill', request_left=300, pass_left=115) == 45
    # The auto-retry's 165 s request also covers people, persist and apps after the notes: it keeps 45 s.
    assert limit(monkeypatch, '120', 'auto_retry', request_left=165) == 45
    assert limit(monkeypatch, '120', 'end', request_left=600) == 45


def test_a_caller_budget_and_a_lower_setting_still_win(monkeypatch):
    assert limit(monkeypatch, '120', 'other', budget_seconds=5.0) == 5.0
    assert limit(monkeypatch, '30', 'other') == 30
    assert limit(monkeypatch, '30', 'end') == 30
    assert limit(monkeypatch, '0', 'other') == 0


def test_an_unknown_path_is_recorded_as_other():
    with speaker_budget.path('somewhere'):
        assert speaker_budget.current_path() == 'other'
    assert speaker_budget.current_path() == 'other'


def test_the_resolver_uses_the_limit_and_writes_it_and_the_path_into_its_exit_row(env, monkeypatch, caplog):
    monkeypatch.setenv(ENV, '120')
    seen = []
    monkeypatch.setattr(stage, '_resolve', lambda *a, deadline, **kw: seen.append(deadline - time.monotonic()))
    caplog.set_level('INFO')
    conversation = _conversation([0])
    with speaker_budget.path('backfill'):
        stage.resolve_speakers_for_processing('u', conversation)
    assert len(seen) == 1 and 119 < seen[0] <= 120
    exit_row = conversation.owner_recognition_diagnostics['first_resolver']
    assert exit_row['path'] == 'backfill' and exit_row['limit_s'] == 120.0
    assert "'path': 'backfill'" in caplog.text and "'limit_s': 120.0" in caplog.text


def test_an_empty_transcript_exit_still_records_its_path(env):
    conversation = _conversation([])
    with speaker_budget.path('end'):
        stage.resolve_speakers_for_processing('u', conversation)
    assert conversation.owner_recognition_diagnostics['first_resolver']['path'] == 'end'


def test_the_identity_retry_keeps_its_5_s(env, monkeypatch):
    monkeypatch.setenv(ENV, '120')
    seen = []
    monkeypatch.setattr(stage, '_resolve', lambda *a, deadline, **kw: seen.append(deadline - time.monotonic()))
    stage.resolve_speakers_for_processing('u', _conversation([0]), budget_seconds=5.0)
    assert len(seen) == 1 and 4 < seen[0] <= 5


def _path_seen_by_notes(monkeypatch):
    from utils.conversations import process_conversation as process

    seen = []
    stubbed = process.process_conversation

    def notes(*args, **kwargs):
        seen.append(speaker_budget.current_path())
        return stubbed(*args, **kwargs)

    monkeypatch.setattr(process, 'process_conversation', notes)
    return seen


def test_a_v3_pass_tags_a_user_end_apart_from_other_summaries(monkeypatch, passes):  # noqa: F811
    seen = _path_seen_by_notes(monkeypatch)
    service._process('u', row(manual_end=True), 'token')
    service._process('u', row(), 'token')
    service._process('u', row(backfilled=True), 'token')
    service._process('u', row(manual_end=True, backfilled=True), 'token')
    assert seen == ['end', 'summary', 'backfill', 'end']


def test_the_backlog_and_the_auto_retry_tag_their_runs(monkeypatch):
    seen = []
    record = lambda *a, **kw: seen.append(speaker_budget.current_path())  # noqa: E731
    monkeypatch.setattr(
        worker.conversations_db, 'get_conversation', lambda *a: {'id': 'c', 'processing_deferred': True}
    )
    monkeypatch.setattr(worker, 'python_owns_finalization', lambda row: True)
    monkeypatch.setattr(worker.store, 'claim_item', Mock(return_value='lease'))
    monkeypatch.setattr(worker.store, 'release_item', Mock())
    monkeypatch.setattr(worker, 'Conversation', lambda **row: row)
    monkeypatch.setattr(
        worker, 'process_conversation', lambda *a, **kw: record() or SimpleNamespace(processing_deferred=False)
    )
    worker._process_text('synthetic', 'c')  # pyright: ignore[reportPrivateUsage]

    monkeypatch.setattr(sweep, 'account_deletion_blocks_user_work', lambda uid, fresh: False)
    sweep._run_one('synthetic', 'item', {'conversation_id': 'c'}, lambda *a, **kw: record())
    assert seen == ['backlog', 'auto_retry']
    assert speaker_budget.current_path() == 'other'


def test_a_v3_end_keeps_its_tag_across_the_worker_thread_and_leaves_none_behind(monkeypatch, passes):  # noqa: F811
    seen = _path_seen_by_notes(monkeypatch)

    async def renew(uid, key, token, worker):
        await worker

    monkeypatch.setattr(service, 'renew_until_done', renew)
    asyncio.run(service._process_leased('u', row(manual_end=True), 'token'))  # pyright: ignore[reportPrivateUsage]
    assert seen == ['end']
    assert speaker_budget.current_path() == 'other'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'trigger, expected',
    [(ProcessingTrigger.CLIENT_FINALIZE, 'end'), (ProcessingTrigger.CAPTURE_END, 'finalization')],
)
async def test_a_finalization_job_keeps_45_s_whatever_its_trigger(
    harness, monkeypatch, trigger, expected
):  # noqa: F811
    monkeypatch.setenv(ENV, '120')
    seen = []
    process = finalizer.process_conversation

    def recording(*args, **kwargs):
        seen.append((speaker_budget.current_path(), speaker_budget.limit_seconds(time.monotonic())))
        return process(*args, **kwargs)

    monkeypatch.setattr(finalizer, 'process_conversation', recording)
    harness.rows[finalization.path('c')] = finalization.row('c', 'omi', status='processing')
    await finalizer.finalize_persisted_conversation(
        finalization.UID, 'c', finalization_job_id='job', dispatch_generation=1, lease_epoch=1, trigger=trigger
    )
    assert seen == [(expected, 45)]
