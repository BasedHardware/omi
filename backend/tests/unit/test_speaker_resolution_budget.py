"""Speaker resolution's time limit: a ceiling that never takes time from notes or slows an End."""

import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.unit.test_conversation_speaker_resolution_stage import _conversation, empty_manual_receipt, env  # noqa: F401
from tests.unit.test_reliability_experiment_fast_end_feedback import passes, row  # noqa: F401
from utils import processing_backlog_worker as worker
from utils.conversations import speaker_budget
from utils.conversations import speaker_resolution as stage
from utils.conversations import summary_auto_retry as sweep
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
        ('0', 0.0),
        ('120', 120.0),
        (' 120 ', 120.0),
    ],
)
def test_an_empty_or_broken_value_falls_back_to_45_instead_of_failing(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, raw)
    assert speaker_budget.configured_seconds() == expected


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


def test_120_applies_where_no_other_budget_is_running(monkeypatch):
    for path in ('finalization', 'backlog', 'other'):
        assert limit(monkeypatch, '120', path) == 120


def test_an_end_never_gets_more_than_45(monkeypatch):
    assert limit(monkeypatch, '120', 'end') == 45
    assert limit(monkeypatch, '120', 'end', pass_left=115) == 45
    assert limit(monkeypatch, '120', 'end', pass_left=60) == 45  # Never less than before either.


def test_a_v3_pass_keeps_45_s_for_notes_and_never_drops_below_45(monkeypatch):
    assert limit(monkeypatch, '120', 'summary', pass_left=115) == pytest.approx(70, abs=0.5)
    assert limit(monkeypatch, '120', 'summary', pass_left=80) == 45
    assert limit(monkeypatch, '120', 'summary', pass_left=500) == 120


def test_a_request_deadline_keeps_45_s_for_the_rest_of_the_request(monkeypatch):
    assert limit(monkeypatch, '120', 'auto_retry', request_left=165) == pytest.approx(120, abs=0.5)
    assert limit(monkeypatch, '120', 'auto_retry', request_left=100) == pytest.approx(55, abs=0.5)
    assert limit(monkeypatch, '120', 'auto_retry', request_left=60, pass_left=115) == 45
    assert limit(monkeypatch, '120', 'summary', request_left=100, pass_left=115) == pytest.approx(55, abs=0.5)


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
    with speaker_budget.path('finalization'):
        stage.resolve_speakers_for_processing('u', conversation)
    assert len(seen) == 1 and 119 < seen[0] <= 120
    exit_row = conversation.owner_recognition_diagnostics['first_resolver']
    assert exit_row['path'] == 'finalization' and exit_row['limit_s'] == 120.0
    assert "'path': 'finalization'" in caplog.text and "'limit_s': 120.0" in caplog.text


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
    assert seen == ['end', 'summary']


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
