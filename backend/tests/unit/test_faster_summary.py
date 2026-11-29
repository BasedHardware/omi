"""The faster summary experiment keeps account assignment and outcome counts stable."""

from asyncio import CancelledError
from unittest.mock import Mock

import pytest

from config.faster_summary import FASTER_SUMMARY_ENV, assigned
from models.structured import Structured
from utils.llm import notes_observability as observability


def test_default_assignment_is_stable_and_off_has_zero_exposure(monkeypatch):
    monkeypatch.delenv(FASTER_SUMMARY_ENV, raising=False)
    uids = [f'fixture-{i}' for i in range(10_000)]
    cohort = {uid for uid in uids if assigned(uid)}
    assert 'fixture-38' in cohort and 'fixture-0' not in cohort
    assert 70 < len(cohort) < 130
    assert cohort == {uid for uid in reversed(uids) if assigned(uid)}

    monkeypatch.setenv(FASTER_SUMMARY_ENV, 'off')
    assert not any(assigned(uid) for uid in uids)


@pytest.mark.parametrize('arm', ['cohort', 'control'])
def test_denominator_includes_errors_and_empty_outputs(monkeypatch, arm):
    outcomes = Mock()
    latency = Mock()
    monkeypatch.setattr(observability, 'ROLLOUT_OUTCOMES', outcomes)
    monkeypatch.setattr(observability, 'ROLLOUT_LATENCY', latency)
    with observability.notes_observation(rollout_arm=arm, rollout_lane='v3') as run:
        observability.observe_notes_output(run, Structured(title='Only a title'))
    with observability.notes_observation(rollout_arm=arm, rollout_lane='v3') as run:
        observability.observe_notes_output(run, Structured(overview='Usable notes'))
    with pytest.raises(RuntimeError):
        with observability.notes_observation(rollout_arm=arm, rollout_lane='v3'):
            raise RuntimeError('synthetic worker failure')

    assert [call.kwargs for call in outcomes.labels.call_args_list] == [
        dict(arm=arm, lane='v3', outcome=outcome) for outcome in ('empty', 'summary', 'error')
    ]
    latency.labels.assert_called_once_with(arm=arm, lane='v3')
    latency.labels.return_value.observe.assert_called_once()


@pytest.mark.parametrize('arm', ['cohort', 'control'])
def test_cancelled_attempts_are_counted_as_errors(monkeypatch, arm):
    outcomes = Mock()
    latency = Mock()
    monkeypatch.setattr(observability, 'ROLLOUT_OUTCOMES', outcomes)
    monkeypatch.setattr(observability, 'ROLLOUT_LATENCY', latency)

    with pytest.raises(CancelledError):
        with observability.notes_observation(rollout_arm=arm, rollout_lane='v3'):
            raise CancelledError

    def suspended_attempt():
        with observability.notes_observation(rollout_arm=arm, rollout_lane='v3'):
            yield

    attempt = suspended_attempt()
    next(attempt)
    attempt.close()

    assert outcomes.labels.call_count == 2
    for call in outcomes.labels.call_args_list:
        assert call.kwargs == dict(arm=arm, lane='v3', outcome='error')
    assert outcomes.labels.return_value.inc.call_count == 2
    latency.labels.assert_not_called()
    assert observability.current_run() is None
