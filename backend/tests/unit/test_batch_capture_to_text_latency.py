"""``omi_batch_pipeline_capture_to_text_seconds``: end of captured audio to its text in the conversation.

The stamps for this wait exist only on batch job rows, so no chart could show it, and nothing could compare it
between accounts a rollout admits and the rest.
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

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


def test_it_is_observed_once_after_a_committed_speech_write_only():
    source = (BACKEND / 'utils/batch_pipeline/projection.py').read_text()
    call = 'capture_latency.observe(item, binding.owner_id, self.clock())'
    assert source.count(call) == 1
    at = source.index(call)
    # Directly after the committed assignment's receipt: not on the empty, replay, hold or quarantine paths.
    assert source[:at].rstrip().endswith('record_labels(assigned[2])')
    assert 'receipt = receipt_box[0]' in source[at - 200 : at]


@pytest.mark.parametrize('profile', ['cloud_run_gmp_sync.yaml', 'cloud_run_gmp_projection_pump.yaml'])
def test_the_series_leave_the_services_that_project(profile):
    config = yaml.safe_load((BACKEND / 'deploy' / profile).read_text())
    rules = config['spec']['endpoints'][0]['metricRelabeling']
    keep = next(rule for rule in rules if rule['action'] == 'keep')
    for suffix in ('bucket', 'count', 'sum'):
        assert re.fullmatch(keep['regex'], f'omi_batch_pipeline_capture_to_text_seconds_{suffix}')
