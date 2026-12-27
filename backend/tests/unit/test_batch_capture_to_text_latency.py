"""``omi_batch_pipeline_capture_to_text_seconds``: end of captured audio to its text in the conversation.

The stamps for this wait exist only on batch job rows, so no chart could show it, and nothing could compare it
between accounts a rollout admits and the rest.
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from scripts.check_prometheus_gmp_keep import effective_rules
from config import reliability_experiments
from utils.batch_pipeline import capture_latency

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
def samples(monkeypatch):
    seen = []
    for rollout in capture_latency.ROLLOUTS:
        monkeypatch.setattr(
            capture_latency.CAPTURE_TO_TEXT.labels(rollout),
            'observe',
            lambda seconds, rollout=rollout: seen.append((rollout, seconds)),
        )
    return seen


def _item(capture_at=1000.0, duration=15.0):
    return SimpleNamespace(capture_at=capture_at, duration_seconds=duration)


def test_the_wait_runs_from_the_end_of_the_audio_to_the_commit(samples, monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    capture_latency.observe(_item(), 'owner', 1045.0)
    assert samples == [('none', 30.0)]


def test_a_phone_clock_ahead_of_the_server_reads_as_zero_not_a_negative_wait(samples, monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    capture_latency.observe(_item(), 'owner', 1010.0)
    assert samples == [('none', 0.0)]


def test_cohort_is_all_some_or_none_of_the_registered_rollouts(monkeypatch):
    names = list(reliability_experiments.EXPERIMENTS)
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    assert capture_latency.rollout_cohort('owner') == 'none'
    monkeypatch.setenv(reliability_experiments.ENV, names[0])
    assert capture_latency.rollout_cohort('owner') == 'some'
    monkeypatch.setenv(reliability_experiments.ENV, ','.join(names))
    assert capture_latency.rollout_cohort('owner') == 'all'


def test_the_cohort_follows_the_account_through_the_flag_resolver(samples, monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda name, uid: uid == 'admitted')
    capture_latency.observe(_item(), 'admitted', 1020.0)
    capture_latency.observe(_item(), 'other', 1020.0)
    assert [rollout for rollout, _ in samples] == ['all', 'none']


def test_observation_never_fails_the_write_it_follows(samples, monkeypatch):
    def broken(_uid):
        raise OSError('flag store unavailable')

    monkeypatch.setattr(capture_latency, 'rollout_cohort', broken)
    capture_latency.observe(_item(), 'owner', 1020.0)
    capture_latency.observe(SimpleNamespace(capture_at=None, duration_seconds=1.0), 'owner', 1020.0)
    capture_latency.observe(_item(capture_at=float('nan')), 'owner', 1020.0)
    assert samples == []


@pytest.fixture
def admitted_samples(monkeypatch):
    seen = []
    for arrival in capture_latency.ARRIVALS:
        for rollout in capture_latency.ROLLOUTS:
            # These units carry no queue class on their row, which reads as the recent class.
            monkeypatch.setattr(
                capture_latency.ADMITTED_TO_TEXT.labels(arrival, rollout, 'recent'),
                'observe',
                lambda seconds, arrival=arrival, rollout=rollout: seen.append((arrival, rollout, seconds)),
            )
    return seen


@pytest.mark.parametrize(
    'admitted, arrival',
    [(1020.0, 'on_time'), (1615.0, 'on_time'), (1616.0, 'late'), (22615.0, 'late'), (22616.0, 'backlog')],
)
def test_the_server_share_runs_from_admission_and_is_split_by_how_late_the_audio_arrived(
    samples, admitted_samples, monkeypatch, admitted, arrival
):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    # Audio ended at 1015; the phone delivered it at ``admitted``; the text was committed 40 s after that.
    capture_latency.observe(_item(), 'owner', admitted + 40.0, {'enqueued_at': admitted})
    assert admitted_samples == [(arrival, 'none', 40.0)]
    assert samples == [('none', admitted + 40.0 - 1015.0)]


def test_a_phone_clock_ahead_of_the_server_is_on_time(samples, admitted_samples, monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    capture_latency.observe(_item(), 'owner', 1012.0, {'enqueued_at': 1005.0})
    assert admitted_samples == [('on_time', 'none', 7.0)]


@pytest.mark.parametrize(
    'job', [None, {}, {'enqueued_at': None}, {'enqueued_at': 'soon'}, {'enqueued_at': float('nan')}]
)
def test_a_unit_without_an_admission_stamp_keeps_only_the_capture_series(samples, admitted_samples, monkeypatch, job):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    capture_latency.observe(_item(), 'owner', 1045.0, job)
    assert samples == [('none', 30.0)]
    assert admitted_samples == []


def test_it_is_observed_once_after_a_committed_speech_write_only():
    source = (BACKEND / 'utils/batch_pipeline/projection.py').read_text()
    call = 'capture_latency.observe(item, binding.owner_id, self.clock(), job)'
    assert source.count(call) == 1
    at = source.index(call)
    # Inside the committed-part hook, right after the survivors' labels.
    assert source[:at].rstrip().endswith('record_labels(assigned[2])')
    hook = 'self._observe_committed_part(item, entry, binding, index, part, assigned, receipt, job, session)'
    assert source.count(hook) == 1
    hook_at = source.index(hook)
    # The hook always runs once the committed assignment has its receipt: same block, nothing in between can
    # leave it. Not on the empty, replay, hold or quarantine paths.
    receipt_at = source.rindex('receipt = receipt_box[0]', 0, hook_at)
    indent = source[source.rindex('\n', 0, hook_at) + 1 : hook_at]
    between = source[receipt_at:hook_at].splitlines()[1:-1]
    assert source[source.rindex('\n', 0, receipt_at) + 1 : receipt_at] == indent
    assert all(line.startswith(indent) for line in between if line.strip())
    assert not re.search(r'\b(return|continue|break|raise|yield)\b', '\n'.join(between))


@pytest.mark.parametrize('profile', ['cloud_run_gmp_sync.yaml'])
def test_the_series_leave_the_services_that_project(profile):
    config = yaml.safe_load((BACKEND / 'deploy' / profile).read_text())
    rules = effective_rules(config['spec']['endpoints'][0]['metricRelabeling'])
    keep = next(rule for rule in rules if rule['action'] == 'keep')
    for suffix in ('bucket', 'count', 'sum'):
        assert re.fullmatch(keep['regex'], f'omi_batch_pipeline_capture_to_text_seconds_{suffix}')
        assert re.fullmatch(keep['regex'], f'omi_batch_pipeline_admitted_to_text_seconds_{suffix}')


@pytest.mark.parametrize(
    'job,priority',
    [
        ({'priority': 0}, 'fresh'),
        ({'priority': 1, 'admitted_priority': 0}, 'recent'),
        ({'priority': 2}, 'deep'),
        ({'priority': 3, 'admitted_priority': 1}, 'backlog'),
        ({'admitted_priority': 0}, 'unknown'),
        ({'priority': True}, 'unknown'),
        ({'priority': 9}, 'unknown'),
    ],
)
def test_priority_companion_uses_effective_lease_class(monkeypatch, job, priority):
    from unittest.mock import Mock

    histogram = Mock()
    monkeypatch.setattr(capture_latency, 'ADMITTED_TO_TEXT_BY_PRIORITY', histogram)
    capture_latency.observe(_item(), 'owner', 1045.0, {'enqueued_at': 1015.0, **job})
    if priority == 'backlog':
        assert capture_latency.served_class(job) == 'backlog'
    histogram.labels.assert_called_once_with(priority)
    histogram.labels.return_value.observe.assert_called_once_with(30.0)
