"""Safety regressions for the Pusher stage guard and route planner."""

from dataclasses import replace

import pytest

from scripts.canary_statistics import Population
from scripts.pusher_canary_guard import (
    CUSTODY_COUNTERS,
    MAX_STAGE_SECONDS,
    Minute,
    PodMinute,
    StageEvidence,
    evaluate,
)
from scripts.pusher_canary_routes import (
    Route,
    RouteIdentity,
    RouteSnapshot,
    advance,
    finalize,
    plan_restore,
    plan_write,
)


def stage() -> StageEvidence:
    incumbent = PodMinute('incumbent', 30, 25, 50, 0.5, dict.fromkeys(CUSTODY_COUNTERS, 0))
    candidate = replace(incumbent, uid='candidate')
    return StageEvidence(
        share=10,
        start=0,
        end=1800,
        read_at=1860,
        incumbent_uids=frozenset(('incumbent',)),
        candidate_uids=frozenset(('candidate',)),
        minutes=tuple(Minute(ts, (incumbent,), (candidate,), True) for ts in range(60, 1801, 60)),
        incumbent=Population(4, 1800),
        candidate=Population(0, 200),
        gateway_evidence_complete=True,
    )


def test_guard_waits_for_settlement_and_compares_the_same_window():
    evidence = stage()
    assert evaluate(replace(evidence, read_at=1859)).action == 'WAIT'
    assert evaluate(evidence).action == 'PASS'
    worse = evaluate(replace(evidence, candidate=Population(12, 200)))
    assert worse.action == 'RESTORE'
    assert worse.upgrade_comparison['p_value'] < 0.01


def test_guard_restores_when_the_control_floor_is_missing_at_deadline():
    evidence = replace(stage(), incumbent=Population(0, 0))
    assert evaluate(evidence).action == 'WAIT'
    assert evaluate(replace(evidence, read_at=MAX_STAGE_SECONDS)).action == 'RESTORE'


@pytest.mark.parametrize(
    'change',
    [
        {'oldest_sample_seconds': 61},
        {'uid': 'unexpected'},
        {'custody_deltas': {}},
        {'custody_deltas': dict.fromkeys(CUSTODY_COUNTERS, 1)},
    ],
)
def test_guard_restores_on_bad_pod_evidence_without_waiting_for_attempts(change):
    evidence = stage()
    minute = evidence.minutes[0]
    minute = replace(minute, candidate=(replace(minute.candidate[0], **change),))
    evidence = replace(evidence, end=60, read_at=60, minutes=(minute,), candidate=Population(0, 0))
    assert evaluate(evidence).action == 'RESTORE'


def test_guard_checks_capacity_per_pod_across_consecutive_minutes():
    evidence = stage()
    minutes = tuple(
        replace(minute, candidate=(replace(minute.candidate[0], storage_tasks=257),)) for minute in evidence.minutes[:5]
    )
    assert evaluate(replace(evidence, end=240, read_at=240, minutes=minutes[:4])).action == 'WAIT'
    assert evaluate(replace(evidence, end=300, read_at=300, minutes=minutes)).action == 'RESTORE'


def snapshot(route: Route, version: str, encoded: str | None = None) -> RouteSnapshot:
    identity = RouteIdentity('namespace', 'pusher-route', 'configmap-uid')
    return RouteSnapshot.read(
        {
            'kind': 'ConfigMap',
            'metadata': {
                'namespace': identity.namespace,
                'name': identity.name,
                'uid': identity.uid,
                'resourceVersion': version,
            },
            'data': {'route.json': encoded or route.encode(), 'other': 'unrelated'},
        },
        identity,
    )


def test_route_restore_uses_exact_journaled_bytes_and_current_compare_and_swap():
    incumbent = Route('a')
    saved = snapshot(incumbent, '12', '{"stable": "a"}')
    weighted = advance(incumbent, 'dispatch-1', 10, 100)
    current = snapshot(weighted, '13')

    with pytest.raises(ValueError, match='another'):
        plan_restore(current, weighted, saved, 'dispatch-2')
    with pytest.raises(ValueError, match='expected'):
        plan_write(current, incumbent, weighted)

    assert plan_restore(current, weighted, saved, 'dispatch-1') == [
        {'op': 'test', 'path': '/metadata/uid', 'value': 'configmap-uid'},
        {'op': 'test', 'path': '/metadata/resourceVersion', 'value': '13'},
        {'op': 'test', 'path': '/data/route.json', 'value': weighted.encode()},
        {'op': 'replace', 'path': '/data/route.json', 'value': '{"stable": "a"}'},
    ]


def test_route_lease_falls_back_at_expiry_and_cannot_be_revived():
    stable = Route('b')
    with pytest.raises(ValueError, match='one stage'):
        advance(stable, 'dispatch-1', 25, 100)
    weighted = advance(stable, 'dispatch-1', 10, 100)
    assert weighted.slot(9, 219) == 'a'
    assert weighted.slot(10, 219) == 'b'
    assert weighted.slot(0, 220) == 'b'
    with pytest.raises(ValueError, match='expired'):
        advance(weighted, 'dispatch-1', 10, 220)


def test_finalized_route_routes_to_candidate_after_the_old_lease_expires():
    weighted = advance(Route('a', 90, 'dispatch-1', 200), 'dispatch-1', 100, 100)
    stable = finalize(weighted, 'dispatch-1', 101)
    assert stable.slot(0, 2000) == 'b'


def test_heartbeat_never_extends_the_hard_dispatch_expiry():
    now = 100
    first = advance(Route('a'), 'dispatch', 10, now, dispatch_until=250)
    assert first.lease_until == 220
    second = advance(first, 'dispatch', 10, 175)
    assert second.lease_until == second.dispatch_until == 250
    assert second.slot(0, 250) == 'a'
    with pytest.raises(ValueError, match='expiry cannot be changed'):
        advance(first, 'dispatch', 10, 175, dispatch_until=350)
