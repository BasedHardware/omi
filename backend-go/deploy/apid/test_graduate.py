"""State and ordering tests for graduate.py."""

from datetime import datetime, timezone
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import canary
import graduate
import urlmap
import wave_plan
from test_urlmap import live

NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)
PATH = '/v3/memories'
ROUTE = 'GET ' + PATH


def rows(weight=0, obs=None, deleted=False):
    py = [{'method': 'POST', 'path': '/busy'}]
    go = [{'method': 'GET', 'path': PATH}]
    if not deleted:
        py += go
    snapshot = wave_plan.convert(live())
    if weight:
        canary._matcher(snapshot)['routeRules'].append(urlmap.managed_rule(
            [('GET', PATH)], 1, 'example', weight, canary.INCUMBENT, canary.TARGET))
    evidence = {'routes': {ROUTE: obs or {}, 'POST /busy': {'pythonRequests': 10000}}}
    return {r['route']: r for r in graduate.states(snapshot, go, py, evidence, NOW)}


def test_route_states():
    assert rows()['POST /busy']['state'] == 'python_only'
    assert rows()[ROUTE]['state'] == 'go_dark'  # registered does not mean green
    assert rows(obs={'oracleGreen': True})[ROUTE]['state'] == 'oracle_green'
    assert rows(10)[ROUTE]['state'] == 'go_10'
    assert rows(100)[ROUTE]['state'] == 'go_100'
    assert rows(100, deleted=True)[ROUTE]['state'] == 'python_deleted'
    assert graduate.next_action(rows().values()) == 'POST /busy [python_only] port to Go'


def test_overdue_even_if_switch_is_all_that_remains():
    obs = dict(qualifiedAt='2026-12-29T00:00:00Z', pythonRequests=0, goRequests=1)
    for deleted in [False, True]:
        data = rows(100, obs, deleted)
        assert graduate.next_action(data.values()).startswith('OVERDUE ' + ROUTE)
    assert not rows(100, {**obs, 'qualifiedAt': '2026-12-29T00:00:01Z'})[ROUTE]['overdue']
    assert not rows(100, {**obs, 'cleanupVerified': True}, True)[ROUTE]['overdue']
    with pytest.raises(ValueError, match='qualification'):
        rows(10, obs)
    with pytest.raises(ValueError, match='qualification'):
        rows(100, {**obs, 'pythonRequests': 1})


def test_poll_slice_is_not_whole_route_qualification():
    w = wave_plan.wave('P1')
    snapshot = wave_plan.convert(live())
    canary._matcher(snapshot)['routeRules'].append(urlmap.managed_rule(
        wave_plan.routes(w), 1, 'poll', 100, canary.INCUMBENT, canary.TARGET))
    routes = [{'method': 'GET', 'path': '/v1/conversations'}]
    row = next(graduate.states(snapshot, routes, routes, {}, NOW))
    assert row['weight'] == 100
    assert row['state'] == 'go_10'
    evidence = {'routes': {'GET /v1/conversations': dict(
        qualifiedAt='2026-12-27T00:00:00Z', pythonRequests=0, goRequests=2)}}
    with pytest.raises(ValueError, match='qualification'):
        list(graduate.states(snapshot, routes, routes, evidence, NOW))


@pytest.mark.parametrize('guard_kind', ['guards', 'beforePollGuards'])
def test_python_guard_invalidates_qualification_even_without_observed_traffic(guard_kind):
    snapshot = wave_plan.convert(live())
    rules = canary._matcher(snapshot)['routeRules']
    for name in ('P2', 'D1'):
        w = wave_plan.wave(name)
        rules.append(urlmap.managed_rule(wave_plan.routes(w), wave_plan.priority(name),
                                         wave_plan.description(name), 100, canary.INCUMBENT, canary.TARGET))
    detail = wave_plan.wave('D1')
    # Exercise just the header or just the translation guard. The bare GET
    # and status_poll=1 still resolve to Go in both cases.
    guard = detail[guard_kind][0 if guard_kind == 'guards' else 3]
    rules.append(urlmap.guard_rule([(guard['method'], guard['pattern'], wave_plan.predicates(guard))],
                                   wave_plan.priority('P2') - 1, 'example', canary.INCUMBENT))
    dump = [{'method': 'GET', 'path': '/v1/conversations/{id}'}]
    evidence = {'routes': {'GET /v1/conversations/{id}': dict(
        qualifiedAt='2026-12-27T00:00:00Z', pythonRequests=0, goRequests=2)}}
    with pytest.raises(ValueError, match='qualification'):
        list(graduate.states(snapshot, dump, dump, evidence, NOW))
