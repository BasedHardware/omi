"""New audio behind catch-up audio, on the real admission, scheduler and pump (testing/pipeline_sim/new_audio_wait.py).

Production 2026-11-30, weekday peak: a just-recorded phone upload is filed in the backfill lane and queued as
RECENT with every owner's catch-up audio; it waited a median 154 s for a GPU worker while the fresh class waited
6 s. Experiment ``fresh_class_for_new_audio`` serves such an upload with the fresh class. It reorders the queue;
it adds no capacity.
"""

import pytest

from testing.pipeline_sim import new_audio_wait
from utils.batch_pipeline import fresh_class

# A fleet of about 10 units a minute, new audio needing about 4, and a catch-up stock that outlasts the run.
SMALL = dict(
    talking_owners=16,
    catching_up_owners=30,
    uploads_per_catching_up_owner=30,
    horizon_seconds=1800.0,
    gpu_seconds_per_unit=6.0,
)
# New audio alone needs more than this fleet (about 3 units a minute) can serve.
OVERLOADED = dict(SMALL, gpu_seconds_per_unit=20.0)


# The runs live in module fixtures, as in the other simulator tests: the per-test time guard covers assertions.
@pytest.fixture(scope='module')
def arms():
    return new_audio_wait.compare(1, **SMALL)


@pytest.fixture(scope='module')
def again():
    return new_audio_wait.compare(1, **SMALL)


@pytest.fixture(scope='module')
def off_under_a_shell_override():
    tiny = dict(SMALL, talking_owners=4, catching_up_owners=4, uploads_per_catching_up_owner=5, horizon_seconds=300.0)
    with pytest.MonkeyPatch.context() as patch:
        # As left in a developer's shell or a CI job; the off arm asks for no experiment.
        patch.setenv('OMI_RELIABILITY_EXPERIMENTS', new_audio_wait.EXPERIMENT)
        return new_audio_wait.summarize(new_audio_wait.simulate(new_audio_wait.config(1, promoted=False, **tiny)))


@pytest.fixture(scope='module')
def overloaded():
    run = lambda limit: new_audio_wait.summarize(  # noqa: E731
        new_audio_wait.simulate(new_audio_wait.config(1, promoted=True, pause_units=limit, **OVERLOADED))
    )
    return {'paused': run(10), 'unbounded': run(10**6)}


def test_off_new_audio_queues_as_recent_behind_the_catch_up_stock(arms):
    off = arms['off']
    assert off['promoted_uploads'] == 0
    assert off['new_unit_classes'] == {'priority 1, admitted 1': off['new_units']}
    # Minutes, and most of it never reaches a worker inside the half hour.
    assert off['new_wait_p50_seconds'] > 300
    assert off['new_units_a_worker_reached'] < off['new_units'] / 2


def test_on_new_audio_is_served_within_a_worker_pass_or_two(arms):
    off, on = arms['off'], arms['on']
    assert on['promoted_uploads'] == on['new_units'] == off['new_units']
    assert on['new_unit_classes'] == {'priority 0, admitted 1': on['new_units']}
    assert on['new_wait_p50_seconds'] < 60 and on['new_wait_p90_seconds'] < 120
    assert on['new_wait_p50_seconds'] * 10 < off['new_wait_p50_seconds']
    assert on['new_units_a_worker_reached'] > 0.95 * on['new_units']


def test_the_experiment_reorders_the_queue_and_adds_no_capacity(arms):
    off, on = arms['off'], arms['on']
    served = lambda arm: arm['new_units_a_worker_reached'] + arm['catch_up_units_a_worker_reached']  # noqa: E731
    # Within one worker pass (8 units) of each other: the same fleet did the same amount of work.
    assert abs(served(on) - served(off)) <= 8
    # The catch-up audio pays for it, and is still served from what is left.
    assert 0 < on['catch_up_units_a_worker_reached'] < off['catch_up_units_a_worker_reached']
    # Its rows are untouched by the experiment.
    assert (
        on['catch_up_unit_classes'] == off['catch_up_unit_classes'] == {'priority 1, admitted 1': on['catch_up_units']}
    )


def test_the_same_seed_gives_the_same_run(arms, again):
    assert again == arms


def test_promotion_pauses_when_new_audio_alone_exceeds_the_fleet(overloaded):
    paused, unbounded = overloaded['paused'], overloaded['unbounded']
    # Without a pause every upload joins the fresh ring and the ring's own wait grows with the run.
    assert unbounded['promoted_uploads'] == unbounded['new_units']
    # With it, part of the uploads stay recent (as without the experiment) and the fresh ring stays short.
    assert 0 < paused['promoted_uploads'] < paused['new_units']
    assert set(paused['new_unit_classes']) == {'priority 0, admitted 1', 'priority 1, admitted 1'}
    assert paused['promoted_wait_p90_seconds'] * 2 < unbounded['promoted_wait_p90_seconds']


def test_the_off_arm_ignores_an_experiment_override_left_in_the_environment(off_under_a_shell_override):
    off = off_under_a_shell_override
    assert off['new_units'] > 0 and off['promoted_uploads'] == 0
    assert off['new_unit_classes'] == {'priority 1, admitted 1': off['new_units']}


def test_the_default_pause_limit_is_the_products():
    assert new_audio_wait.config(1).fresh_class_pause_units == fresh_class.MAX_READY_UNITS
    rollback = {'BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED': 'false'}
    assert new_audio_wait.config(1, promoted=True).flags == {
        **rollback,
        'OMI_RELIABILITY_EXPERIMENTS': 'fresh_class_for_new_audio',
    }
    assert new_audio_wait.config(1).flags == {**rollback, 'OMI_RELIABILITY_EXPERIMENTS': ''}
