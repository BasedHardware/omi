"""Finish to Home on a virtual clock, through the real held request and the real stream."""

from pathlib import Path

import pytest

from config import batch_pipeline
from testing.pipeline_lab import finish_latency
from utils.batch_pipeline import commit_wake


@pytest.fixture(scope='module')
def arms():
    return finish_latency.benchmark(samples=120)


def test_the_timers_are_the_products(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_IDLE_POLL_MAX_SECONDS', raising=False)
    timers = {stage.name: stage.today for stage in finish_latency.STAGES if stage.basis == 'timer'}
    assert timers == {
        'idle GPU lane poll': (0.0, batch_pipeline.idle_poll_max_seconds()),
        'commit wake settle': (commit_wake.SETTLE_SECONDS, commit_wake.SETTLE_SECONDS),
    }
    page = Path(__file__).resolve().parents[3] / 'app/lib/pages/episodes/finished_capture_page.dart'
    assert f'pollInterval = const Duration(seconds: {finish_latency.PAGE_POLL:.0f})' in page.read_text()


def test_the_titled_card_reaches_home_in_five_seconds_once_the_timers_go(arms):
    assert arms['direct/push']['title']['p50'] < 5
    assert arms['direct/push']['title']['p95'] < 5
    assert arms['direct/poll']['title']['p50'] > 5  # the page poll alone spends the budget


def test_the_stream_alone_does_not_reach_five_seconds(arms):
    """One idle GPU lane: its poll is upstream of delivery, so a faster delivery cannot buy it back."""
    assert arms['today/push']['title']['p50'] > 5


def test_more_idle_lanes_shrink_the_poll():
    medians = [
        sorted(finish_latency.finish('push', 'today', seed, lanes)['title'] for seed in range(80))[40]
        for lanes in (1, 4, 20)
    ]
    assert medians == sorted(medians, reverse=True) and medians[0] - medians[2] > 2


def test_a_stored_summary_does_not_fit_with_two_model_calls_in_a_row(arms):
    """The model ranges are assumed. This pins the claim the budget document does not make."""
    assert arms['direct/push']['summary']['p50'] > 5


def test_held_requests_already_deliver_as_fast_as_the_stream():
    """The stream saves a request, not time: both are woken by the same publish. Only the page poll is slower."""
    for seed in range(40):
        held, pushed = (finish_latency.finish(way, 'direct', seed) for way in ('wait', 'push'))
        for step in ('title', 'summary'):
            assert abs(pushed[step] - held[step]) < 0.05
            assert pushed[step] - pushed[step + '_stored'] < 0.2


def test_the_model_budget_is_what_the_other_stages_leave():
    assert 2.5 < finish_latency.model_budget('direct') < 4
    assert finish_latency.model_budget('today') < 0
