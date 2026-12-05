"""Drive and receipt one weighted Pusher dispatch through an admitted platform adapter."""

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from scripts.pusher_canary_budget import (
    FINAL_MONITOR_SECONDS,
    JOB_SECONDS,
    MIN_STAGE_WALL,
    RESTORE_AND_RECEIPT_SECONDS,
    WaitBudget,
    project,
)
from scripts.pusher_canary_guard import MIN_ATTEMPTS, STAGES, OUTCOME_SETTLEMENT_SECONDS, StageEvidence, evaluate
from scripts.pusher_canary_routes import MAX_ROUTE_LEASE_SECONDS, RouteSnapshot, advance, finalize
from scripts.pusher_canary_transaction import Journal, RouteStore, restore, route_receipt, transition


class RolloutPlatform(RouteStore, Protocol):
    def preflight(self, journal: Journal) -> float:
        """Verify dispatch admission and return measured attempts per minute."""
        ...

    def acknowledge(self, route: RouteSnapshot) -> None:
        """Verify the serving gateway set read back this exact route and can reach its slots."""
        ...

    def collect(self, route: RouteSnapshot, start: int, deadline: int) -> StageEvidence:
        """Collect one round of concurrent evidence with a bounded call."""
        ...

    def verify_full_load(self, route: RouteSnapshot) -> None:
        """Verify candidate capacity for the full observed load and incumbent rollback headroom."""
        ...

    def monitor(self, route: RouteSnapshot) -> None:
        """Recheck active candidate health and rollback capacity during the final monitor."""
        ...


def dispatch(
    platform: RolloutPlatform,
    journal: Journal,
    journal_path: Path,
    job_started: int,
    now: Callable[[], int],
    wait: Callable[[int], None],
    record: Callable[[dict], None],
    *,
    attempts_floor: int = MIN_ATTEMPTS,
):
    """Use the same saved route for readiness, a trip and the external cancellation hook."""
    projection = project(platform.preflight(journal), attempts_floor=attempts_floor)
    live_estimate = (
        sum(projection.stage_seconds.values()) + FINAL_MONITOR_SECONDS + RESTORE_AND_RECEIPT_SECONDS + 60 * len(STAGES)
    )
    if now() + live_estimate > job_started + JOB_SECONDS:
        raise ValueError('Pusher stages cannot fit in the remaining job time')
    journal.write(journal_path)

    current = restore(platform, journal, reassert=True)
    platform.acknowledge(current)
    record({'stage': 'rollback-readiness', 'route': route_receipt(current), 'verdict': 'PASS'})
    budget = WaitBudget(job_started)
    dispatch_until = job_started + JOB_SECONDS + MAX_ROUTE_LEASE_SECONDS
    try:
        for share in STAGES:
            desired = advance(current.route, journal.dispatch, share, now(), dispatch_until=dispatch_until)
            current = transition(platform, journal, current, desired)
            platform.acknowledge(current)
            start = ((now() + 59) // 60) * 60
            deadline = budget.deadline(share, start)
            if start + MIN_STAGE_WALL[share] > deadline:
                raise ValueError('remaining Pusher stage budget does not fit minimum bake')
            record({'stage': share, 'route': route_receipt(current), 'deadline': deadline})
            while True:
                remaining = deadline - now()
                if remaining <= 0:
                    record({'stage': share, 'verdict': 'RESTORE', 'reason': 'Pusher stage budget expired'})
                    raise ValueError('Pusher stage budget expired')
                current = transition(platform, journal, current, advance(current.route, journal.dispatch, share, now()))
                platform.acknowledge(current)
                first_settled = start + 60 + OUTCOME_SETTLEMENT_SECONDS
                if now() < first_settled:
                    wait(min(30, first_settled - now(), max(0, deadline - now())))
                    continue
                evidence = platform.collect(current, start, deadline)
                if evidence.share != share or evidence.start != start:
                    raise ValueError('Pusher stage evidence does not match the acknowledged bake')
                verdict = evaluate(evidence, attempts_floor=attempts_floor)
                if verdict.action != 'WAIT':
                    if verdict.action == 'PASS':
                        budget.record_pass(share, start, now())
                    record(
                        {
                            'stage': share,
                            'route': route_receipt(current),
                            'verdict': verdict.action,
                            'reason': verdict.reason,
                            'upgrade_comparison': verdict.upgrade_comparison,
                        }
                    )
                    if verdict.action != 'PASS':
                        raise ValueError(verdict.reason)
                    break
                wait(min(30, max(0, deadline - now())))

        platform.verify_full_load(current)
        current = transition(platform, journal, current, advance(current.route, journal.dispatch, 100, now()))
        platform.acknowledge(current)
        record({'stage': 100, 'route': route_receipt(current), 'verdict': 'MONITOR'})
        end = now() + FINAL_MONITOR_SECONDS
        if end > job_started + JOB_SECONDS - RESTORE_AND_RECEIPT_SECONDS:
            raise ValueError('Pusher final monitor cannot fit before the restore reserve')
        while now() < end:
            current = transition(platform, journal, current, advance(current.route, journal.dispatch, 100, now()))
            platform.acknowledge(current)
            platform.monitor(current)
            wait(min(30, max(0, end - now())))
    except BaseException:
        restored = restore(platform, journal)
        platform.acknowledge(restored)
        record({'stage': 'rollback', 'route': route_receipt(restored), 'verdict': 'RESTORED'})
        raise

    # The successful stable write commits this dispatch. A failed readback here
    # needs an incident receipt; the prior slot may still be serving and no pods
    # are removed by this job.
    current = transition(platform, journal, current, finalize(current.route, journal.dispatch, now()))
    platform.acknowledge(current)
    record({'stage': 'promotion', 'route': route_receipt(current), 'verdict': 'PASS', 'drain': 'PENDING'})
