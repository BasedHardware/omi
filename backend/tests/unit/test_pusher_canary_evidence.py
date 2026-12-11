"""Focused fixtures for the weighted Pusher evidence collector."""

import pytest

from scripts.canary_statistics import Population
from scripts.pusher_canary_evidence import Pod, gateway_populations, pod_minutes
from scripts.pusher_canary_guard import CUSTODY_COUNTERS
from scripts.pusher_canary_routes import Route, RouteIdentity, RouteSnapshot


def test_gateway_counts_only_acknowledged_settled_admissions():
    route = Route('b', 10, 'release', 2000)
    snapshot = RouteSnapshot(RouteIdentity('dev', 'route', 'config-id'), '10', route.encode(), route)
    gateways = frozenset({'pod-uid'})
    report = {
        'share': 10,
        'dispatch': 'release',
        'resource_version': '10',
        'start': 600,
        'end': 660,
        'observed_at': 597.5,
        'minutes': {
            '600': {
                'a': {'attempts': 200, 'success': 196, 'upgrade_failure': 1, 'early_upstream_failure': 3},
                'b': {'attempts': 500, 'success': 497, 'upgrade_failure': 1, 'early_upstream_failure': 2},
            }
        },
    }
    assert gateway_populations(snapshot, 600, 660, 720, gateways, {'pod-uid': report}) == (
        Population(3, 500),
        Population(4, 200),
    )
    with pytest.raises(ValueError, match='acknowledged stage'):
        gateway_populations(snapshot, 600, 660, 720, gateways, {'pod-uid': {**report, 'resource_version': '9'}})
    report['minutes']['600']['b']['attempts'] += 1
    with pytest.raises(ValueError, match='unsettled'):
        gateway_populations(snapshot, 600, 660, 720, gateways, {'pod-uid': report})


def fake_range(query, start, end, step, *, missing=False):
    if 'time()' in query:
        value = '22'
    elif 'resets(' in query or 'unless on (pod)' in query:
        value = '0'
    elif 'working_set' in query:
        value = '50'
    else:
        value = '1'
    assert 'namespace="dev-omi-backend",pod=~"pusher-a|pusher-b"' in query
    assert start == 660 and end == 720 and step == 60
    return {
        'status': 'success',
        'data': {
            'resultType': 'matrix',
            'result': [
                {'metric': {'pod': pod_name}, 'values': [[timestamp, value] for timestamp in (660, 720)]}
                for pod_name in (('pusher-a',) if missing else ('pusher-a', 'pusher-b'))
            ],
        },
    }


def test_aligned_scrapes_bind_pod_uids_and_fail_if_any_sample_is_missing():
    a = (Pod('pusher-a', 'uid-a', 100),)
    b = (Pod('pusher-b', 'uid-b', 100),)
    minutes = pod_minutes(fake_range, 'dev-omi-backend', a, b, 600, 720, (1, 1))
    assert len(minutes) == 2 and minutes[0].headroom_healthy
    assert minutes[0].incumbent[0].uid == 'uid-a'
    assert minutes[0].candidate[0].memory_fraction == 0.5
    assert minutes[1].candidate[0].oldest_sample_seconds == 22
    assert minutes[1].candidate[0].custody_deltas == dict.fromkeys(CUSTODY_COUNTERS, 0.0)
    with pytest.raises(ValueError, match='every expected pod and minute'):
        pod_minutes(lambda *args: fake_range(*args, missing=True), 'dev-omi-backend', a, b, 600, 720, (1, 1))
