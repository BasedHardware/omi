"""Bound the complete weighted Pusher plan to one protected dispatch."""

from dataclasses import dataclass
import math

from scripts.pusher_canary_guard import MAX_STAGE_SECONDS, MIN_ATTEMPTS, OUTCOME_SETTLEMENT_SECONDS, STAGES

JOB_SECONDS = 360 * 60
FIXED_STEP_SECONDS = 180 * 60
SHARED_WAIT_SECONDS = 150 * 60
FINAL_MONITOR_SECONDS = 10 * 60
RESTORE_AND_RECEIPT_SECONDS = 20 * 60
# The estimate includes one settlement interval per stage. Waiting for
# additional classified attempts spends the shared budget.
MIN_STAGE_WALL = {share: seconds + OUTCOME_SETTLEMENT_SECONDS for share, seconds in STAGES.items()}


@dataclass(frozen=True)
class Projection:
    stage_seconds: dict[int, int]
    additional_wait_seconds: int
    total_estimate_seconds: int


def project(attempts_per_minute: float, *, attempts_floor: int = MIN_ATTEMPTS) -> Projection:
    """Refuse a stage plan that cannot fit at the observed admission rate."""
    if not math.isfinite(attempts_per_minute) or attempts_per_minute <= 0:
        raise ValueError('no measured Pusher upgrade volume')
    if type(attempts_floor) is not int or attempts_floor < 1:
        raise ValueError('invalid Pusher attempt floor')

    stage_seconds = {}
    for share, minimum in MIN_STAGE_WALL.items():
        minority_rate = attempts_per_minute * min(share, 100 - share) / 100
        max_bake_minutes = (MAX_STAGE_SECONDS - OUTCOME_SETTLEMENT_SECONDS) // 60
        if minority_rate * max_bake_minutes < attempts_floor:
            raise ValueError(f'{share}% stage cannot reach its floor by the stage deadline')
        needed_seconds = math.ceil(attempts_floor / minority_rate) * 60 + OUTCOME_SETTLEMENT_SECONDS
        stage_seconds[share] = max(minimum, needed_seconds)

    wait = sum(stage_seconds[share] - MIN_STAGE_WALL[share] for share in STAGES)
    estimate = FIXED_STEP_SECONDS + wait
    if wait > SHARED_WAIT_SECONDS or estimate > JOB_SECONDS:
        raise ValueError('measured upgrade volume cannot fit the shared Pusher wait budget')
    return Projection(stage_seconds, wait, estimate)


@dataclass
class WaitBudget:
    job_started: int
    used: int = 0

    def deadline(self, share: int, start: int) -> int:
        """Reserve later minimum bakes, the final monitor and rollback before waiting."""
        shares = tuple(STAGES)
        later_minima = sum(MIN_STAGE_WALL[key] for key in shares[shares.index(share) + 1 :])
        protected_tail = later_minima + FINAL_MONITOR_SECONDS + RESTORE_AND_RECEIPT_SECONDS
        return min(
            start + MAX_STAGE_SECONDS,
            start + MIN_STAGE_WALL[share] + SHARED_WAIT_SECONDS - self.used,
            self.job_started + JOB_SECONDS - protected_tail,
        )

    def record_pass(self, share: int, start: int, finished: int):
        if not start + MIN_STAGE_WALL[share] <= finished <= self.deadline(share, start):
            raise ValueError('Pusher stage did not pass inside its approved budget')
        self.used += finished - start - MIN_STAGE_WALL[share]
