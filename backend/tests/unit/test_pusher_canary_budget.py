"""Timing regressions for a single protected Pusher dispatch."""

import pytest

from scripts.pusher_canary_budget import (
    FINAL_MONITOR_SECONDS,
    JOB_SECONDS,
    MIN_STAGE_WALL,
    RESTORE_AND_RECEIPT_SECONDS,
    SHARED_WAIT_SECONDS,
    WaitBudget,
    project,
)
from scripts.pusher_canary_guard import MAX_STAGE_SECONDS


def test_projection_rejects_an_individual_floor_miss_and_aggregate_budget_miss():
    with pytest.raises(ValueError, match='stage deadline'):
        project(15)
    with pytest.raises(ValueError, match='shared'):
        project(20)
    assert project(45).additional_wait_seconds == 40 * 60
    assert project(100).total_estimate_seconds == 180 * 60


def test_actual_waits_share_one_budget_and_reserve_the_later_minimum():
    budget = WaitBudget(job_started=1000)
    start = 1000 + 20 * 60
    assert budget.deadline(10, start) == start + MAX_STAGE_SECONDS
    budget.record_pass(10, start, start + MAX_STAGE_SECONDS)
    start += MAX_STAGE_SECONDS
    budget.record_pass(25, start, start + MIN_STAGE_WALL[25] + 50 * 60)
    start += MIN_STAGE_WALL[25] + 50 * 60
    assert budget.used == 139 * 60
    assert budget.deadline(50, start) == start + MIN_STAGE_WALL[50] + SHARED_WAIT_SECONDS - budget.used
    with pytest.raises(ValueError, match='approved budget'):
        budget.record_pass(50, start, budget.deadline(50, start) + 1)


def test_running_late_preserves_time_for_monitor_and_restore():
    budget = WaitBudget(job_started=1000)
    deadline = 1000 + JOB_SECONDS - FINAL_MONITOR_SECONDS - RESTORE_AND_RECEIPT_SECONDS
    assert budget.deadline(90, deadline - 25 * 60) == deadline
    with pytest.raises(ValueError, match='approved budget'):
        budget.record_pass(90, deadline - 19 * 60, deadline)


@pytest.mark.parametrize('rate', (0, float('nan'), float('inf')))
def test_projection_requires_measured_volume(rate):
    with pytest.raises(ValueError, match='measured'):
        project(rate)
